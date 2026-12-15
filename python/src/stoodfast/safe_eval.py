"""A strict whitelist evaluator for the Python pure forms in Stoodfast records.

A record's Python form is text from the network. It is never executed. It is
parsed to a syntax tree, every node is checked against a whitelist, and the
tree is then interpreted by this module: there is no eval, no exec and no
compile anywhere in this package.

Accepted, and nothing else:

    def f(<plain argument names>):
        return <expression>

where an expression is built from: numbers; the function's argument names;
lambda parameters; ``mp.<name>`` for a whitelisted mpmath constant or function;
calls of whitelisted ``mp`` functions with positional arguments; + - * / **;
unary + and -; ``lambda`` with plain parameters (for integrands, summands and
root functions); and list or tuple literals (for integration limits).

No imports, attribute access on anything but ``mp``, subscripts, strings,
comprehensions, keyword arguments, starred arguments, names from builtins,
assignments, conditionals or comparisons.
"""
from __future__ import annotations

import ast
import math
import struct
import re
import time
from typing import Callable, Optional

from . import rounding
from .errors import EvaluationFailed, EvaluationTimeout, InvalidInput, NeedsMpmath, NotProvable, UnsafeFormula

MAX_SOURCE_CHARS = 100_000
MAX_NODES = 60_000
MAX_INT_DIGITS = 400
MAX_ARGS = 64
MAX_LAMBDA_DEPTH = 6

# mpmath names a pure form may use: constants, then pure functions.
CONSTANTS = frozenset({"pi", "euler", "inf", "e", "catalan", "phi"})
FUNCTIONS = frozenset({
    # in use in the library today
    "mpf", "power", "exp", "log", "sin", "cos", "tan", "asin", "acos", "atan", "sinh", "cosh", "tanh",
    "asinh", "acosh", "atanh", "re", "gamma", "loggamma", "polylog", "zeta", "erf", "erfc", "lambertw",
    "besselj", "bessely", "besseli", "besselk", "quad", "findroot", "nsum",
    # pure functions a future record may reasonably use
    "sqrt", "cbrt", "im", "fabs", "sign", "expm1", "log1p", "log10", "atan2", "sec", "csc", "cot",
    "sech", "csch", "coth", "sinc", "ellipk", "ellipe", "ellipf", "ellippi", "agm", "hyp1f1", "hyp2f1",
    "hyp0f1", "hyperu", "struveh", "struvel", "airyai", "airybi", "digamma", "beta", "erfi", "erfinv",
    "ei", "e1", "expint", "gammainc", "legendre", "hermite", "laguerre", "chebyt", "chebyu", "dawson",
    "fresnels", "fresnelc", "si", "ci", "hankel1", "hankel2", "kei", "ker", "bei", "ber", "polygamma",
    "altzeta", "lerchphi", "jtheta", "floor", "ceil", "factorial", "binomial", "rf", "ff", "nprod",
    "besseljzero", "besselyzero", "airyaizero", "airybizero", "spherharm", "root", "cospi", "sinpi",
})
HIGHER_ORDER = frozenset({"quad", "findroot", "nsum", "nprod"})
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_BINOPS = {ast.Add: "add", ast.Sub: "sub", ast.Mult: "mul", ast.Div: "div", ast.Pow: "pow"}


class Parsed:
    """A checked pure form: argument names and the checked expression tree."""

    def __init__(self, name: str, args: list, body: ast.expr, mp_names: set):
        self.name, self.args, self.body, self.mp_names = name, args, body, mp_names


def _refuse(node, why: str):
    where = f" (line {getattr(node, 'lineno', '?')}, column {getattr(node, 'col_offset', '?')})"
    raise UnsafeFormula(f"pure form refused: {why}{where}",
                        hint="only arithmetic and whitelisted mpmath functions are evaluated; nothing in a record is ever executed")


def _plain_args(a: ast.arguments, node) -> list:
    if a.posonlyargs or a.vararg or a.kwonlyargs or a.kw_defaults or a.kwarg or a.defaults:
        _refuse(node, "only plain positional parameters are allowed")
    names = []
    for arg in a.args:
        if arg.annotation is not None or not _NAME.match(arg.arg) or arg.arg.startswith("__") or arg.arg == "mp":
            _refuse(node, f"parameter name {arg.arg[:40]!r} is not allowed")
        names.append(arg.arg)
    if len(names) > MAX_ARGS or len(set(names)) != len(names):
        _refuse(node, "too many or repeated parameters")
    return names


