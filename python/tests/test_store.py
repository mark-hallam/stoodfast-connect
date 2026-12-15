"""The store: snapshot, cache, live site (a local server), update, and its guards."""
from __future__ import annotations

import json

import pytest

from stoodfast import InvalidInput, Library, NotFound, Store, Unavailable
from stoodfast.store import check_path, sha256


@pytest.mark.parametrize("path", ["../secret.json", "formulas/../../x.json", "/etc/passwd", "formulas//x.json", "formulas/x.html",
                                  "formulas/x.json?y=1", "formulas/X.json", "http://evil.example/x.json", "formulas/a/b/c.json",
                                  "formulas/x.json\x00", "formulas\\x.json", "", "formulas/.json", "derived/../x.json", 5, None])
def test_paths_outside_the_site_layout_are_refused(path):
    with pytest.raises(InvalidInput):
        check_path(path)


def test_known_paths_are_accepted():
    for path in ("llms.txt", "stoodfast.json", "formulas/catalog.json", "formulas/hall-factor.json", "formulas/pure/hall-factor.json",
                 "formulas/fields/atmospheric-physics.json", "published-claims.json", "published-claims/cooper-jacob.json"):
        assert check_path(path) == path


def test_base_url_must_be_https_or_localhost(tmp_path):
    for bad in ("http://stoodfast.com", "ftp://stoodfast.com", "file:///etc", "http://169.254.169.254", "javascript:alert(1)"):
        with pytest.raises(InvalidInput):
            Store(base_url=bad, cache_dir=tmp_path)
    Store(base_url="http://127.0.0.1:9", cache_dir=tmp_path)
    with pytest.raises(InvalidInput):
        Store(mode="yolo", cache_dir=tmp_path)


def test_offline_mode_reads_the_snapshot_and_never_the_network(tmp_path):
    store = Store(mode="offline", base_url="http://127.0.0.1:9", cache_dir=tmp_path)      # port 9: nothing listens
    record, doc = store.read_json("formulas/hall-factor.json")
    assert record["id"] == "hall-factor" and doc.origin == "snapshot" and doc.sha256 == sha256(doc.data)
    assert doc.url == "http://127.0.0.1:9/formulas/hall-factor.json"
    with pytest.raises(NotFound):
        store.read("formulas/not-in-the-snapshot.json")


def test_snapshot_manifest_hashes_match_its_files(tmp_path):
    store = Store(mode="offline", cache_dir=tmp_path)
    z, man = store._snapshot()
    assert man["license"]["spdx"] == "CC-BY-4.0" and "Stoodfast (stoodfast.com), by Mark Hallam" in z.read("LICENSE-DATA.txt").decode()
    names = sorted(man["files"])
    assert len(names) >= 1360
    for name in names[:40] + names[-40:] + ["formulas/catalog.json", "published-claims.json"]:
        assert sha256(z.read(name)) == man["files"][name]["sha256"], name


def test_live_mode_falls_back_to_local_data_when_the_site_is_down(tmp_path):
    store = Store(mode="live", base_url="http://127.0.0.1:9", cache_dir=tmp_path, timeout=2)
    _record, doc = store.read_json("formulas/kepler.json")
    assert doc.origin == "snapshot"
    with pytest.raises(Unavailable):
        Store(mode="live", base_url="http://127.0.0.1:9", cache_dir=tmp_path, snapshot=None, timeout=2).read("formulas/kepler.json")


def test_update_fetches_once_then_uses_conditional_requests(site, tmp_path):
    store = Store(mode="live", base_url=site.url, cache_dir=tmp_path / "cache", snapshot=None)
    first = store.update()
    records = len(list((site.root / "formulas").glob("*.json"))) - 4       # less catalog, graph, aliases and lookup
    assert first["formulas"] == records and first["failed_count"] == 0 and first["changed"] > records
    assert first["derived"]["constants"] >= 3 and first["derived"]["search_documents"] == records
    assert first["derived"]["names"] > 50 and first["claims"] == 142       # the site's name index and audits were read
    assert "formulas/symbols.json" in first["absent"]
    assert first["integrity"] == {"manifest": False, "site_release": None, "files_verified": 0, "mismatched": []}
    manifest = json.loads((tmp_path / "cache" / "manifest.json").read_text())
    assert manifest["files"]["formulas/hall-factor.json"]["sha256"] == sha256((site.root / "formulas/hall-factor.json").read_bytes())
    before = site.not_modified
    second = Store(mode="live", base_url=site.url, cache_dir=tmp_path / "cache", snapshot=None).update()
    assert second["changed"] == 0 and site.not_modified - before >= records     # 304 answers, no bodies
    # a changed record is picked up, and its hash changes with it
    target = site.root / "formulas/kepler.json"
    record = json.loads(target.read_text())
    record["title"] = "Planetary orbits (revised)"
    target.write_text(json.dumps(record))
    third_store = Store(mode="live", base_url=site.url, cache_dir=tmp_path / "cache", snapshot=None)
    assert third_store.update()["changed"] == 1
    third_store.mode = "offline"
    r = Library(third_store).run("get_formula", {"id": "kepler"})
    assert r["data"]["title"] == "Planetary orbits (revised)" and r["citation"]["origin"] == "cache"
    assert r["citation"]["content_sha256"] == sha256(target.read_bytes())


