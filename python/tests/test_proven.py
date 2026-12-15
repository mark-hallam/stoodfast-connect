"""The proven-digits calculator (stoodfast.proven): ball arithmetic through python-flint.

A value is called proven only when every step was a ball operation with a rigorous bound; everything else falls back
to mpmath and says so. These tests check the mapping of the formula language onto Arb against mpmath at 60 digits,
the enclosures against mpmath at 60 digits, the fallbacks, hostile inputs, and the package without python-flint.
"""
from __future__ import annotations

import decimal
import importlib.util
import json
import random
import threading

import pytest

from conftest import ROOT, put_record
from stoodfast import StoodfastError, proven
from stoodfast.errors import NotProvable
from stoodfast.safe_eval import FUNCTIONS, Deadline, build, parse

pytestmark = pytest.mark.arb
D = decimal.Context(prec=140, Emax=decimal.MAX_EMAX, Emin=decimal.MIN_EMIN)

# Arguments for every function the ball backend maps, as decimal text. Chosen off the special points, and on both
# sides of each branch cut that a real argument can meet.
TABLE = {
    "exp": [("0.3",), ("-2.5",)], "expm1": [("1e-9",)], "log": [("2.5",), ("-0.7",), ("8", "2")], "log10": [("250",)],
    "log1p": [("1e-9",)], "sqrt": [("2",), ("-3",)], "cbrt": [("5",), ("-8",)], "root": [("7", "3")],
    "power": [("2.5", "1.3"), ("-2", "3"), ("-2", "0.5"), ("3", "-2")],
    "sin": [("0.7",)], "cos": [("0.7",)], "tan": [("0.7",)], "sec": [("0.7",)], "csc": [("0.7",)], "cot": [("0.7",)],
    "sinh": [("0.7",)], "cosh": [("0.7",)], "tanh": [("0.7",)], "sech": [("0.7",)], "csch": [("0.7",)], "coth": [("0.7",)],
    "asin": [("0.3",), ("1.5",)], "acos": [("0.3",), ("-1.5",)], "atan": [("2.1",)], "asinh": [("2.1",)],
    "acosh": [("2.1",), ("0.4",)], "atanh": [("0.4",), ("1.7",)], "atan2": [("1.2", "-0.7"), ("-1", "2")],
    "sinc": [("0.9",)], "cospi": [("0.3",)], "sinpi": [("0.3",)],
    "gamma": [("4.5",), ("-1.5",)], "loggamma": [("4.5",), ("-1.5",)], "digamma": [("2.3",)], "factorial": [("4.5",)],
    "beta": [("2.5", "1.25")], "binomial": [("7.5", "2"), ("10", "3")], "rf": [("2.5", "3")], "ff": [("6.5", "3")],
    "polygamma": [("2", "1.7")], "erf": [("0.8",)], "erfc": [("2.5",)], "erfi": [("0.8",)], "erfinv": [("0.4",)],
    "zeta": [("2.5",), ("3", "1.5")], "altzeta": [("2.5",)], "polylog": [("2", "0.4"), ("1.5", "-3")],
    "lambertw": [("1.5",), ("-0.2", "-1")], "lerchphi": [("0.4", "2", "1.5")],
    "besselj": [("0", "2.3"), ("1.5", "4")], "bessely": [("0", "2.3"), ("1.5", "4")], "besseli": [("1", "2.3")],
    "besselk": [("0.5", "2.3"), ("2", "0.7")], "hankel1": [("1", "2.3")], "hankel2": [("1", "2.3")],
    "struveh": [("0", "1.7"), ("1.5", "2.2")], "struvel": [("1", "1.7")],
    "ber": [("0", "1.7"), ("2", "1.1")], "bei": [("0", "1.7"), ("2", "1.1")], "ker": [("0", "1.7"), ("2", "1.1")],
    "kei": [("0", "1.7"), ("2", "1.1")], "airyai": [("1.3",), ("-2",)], "airybi": [("1.3",)],
    "ei": [("1.3",), ("-0.8",)], "e1": [("1.3",)], "expint": [("2", "1.3")], "si": [("1.3",)], "ci": [("1.3",)],
    "fresnels": [("1.3",)], "fresnelc": [("1.3",)],
    "gammainc": [("2.5",), ("2.5", "1.2"), ("2.5", "0", "1.2"), ("2.5", "0.4", "1.9")],
    "ellipk": [("0.3",)], "ellipe": [("0.3",), ("0.7", "0.3")], "ellipf": [("0.7", "0.3")],
    "ellippi": [("0.2", "0.3"), ("0.2", "0.7", "0.3")], "agm": [("2.5",), ("1.5", "3")],
    "hyp0f1": [("1.5", "0.7")], "hyp1f1": [("0.5", "1.5", "0.7")], "hyp2f1": [("0.5", "1.25", "2.5", "0.4")],
    "hyperu": [("0.5", "1.25", "2.1")], "legendre": [("3", "0.4")], "hermite": [("3", "0.4")], "chebyt": [("3", "0.4")],
    "chebyu": [("3", "0.4")], "laguerre": [("3", "0.5", "0.4")],
    "re": [("2.5",)], "im": [("2.5",)], "fabs": [("-2.5",)], "sign": [("-2.5",)], "floor": [("2.5",)], "ceil": [("2.5",)],
    "mpf": [("2.5",)],
}
# Whitelisted names with no rigorous counterpart here: a form that uses one falls back to mpmath.
NOT_MAPPED = {"airyaizero", "airybizero", "besseljzero", "besselyzero", "dawson", "jtheta", "spherharm"}


