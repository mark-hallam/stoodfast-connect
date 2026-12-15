/*
 * A small door between JavaScript and Arb (FLINT's ball arithmetic).
 *
 * Part of Stoodfast Connect. Copyright 2026 Mark Hallam. Apache License 2.0.
 * The libraries it is linked with (FLINT, GMP, MPFR) are under the LGPL, version 3 or later: see LICENSING.md.
 *
 * Every value is a complex ball (acb) that is guaranteed to contain the true value. JavaScript holds its address and
 * nothing else. Values live in a pool that JavaScript empties before each evaluation. Each function below makes one
 * call to the library, the same one python-flint makes for the method of that name, at the working precision set by
 * set_precision, and returns a new value. No mathematics of our own is done here.
 *
 * Work is counted, not timed (on Cloudflare Workers the clock stands still while code runs). FLINT, GMP and MPFR are
 * compiled so that every function of theirs calls __sanitizer_cov_trace_pc when it is entered (a standard compiler
 * option; their source is unchanged). That call spends one unit of fuel. When the fuel is gone, out_of_fuel is called:
 * JavaScript throws, and the half-finished instance is thrown away.
 */
#include <emscripten/emscripten.h>
#include <emscripten/stack.h>
#include <string.h>
#include <unistd.h>
#include <flint/flint.h>
#include <flint/fmpz.h>
#include <flint/mag.h>
#include <flint/arf.h>
#include <flint/arb.h>
#include <flint/arb_hypgeom.h>
#include <flint/acb.h>
#include <flint/acb_hypgeom.h>
#include <flint/acb_modular.h>
#include <flint/acb_elliptic.h>
#include <flint/acb_dirichlet.h>

#define API EMSCRIPTEN_KEEPALIVE

__attribute__((import_module("env"), import_name("out_of_fuel"), noreturn)) extern void out_of_fuel(void);
__attribute__((import_module("env"), import_name("library_error"), noreturn)) extern void library_error(void);

static int fuel = 0;
static slong prec = 64;

void __sanitizer_cov_trace_pc(void)
{
    if (--fuel < 0)
        out_of_fuel();
}

/* ---- the pool ---- */
#define CHUNK 256
#define CHUNKS 4096
static acb_ptr pool[CHUNKS];
static int used = 0, ready = 0;

/* what making one value costs beside the library's own work: the call from JavaScript and the interpreter around it */
#define CALL_COST 40

static acb_ptr fresh(void)
{
    int c = used / CHUNK;
    if ((fuel -= CALL_COST) < 0)
        out_of_fuel();
    if (c >= CHUNKS)
        library_error();
    if (used == ready)
    {
        pool[c] = _acb_vec_init(CHUNK);
        ready += CHUNK;
    }
    return pool[c] + (used++ % CHUNK);
}

API void start(void) { flint_set_abort(library_error); }
API void set_fuel(int n) { fuel = n; }
API int get_fuel(void) { return fuel; }
API void set_precision(int bits) { prec = bits; }
API int mark(void) { return used; }
API void release(int to) { used = to; }
/* a and b change places: a running total is kept in one slot while the values made on the way are released */
API void exchange(acb_ptr a, acb_ptr b) { acb_swap(a, b); }

/* What JavaScript needs to put the engine back as it was after it was stopped half-way (out of fuel, for example): all
   of its state is its memory up to heap_top, and the place of the C stack. */
API char *heap_top(void) { return (char *) sbrk(0); }
API void *stack_place(void) { return (void *) emscripten_stack_get_current(); }
extern void _emscripten_stack_restore(void *place);               /* in the compiler's own run-time library */
API void stack_back_to(void *place) { _emscripten_stack_restore(place); }

/* ---- text in and out ---- */
static char text[4096];
API char *text_buffer(void) { return text; }
API int text_size(void) { return sizeof text; }

static char *give(char *s)
{
    size_t n = strlen(s);
    if (n >= sizeof text)
        library_error();
    memcpy(text, s, n + 1);
    flint_free(s);
    return text;
}

/* ---- making values ---- */
API acb_ptr from_int(int n) { acb_ptr r = fresh(); acb_set_si(r, n); return r; }
/* a whole number held exactly by a double, or any other double: its binary value, exactly */
API acb_ptr from_double(double x) { acb_ptr r = fresh(); acb_set_d(r, x); return r; }
API acb_ptr not_a_number(void) { acb_ptr r = fresh(); arb_indeterminate(acb_realref(r)); arb_zero(acb_imagref(r)); return r; }

