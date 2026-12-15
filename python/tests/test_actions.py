"""The action layer over the bundled snapshot (the whole library, offline)."""
from __future__ import annotations

import json
import shutil

import pytest

import stoodfast
from stoodfast import Library, Store
from stoodfast.accuracy import accuracy_of, normalise_status
from stoodfast.index import normalize_site_index, symbol_key, tokens

from conftest import FIXTURES, ROOT, put_record


def ids(result):
    return [r["id"] for r in result["data"]["results"]]


def test_package_spec_is_the_shared_spec():
    for name in ("actions.json", "constants.json"):
        assert (ROOT / "spec" / name).read_bytes() == (ROOT / "python/src/stoodfast/data" / name).read_bytes(), \
            f"python/src/stoodfast/data/{name} is out of date: run scripts/sync_spec.py"


def test_snapshot_holds_the_whole_library(lib):
    info = lib.info()
    assert info["formulas"] >= 1360 and info["mode"] == "offline"
    assert info["snapshot"]["files"] >= info["formulas"]
    assert info["license"]["data"]["spdx"] == "CC-BY-4.0"
    assert len(info["constants"]) >= 15


@pytest.mark.parametrize("query,expected", [
    ("hall factor", "hall-factor"),                     # name
    ("Colebrook", "colebrook-friction-factor"),         # eponym in the title
    ("Moody", "colebrook-friction-factor"),             # eponym only in the lineage
    ("Swamee Jain", "colebrook-friction-factor"),       # alias: the formula in use
    ("r_H", "hall-factor"),                             # symbol
    ("friction factor pipe", "colebrook-friction-factor"),   # what it computes
    ("hall-factor", "hall-factor"),                     # the id itself
    ("Planetary orbits", "kepler"),                     # exact title
])
def test_search_finds_by_name_alias_symbol_and_quantity(lib, query, expected):
    assert ids(lib.run("search_formulas", {"query": query}))[0] == expected


def test_search_filters(lib):
    by_symbol = lib.run("search_formulas", {"symbol": "r_H"})
    assert "hall-factor" in ids(by_symbol) and by_symbol["data"]["results"][0]["matched_symbol"] == "r_H"
    assert "hall-factor" not in ids(lib.run("search_formulas", {"symbol": "zz_not_a_symbol", "query": "hall"}))
    acoustics = lib.run("search_formulas", {"field": "Acoustics", "query": "piston", "limit": 15})
    assert acoustics["data"]["count"] >= 2 and all("acoustics" in r["fields"] for r in acoustics["data"]["results"])
    proven = lib.run("search_formulas", {"status": "proven", "limit": 15})
    assert proven["data"]["total"] >= 7 and all(h["accuracy"]["status"] == "proven" for h in proven["data"]["results"])
    assert "hall-factor" in ids(lib.run("search_formulas", {"query": "hall factor", "status": "proven"}))
    reported = lib.run("search_formulas", {"status": "reported", "limit": 15})
    assert all(r["accuracy"]["status"] == "reported" for r in reported["data"]["results"]) and reported["data"]["total"] >= 1
    quantity = lib.run("search_formulas", {"quantity": "friction factor", "limit": 15})
    assert "colebrook-friction-factor" in ids(quantity)
    page2 = lib.run("search_formulas", {"query": "temperature", "limit": 5, "offset": 5})
    page1 = lib.run("search_formulas", {"query": "temperature", "limit": 5})
    assert not set(ids(page1)) & set(ids(page2)) and page1["data"]["total"] == page2["data"]["total"]