def test_every_whitelisted_function_is_mapped_or_named_as_not():
    assert set(TABLE) | NOT_MAPPED | {"quad", "nsum", "nprod", "findroot"} == set(FUNCTIONS)
    with proven.session():
        be = proven.ArbBackend(30, Deadline(60), 128)
        for name in NOT_MAPPED:
            with pytest.raises(NotProvable):
                be.function(name)


@pytest.mark.parametrize("name", sorted(TABLE))
def test_each_function_encloses_what_mpmath_computes_at_60_digits(name):
    """The mapping of mp.<name> onto Arb, argument order and branch included: the ball must be tight (150 bits) and
    must agree with mpmath's value at 60 digits to 55."""
    import mpmath
    from flint import arb
    mp = mpmath.mp.clone()
    mp.dps = 60
    with proven.session():
        be = proven.ArbBackend(30, Deadline(60), 300)
        for args in TABLE[name]:
            want = getattr(mp, name)(*[mp.mpf(a) for a in args])
            got = be.function(name)(*[be.from_text(a) for a in args])
            for part, ref in ((got.real, mp.re(want)), (got.imag, mp.im(want))):
                ref = arb(mp.nstr(ref, 62))
                assert part.is_finite(), (name, args)
                assert part.overlaps(ref) or abs(part - ref) < arb(10) ** -55 * (abs(got) + arb("1e-300")), (name, args, part.str(30), ref.str(30))
            assert got.real.is_zero() or got.real.rel_accuracy_bits() > 150, (name, args)


def _forms(lib):
    for fid in sorted(lib._catalog()[0]):
        try:
            record, _ = lib._record(fid)
        except StoodfastError:
            continue
        for form, part in (("exact", "exact_definition"), ("most_exact", "most_exact_formula")):
            p = (record.get("pure") or {}).get(part)
            if isinstance(p, dict) and isinstance((p.get("python") or {}).get("target"), str) and p.get("test_values"):
                yield fid, form, p


def _within(printed: str, lower: str, upper: str, slack: str) -> bool:
    p, lo, hi = (D.create_decimal(x) for x in (printed, lower, upper))
    room = D.multiply(max(abs(lo), abs(hi)), D.create_decimal(slack))
    return D.subtract(lo, room) <= p <= D.add(hi, room)