def parse(source: str) -> Parsed:
    """Parse and check one pure form. Raises UnsafeFormula for anything outside the whitelist."""
    if not isinstance(source, str):
        raise UnsafeFormula("pure form refused: not text")
    if len(source) > MAX_SOURCE_CHARS:
        raise UnsafeFormula(f"pure form refused: longer than {MAX_SOURCE_CHARS} characters")
    if "\x00" in source:
        raise UnsafeFormula("pure form refused: contains a NUL character")
    try:
        tree = ast.parse(source, mode="exec")
    except (SyntaxError, ValueError, RecursionError, MemoryError) as e:
        raise UnsafeFormula(f"pure form refused: it does not parse ({type(e).__name__})") from None
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
        _refuse(tree.body[0] if tree.body else tree, "expected exactly one function definition and nothing else")
    fn = tree.body[0]
    if fn.decorator_list or fn.returns is not None or getattr(fn, "type_params", None):
        _refuse(fn, "decorators and annotations are not allowed")
    args = _plain_args(fn.args, fn)
    if len(fn.body) != 1 or not isinstance(fn.body[0], ast.Return) or fn.body[0].value is None:
        _refuse(fn, "the function body must be a single return of an expression")
    count = [0]
    mp_names: set = set()
    try:
        _check(fn.body[0].value, set(args), 0, count, mp_names)
    except RecursionError:
        raise UnsafeFormula("pure form refused: nested too deeply") from None
    for node in ast.walk(fn.body[0].value):                       # a float keeps 17 digits: keep the number as written
        if isinstance(node, ast.Constant) and isinstance(node.value, float):
            node.source_text = ast.get_source_segment(source, node)
    return Parsed(fn.name, args, fn.body[0].value, mp_names)


def _check(node, scope: set, lambda_depth: int, count: list, mp_names: set) -> None:
    count[0] += 1
    if count[0] > MAX_NODES:
        _refuse(node, f"more than {MAX_NODES} syntax nodes")
    if isinstance(node, ast.Constant):
        v = node.value
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            _refuse(node, f"a {type(v).__name__} constant is not allowed")
        if isinstance(v, int) and v.bit_length() > MAX_INT_DIGITS * 4:
            _refuse(node, "an integer literal is too large")
        if isinstance(v, float) and not math.isfinite(v):
            _refuse(node, "a non-finite number literal is not allowed")
        return
    if isinstance(node, ast.Name):
        if not isinstance(node.ctx, ast.Load) or node.id not in scope:
            _refuse(node, f"name {node.id[:40]!r} is not an argument of the formula")
        return
    if isinstance(node, ast.Attribute):
        if not (isinstance(node.value, ast.Name) and node.value.id == "mp" and "mp" not in scope
                and isinstance(node.ctx, ast.Load)):
            _refuse(node, "attribute access is allowed on 'mp' only")
        if node.attr not in CONSTANTS:
            _refuse(node, f"mp.{node.attr[:40]} is not a whitelisted constant"
                    + (" (functions must be called)" if node.attr in FUNCTIONS else ""))
        mp_names.add(node.attr)
        return
    if isinstance(node, ast.Call):
        f = node.func
        if not (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == "mp"
                and "mp" not in scope):
            _refuse(node, "only mp.<function>(...) calls are allowed")
        if f.attr not in FUNCTIONS:
            _refuse(node, f"mp.{f.attr[:40]} is not a whitelisted function")
        if node.keywords:
            _refuse(node, "keyword arguments are not allowed")
        if len(node.args) > 8:
            _refuse(node, "too many arguments")
        mp_names.add(f.attr)
        count[0] += 1
        for i, a in enumerate(node.args):
            if isinstance(a, ast.Starred):
                _refuse(a, "starred arguments are not allowed")
            if isinstance(a, ast.Lambda):
                if not (f.attr in HIGHER_ORDER and i == 0):
                    _refuse(a, "a lambda is allowed only as the first argument of quad, findroot, nsum or nprod")
                if lambda_depth >= MAX_LAMBDA_DEPTH:
                    _refuse(a, "lambdas nested too deeply")
                params = _plain_args(a.args, a)
                if not params or len(params) > 3:
                    _refuse(a, "a lambda takes one to three parameters")
                _check(a.body, scope | set(params), lambda_depth + 1, count, mp_names)
                count[0] += 1
            elif isinstance(a, (ast.List, ast.Tuple)):
                if not isinstance(a.ctx, ast.Load) or len(a.elts) > 64:
                    _refuse(a, "list not allowed here")
                for e in a.elts:
                    if isinstance(e, (ast.Starred, ast.List, ast.Tuple, ast.Lambda)):
                        _refuse(e, "only numbers and expressions are allowed in a list")
                    _check(e, scope, lambda_depth, count, mp_names)
                count[0] += 1
            else:
                _check(a, scope, lambda_depth, count, mp_names)
        return
    if isinstance(node, ast.BinOp):
        if type(node.op) not in _BINOPS:
            _refuse(node, f"operator {type(node.op).__name__} is not allowed")
        _check(node.left, scope, lambda_depth, count, mp_names)
        _check(node.right, scope, lambda_depth, count, mp_names)
        return
    if isinstance(node, ast.UnaryOp):
        if not isinstance(node.op, (ast.USub, ast.UAdd)):
            _refuse(node, f"operator {type(node.op).__name__} is not allowed")
        _check(node.operand, scope, lambda_depth, count, mp_names)
        return
    _refuse(node, f"{type(node).__name__} is not allowed")