def test_search_returns_only_formulas_that_match_every_word(lib):
    """The whole library, offline, by the site's own word lists: a partial match is never a result."""
    r = lib.run("search_formulas", {"query": "stefan boltzmann zzqx"})["data"]
    assert r["results"] == [] and r["total"] == 0 and r["note"].startswith("Not in the Stoodfast library")
    assert r["unmatched_words"] == ["zzqx"] and r["index"] == "site index files"
    assert r["near_matches"] and all(0.5 <= n["coverage"] < 1 and n["missing_words"] == ["zzqx"] for n in r["near_matches"])
    for query in ("Black-Scholes option price", "zzqxv nonexistent formula", "qqqqzzzz xxxyyy", "of the", "Colbrook friction factor"):
        d = lib.run("search_formulas", {"query": query})["data"]
        assert d["results"] == [] and d["count"] == 0 and d["note"].startswith("Not in the Stoodfast library"), query
    assert "near_matches" not in lib.run("search_formulas", {"query": "zzqxv nonexistent formula"})["data"]
    found = lib.run("search_formulas", {"query": "Colebrook friction factor"})["data"]
    assert found["results"][0]["id"] == "colebrook-friction-factor" and all(h["coverage"] == 1 for h in found["results"])
    assert "near_matches" not in found and "note" not in found
    assert lib.run("search_formulas", {"query": "Colebrook zzqxv", "field": "fluids"})["data"]["results"] == []
    # every result of a several-word query is listed under every one of its words
    for query in ("friction factor", "black body radiation", "thermal conductivity", "Seebeck coefficient"):
        d = lib.run("search_formulas", {"query": query, "limit": 15})["data"]
        assert d["count"] >= 1, query
        words = [w for w in query.lower().split()]
        for h in d["results"]:
            listed = [h["id"] in (lib._site_words(w) or lib._site_words(w.rstrip("s"))) for w in words]
            joined = any(h["id"] in lib._site_words(a + b) for a, b in zip(words, words[1:]))
            named = h["id"] in (lib._index().names.get(query.lower()) or [])
            assert all(listed) or joined or named, (query, h["id"])


def test_without_the_sites_word_lists_search_is_just_as_strict(fixture_lib):
    """An older cache has no word index: the package's own index is used, with the same rule."""
    import shutil
    shutil.rmtree(fixture_lib.store.cache_dir / "site" / "formulas" / "keywords")
    fixture_lib.store._mem.clear()
    fixture_lib.store._json.clear()
    hit = fixture_lib.run("search_formulas", {"query": "hall factor"})["data"]
    assert hit["results"][0]["id"] == "hall-factor" and "index" not in hit and hit["results"][0]["coverage"] == 1
    partial = fixture_lib.run("search_formulas", {"query": "hall zzqx"})["data"]
    assert partial["results"] == [] and partial["unmatched_words"] == ["zzqx"]
    assert any(n["id"] == "hall-factor" and n["missing_words"] == ["zzqx"] for n in partial["near_matches"])
    prefix = fixture_lib.run("search_formulas", {"query": "colebr"})["data"]          # the start of a word is not the word
    assert prefix["results"] == [] and any(n["id"] == "colebrook-friction-factor" for n in prefix["near_matches"])
    assert fixture_lib.run("search_formulas", {"query": "of the"})["data"]["results"] == []


def test_tokeniser():
    assert tokens("Colebrook–White friction factors") == ["colebrook", "white", "friction", "factor"]
    assert tokens("η of the Schrödinger équation") == ["eta", "schrodinger", "equation"]
    assert symbol_key("r_{H}") == symbol_key(" r_H ") != symbol_key("R_H")


def test_get_summary_and_full(lib):
    s = lib.run("get_formula", {"id": "hall-factor"})
    d = s["data"]
    assert d["exact_definition"]["pure"]["symbols"]["eta"]["range"] == [-12, 150]
    assert set(d["exact_definition"]["pure"]["forms"]) == {"text", "latex", "python"}
    assert d["exact_definition"]["pure"]["test_values"]["count"] in range(1, 21) and len(d["exact_definition"]["pure"]["test_values"]["sample"]) == 3
    assert d["most_exact_formula"]["tuned_numbers"] == ["0.7", "29/5"] and d["evaluable"] is True
    assert len(json.dumps(s)) < 30_000
    only = lib.run("get_formula", {"id": "hall-factor", "forms": ["mathml"]})
    assert set(only["data"]["exact_definition"]["pure"]["forms"]) == {"mathml"}
    full = lib.run("get_formula", {"id": "hall-factor", "detail": "full"})
    assert full["data"]["record"]["id"] == "hall-factor" and "links" in full["data"]["record"]
    assert s["citation"]["content_sha256"] == full["citation"]["content_sha256"] and len(s["citation"]["content_sha256"]) == 64
    assert s["citation"]["origin"] == "snapshot" and s["citation"]["retrieved"][:2] == "20"


def test_not_found_suggests_only_real_neighbours(lib):
    r = lib.run("get_formula", {"id": "hall-factors"})
    assert r["error"]["code"] == "not_found" and "hall-factor" in r["error"].get("hint", "")
    r = lib.run("get_formula", {"id": "qqqq-zzzz"})
    assert r["error"]["code"] == "not_found" and "closest" not in r["error"].get("hint", "")


