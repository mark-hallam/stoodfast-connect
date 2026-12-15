"""The one rounding rule for values shown: round to the digits asked for, a half to the even digit.

It is the rule of the engine that writes the library's test values (Nullius, nullius/testvalues.py) and of the TypeScript
package and hosted connector (js/src/rounding.ts). Every calculator here shows its values by it:

- **proven**: the value shown is the true value rounded by the rule. Both ends of the enclosure round to it; while they do
  not, the working precision is raised (``proven.prove``). A value that is exactly half way between two decimals of that
  length (0.125 to two digits) can never be settled so, because its ball holds numbers on both sides however small it is.
  When the ball has shrunk to one part in 10**(digits + TIE_DIGITS) around the half way point, the even neighbour is
  shown, which is the rule's answer for the half way point itself, and the result says so.
- **computed** (mpmath, double precision): the number in hand carries rounding errors in its last places, so a half way
  value arrives as 0.12499999999999999 or 0.12500000000000001. It is first rounded to the places that mean something (some
  digits more than are shown; for a float, its shortest decimal form), then to the digits shown, each time by the rule.
  Closer to half way than those places, only a proof can tell the side.
"""
from __future__ import annotations

import decimal

TIE_DIGITS = 20
_EVEN = decimal.ROUND_HALF_EVEN


def half_even(n: int, digits: int) -> tuple:
    """The whole number n to ``digits`` significant digits: (m, k) with m * 10**k, m of exactly that many digits."""
    size = abs(n)
    k = len(str(size)) - digits
    if k <= 0:
        return n * 10 ** -k, k
    q, r = divmod(size, 10 ** k)
    half = 5 * 10 ** (k - 1)
    if r > half or (r == half and q % 2):
        q += 1
    if q == 10 ** digits:
        q, k = q // 10, k + 1
    return (-q if n < 0 else q), k


def between(low: int, high: int, digits: int):
    """What every number in [low, high] rounds to. (m, k, True) when that is one decimal; (m, k, False) with the even one
    of the two when the interval holds the half way point between two neighbours; None when it holds more than that."""
    a, b = half_even(low, digits), half_even(high, digits)
    if a == b:
        return (*a, True)
    k = min(a[1], b[1])
    if abs(a[0] * 10 ** (a[1] - k) - b[0] * 10 ** (b[1] - k)) != 1:
        return None
    return (*(a if a[0] % 2 == 0 else b), False)


def decimal_text(text: str, *digits: int) -> decimal.Decimal:
    """A decimal text rounded to each of ``digits`` in turn."""
    d = decimal.Decimal(text)
    for n in digits:
        d = decimal.Context(prec=n, Emax=decimal.MAX_EMAX, Emin=decimal.MIN_EMIN, rounding=_EVEN).plus(d)
    return d


def ball_layout(m: int, k: int, digits: int) -> str:
    """m * 10**k written the way Arb writes a number asked for with ``digits`` digits."""
    sign, s = ("-" if m < 0 else ""), str(abs(m))
    lead = k + len(s) - 1
    if not -4 <= lead <= max(6, digits - 1) or lead + 1 >= len(s):
        return sign + s[0] + ("." + s[1:] if len(s) > 1 else "") + f"e{lead:+d}"
    if lead < 0:
        return sign + "0." + "0" * (-lead - 1) + s
    return sign + s[:lead + 1] + "." + s[lead + 1:]