# ---------------------------------------------------------------- backends

class Deadline:
    def __init__(self, seconds: Optional[float]):
        self.seconds = seconds
        self.start = time.monotonic()
        self.at = self.start + seconds if seconds else None

    def check(self):
        if self.at is not None and time.monotonic() > self.at:
            raise EvaluationTimeout("the evaluation ran out of time and was stopped",
                                    hint="ask for fewer digits, or evaluate offline with a longer time limit")

    def elapsed(self) -> float:
        return time.monotonic() - self.start

    def remaining(self) -> Optional[float]:
        return None if self.at is None else self.at - time.monotonic()


class MpBackend:
    """Arbitrary precision through a private mpmath context (global mpmath state is untouched)."""

    name = "mpmath"

    def __init__(self, digits: int, deadline: Deadline, extra: int = 12):
        try:
            import mpmath
        except ImportError:
            raise NeedsMpmath("mpmath is not installed", hint="pip install 'stoodfast[mpmath]'") from None
        self.ctx = mpmath.MPContext()
        self.digits = digits
        self.ctx.dps = digits + extra
        self.deadline = deadline
        self.unsettled = 0.0                         # the largest relative error mpmath estimates for an integral

    def number(self, v):
        if isinstance(v, float):
            return self.ctx.mpf(repr(v))
        return self.ctx.mpf(v)

    def from_text(self, text: str):
        return self.ctx.mpf(text)

    def from_reference(self, text: str):
        return self.ctx.mpf(text)

    def from_float(self, x: float):
        return self.ctx.mpf(x)

    def constant(self, name: str):
        return getattr(self.ctx, name)

    def function(self, name: str) -> Callable:
        if name == "mpf":
            return self.ctx.mpf
        if name == "quad":
            # mpmath estimates the error of each integral. Working digits do not help an integrand it resolves
            # poorly (a narrow peak with no break point), so the largest relative estimate is kept: the value is
            # never shown to more digits than its integrals are known to.
            def quad(f, points):
                value, error = self.ctx.quad(f, points, error=True)
                try:
                    if value != 0:
                        self.unsettled = max(self.unsettled, float(abs(error) / abs(value)))
                except (TypeError, ValueError, OverflowError):
                    pass
                return value
            return quad
        return getattr(self.ctx, name)

    def binop(self, op: str, a, b):
        if op == "add":
            return a + b
        if op == "sub":
            return a - b
        if op == "mul":
            return a * b
        if op == "div":
            return a / b
        return self.ctx.power(a, b)

    def is_real(self, v) -> bool:
        return isinstance(v, self.ctx.mpf) or (hasattr(v, "imag") and v.imag == 0)

    def to_text(self, v, digits: Optional[int] = None) -> str:
        digits = digits or self.digits

        def show(x):
            return self.ctx.nstr(x, digits, strip_zeros=False, min_fixed=-5, max_fixed=12)
        text = show(v)
        if not isinstance(v, self.ctx.mpf) or not self.ctx.isfinite(v):
            return text
        # the rounding rule for values shown (rounding.py), from some digits more than are shown
        first = max(digits, min(digits + 8, self.ctx.dps - 3))
        rounded = rounding.decimal_text(self.ctx.nstr(v, first + 4, strip_zeros=False), first, digits)
        return text if rounding.decimal_text(text, digits) == rounded else show(self.ctx.mpf(str(rounded)))

    def to_float(self, v):
        """The value as a float64, or None when float64 cannot hold it (it would read as zero or infinity)."""
        try:
            real = v.real if hasattr(v, "real") else v
            x = float(real)
        except (OverflowError, ValueError, TypeError):
            return None
        if math.isinf(x) or x != x or (real != 0 and abs(x) < MIN_NORMAL):
            return None
        return x

    def rel_diff(self, a, b) -> float:
        d = abs(a - b)
        scale = max(abs(a), abs(b))
        if scale == 0:
            return 0.0
        return float(d / scale)

    def bisect(self, f, lo, hi):
        return self.ctx.findroot(f, (lo, hi), solver="anderson", tol=self.ctx.mpf(10) ** (-(self.digits + 4)),
                                 maxsteps=200)