@pytest.mark.parametrize("bad", ["../x", "a/b", "A-B", "a b", "", "a" * 129, "-a", "a.json", "a\x00b", "%2e%2e", "..", "a\\b",
                                 "https://evil.example/x", None, 7, ["hall-factor"], {"id": "x"}])
def test_bad_ids_never_reach_a_path_or_a_url(lib, bad):
    for action in ("get_formula", "get_accuracy", "cite_formula", "related_formulas", "get_claims"):
        if bad is None and action == "get_claims":
            continue
        r = lib.run(action, {"id": bad})
        assert r["ok"] is False and r["error"]["code"] == "invalid_input", (action, bad, r)
    r = lib.run("evaluate_formula", {"id": bad, "inputs": {}})
    assert r["ok"] is False and r["error"]["code"] == "invalid_input"


def test_run_never_raises_and_call_does(lib):
    assert lib.run("no_such_action", {})["error"]["code"] == "invalid_input"
    assert lib.run("get_formula", "hall-factor")["error"]["code"] == "invalid_input"
    with pytest.raises(stoodfast.NotFound):
        lib.call("get_formula", {"id": "no-such-thing"})
    assert lib.call("get", {"id": "kepler"}).data["id"] == "kepler"          # the command-line name works too


def test_statuses_across_the_library(lib):
    """Every formula gets one of the six statuses; the catalogue's seven proven bounds stay seven."""
    entries, _f, _d = lib._catalog()
    index = lib._index()
    counts = {}
    for d in index.docs.values():
        counts[d["status"]] = counts.get(d["status"], 0) + 1
    assert set(counts) <= {"proven", "measured", "exact", "machine-checked", "reported", "unknown"}
    assert counts["proven"] == sum(1 for e in entries.values() if e["error"].get("kind") == "proven") >= 7
    # no record with a lab-report provenance is listed as exact
    for fid in ("rectangular-matrix-multiplication-exponent-reported", "entropy-photon-number-inequality-bound"):
        assert index.docs[fid]["status"] == "reported"
        assert entries[fid]["error"]["kind"].startswith("exact")       # what the catalogue alone would have said


def test_accuracy_never_promotes(lib):
    record, _ = lib._record("zt-seebeck")
    assert accuracy_of(record, None)["status"] == "measured"
    forged = dict(record, proven_error_bound={"proven": False, "bound": 1e-9, "error_status": "measured"})
    assert accuracy_of(forged, None)["status"] == "measured"
    held_fixed = dict(record, proven_error_bound={"proven": True, "bound": 1e-9, "error_status": "proven", "fixed": {"T": 4}})
    out = accuracy_of(held_fixed, None)
    assert out["status"] == "measured" and out["also_proven"]["fixed"] == {"T": 4}
    assert accuracy_of({"id": "x"}, None)["status"] == "unknown"
    assert accuracy_of({"id": "x"}, None)["quote"] == "no accuracy on record"
    for text, want in [("proven", "proven"), ("not proven", None), ("unproven", None), ("measured: grid", "measured"),
                       ("agrees with measurements", "measured"), ("exact closed form", "exact"),
                       ("reported by the authors, not independently confirmed", "reported"),
                       ("machine-checked by Stoodfast, awaiting outside review", "machine-checked"),
                       ("classical", None), ("", None), (None, None), ("not yet judged", None)]:
        assert normalise_status(text) == want, text


def test_site_accuracy_object_and_license_field_win_when_present(lib, tmp_path):
    """The site is adding a unified accuracy object and a license field to records."""
    record, _ = lib._record("zt-seebeck")
    newer = json.loads(json.dumps(record))
    newer["id"] = "future-record"
    newer["accuracy"] = {"status": "measured", "value": 0.0005, "text": "0.05%", "range": {"S": [1e-5, 1e-3]},
                         "evidence_url": "https://stoodfast.com/records/zt-seebeck/Z7-f2b2dd76.html"}
    newer["license"] = "CC0-1.0"
    newer["license_url"] = "https://creativecommons.org/publicdomain/zero/1.0/"
    local = Library(Store(mode="offline", cache_dir=tmp_path / "c"))
    put_record(local, newer)
    r = local.run("get_accuracy", {"id": "future-record"})
    assert r["data"]["basis"] == "record accuracy object" and r["data"]["value"] == 0.0005
    assert r["data"]["value_text"] == "0.05%" and r["data"]["range"] == {"S": [1e-5, 1e-3]}
    assert r["data"]["evidence_url"] == "https://stoodfast.com/records/zt-seebeck/Z7-f2b2dd76.html"
    assert r["citation"]["license"] == "CC0-1.0" and r["citation"]["license_url"].endswith("/zero/1.0/")
    c = local.run("cite_formula", {"id": "future-record"})
    assert c["data"]["license"] == "CC0-1.0" and "CC0-1.0" in c["data"]["bibtex"]
    # default licence when the record states none
    assert lib.run("get_accuracy", {"id": "zt-seebeck"})["citation"]["license"] == "CC-BY-4.0"


