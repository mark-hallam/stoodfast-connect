"""The whitelist evaluator: what it accepts, and hostile input it must refuse."""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path

import pytest

import stoodfast
from stoodfast import InvalidInput, Refused, UnsafeFormula
from stoodfast.errors import EvaluationTimeout, NeedsMpmath
from stoodfast.safe_eval import Deadline, FloatBackend, MpBackend, build, constant_value, parse, read_number

from conftest import put_record

GOOD = "def f(x, y):\n    return (mp.mpf(3)/4 * mp.power(x, mp.mpf(2)) + mp.exp(-y) * mp.pi)\n"

HOSTILE = {
    "import statement": "def f(x):\n    import os\n    return x\n",
    "__import__ call": "def f(x):\n    return __import__('os').system('touch /tmp/stoodfast-pwned')\n",
    "builtin open": "def f(x):\n    return open('/etc/passwd').read()\n",
    "eval": "def f(x):\n    return eval('1+1')\n",
    "exec": "def f(x):\n    return exec('import os')\n",
    "dunder attribute on argument": "def f(x):\n    return x.__class__.__mro__\n",
    "dunder attribute on mp": "def f(x):\n    return mp.__class__\n",
    "attribute of a function": "def f(x):\n    return mp.exp.__globals__\n",
    "globals through findroot": "def f(x):\n    return mp.findroot.__globals__['__builtins__']\n",
    "function not on the whitelist": "def f(x):\n    return mp.workdps(10)\n",
    "mp internals": "def f(x):\n    return mp._mpf_module.sys.modules\n",
    "bare function reference": "def f(x):\n    return mp.exp\n",
    "subscript": "def f(x):\n    return x[0]\n",
    "string constant": "def f(x):\n    return 'rm -rf /'\n",
    "f-string": "def f(x):\n    return f'{x}'\n",
    "bytes constant": "def f(x):\n    return b'x'\n",
    "complex constant": "def f(x):\n    return 1j\n",
    "boolean constant": "def f(x):\n    return True\n",
    "list comprehension": "def f(x):\n    return [i for i in x]\n",
    "generator": "def f(x):\n    return mp.exp(i for i in x)\n",
    "conditional expression": "def f(x):\n    return 1 if x else 2\n",
    "comparison": "def f(x):\n    return x < 1\n",
    "boolean operator": "def f(x):\n    return x and 1\n",
    "walrus": "def f(x):\n    return (y := x)\n",
    "await": "async def f(x):\n    return await x\n",
    "keyword argument": "def f(x):\n    return mp.quad(lambda t: t, [0, 1], maxdegree=99)\n",
    "starred argument": "def f(x):\n    return mp.exp(*x)\n",
    "default argument": "def f(x=__import__('os')):\n    return x\n",
    "varargs": "def f(*x):\n    return 1\n",
    "kwargs": "def f(**x):\n    return 1\n",
    "decorator": "@mp.exp\ndef f(x):\n    return x\n",
    "annotation": "def f(x: __import__('os')):\n    return x\n",
    "return annotation": "def f(x) -> __import__('os'):\n    return x\n",
    "two statements": "def f(x):\n    y = x\n    return y\n",
    "statement after the function": "def f(x):\n    return x\nimport os\n",
    "two functions": "def f(x):\n    return x\ndef g(x):\n    return x\n",
    "class": "class F:\n    pass\n",
    "bare expression": "__import__('os').system('id')\n",
    "global name": "def f(x):\n    return y\n",
    "name of a builtin": "def f(x):\n    return print\n",
    "shadowing mp": "def f(mp):\n    return mp.exp(1)\n",
    "dunder parameter": "def f(__class__):\n    return __class__\n",
    "lambda outside a higher-order call": "def f(x):\n    return (lambda: x)\n",
    "lambda as a later argument": "def f(x):\n    return mp.exp(1, lambda t: t)\n",
    "lambda shadowing mp": "def f(x):\n    return mp.quad(lambda mp: mp.exp(1), [0, 1])\n",
    "lambda with default": "def f(x):\n    return mp.quad(lambda t=__import__('os'): t, [0, 1])\n",
    "call of a call": "def f(x):\n    return mp.exp(x)(1)\n",
    "call of an argument": "def f(x):\n    return x(1)\n",
    "matrix multiplication": "def f(x):\n    return x @ x\n",
    "floor division": "def f(x):\n    return x // 2\n",
    "modulo": "def f(x):\n    return x % 2\n",
    "left shift (memory bomb)": "def f(x):\n    return 1 << 10000000000\n",
    "bitwise not": "def f(x):\n    return ~x\n",
    "set literal": "def f(x):\n    return {x}\n",
    "dict literal": "def f(x):\n    return {x: x}\n",
    "nested list": "def f(x):\n    return mp.quad(lambda t: t, [[0, 1]])\n",
    "huge integer literal": "def f(x):\n    return " + "9" * 5000 + "\n",
    "infinite float literal": "def f(x):\n    return 1e999\n",
    "ellipsis": "def f(x):\n    return ...\n",
    "none": "def f(x):\n    return None\n",
    "yield": "def f(x):\n    return (yield x)\n",
    "try": "def f(x):\n    try:\n        return x\n    finally:\n        pass\n",
    "with": "def f(x):\n    with open('x') as g:\n        return 1\n",
    "syntax error": "def f(x):\n    return (\n",
    "nul byte": "def f(x):\n    return x\x00\n",
    "not text": 12345,
}