def test_a_proven_enclosure_always_contains_the_mpmath_value_at_60_digits(fixture_lib):
    """Property: wherever a form is proven, the enclosure holds what mpmath computes at 60 digits. Every form of the
    fixture site, at three of its test points read as float64 values and at three random points inside the ranges
    the record states (read as exact decimals)."""
    rng = random.Random(20261215)
    proven_points = fallbacks = 0
    for fid, form, p in _forms(fixture_lib):
        symbols = p.get("symbols") or {}
        points = [(dict(t["at"]), True) for t in p["test_values"][:3]]
        names = list(p["test_values"][0]["at"])
        ranges = {n: (symbols.get(n) or {}).get("range") for n in names}
        if all(isinstance(r, list) and len(r) == 2 and float(r[0]) < float(r[1]) for r in ranges.values()):
            for _ in range(3):
                points.append(({n: f"{float(r[0]) + (float(r[1]) - float(r[0])) * rng.random():.9g}" for n, r in ranges.items()}, False))
        for at, as_float in points:
            try:
                data, _c = fixture_lib.evaluate_formula(fid, at, form=form, digits=40, time_limit=8, backend="arb",
                                                        _unchecked=True, _as_test_point=as_float)
            except StoodfastError:
                fallbacks += 1
                continue
            try:
                ref, _c = fixture_lib.evaluate_formula(fid, at, form=form, digits=60, time_limit=20, backend="mpmath",
                                                       _unchecked=True, _as_test_point=as_float)
            except StoodfastError:
                continue
            if "j" in ref["value"]:
                continue                                         # mpmath shows a complex value its own way: not compared
            enc = data["enclosure"]
            assert _within(ref["value"], enc["lower"], enc["upper"], "1e-50"), (fid, form, at, ref["value"], enc)
            # ... and the digits shown are within one unit of the last one of both ends of the enclosure
            shown = D.create_decimal(data["value"])
            ulp = D.scaleb(decimal.Decimal(1), shown.adjusted() - 39)
            assert abs(D.subtract(shown, D.create_decimal(enc["lower"]))) <= ulp and abs(D.subtract(shown, D.create_decimal(enc["upper"]))) <= ulp
            # ... and are the mpmath value rounded by the rule: to 40 digits, a half to the even digit
            even = decimal.Context(prec=40, rounding=decimal.ROUND_HALF_EVEN, Emax=decimal.MAX_EMAX, Emin=decimal.MIN_EMIN)
            assert even.create_decimal(ref["value"]) == shown, (fid, form, at, ref["value"], data["value"])
            proven_points += 1
    assert proven_points > 150 and fallbacks > 20, (proven_points, fallbacks)


def test_proven_result_carries_the_enclosure_and_says_what_it_is(fixture_lib):
    d = fixture_lib.call("evaluate_formula", {"id": "kepler", "inputs": {"a": "1.496e11", "M": "1.989e30", "m": "5.972e24"}}).data
    assert d["certainty"] == "proven digits" and d["backend"] == "arb" and d["digits"] == 30
    assert d["value"] == "31554140.3767792860880356762955"
    assert D.create_decimal(d["enclosure"]["lower"]) < D.create_decimal(d["enclosure"]["upper"])
    assert _within(d["value"], d["enclosure"]["lower"], d["enclosure"]["upper"], "1e-29")
    assert "python-flint" in d["engine"] and d["working_precision_bits"] >= 140
    assert d["inputs_read"]["a"] == {"given": "1.496e11", "read_as": "exact decimal", "value": "1.496e11"}
    assert d["self_check"]["passed"] is True and d["self_check"]["against"].startswith("proven values")
    # a hundred digits, and the first thirty are the same thirty
    h = fixture_lib.call("evaluate_formula", {"id": "kepler", "digits": 100, "proven": True,
                                              "inputs": {"a": "1.496e11", "M": "1.989e30", "m": "5.972e24"}}).data
    assert h["digits"] == 100 and len(h["value"].replace(".", "")) == 100 and h["value"].startswith(d["value"][:-1])


def test_a_float_is_the_binary_value_and_a_string_the_decimal(fixture_lib):
    as_float = fixture_lib.call("evaluate_formula", {"id": "hall-factor", "inputs": {"S": 0.0001}}).data
    as_text = fixture_lib.call("evaluate_formula", {"id": "hall-factor", "inputs": {"S": "0.0001"}}).data
    assert as_float["value"] != as_text["value"] and as_float["value"][:17] == as_text["value"][:17]
    assert as_float["inputs_read"]["S"]["value"].startswith("0.000100000000000000004792173602385929598")
    assert as_text["inputs_read"]["S"] == {"given": "0.0001", "read_as": "exact decimal", "value": "0.0001"}
    assert not as_text["warnings"] and "floating-point number" in as_float["warnings"][0]
    # a float that is a short exact decimal already (0.5, 3.0) needs no warning
    quiet = fixture_lib.call("evaluate_formula", {"id": "kepler", "inputs": {"a": 1.5e11, "M": 1e22, "m": 0.5}}).data
    assert not any("floating-point" in w for w in quiet["warnings"])
    assert proven.exact_decimal(0.1) == "0.1000000000000000055511151231257827021181583404541015625"
    assert proven.exact_decimal(1e-300).startswith("1.000000000000000025059") and proven.exact_decimal(1e-300).endswith("e-300")
    assert proven.exact_decimal(3.0) == "3" and proven.exact_decimal(0.0) == "0"