_FLOAT_FUNCS = {
    "mpf": float, "exp": math.exp, "sin": math.sin, "cos": math.cos, "tan": math.tan, "asin": math.asin,
    "acos": math.acos, "atan": math.atan, "sinh": math.sinh, "cosh": math.cosh, "tanh": math.tanh,
    "asinh": math.asinh, "acosh": math.acosh, "atanh": math.atanh, "sqrt": math.sqrt, "fabs": math.fabs,
    "erf": math.erf, "erfc": math.erfc, "gamma": math.gamma, "loggamma": math.lgamma, "expm1": math.expm1,
    "log1p": math.log1p, "log10": math.log10, "atan2": math.atan2, "floor": math.floor, "ceil": math.ceil,
    "re": lambda x: x, "power": math.pow, "log": math.log,
}


MIN_NORMAL = 2.2250738585072014e-308      # the smallest positive float64 that still carries full precision
_NUDGES = tuple(1 + n * 2.0 ** -52 for n in (-3, -2, -1, 1, 2, 3))     # one to three units in the last place, either way
STABILITY_RUNS = (1, 2, 3)
_M32 = 0xFFFFFFFF
# Functions whose value is rightly zero at some non-zero argument (log(1), floor(0.4), acos(1)).
_ZERO_IS_A_VALUE = frozenset({"log", "log10", "log1p", "expm1", "floor", "ceil", "sign", "acos", "acosh", "asin", "atan", "atan2",
                              "asinh", "atanh", "sin", "cos", "tan", "sinh", "tanh", "mpf", "re", "fabs", "sqrt", "cbrt",
                              "findroot", "quad", "nsum", "lambertw", "loggamma"})
# Functions whose result is not nudged in a stability run: they return whole numbers, or pass a value through.
_NOT_NUDGED = frozenset({"floor", "ceil", "sign", "mpf", "re", "fabs"})


class OutOfDoubleRange(Exception):
    """A number on record that float64 cannot hold: too small, too large, or below full precision."""


