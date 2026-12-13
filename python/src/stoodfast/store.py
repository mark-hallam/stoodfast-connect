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
CORE_PATHS = ("stoodfast.json", "llms.txt", "formulas/catalog.json", "formulas/graph.json", "published-claims.json")
OPTIONAL_INDEXES = {"aliases": "formulas/aliases.json", "symbols": "formulas/symbols.json",
                    "quantities": "formulas/quantities.json"}
# Paths this client will ever read. Anything else is refused before a URL or file path is built.
_PATH_RE = re.compile(
    r"^(?:[a-z0-9][a-z0-9-]{0,127}\.(?:json|txt)"
    r"|(?:formulas|formulas/pure|formulas/fields|published-claims|claims|agents|verify|derived)/[a-z0-9][a-z0-9-]{0,127}\.(?:json|txt))$")


def check_path(path: str) -> str:
    if not isinstance(path, str) or not _PATH_RE.match(path):
        raise InvalidInput(f"path {str(path)[:80]!r} is not a Stoodfast document path")
    return path


def today() -> str:
    """Today's date in UTC: the 'retrieved' date of everything fetched now."""
    return datetime.now(timezone.utc).date().isoformat()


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
        return json.loads(self.data.decode("utf-8"))

    def text(self) -> str:
        return self.data.decode("utf-8")


class _NoCrossHostRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
        if (old.scheme, old.netloc) != (new.scheme, new.netloc):
            raise urllib.error.HTTPError(newurl, code, "redirect to another host refused", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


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

    def _from_live(self, path: str, etag: str = ""):
        """Returns a Doc, or 'unchanged' on a 304, or None when the site has no such file.
        Raises Unavailable when the site cannot be reached."""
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
        if path.endswith(".json"):
            try:
                json.loads(data.decode("utf-8"))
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
            "snapshot": ({"version": man.get("snapshot_version"), "retrieved": man.get("retrieved"),
                          "site_generated": man.get("site_generated"), "files": len(man.get("files", {})),
                          "formulas": man.get("formulas")} if man else None),
            "cache": {"dir": str(self.cache_dir), "files": len(cached),
                      "newest": max(cached) if cached else None, "updated": cache.get("updated")},
        }

    # ---- update -----------------------------------------------------------
    def update(self, records: bool = True, workers: int = 8,
               progress: Optional[Callable[[str], None]] = None) -> dict:
        """Refresh the local cache from the live site. Conditional requests, so a
        second run mostly gets 'not modified' answers. Returns a summary."""
        say = progress or (lambda _msg: None)
        started = time.monotonic()
        changed, unchanged, absent, failed = [], [], [], []

        def fetch(path: str) -> Optional[Doc]:
            entry = self._cache_manifest()["files"].get(path) or {}
            have = self._from_cache(path)
            try:
                got = self._from_live(path, entry.get("etag", "") if have else "")
            except Unavailable:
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
            (unchanged if have is not None and have.sha256 == got.sha256 else changed).append(path)
            return got

        for p in CORE_PATHS:
            if fetch(p) is None and p in failed:
                raise Unavailable(f"could not fetch {p} from {self.base_url}", hint="check the connection and retry")
        site = self._from_cache("stoodfast.json")
        optional = dict(OPTIONAL_INDEXES)
        if site:
            for key, value in (site.json().get("resources") or {}).items():
                for name in OPTIONAL_INDEXES:
                    if name[:-1] in key.lower() and isinstance(value, str) and _PATH_RE.match(value):
                        optional[name] = value
        present = {name: path for name, path in optional.items() if fetch(path) is not None}
        with self._lock:
            self._cache_manifest()["site_indexes"] = present
        catalog = self._from_cache("formulas/catalog.json").json()
        ids = [i for i in catalog.get("formulas", {}) if re.match(r"^[a-z0-9][a-z0-9-]{0,127}$", i)]
        if records:
            say(f"fetching {len(ids)} formula records")
            done = [0]

            def one(i):
                fetch(f"formulas/{i}.json")
                done[0] += 1
                if done[0] % 200 == 0:
                    say(f"  {done[0]} of {len(ids)}")
            with ThreadPoolExecutor(max_workers=max(1, min(workers, 16))) as pool:
                list(pool.map(one, ids))
        self._mem.clear()
        self._json.clear()
        from .derive import build_derived                 # late import: derive reads through this store
        derived = build_derived(self, ids, fetch_pure=lambda i: fetch(f"formulas/pure/{i}.json"), say=say)
        with self._lock:
            man = self._cache_manifest()
            man["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            man["base_url"] = self.base_url
        self.save_manifest()
        self._mem.clear()
        self._json.clear()
        return {"formulas": len(ids), "changed": len(changed), "unchanged": len(unchanged),
                "absent": sorted(absent), "failed": sorted(failed)[:20], "failed_count": len(failed),
                "site_indexes": present, "derived": derived, "seconds": round(time.monotonic() - started, 1),
                "cache_dir": str(self.cache_dir), "retrieved": today()}

    def write_derived(self, name: str, obj) -> None:
        data = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        self._to_cache(f"derived/{name}.json", data)