def test_what_cannot_be_proven_is_computed_and_says_so(fixture_lib):
    # an infinite sum
    d = fixture_lib.call("evaluate_formula", {"id": "bcs-gap", "form": "exact", "digits": 15,
                                              "inputs": {"y": "7.80420292010394e-06", "T_c": "6.56"}}).data
    assert d["certainty"] == "computed, not proven" and d["backend"] == "mpmath" and "enclosure" not in d
    assert "infinite sum" in d["not_proven_because"] and "not a proof" in d["certainty_note"]
    # an integral over an infinite range
    t = json.loads((ROOT / "spec/fixtures/site/formulas/blackbody-band-emission-fraction.json").read_text())["pure"]["exact_definition"]["test_values"][0]
    d = fixture_lib.call("evaluate_formula", {"id": "blackbody-band-emission-fraction", "inputs": dict(t["at"]), "digits": 12}).data
    assert d["certainty"] == "computed, not proven" and "infinite range" in d["not_proven_because"]
    # an input that is solved for from another one
    with pytest.raises(StoodfastError) as e:
        fixture_lib.call("evaluate_formula", {"id": "bcs-gap", "form": "exact", "proven": True,
                                              "inputs": {"y": "7.80420292010394e-06", "T_c": "6.56"}})
    assert e.value.code == "refused" and e.value.details["reason"] == "not provable" and "infinite sum" in e.value.message


def _backend(bits=200):
    return proven.ArbBackend(30, Deadline(30), bits)


def _run(source: str, be, **values):
    return build(parse(source), be)({k: be.from_text(v) for k, v in values.items()})


def test_integrals_are_rigorous_and_never_cross_a_branch_cut_unseen():
    from flint import arb
    with proven.session():
        be = _backend()
        # the area of a half disc: sqrt has a branch point at each end of the range
        half = _run("def f(r):\n    return mp.quad(lambda x: mp.sqrt(r*r - x*x), [-r, r])", be, r="1")
        assert half.real.overlaps(arb.pi() / 2) and half.real.rel_accuracy_bits() > 150 and half.imag.contains(0)
        # a real integrand on a real path gives a real integral, exactly (no imaginary noise)
        real = _run("def f(r):\n    return mp.quad(lambda x: mp.sqrt(r*r + x*x), [-r, r])", be, r="1")
        assert real.imag.is_zero() and real.real.rel_accuracy_bits() > 150
        # a small integral keeps its digits (an absolute tolerance would return zero +/- something)
        tiny = _run("def f(a):\n    return mp.quad(lambda x: a * mp.exp(x), [0, 1])", be, a="1e-4000")
        assert tiny.real.rel_accuracy_bits() > 150
        # a pole on the path: not finite, so never "proven"
        be = _backend()
        pole = _run("def f(a):\n    return mp.quad(lambda x: 1 / (x - a), [0, 1])", be, a="0.5")
        assert not pole.is_finite() and be.stalled
        # an integrand that is not analytic stops at once with the reason
        with pytest.raises(NotProvable, match="mp.fabs"):
            _run("def f(a):\n    return mp.quad(lambda x: mp.fabs(x - a), [0, 1])", _backend(), a="0.5")
        # a log whose cut the path runs along: no finite enclosure (the integrand is complex there, and not analytic)
        be = _backend()
        cut = _run("def f(a):\n    return mp.quad(lambda x: mp.log(x - a), [0, 1])", be, a="2")
        assert not (cut.is_finite() and cut.real.rel_accuracy_bits() > 60)
        # an integral inside an integral: the area of the unit disc, as an integral of half-chords
        be = _backend(128)
        nested = _run("def f(r):\n    return mp.quad(lambda x: mp.quad(lambda y: 2 * mp.cos(0 * y), [0, mp.sqrt(r*r - x*x)]), [-r/2, r/2])", be, r="1")
        want = (arb(3).sqrt() / 2 + arb.pi() / 3)                 # 2 * integral of sqrt(1 - x^2) over [-1/2, 1/2]
        assert nested.real.overlaps(want) and nested.real.rel_accuracy_bits() > 60
        # infinite ranges and infinite sums are not pretended
        for source, word in (("def f(a):\n    return mp.quad(lambda x: mp.exp(-a*x), [0, mp.inf])", "infinite range"),
                             ("def f(a):\n    return mp.nsum(lambda n: a**n, [0, mp.inf])", "infinite sum"),
                             ("def f(a):\n    return mp.nsum(lambda n: a*n, [0, a])", "whole numbers")):
            with pytest.raises(NotProvable, match=word):
                _run(source, _backend(), a="0.5")
        # a finite sum is exact arithmetic on balls
        assert _run("def f(a):\n    return mp.nsum(lambda n: n*n, [1, a])", _backend(), a="100").real == arb(338350)