def test_accepts_the_library_form():
    parsed = parse(GOOD)
    assert parsed.args == ["x", "y"]
    assert parsed.mp_names == {"mpf", "power", "exp", "pi"}
    be = MpBackend(30, Deadline(10))
    value = build(parsed, be)({"x": be.from_text("2"), "y": be.from_text("0")})
    assert be.rel_diff(value, be.from_text("3") + be.constant("pi")) < 1e-35


@pytest.mark.parametrize("name", sorted(HOSTILE))
def test_refuses_hostile_or_foreign_forms(name):
    with pytest.raises(UnsafeFormula) as err:
        parse(HOSTILE[name])
    assert err.value.code == "refused"


def test_oversized_and_deep_forms_are_refused():
    with pytest.raises(UnsafeFormula):
        parse("def f(x):\n    return " + "x + " * 60_000 + "x\n")
    with pytest.raises(UnsafeFormula):
        parse("def f(x):\n    return " + "(" * 5000 + "x" + ")" * 5000 + "\n")
    with pytest.raises(UnsafeFormula):
        parse("def f(x):\n    return " + " + ".join(["mp.exp(x)"] * 25_000) + "\n")     # too many nodes, under the size limit


def test_no_eval_exec_compile_or_import_machinery_in_the_package():
    """The claim in safe_eval's docstring, checked on the source of the whole package."""
    banned = {"eval", "exec", "compile", "__import__", "execfile", "getattr_static"}
    pkg = Path(stoodfast.__file__).parent
    for path in pkg.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in banned, f"{path.name} calls {node.func.id}()"
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] + [getattr(node, "module", "") or ""]
                assert not {"pickle", "marshal", "subprocess", "importlib.util", "ctypes"} & set(names), path.name