class FloatBackend:
    """Standard library only: float64, elementary functions. Everything else needs mpmath.

    It keeps track of what the arithmetic did, so that a number that is not meaningful is never
    passed off as one (the TypeScript evaluator does the same, step for step):

    underflow   an operation on non-zero values gave zero, or a value too small for full precision.
    jitter      0 for an ordinary run. 1, 2 or 3 for a stability run: every operation's result is nudged
                by one to three units in its last place, up or down (a fixed pseudo-random pattern per
                run), and every value that is not a whole number likewise, the same way for equal values.
                The digits on which the runs agree are the digits that are meaningful. Several sizes and
                three runs, because two terms nudged alike would hide their own cancellation.
    """

    name = "float64"
    tracks = True

    def __init__(self, digits: int, deadline: Deadline):
        self.digits = min(digits, 15)
        self.deadline = deadline
        self.underflow = False
        self.jitter = 0
        self._state = 1

    def reset(self, jitter: int = 0) -> None:
        self.underflow = False
        self.jitter = jitter
        self._state = ((0x9E3779B9 * (jitter + 1)) & _M32) or 1

    def nudge(self, v):
        x = self._state
        x ^= (x << 13) & _M32
        x ^= x >> 17
        x ^= (x << 5) & _M32
        self._state = x
        return v * _NUDGES[x % 6]

    def leaf(self, v):
        """The nudge of a value read from outside: decided by the value, so equal values move together."""
        if not self.jitter or not isinstance(v, float) or v != v or v in (math.inf, -math.inf) or v == int(v):
            return v
        lo, hi = struct.unpack("<II", struct.pack("<d", v))
        h = (lo ^ hi ^ ((self.jitter * 0x85EBCA6B) & _M32)) & _M32
        h ^= h >> 16
        h = (h * 0x45D9F3B) & _M32
        h ^= h >> 15
        return v * _NUDGES[h % 6]

    def number(self, v):
        return float(v)

    def from_text(self, text: str):
        return float(text)

    def from_reference(self, text: str):
        """A value on record. Raises OutOfDoubleRange when float64 cannot hold it in full."""
        v = float(text)
        mantissa = re.split(r"[eE]", text)[0]
        if math.isinf(v) or (v == 0 and re.search(r"[1-9]", mantissa)) or (v != 0 and abs(v) < MIN_NORMAL):
            raise OutOfDoubleRange(text[:40])
        return v

    def from_float(self, x: float):
        return x

    def constant(self, name: str):
        table = {"pi": math.pi, "euler": 0.5772156649015329, "inf": math.inf, "e": math.e}
        if name not in table:
            raise NeedsMpmath(f"mp.{name} needs mpmath", hint="pip install 'stoodfast[mpmath]'")
        return table[name]

    def function(self, name: str) -> Callable:
        if name not in _FLOAT_FUNCS:
            raise NeedsMpmath(f"this formula uses mp.{name}, which needs mpmath",
                              hint="pip install 'stoodfast[mpmath]'")
        fn, zero_ok, still = _FLOAT_FUNCS[name], name in _ZERO_IS_A_VALUE, name in _NOT_NUDGED

        def call(*args):
            try:
                v = fn(*args)
            except OverflowError:
                v = math.inf                                     # beyond float64: judged when the result is read
            if not zero_ok and abs(v) < MIN_NORMAL and all(isinstance(x, (int, float)) and x != 0 for x in args):
                self.underflow = True
            return self.nudge(v) if self.jitter and not still else v
        return call

    def binop(self, op: str, a, b):
        if op == "add":
            v = a + b
        elif op == "sub":
            v = a - b
        elif op == "mul":
            v = a * b
            if abs(v) < MIN_NORMAL and a != 0 and b != 0:
                self.underflow = True
        elif op == "div":
            v = a / b
            if abs(v) < MIN_NORMAL and a != 0:
                self.underflow = True
        else:
            try:
                v = math.pow(a, b)
            except OverflowError:
                v = math.inf
            if abs(v) < MIN_NORMAL and a != 0 and b != 0:
                self.underflow = True
        return self.nudge(v) if self.jitter else v

    def is_real(self, v) -> bool:
        return True

    def to_text(self, v, digits: Optional[int] = None) -> str:
        digits = digits or self.digits
        text = format(v, f".{digits}g")
        if digits >= 17 or not math.isfinite(v):
            return text
        rounded = rounding.decimal_text(repr(float(v)), digits)      # the rule for values shown (rounding.py)
        return text if rounding.decimal_text(text, digits) == rounded else format(float(rounded), f".{digits}g")

    def to_float(self, v):
        return float(v)

    def rel_diff(self, a, b) -> float:
        scale = max(abs(a), abs(b))
        return 0.0 if scale == 0 else abs(a - b) / scale

    def bisect(self, f, lo, hi):
        flo = f(lo)
        for _ in range(200):
            self.deadline.check()
            mid = 0.5 * (lo + hi)
            fm = f(mid)
            if fm == 0 or abs(hi - lo) <= 4e-16 * max(1.0, abs(mid)):
                return mid
            if (fm > 0) == (flo > 0):
                lo, flo = mid, fm
            else:
                hi = mid
        return 0.5 * (lo + hi)


def judge(value, backend):
    """Why a float64 result may not be shown as a number: 'undefined', 'overflow', 'underflow', or None when it may."""
    if value != value:
        return "undefined"
    if math.isinf(value):
        return "overflow"
    if value == 0 and backend.underflow:
        return "underflow"
    if value != 0 and abs(value) < MIN_NORMAL:
        return "underflow"
    return None


