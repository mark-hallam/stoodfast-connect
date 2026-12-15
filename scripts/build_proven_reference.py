#!/usr/bin/env python3
"""Reference values for the hosted proving calculator: spec/proven-reference.json.

    python scripts/build_proven_reference.py            (needs the packages of python[test]: mpmath and python-flint)

For every form of the fixture site, at three of its test points (read as the record means them: exact decimals, or float64 values) and
three random points inside the ranges the record states (read as exact decimals), it writes what two independent
calculators give: mpmath at 60 digits, and the Python package's proven value at 30 digits with its enclosure. The
Worker's tests then check that every hosted enclosure contains the mpmath value, and that hosted and Python agree on the
digits wherever both prove them (worker/test/proven.test.ts). Digits are written in groups of five. Nothing
here reads the network.
"""
from __future__ import annotations

import json
import random
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python" / "tests"))

from conftest import _library_over, _updated_cache  # noqa: E402
from stoodfast.errors import StoodfastError  # noqa: E402
from stoodfast.safe_eval import exact_points  # noqa: E402


def grouped(text: str) -> str:
    """The digits after the point in groups of five, as printed tables of functions show them (the reader drops the spaces)."""
    if text.startswith("("):
        return text
    mantissa, e, exponent = text.partition("e")
    whole, dot, digits = mantissa.partition(".")
    return whole + dot + " ".join(digits[i:i + 5] for i in range(0, len(digits), 5)) + e + exponent


def as_json_number(text: str, exact: bool):
    """A test point as a caller gives it: the decimal text where the record's inputs are exact decimals; otherwise the
    float64 value it was printed from, or the decimal text when it is longer."""
    if exact:
        return text
    mantissa = text.lower().split("e")[0].lstrip("+-").replace(".", "").lstrip("0")
    x = float(text)
    return x if len(mantissa) <= 17 and (x == 0) == (not mantissa) and 2.3e-308 < abs(x or 1) < 1.7e308 else text


# one line for each function the hosted calculator can prove (the functions of js/src/evaluate.ts), at an ordinary point
FUNCTIONS = """mp.mpf(3) / 7 * x | mp.power(2.5, mp.mpf(1) / 3) | mp.exp(0.7) | mp.expm1(1e-9) | mp.log(2.5) | mp.log(10, 3) | mp.log10(2.5)
mp.log1p(1e-9) | mp.sqrt(2) | mp.cbrt(5) | mp.root(7, 5) | mp.sin(0.7) | mp.cos(0.7) | mp.tan(0.7) | mp.asin(0.7) | mp.acos(0.7)
mp.atan(0.7) | mp.atan2(-0.7, -1.3) | mp.sinh(0.7) | mp.cosh(0.7) | mp.tanh(0.7) | mp.asinh(0.7) | mp.acosh(1.7) | mp.atanh(0.7)
mp.sec(0.7) | mp.csc(0.7) | mp.cot(0.7) | mp.sech(0.7) | mp.csch(0.7) | mp.coth(0.7) | mp.sinc(0.7) | mp.cospi(0.3) | mp.sinpi(0.3)
mp.fabs(-2.5) | mp.sign(-2.5) | mp.floor(2.5) | mp.ceil(2.5) | mp.re(2.5) | mp.gamma(3.7) | mp.loggamma(3.7) | mp.digamma(3.7)
mp.polygamma(2, 3.7) | mp.factorial(4.2) | mp.beta(2.3, 3.4) | mp.binomial(7.5, 3) | mp.rf(2.5, 4) | mp.ff(7.5, 3)
mp.erf(0.7) | mp.erfc(5.7) | mp.erfi(0.7) | mp.erfinv(0.7) | mp.zeta(3.3) | mp.zeta(3.3, 0.7) | mp.altzeta(1.3) | mp.polylog(2.5, -3.7)
mp.lerchphi(0.4, 2.5, 1.5) | mp.lambertw(2.5) | mp.lambertw(-0.2, -1) | mp.besselj(1.5, 2.5) | mp.bessely(1.5, 2.5)
mp.besseli(1.5, 2.5) | mp.besselk(1.5, 2.5) | mp.re(mp.hankel1(1, 2.5)) + mp.im(mp.hankel2(1, 2.5)) | mp.struveh(1.5, 2.5) | mp.struvel(1.5, 2.5)
mp.ber(0, 2.5) | mp.bei(0, 2.5) | mp.ker(0, 2.5) | mp.kei(0, 2.5) | mp.airyai(1.3) | mp.airybi(1.3) | mp.ei(1.3) | mp.e1(1.3) | mp.expint(2, 1.3)
mp.si(1.3) | mp.ci(1.3) | mp.fresnels(1.3) | mp.fresnelc(1.3) | mp.gammainc(2.5, 1.3) | mp.gammainc(2.5, 0, 1.3) | mp.gammainc(2.5, 0.4, 1.3)
mp.gammainc(2.5, 0.4, mp.inf) | mp.ellipk(0.4) | mp.ellipe(0.4) | mp.ellipe(0.7, 0.4) | mp.ellipf(0.7, 0.4) | mp.ellippi(0.3, 0.4) | mp.ellippi(0.3, 0.7, 0.4)
mp.agm(1.3) | mp.agm(1.3, 2.7) | mp.hyp0f1(1.5, 0.7) | mp.hyp1f1(0.5, 1.5, -2.7) | mp.hyp2f1(0.5, 1.5, 2.5, -0.7) | mp.hyperu(0.5, 1.5, 2.7)
mp.legendre(3, 0.7) | mp.hermite(3, 0.7) | mp.laguerre(3, 0.5, 0.7) | mp.chebyt(3, 0.7) | mp.chebyu(3, 0.7)
mp.nsum(lambda n: 1 / (n * n + x), [1, 25]) | mp.nprod(lambda n: 1 + x / (n * n), [1, 25]) | mp.findroot(lambda t: mp.cos(t) - t, 1)
mp.pi * mp.e * mp.euler"""