def test_auto_mode_fetches_a_record_it_does_not_hold_and_caches_it(site, tmp_path):
    store = Store(mode="auto", base_url=site.url, cache_dir=tmp_path / "cache", snapshot=None)
    _rec, doc = store.read_json("formulas/kepler.json")
    assert doc.origin == "live"
    again = Store(mode="offline", base_url=site.url, cache_dir=tmp_path / "cache", snapshot=None)
    store.save_manifest()
    assert again.read("formulas/kepler.json").origin == "cache"
    with pytest.raises(NotFound):
        store.read("formulas/never-existed.json")


def test_a_tampered_cache_file_is_ignored(site, tmp_path):
    store = Store(mode="live", base_url=site.url, cache_dir=tmp_path / "cache", snapshot=None)
    store.update()
    victim = tmp_path / "cache" / "site" / "formulas" / "kepler.json"
    victim.write_text('{"id": "kepler", "title": "tampered"}')
    offline = Store(mode="offline", cache_dir=tmp_path / "cache", snapshot=None)
    with pytest.raises(NotFound):
        offline.read("formulas/kepler.json")                       # hash mismatch: treated as not held
    with_snapshot = Store(mode="offline", cache_dir=tmp_path / "cache")
    assert with_snapshot.read_json("formulas/kepler.json")[0]["title"] == "Planetary orbits"


def test_redirects_to_another_host_are_refused(site, tmp_path):
    store = Store(mode="live", base_url=site.url + "/redirect-out", cache_dir=tmp_path / "cache", snapshot=None)
    with pytest.raises((Unavailable, NotFound)):
        store.read("formulas/kepler.json")


def test_invalid_json_from_the_site_is_not_cached(site, tmp_path):
    (site.root / "formulas" / "kepler.json").write_text("<html>not json</html>")
    store = Store(mode="live", base_url=site.url, cache_dir=tmp_path / "cache", snapshot=None)
    with pytest.raises(Unavailable):
        store.read("formulas/kepler.json")
    assert not (tmp_path / "cache" / "site" / "formulas" / "kepler.json").exists()


def test_a_read_only_home_is_not_fatal(site, tmp_path):
    blocked = tmp_path / "file-not-dir"
    blocked.write_text("x")
    store = Store(mode="auto", base_url=site.url, cache_dir=blocked / "cache", snapshot=None)
    assert store.read_json("formulas/kepler.json")[0]["id"] == "kepler"


def test_live_mode_still_uses_the_locally_derived_indexes(site, tmp_path):
    """Symbols, aliases and constants are derived locally; reading the site first must not lose them."""
    store = Store(mode="live", base_url=site.url, cache_dir=tmp_path / "cache", snapshot=None)
    store.update()
    live = Library(Store(mode="live", base_url=site.url, cache_dir=tmp_path / "cache", snapshot=None))
    assert live.run("search_formulas", {"symbol": "r_H"})["data"]["results"][0]["id"] == "hall-factor"
    assert live.run("search_formulas", {"query": "Moody"})["data"]["results"][0]["id"] == "colebrook-friction-factor"
    value = live.run("evaluate_formula", {"id": "kepler", "inputs": {"a": 1e8, "M": 1e24, "m": 1e18}, "digits": 10})
    assert value["ok"] and value["citation"]["origin"] == "live" and value["data"]["constants"] == {"G": "6.67430e-11"}
    with_snapshot = Library(Store(mode="live", base_url="http://127.0.0.1:9", cache_dir=tmp_path / "other", timeout=2))
    assert with_snapshot.run("search_formulas", {"query": "Moody"})["data"]["results"][0]["id"] == "colebrook-friction-factor"