def test_claims_are_linked_to_formulas_only_where_the_site_says_so(lib, tmp_path):
    acc = lib.run("get_accuracy", {"id": "colebrook-friction-factor"})["data"]
    assert [c["id"] for c in acc["audited_claims"]][:2] == ["colebrook-swamee-jain", "colebrook-haaland"]
    assert len(acc["audited_claims"]) >= 8
    assert "possibly_related_claims" not in acc
    # Two formulas carry the name Peters; the audits belong to one of them, and the site says which.
    wrong = lib.run("get_claims", {"id": "bradt-peters-reaction-cross-section"})["data"]
    assert wrong["claims"] == [] and "links no audited claim" in wrong["note"]
    assert "audited_claims" not in lib.run("get_accuracy", {"id": "bradt-peters-reaction-cross-section"})["data"]
    right = lib.run("get_claims", {"id": "peters-eccentric-inspiral-time"})["data"]
    assert right["count"] >= 7 and all(c["match"] == "linked" and c["id"].startswith("peters-") for c in right["claims"])
    for cid in ("peters-mandel", "peters-zwick", "peters-high-e", "peters-bare-rule"):
        assert lib.run("get_claims", {"id": cid})["data"]["library_formula"]["id"] == "peters-eccentric-inspiral-time"
    # Every link in the whole library is one the site states: each audit's formula lists that audit, and nothing else does.
    index, _about, _doc = lib._claims_index()
    by_formula = {}
    for cid, entry in index.items():
        if entry.get("library_formula"):
            by_formula.setdefault(entry["library_formula"], set()).add(cid)
    entries, _f, _d = lib._catalog()
    for fid in entries:
        record, _ = lib.store.read_json(f"formulas/{fid}.json")
        got = {c["id"] for c in lib._claims_for_formula(record)}
        assert got == by_formula.get(fid, set()), fid
    # A record that states no audits and is named by no audit gets none, whatever words its title shares with one.
    record, _ = lib._record("kepler")
    renamed = json.loads(json.dumps(record))
    renamed["title"] = "Peters Mandel Colebrook Swamee Jain Voigt"
    local = Library(Store(mode="offline", cache_dir=tmp_path / "c"))
    put_record(local, renamed)
    assert local.run("get_claims", {"id": "kepler"})["data"]["claims"] == []


def test_an_older_site_without_claim_files_gives_explicit_links_only(fixture_lib, site, tmp_path):
    """A site with only published-claims.json: links are the ones that file states, and there are no guesses."""
    import shutil
    shutil.rmtree(site.root / "claims")
    for name in ("colebrook-friction-factor",):
        path = site.root / "formulas" / f"{name}.json"
        record = json.loads(path.read_text())
        record.pop("audited_everyday_formulas", None)
        path.write_text(json.dumps(record))
    store = Store(mode="live", base_url=site.url, cache_dir=tmp_path / "old", snapshot=None)
    store.update()
    store.mode = "offline"
    old = Library(store)
    assert old.run("get_claims", {"id": "colebrook-friction-factor"})["data"]["claims"] == []
    assert old.run("get_claims", {})["data"]["count"] == 4
    one = old.run("get_claims", {"id": "cooper-jacob"})
    assert one["data"]["claim"]["id"] == "cooper-jacob"
    assert one["data"]["library_formula"]["id"] == "theis-well-drawdown"      # stated by the file itself
    assert one["data"]["summary"]["label"] == "holds only to rounding" and one["data"]["summary"]["proven_worst_error_text"] == "5.354%"
    assert one["data"]["summary"]["verdict"] == one["data"]["claim"]["verdict"]
    assert one["citation"]["url"].endswith("/published-claims.json")
    listed = old.run("get_claims", {})["data"]["claims"]
    assert {c["id"]: c["label"] for c in listed}["colebrook-haaland"] == "holds"
    assert old.run("get_claims", {"query": "Swamee Jain"})["data"]["claims"][0]["id"] == "colebrook-swamee-jain"


