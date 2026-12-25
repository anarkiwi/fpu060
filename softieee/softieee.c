// Clean-room implementation of the documented softieee.library functions.
// Only 32-bit products and quotients that the 68060 executes natively are used.

typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef unsigned long long u64;

typedef struct {
  u16 se, pad;
  u32 hi, lo;
} ext;

// (-1)^s * (m + g / 2^32) * 2^(e - BIAS - 63); g keeps a sticky lowest bit.
typedef struct {
  u32 s;
  int e;
  u64 m;
  u32 g;
} num;

typedef u32 fraction[3]; // 96 fractional bits, most significant word first

typedef struct {
  u8 library[48];
  u32 fpcr, fpsr;
} base;

#include "tables.h"

enum { BIAS = 0x3fff, SPECIAL = 0x7fff, HUGE_EXPONENT = 0x20000 };
enum { ZERO = 1, INFINITE, NOT_A_NUMBER };

#define SIGN 0x80000000u
#define TOP 0x8000000000000000ull
#define CC_N 0x08000000u
#define CC_Z 0x04000000u
#define CC_I 0x02000000u
#define CC_NAN 0x01000000u
#define CC_ALL 0x0f000000u
#define SNAN 0x4000u
#define OPERR 0x2000u
#define OVFL 0x1000u
#define UNFL 0x0800u
#define DZ 0x0400u
#define INEX2 0x0200u
#define INEX1 0x0100u

enum { NEAREST = 0, TO_ZERO = 0x10, DOWN = 0x20, UP = 0x30, MODE = 0x30 };
enum { SINGLE = 0x40, DOUBLE = 0x80, PRECISION = 0xc0 };

#define ENTRY(name)                                                            \
  int name(u32 d0 __attribute__((unused)), u32 d1 __attribute__((unused)),     \
           ext *a0 __attribute__((unused)), ext *a1 __attribute__((unused)),   \
           base *b)
#define HOT static inline __attribute__((always_inline))
#define COLD static __attribute__((noinline))
#define RARE static __attribute__((noinline, cold))

HOT u32 high(u64 x) { return x >> 32; }
HOT u64 join(u32 h, u32 l) { return (u64)h << 32 | l; }

HOT u32 mulw(u32 a, u32 b) {
  asm("mulu.w %1,%0" : "+d"(a) : "d"(b) : "cc");
  return a;
}

HOT u32 swap(u32 a) {
  asm("swap %0" : "+d"(a) : : "cc");
  return a;
}

HOT u32 zeros(u32 a) {
  u32 n;
  asm("bfffo %1{#0:#32},%0" : "=d"(n) : "d"(a) : "cc");
  return n;
}

// Quotient in the lower and remainder in the upper half. It must fit 16 bits.
HOT u32 divw(u32 a, u32 b) {
  asm("divu.w %1,%0" : "+d"(a) : "d"(b) : "cc");
  return a;
}

HOT u64 mul(u32 a, u32 b) {
  u32 top, low, middle;
  asm("move.l %[a],%[low]\n\t"
      "move.l %[b],%[top]\n\t"
      "mulu.w %[b],%[low]\n\t"
      "swap %[top]\n\t"
      "move.l %[a],%[middle]\n\t"
      "mulu.w %[top],%[middle]\n\t"
      "swap %[a]\n\t"
      "mulu.w %[a],%[b]\n\t"
      "mulu.w %[a],%[top]\n\t"
      "add.l %[b],%[middle]\n\t"
      "moveq #0,%[b]\n\t"
      "addx.l %[b],%[b]\n\t"
      "swap %[middle]\n\t"
      "swap %[b]\n\t"
      "move.w %[middle],%[b]\n\t"
      "clr.w %[middle]\n\t"
      "add.l %[middle],%[low]\n\t"
      "addx.l %[b],%[top]"
      : [top] "=&d"(top), [low] "=&d"(low), [middle] "=&d"(middle), [a] "+d"(a),
        [b] "+d"(b)
      :
      : "cc");
  return join(top, low);
}

// Upper half of a product, at most three units low.
u64 mulhi(u64 a, u64 b);

// ---- 96-bit magnitude helpers ----

COLD void shift_right(u64 *m, u32 *g, u32 d) {
  u64 x = *m;
  u32 y = *g;
  if (d >= 96) {
    y = (x | y) != 0;
    x = 0;
  } else {
    for (; d >= 32; d -= 32) {
      y = (u32)x | (y != 0);
      x = high(x);
    }
    if (d) {
      u32 lost = y << (32 - d);
      y = y >> d | (u32)x << (32 - d) | (lost != 0);
      x >>= d;
    }
  }
  *m = x;
  *g = y;
}

COLD void shift_left(u64 *m, u32 *g, u32 d) {
  for (; d >= 32; d -= 32) {
    *m = *m << 32 | *g;
    *g = 0;
  }
  if (d) {
    *m = *m << d | *g >> (32 - d);
    *g <<= d;
  }
}

COLD void normalize(num *x) {
  if (!(x->m | x->g))
    return;
  while (!high(x->m)) {
    x->m = x->m << 32 | x->g;
    x->g = 0;
    x->e -= 32;
  }
  u32 n = zeros(high(x->m));
  if (n) {
    shift_left(&x->m, &x->g, n);
    x->e -= n;
  }
}

HOT int is_zero(const num *x) { return !(x->m | x->g); }

// ---- status and storage ----

COLD void status(base *b, u32 bits) {
  if (bits & (SNAN | OPERR))
    bits |= 0x80;
  if (bits & OVFL)
    bits |= 0x48;
  if ((bits & (UNFL | INEX2)) == (UNFL | INEX2))
    bits |= 0x20;
  if (bits & DZ)
    bits |= 0x10;
  if (bits & (INEX2 | INEX1))
    bits |= 8;
  b->fpsr = (b->fpsr & 0x00ff00f8) | bits;
}

// Report exceptions of conversions that leave the condition codes alone.
COLD void exceptions(base *b, u32 bits) {
  status(b, (b->fpsr & CC_ALL) | bits);
}

HOT void put(ext *r, u32 se, u64 m) {
  r->se = se;
  r->pad = 0;
  r->hi = high(m);
  r->lo = m;
}

RARE void put_zero(base *b, ext *r, u32 s, u32 bits) {
  put(r, s >> 16, 0);
  status(b, CC_Z | s >> 4 | bits);
}

RARE void put_infinity(base *b, ext *r, u32 s, u32 bits) {
  put(r, s >> 16 | SPECIAL, 0);
  status(b, CC_I | s >> 4 | bits);
}

RARE void put_invalid(base *b, ext *r) {
  put(r, SPECIAL, ~0ull);
  status(b, CC_NAN | OPERR);
}

HOT int round_up(u32 mode, u32 s, int odd, u32 g) {
  if (mode == NEAREST)
    return g > SIGN || (g == SIGN && odd);
  return g && mode == (s ? DOWN : UP);
}

#define SINGLE_BITS 0xffffff0000000000ull
#define DOUBLE_BITS 0xfffffffffffff800ull

typedef struct {
  u32 width; // discarded mantissa bits
  int minimum, maximum;
  u64 mask;
} format;

static const format EXTENDED = {0, 0, 0x7ffe, ~0ull};
static const format FORMATS[] = {{40, 0x3f81, 0x407e, SINGLE_BITS},
                                 {11, 0x3c01, 0x43fe, DOUBLE_BITS},
                                 {40, 0x3f81, 0x407e, SINGLE_BITS}};
static const format SINGLE_MANTISSA = {40, 0, 0x7ffe, SINGLE_BITS};

// Round a normalized value to a format. Returns exception bits.
RARE u32 round_to(num *x, const format *f, u32 mode) {
  u32 bits = 0;
  if (x->e < 0) {
    shift_right(&x->m, &x->g, -x->e);
    x->e = 0;
  }
  if (f->width) {
    // The mask is contiguous, so its negation is one unit in the last place.
    u32 g = x->g;
    u64 m = x->m;
    shift_right(&m, &g, f->width);
    if (g)
      bits = INEX2;
    x->m &= f->mask;
    if (round_up(mode, x->s, m & 1, g)) {
      x->m -= f->mask;
      if (!x->m) {
        x->m = TOP;
        x->e++;
      }
    }
  } else if (x->g) {
    bits = INEX2;
    if (round_up(mode, x->s, x->m & 1, x->g) && !++x->m) {
      x->m = TOP;
      x->e++;
    }
  }
  x->g = 0;
  if (x->e > f->maximum) {
    x->e = SPECIAL;
    x->m = 0;
    if (mode != NEAREST && mode != (x->s ? DOWN : UP)) {
      x->e = f->maximum;
      x->m = f->mask;
    }
    return bits | OVFL;
  }
  if (x->e < f->minimum || !(high(x->m) & SIGN))
    bits |= UNFL;
  return bits;
}

RARE void store_format(base *b, ext *r, num *x, const format *f, u32 bits) {
  bits |= round_to(x, f, b->fpcr & MODE);
  if (x->e == SPECIAL) {
    put_infinity(b, r, x->s, bits);
  } else if (!x->m) {
    put_zero(b, r, x->s, bits);
  } else {
    put(r, x->s >> 16 | x->e, x->m);
    status(b, x->s >> 4 | bits);
  }
}

