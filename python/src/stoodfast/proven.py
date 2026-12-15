"""Proven digits: a record's pure form evaluated in ball arithmetic.

Every number is a ball (a midpoint and a radius) that is guaranteed to contain the true value, and every
step returns a ball that contains every value the step could give. So the final ball is a proof: the
digits it pins down are correct, at any size of number (1e-65686175294 is as good as 1), and when it is
too wide the working precision is raised and the form is evaluated again. The arithmetic is Arb, through
python-flint (the optional extra ``stoodfast[arb]``); nothing here is used when it is not installed.

A result is called proven only when every step was such a ball operation. What Arb cannot certify here is
never dressed up as proven: an infinite sum, an integral over an infinite range, a root search, a function
with no rigorous counterpart, raise ``NotProvable`` with the reason, and the caller falls back to the
mpmath evaluator and labels the result "computed, not proven".

Integrals go through Arb's rigorous integrator. It needs the integrand to be analytic near the path, and
asks for that explicitly on each piece: while it does, every function with a branch cut or a kink answers
"not a number" unless its argument is certainly clear of the cut, so a cut can never be crossed unnoticed.

The mapping from the formula language to Arb, and the treatment of branch cuts in integrands, follow the
Stoodfast verification engine (Nullius; Apache-2.0, same author), which proves the library's error bounds this way.
"""
from __future__ import annotations

import contextlib
import math
import re
import threading
from decimal import Decimal
from fractions import Fraction
from typing import Callable, Optional

from . import rounding
from .errors import EvaluationTimeout, InvalidInput, NotProvable, StoodfastError

_DECIMAL = re.compile(r"^([+-]?)([0-9]*)(?:\.([0-9]*))?(?:[eE]([+-]?[0-9]{1,12}))?$")
MAX_SUM_TERMS = 2_000_000
MAX_INTEGRAND_CALLS = 400_000
_LOCK = threading.RLock()                  # Arb's working precision is one setting for the whole process


def available() -> bool:
    try:
        import flint  # noqa: F401
        return True
    except ImportError:
        return False


def engine() -> str:
    import flint
    return f"Arb ball arithmetic (python-flint {flint.__version__})"


@contextlib.contextmanager
def session():
    """Hold Arb for one evaluation: one at a time, and the working precision is put back afterwards."""
    import flint
    with _LOCK:
        before = flint.ctx.prec
        try:
            yield
        finally:
            flint.ctx.prec = before


def exact_decimal(x: float) -> str:
    """The decimal expansion of the binary value a float holds, in full."""
    d = Decimal(x)
    return format(d, "f") if d == 0 or -30 < d.adjusted() < 40 else format(d, "E").replace("E", "e")


def is_short_decimal(x: float) -> bool:
    """True when the float is exactly the decimal its shortest form spells (0.5, 3.0, 1e22), so that reading it as
    a binary value and reading it as that decimal are the same thing."""
    return Decimal(x) == Decimal(repr(x))


def _scientific(n: int, exp10: int) -> str:
    """The integer n times 10**exp10 as decimal text, exactly: written out when it is of ordinary size
    (0.000123, 31554140.37), with an exponent otherwise (1.648e-65686426726)."""
    if n == 0:
        return "0"
    sign, digits = ("-" if n < 0 else ""), str(abs(n))
    lead = len(digits) - 1 + exp10                                # the power of ten of the first digit
    if -7 <= lead <= 20:
        if exp10 >= 0:
            return sign + digits + "0" * exp10
        if lead >= 0:
            return sign + digits[:lead + 1] + "." + digits[lead + 1:]
        return sign + "0." + "0" * (-lead - 1) + digits
    rest = digits[1:].rstrip("0")
    return sign + digits[0] + ("." + rest if rest else "") + f"e{lead:+d}"