def meaningful_digits(value, runs: list) -> int:
    """How many digits of ``value`` are meaningful, given what the stability runs gave (None for a run
    that broke down). 15 at most; 0 when the result cannot be told from zero, or no run survived."""
    good = [r for r in runs if r is not None and math.isfinite(r)]
    if not good:
        return 0
    spread = max(abs(r - value) for r in good)
    if spread == 0:
        return 15
    if value == 0:
        return 0
    return max(0, min(15, math.floor(-math.log10(spread / abs(value)) + 0.8)))


def make_backend(digits: int, deadline: Deadline, prefer: str = "auto", extra: int = 12):
    if prefer == "float64":
        return FloatBackend(digits, deadline)
    try:
        return MpBackend(digits, deadline, extra)
    except NeedsMpmath:
        if prefer == "mpmath":
            raise
        return FloatBackend(digits, deadline)


# ------------------------------------------------------------ interpreter

def build(parsed: Parsed, backend) -> Callable:
    """Turn a checked tree into a callable taking a dict of argument values.

    The tree is interpreted by closures over this module's own code. Names resolve
    only to the caller's values and lambda parameters; ``mp.x`` resolves only
    through the backend's whitelist table.
    """
    deadline = backend.deadline

    def guarded(name: str, fn: Callable) -> Callable:
        def call(*args):
            deadline.check()
            return fn(*args)
        return call

    def comp(node) -> Callable:
        tracked = getattr(backend, "tracks", False)        # the float64 backend nudges outside values in a stability run
        if isinstance(node, ast.Constant):
            literal = getattr(backend, "literal", None)        # exact arithmetic reads the number as it is written
            value = literal(getattr(node, "source_text", None), node.value) if literal else backend.number(node.value)
            return (lambda env: backend.leaf(value)) if tracked else (lambda env: value)
        if isinstance(node, ast.Name):
            key = node.id
            return lambda env: env[key]
        if isinstance(node, ast.Attribute):
            value = backend.constant(node.attr)
            return (lambda env: backend.leaf(value)) if tracked else (lambda env: value)
        if isinstance(node, ast.BinOp):
            op, left, right = _BINOPS[type(node.op)], comp(node.left), comp(node.right)
            binop = backend.binop
            return lambda env: binop(op, left(env), right(env))
        if isinstance(node, ast.UnaryOp):
            operand = comp(node.operand)
            if isinstance(node.op, ast.USub):
                return lambda env: -operand(env)
            return operand
        if isinstance(node, ast.Call):
            fn = guarded(node.func.attr, backend.function(node.func.attr))
            parts = [comp_arg(a) for a in node.args]
            return lambda env: fn(*[p(env) for p in parts])
        raise UnsafeFormula(f"pure form refused: {type(node).__name__} is not allowed")    # unreachable after parse()

    def comp_arg(node) -> Callable:
        if isinstance(node, ast.Lambda):
            params = [a.arg for a in node.args.args]
            body = comp(node.body)

            def make(env):
                def fn(*values):
                    deadline.check()
                    if len(values) != len(params):
                        raise EvaluationFailed("a lambda in the pure form was called with the wrong number of values")
                    inner = dict(env)
                    inner.update(zip(params, values))
                    return body(inner)
                return fn
            return make
        if isinstance(node, (ast.List, ast.Tuple)):
            elts = [comp(e) for e in node.elts]
            return lambda env: [e(env) for e in elts]
        return comp(node)

    body = comp(parsed.body)
    names = list(parsed.args)

    def run(values: dict):
        missing = [n for n in names if n not in values]
        if missing:
            raise InvalidInput("missing values for: " + ", ".join(missing))
        env = {n: values[n] for n in names}
        try:
            return body(env)
        except (EvaluationTimeout, NeedsMpmath, InvalidInput, EvaluationFailed, NotProvable):
            raise
        except Exception as e:
            return _evaluation_error(e)
    return run


def _evaluation_error(e: BaseException):
    if isinstance(e, RecursionError):
        raise EvaluationFailed("the expression is nested too deeply to evaluate") from None
    if isinstance(e, (ZeroDivisionError, OverflowError, ValueError, ArithmeticError, TypeError)):
        raise EvaluationFailed(f"the formula cannot be evaluated at these inputs ({type(e).__name__}: {str(e)[:160]})",
                               hint="check the inputs against the record's stated ranges") from None
    raise EvaluationFailed(f"the formula cannot be evaluated at these inputs ({type(e).__name__})",   # mpmath's own errors
                           hint="check the inputs against the record's stated ranges") from None


_NUMBER = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,5})?$")     # ASCII digits only
# A value on record may be far outside float64 (2.8e-6568617): the exponent may be longer than a caller's may.
_REFERENCE = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,12})?$")