HOT const format *current(base *b) {
  u32 precision = b->fpcr & PRECISION;
  return precision ? &FORMATS[(precision >> 6) - 1] : &EXTENDED;
}

RARE void store_general(base *b, ext *r, num *x) {
  store_format(b, r, x, current(b), 0);
}

// Store a normalized non-zero value, rounding to nearest extended inline.
COLD void finish(base *b, ext *r, num *x) {
  if ((b->fpcr & (PRECISION | MODE)) || (u32)x->e >= SPECIAL - 1) {
    store_general(b, r, x);
    return;
  }
  u64 m = x->m;
  u32 e = x->e, g = x->g, bits = x->s >> 4;
  if (g) {
    bits |= INEX2 | 8;
    if ((int)g < 0 && ((g << 1) | ((u32)m & 1)) && !++m) {
      m = TOP;
      e++;
    }
  }
  put(r, x->s >> 16 | e, m);
  b->fpsr = (b->fpsr & 0x00ff00f8) | bits;
}

// Continuation of the assembly code for results outside the normal range.
void store_rounded(base *b, ext *r, num *x, u32 bits);
void store_rounded(base *b, ext *r, num *x, u32 bits) {
  store_format(b, r, x, current(b), bits);
}

// Results of transcendental functions are never exact.
COLD void finish_inexact(base *b, ext *r, num *x) {
  x->g |= 1;
  finish(b, r, x);
}

// ---- operands ----

COLD int load_special(num *x) {
  if (x->e == SPECIAL)
    return x->m << 1 ? NOT_A_NUMBER : INFINITE;
  if (!x->m)
    return ZERO;
  normalize(x);
  return 0;
}

COLD int load(const ext *p, num *x) {
  u32 se = p->se;
  x->s = se << 16 & SIGN;
  x->e = se & SPECIAL;
  x->m = join(p->hi, p->lo);
  x->g = 0;
  if ((int)p->hi < 0 && x->e != SPECIAL)
    return 0;
  return load_special(x);
}

HOT int is_nan(const ext *p) {
  return (p->se & SPECIAL) == SPECIAL && (p->hi << 1 | p->lo);
}

HOT u32 signaling(const ext *p) {
  return is_nan(p) && !(p->hi & 0x40000000) ? SNAN : 0;
}

// Copy the first NaN of two operands, made quiet, to the result.
COLD int propagate(base *b, ext *r, const ext *y) {
  u32 bits = signaling(r) | signaling(y);
  if (!is_nan(r)) {
    if (!is_nan(y))
      return 0;
    *r = *y;
  }
  r->pad = 0;
  r->hi |= 0x40000000;
  status(b, CC_NAN | (r->se & 0x8000 ? CC_N : 0) | bits);
  return 1;
}

// ---- wide arithmetic ----

COLD void add(num *r, const num *x, const num *y) {
  if (x->e < y->e ||
      (x->e == y->e && (x->m < y->m || (x->m == y->m && x->g < y->g)))) {
    const num *t = x;
    x = y;
    y = t;
  }
  u64 m = y->m, xm = x->m;
  u32 g = y->g, xg = x->g, s = x->s;
  int e = x->e, d = e - y->e;
  if (d)
    shift_right(&m, &g, d);
  if (s == y->s) {
    g += xg;
    u32 carry = g < xg;
    m += xm;
    int over = m < xm;
    if (carry && !++m)
      over = 1;
    if (over) {
      g = g >> 1 | (g & 1) | (u32)m << 31;
      m = m >> 1 | TOP;
      e++;
    }
    r->s = s;
    r->e = e;
    r->m = m;
    r->g = g;
    return;
  }
  m = xm - m - (xg < g);
  r->s = s;
  r->e = e;
  r->m = m;
  r->g = xg - g;
  if (!(high(m) & SIGN))
    normalize(r);
}

HOT void product(num *r, const num *x, const num *y) {
  u32 a1 = high(x->m), a0 = x->m, b1 = high(y->m), b0 = y->m;
  u64 m = mul(a1, b1);
  u32 g = 0;
  int e = x->e + y->e - BIAS + 1;
  if (a0 | b0) {
    u64 low = mul(a0, b0), t = mul(a1, b0), u = mul(a0, b1);
    t += high(low);
    u += t;
    m += high(u);
    if (u < t)
      m += 1ull << 32;
    g = u;
    if (!(high(m) & SIGN)) {
      m = m << 1 | g >> 31;
      g = g << 1 | (u32)low >> 31;
      low <<= 1;
      e--;
    }
    g |= (u32)low != 0;
  } else if (!(high(m) & SIGN)) {
    m <<= 1;
    e--;
  }
  r->s = x->s ^ y->s;
  r->e = e;
  r->m = m;
  r->g = g;
}

COLD void multiply(num *r, const num *x, const num *y) {
  u64 cross = 0;
  if (x->g)
    cross = high(mul(x->g, high(y->m)));
  if (y->g)
    cross += high(mul(y->g, high(x->m)));
  int e = x->e + y->e;
  product(r, x, y);
  if (cross) {
    if (r->e == e - BIAS)
      cross <<= 1;
    cross += r->g;
    r->g = cross;
    r->m += high(cross);
    if (!(high(r->m) & SIGN)) {
      r->m = TOP;
      r->e++;
    }
  }
}

// ---- division ----

// Next 32 quotient bits of remainder:low over a normalized divisor above it.
u32 digit(u64 *remainder, u32 low, const u64 *divisor);

// Quotient of two normalized values.
COLD void divide(num *r, const num *x, const num *y) {
  u64 rem = x->m;
  u32 low = x->g;
  int e = x->e - y->e + BIAS;
  if (rem >= y->m) {
    low = low >> 1 | (low & 1) | (u32)rem << 31;
    rem >>= 1;
  } else {
    e--;
  }
  u32 q2 = digit(&rem, low, &y->m), q1 = 0, q0 = 0;
  if (rem) {
    q1 = digit(&rem, 0, &y->m);
    q0 = digit(&rem, 0, &y->m) | (rem != 0);
  }
  u64 m = join(q2, q1);
  if (y->g) {
    // The divisor's extra bits lower the quotient by a fraction g / m of it.
    rem = (u64)high(mul(q2, y->g)) << 31;
    u32 excess = digit(&rem, 0, &y->m), old = q0;
    m -= excess >> 31;
    excess <<= 1;
    q0 -= excess;
    m -= old < excess;
  }
  r->s = x->s ^ y->s;
  r->e = e;
  r->m = m;
  r->g = q0;
  if (!(high(m) & SIGN))
    normalize(r);
}

// ---- square root ----

// Zimmermann, "Karatsuba square root", 1999: 16, 32, 64 then 128 bits.
COLD u32 root32(u32 n, u32 *remainder) {
  u32 s = ROOT[(n >> 24) - 64], r = (n >> 16) - s * s;
  if (r > 2 * s) {
    r -= 2 * s + 1;
    s++;
  }
  u32 t = divw(r << 8 | (n >> 8 & 0xff), 2 * s), q = t & 0xffff, u = t >> 16;
  int rest = (int)(u << 8 | (n & 0xff)) - (int)(q * q);
  s = (s << 8) + q;
  if (rest < 0) {
    rest += 2 * s - 1;
    s--;
  }
  *remainder = rest;
  return s;
}

COLD u32 root64(u64 n, u64 *remainder) {
  u32 r, s = root32(high(n), &r);
  u32 low = n, q = 0;
  if (r >= 2 * s) {
    r -= 2 * s;
    q = 0x10000;
  }
  // The partial remainder may need 33 bits, so halve both operands.
  u32 t = divw(r << 15 | low >> 17, s);
  q += t & 0xffff;
  r = t >> 16 << 1 | (low >> 16 & 1);
  u64 rest = join(r >> 16, r << 16 | (low & 0xffff));
  u64 square = q >> 16 ? 1ull << 32 : mulw(q, q);
  u64 root = ((u64)s << 16) + q;
  if (rest < square) {
    rest += (root << 1) - 1;
    root--;
  }
  *remainder = rest - square;
  return root;
}

COLD void square_root(num *r, const num *x) {
  u64 m = x->m, rest;
  u32 low = x->g;
  int e = x->e - BIAS;
  if (!(e & 1)) {
    low = low >> 1 | (low & 1) | (u32)m << 31;
    m >>= 1;
  }
  u32 s1 = root64(m, &rest);
  u64 d = (u64)s1 << 32;
  u64 u = rest << 31 | low >> 1;
  u32 s0;
  if (rest >> 1 >= s1) {
    s0 = ~0u;
  } else {
    u64 h = u;
    s0 = digit(&h, 0, &d);
  }
  u64 root = join(s1, s0);
  // The remainder is rest:low:0 - 2^33 * s1 * s0 - s0^2.
  u64 cross = mul(s1, s0), square = mul(s0, s0);
  u64 lower = join(low, 0), minus = join((u32)cross << 1, 0);
  u64 top = rest - (cross >> 31) - (lower < minus);
  lower -= minus;
  top -= lower < square;
  lower -= square;
  while ((long long)top < 0) {
    root--;
    u64 back = lower + (root << 1 | 1);
    top += (root >> 63) + (back < lower);
    lower = back;
  }
  r->s = 0;
  r->e = (e >> 1) + BIAS;
  r->m = root;
  r->g = top || lower > root ? SIGN | 1 : lower != 0;
}