def functions() -> list:
    from stoodfast.safe_eval import Deadline, MpBackend, build, parse
    out = []
    for expression in (e.strip() for line in FUNCTIONS.splitlines() for e in line.split("|")):
        be = MpBackend(60, Deadline(60), 25)
        # the numbers written in an expression are exact decimals for the prover: give mpmath the same
        value = build(parse(f"def f(x):\n    return {expression}\n"), _Exact(be))({"x": be.from_text("1")})
        value = getattr(value, "real", value) if not isinstance(value, be.ctx.mpf) else value
        out.append({"expression": expression, "value": grouped(be.to_text(value, 60))})
    return out


class _Exact:
    """The mpmath backend, reading each number of a form as the decimal written."""

    def __init__(self, be):
        self._be = be

    def __getattr__(self, name):
        return getattr(self._be, name)

    def literal(self, text, v):
        return self._be.from_text(text) if text else self._be.number(v)


def main() -> int:
    rng = random.Random(20261215)
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        lib = _library_over(_updated_cache(Path(tmp)), Path(tmp) / "own")
        for fid in sorted(lib._catalog()[0]):
            try:
                record, _ = lib._record(fid)
            except StoodfastError:
                continue
            for form, part in (("exact", "exact_definition"), ("most_exact", "most_exact_formula")):
                p = (record.get("pure") or {}).get(part)
                if not (isinstance(p, dict) and isinstance((p.get("python") or {}).get("target"), str) and p.get("test_values")):
                    continue
                symbols, names = p.get("symbols") or {}, list(p["test_values"][0]["at"])
                points = [{k: as_json_number(str(v), exact_points(p)) for k, v in t["at"].items()} for t in p["test_values"][:3]]
                ranges = {n: (symbols.get(n) or {}).get("range") for n in names}
                if all(isinstance(r, list) and len(r) == 2 and float(r[0]) < float(r[1]) for r in ranges.values()):
                    points += [{n: f"{float(r[0]) + (float(r[1]) - float(r[0])) * rng.random():.7g}" for n, r in ranges.items()} for _ in range(3)]
                for at in points:
                    row = {"id": fid, "form": form, "inputs": at}
                    try:
                        ref, _c = lib.evaluate_formula(fid, at, form=form, digits=60, time_limit=20, backend="mpmath", _unchecked=True)
                        if "j" not in ref["value"]:
                            row["mpmath"] = grouped(ref["value"])
                    except StoodfastError:
                        pass
                    try:
                        got, _c = lib.evaluate_formula(fid, at, form=form, digits=30, time_limit=10, backend="arb", _unchecked=True)
                        row["proven"] = {"value": grouped(got["value"]), "lower": grouped(got["enclosure"]["lower"]), "upper": grouped(got["enclosure"]["upper"]), "bits": got["bits"]}
                    except StoodfastError as e:
                        row["not_proven_because"] = str(e.details.get("not_proven_because") or e.message)[:120]
                    rows.append(row)
            print(fid, len(rows), file=sys.stderr)
    table = functions()
    out = {"about": "Reference values on the fixture site, written by scripts/build_proven_reference.py: mpmath at 60 digits, and "
                    "the Python package's proven digits; and mpmath's value of every function the hosted calculator can prove. Read by worker/test/proven.test.ts.", "points": rows}
    (ROOT / "spec" / "proven-reference.json").write_text(
        '{\n "about": ' + json.dumps(out["about"]) + ',\n "functions": [\n  ' + ",\n  ".join(json.dumps(r) for r in table) + '\n ],\n "points": [\n  ' + ",\n  ".join(json.dumps(r) for r in rows) + "\n ]\n}\n", encoding="utf-8")
    print(f"{len(rows)} points, {sum('mpmath' in r for r in rows)} with an mpmath value, {sum('proven' in r for r in rows)} proven")
    return 0


if __name__ == "__main__":
    sys.exit(main())