def test_cite_escapes_and_lists_sources(lib):
    from stoodfast.cite import bibtex_escape
    assert bibtex_escape("50% of R&D_{x} #1 ~ ^ \\ $") == r"50\% of R\&D\_\{x\} \#1 \textasciitilde{} \textasciicircum{} \textbackslash{} \$"
    r = lib.run("cite_formula", {"id": "colebrook-friction-factor"})
    assert any("Colebrook" in s["text"] for s in r["data"]["primary_sources"])
    assert r["data"]["csl"]["type"] == "dataset" and r["data"]["csl"]["accessed"]["date-parts"][0][0] >= 2026
    assert r["data"]["bibtex"].count("{") == r["data"]["bibtex"].count("}")


def test_claims_and_related(lib):
    everything = lib.run("get_claims", {})
    assert everything["data"]["count"] >= 142 and "proven" in everything["data"]["about"]
    assert everything["citation"]["url"] == "https://stoodfast.com/claims/index.json"
    one = lib.run("get_claims", {"id": "voigt-olivero-longbothum"})
    assert one["data"]["claim"]["accuracy"]["status"] == "proven" and "entry" not in one["data"]["claim"]
    assert one["data"]["library_formula"] == {"id": "voigt-line-profile", "match": "linked",
                                              "json": "https://stoodfast.com/formulas/voigt-line-profile.json"}
    assert one["citation"]["url"] == "https://stoodfast.com/claims/voigt-olivero-longbothum.json"
    assert "entry" in lib.run("get_claims", {"id": "voigt-olivero-longbothum", "detail": "full"})["data"]["claim"]
    unlinked = lib.run("get_claims", {"id": "sersic-capaccioli"})          # an audit the site ties to no library formula
    assert unlinked["ok"] and "library_formula" not in unlinked["data"]
    none = lib.run("get_claims", {"id": "kepler"})
    assert none["data"]["count"] == 0 and "links no audited claim" in none["data"]["note"]
    found = lib.run("get_claims", {"query": "Voigt"})
    assert found["data"]["claims"][0]["id"] == "voigt-olivero-longbothum"
    rel = lib.run("related_formulas", {"id": "hall-factor", "limit": 200})
    assert rel["data"]["types"]["built on"] >= 1 and all("type" in r for r in rel["data"]["related"])
    assert lib.run("related_formulas", {"id": "hall-factor", "limit": 2})["data"]["total"] == rel["data"]["total"]


def test_evaluate_solves_the_parameter_from_a_physical_input(lib):
    direct = lib.call("evaluate_formula", {"id": "hall-factor", "inputs": {"eta": "5.05263157894737"}}).data
    assert direct["form"] == "exact_definition" and direct["computed_inputs"]["S"].startswith("5.5272639260825")
    solved = lib.call("evaluate_formula", {"id": "hall-factor", "form": "exact",
                                           "inputs": {"S": direct["computed_inputs"]["S"]}}).data
    assert solved["solved_parameter"]["name"] == "eta" and solved["solved_parameter"]["value"].startswith("5.0526315789473")
    assert solved["value"][:25] == direct["value"][:25]
    closed = lib.call("evaluate_formula", {"id": "hall-factor", "inputs": {"S": direct["computed_inputs"]["S"]}}).data
    assert closed["form"] == "most_exact_formula" and closed["accuracy"]["status"] == "proven"
    assert abs(closed["value_float"] / solved["value_float"] - 1) <= 5.5e-05          # inside the proven bound
    out = lib.run("evaluate_formula", {"id": "hall-factor", "form": "exact", "inputs": {"S": 5}})
    assert out["error"]["code"] == "invalid_input" and "not reached" in out["error"]["message"]