// ---- basic functions ----

RARE void add_special(base *b, ext *a0, const ext *a1, u32 flip) {
  num x, y;
  if (propagate(b, a0, a1))
    return;
  int kx = load(a0, &x), ky = load(a1, &y);
  y.s ^= flip;
  if (kx == INFINITE && ky == INFINITE && x.s != y.s)
    put_invalid(b, a0);
  else if (kx == INFINITE)
    put_infinity(b, a0, x.s, 0);
  else if (ky == INFINITE)
    put_infinity(b, a0, y.s, 0);
  else if (kx != ZERO)
    finish(b, a0, &x);
  else if (ky != ZERO)
    finish(b, a0, &y);
  else if (x.s == y.s)
    put_zero(b, a0, x.s, 0);
  else
    put_zero(b, a0, (b->fpcr & MODE) == DOWN ? SIGN : 0, 0);
}

COLD void add_signed(base *b, ext *a0, const ext *a1, u32 flip) {
  num x, y, r;
  if (load(a0, &x) | load(a1, &y)) {
    add_special(b, a0, a1, flip);
    return;
  }
  y.s ^= flip;
  add(&r, &x, &y);
  if (is_zero(&r))
    put_zero(b, a0, (b->fpcr & MODE) == DOWN ? SIGN : 0, 0);
  else
    finish(b, a0, &r);
}

ENTRY(ExtAdd) {
  add_signed(b, a0, a1, 0);
  return 0;
}

ENTRY(ExtSub) {
  add_signed(b, a0, a1, SIGN);
  return 0;
}

RARE void multiply_special(base *b, ext *a0, const ext *a1) {
  num x, y;
  if (propagate(b, a0, a1))
    return;
  int kx = load(a0, &x), ky = load(a1, &y);
  if (kx + ky == ZERO + INFINITE && kx && ky)
    put_invalid(b, a0);
  else if (kx == INFINITE || ky == INFINITE)
    put_infinity(b, a0, x.s ^ y.s, 0);
  else
    put_zero(b, a0, x.s ^ y.s, 0);
}

ENTRY(ExtMul) {
  num x, y, r;
  if (load(a0, &x) | load(a1, &y)) {
    multiply_special(b, a0, a1);
    return 0;
  }
  product(&r, &x, &y);
  finish(b, a0, &r);
  return 0;
}

RARE void divide_special(base *b, ext *a0, const ext *a1) {
  num x, y;
  if (propagate(b, a0, a1))
    return;
  int kx = load(a0, &x), ky = load(a1, &y);
  if (kx && kx == ky)
    put_invalid(b, a0);
  else if (kx == INFINITE || ky == ZERO)
    put_infinity(b, a0, x.s ^ y.s, kx ? 0 : DZ);
  else
    put_zero(b, a0, x.s ^ y.s, 0);
}

ENTRY(ExtDiv) {
  num x, y, r;
  if (load(a0, &x) | load(a1, &y)) {
    divide_special(b, a0, a1);
    return 0;
  }
  divide(&r, &x, &y);
  finish(b, a0, &r);
  return 0;
}

RARE int single_operands(ext *a0, const ext *a1, num *x, num *y) {
  int special = load(a0, x) | load(a1, y);
  x->m &= SINGLE_BITS;
  y->m &= SINGLE_BITS;
  return special;
}

__attribute__((cold)) ENTRY(ExtSglMul) {
  num x, y, r;
  if (single_operands(a0, a1, &x, &y)) {
    multiply_special(b, a0, a1);
    return 0;
  }
  multiply(&r, &x, &y);
  store_format(b, a0, &r, &SINGLE_MANTISSA, 0);
  return 0;
}

__attribute__((cold)) ENTRY(ExtSglDiv) {
  num x, y, r;
  if (single_operands(a0, a1, &x, &y)) {
    divide_special(b, a0, a1);
    return 0;
  }
  divide(&r, &x, &y);
  store_format(b, a0, &r, &SINGLE_MANTISSA, 0);
  return 0;
}

ENTRY(ExtSqrt) {
  num x, r;
  int kind = load(a0, &x);
  if (kind == NOT_A_NUMBER)
    propagate(b, a0, a0);
  else if (kind == ZERO)
    put_zero(b, a0, x.s, 0);
  else if (x.s)
    put_invalid(b, a0);
  else if (kind)
    put_infinity(b, a0, 0, 0);
  else {
    square_root(&r, &x);
    finish(b, a0, &r);
  }
  return 0;
}

ENTRY(ExtCmp) {
  num x, y;
  int kx = load(a0, &x), ky = load(a1, &y), order;
  if (kx == NOT_A_NUMBER || ky == NOT_A_NUMBER) {
    status(b, CC_NAN | signaling(a0) | signaling(a1));
    return 0;
  }
  if (kx == ZERO && ky == ZERO) {
    status(b, CC_Z | x.s >> 4);
    return 0;
  }
  if (kx == ZERO)
    order = -1;
  else if (ky == ZERO)
    order = 1;
  else if (x.s != y.s)
    order = 1;
  else if (x.e != y.e)
    order = x.e > y.e ? 1 : -1;
  else if (kx || x.m == y.m)
    order = 0;
  else
    order = x.m > y.m ? 1 : -1;
  if (kx == ZERO ? y.s : x.s)
    order = -order;
  if (order)
    b->fpsr = (b->fpsr & 0x00ff00f8) | (order < 0 ? CC_N : 0);
  else
    status(b, CC_Z | x.s >> 4);
  return order;
}

ENTRY(ExtTst) {
  num x;
  int kind = load(a0, &x);
  u32 bits = x.s >> 4;
  if (kind == NOT_A_NUMBER) {
    status(b, bits | CC_NAN | signaling(a0));
    a0->hi |= 0x40000000;
    return 0;
  }
  if (kind == ZERO)
    bits |= CC_Z;
  if (kind == INFINITE)
    bits |= CC_I;
  b->fpsr = (b->fpsr & 0x00ff00f8) | bits;
  return kind == ZERO ? 0 : x.s ? -1 : 1;
}

// Round to the target format after replacing the sign.
COLD void copy(base *b, ext *r, u32 keep, u32 flip) {
  num x;
  int kind = load(r, &x);
  x.s = (x.s & keep) ^ flip;
  if (kind == NOT_A_NUMBER) {
    r->se = x.s >> 16 | SPECIAL;
    propagate(b, r, r);
  } else if (kind == INFINITE) {
    put_infinity(b, r, x.s, 0);
  } else if (kind) {
    put_zero(b, r, x.s, 0);
  } else {
    finish(b, r, &x);
  }
}

ENTRY(ExtAbs) {
  copy(b, a0, 0, 0);
  return 0;
}

ENTRY(ExtNeg) {
  copy(b, a0, SIGN, SIGN);
  return 0;
}

__attribute__((cold)) ENTRY(ExtNormalize) {
  if (is_nan(a0)) {
    status(b, CC_NAN | (a0->se & 0x8000 ? CC_N : 0));
    return 0;
  }
  copy(b, a0, SIGN, 0);
  return 0;
}

// Handle NaN, infinity and zero for functions that map each to itself.
COLD int identity_special(base *b, ext *r, int kind) {
  if (!kind)
    return 0;
  copy(b, r, SIGN, 0);
  return 1;
}

__attribute__((cold)) ENTRY(ExtScale) {
  num x, y;
  if (propagate(b, a0, a1))
    return 0;
  int kx = load(a0, &x), ky = load(a1, &y);
  if (ky == INFINITE) {
    put_invalid(b, a0);
    return 0;
  }
  if (identity_special(b, a0, kx))
    return 0;
  if (!ky) {
    int n = y.e < BIAS        ? 0
            : y.e > BIAS + 15 ? HUGE_EXPONENT
                              : (int)(high(y.m) >> (31 - (y.e - BIAS)));
    x.e += y.s ? -n : n;
  }
  finish(b, a0, &x);
  return 0;
}

ENTRY(ExtGetExp) {
  num x;
  int kind = load(a0, &x);
  if (kind == INFINITE) {
    put_invalid(b, a0);
    return 0;
  }
  if (identity_special(b, a0, kind))
    return 0;
  int e = x.e - BIAS;
  if (!e) {
    put_zero(b, a0, 0, 0);
    return 0;
  }
  x.s = e < 0 ? SIGN : 0;
  x.m = join(e < 0 ? -e : e, 0);
  x.e = BIAS + 31;
  normalize(&x);
  finish(b, a0, &x);
  return 0;
}