/* The whole number written in the text buffer times 10^exp10. Up to 10^2000 as an exact fraction divided once; beyond
   that as a ball power, because the whole number itself would not fit in memory. */
API acb_ptr from_decimal(double exp10)
{
    acb_ptr r = fresh();
    arb_ptr x = acb_realref(r);
    fmpz_t m, e;
    arb_t t;
    arb_zero(acb_imagref(r));
    fmpz_init(m); fmpz_init(e); arb_init(t);
    if (fmpz_set_str(m, text, 10) != 0)
        library_error();
    fmpz_set_d(e, exp10);
    if (exp10 >= -2000 && exp10 <= 2000)
    {
        fmpz_t d, g;
        fmpz_init(d); fmpz_init(g);
        fmpz_set_ui(d, 10);
        fmpz_pow_ui(d, d, exp10 < 0 ? (ulong) -exp10 : (ulong) exp10);
        if (exp10 < 0)
        {
            fmpz_gcd(g, m, d);
            fmpz_divexact(m, m, g);
            fmpz_divexact(d, d, g);
            arb_set_fmpz(x, m);
            arb_div_fmpz(x, x, d, prec);
        }
        else
        {
            fmpz_mul(m, m, d);
            arb_set_round_fmpz(x, m, prec);
        }
        fmpz_clear(d); fmpz_clear(g);
    }
    else
    {
        arb_t ten;
        arb_init(ten);
        arb_set_ui(ten, 10);
        arb_set_fmpz(t, e);
        arb_pow(t, ten, t, prec);
        arb_mul_fmpz(x, t, m, prec);
        arb_clear(ten);
    }
    fmpz_clear(m); fmpz_clear(e); arb_clear(t);
    return r;
}

#define CONSTANT(name, call) API acb_ptr name(void) { acb_ptr r = fresh(); call(acb_realref(r), prec); arb_zero(acb_imagref(r)); return r; }
CONSTANT(const_pi, arb_const_pi)
CONSTANT(const_e, arb_const_e)
CONSTANT(const_euler, arb_const_euler)
CONSTANT(const_catalan, arb_const_catalan)

/* ---- arithmetic ---- */
#define F1(name, body) API acb_ptr name(acb_srcptr z) { acb_ptr r = fresh(); body; return r; }
#define F2(name, body) API acb_ptr name(acb_srcptr a, acb_srcptr b) { acb_ptr r = fresh(); body; return r; }
#define F3(name, body) API acb_ptr name(acb_srcptr a, acb_srcptr b, acb_srcptr c) { acb_ptr r = fresh(); body; return r; }
F2(add, acb_add(r, a, b, prec))
F2(sub, acb_sub(r, a, b, prec))
F2(mul, acb_mul(r, a, b, prec))
F2(divide, acb_div(r, a, b, prec))
F2(power, acb_pow(r, a, b, prec))
F2(power_analytic, acb_pow_analytic(r, a, b, 1, prec))
F1(neg, acb_neg(r, z))

