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
import re
import time
from typing import Callable, Optional

from .errors import EvaluationFailed, EvaluationTimeout, InvalidInput, NeedsMpmath, UnsafeFormula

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
        self.at = time.monotonic() + seconds if seconds else None

    def check(self):
        if self.at is not None and time.monotonic() > self.at:
            raise EvaluationTimeout("the evaluation ran out of time and was stopped",
                                    hint="ask for fewer digits, or evaluate offline with a longer time limit")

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

    def number(self, v):
        if isinstance(v, float):
            return self.ctx.mpf(repr(v))
        return self.ctx.mpf(v)

    def from_text(self, text: str):
        return self.ctx.mpf(text)

    def from_float(self, x: float):
        return self.ctx.mpf(x)

    def constant(self, name: str):
        return getattr(self.ctx, name)

    def function(self, name: str) -> Callable:
        if name == "mpf":
            return self.ctx.mpf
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
        return self.ctx.nstr(v, digits or self.digits, strip_zeros=False, min_fixed=-5, max_fixed=12)

    def to_float(self, v):
        try:
            return float(v.real if hasattr(v, "real") else v)
        except (OverflowError, ValueError, TypeError):
            return None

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


class FloatBackend:
    """Standard library only: float64, elementary functions. Everything else needs mpmath."""

    name = "float64"

    def __init__(self, digits: int, deadline: Deadline):
        self.digits = min(digits, 15)
        self.deadline = deadline

    def number(self, v):
        return float(v)

    def from_text(self, text: str):
        return float(text)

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
        return _FLOAT_FUNCS[name]

    def binop(self, op: str, a, b):
        if op == "add":
            return a + b
        if op == "sub":
            return a - b
        if op == "mul":
            return a * b
        if op == "div":
            return a / b
        return math.pow(a, b)

    def is_real(self, v) -> bool:
        return True

    def to_text(self, v, digits: Optional[int] = None) -> str:
        return format(v, f".{digits or self.digits}g")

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
        if isinstance(node, ast.Constant):
            value = backend.number(node.value)
            return lambda env: value
        if isinstance(node, ast.Name):
            key = node.id
            return lambda env: env[key]
        if isinstance(node, ast.Attribute):
            value = backend.constant(node.attr)
            return lambda env: value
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
        except (EvaluationTimeout, NeedsMpmath, InvalidInput, EvaluationFailed):
            raise
        except RecursionError:
            raise EvaluationFailed("the expression is nested too deeply to evaluate") from None
        except (ZeroDivisionError, OverflowError, ValueError, ArithmeticError, TypeError) as e:
            raise EvaluationFailed(f"the formula cannot be evaluated at these inputs ({type(e).__name__}: {str(e)[:160]})",
                                   hint="check the inputs against the record's stated ranges") from None
        except Exception as e:                                   # mpmath's own errors, for example NoConvergence
            raise EvaluationFailed(f"the formula cannot be evaluated at these inputs ({type(e).__name__})",
                                   hint="check the inputs against the record's stated ranges") from None
    return run


_NUMBER = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,5})?$")     # ASCII digits only


def read_number(name: str, value, backend, max_chars: int = 400):
    """A user-supplied input: a finite int, float or decimal string."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise InvalidInput(f"input {name!r} must be a number or a decimal string")
    if isinstance(value, float):
        if not math.isfinite(value):
            raise InvalidInput(f"input {name!r} must be finite")
        return backend.from_text(repr(value))
    text = str(value).strip() if isinstance(value, str) else str(value)
    if len(text) > max_chars:
        raise InvalidInput(f"input {name!r} is too long (limit {max_chars} characters)")
    if not _NUMBER.match(text):
        raise InvalidInput(f"input {name!r} is not a decimal number: {text[:40]!r}",
                           hint="use forms like 3, 0.00012 or 1.2e-4")
    return backend.from_text(text)


def read_test_point(name: str, value, backend):
    """A test point from a record. The site's test points are float64 values printed
    in their shortest form, so a number of at most 17 significant digits is read as
    that binary value; longer ones (computed inputs, 30 digits) are exact decimals."""
    text = str(value).strip()
    if isinstance(value, bool) or len(text) > 400 or not _NUMBER.match(text):
        raise InvalidInput(f"test point {name!r} is not a decimal number")
    mantissa = re.split(r"[eE]", text)[0].lstrip("+-").replace(".", "").lstrip("0")
    if len(mantissa) <= 17:
        return backend.from_float(float(text))
    return backend.from_text(text)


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
