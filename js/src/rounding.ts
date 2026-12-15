/**
 * The one rounding rule for values shown: round to the digits asked for, a half to the even digit.
 *
 * It is the rule of the engine that writes the library's test values (Nullius, nullius/testvalues.py) and of the Python
 * package (python/src/stoodfast/rounding.py). Every calculator here shows its values by it:
 *
 * - proven: the value shown is the true value rounded by the rule. Both ends of the enclosure round to it; while they do
 *   not, the working precision is raised (ProverSession.prove). A value that is exactly half way between two decimals of
 *   that length (0.125 to two digits) can never be settled so, because its ball holds numbers on both sides however small
 *   it is. When the ball has shrunk to one part in 10^(digits + TIE_DIGITS) around the half way point, the even neighbour
 *   is shown, which is the rule's answer for the half way point itself, and the result says so.
 * - computed (decimal arithmetic, double precision): the number in hand carries rounding errors in its last places, so a
 *   half way value arrives as 0.12499999999999999 or 0.12500000000000001. It is first rounded to the places that mean
 *   something (some digits more than are shown; for a float64, its shortest decimal form), then to the digits shown, each
 *   time by the rule. Closer to half way than those places, only a proof can tell the side.
 */
export const TIE_DIGITS = 20;

/** The whole number n to `digits` significant digits: [m, k] with m * 10^k, m of exactly that many digits. */
export function halfEven(n: bigint, digits: number): [bigint, number] {
  const negative = n < 0n, size = negative ? -n : n;
  let k = size.toString().length - digits;
  if (k <= 0) return [n * 10n ** BigInt(-k), k];
  const unit = 10n ** BigInt(k), half = unit / 2n, r = size % unit;
  let q = size / unit;
  if (r > half || (r === half && q % 2n === 1n)) q += 1n;
  if (q === 10n ** BigInt(digits)) { q /= 10n; k += 1; }
  return [negative ? -q : q, k];
}

/**
 * What every number in [low, high] rounds to: one decimal (`same`), or the even one of the two when the interval holds
 * the half way point between two neighbours; null when it holds more than that.
 */
export function between(low: bigint, high: bigint, digits: number): { m: bigint; k: number; same: boolean } | null {
  const [a, ka] = halfEven(low, digits), [b, kb] = halfEven(high, digits);
  if (a === b && ka === kb) return { m: a, k: ka, same: true };
  const k = Math.min(ka, kb), gap = a * 10n ** BigInt(ka - k) - b * 10n ** BigInt(kb - k);
  if (gap !== 1n && gap !== -1n) return null;
  return a % 2n === 0n ? { m: a, k: ka, same: false } : { m: b, k: kb, same: false };
}

/** m * 10^k written the way Arb writes a number asked for with `digits` digits. */
export function ballLayout(m: bigint, k: number, digits: number): string {
  const sign = m < 0n ? "-" : "", s = (m < 0n ? -m : m).toString(), lead = k + s.length - 1;
  if (lead < -4 || lead > Math.max(6, digits - 1) || lead + 1 >= s.length) {
    return `${sign}${s[0]}${s.length > 1 ? "." + s.slice(1) : ""}e${lead < 0 ? "-" : "+"}${Math.abs(lead)}`;
  }
  if (lead < 0) return `${sign}0.${"0".repeat(-lead - 1)}${s}`;
  return `${sign}${s.slice(0, lead + 1)}.${s.slice(lead + 1)}`;
}

/** A float64 to `digits` significant digits, from its shortest decimal form. */
export function showFloat(x: number, digits: number): string {
  const d = Math.max(1, Math.min(digits, 17)), text = x.toPrecision(d);
  const parts = /^-?([0-9]+)(?:\.([0-9]+))?(?:e([+-][0-9]+))?$/.exec(String(x));
  if (d === 17 || !parts || x === 0) return text;
  const [m, k] = halfEven(BigInt(parts[1] + (parts[2] ?? "")), d);
  const rounded = Number(`${x < 0 ? "-" : ""}${m}e${k + Number(parts[3] ?? 0) - (parts[2] ?? "").length}`);
  return Number(text) === rounded ? text : rounded.toPrecision(d);
}