/* ---- functions of one value ---- */
F1(f_exp, acb_exp(r, z, prec))
F1(f_expm1, acb_expm1(r, z, prec))
F1(f_sin, acb_sin(r, z, prec))
F1(f_cos, acb_cos(r, z, prec))
F1(f_tan, acb_tan(r, z, prec))
F1(f_sinh, acb_sinh(r, z, prec))
F1(f_cosh, acb_cosh(r, z, prec))
F1(f_tanh, acb_tanh(r, z, prec))
F1(f_sec, acb_sec(r, z, prec))
F1(f_csc, acb_csc(r, z, prec))
F1(f_cot, acb_cot(r, z, prec))
F1(f_sech, acb_sech(r, z, prec))
F1(f_csch, acb_csch(r, z, prec))
F1(f_coth, acb_coth(r, z, prec))
F1(f_sinc, acb_sinc(r, z, prec))
F1(f_cospi, acb_cos_pi(r, z, prec))
F1(f_sinpi, acb_sin_pi(r, z, prec))
F1(f_log, acb_log(r, z, prec))
F1(f_log_analytic, acb_log_analytic(r, z, 1, prec))
F1(f_log1p, acb_log1p(r, z, prec))
F1(f_sqrt, acb_sqrt(r, z, prec))
F1(f_sqrt_analytic, acb_sqrt_analytic(r, z, 1, prec))
F1(f_asin, acb_asin(r, z, prec))
F1(f_acos, acb_acos(r, z, prec))
F1(f_atan, acb_atan(r, z, prec))
F1(f_asinh, acb_asinh(r, z, prec))
F1(f_acosh, acb_acosh(r, z, prec))
F1(f_atanh, acb_atanh(r, z, prec))
F1(f_gamma, acb_gamma(r, z, prec))
F1(f_rgamma, acb_rgamma(r, z, prec))
F1(f_lgamma, acb_lgamma(r, z, prec))
F1(f_digamma, acb_digamma(r, z, prec))
F1(f_erf, acb_hypgeom_erf(r, z, prec))
F1(f_erfc, acb_hypgeom_erfc(r, z, prec))
F1(f_erfi, acb_hypgeom_erfi(r, z, prec))
F1(f_zeta, acb_zeta(r, z, prec))
F1(f_eta, acb_dirichlet_eta(r, z, prec))
F1(f_airy_ai, acb_hypgeom_airy(r, NULL, NULL, NULL, z, prec))
F1(f_airy_bi, acb_hypgeom_airy(NULL, NULL, r, NULL, z, prec))
F1(f_ei, acb_hypgeom_ei(r, z, prec))
F1(f_si, acb_hypgeom_si(r, z, prec))
F1(f_ci, acb_hypgeom_ci(r, z, prec))
F1(f_fresnel_s, acb_hypgeom_fresnel(r, NULL, z, 1, prec))
F1(f_fresnel_c, acb_hypgeom_fresnel(NULL, r, z, 1, prec))
F1(f_elliptic_k, acb_modular_elliptic_k(r, z, prec))
F1(f_elliptic_e, acb_modular_elliptic_e(r, z, prec))
F1(f_agm1, acb_agm1(r, z, prec))

/* ---- functions of two values and more ---- */
F2(f_bessel_j, acb_hypgeom_bessel_j(r, a, b, prec))
F2(f_bessel_y, acb_hypgeom_bessel_y(r, a, b, prec))
F2(f_bessel_i, acb_hypgeom_bessel_i(r, a, b, prec))
F2(f_bessel_k, acb_hypgeom_bessel_k(r, a, b, prec))
F2(f_polylog, acb_polylog(r, a, b, prec))
F2(f_polygamma, acb_polygamma(r, a, b, prec))
F2(f_hurwitz_zeta, acb_hurwitz_zeta(r, a, b, prec))
F2(f_expint, acb_hypgeom_expint(r, a, b, prec))
F2(f_gamma_upper, acb_hypgeom_gamma_upper(r, a, b, 0, prec))
F2(f_gamma_lower, acb_hypgeom_gamma_lower(r, a, b, 0, prec))
F2(f_agm, acb_agm(r, a, b, prec))
F2(f_elliptic_f, acb_elliptic_f(r, a, b, 0, prec))
F2(f_elliptic_e_inc, acb_elliptic_e_inc(r, a, b, 0, prec))
F2(f_elliptic_pi, acb_elliptic_pi(r, a, b, prec))
F3(f_elliptic_pi_inc, acb_elliptic_pi_inc(r, a, b, c, 0, prec))
F2(f_hyp0f1, acb_hypgeom_0f1(r, a, b, 0, prec))
F3(f_hyp1f1, acb_hypgeom_1f1(r, a, b, c, 0, prec))
F3(f_hyperu, acb_hypgeom_u(r, a, b, c, prec))
F3(f_lerch_phi, acb_dirichlet_lerch_phi(r, a, b, c, prec))
F2(f_rising, acb_rising(r, a, b, prec))
F2(f_hermite, acb_hypgeom_hermite_h(r, a, b, prec))
F2(f_chebyt, acb_hypgeom_chebyshev_t(r, a, b, prec))
F2(f_chebyu, acb_hypgeom_chebyshev_u(r, a, b, prec))
F3(f_laguerre, acb_hypgeom_laguerre_l(r, a, b, c, prec))
F3(f_legendre, acb_hypgeom_legendre_p(r, a, b, c, 0, prec))
API acb_ptr f_hyp2f1(acb_srcptr a, acb_srcptr b, acb_srcptr c, acb_srcptr z)
{
    acb_ptr r = fresh();
    acb_hypgeom_2f1(r, a, b, c, z, 0, prec);
    return r;
}
/* 1F2(a; b1, b2; z) */
API acb_ptr f_hyp1f2(acb_srcptr a, acb_srcptr b1, acb_srcptr b2, acb_srcptr z)
{
    acb_ptr r = fresh();
    acb_struct top[1], low[2];
    top[0] = *a; low[0] = *b1; low[1] = *b2;                       /* read only: shallow copies, as python-flint makes */
    acb_hypgeom_pfq(r, top, 1, low, 2, z, 0, prec);
    return r;
}
API acb_ptr f_lambertw(acb_srcptr z, double branch)
{
    acb_ptr r = fresh();
    fmpz_t k;
    fmpz_init(k);
    fmpz_set_d(k, branch);
    acb_lambertw(r, z, k, 0, prec);
    fmpz_clear(k);
    return r;
}