class ArbBackend:
    """The evaluator's arithmetic, in balls. Values are complex balls (acb); a real value has imaginary part zero."""

    name = "arb"
    proven = True
    unsettled = 0.0

    def __init__(self, digits: int, deadline, bits: int):
        import flint
        self.flint, self.acb, self.arb = flint, flint.acb, flint.arb
        self.digits, self.bits, self.deadline = digits, bits, deadline
        self.analytic = False              # True while Arb's integrator needs the integrand analytic on a piece
        self.stalled = ""                  # why an integral came back too wide, when one did
        self.root_searches = 0             # roots located by a search and then proven (see _findroot)
        self._pending: Optional[BaseException] = None
        flint.ctx.prec = bits
        self._functions = self._table()

    # ---- numbers --------------------------------------------------------------------------
    def _nan(self):
        return self.acb(self.arb("nan"))

    def _ball(self, v):
        if isinstance(v, self.acb):
            return v
        if isinstance(v, float) and math.isinf(v):
            raise NotProvable("infinity inside the arithmetic (only a limit of a sum or an integral may be infinite)")
        if isinstance(v, int) and not isinstance(v, bool):
            return self.acb(v)
        raise NotProvable("a value that is not a number")

    def _rational(self, q: Fraction):
        return self.acb(self.arb(self.flint.fmpz(q.numerator)) / self.flint.fmpz(q.denominator))

    def number(self, v):
        if isinstance(v, float):
            return self.from_text(repr(v))                        # a number written in a form is the decimal written
        return self.acb(int(v))

    def literal(self, text: Optional[str], v):
        """A number written in a form: the decimal as written there (a float keeps only 17 digits of it)."""
        if isinstance(v, float) and text and _DECIMAL.match(text.strip()):
            return self.from_text(text)
        return self.number(v)

    def approx(self, v) -> float:
        """A float near the value (for comparing an input with the record's stated range, nothing else)."""
        return float(self._ball(v).real.mid())

    def from_text(self, text: str):
        """The exact rational number a decimal text names (never a float on the way)."""
        m = _DECIMAL.match(str(text).strip())
        if not m or not (m.group(2) or m.group(3)):
            raise InvalidInput(f"not a decimal number: {str(text)[:40]!r}")
        sign, whole, frac, exp = m.group(1), m.group(2) or "", m.group(3) or "", int(m.group(4) or 0)
        mantissa = int((whole + frac) or "0") * (-1 if sign == "-" else 1)
        exp -= len(frac)
        if abs(exp) <= 2000:
            return self._rational(Fraction(mantissa) * Fraction(10) ** exp)
        # an exponent this long: 10**exp as a ball power (rigorous; the integer itself would not fit in memory)
        return self.acb(self.arb(self.flint.fmpz(mantissa)) * self.arb(10) ** self.flint.fmpz(exp))

    from_reference = from_text

    def from_float(self, x: float):
        """The binary value of a float, exactly."""
        return self._rational(Fraction(x))

    def constant(self, name: str):
        arb = self.arb
        if name == "inf":
            return math.inf
        table = {"pi": arb.pi, "e": arb.const_e, "euler": arb.const_euler, "catalan": arb.const_catalan,
                 "phi": lambda: (1 + arb(5).sqrt()) / 2}
        if name not in table:
            raise NotProvable(f"the constant mp.{name} has no rigorous counterpart here")
        return self.acb(table[name]())

    # ---- arithmetic -----------------------------------------------------------------------
    def _whole(self, z):
        """The whole number an exact real ball is, or None."""
        if z.imag.is_zero() and z.real.is_exact():
            n = z.real.unique_fmpz()
            if n is not None and self.arb(n) == z.real:
                return int(n)
        return None

    def binop(self, op: str, a, b):
        a, b = self._ball(a), self._ball(b)
        if op == "add":
            return a + b
        if op == "sub":
            return a - b
        if op == "mul":
            return a * b
        if op == "div":
            try:
                return a / b
            except ZeroDivisionError:
                return self._nan()
        n = self._whole(b)
        if n is not None and abs(n) <= 10 ** 9:
            try:
                return a ** n                                     # a whole power: exact rules, no logarithm, no cut
            except ZeroDivisionError:
                return self._nan()
        return a.pow(b, analytic=self.analytic)

    # ---- functions ------------------------------------------------------------------------
    def function(self, name: str) -> Callable:
        if name not in self._functions:
            raise NotProvable(f"mp.{name} has no rigorous counterpart here")
        fn = self._functions[name]
        if name in ("quad", "nsum", "nprod", "findroot"):
            return fn
        if name == "gammainc":                                    # its upper limit may be mp.inf
            return lambda *args: fn(*[a if isinstance(a, float) and a == math.inf else self._ball(a) for a in args])
        return lambda *args: fn(*[self._ball(a) for a in args])

    def _table(self) -> dict:
        acb, arb = self.acb, self.arb
        nan = self._nan

        def clear(z) -> bool:                    # certainly off the cut along the negative real axis (and off zero)
            return bool(z.real > 0) or bool(z.imag > 0) or bool(z.imag < 0)

        def strip(z) -> bool:                    # certainly off the cuts up and down the imaginary axis from +-i
            return bool(abs(z.imag) < 1) or bool(z.real > 0) or bool(z.real < 0)

        def unit(z) -> bool:                     # certainly off the cuts along the real axis outside (-1, 1)
            return bool(abs(z.real) < 1) or bool(z.imag > 0) or bool(z.imag < 0)

        def plain(method, *more):                # entire, or meromorphic (a pole gives a ball that is not finite)
            return lambda z, *rest: getattr(z, method)(*more, *rest)

        def cut(method, ok=clear):               # a branch cut: refused where analyticity is needed and not certain
            def f(z, *rest):
                if self.analytic and not ok(z):
                    return nan()
                return getattr(z, method)(*rest)
            return f

        def kink(fn, name=""):                   # not analytic anywhere (|x|, sign, floor, real part)
            def f(*args):
                if self.analytic:
                    if name and self._pending is None:           # no piece of the path can pass: stop the integral now
                        self._pending = NotProvable(
                            f"an integrand that uses mp.{name}, which is not an analytic function, so the error of "
                            "the integral cannot be bounded here")
                    return nan()
                return fn(*args)
            return f

        def kelvin(which):                       # ber, bei, ker, kei of a real argument, from Bessel functions
            def f(n, z):
                if self.analytic or not (z.imag.is_zero() and n.imag.is_zero()):
                    return nan() if self.analytic else self._refuse("a Kelvin function of a value that is not real")
                pi = acb(arb.pi())
                if which in ("ber", "bei"):
                    w = (z * (acb(0, 3) * pi / 4).exp()).bessel_j(n)
                else:
                    w = (acb(0, -1) * pi * n / 2).exp() * (z * (acb(0, 1) * pi / 4).exp()).bessel_k(n)
                return acb(w.real if which in ("ber", "ker") else w.imag)
            return f

        def struve(sign):                        # H_v(z) and L_v(z) as a 1F2 series (rigorous in Arb)
            def f(v, z):
                if self.analytic and not (order(v) or clear(z)):
                    return nan()
                series = (sign * z * z / 4).hypgeom([acb(1)], [acb(3) / 2, v + acb(3) / 2])
                return self.binop("pow", z / 2, v + 1) * series * (acb(3) / 2).rgamma() * (v + acb(3) / 2).rgamma()
            return f

        def real(z):
            if not z.imag.is_zero():
                self._refuse("a real-only function of a value that is not real")
            return z.real

        def order(n) -> bool:                    # an order that is certainly a whole number
            return self._whole(n) is not None

        def bessel(method, entire_for_whole_order):
            def f(n, z):
                if self.analytic and not ((entire_for_whole_order and order(n)) or clear(z)):
                    return nan()
                return getattr(z, method)(n)
            return f

        def poly(method):                        # orthogonal polynomials: entire for a whole degree
            def f(n, *rest):
                z, extra = rest[-1], rest[:-1]
                if self.analytic and not (order(n) and self._whole(n) >= 0):
                    return nan()
                return getattr(z, method)(n, *extra)
            return f

        def log(z, base=None):
            out = z.log(analytic=self.analytic)
            return out if base is None else out / base.log(analytic=self.analytic)

        def lambertw(z, k=None):
            branch = 0 if k is None else self._whole(k)
            if branch is None:
                raise NotProvable("a branch of the Lambert W function that is not a whole number")
            if self.analytic and not (branch == 0 and clear(z + acb(-1).exp())):
                return nan()
            return z.lambertw(branch)

        def zeta(s, a=None):
            if a is None:
                return s.zeta()
            return nan() if self.analytic else s.zeta(a)

        def gammainc(z, a=None, b=None):         # the integral of t^(z-1) e^(-t) from a to b
            if self.analytic:
                return nan()
            if b is None or (isinstance(b, float) and b == math.inf):
                return z.gamma() if a is None else a.gamma_upper(z)
            if a is None or a.is_zero():
                return b.gamma_lower(z)
            return a.gamma_upper(z) - b.gamma_upper(z)

        def ellipe(*args):
            if self.analytic:
                return nan()
            return args[0].elliptic_e() if len(args) == 1 else acb.elliptic_e_inc(args[0], args[1])

        def ellippi(*args):
            if self.analytic:
                return nan()
            return acb.elliptic_pi(args[0], args[1]) if len(args) == 2 else acb.elliptic_pi_inc(args[0], args[1], args[2])

        table = {
            "mpf": lambda z: z,
            "power": lambda a, b: self.binop("pow", a, b),
            "exp": plain("exp"), "expm1": plain("expm1"), "sin": plain("sin"), "cos": plain("cos"), "tan": plain("tan"),
            "sinh": plain("sinh"), "cosh": plain("cosh"), "tanh": plain("tanh"), "sec": plain("sec"), "csc": plain("csc"),
            "cot": plain("cot"), "sech": plain("sech"), "csch": plain("csch"), "coth": plain("coth"), "sinc": plain("sinc"),
            "cospi": plain("cos_pi"), "sinpi": plain("sin_pi"),
            "log": log, "log10": lambda z: log(z, acb(10)),
            "log1p": lambda z: nan() if self.analytic and not clear(z + 1) else z.log1p(),
            "sqrt": lambda z: z.sqrt(analytic=self.analytic),
            "cbrt": lambda z: z.pow(acb(1) / 3, analytic=self.analytic),
            "root": lambda z, n: z.pow(1 / n, analytic=self.analytic),
            "asin": cut("asin", unit), "acos": cut("acos", unit), "atanh": cut("atanh", unit),
            "atan": cut("atan", strip), "asinh": cut("asinh", strip),
            "acosh": lambda z: nan() if self.analytic and not clear(z - 1) else z.acosh(),
            "gamma": plain("gamma"), "loggamma": cut("lgamma"), "digamma": plain("digamma"),
            "factorial": lambda z: (z + 1).gamma(), "beta": lambda x, y: x.gamma() * y.gamma() * (x + y).rgamma(),
            "polygamma": lambda m, z: nan() if self.analytic and not order(m) else z.polygamma(m),
            "lerchphi": kink(lambda z, s, a: z.lerch_phi(s, a)),
            "struveh": struve(-1), "struvel": struve(1),
            "ber": kelvin("ber"), "bei": kelvin("bei"), "ker": kelvin("ker"), "kei": kelvin("kei"),
            "ff": lambda x, n: nan() if self.analytic and not order(n) else (x + 1).gamma() * (x - n + 1).rgamma(),
            "binomial": lambda n, k: (n + 1).gamma() * (k + 1).rgamma() * (n - k + 1).rgamma(),
            "erf": plain("erf"), "erfc": plain("erfc"), "erfi": plain("erfi"),
            "zeta": zeta, "altzeta": plain("dirichlet_eta"),
            "polylog": lambda s, z: nan() if self.analytic and not clear(1 - z) else z.polylog(s),
            "lambertw": lambertw,
            "besselj": bessel("bessel_j", True), "besseli": bessel("bessel_i", True),
            "bessely": bessel("bessel_y", False), "besselk": bessel("bessel_k", False),
            "hankel1": kink(lambda n, z: z.bessel_j(n) + acb(0, 1) * z.bessel_y(n)),
            "hankel2": kink(lambda n, z: z.bessel_j(n) - acb(0, 1) * z.bessel_y(n)),
            "airyai": plain("airy_ai"), "airybi": plain("airy_bi"),
            "ei": cut("ei"), "e1": lambda z: nan() if self.analytic and not clear(z) else z.expint(1),
            "expint": lambda n, z: nan() if self.analytic and not clear(z) else z.expint(n),
            "si": plain("si"), "ci": cut("ci"), "fresnels": plain("fresnel_s"), "fresnelc": plain("fresnel_c"),
            "gammainc": gammainc,
            "ellipk": lambda m: nan() if self.analytic and not clear(1 - m) else m.elliptic_k(),
            "ellipe": ellipe, "ellipf": kink(lambda phi, m: acb.elliptic_f(phi, m)), "ellippi": ellippi,
            "agm": kink(lambda a, b=None: a.agm() if b is None else a.agm(b)),
            "hyp0f1": lambda b, z: z.hypgeom_0f1(b), "hyp1f1": lambda a, b, z: z.hypgeom_1f1(a, b),
            "hyp2f1": lambda a, b, c, z: nan() if self.analytic and not clear(1 - z) else z.hypgeom_2f1(a, b, c),
            "hyperu": lambda a, b, z: nan() if self.analytic and not clear(z) else z.hypgeom_u(a, b),
            "legendre": poly("legendre_p"), "hermite": poly("hermite_h"), "chebyt": poly("chebyshev_t"),
            "chebyu": poly("chebyshev_u"), "laguerre": poly("laguerre_l"),
            "rf": lambda x, n: nan() if self.analytic and not order(n) else x.rising(n),
            # not analytic: allowed on plain points, refused inside an integrand that must be analytic
            "re": kink(lambda z: acb(z.real), "re"), "im": kink(lambda z: acb(z.imag), "im"),
            "fabs": kink(lambda z: acb(abs(z)), "fabs"), "sign": kink(lambda z: acb(real(z).sgn()), "sign"),
            "floor": kink(lambda z: acb(real(z).floor()), "floor"), "ceil": kink(lambda z: acb(real(z).ceil()), "ceil"),
            "atan2": kink(lambda y, x: acb(arb.atan2(real(y), real(x))), "atan2"),
            "erfinv": kink(lambda z: acb(real(z).erfinv())),
            "quad": self._quad, "nsum": lambda f, limits: self._nsum(f, limits, False),
            "nprod": lambda f, limits: self._nsum(f, limits, True),
            "findroot": self._findroot,
        }
        return table

    def _refuse(self, why: str):
        raise NotProvable(why)

    # ---- integrals and sums ---------------------------------------------------------------
    def _quad(self, f, limits):
        """A definite integral by Arb's rigorous integrator, piece by piece between the points given.

        An integral inside an integrand is allowed: while the outer integrator needs the outer integrand analytic,
        every evaluation of the inner one is made under the same demand, so each piece of the inner path is covered
        by an evaluation that certifies the integrand analytic in both variables at once."""
        if not isinstance(limits, (list, tuple)) or len(limits) < 2:
            raise NotProvable("an integral without two limits")
        points = []
        for p in limits:
            if isinstance(p, float) and math.isinf(p):
                raise NotProvable("an integral over an infinite range (its tail has no rigorous bound here)")
            p = self._ball(p)
            if not p.is_finite():
                if self.analytic:                                 # inside another integral, on a piece too wide to say
                    return self._nan()
                raise NotProvable("an integration limit that is not finite")
            points.append(p)
        calls = 0

        def integrand(x, analytic):
            nonlocal calls
            if self._pending is not None:
                return self._nan()
            calls += 1
            before = self.analytic
            self.analytic = before or bool(analytic)
            try:
                if calls > MAX_INTEGRAND_CALLS:
                    raise NotProvable("an integral that needs more than the allowed number of evaluations")
                self.deadline.check()
                return self._ball(f(x))
            except (ZeroDivisionError, ValueError, ArithmeticError):
                return self._nan()
            except BaseException as e:                            # kept, and raised once Arb has returned
                self._pending = e
                return self._nan()
            finally:
                self.analytic = before
        total = self.acb(0)
        outer = self.analytic
        # A pure relative goal: an absolute one would stop at once on a small integral (1e-300 is a value like any
        # other) and leave no digits. The goal is a little short of the working precision, which it cannot beat.
        goal = max(16, self.bits - 12)
        limit = min(MAX_INTEGRAND_CALLS, 4000 + 40 * self.bits + self.bits * self.bits)
        for a, b in zip(points, points[1:]):
            piece = self.acb.integral(integrand, a, b, rel_tol=self.arb(2) ** (-goal), abs_tol=self.arb(0),
                                      eval_limit=limit)
            if self._pending is not None:
                if outer:                                         # inside another integral: that one raises it
                    return self._nan()
                pending, self._pending = self._pending, None
                raise pending
            if not outer and not self.stalled and not (piece.is_finite() and piece.rel_accuracy_bits() >= goal // 2):
                self.stalled = ("an integral could not be enclosed" if not piece.is_finite() else
                                "an integral was enclosed only loosely") + (
                    f" after {calls} evaluations of its integrand (a singular point on the path, an integrand that is "
                    "not analytic there, or an integral that is zero)")
            total = total + piece
        if not outer and not total.imag.is_zero() and total.imag.contains(0) and self._real_on(f, points):
            total = self.acb(total.real)                          # a real integrand on a real path: the integral is real
        return total

    def _real_on(self, f, points) -> bool:
        """True when the integrand is shown real-valued on the whole of a real path: it is evaluated on 32 balls
        that cover each piece, and each value's imaginary part is exactly zero (an enclosure with no imaginary part
        encloses real numbers only)."""
        arb, acb = self.arb, self.acb
        if not all(p.imag.is_zero() for p in points):
            return False
        unit = arb(0.5, 0.5)                                      # the ball [0, 1]
        try:
            for a, b in zip(points, points[1:]):
                width = (b.real - a.real) / 32
                for k in range(32):
                    self.deadline.check()
                    v = self._ball(f(acb(a.real + width * k + width * unit)))
                    if not (v.is_finite() and v.imag.is_zero()):
                        return False
        except (ZeroDivisionError, ValueError, ArithmeticError, NotProvable):
            return False
        return True

    def _nsum(self, f, limits, product: bool = False):
        if not isinstance(limits, (list, tuple)) or len(limits) != 2:
            raise NotProvable("a sum without two limits")
        if any(isinstance(p, float) and math.isinf(p) for p in limits):
            raise NotProvable("an infinite sum (its tail has no rigorous bound here)")
        first, last = (self._whole(self._ball(p)) for p in limits)
        if first is None or last is None:
            raise NotProvable("a sum whose limits are not whole numbers (a count given as a number with a fraction: the "
                              "sum has no value there)")
        if last - first + 1 > MAX_SUM_TERMS:
            raise NotProvable("a sum of more than two million terms")
        total = self.acb(1 if product else 0)
        for n in range(first, last + 1):
            self.deadline.check()
            term = self._ball(f(self.acb(n)))
            total = total * term if product else total + term
        return total

    def _findroot(self, f, start):
        """mp.findroot(f, start): a real root of f, proven.

        The root is located the way mpmath locates it (the secant method from start and start + 1/4, here at the
        working precision), which proves nothing. Then it is proven: f is shown to be analytic on a square around
        the point (so its derivatives are bounded there by Cauchy's estimates), its derivative on a small interval X
        around the point is enclosed (a central difference with its error bound), and the interval Newton test is
        made: when the derivative cannot be zero on X and the Newton step maps X inside itself, f has exactly one
        root in X, and it lies in the step's image, which is the ball returned. Values the search depends on
        (constants, inputs) are balls throughout, so the ball covers the root for every value they can have."""
        acb, arb = self.acb, self.arb
        if self.analytic:                                         # the root as a function of an integration variable
            if self._pending is None:
                self._pending = NotProvable("a root search inside an integrand (the root is not shown analytic in the "
                                            "variable of integration here)")
            return self._nan()
        if isinstance(start, (list, tuple)):
            raise NotProvable("a root search with more than one starting value")

        def at(x):
            self.deadline.check()
            return self._ball(f(x))

        def real_mid(z, what):
            if not (z.is_finite() and z.imag.is_zero()):
                raise NotProvable(f"a root search in which {what} is not a real number")
            return acb(z.real.mid())
        a = real_mid(self._ball(start), "the starting value")
        b = a + acb(1) / 4
        fa = real_mid(at(a), "the function")
        small = arb(2) ** (-(self.bits - 6))
        for _step in range(120):
            fb = real_mid(at(b), "the function")
            gap = b - a
            if gap.real.is_zero():
                break
            slope = (fb - fa) / gap
            if slope.real.contains(0):
                break
            a, b, fa = b, real_mid(b - fb / slope, "a step of the search"), fb
            if abs(b - a) <= small * abs(b) or fb.real.is_zero():
                break
        else:
            raise NotProvable("a root search that did not settle")
        r = b
        # f analytic on the square of half-side R around r, and bounded by M there
        radius = abs(r).upper() / 8 if not r.real.is_zero() else arb(1) / 8
        before, self.analytic = self.analytic, True
        try:
            for _try in range(48):
                box = acb(arb(r.real.mid(), radius.upper()), arb(0, radius.upper()))
                try:
                    bound = at(box)
                except (ZeroDivisionError, ValueError, ArithmeticError):
                    bound = self._nan()
                if self._pending is not None:
                    pending, self._pending = self._pending, None
                    raise NotProvable("a root search whose function is not analytic near the root: " + str(pending))
                if bound.is_finite():
                    break
                radius = radius / 16
            else:
                raise NotProvable("a root search whose function could not be shown analytic near the root")
        finally:
            self.analytic = before
        m = abs(bound).upper()
        fr = at(r)
        if not (fr.is_finite() and fr.imag.is_zero()):
            raise NotProvable("a root search whose function is not real at the root")
        h = radius * arb(2) ** (-(self.bits // 3))
        ends = at(r + acb(h)), at(r - acb(h))
        if not all(e.is_finite() and e.imag.is_zero() for e in ends):
            raise NotProvable("a root search whose function is not real near the root")
        slope0 = (ends[0].real - ends[1].real) / (2 * h)
        truncation = h * h * m / (radius - h) ** 3               # the third derivative is at most 6 M / (R - h)^3 there

        def slope_on(delta):                     # the derivative on X: the second is at most 2 M / (R - delta)^2
            spread = truncation + delta * 2 * m / (radius - delta) ** 2
            return slope0 + arb(0, spread.upper())
        first = slope_on(arb(0))
        if first.contains(0):
            raise NotProvable("a root search at a root where the derivative cannot be told from zero (a multiple root)")
        delta = (2 * abs(fr.real / first).upper() + abs(r).upper() * small * small + arb(2) ** (-8 * self.bits)).upper()
        if not (delta < radius / 4):
            raise NotProvable("a root search whose root could not be isolated")
        slope = slope_on(delta)
        whole = at(acb(arb(r.real.mid(), delta)))                 # f real-valued on the whole of X
        if slope.contains(0) or not (whole.is_finite() and whole.imag.is_zero()):
            raise NotProvable("a root search whose root could not be isolated")
        step = fr.real / slope
        if not (abs(step).upper() < delta):                       # the Newton step maps X strictly inside itself
            raise NotProvable("a root search whose root could not be isolated")
        self.root_searches += 1
        return acb(r.real - step)

    def bisect(self, f, lo, hi):
        raise NotProvable("an input that has to be solved for from another (a root search)")

    # ---- reading a result -------------------------------------------------------------------
    def is_real(self, v) -> bool:
        return bool(v.imag.contains(0))

    def certified(self, v, digits: Optional[int] = None) -> tuple:
        """(text, count): the real part to the digits that the ball certifies, rounded by the rule of rounding.py (a half to
        the even digit), and how many digits there are. ("0", None) for a ball that is exactly zero."""
        text, count, _state = self._read(v, digits)
        return text, count

    def rounds(self, v, digits: Optional[int] = None) -> str:
        """Is the last digit shown the rule's? "settled": every number in the ball rounds to the value shown. "half way":
        the ball holds the half way point between two decimals of this length and has shrunk to one part in
        10**(digits + TIE_DIGITS) around it; the even one is shown. "open": more precision would tell."""
        return self._read(v, digits)[2]

    def _read(self, v, digits: Optional[int] = None) -> tuple:
        digits = digits or self.digits
        x = v.real if isinstance(v, self.acb) else v
        if not x.is_finite():
            return "", 0, "open"
        if x.is_zero():
            return "0", None, "settled"
        if x.contains(0):
            return "", 0, "open"
        # Arb's own text says how many digits the ball certifies, each within one unit of the last. Which decimal of that
        # length is shown is then the rule's to say.
        text = x.str(digits, radius=False)
        count = len(re.split(r"[eE]", text)[0].lstrip("+-").replace(".", "").lstrip("0"))
        if not count:
            return text, count, "open"
        mid, rad, exp = (int(t) for t in x.mid_rad_10exp(count + rounding.TIE_DIGITS + 10))
        found = rounding.between(mid - rad, mid + rad, count)
        if found is None:
            return text, count, "open"
        m, k, same = found
        state = "settled" if same else "half way" if rad * 10 ** (count + rounding.TIE_DIGITS) <= abs(mid) else "open"
        return rounding.ball_layout(m, k + exp, digits), count, state

    def to_text(self, v, digits: Optional[int] = None) -> str:
        text, _count = self.certified(v, digits)
        if not self.is_real(v) and v.imag.is_finite():
            imag, _n = self.certified(self.acb(v.imag), digits)
            return f"({text or '?'} + {imag or '?'}j)"
        return text

    def enclosure(self, v, digits: Optional[int] = None) -> dict:
        """The real part's ball as exact decimal bounds: lower <= true value <= upper."""
        mid, rad, exp = (int(t) for t in v.real.mid_rad_10exp((digits or self.digits) + 4))
        return {"lower": _scientific(mid - rad, exp), "upper": _scientific(mid + rad, exp),
                "midpoint": _scientific(mid, exp), "radius": _scientific(rad, exp)}

    def to_float(self, v):
        try:
            x = float(v.real.mid())
        except (OverflowError, ValueError, TypeError):
            return None
        if math.isinf(x) or x != x or (x == 0 and not v.real.is_zero()) or (x != 0 and abs(x) < 2.2250738585072014e-308):
            return None
        return x

    def apart(self, v, lower: str, upper: str) -> bool:
        """True when the ball certainly does not meet the interval [lower, upper] of real numbers: two proven
        enclosures of one value always meet, so a gap between them means they enclose different values."""
        v = self._ball(v)
        if not v.imag.contains(0):
            return True
        return bool(v.real < self.from_text(lower).real) or bool(v.real > self.from_text(upper).real)

    def rel_diff(self, a, b) -> float:
        """An upper bound of |a - b| / max(|a|, |b|)."""
        a, b = self._ball(a), self._ball(b)
        gap = abs(a - b)
        scale = max(abs(a).abs_upper(), abs(b).abs_upper())
        if not gap.is_finite():
            return math.inf
        if scale == 0:
            return 0.0
        return float((gap / scale).abs_upper())


def _open(backend, got: dict, digits: int) -> bool:
    """Would more precision still tell which way a number that is shown rounds?"""
    value = got["value"]
    parts = [(value, digits)] + ([] if backend.is_real(value) else [(backend.acb(value.imag), digits)])
    parts += [(v, min(digits, 30)) for v in (got.get("computed") or {}).values()]
    for v, n in parts:
        _text, count, state = backend._read(v, n)
        if state == "open" and (count is None or count >= n):
            return True
    return False


def prove(run: Callable, digits: int, deadline, max_bits: Optional[int] = None, shown: bool = True):
    """Evaluate with rising precision until the ball certifies ``digits`` digits and, when the value is to be ``shown``,
    until the last digit is settled by the rounding rule (rounding.py), for the inputs computed on the way too.

    ``run(backend)`` evaluates the form with the backend given and returns whatever the caller needs, with the value
    under "value". Returns (backend, result of run). Raises NotProvable when no precision within the budget is
    enough, or the form cannot be evaluated in balls at all. Call it inside ``session()``: the working precision
    is left at the level that succeeded, so the caller can go on using the backend."""
    bits = int(digits * 3.33) + 48
    ceiling = max_bits or max(8192, bits * 32)
    stalls = undefined = 0
    while True:
        backend = ArbBackend(digits, deadline, bits)
        try:
            got = run(backend)
        except (EvaluationTimeout, NotProvable, InvalidInput):
            raise
        except StoodfastError as e:
            raise NotProvable(e.message) from None
        value = got["value"]
        if not isinstance(value, backend.acb):
            raise NotProvable("the form did not produce a number")
        _text, count = backend.certified(value, digits)
        if count is None or count >= digits:
            if not value.imag.is_finite():
                raise NotProvable("the imaginary part could not be enclosed")
            if not shown or not _open(backend, got, digits):
                return backend, got
            if bits >= ceiling:
                raise NotProvable(f"at {bits} bits of working precision the last of {digits} digits is not settled")
            bits = min(ceiling, bits * 2)
            continue
        stalls = stalls + 1 if backend.stalled else 0
        if stalls >= 2:                                           # more precision did not help the integral
            raise NotProvable(backend.stalled)
        undefined = undefined + 1 if not value.real.is_finite() else 0
        if undefined >= 3:
            raise NotProvable("the enclosure is not finite however high the working precision: the form is not defined "
                              "at these inputs, or a step divides by something that cannot be told from zero")
        if bits >= ceiling:
            why = ("it cannot be told from zero" if value.real.is_finite() and value.real.contains(0)
                   else "the enclosure is not finite" if not value.real.is_finite()
                   else f"it pins down {count} digits")
            raise NotProvable(f"at {bits} bits of working precision the enclosure is still too wide for {digits} "
                              f"digits ({why})")
        bits = min(ceiling, bits * 2)