def test_a_root_search_is_proven_to_hold_exactly_one_root():
    from flint import arb
    with proven.session():
        be = _backend(300)
        root = _run("def f(a):\n    return mp.findroot(lambda x: x*x - a, 1)", be, a="2")
        assert root.real.overlaps(arb(2).sqrt()) and root.real.rel_accuracy_bits() > 250 and be.root_searches == 1
        # Kepler's equation
        e = _run("def f(M, ecc):\n    return mp.findroot(lambda E: E - ecc*mp.sin(E) - M, M)", _backend(300), M="0.6621578947368421", ecc="0.6603333333333333")
        assert e.real.str(25, radius=False).startswith("1.2980887149013704862")
        # a double root cannot be isolated; a kink is not analytic; a complex function is not a real root search
        for source, values in (("def f(a):\n    return mp.findroot(lambda x: (x - a)**2, 1)", {"a": "2"}),
                               ("def f(a):\n    return mp.findroot(lambda x: mp.fabs(x) - a, 1)", {"a": "2"}),
                               ("def f(a):\n    return mp.findroot(lambda x: mp.sqrt(x) - a, -3)", {"a": "2"})):
            with pytest.raises(NotProvable):
                _run(source, _backend(300), **values)


def test_numbers_are_exact_and_huge_and_tiny_values_keep_their_digits():
    from flint import arb, fmpq
    with proven.session():
        be = _backend(200)
        assert be.from_text("0.1").real.overlaps(arb(fmpq(1, 10))) and not be.from_text("0.1").real.overlaps(arb(0.1))
        assert be.from_float(0.1).real == arb(0.1)                # the binary value, exactly
        assert be.from_text("1e-65686175294").real.str(5, radius=False) == "1.0000e-65686175294"
        big = _run("def f(x):\n    return mp.exp(mp.exp(x))", be, x="30")
        assert big.is_finite() and big.real.rel_accuracy_bits() > 100          # about 10 to the power 4.6e12
        text, count = be.certified(big, 30)
        assert count == 30 and "e+" in text
        assert be.certified(be.acb(0), 30) == ("0", None)
        assert be.certified(be.acb(arb(0, 1e-30)), 30) == ("", 0)              # a ball around zero pins down no digit
        # a float literal in a form is the decimal as written, to every digit
        long_literal = _run("def f(x):\n    return x * 0.1234567890123456789012345678901234567890", be, x="1")
        assert long_literal.real.str(40, radius=False).startswith("0.123456789012345678901234567890123456789")
        enc = be.enclosure(be.from_text("31554140.376779286"), 20)
        assert D.create_decimal(enc["lower"]) <= D.create_decimal("31554140.376779286") <= D.create_decimal(enc["upper"])
    assert proven._scientific(123, -8) == "0.00000123" and proven._scientific(-164, -65686426728) == "-1.64e-65686426726"
    assert proven._scientific(5, 21) == "5e+21" and proven._scientific(3155414037, -2) == "31554140.37"


HOSTILE = [
    "__import__('os').system('id')", "1; import os", "nan", "inf", "-inf", "1e", "0x10", "1_000", "١٢٣", "1e999999999",
    " ", "", "1.2.3", "2**10", "1e-" + "9" * 30, "9" * 401, "(1)", "1j", "1e5e5", "\x00",
]


@pytest.mark.parametrize("value", HOSTILE)
def test_hostile_inputs_are_refused_before_any_arithmetic(fixture_lib, value):
    r = fixture_lib.run("evaluate_formula", {"id": "kepler", "inputs": {"a": value, "M": "1.989e30", "m": "5.972e24"}, "proven": True})
    assert r["ok"] is False and r["error"]["code"] == "invalid_input", r