/* ---- real parts, and functions of real values only (the caller checks that the imaginary part is zero) ---- */
#define R1(name, body) API acb_ptr name(acb_srcptr z) { acb_ptr r = fresh(); arb_ptr x = acb_realref(r); arb_srcptr a = acb_realref(z); body; arb_zero(acb_imagref(r)); return r; }
R1(real_part, arb_set(x, a))
R1(imag_part, (void) a; arb_set(x, acb_imagref(z)))
R1(absolute, (void) a; acb_abs(x, z, prec))
R1(f_sign, arb_sgn(x, a))
R1(f_floor, arb_floor(x, a, prec))
R1(f_ceil, arb_ceil(x, a, prec))
R1(f_erfinv, arb_hypgeom_erfinv(x, a, prec))
R1(midpoint, arf_set(arb_midref(x), arb_midref(a)); mag_zero(arb_radref(x)))
R1(upper_bound, arb_get_ubound_arf(arb_midref(x), a, prec); mag_zero(arb_radref(x)))
API acb_ptr f_atan2(acb_srcptr y, acb_srcptr x)
{
    acb_ptr r = fresh();
    arb_atan2(acb_realref(r), acb_realref(y), acb_realref(x), prec);
    arb_zero(acb_imagref(r));
    return r;
}
/* the real ball m +- |e| (m and e are the real parts of the two values) */
API acb_ptr real_ball(acb_srcptr m, acb_srcptr e)
{
    acb_ptr r = fresh();
    arb_set(acb_realref(r), acb_realref(m));
    arb_add_error(acb_realref(r), acb_realref(e));
    arb_zero(acb_imagref(r));
    return r;
}
API acb_ptr complex_of(acb_srcptr re, acb_srcptr im)
{
    acb_ptr r = fresh();
    arb_set(acb_realref(r), acb_realref(re));
    arb_set(acb_imagref(r), acb_realref(im));
    return r;
}
API acb_ptr two_to(int n) { acb_ptr r = fresh(); acb_one(r); acb_mul_2exp_si(r, r, n); return r; }

/* ---- questions: answered yes only when it is certain for every value in the ball ---- */
#define ASK(name, expression) API int name(acb_srcptr z) { return expression; }
ASK(is_finite, acb_is_finite(z))
ASK(real_finite, arb_is_finite(acb_realref(z)))
ASK(imag_finite, arb_is_finite(acb_imagref(z)))
ASK(real_zero, arb_is_zero(acb_realref(z)))
ASK(imag_zero, arb_is_zero(acb_imagref(z)))
ASK(real_has_zero, arb_contains_zero(acb_realref(z)))
ASK(imag_has_zero, arb_contains_zero(acb_imagref(z)))
API int real_less(acb_srcptr a, acb_srcptr b) { return arb_lt(acb_realref(a), acb_realref(b)); }