ENTRY(ExtGetMan) {
  num x;
  int kind = load(a0, &x);
  if (kind == INFINITE) {
    put_invalid(b, a0);
    return 0;
  }
  if (identity_special(b, a0, kind))
    return 0;
  x.e = BIAS;
  finish(b, a0, &x);
  return 0;
}

// ---- integers ----

// Round the magnitude of a value below 2^64 to an integer.
COLD u64 integer(const num *x, u32 mode, u32 *inexact) {
  u64 m = x->m;
  u32 g = x->g;
  shift_right(&m, &g, BIAS + 63 - x->e);
  *inexact = g ? INEX2 : 0;
  return m + round_up(mode, x->s, m & 1, g);
}

RARE void round_integral(base *b, ext *r, u32 mode) {
  num x;
  u32 inexact;
  int kind = load(r, &x);
  if (identity_special(b, r, kind))
    return;
  if (x.e >= BIAS + 63) {
    finish(b, r, &x);
    return;
  }
  x.m = integer(&x, mode, &inexact);
  if (!x.m) {
    put_zero(b, r, x.s, inexact);
    return;
  }
  x.e = BIAS + 63;
  normalize(&x);
  store_format(b, r, &x, current(b), inexact);
}

ENTRY(ExtRound) {
  round_integral(b, a0, b->fpcr & MODE);
  return 0;
}

ENTRY(ExtRoundToZero) {
  round_integral(b, a0, TO_ZERO);
  return 0;
}

ENTRY(ExtFloor) {
  round_integral(b, a0, DOWN);
  return 0;
}

ENTRY(ExtCeil) {
  round_integral(b, a0, UP);
  return 0;
}

// Truncate to a signed integer of the given width, saturating.
#ifdef ROUND_INTEGERS
#define INTEGER_MODE (b->fpcr & MODE)
#else
#define INTEGER_MODE TO_ZERO
#endif

COLD int to_integer(base *b, ext *p, u32 width, u32 range) {
  num x;
  u32 bits = 0, limit = SIGN >> (32 - width), value;
  int kind = load(p, &x);
  if (kind == NOT_A_NUMBER) {
    exceptions(b, OPERR | signaling(p));
    p->hi |= 0x40000000;
    return (int)p->hi >> (32 - width);
  }
  if (kind == ZERO) {
    exceptions(b, 0);
    return 0;
  }
  if (kind == INFINITE || x.e > BIAS + 31) {
    bits = kind ? OPERR : range;
    value = x.s ? limit : limit - 1;
  } else {
    u64 whole = integer(&x, INTEGER_MODE, &bits);
    value = whole;
    if (whole > limit - !x.s) {
      bits = range;
      value = limit - !x.s;
    }
  }
  exceptions(b, bits);
  return x.s ? -value : value;
}

ENTRY(ExtToInt) {
  ext x = *a0;
  ExtTst(0, 0, &x, 0, b);
  return to_integer(b, a0, 32, OVFL);
}

COLD void from_integer(base *b, ext *r, int value) {
  num x = {value & SIGN, BIAS + 31, join(value < 0 ? -value : value, 0), 0};
  if (!value) {
    put_zero(b, r, 0, 0);
    return;
  }
  normalize(&x);
  finish(b, r, &x);
}

ENTRY(IntToExt) {
  from_integer(b, a0, d0);
  return 0;
}

COLD void remainder(base *b, ext *a0, const ext *a1, int nearest) {
  num x, y;
  if (propagate(b, a0, a1))
    return;
  int kx = load(a0, &x), ky = load(a1, &y);
  u32 q = 0, sign = (x.s ^ y.s) >> 8;
  if (kx == INFINITE || ky == ZERO) {
    put_invalid(b, a0);
    return;
  }
  b->fpsr = (b->fpsr & ~0xff0000) | sign;
  if (kx == ZERO) {
    put_zero(b, a0, x.s, 0);
    return;
  }
  int n = x.e - y.e;
  if (ky == INFINITE || n < -1 || (n < 0 && !nearest)) {
    finish(b, a0, &x);
    return;
  }
  if (n < 0) {
    // |x| < |y|, so the nearest multiple is zero or one.
    if (x.m > y.m) {
      add(&x, &x, &(num){x.s ^ SIGN, y.e, y.m, 0});
      q = 1;
    }
    b->fpsr |= q << 16;
    finish(b, a0, &x);
    return;
  }
  u64 rem = x.m;
  if (rem >= y.m) {
    rem -= y.m;
    q = 1;
  }
  if (n && rem) {
    u32 k = n & 31;
    if (k) {
      u64 h = rem >> (32 - k);
      q = q << k | digit(&h, (u32)rem << k, &y.m);
      rem = h;
    }
    for (n -= k; n; n -= 32)
      q = digit(&rem, 0, &y.m);
  } else if (n) {
    q = n < 32 ? q << n : 0;
  }
  if (nearest && (rem > y.m - rem || (rem == y.m - rem && (q & 1)))) {
    rem = y.m - rem;
    x.s ^= SIGN;
    q++;
  }
  b->fpsr |= (q & 0x7f) << 16;
  if (!rem) {
    put_zero(b, a0, x.s, 0);
    return;
  }
  x.m = rem;
  x.e = y.e;
  normalize(&x);
  finish(b, a0, &x);
}

ENTRY(ExtMod) {
  remainder(b, a0, a1, 0);
  return 0;
}

ENTRY(ExtRem) {
  remainder(b, a0, a1, 1);
  return 0;
}

// ---- binary formats ----

COLD int to_single(base *b, ext *p, u32 *out) {
  num x;
  int kind = load(p, &x);
  u32 bits = 0, value = 0;
  if (kind == NOT_A_NUMBER) {
    value = (p->hi >> 8 & 0x7fffff) | 0x7f800000;
    if (!(value & 0x7fffff))
      value = 0x7fffffff;
  } else if (kind == INFINITE) {
    value = 0x7f800000;
  } else if (!kind) {
    u32 e = 0;
    if (x.e < 0x3f81) {
      bits = UNFL;
      shift_right(&x.m, &x.g, 0x3f81 - x.e);
    } else {
      e = x.e - 0x3f81;
    }
    shift_right(&x.m, &x.g, 40);
    if (x.g)
      bits |= INEX2;
    value = x.m + round_up(b->fpcr & MODE, x.s, x.m & 1, x.g) + (e << 23);
    if (e > 0xfd || value >= 0x7f800000) {
      u32 mode = b->fpcr & MODE;
      bits |= OVFL;
      value = 0x7f800000;
      if (mode != NEAREST && mode != (x.s ? DOWN : UP))
        value--;
    }
  }
  *out = value | x.s;
  exceptions(b, bits);
  return *out;
}

COLD int to_double(base *b, ext *p, u32 *out) {
  num x;
  int kind = load(p, &x);
  u32 bits = 0;
  u64 value = 0;
  if (kind == NOT_A_NUMBER) {
    value = (x.m << 1 >> 12) | 0x7ff0000000000000ull;
    if (!(value << 12))
      value = ~0ull >> 1;
  } else if (kind == INFINITE) {
    value = 0x7ff0000000000000ull;
  } else if (!kind) {
    u32 e = 0;
    if (x.e < 0x3c01) {
      bits = UNFL;
      shift_right(&x.m, &x.g, 0x3c01 - x.e);
    } else {
      e = x.e - 0x3c01;
    }
    shift_right(&x.m, &x.g, 11);
    if (x.g)
      bits |= INEX2;
    value = x.m + round_up(b->fpcr & MODE, x.s, x.m & 1, x.g);
    value += join(e << 20, 0);
    if (e > 0x7fd || high(value) >= 0x7ff00000) {
      u32 mode = b->fpcr & MODE;
      bits |= OVFL;
      value = 0x7ff0000000000000ull;
      if (mode != NEAREST && mode != (x.s ? DOWN : UP))
        value--;
    }
  }
  out[0] = high(value) | x.s;
  out[1] = value;
  exceptions(b, bits);
  return out[0];
}

COLD void from_ieee(base *b, ext *r, u32 s, u32 e, u32 top, u64 m) {
  if (e == top) {
    put(r, s >> 16 | SPECIAL, m);
    if (m)
      propagate(b, r, r);
    else
      status(b, CC_I | s >> 4);
    return;
  }
  num x = {s, e + BIAS - (top >> 1), m, 0};
  if (e)
    x.m |= TOP;
  else
    x.e++;
  if (!x.m) {
    put_zero(b, r, s, 0);
    return;
  }
  normalize(&x);
  finish(b, r, &x);
}

COLD void from_single(base *b, ext *r, const u32 *p) {
  u32 v = *p, e = v >> 23 & 0xff;
  if (e - 1 < 0xfe && !(b->fpcr & PRECISION)) {
    put(r, (v >> 16 & 0x8000) | (e + BIAS - 0x7f), join(v << 8 | SIGN, 0));
    b->fpsr = (b->fpsr & 0x00ff00f8) | (v & SIGN) >> 4;
    return;
  }
  from_ieee(b, r, v & SIGN, e, 0xff, join(v << 9 >> 1, 0));
}

