"""Where the bytes come from: the bundled snapshot, the local cache or the live site.

Every document is addressed by its path on stoodfast.com (``formulas/hall-factor.json``),
whichever place serves it, and comes back with its URL, the SHA-256 of the exact
bytes, the date they were fetched from the site and the origin. That is what makes
an answer citable.

Modes (``STOODFAST_MODE`` or the ``mode`` argument):

* ``auto`` (default): local data first (the newer of cache and bundled snapshot);
  the live site only for a formula record that is not held locally.
* ``offline``: never touch the network.
* ``live``: ask the site first (conditional requests), fall back to local data.
"""
from __future__ import annotations

import hashlib
from functools import lru_cache
import io
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from importlib import resources
from pathlib import Path
from typing import Callable, Optional

from . import __version__
from .errors import InvalidInput, NotFound, Unavailable

DEFAULT_BASE_URL = "https://stoodfast.com"
MAX_BYTES = 64 * 1024 * 1024
CORE_PATHS = ("stoodfast.json", "llms.txt", "formulas/catalog.json", "formulas/graph.json", "published-claims.json",
              "formulas/aliases.json")
OPTIONAL_INDEXES = {"aliases": "formulas/aliases.json", "symbols": "formulas/symbols.json",
                    "quantities": "formulas/quantities.json"}
VOLATILE_PATHS = frozenset({"stoodfast.json", "manifest.json", "findings.json"})     # these carry the build time
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,127}$")
# Paths this client will ever read. Anything else is refused before a URL or file path is built.
_NAME = r"[a-z0-9][a-z0-9-]{0,127}"
_PATH_RE = re.compile(
    rf"^(?:{_NAME}\.(?:json|txt)"
    rf"|(?:formulas|formulas/pure|formulas/fields|formulas/aliases|formulas/keywords|formulas/symbols|formulas/alpha"
    rf"|formulas/quantities|claims|published-claims|agents|verify|derived)/{_NAME}(?:\.[0-9]{{1,3}})?(?:\.csl)?\.(?:json|txt|bib))$")


def check_path(path: str) -> str:
    if not isinstance(path, str) or not _PATH_RE.match(path):
        raise InvalidInput(f"path {str(path)[:80]!r} is not a Stoodfast document path")
    return path


def today() -> str:
    """Today's date in UTC: the 'retrieved' date of everything fetched now."""
    return datetime.now(timezone.utc).date().isoformat()


def parse_json(data: bytes):
    """Parse JSON from the site. The bare tokens Infinity and NaN (which JSON forbids, and
    some site files have carried) are read as null, so that results stay strict JSON."""
    return json.loads(data.decode("utf-8"), parse_constant=lambda _token: None)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass
class Doc:
    """One document and where it came from."""
    path: str
    data: bytes
    url: str
    sha256: str
    retrieved: str          # ISO date the bytes were fetched from the site
    origin: str             # live | cache | snapshot

    def json(self):
        return parse_json(self.data)

    def text(self) -> str:
        return self.data.decode("utf-8")