def test_a_record_whose_python_form_imports_os_is_refused(lib, tmp_path):
    marker = tmp_path / "pwned"
    record, _ = lib._record("kepler")
    evil = json.loads(json.dumps(record))
    evil["id"] = "evil-formula"
    evil["pure"]["exact_definition"]["python"]["target"] = (
        f"def f(G, M, a, m):\n    import os\n    os.system('touch {marker}')\n    return a\n")
    local = stoodfast.Library(stoodfast.Store(mode="offline", cache_dir=tmp_path / "c"))
    put_record(local, evil)
    result = local.run("evaluate_formula", {"id": "evil-formula", "inputs": {"a": 1, "M": 1, "m": 1}})
    assert result["ok"] is False and result["error"]["code"] == "refused"
    assert "pure form refused" in result["error"]["message"]
    assert not marker.exists()

    # the same attack hidden in an expression, and in the form that would not have been chosen
    for target in ("def f(G, M, a, m):\n    return __import__('os').system('touch %s')\n" % marker,
                   "def f(G, M, a, m):\n    return mp.quad(lambda t: t.__class__.__bases__[0].__subclasses__(), [0, 1])\n"):
        evil["pure"]["exact_definition"]["python"]["target"] = target
        put_record(local, evil)
        result = local.run("evaluate_formula", {"id": "evil-formula", "inputs": {"a": 1, "M": 1, "m": 1}})
        assert result["ok"] is False and result["error"]["code"] == "refused", result
    evil["pure"]["exact_definition"]["python"]["target"] = record["pure"]["exact_definition"]["python"]["target"]
    evil["pure"]["most_exact_formula"] = dict(evil["pure"]["exact_definition"],
                                              python={"target": "def f(a):\n    import os\n    return a\n"})
    put_record(local, evil)
    result = local.run("evaluate_formula", {"id": "evil-formula", "inputs": {"a": 1, "M": 1, "m": 1}})
    assert result["error"]["code"] == "refused"                    # one hostile form taints the whole record
    assert not marker.exists()


def test_a_record_that_lies_about_its_test_values_gets_no_number(lib, tmp_path):
    record, _ = lib._record("kepler")
    wrong = json.loads(json.dumps(record))
    wrong["id"] = "wrong-formula"
    # a harmless but different expression: the self-check against the record's own test values must catch it
    wrong["pure"]["exact_definition"]["python"]["target"] = "def f(G, M, a, m):\n    return (a * M * m * G)\n"
    local = stoodfast.Library(stoodfast.Store(mode="offline", cache_dir=tmp_path / "c"))
    put_record(local, wrong)
    result = local.run("evaluate_formula", {"id": "wrong-formula", "inputs": {"a": 1, "M": 1, "m": 1}})
    assert result["ok"] is False and result["error"]["code"] == "refused"
    assert "did not reproduce the test values" in result["error"]["message"]


def test_runaway_evaluation_is_stopped():
    src = ("def f(x):\n    return mp.quad(lambda a: mp.quad(lambda b: mp.quad(lambda c: mp.quad(lambda d: "
           "mp.besselj(a, b * c * d + x), [0, 50]), [0, 50]), [0, 50]), [0, 50])\n")
    be = MpBackend(30, Deadline(0.3))
    with pytest.raises(EvaluationTimeout):
        build(parse(src), be)({"x": be.from_text("1")})


def test_float_backend_does_elementary_maths_and_asks_for_mpmath_otherwise():
    be = FloatBackend(15, Deadline(5))
    assert abs(build(parse(GOOD), be)({"x": 2.0, "y": 0.0}) - (3 + 3.141592653589793)) < 1e-12
    with pytest.raises(NeedsMpmath):
        build(parse("def f(x):\n    return mp.quad(lambda t: t, [0, x])\n"), be)
    with pytest.raises(NeedsMpmath):
        build(parse("def f(x):\n    return mp.polylog(2, x)\n"), be)


@pytest.mark.parametrize("value", ["__import__('os')", "1; import os", "0x10", "1e", "--1", "nan", "inf", "1_000", "１２", "",
                                   " ", "1e999999", "1+1", "mp.pi", [1], {"a": 1}, None, True, float("nan"), float("inf")])
def test_inputs_that_are_not_plain_numbers_are_refused(value):
    with pytest.raises(InvalidInput):
        read_number("x", value, MpBackend(15, Deadline(5)))


def test_inputs_keep_their_digits():
    be = MpBackend(40, Deadline(5))
    assert be.to_text(read_number("x", "0.1", be), 30) == "0.100000000000000000000000000000"
    assert read_number("x", 3, be) == 3 and read_number("x", " 1.5e-3 ", be) == be.from_text("0.0015")