COLD void from_double(base *b, ext *r, const u32 *p) {
  u32 v = p[0], low = p[1], e = v >> 20 & 0x7ff;
  u64 m = join(v << 12 >> 1 | low >> 21, low << 11);
  if (e - 1 < 0x7fe && !(b->fpcr & PRECISION)) {
    put(r, (v >> 16 & 0x8000) | (e + BIAS - 0x3ff), m | TOP);
    b->fpsr = (b->fpsr & 0x00ff00f8) | (v & SIGN) >> 4;
    return;
  }
  from_ieee(b, r, v & SIGN, e, 0x7ff, m);
}

ENTRY(ExtToSingle) { return to_single(b, a0, (u32 *)a1); }

ENTRY(ExtToDouble) { return to_double(b, a0, (u32 *)a1); }

ENTRY(SingleToExt) {
  from_single(b, a1, (const u32 *)a0);
  return 0;
}

ENTRY(DoubleToExt) {
  from_double(b, a1, (const u32 *)a0);
  return 0;
}

// ---- constants and powers of ten ----

ENTRY(ExtMoveCR) {
  num x;
  u32 i = d0 & 0x7f;
  if (i >= 0x33 && i <= 0x3f)
    x = POWER10[i - 0x33];
  else if (!i)
    x = ROM[0];
  else if (i >= 0x0b && i <= 0x0e)
    x = ROM[i - 0x0a];
  else if (i == 0x30 || i == 0x31)
    x = ROM[i - 0x2b];
  else if (i == 0x32)
    x = ONE;
  else {
    if (i == 0x0f) {
      put_zero(b, a0, 0, 0);
    } else {
      put(a0, SPECIAL, ~0ull);
      status(b, CC_NAN);
    }
    return 0;
  }
  finish(b, a0, &x);
  return 0;
}

COLD void power_of_ten(num *r, int n) {
  num p = ONE;
  u32 k = n < 0 ? -n : n;
  for (const num *t = POWER10; k; k >>= 1, t++)
    if (k & 1)
      multiply(&p, &p, t);
  if (n < 0)
    divide(&p, &ONE, &p);
  *r = p;
}

// ---- transcendental kernels ----

// Evaluate t * (c1 +- t * (c2 +- ...)) for a fraction t.
COLD u64 evaluate(u64 t, const u32 *low, u32 lows, const u64 *big, u32 bigs,
                  int alternate) {
  u32 h = *low++, th = high(t);
  while (--lows) {
    u32 p = high(mul(th, h));
    h = alternate ? *low++ - p : *low++ + p;
  }
  u64 sum = (u64)h << 1;
  do {
    u64 p = mulhi(t, sum);
    sum = alternate ? *big++ - p : *big++ + p;
  } while (--bigs);
  return mulhi(t, sum);
}