/* off the cut along the negative real axis, and off zero */
ASK(off_negative_axis, arb_is_positive(acb_realref(z)) || arb_is_positive(acb_imagref(z)) || arb_is_negative(acb_imagref(z)))
static int inside_one(arb_srcptr x)
{
    arb_t t;
    int yes;
    arb_init(t);
    arb_abs(t, x);
    arb_sub_ui(t, t, 1, prec);
    yes = arb_is_negative(t);
    arb_clear(t);
    return yes;
}
/* off the cuts that run up and down the imaginary axis from +-i */
ASK(off_imaginary_cuts, inside_one(acb_imagref(z)) || arb_is_positive(acb_realref(z)) || arb_is_negative(acb_realref(z)))
/* off the cuts along the real axis outside (-1, 1) */
ASK(off_real_cuts, inside_one(acb_realref(z)) || arb_is_positive(acb_imagref(z)) || arb_is_negative(acb_imagref(z)))

/* The whole number a value exactly is, as a double (infinite when beyond 2^53), or not-a-number when it is not one. */
API double whole_number(acb_srcptr z)
{
    double x;
    if (!arb_is_zero(acb_imagref(z)) || !arb_is_exact(acb_realref(z)) || !arf_is_int(arb_midref(acb_realref(z))))
        return __builtin_nan("");
    x = arf_get_d(arb_midref(acb_realref(z)), ARF_RND_NEAR);
    if (x > 9007199254740992.0) return __builtin_inf();
    if (x < -9007199254740992.0) return -__builtin_inf();
    return x;
}
API int log2_size(acb_srcptr z)      /* e with |real midpoint| < 2^e, clamped; 0 for zero */
{
    arf_srcptr m = arb_midref(acb_realref(z));
    if (arf_is_special(m)) return 0;
    if (arf_cmpabs_2exp_si(m, 1000000000) > 0) return 1000000000;
    if (arf_cmpabs_2exp_si(m, -1000000000) < 0) return -1000000000;
    return (int) arf_abs_bound_lt_2exp_si(m);
}

/* ---- reading a result ---- */
/* the digits of the real part that the ball certifies, each right to within one unit of the last one shown */
API char *certified(acb_srcptr z, int digits) { return give(arb_get_str(acb_realref(z), digits, ARB_STR_NO_RADIUS)); }
/* whole numbers "mid rad exp" with |real part - mid * 10^exp| <= rad * 10^exp */
API char *decimal_ball(acb_srcptr z, int digits)
{
    fmpz_t m, d, e;
    char *a, *b, *c;
    size_t na, nb, nc;
    fmpz_init(m); fmpz_init(d); fmpz_init(e);
    arb_get_fmpz_mid_rad_10exp(m, d, e, acb_realref(z), digits);
    a = fmpz_get_str(NULL, 10, m); b = fmpz_get_str(NULL, 10, d); c = fmpz_get_str(NULL, 10, e);
    na = strlen(a); nb = strlen(b); nc = strlen(c);
    if (na + nb + nc + 3 > sizeof text)
        library_error();
    memcpy(text, a, na); text[na] = ' ';
    memcpy(text + na + 1, b, nb); text[na + nb + 1] = ' ';
    memcpy(text + na + nb + 2, c, nc + 1);
    flint_free(a); flint_free(b); flint_free(c);
    fmpz_clear(m); fmpz_clear(d); fmpz_clear(e);
    return text;
}
API double to_double(acb_srcptr z) { return arf_get_d(arb_midref(acb_realref(z)), ARF_RND_NEAR); }

/* an upper bound of |a - b| / max(|a|, |b|); infinite when the difference could not be enclosed */
API double relative_difference(acb_srcptr a, acb_srcptr b)
{
    acb_t d;
    arb_t gap;
    arf_t ua, ub;
    double out;
    acb_init(d); arb_init(gap); arf_init(ua); arf_init(ub);
    acb_sub(d, a, b, prec);
    acb_abs(gap, d, prec);
    acb_get_abs_ubound_arf(ua, a, prec);
    acb_get_abs_ubound_arf(ub, b, prec);
    if (arf_cmp(ub, ua) > 0) arf_swap(ua, ub);
    if (!arb_is_finite(gap)) out = __builtin_inf();
    else if (arf_is_zero(ua)) out = 0.0;
    else
    {
        arb_div_arf(gap, gap, ua, prec);
        arb_get_abs_ubound_arf(ub, gap, prec);
        out = arf_get_d(ub, ARF_RND_UP);
    }
    acb_clear(d); arb_clear(gap); arf_clear(ua); arf_clear(ub);
    return out;
}

API const char *library_version(void) { return FLINT_VERSION; }
