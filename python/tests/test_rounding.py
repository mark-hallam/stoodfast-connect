"""The rounding rule for values shown: to the digits asked for, a half to the even digit (stoodfast.rounding)."""
from __future__ import annotations

import random
from decimal import ROUND_HALF_EVEN, Context, Decimal

import pytest

from conftest import put_record
from stoodfast import rounding
from stoodfast.safe_eval import Deadline, FloatBackend, MpBackend

EVEN = {n: Context(prec=n, rounding=ROUND_HALF_EVEN) for n in range(1, 101)}
# the exact value, the digits asked, what the rule gives: to the even digit, up and down; just off the half way point
TIES = [("1.0000025", 7, "1.000002"), ("1.0000035", 7, "1.000004"), ("-1.0000025", 7, "-1.000002"), ("9.9999995", 7, "10.00000"),
        ("1.00000250000000000000000000000000001", 7, "1.000003"), ("1.00000249999999999999999999999999999", 7, "1.000002"),
        ("0.9999490168299375", 15, "0.999949016829938"), ("0.9999490168299365", 15, "0.999949016829936")]


def test_the_rule_on_whole_numbers():
    rng = random.Random(20261216)
    for _ in range(4000):
        n, digits = rng.randint(-10 ** rng.randint(1, 40), 10 ** rng.randint(1, 40)), rng.randint(1, 35)
        if rng.random() < 0.5:
            n = int(str(n)[:digits + 1] + "5" + "0" * rng.randint(0, 5))          # half way, or close by
        if n == 0:
            continue
        m, k = rounding.half_even(n, digits)
        assert len(str(abs(m))) == digits and Decimal(f"{m}e{k}") == EVEN[digits].create_decimal(n), (n, digits)
    assert rounding.between(1249, 1251, 2) == (12, 2, False) and rounding.between(1349, 1351, 2) == (14, 2, False)
    assert rounding.between(1251, 1259, 2) == (13, 2, True) and rounding.between(1249, 1351, 2) is None
    assert rounding.between(9949, 9951, 2) == (10, 3, False)                          # 99 and 100: the even one is 100


def _value(lib, x, digits, **more):
    return lib.run("evaluate_formula", {"id": "itself", "inputs": {"x": x}, "digits": digits, **more})


@pytest.mark.arb
def test_proven_values_follow_the_rule(fixture_lib):
    put_record(fixture_lib, {"id": "itself", "pure": {"exact_definition": {"python": {"target": "def f(x):\n    return x * 3 / 3"}, "symbols": {"x": {}}}}})
    for x, digits, want in TIES:
        r = _value(fixture_lib, x, digits, proven=True)
        assert r["ok"] and r["data"]["value"] == want, (x, r)
        assert ("half way point" in r["data"]["certainty_note"]) is (len(x) < 25), (x, r["data"]["certainty_note"])


@pytest.mark.arb
def test_every_number_in_a_settled_enclosure_rounds_to_the_value_shown(fixture_lib):
    rng = random.Random(7)
    put_record(fixture_lib, {"id": "itself", "pure": {"exact_definition": {"python": {"target": "def f(x):\n    return mp.sin(x) * mp.exp(x)"}, "symbols": {"x": {}}}}})
    for _ in range(150):
        digits = rng.randint(6, 40)
        d = _value(fixture_lib, f"{rng.uniform(0.1, 3):.12f}", digits, proven=True)["data"]
        ends = {EVEN[digits].create_decimal(d["enclosure"][e]) for e in ("lower", "upper")}
        assert ends == {Decimal(d["value"])} and "half way" not in d["certainty_note"]


def test_computed_values_follow_the_rule():
    for x, digits, want in TIES:
        if len(x) > 25:
            continue                                             # this close to half way only a proof can tell
        be = MpBackend(digits, Deadline(60), 30)
        v = be.binop("div", be.binop("mul", be.from_text(x), be.from_text("3")), be.from_text("3"))
        assert Decimal(be.to_text(v)) == Decimal(want), x
        if len(x) < 18:
            assert Decimal(FloatBackend(digits, Deadline(60)).to_text(float(x))) == Decimal(want), x
    # the layout is what it was
    be = MpBackend(12, Deadline(60))
    assert be.to_text(be.from_text("2.5e-30")) == "2.50000000000e-30" and be.to_text(be.from_text("1234.5")) == "1234.50000000"