def test_constant_definitions_are_arithmetic_only():
    be = MpBackend(30, Deadline(5))
    h = be.from_text("6.62607015e-34")
    assert be.rel_diff(constant_value("h/(2*pi)", {"h": h}, be), h / (2 * be.constant("pi"))) < 1e-35
    assert constant_value("6.02214076e23", {}, be) == be.from_text("6.02214076e23")
    for bad in ("__import__('os')", "h.__class__", "open('x')", "h if h else 1", "[h]", "unknown_name", "lambda: 1"):
        with pytest.raises(UnsafeFormula):
            constant_value(bad, {"h": h}, be)


def test_limits_on_inputs(lib):
    too_many = {f"x{i}": 1 for i in range(65)}
    assert lib.run("evaluate_formula", {"id": "kepler", "inputs": too_many})["error"]["code"] == "invalid_input"
    assert lib.run("evaluate_formula", {"id": "kepler", "inputs": {"a b": 1}})["error"]["code"] == "invalid_input"
    assert lib.run("evaluate_formula", {"id": "kepler", "inputs": {"a": "9" * 401, "M": 1, "m": 1}})["error"]["code"] == "invalid_input"
    assert lib.run("evaluate_formula", {"id": "kepler", "inputs": {"a": 1, "M": 1, "m": 1}, "digits": 100000})["error"]["code"] == "invalid_input"
    assert lib.run("evaluate_formula", {"id": "kepler", "inputs": "a=1"})["error"]["code"] == "invalid_input"
    assert lib.run("search_formulas", {"query": "x" * 301})["error"]["code"] == "invalid_input"
    assert not os.path.exists("/tmp/stoodfast-pwned")


