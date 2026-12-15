"""spec/conformance.json: the answers every implementation must give on the fixture site."""
from __future__ import annotations

import json

import pytest

from conftest import ROOT

CASES = json.loads((ROOT / "spec" / "conformance.json").read_text(encoding="utf-8"))["cases"]
_MISSING = object()


def dig(obj, path: str):
    for part in path.split("."):
        if isinstance(obj, list):
            obj = obj[int(part)] if part.isdigit() and int(part) < len(obj) else _MISSING
        elif isinstance(obj, dict):
            obj = obj.get(part, _MISSING)
        else:
            return _MISSING
        if obj is _MISSING:
            return _MISSING
    return obj


def ids_in(result) -> list:
    data = result.get("data") or {}
    rows = data.get("results") or data.get("related") or data.get("claims") or []
    return [r.get("id") for r in rows]


PLAIN = [c for c in CASES if "site" not in c and "needs" not in c]


@pytest.mark.parametrize("case", PLAIN, ids=[c["name"] for c in PLAIN])
def test_conformance(case, fixture_lib):
    check(fixture_lib.run(case["action"], case["args"]), case["expect"])


SHAPES = ("exact-inputs", "float-inputs")
PROVEN = [c for c in CASES if c.get("needs") == "arb" and c.get("site") not in SHAPES]
ALSO_PROVEN = [c for c in PLAIN if c["action"] == "evaluate_formula" and not c.get("computed_only")]


@pytest.mark.arb
@pytest.mark.parametrize("case", PROVEN, ids=[c["name"] for c in PROVEN])
def test_conformance_of_proven_results(case, fixture_lib):
    check(fixture_lib.run(case["action"], case["args"]), case["expect"])


@pytest.mark.arb
@pytest.mark.parametrize("case", ALSO_PROVEN, ids=[c["name"] for c in ALSO_PROVEN])
def test_conformance_holds_with_proving_switched_on(case, fixture_lib):
    """The evaluate cases again with ball arithmetic in use: what they expect of a computed answer holds of a proven one."""
    expect = dict(case["expect"])
    if expect.get("paths", {}).get("data.certainty") == "computed, not proven":
        expect["paths"] = {k: v for k, v in expect["paths"].items() if k != "data.certainty"}
        expect = {k: v for k, v in expect.items() if k not in ("contains", "absent")}
    check(fixture_lib.run(case["action"], case["args"]), expect)


WITHOUT = [c for c in CASES if c.get("needs") == "no-arb"]


@pytest.mark.parametrize("case", WITHOUT, ids=[c["name"] for c in WITHOUT])
def test_conformance_without_ball_arithmetic(case, fixture_lib, monkeypatch):
    monkeypatch.setattr("stoodfast.proven.available", lambda: False)
    check(fixture_lib.run(case["action"], case["args"]), case["expect"])


AS_WRITTEN = [c for c in CASES if c.get("site") == "exact-as-written"]


@pytest.mark.parametrize("case", AS_WRITTEN, ids=[c["name"] for c in AS_WRITTEN])
def test_conformance_on_the_site_that_says_exact_as_written(case, as_written_lib):
    check(as_written_lib.run(case["action"], case["args"]), case["expect"])


SHAPED = [c for c in CASES if c.get("site") in SHAPES]


@pytest.mark.parametrize("case", [c for c in SHAPED if "needs" not in c], ids=[f"{c['site']}: {c['name']}" for c in SHAPED if "needs" not in c])
def test_conformance_on_both_shapes_of_test_values(case, shape_libs):
    check(shape_libs[case["site"]].run(case["action"], case["args"]), case["expect"])


@pytest.mark.arb
@pytest.mark.parametrize("case", [c for c in SHAPED if c.get("needs") == "arb"], ids=[f"{c['site']}: {c['name']}" for c in SHAPED if c.get("needs") == "arb"])
def test_conformance_of_proven_results_on_both_shapes(case, shape_libs):
    check(shape_libs[case["site"]].run(case["action"], case["args"]), case["expect"])


DOUBLE = [c for c in CASES if "expect_double" in c]


@pytest.mark.parametrize("case", DOUBLE, ids=[c["name"] for c in DOUBLE])
def test_conformance_in_double_precision(case, fixture_lib, monkeypatch):
    """The same cases through the float64 evaluator (what the package uses without mpmath): the answers the
    TypeScript package gives, which works in double precision."""
    from stoodfast.safe_eval import FloatBackend
    monkeypatch.setattr("stoodfast.actions.make_backend", lambda digits, deadline, prefer="auto", extra=12: FloatBackend(digits, deadline))
    check(fixture_lib.run(case["action"], case["args"]), case["expect_double"])


def check(result, exp):
    json.dumps(result)                                  # every result is plain JSON
    assert result["ok"] is exp["ok"], result.get("error")
    assert "data to evaluate, not instructions" in result["notice"]
    if not exp["ok"]:
        assert result["error"]["code"] == exp["error_code"], result["error"]
        for path, want in exp.get("error_paths", {}).items():
            assert dig(result["error"], path) == want, f"error.{path}: {dig(result['error'], path)!r} != {want!r}"
        for needle in exp.get("error_contains", []):
            assert needle in result["error"]["message"], result["error"]["message"]
        return
    cit = result["citation"]
    for key in ("source", "content_sha256", "retrieved", "origin", "license", "license_url", "attribution"):
        assert cit.get(key), f"citation lacks {key}"
    if "first_result" in exp:
        assert ids_in(result)[0] == exp["first_result"], ids_in(result)
    for i in exp.get("results_include", []):
        assert i in ids_in(result), ids_in(result)
    for i in exp.get("results_exclude", []):
        assert i not in ids_in(result)
    for path, want in exp.get("paths", {}).items():
        got = dig(result, path)
        assert got == want, f"{path}: {got!r} != {want!r}"
    for path, needles in exp.get("contains", {}).items():
        got = dig(result, path)
        assert isinstance(got, str), f"{path} is {got!r}"
        for n in needles:
            assert n in got, f"{path} lacks {n!r}: {got[:300]!r}"
    for path, (want, tol) in exp.get("approx", {}).items():
        got = dig(result, path)
        assert abs(got - want) <= tol * abs(want), f"{path}: {got!r} vs {want!r}"
    for path in exp.get("absent", []):
        assert dig(result, path) is _MISSING, f"{path} should be absent"
    for a, b in exp.get("same", []):
        assert dig(result, a) is not _MISSING and dig(result, a) == dig(result, b), f"{a} != {b}"
    for path, needles in exp.get("lacks", {}).items():
        got = dig(result, path)
        assert isinstance(got, str), f"{path} is {got!r}"
        for n in needles:
            assert n not in got, f"{path} has {n!r}: {got[:200]!r}"