def test_hostile_forms_and_extreme_values_stay_safe(fixture_lib, tmp_path):
    # a record whose form tries to run code is refused by the same whitelist, whatever the backend
    for bad in ("def f(x):\n    return __import__('os').system('id')",
                "def f(x):\n    return mp.quad.__globals__",
                "def f(x):\n    return (lambda: x)()",
                "def f(x):\n    return mp.findroot(lambda y: y - x, 1, solver='anderson')"):
        put_record(fixture_lib, {"id": "evil", "pure": {"exact_definition": {"python": {"target": bad}, "symbols": {"x": {}}}}})
        r = fixture_lib.run("evaluate_formula", {"id": "evil", "inputs": {"x": "1"}, "proven": True})
        assert r["ok"] is False and r["error"]["code"] == "refused" and "refused" in r["error"]["message"], r
    # the largest exponent a caller may give, the most digits, a power tower: an answer or a refusal, quickly
    put_record(fixture_lib, {"id": "tower", "pure": {"exact_definition": {
        "python": {"target": "def f(x):\n    return mp.exp(mp.exp(mp.exp(mp.exp(x))))"}, "symbols": {"x": {}}}}})
    r = fixture_lib.run("evaluate_formula", {"id": "tower", "inputs": {"x": "1e99999"}, "digits": 100})
    assert r["ok"] is False or r["data"]["certainty"] in ("proven digits", "computed, not proven")
    r = fixture_lib.run("evaluate_formula", {"id": "kepler", "inputs": {"a": "1e-99999", "M": "1e99999", "m": "1"}, "digits": 100, "proven": True})
    assert r["ok"] is True and r["data"]["certainty"] == "proven digits" and r["data"]["value"].endswith("e-199993")
    # a value that is exactly zero is proven as zero; a difference that cannot be told from zero is not proven
    put_record(fixture_lib, {"id": "zero", "pure": {"exact_definition": {
        "python": {"target": "def f(x):\n    return x - x"}, "symbols": {"x": {}}}}})
    z = fixture_lib.run("evaluate_formula", {"id": "zero", "inputs": {"x": "0.1"}, "proven": True})
    assert z["ok"] is False and "zero" in z["error"]["message"]
    put_record(fixture_lib, {"id": "nought", "pure": {"exact_definition": {
        "python": {"target": "def f(x):\n    return x * 0"}, "symbols": {"x": {}}}}})
    z = fixture_lib.run("evaluate_formula", {"id": "nought", "inputs": {"x": "0.1"}, "proven": True})
    assert z["ok"] is True and z["data"]["value"] == "0" and z["data"]["certainty"] == "proven digits"
    # a division by zero is not a value
    put_record(fixture_lib, {"id": "pole", "pure": {"exact_definition": {
        "python": {"target": "def f(x):\n    return 1 / (x - 1)"}, "symbols": {"x": {}}}}})
    assert fixture_lib.run("evaluate_formula", {"id": "pole", "inputs": {"x": "1"}, "proven": True})["ok"] is False


def test_the_time_allowed_is_kept(fixture_lib):
    put_record(fixture_lib, {"id": "slow", "pure": {"exact_definition": {
        "python": {"target": "def f(x):\n    return mp.quad(lambda t: mp.quad(lambda u: mp.sin(t*u*x)/(1 + u*u*t*t), [0, 40]), [0, 40])"},
        "symbols": {"x": {}}}}})
    fixture_lib.eval_time_limit = 0.5
    r = fixture_lib.run("evaluate_formula", {"id": "slow", "inputs": {"x": "3.7"}, "proven": True})
    assert r["ok"] is False and r["error"]["code"] == "timeout", r