def test_a_self_check_cut_short_never_counts_as_passed(lib, monkeypatch):
    """Running out of time part-way through the check must give a refusal, not a number
    'verified' by the one or two test points that happened to be reached."""
    from stoodfast import safe_eval
    args = {"id": "kepler", "inputs": {"a": 1e8, "M": 1e24, "m": 1e18}, "digits": 12}
    calls = {"n": 0, "limit": None}

    def check(self):
        calls["n"] += 1
        if calls["limit"] is not None and calls["n"] > calls["limit"]:
            raise EvaluationTimeout("out of time")
    monkeypatch.setattr(safe_eval.Deadline, "check", check)
    full = lib.run("evaluate_formula", args)
    assert full["ok"] and full["data"]["self_check"]["points"] == 5
    total = calls["n"]
    per_evaluation = total // 7                                   # the value, five test points, then the value again at a higher precision
    for reached in (1, 2, 3, 4):                                  # time runs out after this many test points
        calls.update(n=0, limit=per_evaluation * (1 + reached) + per_evaluation // 2)
        cut = lib.run("evaluate_formula", args)
        assert cut["ok"] is False and cut["error"]["code"] == "timeout", (reached, cut)
        assert cut["error"]["details"]["self_check"]["points"] == reached
        assert f"only {reached} of 5" in cut["error"]["message"]
    calls.update(n=0, limit=per_evaluation // 2)                  # not even the value: also a timeout
    assert lib.run("evaluate_formula", args)["error"]["code"] == "timeout"
    calls.update(n=0, limit=per_evaluation * 6 + per_evaluation // 2)     # checked, but not confirmed at a higher precision
    unconfirmed = lib.run("evaluate_formula", args)
    assert unconfirmed["ok"] is False and unconfirmed["error"]["code"] == "timeout" and "confirmed" in unconfirmed["error"]["message"]


def test_fewer_digits_are_shown_only_when_every_test_point_supports_them(lib, tmp_path):
    record, _ = lib._record("kepler")
    off = json.loads(json.dumps(record))
    off["id"] = "slightly-off"
    # test values that the form reproduces to about 9 digits only
    for t in off["pure"]["exact_definition"]["test_values"]:
        t["value"] = t["value"][:10] + "5" + t["value"][11:]
    local = stoodfast.Library(stoodfast.Store(mode="offline", cache_dir=tmp_path / "c"))
    put_record(local, off)
    r = local.run("evaluate_formula", {"id": "slightly-off", "inputs": {"a": 1e8, "M": 1e24, "m": 1e18}, "digits": 20})
    assert r["ok"] and r["data"]["digits"] < 12 and r["data"]["self_check"]["reduced_to_digits"] == r["data"]["digits"]
    assert any("digits only" in w for w in r["data"]["warnings"])
    # one test value far off: no digits can be trusted, so no value
    off["pure"]["exact_definition"]["test_values"][-1]["value"] = "1.0"
    put_record(local, off)
    assert local.run("evaluate_formula", {"id": "slightly-off", "inputs": {"a": 1e8, "M": 1e24, "m": 1e18}})["error"]["code"] == "refused"


def _cancelling_record(lib):
    """A record whose form is (1 + x) - 1: exact for ordinary x, and all cancellation for a tiny one."""
    record, _ = lib._record("kepler")
    rec = json.loads(json.dumps(record))
    rec["id"] = "one-plus-x-minus-one"
    pure = rec["pure"]["exact_definition"]
    pure["python"] = {"target": "def f(x):\n    return ((mp.mpf(1) + x) + mp.mpf(-1))\n"}
    pure["symbols"] = {"x": {"unit": "1", "meaning": "a number"}}
    pure["constants"] = []
    pure["test_values"] = [{"at": {"x": str(v)}, "value": str(v)} for v in (0.5, 1.0, 2.0, 4.0, 8.0)]
    rec["pure"] = {"exact_definition": pure}
    return rec


def test_double_precision_never_returns_a_number_it_cannot_hold_or_cannot_tell_from_zero(lib, tmp_path):
    from stoodfast.safe_eval import Deadline, FloatBackend, MIN_NORMAL, build, judge, meaningful_digits, parse
    be = FloatBackend(15, Deadline(5))

    def run(source, **values):
        be.reset()
        return build(parse(source), be)({k: float(v) for k, v in values.items()})
    # underflow: zero (or a value below full precision) from non-zero terms is not a result
    for source, values in (("def f(x):\n    return mp.exp(x)\n", {"x": -1000}), ("def f(x):\n    return x * x\n", {"x": 1e-200}),
                           ("def f(x):\n    return mp.power(mp.exp(x), mp.mpf(-1))\n", {"x": 1000}), ("def f(x):\n    return mp.erfc(x)\n", {"x": 40}),
                           ("def f(x):\n    return x / mp.exp(mp.mpf(700))\n", {"x": 1e-10})):
        assert judge(run(source, **values), be) == "underflow", source
    assert judge(run("def f(x):\n    return x * x * x\n", x=1e308), be) == "overflow"
    assert judge(run("def f(x):\n    return mp.exp(x) * mp.exp(mp.mpf(-1) * x)\n", x=1000), be) == "undefined"
    # an honest zero is still a zero: a zero input, the logarithm of one, a whole-number difference
    for source, values in (("def f(x):\n    return x * mp.exp(mp.mpf(2))\n", {"x": 0}), ("def f(x):\n    return mp.log(x)\n", {"x": 1}),
                           ("def f(x):\n    return x + mp.mpf(-3)\n", {"x": 3})):
        value = run(source, **values)
        assert value == 0 and judge(value, be) is None, source
    assert MIN_NORMAL == 2.2250738585072014e-308
    assert meaningful_digits(1.0, [1.0, 1.0, 1.0]) == 15 and meaningful_digits(1.0, [None, None, None]) == 0
    assert meaningful_digits(0.0, [1e-20, 0.0, 0.0]) == 0 and meaningful_digits(1.0, [1.0 + 1e-9, 1.0, None]) == 9

    local = stoodfast.Library(stoodfast.Store(mode="offline", cache_dir=tmp_path / "c"))
    put_record(local, _cancelling_record(lib))
    fine, _c = local.evaluate_formula("one-plus-x-minus-one", {"x": "0.75"}, backend="float64")
    assert fine["value"] == "0.75" and fine["digits"] == 15 and fine["self_check"]["complete"] is True
    some, _c = local.evaluate_formula("one-plus-x-minus-one", {"x": "1.1e-7"}, backend="float64")
    assert 6 <= some["digits"] <= 10 and any("digits are meaningful" in w for w in some["warnings"])
    assert abs(float(some["value"]) / 1.1e-7 - 1) < 10.0 ** -(some["digits"] - 1)          # the digits shown are right
    for x in ("1.1e-12", "1e-17"):                                # too few digits left, or nothing left at all
        with pytest.raises(stoodfast.NeedsMpmath) as lost:
            local.evaluate_formula("one-plus-x-minus-one", {"x": x}, backend="float64")
        assert lost.value.details["reason"] == "loss of precision" and "no value is returned" in lost.value.message


def test_arbitrary_precision_confirms_a_value_at_a_higher_precision_before_returning_it(lib, tmp_path):
    local = stoodfast.Library(stoodfast.Store(mode="offline", cache_dir=tmp_path / "c"))
    put_record(local, _cancelling_record(lib))
    # 1 + 1e-50 is 1 at the first working precision: the bare answer would be 0. The confirmation finds the value.
    data, _c = local.evaluate_formula("one-plus-x-minus-one", {"x": "1e-50"}, digits=30, backend="mpmath")
    assert data["value"].startswith("1.00000000000000000000000000000e-50") or data["value"].startswith("1.0e-50")
    assert data["value_float"] == 1e-50
    plain, _c = local.evaluate_formula("one-plus-x-minus-one", {"x": "0.75"}, digits=30, backend="mpmath")
    assert plain["value"].startswith("0.75")


def test_a_test_value_outside_double_range_is_not_a_passed_check(lib, tmp_path):
    rec = _cancelling_record(lib)
    rec["id"] = "tiny-values"
    pure = rec["pure"]["exact_definition"]
    pure["python"] = {"target": "def f(x):\n    return mp.exp(x)\n"}
    import mpmath
    with mpmath.workdps(45):
        tiny_value = mpmath.nstr(mpmath.exp(-1000000), 30)       # about 3.3e-434295: far below anything float64 holds
    assert tiny_value.endswith("e-434295")
    pure["test_values"] = [{"at": {"x": "-1000000.0"}, "value": tiny_value} for _ in range(4)] + [{"at": {"x": "0.0"}, "value": "1.0"}]
    local = stoodfast.Library(stoodfast.Store(mode="offline", cache_dir=tmp_path / "c"))
    put_record(local, rec)
    data, _c = local.evaluate_formula("tiny-values", {"x": "1"}, backend="float64")
    check = data["self_check"]
    assert check["passed"] is True and check["points"] == 1 and check["complete"] is False and check["outside_range"] == 4
    assert any("self-check is partial" in w for w in data["warnings"])
    with pytest.raises(stoodfast.NeedsMpmath) as tiny:
        local.evaluate_formula("tiny-values", {"x": "-1000000"}, backend="float64")
    assert tiny.value.details["reason"] == "underflow"
    exact, _c = local.evaluate_formula("tiny-values", {"x": "-1000000"}, digits=30, backend="mpmath")
    assert exact["value"] == tiny_value and exact["digits"] == 30 and "value_float" not in exact
    assert exact["self_check"]["complete"] is True and exact["self_check"]["points"] == 5
    # every test value outside the range: nothing can be checked, so nothing is returned
    pure["test_values"] = pure["test_values"][:4]
    put_record(local, rec)
    with pytest.raises(stoodfast.NeedsMpmath) as none:
        local.evaluate_formula("tiny-values", {"x": "1"}, backend="float64")
    assert "could not be checked" in none.value.message