def test_evaluate_reports_range_constants_and_overrides(lib):
    r = lib.call("evaluate_formula", {"id": "hall-factor", "inputs": {"S": "0.01"}}).data
    assert any("outside the record's stated range" in w for w in r["warnings"])
    o = lib.call("evaluate_formula", {"id": "kepler", "digits": 10, "inputs": {"a": 1e8, "M": 1e24, "m": 1e18, "G": "6.6743e-11"}}).data
    assert o["constants"] == {"G": "6.6743e-11"} and any("overridden" in w for w in o["warnings"])
    t = lib.call("evaluate_formula", {"id": "thermocouple-radiation-error", "digits": 12,
                                      "inputs": {"T_b": 400, "T_w": 250, "eps": 0.05, "h": 20}}).data
    assert t["value"].startswith("403.075292126") and t["self_check"]["passed"] is True     # h here is not Planck's constant
    f = lib.call("evaluate_formula", {"id": "ackeret-supersonic-airfoil-lift", "digits": 12,
                                      "inputs": {"alpha": 0.02, "Ma": 1.2}}).data
    assert f["backend"] == "mpmath" and f["digits"] == 12
    data, _c = lib.evaluate_formula("ackeret-supersonic-airfoil-lift", {"alpha": 0.02, "Ma": 1.2}, backend="float64")
    assert data["backend"] == "float64" and data["digits"] == 15 and data["self_check"]["passed"] is True
    with pytest.raises(stoodfast.NeedsMpmath):
        lib.evaluate_formula("colebrook-friction-factor", {"Re": 1e5, "r": 1e-4}, backend="float64")


def test_site_index_files_are_read_whatever_their_shape():
    known = {"hall-factor", "kepler", "blackbody", "colebrook-friction-factor", "haaland-friction-factor", "zt-seebeck"}
    load = lambda name: json.loads((FIXTURES / "overlay/formulas" / name).read_text())
    symbols = normalize_site_index(load("symbols.json"), known)
    assert symbols == {"r_H": ["hall-factor"], "Re": ["colebrook-friction-factor", "haaland-friction-factor"], "ZT": ["zt-seebeck"]}
    aliases = normalize_site_index(load("aliases.json"), known)
    assert aliases == {"Moody friction factor": ["colebrook-friction-factor"], "Planck's law": ["blackbody"],
                       "Third law of planetary motion": ["kepler"]}
    quantities = normalize_site_index(load("quantities.json"), known)
    assert quantities == {"Hall scattering factor": ["hall-factor"], "orbital period": ["kepler"], "spectral radiance": ["blackbody"]}
    assert normalize_site_index({"r_H": "hall-factor", "x": {"ids": ["kepler"], "meaning": "m"}}, known) == {"r_H": ["hall-factor"], "x": ["kepler"]}
    for junk in (None, 3, "text", [], {}, [1, 2], {"symbols": 5}, {"a": {"b": {"c": {"d": {"e": ["kepler"]}}}}}):
        assert normalize_site_index(junk, known) == {}


def test_site_indexes_are_used_when_the_site_serves_them(site, tmp_path):
    shutil.copytree(FIXTURES / "overlay", site.root, dirs_exist_ok=True)
    shutil.rmtree(site.root / "formulas" / "keywords")       # a site with these flat files has no word index
    store = Store(mode="live", base_url=site.url, cache_dir=tmp_path / "cache", snapshot=None)
    summary = store.update()
    assert set(summary["site_indexes"]) == {"aliases", "symbols", "quantities"}
    assert not [p for p in summary["absent"] if "aliases" in p or "symbols" in p or "quantities" in p]
    store.mode = "offline"
    local = Library(store)
    assert ids(local.run("search_formulas", {"query": "Planck's law"}))[0] == "blackbody"
    assert ids(local.run("search_formulas", {"query": "spectral radiance"}))[0] == "blackbody"
    assert "zt-seebeck" in ids(local.run("search_formulas", {"symbol": "ZT"}))


