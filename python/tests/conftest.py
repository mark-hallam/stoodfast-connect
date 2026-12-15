"""Shared fixtures. Nothing here touches the network: 'live' tests talk to a local
HTTP server that serves spec/fixtures/site as if it were stoodfast.com."""
from __future__ import annotations

import hashlib
import os
import http.server
import shutil
import threading
from pathlib import Path

import pytest

import stoodfast
from stoodfast import Library, Store

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "spec" / "fixtures"


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch, request):
    monkeypatch.setenv("STOODFAST_HOME", str(tmp_path / "home"))
    # The suite tests the mpmath calculator whether or not python-flint is installed; a test marked `arb` tests the
    # proven-digits calculator (and is skipped without python-flint).
    if request.node.get_closest_marker("arb"):
        if not stoodfast.proven.available():
            pytest.skip("python-flint is not installed")
        monkeypatch.delenv("STOODFAST_BACKEND", raising=False)
    else:
        monkeypatch.setenv("STOODFAST_BACKEND", "mpmath")
    monkeypatch.delenv("STOODFAST_MODE", raising=False)
    monkeypatch.delenv("STOODFAST_BASE_URL", raising=False)
    stoodfast._default = None
    yield
    stoodfast._default = None


class _Site:
    def __init__(self, root: Path):
        self.root = root
        self.requests = []
        self.not_modified = 0
        self.failures = {}               # path -> how many more requests for it are answered 503
        site = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                site.requests.append(self.path)
                if site.failures.get(self.path, 0) > 0:
                    site.failures[self.path] -= 1
                    self.send_response(503)
                    self.end_headers()
                    return
                if self.path.startswith("/redirect-out/"):
                    self.send_response(302)
                    self.send_header("Location", "http://example.invalid/steal")
                    self.end_headers()
                    return
                target = (site.root / self.path.lstrip("/")).resolve()
                if site.root.resolve() not in target.parents or not target.is_file():
                    self.send_response(404)
                    self.end_headers()
                    return
                data = target.read_bytes()
                etag = '"' + hashlib.sha256(data).hexdigest()[:16] + '"'
                if self.headers.get("If-None-Match") == etag:
                    site.not_modified += 1
                    self.send_response(304)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json" if target.suffix == ".json" else "text/plain")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("ETag", etag)
                self.end_headers()
                self.wfile.write(data)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def site(tmp_path):
    """A writable copy of the fixture site, served on localhost."""
    root = tmp_path / "site"
    shutil.copytree(FIXTURES / "site", root)
    s = _Site(root)
    yield s
    s.close()


def _updated_cache(folder: Path, overlay: Path = None) -> Path:
    """A cache filled by one `update` from a served copy of the fixture site (with an overlay laid over it, if given)."""
    root = folder / "site"
    # STOODFAST_TEST_SITE: a whole build of the site to serve in place of the fixture cut, to run the conformance
    # cases against it (python -m pytest python/tests/test_conformance.py)
    whole = os.environ.get("STOODFAST_TEST_SITE")
    if overlay is not None and overlay.name in ("exact-inputs", "float-inputs"):
        whole = None                                            # these records are laid over the cut: a whole site's manifest would refuse them
    shutil.copytree(whole or FIXTURES / "site", root)
    if overlay is not None and not whole:                       # a whole build is served as it is
        shutil.copytree(overlay, root, dirs_exist_ok=True)
    server = _Site(root)
    try:
        Store(mode="live", base_url=server.url, cache_dir=folder / "cache", snapshot=None).update()
    finally:
        server.close()
    return folder / "cache"


@pytest.fixture(scope="session")
def _fixture_cache(tmp_path_factory):
    return _updated_cache(tmp_path_factory.mktemp("fixture-site"))


@pytest.fixture(scope="session")
def _as_written_cache(tmp_path_factory):
    return _updated_cache(tmp_path_factory.mktemp("fixture-site-as-written"), FIXTURES / "exact-as-written")


def _library_over(cache: Path, tmp_path: Path) -> Library:
    """A Library over its own copy of an updated cache: offline from here on, and citing the real site."""
    own = tmp_path / "cache"
    own.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(cache, own)
    return Library(Store(mode="offline", base_url="https://stoodfast.com", cache_dir=own, snapshot=None))


@pytest.fixture(scope="session")
def _shape_caches(tmp_path_factory):
    return {name: _updated_cache(tmp_path_factory.mktemp("fixture-site-" + name), FIXTURES / name) for name in ("exact-inputs", "float-inputs")}


@pytest.fixture()
def shape_libs(_shape_caches, tmp_path):
    """The fixture site with a few records in each shape of test values: {"exact-inputs": Library, "float-inputs": Library}."""
    return {name: _library_over(cache, tmp_path / name) for name, cache in _shape_caches.items()}


@pytest.fixture()
def as_written_lib(_as_written_cache, tmp_path):
    """The same, from the fixture site with the status wording "exact as written" (spec/fixtures/exact-as-written)."""
    return _library_over(_as_written_cache, tmp_path)


@pytest.fixture()
def fixture_lib(_fixture_cache, tmp_path):
    """A Library that has updated itself from the fixture site (so derived indexes exist). The update runs once per
    session; each test gets its own copy of the result."""
    return _library_over(_fixture_cache, tmp_path)


@pytest.fixture(scope="session")
def _snapshot_lib(tmp_path_factory):
    from importlib import resources
    if not resources.files("stoodfast").joinpath("data/snapshot.zip").is_file():
        pytest.fail("The offline snapshot is a generated file and is not kept in the repository. Build it once with: "
                    "python scripts/build_snapshot.py (about 3 minutes, reads stoodfast.com).", pytrace=False)
    return Library(Store(mode="offline", cache_dir=tmp_path_factory.mktemp("empty-cache")))


@pytest.fixture()
def lib(_snapshot_lib):
    """A Library over the bundled snapshot, offline."""
    return _snapshot_lib


def put_record(library: Library, record: dict) -> None:
    """Plant a record in a library's cache, as if the site had served it."""
    import json
    library.store._to_cache(f"formulas/{record['id']}.json", json.dumps(record).encode("utf-8"))
    library.store._mem.clear()
    library.store._json.clear()