class _NoCrossHostRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
        if (old.scheme, old.netloc) != (new.scheme, new.netloc):
            raise urllib.error.HTTPError(newurl, code, "redirect to another host refused", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@lru_cache(maxsize=1)
def snapshot_release() -> Optional[str]:
    """The site release date of the snapshot bundled with the package (its manifest's site_release,
    else the date it was retrieved), or None when the package carries no snapshot."""
    try:
        raw = resources.files("stoodfast").joinpath("data/snapshot.zip").read_bytes()
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            manifest = json.loads(z.read("manifest.json"))
    except (FileNotFoundError, KeyError, zipfile.BadZipFile, OSError, ValueError):
        return None
    return manifest.get("site_release") or (manifest.get("retrieved") or "")[:10] or None


class IntegrityMismatch(Unavailable):
    """Bytes from the site do not have the hash its manifest gives for them."""


def default_cache_dir() -> Path:
    if os.environ.get("STOODFAST_HOME"):
        return Path(os.environ["STOODFAST_HOME"])
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return Path(base) / "stoodfast"


class Store:
    def __init__(self, mode: Optional[str] = None, base_url: Optional[str] = None,
                 cache_dir: Optional[os.PathLike] = None, snapshot: Optional[os.PathLike] = "bundled",
                 timeout: float = 20.0):
        self.mode = (mode or os.environ.get("STOODFAST_MODE") or "auto").lower()
        if self.mode not in ("auto", "offline", "live"):
            raise InvalidInput(f"mode must be auto, offline or live, not {self.mode!r}")
        self.base_url = (base_url or os.environ.get("STOODFAST_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        parts = urllib.parse.urlsplit(self.base_url)
        local = parts.hostname in ("127.0.0.1", "localhost", "::1")
        if parts.scheme != "https" and not (parts.scheme == "http" and local):
            raise InvalidInput("base URL must be https (plain http is accepted for localhost only)")
        self.cache_dir = Path(cache_dir) if cache_dir else default_cache_dir()
        self.timeout = timeout
        self.retries = 3                 # update: a file that fails to download is tried this many times more ...
        self.retry_pause = 0.7           # ... after this many seconds, doubling each time
        self._snapshot_arg = snapshot
        self._zip: Optional[zipfile.ZipFile] = None
        self._zip_manifest: Optional[dict] = None
        self._zip_tried = False
        self._manifest: Optional[dict] = None
        self._mem: dict = {}
        self._json: dict = {}
        self._lock = threading.RLock()
        self._opener = urllib.request.build_opener(_NoCrossHostRedirect())

    # ---- bundled snapshot -------------------------------------------------
    def _snapshot(self):
        if not self._zip_tried:
            self._zip_tried = True
            try:
                if self._snapshot_arg == "bundled":
                    raw = resources.files("stoodfast").joinpath("data/snapshot.zip").read_bytes()
                    self._zip = zipfile.ZipFile(io.BytesIO(raw))
                elif self._snapshot_arg:
                    self._zip = zipfile.ZipFile(self._snapshot_arg)
                if self._zip is not None:
                    self._zip_manifest = json.loads(self._zip.read("manifest.json"))
            except (FileNotFoundError, KeyError, zipfile.BadZipFile, OSError, ValueError):
                self._zip, self._zip_manifest = None, None
        return self._zip, self._zip_manifest

    def _from_snapshot(self, path: str) -> Optional[Doc]:
        z, man = self._snapshot()
        if z is None or path not in man.get("files", {}):
            return None
        with self._lock:
            data = z.read(path)
        entry = man["files"][path]
        return Doc(path, data, self._url(path), entry.get("sha256") or sha256(data),
                   entry.get("retrieved") or man.get("retrieved", "")[:10], "snapshot")

    # ---- local cache ------------------------------------------------------
    def _cache_manifest(self) -> dict:
        if self._manifest is None:
            try:
                self._manifest = json.loads((self.cache_dir / "manifest.json").read_text(encoding="utf-8"))
                if not isinstance(self._manifest.get("files"), dict):
                    raise ValueError
            except (OSError, ValueError, AttributeError):
                self._manifest = {"base_url": self.base_url, "files": {}}
        return self._manifest

    def _cache_file(self, path: str) -> Path:
        root = (self.cache_dir / "site").resolve()
        target = (root / check_path(path)).resolve()
        if root != target and root not in target.parents:
            raise InvalidInput("path escapes the cache directory")
        return target

    def _from_cache(self, path: str) -> Optional[Doc]:
        entry = self._cache_manifest()["files"].get(path)
        if not entry:
            return None
        try:
            data = self._cache_file(path).read_bytes()
        except OSError:
            return None
        if sha256(data) != entry.get("sha256"):
            return None                                          # a damaged or edited cache file is a miss
        return Doc(path, data, self._url(path), entry["sha256"], entry.get("retrieved", ""), "cache")

    def _to_cache(self, path: str, data: bytes, etag: str = "") -> None:
        try:
            target = self._cache_file(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + f".{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_bytes(data)
            os.replace(tmp, target)
            with self._lock:
                self._cache_manifest()["files"][path] = {"sha256": sha256(data), "bytes": len(data),
                                                         "retrieved": today(), "etag": etag}
        except OSError:
            pass                                                 # a read-only home is fine: memory only

    def save_manifest(self) -> None:
        with self._lock:
            try:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                tmp = self.cache_dir / f"manifest.json.{os.getpid()}.tmp"
                tmp.write_text(json.dumps(self._cache_manifest(), indent=1, sort_keys=True), encoding="utf-8")
                os.replace(tmp, self.cache_dir / "manifest.json")
            except OSError:
                pass

    # ---- live site --------------------------------------------------------
    def _url(self, path: str) -> str:
        if path.startswith("derived/"):
            return ""
        return f"{self.base_url}/{check_path(path)}"

    def _from_live(self, path: str, etag: str = "", expect_sha256: Optional[str] = None):
        """Returns a Doc, or 'unchanged' on a 304, or None when the site has no such file.
        Raises Unavailable when the site cannot be reached, and IntegrityMismatch when
        ``expect_sha256`` is given and the bytes received do not have that hash."""
        if path.startswith("derived/"):
            return None
        req = urllib.request.Request(self._url(path), headers={
            "User-Agent": f"stoodfast-python/{__version__}", "Accept": "application/json, text/plain;q=0.9"})
        if etag:
            req.add_header("If-None-Match", etag)
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                data = resp.read(MAX_BYTES + 1)
                if len(data) > MAX_BYTES:
                    raise Unavailable(f"{path} is larger than {MAX_BYTES} bytes; refused")
                new_etag = resp.headers.get("ETag", "") or ""
        except urllib.error.HTTPError as e:
            if e.code == 304:
                return "unchanged"
            if e.code in (404, 410):
                return None
            raise Unavailable(f"stoodfast.com answered HTTP {e.code} for {path}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise Unavailable(f"could not reach {self.base_url}: {getattr(e, 'reason', e)}",
                              hint="offline data is used when it is held; run 'stoodfast update' when online") from None
        if expect_sha256 and sha256(data) != expect_sha256:
            raise IntegrityMismatch(f"{path} does not match the SHA-256 in the site's manifest.json")
        if path.endswith(".json"):
            try:
                parse_json(data)
            except (ValueError, UnicodeDecodeError):
                raise Unavailable(f"{path} from the site is not valid JSON") from None
        self._to_cache(path, data, new_etag)
        return Doc(path, data, self._url(path), sha256(data), today(), "live")

    # ---- reading ----------------------------------------------------------
    def _local(self, path: str) -> Optional[Doc]:
        cached, snap = self._from_cache(path), self._from_snapshot(path)
        if cached and snap:
            return cached if cached.retrieved >= snap.retrieved else snap
        return cached or snap

    def read(self, path: str, live_on_miss: bool = True) -> Doc:
        """The document at ``path``; NotFound if no source has it."""
        check_path(path)
        with self._lock:
            if path in self._mem:
                return self._mem[path]
        doc: Optional[Doc] = None
        if path.startswith("derived/"):
            doc = self._local(path)                              # built locally: never on the site, whatever the mode
        elif self.mode == "live":
            local = self._local(path)
            try:
                etag = ""
                entry = self._cache_manifest()["files"].get(path)
                if local is not None and local.origin == "cache" and entry:
                    etag = entry.get("etag", "")
                got = self._from_live(path, etag)
                if got == "unchanged":
                    with self._lock:
                        self._cache_manifest()["files"][path]["retrieved"] = today()
                    doc = Doc(path, local.data, local.url, local.sha256, today(), "live")
                else:
                    doc = got
            except Unavailable:
                if local is None:
                    raise
                doc = local
        else:
            doc = self._local(path)
            if doc is None and self.mode == "auto" and live_on_miss:
                doc = self._from_live(path)
        if doc is None:
            raise NotFound(f"{path} is not in Stoodfast", hint="use search to find a formula id")
        with self._lock:
            self._mem[path] = doc
        return doc

    def read_json(self, path: str, live_on_miss: bool = True):
        doc = self.read(path, live_on_miss)
        with self._lock:
            if path not in self._json:
                self._json[path] = doc.json()
            return self._json[path], doc

    def try_json(self, path: str, live_on_miss: bool = False):
        """(object, Doc) or (None, None): for files the site may or may not serve."""
        try:
            return self.read_json(path, live_on_miss)
        except (NotFound, Unavailable, ValueError):
            return None, None

    def has_local(self, path: str) -> bool:
        return self._local(path) is not None

    # ---- state ------------------------------------------------------------
    def status(self) -> dict:
        _, man = self._snapshot()
        cache = self._cache_manifest()
        cached = [e.get("retrieved", "") for e in cache["files"].values()]
        return {
            "mode": self.mode,
            "base_url": self.base_url,
            "snapshot": ({"version": man.get("snapshot_version"), "site_release": man.get("site_release"),
                          "retrieved": man.get("retrieved"),
                          "site_generated": man.get("site_generated"), "files": len(man.get("files", {})),
                          "formulas": man.get("formulas")} if man else None),
            "cache": {"dir": str(self.cache_dir), "files": len(cached),
                      "newest": max(cached) if cached else None, "updated": cache.get("updated")},
        }

    # ---- update -----------------------------------------------------------
    def update(self, records: bool = True, workers: int = 8,
               progress: Optional[Callable[[str], None]] = None) -> dict:
        """Refresh the local cache from the live site.

        When the site publishes manifest.json (the SHA-256 of every data file), a file
        whose cached hash already matches is not requested at all, and every file that
        is fetched must match its hash there: bytes that do not are never cached.
        Without a manifest, conditional requests keep a second run cheap.
        Returns a summary."""
        say = progress or (lambda _msg: None)
        started = time.monotonic()
        changed, unchanged, absent, failed, mismatched = [], [], [], [], []
        site_hashes: dict = {}
        state = {"manifest_reloads": 0, "release": None, "verified": 0, "retried": 0}
        reasons: dict = {}               # why each failed file failed

        def load_site_manifest() -> None:
            try:
                got = self._from_live("manifest.json")
            except Unavailable:
                return
            if isinstance(got, Doc):
                try:
                    listing = got.json()
                    files = listing.get("files") or {}
                    site_hashes.clear()
                    site_hashes.update({p: v["sha256"] for p, v in files.items()
                                        if isinstance(v, dict) and isinstance(v.get("sha256"), str)
                                        and p not in VOLATILE_PATHS})
                    state["release"] = listing.get("release")
                except (ValueError, AttributeError, TypeError):
                    site_hashes.clear()

        def fetch(path: str) -> Optional[Doc]:
            entry = self._cache_manifest()["files"].get(path) or {}
            have = self._from_cache(path)
            want = site_hashes.get(path)
            if site_hashes and want is None and path not in VOLATILE_PATHS:
                absent.append(path)                              # the manifest lists every data file: this one is not served
                return None
            if want and have is not None and have.sha256 == want:
                with self._lock:
                    self._cache_manifest()["files"][path]["retrieved"] = today()
                    state["verified"] += 1
                unchanged.append(path)
                return Doc(path, have.data, have.url, have.sha256, today(), "cache")
            tries_left, attempt = self.retries, 0
            while True:
                attempt += 1
                try:
                    etag = entry.get("etag", "") if have and not want else ""
                    got = self._from_live(path, etag, expect_sha256=site_hashes.get(path))
                    break
                except IntegrityMismatch:
                    # The site may have been rebuilt since its manifest was read: read the manifest again, once.
                    with self._lock:
                        reload = state["manifest_reloads"] < 3
                        state["manifest_reloads"] += 1
                    if attempt == 1 and reload:
                        load_site_manifest()
                        continue
                    mismatched.append(path)
                    failed.append(path)
                    with self._lock:
                        reasons[path] = "its bytes do not match the site's manifest"
                    return None                                  # bytes that fail the check are never used
                except Unavailable as e:
                    if tries_left > 0:                           # a dropped connection or a busy server: wait, then again
                        time.sleep(self.retry_pause * 2 ** (self.retries - tries_left))
                        tries_left -= 1
                        with self._lock:
                            state["retried"] += 1
                        continue
                    with self._lock:
                        reasons[path] = e.message[:200]
                    failed.append(path)
                    return have
            if got == "unchanged":
                with self._lock:
                    self._cache_manifest()["files"][path]["retrieved"] = today()
                unchanged.append(path)
                return have
            if got is None:
                absent.append(path)
                return None
            if site_hashes.get(path):
                with self._lock:
                    state["verified"] += 1
            (unchanged if have is not None and have.sha256 == got.sha256 else changed).append(path)
            return got

        def fetch_all(paths: list, label: str) -> None:
            if not paths:
                return
            say(f"fetching {len(paths)} {label}")
            with ThreadPoolExecutor(max_workers=max(1, min(workers, 16))) as pool:
                list(pool.map(fetch, paths))

        load_site_manifest()
        for p in CORE_PATHS:
            if fetch(p) is None and p in failed:
                raise Unavailable(f"could not fetch {p} from {self.base_url}", hint="check the connection and retry")
        if self._from_cache("formulas/catalog.json") is None:
            raise Unavailable(f"{self.base_url} serves no formulas/catalog.json")

        # Older flat index files (one file per index), read whatever their shape.
        present = {name: path for name, path in OPTIONAL_INDEXES.items() if fetch(path) is not None}
        with self._lock:
            self._cache_manifest()["site_indexes"] = present

        # Audited claims: the index (one file, or a file that lists its parts), the word index that
        # finds an audit by its name, then one small file per claim.
        def with_parts(path: str) -> list:
            """The file and the parts it lists, as documents that were fetched."""
            main = fetch(path)
            if main is None:
                return []
            docs = [main]
            folder, stem = path.rsplit("/", 1)[0], path.rsplit("/", 1)[1][:-len(".json")]
            try:
                listed = main.json().get("parts") or []
            except (ValueError, AttributeError):
                listed = []
            names = [str(p.get("url", "")).rsplit("/", 1)[-1] for p in listed if isinstance(p, dict)]
            wanted = [f"{folder}/{n}" for n in names if re.fullmatch(re.escape(stem) + r"\.[0-9]{1,3}\.json", n)]
            fetch_all(wanted, f"parts of {path}")
            return docs + [d for d in (self._from_cache(p) for p in wanted) if d is not None]

        claim_ids = []
        for doc in with_parts("claims/index.json"):
            try:
                claim_ids += [c for c in (doc.json().get("claims") or {}) if ID_RE.match(c) and c not in claim_ids]
            except (ValueError, AttributeError):
                continue
        with_parts("claims/words.json")
        fetch_all([f"claims/{c}.json" for c in claim_ids], "audited claims")

        # Names that find formulas: two-letter shards, the long ones split into parts.
        alias_paths: list = []
        names_index = self._from_cache("formulas/aliases.json")
        shards = []
        if names_index is not None:
            try:
                listing = names_index.json()
                shards = [x for x in (listing.get("shards") or []) if isinstance(x, str) and re.fullmatch(r"[a-z0-9]{1,2}", x)]
            except (ValueError, AttributeError):
                shards = []
        first = [f"formulas/aliases/{x}.json" for x in shards]
        fetch_all(first, "name index files")
        parts = []
        for path in first:
            doc = self._from_cache(path)
            if doc is None:
                continue
            alias_paths.append(path)
            try:
                for part in doc.json().get("parts") or []:
                    name = str(part.get("url", "")).rsplit("/", 1)[-1]
                    if re.fullmatch(r"[a-z0-9]{1,2}\.[0-9]{1,3}\.json", name):
                        parts.append(f"formulas/aliases/{name}")
            except (ValueError, AttributeError):
                continue
        fetch_all(parts, "name index parts")
        alias_paths += [p for p in parts if self._from_cache(p) is not None]

        # Words that find formulas (the site's keyword index): the same lists the hosted connector searches,
        # so a search answers the same way offline. Two-letter files, the long ones split into parts.
        word_listing = fetch("formulas/keywords/index.json")
        word_shards = []
        if word_listing is not None:
            try:
                word_shards = [x for x in (word_listing.json().get("shards") or [])
                               if isinstance(x, str) and re.fullmatch(r"[a-z0-9]{1,2}", x)]
            except (ValueError, AttributeError):
                word_shards = []
        word_files = [f"formulas/keywords/{x}.json" for x in word_shards]
        fetch_all(word_files, "word index files")
        word_parts = []
        for path in word_files:
            doc = self._from_cache(path)
            if doc is None:
                continue
            try:
                for part in doc.json().get("parts") or []:
                    name = str(part.get("url", "")).rsplit("/", 1)[-1]
                    if re.fullmatch(r"[a-z0-9]{1,2}\.[0-9]{1,3}\.json", name):
                        word_parts.append(f"formulas/keywords/{name}")
            except (ValueError, AttributeError):
                continue
        fetch_all(word_parts, "word index parts")

        catalog = self._from_cache("formulas/catalog.json").json()
        ids = [i for i in catalog.get("formulas", {}) if ID_RE.match(i)]
        if records:
            fetch_all([f"formulas/{i}.json" for i in ids], "formula records")
        self._mem.clear()
        self._json.clear()
        from .derive import build_derived                 # late import: derive reads through this store
        mode, self.mode = self.mode, "offline"            # derive from what was just fetched and checked: no second request
        try:
            derived = build_derived(self, ids, fetch_pure=lambda i: fetch(f"formulas/pure/{i}.json"), say=say,
                                    alias_paths=alias_paths)
        finally:
            self.mode = mode
        with self._lock:
            man = self._cache_manifest()
            man["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            man["base_url"] = self.base_url
            man["site_release"] = state["release"]
        self.save_manifest()
        self._mem.clear()
        self._json.clear()
        return {"formulas": len(ids), "claims": len(claim_ids), "changed": len(changed), "unchanged": len(unchanged),
                "absent": sorted(absent), "failed": sorted(set(failed)), "failed_count": len(set(failed)),
                "failed_why": {p: reasons.get(p, "") for p in sorted(set(failed))}, "retries": state["retried"],
                "integrity": {"manifest": bool(site_hashes), "site_release": state["release"],
                              "files_verified": state["verified"], "mismatched": sorted(mismatched)},
                "site_indexes": present, "derived": derived, "seconds": round(time.monotonic() - started, 1),
                "cache_dir": str(self.cache_dir), "retrieved": today()}

    def write_derived(self, name: str, obj) -> None:
        data = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        self._to_cache(f"derived/{name}.json", data)