def test_two_evaluations_at_once_do_not_share_a_precision(fixture_lib):
    import flint
    out, before = {}, flint.ctx.prec

    def work(name, digits):
        out[name] = fixture_lib.run("evaluate_formula", {"id": "hall-factor", "inputs": {"S": "0.0001"}, "digits": digits})
    threads = [threading.Thread(target=work, args=(f"t{k}", d)) for k, d in enumerate((20, 100, 35, 60))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    full = "1.066425860664042241953391428489245358808707592645114927647"
    for k, d in enumerate((20, 100, 35, 60)):
        r = out[f"t{k}"]
        assert r["ok"] and r["data"]["digits"] == d and r["data"]["certainty"] == "proven digits"
        assert r["data"]["value"][:min(d, 55)] == full[:min(d, 55)] or r["data"]["value"][:min(d, 55) - 1] == full[:min(d, 55) - 1]
    assert flint.ctx.prec == before                               # the process-wide precision is put back


def test_without_python_flint_the_package_computes_and_points_to_the_extra(fixture_lib, monkeypatch):
    monkeypatch.setattr(proven, "available", lambda: False)
    d = fixture_lib.call("evaluate_formula", {"id": "hall-factor", "inputs": {"S": "0.0001"}, "digits": 12}).data
    assert d["certainty"] == "computed, not proven" and d["backend"] == "mpmath" and "stoodfast[arb]" in d["proven_digits_hint"]
    r = fixture_lib.run("evaluate_formula", {"id": "hall-factor", "inputs": {"S": "0.0001"}, "proven": True})
    assert r["ok"] is False and r["error"]["code"] == "refused" and r["error"]["details"]["reason"] == "no ball arithmetic here"
    assert "stoodfast[arb]" in r["error"]["hint"]


def test_the_environment_can_name_the_calculator(fixture_lib, monkeypatch):
    monkeypatch.setenv("STOODFAST_BACKEND", "mpmath")
    assert fixture_lib.call("evaluate_formula", {"id": "hall-factor", "inputs": {"S": "0.0001"}}).data["backend"] == "mpmath"
    monkeypatch.setenv("STOODFAST_BACKEND", "float64")
    d = fixture_lib.call("evaluate_formula", {"id": "hall-factor", "inputs": {"S": "0.0001"}}).data
    assert d["backend"] == "float64" and d["inputs_read"]["S"]["read_as"].startswith("float64 value nearest")
    assert d["inputs_read"]["S"]["value"].startswith("0.000100000000000000004792")
    # asking for proven digits overrides it
    assert fixture_lib.call("evaluate_formula", {"id": "hall-factor", "inputs": {"S": "0.0001"}, "proven": True}).data["backend"] == "arb"
    monkeypatch.setenv("STOODFAST_BACKEND", "abacus")
    assert fixture_lib.run("evaluate_formula", {"id": "hall-factor", "inputs": {"S": "0.0001"}})["error"]["code"] == "invalid_input"


def test_command_line_shows_proven_digits(fixture_lib, capsys, monkeypatch):
    import stoodfast
    from stoodfast import cli
    monkeypatch.setattr(stoodfast, "_default", fixture_lib)
    monkeypatch.setattr(cli, "Library", lambda *a, **k: fixture_lib, raising=False)
    code = cli.main(["eval", "kepler", "a=1e308", "M=1.989e30", "m=5.972e24", "--proven", "--offline"])
    out = capsys.readouterr().out
    assert code == 0 and "5.45329463810406558087522012382e+452" in out and "Proven digits: all 30 shown" in out
    assert "5.45329463810406558087522012382314049923e+452" in out
    code = cli.main(["eval", "bcs-gap", "y=7.80420292010394e-06", "T_c=6.56", "--form", "exact", "--digits", "15", "--offline"])
    out = capsys.readouterr().out
    assert code == 0 and "Computed, not proven: 15 digits shown (no proof here: an infinite sum" in out
    code = cli.main(["eval", "bcs-gap", "y=7.80420292010394e-06", "T_c=6.56", "--form", "exact", "--proven", "--offline"])
    assert code == 1 and "no proven value" in capsys.readouterr().err


def test_the_report_script_counts_proven_digits():
    spec = importlib.util.spec_from_file_location("prove_test_values", ROOT / "scripts" / "prove_test_values.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    n = mod.PRINTED
    # the printed value is the correctly rounded 30-digit value of everything in the enclosure
    assert mod.digits_proven("1.23456789012345678901234567890", "1.2345678901234567890123456789004", "1.2345678901234567890123456789005") == (n, n)
    # a short printed value is its 30-digit form
    assert mod.digits_proven("2.5", "2.5", "2.5") == (n, n)
    # wrong from the 11th digit: ten digits proven correct, and provably no more than ten
    assert mod.digits_proven("1.98726591611538897e-27", "1.98726591619726449999e-27", "1.98726591619726450001e-27") == (10, 10)
    # an enclosure too wide to decide the last digits: fewer proven, more possible
    proven_digits, possible = mod.digits_proven("1.5000000000", "1.4999999", "1.5000001")
    assert proven_digits == 7 and possible == n
    assert mod.digits_proven("0", "0", "0") == (n, n) and mod.digits_proven("1e-40", "0", "0") == (0, 0)
    # numbers far outside float64
    assert mod.digits_proven("1.64801513134173885788212562819e-65686426726", "1.64801513134173885788212562819045e-65686426726",
                             "1.64801513134173885788212562819046e-65686426726") == (n, n)
    assert mod.reason_kind("an infinite sum (its tail has no rigorous bound here)").startswith("an infinite sum")
    assert mod.reason_kind("a root search whose function is not analytic near the root: an integrand that uses mp.re").startswith("a root search")
    assert mod.reason_kind("an integral could not be enclosed after 139024 evaluations of its integrand").startswith("an integral with a singular point")


# ---- test values of version 2: exact decimal inputs, each value with the digits known and how ----

def _exact_record(rows, target="def f(x):\n    return mp.exp(x)", version=2):
    pure = {"python": {"target": target}, "symbols": {"x": {}}, "test_values": rows}
    return {"id": "made-up", "pure": {"exact_definition": {**pure, **({"test_values_version": version} if version else {})}}}


E_01 = "1.10517091807564762481170782649"                     # exp(0.1), 0.1 being one tenth
PROVEN_ROW = {"at": {"x": "0.1"}, "value": E_01, "digits": 30, "certainty": "proven",
              "lower": "1.105170918075647624811707826490246668", "upper": "1.105170918075647624811707826490246669"}


def test_exact_inputs_are_read_as_decimals_and_two_enclosures_must_meet(fixture_lib):
    def run(record, **more):
        put_record(fixture_lib, record)
        return fixture_lib.run("evaluate_formula", {"id": "made-up", "inputs": {"x": "2"}, **more})
    r = run(_exact_record([PROVEN_ROW]), proven=True)
    assert r["ok"] and r["data"]["self_check"]["passed"] is True and "they meet" in r["data"]["self_check"]["compared"], r
    assert r["data"]["self_check"]["max_relative_difference"] < 1e-29 and not r["data"]["warnings"]
    # rows that say how they are known are of this kind even where the version is missing
    assert run(_exact_record([PROVEN_ROW], version=None), proven=True)["data"]["self_check"]["compared"]
    # a gap between the enclosures is a refusal at any size: here 2e-36 of the value, with every printed digit right
    apart = {**PROVEN_ROW, "lower": "1.105170918075647624811707826490246670", "upper": "1.105170918075647624811707826490246671"}
    far = {**PROVEN_ROW, "lower": "1.10517091807564762481170783", "upper": "1.10517091807564762481170784"}
    r = run(_exact_record([far]), proven=True)
    assert r["ok"] is False and r["error"]["code"] == "refused" and "disagree" in r["error"]["message"], r
    r = run(_exact_record([apart]), proven=True, digits=60)
    assert r["ok"] is False or r["data"]["self_check"]["passed"] is True          # closer than the check's own precision can tell
    # the same inputs read as float64 values would be another number: the old shape's value is refused in the new one
    old = {"at": {"x": "0.1"}, "value": "1.10517091807564763094663882346", "digits": 30, "certainty": "proven",
           "lower": "1.105170918075647630946638823460", "upper": "1.105170918075647630946638823461"}
    assert run(_exact_record([old]), proven=True)["ok"] is False


def test_the_old_shape_still_reads_its_inputs_as_float64_values(fixture_lib):
    from decimal import Decimal, localcontext
    with localcontext() as ctx:
        ctx.prec = 60
        at_float = str(Decimal(0.1).exp().quantize(Decimal(1).scaleb(-29)))
    put_record(fixture_lib, _exact_record([{"at": {"x": "0.1"}, "value": at_float}], version=None))
    r = fixture_lib.run("evaluate_formula", {"id": "made-up", "inputs": {"x": "2"}, "proven": True})
    assert r["ok"] and r["data"]["self_check"]["max_relative_difference"] < 1e-28 and r["data"]["self_check"]["tolerance"] == 1e-6


@pytest.mark.parametrize("backend", ["mpmath", "float64"])
def test_a_row_is_held_to_the_digits_it_states(fixture_lib, monkeypatch, backend):
    monkeypatch.setenv("STOODFAST_BACKEND", backend)

    def run(**row):
        put_record(fixture_lib, _exact_record([{"at": {"x": "0.1"}, "certainty": "computed", **row}]))
        return fixture_lib.run("evaluate_formula", {"id": "made-up", "inputs": {"x": "2"}, "digits": 14})
    r = run(value="1.1051709", digits=8)                      # right to every digit it states: no refusal, and no digit held back
    assert r["ok"] and r["data"]["digits"] == 14 and r["data"]["value"].startswith("7.389056098930"), r
    assert "beyond_stated" not in r["data"]["self_check"] and not any("reproduces" in w for w in r["data"]["warnings"])
    assert run(value="1.1052709", digits=8)["ok"] is False     # wrong in a digit it states
    assert run(value=E_01, digits=30)["ok"] is True
