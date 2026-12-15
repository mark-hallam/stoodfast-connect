// The evaluations measured on Cloudflare's hardware (measure-live.ts): a closed form, special functions, root searches, a
// finite sum, forms that cannot be proven here (an infinite sum, an integral), forms that need more work than allowed, and the nine forms that leave double precision's range. The points are
// test points of the records (for the nine, the one farthest out), given as the float64 numbers they were printed from.
export const LIVE_CASES: [group: string, id: string, form: string, inputs: Record<string, number | string>][] = [
  ["closed form", "kepler", "exact", {"a": 42813323987.193954, "M": 1.5874010519681954e+28, "m": 1e+22}],
  ["closed form", "hall-factor", "most_exact", {"S": "0.00000386959706777948594373010352364"}],
  ["special functions", "bcs-critical-field", "most_exact", {"T": "6.36718854095404288663082282295", "T_c": 6.56, "H_c0": 21544.346900318822}],
  ["special functions", "einstein-relation", "exact", {"eta": 25.89473684210526, "N_c": 2.1544346900318778e+25, "T": 633.3333333333334}],
  ["special functions", "annular-fin-efficiency", "exact", {"h": 56.44189458423447, "k": 133.88659001643393, "t": 0.002320794416806388, "r1": 0.035, "r2": 0.15333333333333332}],
  ["special functions", "airy-disk-encircled-energy", "exact", {"r": 3.7926901907322535e-06, "lam": 8e-07, "N": 13.666666666666666}],
  ["special functions", "diode-series-resistance-current", "exact", {"V": 0.3157894736842104, "R": 100.0, "I_s": 1e-10, "n": 1.6666666666666665, "T": 350.0}],
  ["root search", "kepler-equation-orbit-position", "exact", {"M": 3.3067894736842103, "ecc": 0.6603333333333333}],
  ["finite sum", "pade-delay-approximant", "exact", {"s": 0.20691380811147897, "tau": 1.0, "n": 8.0}],
  ["fallback", "harmonic-oscillator-vibrational-heat-capacity", "exact", {"T": 279.47385442721844, "Theta_v": 2210.4188991842307}],
  ["fallback", "debye-heat-capacity", "exact", {"T": 75.853803814645, "Theta": 366.6666666666667}],
  ["fallback", "bcs-gap", "exact", {"y": 0.02894961321410228, "T_c": 6.56}],
  ["more work than allowed", "ideal-bose-gas-heat-capacity", "exact", {"alpha": 0.004832930238571752}],
  ["more work than allowed", "bessel-function-zeros", "exact", {"nu": 2.631578947368421, "k": 13.666666666666666}],
  ["range", "ans-5-1-decay-heat", "exact", {"ts": 10000000.0, "Top": 100000000.0, "Pop": 10000000000.0, "Q": 4e-11, "a1": 1e-12, "lam1": 20.0, "a2": 1e-12, "lam2": 20.0, "a3": 1e-12, "lam3": 20.0}],
  ["range", "blackbody", "exact", {"nu": 112883789168468.83, "T": 2.725}],
  ["range", "blackbody", "most_exact", {"nu": 1000000000000000.0, "T": 2.725013175424514}],
  ["range", "faxen-lamm-sedimentation-boundary", "exact", {"r": 0.06357894736842105, "r_m": 0.061, "s": 1e-11, "w": 7000.0, "D": 1e-10, "t": 20000.0}],
  ["range", "gouy-chapman-potential-profile", "exact", {"x": 1e-07, "psi0": 0.3, "c": 1000.0, "z": 3.0, "eps_r": 90.0, "T": 373.0}],
  ["range", "neutron-activation-saturation", "exact", {"sigma_act": 2.0691380811147817e-30, "sigma_a": 1e-24, "phi": 1e+18, "lam": 0.01, "t_i": 10000000.0, "t_d": 86400.0}],
  ["range", "passive-cable-voltage-step-response", "exact", {"x": 0.0016842105263157896, "t": 1e-05, "lam": 0.0002, "tau": 0.002, "R_in": 10000000.0, "I0": 1e-11}],
  ["range", "tumor-control-probability-poisson", "exact", {"N": 2335721469.0901213, "alpha": 0.2, "beta": 0.02, "d": 1.8, "n": 25.0}],
  ["range", "graphene-quantum-capacitance", "exact", {"V": -0.5, "T": 4.0, "v_F": 800000.0}],
];