def test_the_claims_index_is_read_in_both_shapes(fixture_lib, site, tmp_path):
    """One file with a claims map, or a file that lists its parts: the same answers either way."""
    split = fixture_lib.run("get_claims", {})["data"]
    assert split["count"] == 142 and split["label_rule"] == "https://stoodfast.com/claims/index.json"
    # the earlier shape: everything in claims/index.json, and no word index
    whole = {}
    for n in range(1, 6):
        part = site.root / "claims" / f"index.{n}.json"
        whole.update(json.loads(part.read_text())["claims"])
        part.unlink()
    (site.root / "claims" / "index.json").write_text(json.dumps({"about": "old shape", "count": 142, "claims": whole}))
    for path in (site.root / "claims").glob("words*.json"):
        path.unlink()
    store = Store(mode="live", base_url=site.url, cache_dir=tmp_path / "old-shape", snapshot=None)
    report = store.update()
    assert report["claims"] == 142 and report["failed_count"] == 0
    store.mode, store.base_url = "offline", "https://stoodfast.com"
    old = Library(store)
    unsplit = old.run("get_claims", {})["data"]
    assert [c["id"] for c in unsplit["claims"]] == [c["id"] for c in split["claims"]]
    ranked = old.run("get_claims", {"query": "Swamee Jain"})["data"]          # no word index: names are ranked here
    assert ranked["claims"][0]["id"] == "colebrook-swamee-jain" and "index" not in ranked
    assert old.run("get_claims", {"id": "colebrook-swamee-jain"})["data"]["summary"]["label"] == "too optimistic"
    assert old.run("get_claims", {"id": "colebrook-friction-factor"})["data"]["count"] == 8


def test_claim_search_uses_the_sites_word_index_and_keeps_its_wording(fixture_lib):
    for query, count in (("abramowitz", 30), ("Abramowitz & Stegun 26.2.16", 1), ("wheeler coil", 6), ("qqzzx", 0)):
        data = fixture_lib.run("get_claims", {"query": query})["data"]
        assert data["index"] == "site word index" and data["count"] == count, query
        for c in data["claims"]:
            text = str(c["results"][0]["proven_worst_error"])
            if c.get("error_kind") == "absolute":
                assert "(absolute error)" in text and "%" not in text, c["id"]
            if c.get("error_kind") == "relative":
                assert "%" in text, c["id"]
            assert ("label" in c) == (c["kind"] != "certified constant"), c["id"]
    # every audit: the verdict is the site's own text, the label is the site's, a constant has none
    index, _about, _doc = fixture_lib._claims_index()
    absolute = 0
    for cid, entry in index.items():
        data = fixture_lib.run("get_claims", {"id": cid})["data"]
        raw, _ = fixture_lib.store.read_json(f"claims/{cid}.json")
        summary = data["summary"]
        assert summary["verdict"] == raw["verdict"] == data["claim"]["verdict"], cid
        assert summary.get("label") == raw.get("label") == entry.get("label"), cid
        assert summary.get("source_check") == raw.get("source_check"), cid
        if raw["kind"] == "certified constant":
            assert not {"label", "label_rule", "error_kind", "proven_worst_error_text"} & set(summary), cid
            assert summary["certified_value"]
            continue
        assert summary["label_rule"] == "https://stoodfast.com/claims/index.json"
        if summary["error_kind"] == "absolute":
            absolute += 1
            assert summary["proven_worst_error_text"] == raw["accuracy"]["text"] and "%" not in summary["proven_worst_error_text"], cid
            assert "absolute" in summary["unit"], cid
        else:
            assert summary["proven_worst_error_text"] == raw["accuracy"]["percent_text"], cid
    assert absolute == 36


def test_statements_keep_the_sites_wording_and_only_its_proven_level_counts_as_proven(lib):
    from stoodfast.accuracy import accuracy_of, normalise_status
    base, _ = lib.store.read_json("formulas/kepler.json")

    def make(status, level):
        return {**base, "kind": "identity", "statement": {"parts": {}, "domain": {}, "constraints": [], "source": "x"},
                "status": {"level": level, "summary": "Both sides agree on the stated domain.", "not_checked": ["behaviour at the boundary"]},
                "accuracy": {"status": status, "value": None, "level": level, "unit": "relative fraction", "percent_text": None, "range": None}}
    proven = accuracy_of(make("proven identity", "proven"), None)
    assert proven["status"] == "proven" and proven["value"] is None
    assert proven["quote"] == "proven identity: Both sides agree on the stated domain."
    assert proven["statement"]["not_checked"] == ["behaviour at the boundary"]
    assert accuracy_of(make("proven in part", "proven in part"), None)["status"] == "proven-in-part"
    assert accuracy_of(make("checked, not a proof", "checked"), None)["status"] == "checked"
    assert accuracy_of(make("proven identity", "checked"), None)["status"] == "checked"      # the level decides, not the wording
    for text, want in (("proven identity", "proven"), ("proven inequality", "proven"), ("proven in part", "proven-in-part"),
                       ("checked, not a proof", "checked")):
        assert normalise_status(text) == want
