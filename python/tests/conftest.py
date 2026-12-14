"""Shared fixtures. Nothing here touches the network: 'live' tests talk to a local
HTTP server that serves spec/fixtures/site as if it were stoodfast.com."""
from __future__ import annotations

import hashlib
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
def _isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("STOODFAST_HOME", str(tmp_path / "home"))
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
        site = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                site.requests.append(self.path)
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


@pytest.fixture()
def fixture_lib(site, tmp_path):
    """A Library that has updated itself from the fixture site (so derived indexes exist)."""
    store = Store(mode="live", base_url=site.url, cache_dir=tmp_path / "cache", snapshot=None)
    store.update()
    store.mode = "offline"                            # from here on: the cache only, never the network
    store.base_url = "https://stoodfast.com"          # citations name the real site, as in production
    return Library(store)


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