def read_number(name: str, value, backend, max_chars: int = 400):
    """A user-supplied input: a finite int, float or decimal string. A decimal string or a whole number is that
    exact number; a float is the binary value it holds (0.1 as a float is 0.1000000000000000055...), exactly."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise InvalidInput(f"input {name!r} must be a number or a decimal string")
    if isinstance(value, float):
        if not math.isfinite(value):
            raise InvalidInput(f"input {name!r} must be finite")
        return backend.from_float(value)                         # the binary value given, exactly (the output says so)
    text = str(value).strip() if isinstance(value, str) else str(value)
    if len(text) > max_chars:
        raise InvalidInput(f"input {name!r} is too long (limit {max_chars} characters)")
    if not _NUMBER.match(text):
        raise InvalidInput(f"input {name!r} is not a decimal number: {text[:40]!r}",
                           hint="use forms like 3, 0.00012 or 1.2e-4")
    return backend.from_text(text)


def exact_points(part: dict) -> bool:
    """True when the test values of a pure form belong to the exact decimals printed as their inputs
    (``test_values_version`` 2: each row also states how many digits are known, and how). Without it they belong to
    the float64 numbers nearest to the inputs printed, as every file had it before."""
    if part.get("test_values_version") == 2:
        return True
    rows = part.get("test_values")
    return isinstance(rows, list) and any(isinstance(t, dict) and "certainty" in t for t in rows)


def row_tolerance(row: dict) -> float:
    """The relative difference a right answer can show against a row that states ``digits`` digits; 0 when it states none."""
    n = row.get("digits")
    return 10.0 ** -(n - 1) if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= 300 else 0.0


def read_test_point(name: str, value, backend, exact: bool = False):
    """A test point from a record. With ``exact`` it is the decimal printed, at any length. Without it the record's
    test points are float64 values printed in their shortest form, so a number of at most 17 significant digits is
    read as that binary value; longer ones (computed inputs, 30 digits) are exact decimals."""
    text = str(value).strip()
    if isinstance(value, bool) or len(text) > 400 or not _REFERENCE.match(text):
        raise InvalidInput(f"test point {name!r} is not a decimal number")
    mantissa = re.split(r"[eE]", text)[0].lstrip("+-").replace(".", "").lstrip("0")
    if len(mantissa) <= 17 and not exact:
        x = float(text)
        if math.isinf(x) or (x == 0 and mantissa) or (x != 0 and abs(x) < MIN_NORMAL):
            if backend.name == "float64":
                raise OutOfDoubleRange(text[:40])
            return backend.from_text(text)                       # not a float64 value after all: the decimal as written
        return backend.from_float(x)
    return backend.from_reference(text)


def read_reference(name: str, value, backend):
    """The value a record gives at a test point. Raises OutOfDoubleRange when the float64 backend cannot hold it."""
    text = str(value).strip()
    if isinstance(value, bool) or len(text) > 400 or not _REFERENCE.match(text):
        raise InvalidInput(f"test value {name!r} is not a decimal number")
    return backend.from_reference(text)


def constant_value(expr: str, known: dict, backend):
    """Evaluate a constant's definition from the constants table: a decimal number,
    or an arithmetic expression in other constants and pi (for example 'h/(2*pi)')."""
    text = str(expr).strip()
    if _NUMBER.match(text):
        return backend.from_text(text)
    if len(text) > 200:
        raise UnsafeFormula("constant definition refused: too long")
    try:
        tree = ast.parse(text.replace("^", "**"), mode="eval")
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise UnsafeFormula("constant definition refused: it does not parse") from None

    def ev(node, depth=0):
        if depth > 40:
            raise UnsafeFormula("constant definition refused: nested too deeply")
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return backend.number(node.value)
        if isinstance(node, ast.Name):
            if node.id == "pi":
                return backend.constant("pi")
            if node.id in known:
                return known[node.id]
            raise UnsafeFormula(f"constant definition refused: unknown name {node.id[:40]!r}")
        if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
            return backend.binop(_BINOPS[type(node.op)], ev(node.left, depth + 1), ev(node.right, depth + 1))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            v = ev(node.operand, depth + 1)
            return -v if isinstance(node.op, ast.USub) else v
        raise UnsafeFormula(f"constant definition refused: {type(node).__name__} is not allowed")
    return ev(tree.body)