#define SERIES(t, name, alternate)                                             \
  evaluate(t, name##_low, sizeof name##_low / 4, name##_high,                  \
           sizeof name##_high / 8, alternate)

// x *= 1 +- p * 2^-(64 + k), 0 < k < 32.
COLD void adjust(num *x, u64 p, u32 k, int subtract) {
  u64 t = mulhi(x->m, p);
  u32 g = (u32)t << (32 - k), old = x->g;
  t >>= k;
  if (subtract) {
    x->g = old - g;
    x->m -= t + (old < g);
    if (!(high(x->m) & SIGN))
      normalize(x);
    return;
  }
  x->g = old + g;
  u64 m = x->m + t + (x->g < g);
  if (m < x->m) {
    x->g = x->g >> 1 | (u32)m << 31;
    m = m >> 1 | TOP;
    x->e++;
  }
  x->m = m;
}

// Fixed-point fraction of a value below one, scaled by 2^scale.
COLD u64 scaled(const num *x, int scale) {
  u64 m = x->m;
  u32 g = x->g, d = BIAS - 1 - scale - x->e;
  if (d >= 64)
    return 0;
  shift_right(&m, &g, d);
  return m;
}

COLD void from_fraction(num *r, const u32 *f) {
  r->s = 0;
  r->e = BIAS - 1;
  r->m = join(f[0], f[1]);
  r->g = f[2];
}

// r = 2^n * 2^f for y = n + f. A sticky fraction keeps tiny values inexact.
COLD void exp2_kernel(num *r, const num *y) {
  u64 f = y->m;
  u32 g = y->g;
  int n = 0, e = y->e - BIAS;
  if (e > 16) {
    *r = ONE;
    r->e = y->s ? -HUGE_EXPONENT : HUGE_EXPONENT;
    return;
  }
  if (e >= 0) {
    n = high(f) >> (31 - e);
    shift_left(&f, &g, e + 1);
  } else {
    shift_right(&f, &g, -1 - e);
  }
  if (y->s) {
    n = -n;
    if (f | g) {
      n--;
      f = -f - (g != 0);
      g = -g;
    }
  }
  u32 i = high(f) >> 25;
  f = f << 7 | g >> 25;
  from_fraction(r, EXP2[i]);
  r->e = BIAS + n;
  if (f) {
    f = mulhi(f, LN2.m);
    adjust(r, f + mulhi(f, SERIES(f, EXP, 0)), 7, 0);
  }
}

COLD void exp_kernel(num *r, const num *x) {
  num y;
  multiply(&y, x, &LOG2E);
  exp2_kernel(r, &y);
}

// r = exp(x) - 1, accurate for small x.
COLD void expm1_kernel(num *r, const num *x) {
  if (x->e < BIAS - 5) {
    u64 p = SERIES(scaled(x, 5), EXPM1, x->s != 0);
    *r = *x;
    adjust(r, p, 5, x->s != 0);
    return;
  }
  exp_kernel(r, x);
  add(r, r, &(num){SIGN, BIAS, TOP, 0});
}

// r = log(1 + x) for |x| < 2^-7.
COLD void log1p_kernel(num *r, const num *x) {
  u64 p = SERIES(scaled(x, 7), LOG1P, !x->s);
  *r = *x;
  adjust(r, p, 7, !x->s);
}

// r = log(x) for x > 0, exact zero for one.
COLD void log_kernel(num *r, const num *x) {
  int n = x->e - BIAS;
  u32 m1 = high(x->m), m0 = x->m, g = x->g, i = m1 >> 24 & 127;
  num t;
  if (n == -1 && i == 127) {
    t.s = SIGN;
    t.e = BIAS - 1;
    t.m = -x->m - (g != 0);
    t.g = -g;
    normalize(&t);
    log1p_kernel(r, &t);
    return;
  }
  u32 c = INVERSE[i];
  u32 p0 = mulw(m0, c), p1 = mulw(m0 >> 16, c), p2 = mulw(m1, c);
  u32 p3 = mulw(m1 >> 16, c);
  // m * c = 1 + t in units of 2^-78, keeping t scaled by 2^7.
  u64 low = (u64)p1 + (p0 >> 16) + ((u64)p2 << 16);
  u64 top = (u64)p3 + (low >> 32);
  t.s = 0;
  t.e = BIAS - 8;
  u64 extra = ((u64)mulw(g >> 16, c) << 9) + (p0 << 25);
  t.m = (top << 41 | (u64)(u32)low << 9 | (p0 & 0xffff) >> 7) + high(extra);
  t.g = extra;
  if (is_zero(&t)) {
    r->s = 0;
    r->e = 0;
    r->m = 0;
    r->g = 0;
  } else {
    normalize(&t);
    log1p_kernel(r, &t);
  }
  if (!i && !n)
    return;
  // Sum n * log(2) - log(c) + log1p(t) with 96 fractional bits.
  u64 f = r->m;
  u32 fg = r->g, negative = n < 0, k = negative ? -n : n;
  shift_right(&f, &fg, BIAS - 1 - r->e);
  const u32 *table = LOG[i];
  u64 sum = (u64)fg + table[2];
  u32 s0 = sum;
  sum = high(sum) + (u64)(u32)f + table[1];
  u32 s1 = sum;
  sum = (u64)high(sum) + high(f) + table[0];
  u32 s2 = sum, s3 = high(sum);
  u64 q = mul(LN2_FRACTION[2], k);
  u32 q0 = q;
  q = mul(LN2_FRACTION[1], k) + high(q);
  u32 q1 = q;
  q = mul(LN2_FRACTION[0], k) + high(q);
  u64 a = join(s3, s2), c1 = join(s1, s0), d = join(q1, q0);
  if (negative) {
    a = q - a - (d < c1);
    c1 = d - c1;
  } else {
    c1 += d;
    a += q + (c1 < d);
  }
  r->s = negative ? SIGN : 0;
  r->e = BIAS + 31;
  while (a && !high(a)) {
    a = a << 32 | high(c1);
    c1 <<= 32;
    r->e -= 32;
  }
  r->m = a;
  r->g = high(c1);
  u32 z = zeros(high(a));
  if (z) {
    r->m = a << z | high(c1) >> (32 - z);
    r->g = c1 >> (32 - z);
    r->e -= z;
  }
}

COLD void quarter_turns(const num *x, num *z, u32 *turns) {
  // Payne and Hanek, 1983: multiply by the relevant bits of 2 / pi.
  int e = x->e - BIAS, first = e >= 65 ? (e - 65) >> 5 : 0;
  int count = e < 32 ? 5 : 7;
  u32 p[10], m1 = high(x->m), m0 = x->m;
  u32 *out = p + count + 2;
  u64 carry = 0;
  p[0] = 0;
  for (int i = count - 1; i >= 0; i--) {
    u32 w = TWO_OVER_PI[first + i];
    u64 low = mul(w, m0), top = mul(w, m1);
    u64 sum = (u64)(u32)carry + (u32)low;
    *out-- = sum;
    carry = top + high(low) + high(carry) + high(sum);
  }
  *out-- = carry;
  *out = high(carry);
  int total = 32 * (count + 3), point = 32 * (first + count) + 63 - e;
  int offset = total - point - 32;
  u32 *w = p + (offset >> 5), sh = offset & 31, f[7];
  int available = count + 3 - (offset >> 5);
  for (int i = 0; i < 7; i++) {
    u32 a = i < available ? w[i] : 0, c = i + 1 < available ? w[i + 1] : 0;
    f[i] = sh ? a << sh | c >> (32 - sh) : a;
  }
  u32 q = f[0] & 3, *t = f + 1;
  z->s = 0;
  if ((int)*t < 0) {
    q++;
    z->s = SIGN;
    for (int i = 1; i < 7; i++)
      f[i] = ~f[i];
  }
  z->e = BIAS - 1;
  while (!*t && t < f + 4) {
    t++;
    z->e -= 32;
  }
  z->m = join(t[0], t[1]);
  z->g = t[2] | 1;
  normalize(z);
  multiply(z, z, &HALFPI);
  *turns = q;
}

COLD void sine_kernel(num *r, const num *z, u64 square) {
  *r = *z;
  adjust(r, SERIES(square, SIN_NEAR, 1), 6, 1);
}

// Sine or cosine of 0 <= z <= pi / 4.
COLD void circular(num *r, const num *z, int cosine) {
  if (!cosine && z->e < BIAS - 3) {
    u64 t = scaled(z, 3);
    sine_kernel(r, z, mulhi(t, t));
    return;
  }
  u64 f = z->m;
  u32 g = z->g;
  shift_right(&f, &g, BIAS - 1 - z->e);
  u32 i = high(f) >> 26;
  f = f << 6 | g >> 26;
  u64 square = mulhi(f, f);
  u64 sine = f - mulhi(f, SERIES(square, SIN, 1));
  u64 versine = SERIES(square, COS, 1);
  num s, c;
  from_fraction(&s, SINE[i]);
  from_fraction(&c, COSINE[i]);
  num *main = cosine ? &c : &s, *other = cosine ? &s : &c;
  u64 linear = mulhi(other->m, sine), curved = mulhi(main->m, versine);
  *r = *main;
  u32 lg = (u32)linear << 26, cg = (u32)curved << 20;
  linear >>= 6;
  curved >>= 12;
  if (cosine) {
    u32 old = r->g;
    r->g -= lg;
    r->m -= linear + (old < lg);
  } else {
    r->g += lg;
    r->m += linear + (r->g < lg);
  }
  u32 old = r->g;
  r->g -= cg;
  r->m -= curved + (old < cg);
  normalize(r);
}

// r = sin(x) or cos(x) for finite non-zero x.
COLD void reduce(const num *x, num *z, u32 *turns) {
  if (x->e < BIAS - 1 || (x->e == BIAS - 1 && x->m < HALFPI.m)) {
    *z = *x;
    z->s = 0;
    *turns = 0;
  } else {
    quarter_turns(x, z, turns);
  }
}

COLD void sine_cosine(const num *x, num *s, num *c) {
  num z;
  u32 turns;
  reduce(x, &z, &turns);
  u32 flip = x->s ^ z.s;
  if (s) {
    circular(s, &z, turns & 1);
    s->s = (turns & 1 ? x->s : flip) ^ (turns & 2 ? SIGN : 0);
  }
  if (c) {
    circular(c, &z, !(turns & 1));
    c->s = (turns & 1 ? z.s ^ SIGN : 0) ^ (turns & 2 ? SIGN : 0);
  }
}

COLD void times_64th(u64 *m, u32 *g, u32 i) {
  u64 low = mul(*g, i), mid = mul(*m, i) + high(low);
  u64 top = mul(high(*m), i) + high(mid);
  *m = top << 26 | (u32)mid >> 6;
  *g = (u32)mid << 26 | (u32)low >> 6;
}

// Angle of the positive vector (x, y) in [0, pi / 2].
COLD void arctangent(num *r, const num *y, const num *x) {
  int swapped = y->e > x->e || (y->e == x->e && y->m > x->m);
  if (swapped) {
    const num *t = x;
    x = y;
    y = t;
  }
  num n = *y, d = *x;
  n.s = d.s = 0;
  u32 i = 0, shift = x->e - y->e;
  if (shift < 7) {
    i = (high(y->m) >> shift >> 8) / ((high(x->m) >> 14) + 1);
    if (i) {
      u64 cx = x->m, cy = y->m;
      u32 cxg = x->g, cyg = y->g;
      shift_right(&cy, &cyg, shift);
      n.e = x->e;
      n.m = cy;
      n.g = cyg;
      times_64th(&cx, &cxg, i);
      times_64th(&cy, &cyg, i);
      n.m -= cx + (n.g < cxg);
      n.g -= cxg;
      cyg += d.g;
      u64 m = d.m + cy + (cyg < d.g);
      if (m < d.m) {
        cyg = cyg >> 1 | (u32)m << 31;
        m = m >> 1 | TOP;
        d.e++;
      }
      d.m = m;
      d.g = cyg;
      normalize(&n);
    }
  }
  if (is_zero(&n)) {
    from_fraction(r, ARCTAN[i]);
    normalize(r);
  } else {
    divide(r, &n, &d);
    if (r->e >= BIAS - 40) {
      u64 t = scaled(r, 5);
      t = mulhi(t, t);
      adjust(r, SERIES(t, ATAN, 1), 10, 1);
    }
    if (i) {
      num a;
      from_fraction(&a, ARCTAN[i]);
      normalize(&a);
      add(r, r, &a);
    }
  }
  if (swapped) {
    r->s = SIGN;
    add(r, &HALFPI, r);
  }
}

// ---- transcendental functions ----

COLD int single_argument(base *b, ext *a0, num *x, int *kind) {
  *kind = load(a0, x);
  return *kind == NOT_A_NUMBER && propagate(b, a0, a0);
}

// Common epilogue of exp-like functions of zero and infinity.
COLD int exponential_special(base *b, ext *a0, const num *x, int kind) {
  if (!kind)
    return 0;
  if (kind == ZERO)
    finish(b, a0, &(num){0, BIAS, TOP, 0});
  else if (x->s)
    put_zero(b, a0, 0, 0);
  else
    put_infinity(b, a0, 0, 0);
  return 1;
}

ENTRY(ExtExp) {
  num x, r;
  int kind;
  if (single_argument(b, a0, &x, &kind) || exponential_special(b, a0, &x, kind))
    return 0;
  exp_kernel(&r, &x);
  finish_inexact(b, a0, &r);
  return 0;
}

COLD int is_integer(const num *x) {
  if (x->e < BIAS)
    return 0;
  return x->e >= BIAS + 63 || !(x->m << (x->e - BIAS + 1));
}

ENTRY(ExtTwoToX) {
  num x, r;
  int kind;
  if (single_argument(b, a0, &x, &kind) || exponential_special(b, a0, &x, kind))
    return 0;
  exp2_kernel(&r, &x);
  if (is_integer(&x))
    finish(b, a0, &r);
  else
    finish_inexact(b, a0, &r);
  return 0;
}

ENTRY(ExtTenToX) {
  num x, r;
  int kind;
  if (single_argument(b, a0, &x, &kind) || exponential_special(b, a0, &x, kind))
    return 0;
  if (is_integer(&x) && x.e < BIAS + 13) {
    int n = high(x.m) >> (31 - (x.e - BIAS));
    power_of_ten(&r, x.s ? -n : n);
    finish(b, a0, &r);
    return 0;
  }
  multiply(&r, &x, &LOG2TEN);
  exp2_kernel(&r, &r);
  finish_inexact(b, a0, &r);
  return 0;
}

ENTRY(ExtExpM1) {
  num x, r;
  int kind;
  if (single_argument(b, a0, &x, &kind))
    return 0;
  if (kind == INFINITE && x.s) {
    put(a0, 0x8000 | BIAS, TOP);
    status(b, CC_N);
    return 0;
  }
  if (identity_special(b, a0, kind))
    return 0;
  expm1_kernel(&r, &x);
  finish_inexact(b, a0, &r);
  return 0;
}

enum { HYPERBOLIC_SINE, HYPERBOLIC_COSINE };

COLD void hyperbolic(num *r, const num *x, int cosine) {
  if (!cosine && x->e < BIAS - 2) {
    u64 t = scaled(x, 2);
    *r = *x;
    adjust(r, SERIES(mulhi(t, t), SINH, 0), 4, 0);
    return;
  }
  num e, inverse, a = *x;
  a.s = 0;
  exp_kernel(&e, &a);
  if (e.e < BIAS + 60) {
    divide(&inverse, &ONE, &e);
    inverse.s = cosine ? 0 : SIGN;
    add(&e, &e, &inverse);
  }
  e.e--;
  e.s = cosine ? 0 : x->s;
  *r = e;
}

ENTRY(ExtSinh) {
  num x, r;
  int kind;
  if (single_argument(b, a0, &x, &kind) || identity_special(b, a0, kind))
    return 0;
  hyperbolic(&r, &x, HYPERBOLIC_SINE);
  finish_inexact(b, a0, &r);
  return 0;
}

ENTRY(ExtCosh) {
  num x, r;
  int kind;
  if (single_argument(b, a0, &x, &kind))
    return 0;
  x.s = 0;
  if (exponential_special(b, a0, &x, kind))
    return 0;
  hyperbolic(&r, &x, HYPERBOLIC_COSINE);
  finish_inexact(b, a0, &r);
  return 0;
}

ENTRY(ExtTanh) {
  num x, r, t;
  int kind;
  if (single_argument(b, a0, &x, &kind))
    return 0;
  if (kind == INFINITE) {
    put(a0, x.s >> 16 | BIAS, TOP);
    status(b, x.s >> 4);
    return 0;
  }
  if (identity_special(b, a0, kind))
    return 0;
  u32 s = x.s;
  if (x.e >= BIAS + 6) {
    r = (num){s, BIAS - 1, ~0ull, ~0u};
  } else {
    x.s = 0;
    x.e++;
    expm1_kernel(&t, &x);
    add(&x, &t, &TWO);
    divide(&r, &t, &x);
    r.s = s;
  }
  finish_inexact(b, a0, &r);
  return 0;
}

// Shared argument checks of the logarithms.
COLD int logarithm_special(base *b, ext *a0, num *x) {
  int kind;
  if (single_argument(b, a0, x, &kind))
    return 1;
  if (kind == ZERO)
    put_infinity(b, a0, SIGN, DZ);
  else if (x->s)
    put_invalid(b, a0);
  else if (kind)
    put_infinity(b, a0, 0, 0);
  else if (x->e == BIAS && x->m == TOP)
    put_zero(b, a0, 0, 0);
  else
    return 0;
  return 1;
}

ENTRY(ExtLog) {
  num x, r;
  if (logarithm_special(b, a0, &x))
    return 0;
  log_kernel(&r, &x);
  finish_inexact(b, a0, &r);
  return 0;
}

ENTRY(ExtLog2) {
  num x, r;
  if (logarithm_special(b, a0, &x))
    return 0;
  if (x.m == TOP) {
    from_integer(b, a0, x.e - BIAS);
    return 0;
  }
  log_kernel(&r, &x);
  multiply(&r, &r, &LOG2E);
  finish_inexact(b, a0, &r);
  return 0;
}

ENTRY(ExtLog10) {
  num x, r;
  if (logarithm_special(b, a0, &x))
    return 0;
  log_kernel(&r, &x);
  multiply(&r, &r, &LOG10E);
  finish_inexact(b, a0, &r);
  return 0;
}

// r = log(1 + x) for x > -1.
COLD void log1p_general(num *r, const num *x) {
  if (x->e < BIAS - 7) {
    log1p_kernel(r, x);
    return;
  }
  num y;
  add(&y, x, &ONE);
  log_kernel(r, &y);
}

ENTRY(ExtLogXP1) {
  num x, r;
  int kind;
  if (single_argument(b, a0, &x, &kind))
    return 0;
  if (x.s && x.e >= BIAS) {
    if (x.e == BIAS && x.m == TOP)
      put_infinity(b, a0, SIGN, DZ);
    else
      put_invalid(b, a0);
    return 0;
  }
  if (identity_special(b, a0, kind))
    return 0;
  log1p_general(&r, &x);
  finish_inexact(b, a0, &r);
  return 0;
}

ENTRY(ExtAtanh) {
  num x, r, t;
  int kind;
  if (single_argument(b, a0, &x, &kind))
    return 0;
  if (x.e >= BIAS) {
    if (x.e == BIAS && x.m == TOP)
      put_infinity(b, a0, x.s, DZ);
    else
      put_invalid(b, a0);
    return 0;
  }
  if (identity_special(b, a0, kind))
    return 0;
  u32 s = x.s;
  // atanh(x) = log1p(2 * x / (1 - x)) / 2 for positive x
  x.s = SIGN;
  add(&t, &ONE, &x);
  x.s = 0;
  x.e++;
  divide(&t, &x, &t);
  log1p_general(&r, &t);
  r.e--;
  r.s = s;
  finish_inexact(b, a0, &r);
  return 0;
}

COLD int circular_special(base *b, ext *a0, num *x, int *kind) {
  if (single_argument(b, a0, x, kind))
    return 1;
  if (*kind != INFINITE)
    return 0;
  put_invalid(b, a0);
  return 1;
}

ENTRY(ExtSin) {
  num x, r;
  int kind;
  if (circular_special(b, a0, &x, &kind) || identity_special(b, a0, kind))
    return 0;
  sine_cosine(&x, &r, 0);
  finish_inexact(b, a0, &r);
  return 0;
}

ENTRY(ExtCos) {
  num x, r;
  int kind;
  if (circular_special(b, a0, &x, &kind))
    return 0;
  if (kind == ZERO) {
    finish(b, a0, &(num){0, BIAS, TOP, 0});
    return 0;
  }
  sine_cosine(&x, 0, &r);
  finish_inexact(b, a0, &r);
  return 0;
}

ENTRY(ExtSinCos) {
  num x, s, c;
  int kind;
  if (circular_special(b, a0, &x, &kind)) {
    *a1 = *a0;
    return 0;
  }
  if (kind == ZERO) {
    put(a1, BIAS, TOP);
    copy(b, a0, SIGN, 0);
    return 0;
  }
  sine_cosine(&x, &s, &c);
  finish_inexact(b, a1, &c);
  finish_inexact(b, a0, &s);
  return 0;
}

ENTRY(ExtTan) {
  num x, s, c;
  int kind;
  if (circular_special(b, a0, &x, &kind) || identity_special(b, a0, kind))
    return 0;
  sine_cosine(&x, &s, &c);
  divide(&s, &s, &c);
  finish_inexact(b, a0, &s);
  return 0;
}

// Store angle, reflected to pi - angle for vectors pointing left.
COLD void store_angle(base *b, ext *a0, num *r, u32 s, u32 left) {
  if (left) {
    r->s = SIGN;
    add(r, &PI, r);
  }
  r->s = s;
  finish_inexact(b, a0, r);
}

ENTRY(ExtAtan) {
  num x, r;
  int kind;
  if (single_argument(b, a0, &x, &kind))
    return 0;
  u32 s = x.s;
  if (kind == INFINITE) {
    r = HALFPI;
  } else {
    if (identity_special(b, a0, kind))
      return 0;
    x.s = 0;
    arctangent(&r, &x, &ONE);
  }
  store_angle(b, a0, &r, s, 0);
  return 0;
}

ENTRY(ExtAtan2) {
  num y, x, r;
  if (propagate(b, a0, a1))
    return 0;
  int ky = load(a0, &y), kx = load(a1, &x);
  u32 s = y.s, left = x.s;
  y.s = x.s = 0;
  if (ky == INFINITE && kx == INFINITE) {
    arctangent(&r, &ONE, &ONE);
  } else if (ky == ZERO || kx == INFINITE) {
    if (!left) {
      put_zero(b, a0, s, 0);
      return 0;
    }
    r = PI;
    left = 0;
  } else if (kx == ZERO || ky == INFINITE) {
    r = HALFPI;
    left = 0;
  } else {
    arctangent(&r, &y, &x);
  }
  store_angle(b, a0, &r, s, left);
  return 0;
}

// c = sqrt(1 - x * x) for 0 < x < 1.
COLD void cofunction(num *c, const num *x) {
  num u, v = *x;
  v.s = 0;
  add(&u, &ONE, &v);
  v.s = SIGN;
  add(&v, &ONE, &v);
  multiply(&u, &u, &v);
  square_root(c, &u);
}

COLD int inverse_special(base *b, ext *a0, num *x, int *kind) {
  if (single_argument(b, a0, x, kind))
    return 1;
  if (x->e < BIAS || (x->e == BIAS && x->m == TOP))
    return 0;
  put_invalid(b, a0);
  return 1;
}

ENTRY(ExtAsin) {
  num x, c, r;
  int kind;
  if (inverse_special(b, a0, &x, &kind) || identity_special(b, a0, kind))
    return 0;
  u32 s = x.s;
  x.s = 0;
  if (x.e == BIAS) {
    r = HALFPI;
  } else {
    cofunction(&c, &x);
    arctangent(&r, &x, &c);
  }
  store_angle(b, a0, &r, s, 0);
  return 0;
}

ENTRY(ExtAcos) {
  num x, c, r;
  int kind;
  if (inverse_special(b, a0, &x, &kind))
    return 0;
  u32 left = x.s;
  x.s = 0;
  if (kind == ZERO) {
    r = HALFPI;
    left = 0;
  } else if (x.e == BIAS) {
    if (!left) {
      put_zero(b, a0, 0, 0);
      return 0;
    }
    r = PI;
    left = 0;
  } else {
    cofunction(&c, &x);
    arctangent(&r, &c, &x);
  }
  store_angle(b, a0, &r, 0, left);
  return 0;
}

HOT int is_odd(const num *y) {
  if (y->e < BIAS || y->e > BIAS + 63)
    return 0;
  return y->m >> (BIAS + 63 - y->e) & 1;
}

COLD void integer_power(num *r, num x, u32 n) {
  num p = ONE;
  for (;; multiply(&x, &x, &x)) {
    if (n & 1)
      multiply(&p, &p, &x);
    if (!(n >>= 1))
      break;
  }
  *r = p;
}

// a0 = a0 ^ a1
ENTRY(ExtPow) {
  num x, y, r;
  int kx = load(a0, &x), ky = load(a1, &y);
  if (ky == ZERO || (!kx && !x.s && x.e == BIAS && x.m == TOP)) {
    put(a0, BIAS, TOP);
    status(b, 0);
    return 0;
  }
  if (propagate(b, a0, a1))
    return 0;
  int whole = !ky && is_integer(&y);
  u32 s = whole && is_odd(&y) ? x.s : 0;
  if (kx || ky) {
    int unit = !kx && x.e == BIAS && x.m == TOP;
    int large = kx == INFINITE || (!kx && x.e >= BIAS);
    if (unit) {
      put(a0, BIAS, TOP);
      status(b, 0);
    } else if (large == !y.s) {
      put_infinity(b, a0, s, kx == ZERO && !ky ? DZ : 0);
    } else {
      put_zero(b, a0, s, 0);
    }
    return 0;
  }
  if (x.s && !whole) {
    put_invalid(b, a0);
    return 0;
  }
  x.s = 0;
  if (whole && y.e < BIAS + 6) {
    integer_power(&r, x, high(y.m) >> (31 - (y.e - BIAS)));
    if (y.s)
      divide(&r, &ONE, &r);
  } else if (x.e == BIAS && x.m == TOP) {
    r = ONE;
  } else {
    if (x.m == TOP) {
      int n = x.e - BIAS;
      r = (num){n & SIGN, BIAS + 31, join(n < 0 ? -n : n, 0), 0};
      normalize(&r);
    } else {
      log_kernel(&r, &x);
      multiply(&r, &r, &LOG2E);
    }
    multiply(&r, &r, &y);
    exp2_kernel(&r, &r);
    if (!whole)
      r.g |= 1;
  }
  r.s = s;
  finish(b, a0, &r);
  return 0;
}

// ---- packed decimal ----

RARE u32 decimal4(u32 n) {
  u32 packed = 0;
  for (int i = 0; i < 16; i += 4) {
    u32 q = n / 10;
    packed |= (n - q * 10) << i;
    n = q;
  }
  return packed;
}

HOT u64 times_ten(u64 n) { return mul(n, 10) + join(high(n) * 10, 0); }

// 10^n as an integer, 0 <= n <= 17.
RARE u64 small_power(int n) {
  u64 p = 1;
  while (n--)
    p = times_ten(p);
  return p;
}

RARE int to_packed(base *b, const ext *p, u32 *out, int k) {
  num x, t;
  int kind = load(p, &x);
  u32 bits = 0;
  if (kind) {
    out[0] = x.s;
    out[1] = out[2] = 0;
    if (kind != ZERO) {
      out[0] |= 0x7fff0000;
      out[1] = kind == NOT_A_NUMBER ? p->hi : 0;
      out[2] = p->lo;
    }
    exceptions(b, 0);
    return out[0];
  }
  if (k > 17) {
    k = 17;
    bits = OPERR;
  }
  // A lower bound of the decimal exponent, at most one too small.
  u32 binary = (x.e + 65) << 16 | (high(x.m) >> 15 & 0xffff);
  int scale = (int)(high(mul(binary, LOG10_2)) - LOG10_2_OFFSET) >> 16;
  u64 n;
  u32 inexact;
  for (;; scale++) {
    int digits = k > 0 ? k : scale + 1 - k;
    if (digits > 17)
      digits = 17;
    if (digits < 1) {
      digits = 1;
      scale = k;
    }
    power_of_ten(&t, digits - 1 - scale);
    multiply(&t, &t, &x);
    n = integer(&t, b->fpcr & MODE, &inexact);
    if (n < small_power(digits)) {
      u64 t10 = small_power(17 - digits);
      n = mul(n, t10) + join((u32)n * high(t10) + high(n) * (u32)t10, 0);
      break;
    }
  }
  u32 part[4] = {n >> 48, n >> 32 & 0xffff, n >> 16 & 0xffff, n & 0xffff};
  u32 group[5];
  for (int i = 4; i >= 0; i--) {
    u32 rest = 0;
    for (int j = 0; j < 4; j++) {
      u32 v = rest << 16 | part[j];
      part[j] = v / 10000;
      rest = v - part[j] * 10000;
    }
    group[i] = decimal4(rest);
  }
  u32 e = decimal4(scale < 0 ? -scale : scale);
  out[0] = x.s | (scale < 0 ? 0x40000000 : 0) | (e & 0xfff) << 16 |
           (e & 0xf000) | group[0];
  out[1] = group[1] << 16 | group[2];
  out[2] = group[3] << 16 | group[4];
  exceptions(b, bits | inexact);
  return out[0];
}

RARE void from_packed(base *b, ext *r, const u32 *in) {
  u32 head = in[0], low = in[1], last = in[2], s = head & SIGN;
  if ((head & 0x7fff0000) == 0x7fff0000) {
    put(r, s >> 16 | SPECIAL, join(low, last));
    if (!is_nan(r))
      put_infinity(b, r, s, 0);
    else
      propagate(b, r, r);
    return;
  }
  u64 n = head & 0xf;
  for (int i = 0; i < 16; i++) {
    u32 d = (i < 8 ? low >> (28 - 4 * i) : last >> (60 - 4 * i)) & 0xf;
    n = times_ten(n) + d;
  }
  if (!n) {
    put_zero(b, r, s, 0);
    return;
  }
  int e = (head >> 24 & 0xf) * 100 + (head >> 20 & 0xf) * 10 +
          (head >> 16 & 0xf) + (head >> 12 & 0xf) * 1000;
  e = (head & 0x40000000 ? -e : e) - 16;
  num x = {s, BIAS + 63, n, 0}, t;
  normalize(&x);
  if (e > 5000 || e < -5000)
    e = e < 0 ? -5000 : 5000;
  power_of_ten(&t, e < 0 ? -e : e);
  if (e < 0)
    divide(&x, &x, &t);
  else
    multiply(&x, &x, &t);
  finish(b, r, &x);
}

__attribute__((cold)) ENTRY(ExtToPacked) {
  return to_packed(b, a0, (u32 *)a1, (short)d0);
}

__attribute__((cold)) ENTRY(PackedToExt) {
  u32 codes = b->fpsr & CC_ALL;
  from_packed(b, a1, (const u32 *)a0);
  b->fpsr = (b->fpsr & ~CC_ALL) | codes;
  return 0;
}

// ---- generic conversions, numbered like the fmove source specifier ----

ENTRY(ExtToGeneric) {
  ext x = *a0;
  u32 snan = 0;
  int value = 0;
  if (is_nan(&x)) {
    snan = signaling(&x);
    x.hi |= 0x40000000;
  }
  switch (d0 & 7) {
  case 0:
    value = *(int *)a1 = to_integer(b, &x, 32, OPERR);
    break;
  case 1:
    value = to_single(b, &x, (u32 *)a1);
    break;
  case 2:
    x.pad = 0;
    *a1 = x;
    exceptions(b, 0);
    break;
  case 4:
    value = *(short *)a1 = to_integer(b, &x, 16, OPERR);
    break;
  case 5:
    value = to_double(b, &x, (u32 *)a1);
    break;
  case 6:
    value = *(signed char *)a1 = to_integer(b, &x, 8, OPERR);
    break;
  default:
    value = to_packed(b, &x, (u32 *)a1, (short)d1);
  }
  if (snan)
    b->fpsr |= SNAN | 0x80;
  return value;
}

ENTRY(GenericToExt) {
  switch (d0 & 7) {
  case 0:
    from_integer(b, a1, *(int *)a0);
    break;
  case 1:
    from_single(b, a1, (const u32 *)a0);
    break;
  case 2:
    *a1 = *a0;
    copy(b, a1, SIGN, 0);
    break;
  case 4:
    from_integer(b, a1, *(short *)a0);
    break;
  case 5:
    from_double(b, a1, (const u32 *)a0);
    break;
  case 6:
    from_integer(b, a1, *(signed char *)a0);
    break;
  default:
    from_packed(b, a1, (const u32 *)a0);
  }
  return 0;
}