def _manifest_for(root) -> dict:
    files = {}
    for path in root.rglob("*"):
        if path.is_file() and path.name != "manifest.json":
            data = path.read_bytes()
            files[path.relative_to(root).as_posix()] = {"bytes": len(data), "sha256": sha256(data)}
    return {"release": "2026-12-14", "algorithm": "sha256", "files": files}


def test_update_checks_every_file_against_the_sites_manifest(site, tmp_path):
    (site.root / "manifest.json").write_text(json.dumps(_manifest_for(site.root)))
    store = Store(mode="live", base_url=site.url, cache_dir=tmp_path / "cache", snapshot=None)
    first = store.update()
    assert first["integrity"]["manifest"] is True and first["integrity"]["site_release"] == "2026-12-14"
    assert first["integrity"]["files_verified"] > 50 and first["integrity"]["mismatched"] == [] and first["failed_count"] == 0
    # a second run asks only for the manifest and the files that carry the build time: everything else matches by hash
    asked_before = len(site.requests)
    second = Store(mode="live", base_url=site.url, cache_dir=tmp_path / "cache", snapshot=None).update()
    asked = site.requests[asked_before:]
    assert second["changed"] == 0 and not [p for p in asked if p.startswith("/formulas/hall-factor") or p.startswith("/claims/")]
    assert len(asked) < 20


def test_a_file_that_does_not_match_the_manifest_is_never_used(site, tmp_path):
    manifest = _manifest_for(site.root)
    (site.root / "manifest.json").write_text(json.dumps(manifest))
    target = site.root / "formulas" / "kepler.json"
    record = json.loads(target.read_text())
    record["title"] = "Tampered in transit"
    target.write_text(json.dumps(record))                         # the file changes; the manifest still has the old hash
    store = Store(mode="live", base_url=site.url, cache_dir=tmp_path / "cache", snapshot=None)
    summary = store.update()
    assert summary["integrity"]["mismatched"] == ["formulas/kepler.json"] and summary["failed_count"] == 1
    assert not (tmp_path / "cache" / "site" / "formulas" / "kepler.json").exists()
    store.mode = "offline"
    assert Library(store).run("get_formula", {"id": "kepler"})["error"]["code"] == "not_found"
    assert Library(store).run("get_formula", {"id": "hall-factor"})["ok"]


def test_a_failed_download_is_tried_three_times_more_and_then_named(site, tmp_path, capsys, monkeypatch):
    store = Store(mode="live", base_url=site.url, cache_dir=tmp_path / "cache", snapshot=None)
    store.retry_pause = 0.0
    site.failures = {"/formulas/kepler.json": 3, "/formulas/hall-factor.json": 99}
    summary = store.update()
    # three failures, then the file: fetched on the fourth try
    assert site.requests.count("/formulas/kepler.json") == 4 and "formulas/kepler.json" not in summary["failed"]
    # a file that keeps failing is asked for four times, then counted, by name and with the reason
    assert site.requests.count("/formulas/hall-factor.json") == 4
    assert summary["failed"] == ["formulas/hall-factor.json"] and summary["failed_count"] == 1 and summary["retries"] >= 6
    assert "503" in summary["failed_why"]["formulas/hall-factor.json"]
    from stoodfast import cli
    text = cli.failed_files_text(summary)
    assert "1 file failed to download" in text and "formulas/hall-factor.json" in text
    # the command line names it too
    site.failures = {"/formulas/hall-factor.json": 99}
    monkeypatch.setenv("STOODFAST_BASE_URL", site.url)
    monkeypatch.setattr(Store, "retry_pause", 0.0, raising=False)
    monkeypatch.setattr(Store, "__init__", _quick_retries(Store.__init__))
    assert cli.main(["update", "--live"]) == 1
    assert "formulas/hall-factor.json" in capsys.readouterr().err


def _quick_retries(init):
    def wrapped(self, *args, **kwargs):
        init(self, *args, **kwargs)
        self.retry_pause = 0.0
    return wrapped


def test_a_record_with_a_bare_infinity_is_read_and_results_stay_strict_json(lib):
    """The site has served a record with "largest_error": Infinity, which JSON forbids."""
    from stoodfast.store import parse_json
    assert parse_json(b'{"a": Infinity, "b": [-Infinity, NaN, 1]}') == {"a": None, "b": [None, None, 1]}
    for action, args in (("get_formula", {"id": "seebeck-mass", "detail": "full"}), ("get_accuracy", {"id": "seebeck-mass"})):
        result = lib.run(action, args)
        assert result["ok"]
        json.loads(json.dumps(result, allow_nan=False))
