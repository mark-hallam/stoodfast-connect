"""The dataset export: one row per formula with licence, provenance and accuracy columns, a card, Zenodo metadata, hashes."""
from __future__ import annotations

import hashlib
import importlib.util
import json

import pytest

from conftest import FIXTURES, ROOT


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    spec = importlib.util.spec_from_file_location("build_dataset", ROOT / "dataset" / "build_dataset.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    out = tmp_path_factory.mktemp("dataset")
    assert module.main(["--from-snapshot", "--out", str(out), "--version", "2026.12.13"]) == 0
    return out / "stoodfast-formulas-2026.12.13", module


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_one_row_per_formula_with_licence_provenance_and_accuracy(built):
    out, module = built
    formulas = rows(out / "formulas.jsonl")
    assert len(formulas) >= 1400 and len({r["id"] for r in formulas}) == len(formulas)
    assert [r["id"] for r in formulas] == sorted(r["id"] for r in formulas)
    columns = [c for c, _ in module.FORMULA_COLUMNS]
    for r in formulas:
        assert list(r) == sorted(columns) or set(r) == set(columns)
        assert r["license"] == "CC-BY-4.0" and r["attribution"] == "Stoodfast (stoodfast.com), by Mark Hallam"
        assert r["accuracy_status"] in ("proven", "measured", "exact", "machine-checked", "reported", "proven-in-part", "checked", "unknown")
        assert r["kind"] is None and r["statement_json"] is None          # the library holds formulas only so far
        assert r["source_url"] == f"https://stoodfast.com/formulas/{r['id']}.json" and len(r["content_sha256"]) == 64
        assert r["retrieved"] and r["dataset_version"] == "2026.12.13"
    by_id = {r["id"]: r for r in formulas}
    hall = by_id["hall-factor"]
    assert hall["accuracy_status"] == "proven" and hall["accuracy_value"] == 5.5e-05 and hall["exact_fingerprint"].startswith("nff1:")
    assert hall["exact_python"].startswith("def f(eta)") and json.loads(hall["symbols_json"])["eta"]["range"] == [-12, 150]
    assert hall["accuracy_evidence_url"].startswith("https://") and hall["record_version"] and hall["date_modified"]
    assert by_id["colebrook-friction-factor"]["audited_claims"][:2] == ["colebrook-swamee-jain", "colebrook-haaland"]
    assert len(by_id["colebrook-friction-factor"]["audited_claims"]) >= 8
    assert by_id["bradt-peters-reaction-cross-section"]["audited_claims"] == []
    assert by_id["zt-seebeck"]["accuracy_status"] == "measured"
    reported = by_id["rectangular-matrix-multiplication-exponent-reported"]
    assert reported["accuracy_status"] == "reported" and reported["provenance_lab"] == "OpenAI" and reported["accuracy_value"] is None
    assert sum(1 for r in formulas if r["accuracy_status"] == "proven") >= 7


def test_claims_and_edges(built):
    out, _ = built
    claims = rows(out / "claims.jsonl")
    assert len(claims) >= 142 and all(c["license"] == "CC-BY-4.0" for c in claims)
    by_id = {c["id"]: c for c in claims}
    elliptic = by_id["as-17-3-36-elliptic-e"]                    # an absolute error: the site's text, never a percent
    assert elliptic["error_kind"] == "absolute" and elliptic["label"] == "holds"
    assert elliptic["proven_worst_error_text"] == "<= 1.572e-8 (absolute error)" and elliptic["proven_worst_error"] == 1.572e-08
    assert elliptic["proven_upper_bound_text"] == "1.572e-8" and elliptic["witness_lower_bound_text"] == "1.5709e-8"
    assert "absolute" in elliptic["proven_worst_error_unit"]
    assert elliptic["source_check"] == "independently checked" and elliptic["source_check_class"] == "CONFIRMED"
    assert elliptic["label_rule"] == "https://stoodfast.com/claims/index.json" and elliptic["area"] == "hastings"
    swamee = by_id["colebrook-swamee-jain"]
    assert swamee["error_kind"] == "relative" and swamee["label"] == "too optimistic" and swamee["source_check"] is None
    assert swamee["proven_worst_error_text"] == "<= 2.83%" and swamee["proven_upper_bound_text"] == "2.83%"
    assert swamee["witness_lower_bound_text"] == "2.827%" and swamee["claim_text"].startswith("accurate to 2%")
    constant = by_id["blasius-fpp0"]                             # a certified constant: a value, no label, no error
    assert constant["kind"] == "certified constant" and constant["certified_value"].startswith("[0.33205733621519")
    assert constant["label"] is None and constant["error_kind"] is None and constant["proven_worst_error_text"] is None
    assert sum(1 for c in claims if c["error_kind"] == "absolute") >= 36
    assert sum(1 for c in claims if c["label"] is None) == sum(1 for c in claims if c["kind"] == "certified constant") >= 3
    assert not any("%" in (c["proven_worst_error_text"] or "") for c in claims if c["error_kind"] == "absolute")
    raw = json.loads((FIXTURES / "site" / "claims" / "inverse-langevin-jedynak-2018-r31.json").read_text())
    assert by_id["inverse-langevin-jedynak-2018-r31"]["verdict"] == raw["verdict"]
    assert by_id["inverse-langevin-jedynak-2018-r31"]["label"] == "as printed (correction case)"
    voigt = next(c for c in claims if c["id"] == "voigt-olivero-longbothum")
    assert voigt["proven_worst_error"] == 0.0002368 and json.loads(voigt["verdicts_json"])[0]["verdict"]
    assert voigt["library_formula"] == "voigt-line-profile" and voigt["source_url"].endswith("/claims/voigt-olivero-longbothum.json")
    assert {c["library_formula"] for c in claims if c["id"].startswith("peters-")} == {"peters-eccentric-inspiral-time"}
    edges = rows(out / "graph_edges.jsonl")
    assert len(edges) > 4000 and {"source", "target", "type"} <= set(edges[0])


def test_manifest_hashes_card_and_zenodo(built):
    out, _ = built
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["license"]["spdx"] == "CC-BY-4.0" and manifest["counts"]["formulas"] >= 1400
    sums = dict(line.split("  ")[::-1] for line in (out / "SHA256SUMS").read_text().splitlines())
    for name, meta in manifest["files"].items():
        digest = hashlib.sha256((out / name).read_bytes()).hexdigest()
        assert digest == meta["sha256"] == sums[name], name
    assert {"formulas.jsonl", "claims.jsonl", "graph_edges.jsonl", "README.md", ".zenodo.json", "LICENSE-DATA.txt"} <= set(manifest["files"])
    card = (out / "README.md").read_text()
    front = card.split("---")[1]
    assert "license: cc-by-4.0" in front and "pretty_name: Stoodfast formulas" in front
    assert "Stoodfast (stoodfast.com), by Mark Hallam" in card and "| `proven` |" in card
    zen = json.loads((out / ".zenodo.json").read_text())
    assert zen["license"] == "cc-by-4.0" and zen["upload_type"] == "dataset" and zen["creators"] == [{"name": "Hallam, Mark"}]
    assert zen["version"] == "2026.12.13"
    assert "Stoodfast (stoodfast.com), by Mark Hallam" in (out / "LICENSE-DATA.txt").read_text()


def test_parquet_matches_jsonl_when_pyarrow_is_installed(built):
    pq = pytest.importorskip("pyarrow.parquet")
    out, module = built
    table = pq.read_table(out / "formulas.parquet")
    assert table.column_names == [c for c, _ in module.FORMULA_COLUMNS]
    assert table.to_pylist() == [{c: r.get(c) for c, _ in module.FORMULA_COLUMNS} for r in rows(out / "formulas.jsonl")]
    assert pq.read_table(out / "claims.parquet").num_rows == len(rows(out / "claims.jsonl")) >= 142
    assert json.loads((out / "manifest.json").read_text())["parquet"] is True


def test_the_build_is_deterministic(built, tmp_path):
    out, module = built
    assert module.main(["--from-snapshot", "--out", str(tmp_path), "--version", "2026.12.13", "--no-parquet"]) == 0
    again = tmp_path / "stoodfast-formulas-2026.12.13"
    for name in ("formulas.jsonl", "claims.jsonl", "graph_edges.jsonl"):
        assert (again / name).read_bytes() == (out / name).read_bytes(), name
    assert not (again / "formulas.parquet").exists()
    assert json.loads((again / "manifest.json").read_text())["parquet"] is False


def test_a_dataset_is_refused_when_an_absolute_error_would_read_as_a_percent():
    import importlib.util
    spec = importlib.util.spec_from_file_location("build_dataset", ROOT / "dataset" / "build_dataset.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    good = {"id": "a", "kind": "proven error bound", "error_kind": "absolute", "label": "holds", "verdict": "holds",
            "proven_worst_error_text": "<= 1e-8 (absolute error)", "proven_worst_error_unit": "absolute error (approximation minus exact value)"}
    assert module.check_claims([good]) == []
    assert module.check_claims([{**good, "proven_worst_error_text": "<= 0.000001%"}])
    assert module.check_claims([{**good, "proven_worst_error_unit": "relative fraction"}])
    assert module.check_claims([{**good, "label": None}])
    assert module.check_claims([{"id": "c", "kind": "certified constant", "verdict": "ok", "label": "holds", "certified_value": "[1 +/- 0]"}])
    assert module.check_claims([{"id": "c", "kind": "certified constant", "verdict": "ok", "certified_value": "[1 +/- 0]"}]) == []
