"""Check the library against exact rational and multiprecision oracles."""

import itertools
import math
import os
import random
import struct
from fractions import Fraction
from pathlib import Path

import pytest
from mpmath import mp, mpf

from oracles import (
    DOWN,
    DZ,
    FLOATS,
    GENERATED_NAN,
    INEX2,
    INFINITE,
    INFINITY,
    MODES,
    NAN,
    NEAREST,
    NEGATIVE,
    OPERR,
    OVFL,
    SNAN,
    TO_ZERO,
    UNFL,
    UP,
    ZERO,
    accrue,
    arithmetic,
    exponent_of,
    finite_operands,
    narrow,
    pairs,
    rounded,
    to_integer,
)
from softieee import compare, harness, tables
from softieee.harness import Call, decode, encode, raw

BUILD = Path(os.environ.get("FPU060_BUILD", "build"))
QUIET, SIGNALING = raw(0x7FFF, 0xC123 << 48, 1), raw(0x7FFF, 0x2123 << 48)
ONE = encode(1)


@pytest.fixture(name="run", scope="module")
def fixture_run():
    """Replay calls, checking the invariants that hold for every one."""

    def run(calls):
        results = harness.replay(BUILD / "softieee.library", BUILD / "driver", calls)
        assert not [c for c, r in zip(calls, results) if r.clobbered]
        return results

    return run


def check(run, cases):
    """Compare (call, value, status) cases, reporting the first mismatches."""
    results = run([case[0] for case in cases])
    wrong = [
        (call, result.a0.hex(), hex(result.fpsr), value.hex(), hex(status))
        for (call, value, status), result in zip(cases, results)
        if (result.a0, result.fpsr) != (value, status)
    ]
    assert not wrong, (len(wrong), wrong[:5])


@pytest.mark.parametrize("name", ["Add", "Sub", "Mul", "Div", "SglMul", "SglDiv"])
def test_arithmetic_is_correctly_rounded(run, name):
    zeros = (raw(0, 0), raw(0, 0, 1), ONE, raw(0x7FFE, 1 << 63, 1), raw(5, 0, 1))
    cases = list(pairs(name, 3000))
    cases += [(*xy, m) for xy in itertools.product(zeros, zeros) for m in MODES]
    check(
        run,
        [
            (Call(name, x, y, fpcr=fpcr), *arithmetic(name, x, y, fpcr))
            for x, y, fpcr in cases
        ],
    )


def test_division_with_equal_leading_words(run):
    rng = random.Random(4)
    cases = []
    for _ in range(2000):
        y = rng.getrandbits(64) | 1 << 63
        x = max(y - rng.getrandbits(rng.randint(1, 48)), 1 << 63)
        x, y = raw(0x3FFF, x), raw(0x3FFF, y)
        cases.append((Call("Div", x, y), *arithmetic("Div", x, y, 0)))
    check(run, cases)


def test_square_root_is_correctly_rounded(run):
    cases = []
    for x, _, fpcr in pairs(1, 3000):
        value = decode(x)
        call = Call("Sqrt", x, fpcr=fpcr)
        if value < 0:
            cases.append((call, GENERATED_NAN, accrue(NAN | OPERR)))
            continue
        # A sticky digit below 2^-200 decides every rounding of the root.
        shift = 2 * (200 - exponent_of(value) // 2) if value else 0
        scaled = value * Fraction(2) ** shift
        root = Fraction(math.isqrt(math.floor(scaled)))
        exact = root * root == scaled
        root = (root if exact else root + Fraction(1, 2)) / Fraction(2) ** (shift // 2)
        cases.append((call, *rounded(root, fpcr, x[0] >> 7)))
    check(run, cases)


@pytest.mark.parametrize(
    "name, mode",
    [("Round", None), ("RoundToZero", TO_ZERO), ("Floor", DOWN), ("Ceil", UP)],
)
def test_rounding_to_integers(run, name, mode):
    halves = [encode(Fraction(n, 2)) for n in range(-9, 10)]
    rng = random.Random(name)
    values = halves + list(finite_operands(rng, 2000))
    cases = []
    for x, fpcr in zip(values, itertools.cycle(range(0, 0xC0, 0x10))):
        value = decode(x)
        whole = to_integer(value, fpcr & 0x30 if mode is None else mode)
        inexact = 0 if whole == value else INEX2
        expected = rounded(Fraction(whole), fpcr, x[0] >> 7, extra=inexact)
        cases.append((Call(name, x, fpcr=fpcr), *expected))
    check(run, cases)


@pytest.mark.parametrize("name", ["Abs", "Neg", "Normalize"])
def test_copies_round_to_the_selected_precision(run, name):
    cases = []
    for x, _, fpcr in pairs(name, 1500):
        sign = {"Abs": 0, "Neg": x[0] >> 7 ^ 1, "Normalize": x[0] >> 7}[name]
        value = abs(decode(x)) * (-1 if sign else 1)
        cases.append((Call(name, x, fpcr=fpcr), *rounded(value, fpcr, sign)))
    check(run, cases)


@pytest.mark.parametrize("name", ["Mod", "Rem"])
def test_remainders_and_quotient_bits(run, name):
    cases = []
    for x, y, fpcr in pairs(name, 1500):
        a, b = decode(x), decode(y)
        if not b or exponent_of(abs(a) or 1) - exponent_of(abs(b)) > 5000:
            continue
        quotient = to_integer(a / b, TO_ZERO if name == "Mod" else NEAREST)
        value, status = rounded(a - quotient * b, fpcr, x[0] >> 7)
        sign = (x[0] ^ y[0]) & 0x80
        cases.append(
            (
                Call(name, x, y, fpcr=fpcr),
                value,
                status | (sign | abs(quotient) & 0x7F) << 16,
            )
        )
    assert len(cases) > 1000
    check(run, cases)


def test_comparisons(run):
    rng = random.Random(6)
    values = list(finite_operands(rng, 60)) + [INFINITY, raw(0x7FFF, 0, 1)]
    values += [raw(0, 0), raw(0, 0, 1), ONE]
    order = {INFINITY: Fraction(2) ** 40000, raw(0x7FFF, 0, 1): -Fraction(2) ** 40000}
    cases = list(itertools.product(values, values))
    results = run(
        [Call("Cmp", x, y) for x, y in cases] + [Call("Tst", x) for x in values]
    )
    for (x, y), result in zip(cases, results):
        a, b = (order.get(v) or decode(v) for v in (x, y))
        expected = (a > b) - (a < b)
        status = NEGATIVE if expected < 0 or (not expected and x[0] & 0x80) else 0
        status |= 0 if expected else ZERO
        assert (result.d0, result.fpsr) == (expected & 0xFFFFFFFF, status), (x, y)
    for x, result in zip(values, results[len(cases) :]):
        a = order.get(x) or decode(x)
        status = (NEGATIVE if x[0] & 0x80 else 0) | (0 if a else ZERO)
        status |= INFINITE if x in order else 0
        expected = ((a > 0) - (a < 0)) & 0xFFFFFFFF
        assert (result.d0, result.fpsr) == (expected, status), x


NAN_RULES = [
    (QUIET, encode(3), QUIET, NEGATIVE),
    (encode(3), QUIET, QUIET, NEGATIVE),
    (SIGNALING, QUIET, raw(0x7FFF, 0x6123 << 48), SNAN),
    (QUIET, SIGNALING, QUIET, NEGATIVE | SNAN),
]


@pytest.mark.parametrize(
    "name", "Add Sub Mul Div Mod Rem Scale SglMul SglDiv Atan2 Pow".split()
)
def test_nan_operands_propagate(run, name):
    check(run, [(Call(name, x, y), v, accrue(s | NAN)) for x, y, v, s in NAN_RULES])


UNARY = {
    "Sin": mp.sin,
    "Cos": mp.cos,
    "Tan": mp.tan,
    "Asin": mp.asin,
    "Acos": mp.acos,
    "Atan": mp.atan,
    "Sinh": mp.sinh,
    "Cosh": mp.cosh,
    "Tanh": mp.tanh,
    "Atanh": mp.atanh,
    "Exp": mp.exp,
    "ExpM1": mp.expm1,
    "TwoToX": lambda x: mpf(2) ** x,
    "TenToX": lambda x: mpf(10) ** x,
    "Log": mp.log,
    "LogXP1": mp.log1p,
    "Log2": lambda x: mp.log(x) / mp.log(2),
    "Log10": lambda x: mp.log(x) / mp.log(10),
}
NO_SPECIAL = {"Round", "RoundToZero", "Floor", "Ceil", "Abs", "Neg"}


@pytest.mark.parametrize("name", sorted({*UNARY, *NO_SPECIAL, "Sqrt"}))
def test_nan_operand_propagates(run, name):
    keep = {"Abs": 0, "Neg": 0}.get(name, 1)
    quieted = raw(0x7FFF, 0x6123 << 48, name == "Neg")
    status = accrue(NAN | SNAN | (NEGATIVE if name == "Neg" else 0))
    quiet = raw(0x7FFF, 0xC123 << 48, keep)
    cases = [
        (Call(name, QUIET), quiet, NAN | (NEGATIVE if keep else 0)),
        (Call(name, SIGNALING), quieted, status),
    ]
    check(run, cases)


INVALID = (GENERATED_NAN, accrue(NAN | OPERR))
PLUS, MINUS = (INFINITY, INFINITE), (raw(0x7FFF, 0, 1), INFINITE | NEGATIVE)
NOUGHT, MINUS_NOUGHT = (raw(0, 0), ZERO), (raw(0, 0, 1), ZERO | NEGATIVE)
UNIT, MINUS_UNIT = (ONE, 0), (encode(-1), NEGATIVE)
POLE = (MINUS[0], accrue(MINUS[1] | DZ))
PLUS_POLE = (PLUS[0], accrue(PLUS[1] | DZ))
ODD = (NOUGHT, MINUS_NOUGHT, PLUS, MINUS)
# results for +0, -0, +infinity and -infinity
SPECIAL = {
    "Sqrt": (NOUGHT, MINUS_NOUGHT, PLUS, INVALID),
    "Sin": (NOUGHT, MINUS_NOUGHT, INVALID, INVALID),
    "Cos": (UNIT, UNIT, INVALID, INVALID),
    "Tan": (NOUGHT, MINUS_NOUGHT, INVALID, INVALID),
    "Asin": (NOUGHT, MINUS_NOUGHT, INVALID, INVALID),
    "Atan": (NOUGHT, MINUS_NOUGHT, None, None),
    "Acos": (None, None, INVALID, INVALID),
    "Sinh": ODD,
    "Cosh": (UNIT, UNIT, PLUS, PLUS),
    "Tanh": (NOUGHT, MINUS_NOUGHT, UNIT, MINUS_UNIT),
    "Atanh": (NOUGHT, MINUS_NOUGHT, INVALID, INVALID),
    "Exp": (UNIT, UNIT, PLUS, NOUGHT),
    "ExpM1": (NOUGHT, MINUS_NOUGHT, PLUS, MINUS_UNIT),
    "TwoToX": (UNIT, UNIT, PLUS, NOUGHT),
    "TenToX": (UNIT, UNIT, PLUS, NOUGHT),
    "Log": (POLE, POLE, PLUS, INVALID),
    "Log2": (POLE, POLE, PLUS, INVALID),
    "Log10": (POLE, POLE, PLUS, INVALID),
    "LogXP1": (NOUGHT, MINUS_NOUGHT, PLUS, INVALID),
    "GetExp": (NOUGHT, MINUS_NOUGHT, INVALID, INVALID),
    "GetMan": (NOUGHT, MINUS_NOUGHT, INVALID, INVALID),
    "Round": ODD,
    "RoundToZero": ODD,
    "Floor": ODD,
    "Ceil": ODD,
    "Normalize": ODD,
    "Neg": (MINUS_NOUGHT, NOUGHT, MINUS, PLUS),
    "Abs": (NOUGHT, NOUGHT, PLUS, PLUS),
}


def test_unary_zeros_and_infinities(run):
    inputs = (NOUGHT[0], MINUS_NOUGHT[0], PLUS[0], MINUS[0])
    cases = [
        (Call(name, x), *expected)
        for name, row in SPECIAL.items()
        for x, expected in zip(inputs, row)
        if expected
    ]
    for name, x, expected in (
        ("Atanh", 1, PLUS_POLE),
        ("Atanh", -1, POLE),
        ("Atanh", 2, INVALID),
        ("LogXP1", -1, POLE),
        ("LogXP1", -2, INVALID),
        ("Log", 1, NOUGHT),
        ("Log2", 1, NOUGHT),
        ("Log2", Fraction(1, 8), (encode(-3), NEGATIVE)),
        ("Log10", 1, NOUGHT),
        ("Log", -1, INVALID),
        ("Acos", 1, NOUGHT),
        ("Asin", Fraction(9, 8), INVALID),
        ("Acos", -2, INVALID),
        ("TwoToX", 10, (encode(1024), 0)),
        ("TwoToX", -3, (encode(Fraction(1, 8)), 0)),
        ("TenToX", 27, (encode(10**27), 0)),
        ("GetExp", -12, (encode(3), 0)),
        ("GetExp", 1, NOUGHT),
        ("GetMan", -12, (encode(Fraction(-3, 2)), NEGATIVE)),
    ):
        cases.append((Call(name, encode(x)), *expected))
    check(run, cases)


def test_binary_special_values(run):
    minus_one, big = encode(-1), encode(3)
    cases = [
        ("Add", PLUS[0], MINUS[0], INVALID),
        ("Sub", PLUS[0], PLUS[0], INVALID),
        ("Add", ONE, MINUS[0], MINUS),
        ("Sub", ONE, MINUS[0], PLUS),
        ("Mul", PLUS[0], MINUS_NOUGHT[0], INVALID),
        ("Mul", minus_one, PLUS[0], MINUS),
        ("Div", PLUS[0], MINUS[0], INVALID),
        ("Div", PLUS[0], MINUS_NOUGHT[0], MINUS),
        ("Div", ONE, MINUS[0], MINUS_NOUGHT),
        ("Mod", PLUS[0], ONE, INVALID),
        ("Mod", ONE, NOUGHT[0], INVALID),
        ("Rem", big, PLUS[0], (big, 0)),
        ("Scale", big, encode(-1), (encode(Fraction(3, 2)), 0)),
        ("Scale", big, encode(Fraction(19, 10)), (encode(6), 0)),
        ("Scale", big, PLUS[0], INVALID),
        ("Scale", MINUS[0], big, MINUS),
        ("Pow", minus_one, big, MINUS_UNIT),
        ("Pow", minus_one, encode(Fraction(1, 2)), INVALID),
        ("Pow", QUIET, NOUGHT[0], UNIT),
        ("Pow", ONE, QUIET, UNIT),
        ("Pow", minus_one, MINUS[0], UNIT),
        ("Pow", encode(Fraction(1, 2)), PLUS[0], NOUGHT),
        ("Pow", big, PLUS[0], PLUS),
        ("Pow", big, MINUS[0], NOUGHT),
        ("Pow", MINUS_NOUGHT[0], encode(-3), POLE),
        ("Pow", MINUS_NOUGHT[0], encode(-2), PLUS_POLE),
        ("Pow", MINUS_NOUGHT[0], big, MINUS_NOUGHT),
        ("Pow", MINUS[0], big, MINUS),
        ("Pow", MINUS[0], encode(-3), MINUS_NOUGHT),
        ("Pow", encode(-3), encode(5), (encode(-243), NEGATIVE)),
        ("Pow", encode(2), encode(-1074), (encode(Fraction(1, 2**1074)), 0)),
        ("Atan2", NOUGHT[0], ONE, NOUGHT),
        ("Atan2", MINUS_NOUGHT[0], PLUS[0], MINUS_NOUGHT),
    ]
    check(run, [(Call(name, x, y), *expected) for name, x, y, expected in cases])


def nearest(value):
    """Convert an mpf to a nearby rational exactly."""
    mantissa, exponent = mpf(abs(value)).man_exp
    return (-1 if value < 0 else 1) * Fraction(int(mantissa)) * Fraction(2) ** exponent


def error(result, exact):
    """Return the error in units of the last place of the exact result."""
    exponent = max(exponent_of(abs(exact)), -0x3FFF)
    return float(abs(decode(result.a0) - exact) / Fraction(2) ** (exponent - 63))


def near_one(rng, value):
    if rng.random() < 0.5:
        return value * Fraction(1, 2 ** rng.randint(0, 80))
    return (1 - abs(value) / 2 ** rng.randint(1, 60)) * rng.choice((-1, 1))


def positive(rng, value):
    if rng.random() < 0.4:
        return 1 + value / 2 ** rng.randint(1, 60)
    exponent = rng.choice((rng.randint(-4, 8), rng.randint(-16000, 16000)))
    return abs(value) * Fraction(2) ** exponent


def above_minus_one(rng, value):
    if rng.random() < 0.6:
        return value / 2 ** rng.randint(0, 70)
    return abs(value) * 2 ** rng.randint(0, 200)


def angle(rng, value):
    kind = rng.random()
    if kind < 0.3:
        return nearest(rng.randint(1, 2 ** rng.randint(1, 60)) * mp.pi / 2)
    return value * Fraction(2) ** rng.randint(*((3, 16000) if kind < 0.5 else (-70, 3)))


def moderate(rng, value):
    return value * Fraction(2) ** rng.randint(-70, 3)


def scaled_to(limit):
    def choose(rng, value):
        return value * limit if rng.random() < 0.5 else moderate(rng, value)

    return choose


DOMAINS = {
    **dict.fromkeys(("Asin", "Acos", "Atanh"), near_one),
    **dict.fromkeys(("Log", "Log2", "Log10"), positive),
    **dict.fromkeys(("Sin", "Cos", "Tan"), angle),
    "LogXP1": above_minus_one,
    "TwoToX": scaled_to(16383),
    "TenToX": scaled_to(4931),
    "Atan": scaled_to(2**70),
}


def arguments(name, count):
    """Yield in-domain arguments spread over magnitudes and critical points."""
    mp.prec = 200
    rng = random.Random(name)
    choose = DOMAINS.get(name, scaled_to(11355))
    for _ in range(count):
        value = Fraction(rng.choice((-1, 1)) * (rng.getrandbits(64) | 1), 2**64)
        yield encode(choose(rng, value))


@pytest.mark.parametrize("name", sorted(UNARY))
def test_functions_are_accurate(run, name):
    arg = [x for x in arguments(name, 600) if decode(x) and x[2:] != ONE[2:]]
    results = run([Call(name, x) for x in arg])
    errors, trig = [], name in ("Sin", "Cos", "Tan")
    for x, result in zip(arg, results):
        value = decode(x)
        mp.prec = 200 + max(exponent_of(abs(value)), 0) if trig else 300
        exact = nearest(UNARY[name](mpf(value.numerator) / value.denominator))
        errors.append((error(result, exact), x.hex(), result.a0.hex()))
        assert result.fpsr & INEX2
    assert max(errors)[0] < 2, sorted(errors)[-3:]


@pytest.mark.parametrize("name", ["Pow", "Atan2"])
def test_binary_functions_are_accurate(run, name):
    mp.prec = 400
    rng = random.Random(name)
    cases = []
    for _ in range(800):
        a = Fraction(rng.getrandbits(64) | 1, 2**64) * Fraction(2) ** rng.randint(
            -30, 30
        )
        b = Fraction(rng.getrandbits(64) | 1, 2**64) * rng.choice((-1, 1))
        if name == "Atan2":
            a, b = a * rng.choice((-1, 1)), b * Fraction(2) ** rng.randint(-30, 30)
        elif rng.random() < 0.5:
            b = Fraction(rng.randint(-60, 60) or 1)
        else:
            b *= 2 ** rng.randint(0, 8)
        x, y = encode(a), encode(b)
        a, b = (mpf(v.numerator) / v.denominator for v in map(decode, (x, y)))
        cases.append((x, y, nearest(mp.atan2(a, b) if name == "Atan2" else a**b)))
    results = run([Call(name, x, y) for x, y, _ in cases])
    errors = [
        (error(r, exact), x.hex(), y.hex(), r.a0.hex())
        for (x, y, exact), r in zip(cases, results)
    ]
    assert max(errors)[0] < 2, sorted(errors)[-3:]


def test_sine_and_cosine_together(run):
    arg = [x for x in arguments("Sin", 200) if decode(x)]
    both = run([Call("SinCos", x) for x in arg])
    alone = run([Call(name, x) for name in ("Sin", "Cos") for x in arg])
    assert [r.a0 for r in both] == [r.a0 for r in alone[: len(arg)]]
    assert [r.a1 for r in both] == [r.a0 for r in alone[len(arg) :]]


def test_exponential_range_limits(run):
    huge, small = encode(20000), encode(-20000)
    overflow = (INFINITY, accrue(INFINITE | OVFL | INEX2))
    underflow = (raw(0, 0), accrue(ZERO | UNFL | INEX2))
    cases = []
    for name in ("Exp", "TwoToX", "TenToX"):
        cases += [(Call(name, huge), *overflow), (Call(name, small), *underflow)]
    cases[2:4] = [
        (Call("TwoToX", encode(20000.5)), *overflow),
        (Call("TwoToX", encode(-20000.5)), *underflow),
    ]
    cases += [(Call(name, huge), *overflow) for name in ("Sinh", "Cosh", "ExpM1")]
    cases.append((Call("Tanh", small), encode(-1), accrue(NEGATIVE | INEX2)))
    cases.append((Call("TwoToX", encode(-16440)), raw(0, 1 << 6), UNFL))
    check(run, cases)


@pytest.mark.parametrize("kind", FLOATS)
def test_storing_floats(run, kind):
    cases = list(pairs(kind, 2500))
    results = run([Call("To" + kind, x, fpcr=f, fpsr=NEGATIVE) for x, _, f in cases])
    generic = run(
        [
            Call("ToGeneric", x, d0=1 if kind == "Single" else 5, fpcr=f)
            for x, _, f in cases
        ]
    )
    for (x, _, fpcr), direct, through in zip(cases, results, generic):
        stored, status = narrow(decode(x), x[0] >> 7, kind, fpcr & 0x30)
        assert direct.a1[: len(stored)] == stored, (x.hex(), hex(fpcr))
        assert direct.fpsr == accrue(NEGATIVE | status), (x.hex(), hex(fpcr))
        assert (through.a1, through.fpsr) == (direct.a1, accrue(status))


@pytest.mark.parametrize("kind", FLOATS)
def test_loading_floats(run, kind):
    code, bits, _, top = FLOATS[kind]
    rng = random.Random(kind)
    width = struct.calcsize(code) * 8
    data = [struct.pack(code, rng.getrandbits(width)) for _ in range(500)]
    data += [
        struct.pack(code, n | s << (width - 1)) for n in (0, 1, 77) for s in (0, 1)
    ]
    data += [struct.pack(code, top << bits)]
    calls = [(d, f) for d in data for f in (0, 0x40, 0x80 | UP)]
    results = run([Call(kind + "To", d, fpcr=f) for d, f in calls])
    results += run(
        [
            Call("GenericTo", d, d0=1 if kind == "Single" else 5, fpcr=f)
            for d, f in calls
        ]
    )
    for (stored, fpcr), result in zip(calls * 2, results):
        value = struct.unpack(">f" if kind == "Single" else ">d", stored)[0]
        if math.isnan(value):
            assert result.fpsr & NAN
        elif math.isinf(value):
            assert (result.a1, result.fpsr) == (
                raw(0x7FFF, 0, value < 0),
                INFINITE | (NEGATIVE if value < 0 else 0),
            )
        else:
            expected = rounded(Fraction(value), fpcr, stored[0] >> 7)
            assert (result.a1, result.fpsr) == expected, stored.hex()


INTEGERS = [0, 1, -1, 2**31 - 1, -(2**31), 2**24 + 1, 2**24 + 3]
INTEGERS += [n * 7**k for k in range(11) for n in (1, -3, 5)]


def test_loading_a_longword(run):
    cases = [(n, fpcr) for n in INTEGERS for fpcr in (0, 0x40, 0x60)]
    check(
        run,
        [(Call("IntTo", d0=n, fpcr=f), *rounded(Fraction(n), f)) for n, f in cases],
    )


@pytest.mark.parametrize("code, form", [(">i", 0), (">h", 4), (">b", 6)])
def test_generic_integers(run, code, form):
    size = struct.calcsize(code)
    limit = 2 ** (8 * size - 1)
    fits = [n for n in INTEGERS if -limit <= n < limit]
    loaded = run([Call("GenericTo", struct.pack(code, n), d0=form) for n in fits])
    assert [(r.a1, r.fpsr) for r in loaded] == [rounded(Fraction(n)) for n in fits]
    edges = [s * limit + Fraction(n, 4) for n in range(-9, 10) for s in (-1, 0, 1)]
    stored = run([Call("ToGeneric", encode(e), d0=form) for e in edges])
    for value, result in zip(edges, stored):
        whole = to_integer(value, TO_ZERO)
        status = 0 if whole == value else INEX2
        if not -limit <= whole < limit:
            whole, status = (-limit if whole < 0 else limit - 1), OPERR
        assert result.a1[:size] == struct.pack(code, whole), value
        assert result.fpsr == accrue(status), value


@pytest.mark.parametrize("code, form", [(">i", 0), (">h", 4), (">b", 6)])
def test_unnormalized_values_are_stored_as_integers(run, code, form):
    size = struct.calcsize(code)
    values = [raw(0x3FFF + 10, n << 52, n & 1) for n in (1, 2, 3, 200, 255)]
    values += [raw(0, 1), raw(0x3FFF, 1, 1)]
    stored = run([Call("ToGeneric", value, d0=form) for value in values])
    for value, result in zip(values, stored):
        exact = decode(value)
        whole = to_integer(exact, TO_ZERO)
        assert result.a1[:size] == struct.pack(code, whole), value.hex()
        assert result.fpsr == accrue(0 if whole == exact else INEX2)


def test_converting_to_an_integer(run):
    values = [Fraction(n, 4) for n in range(-9, 10)]
    values += [Fraction(2) ** 31, -Fraction(2) ** 31, Fraction(2) ** 31 - 1]
    values += [-Fraction(2) ** 31 - 1, Fraction(1, 2**9000)]
    for value, result in zip(values, run([Call("ToInt", encode(v)) for v in values])):
        whole = to_integer(value, TO_ZERO)
        status = (NEGATIVE if value < 0 else 0) | (0 if value else ZERO)
        if -(2**31) <= whole < 2**31:
            status |= 0 if whole == value else INEX2
        else:
            whole, status = (2**31 - 1 if value > 0 else -(2**31)), status | OVFL
        assert (result.d0, result.fpsr) == (whole & 0xFFFFFFFF, accrue(status)), value


def packed(sign, digits, exponent):
    """Encode a 17 digit integer coefficient as d.ddd * 10^exponent."""
    text = f"{digits:017d}"
    power = f"{abs(exponent):04d}"
    head = int(power[1:] + power[0] + "00" + text[0], 16)
    head |= sign << 31 | (exponent < 0) << 30
    return struct.pack(">IQ", head, int(text[1:], 16))


def coefficient(value, digits):
    """Round a positive value to a number of digits and a decimal exponent."""
    scale = math.floor(mp.log10(mpf(value.numerator) / value.denominator))
    count = to_integer(value / Fraction(10) ** (scale - digits + 1), NEAREST)
    if count == 10**digits:
        count, scale = count // 10, scale + 1
    return count * 10 ** (17 - digits), scale


def test_packed_decimal(run):
    rng = random.Random(9)
    stores, loads = [], []
    for _ in range(400):
        value = Fraction(rng.getrandbits(64) | 1) * Fraction(2) ** rng.randint(-140, 40)
        x = encode(value * rng.choice((-1, 1)))
        digits = rng.randint(1, 17)
        count, scale = coefficient(abs(decode(x)), digits)
        data = packed(x[0] >> 7, count, scale)
        stores.append((Call("ToPacked", x, d0=digits), data))
        sign = -1 if x[0] & 0x80 else 1
        loads.append(
            (Call("PackedTo", data), sign * count * Fraction(10) ** (scale - 16))
        )
    assert [r.a1 for r in run([call for call, _ in stores])] == [d for _, d in stores]
    for (_, exact), result in zip(loads, run([call for call, _ in loads])):
        assert error(result._replace(a0=result.a1), exact) < 1


def test_packed_decimal_formats(run):
    half = Fraction(12345, 100)
    cases = [
        (Call("ToPacked", encode(half), d0=0), packed(0, 123 * 10**14, 2)),
        (Call("ToPacked", encode(half), d0=-1), packed(0, 1234 * 10**13, 2)),
        (Call("ToPacked", encode(1000), d0=3), packed(0, 10**16, 3)),
        (Call("ToPacked", raw(0, 0, 1), d0=5), packed(1, 0, 0)),
        (Call("ToPacked", MINUS[0], d0=5), struct.pack(">IQ", 0xFFFF0000, 0)),
        (Call("ToGeneric", encode(-1), d0=3, d1=4), packed(1, 10**16, 0)),
    ]
    results = run([call for call, _ in cases])
    assert [r.a1 for r in results] == [data for _, data in cases]
    too_many = run([Call("ToPacked", ONE, d0=18)])[0]
    assert too_many.fpsr == accrue(OPERR)


def test_constants(run):
    mp.prec = 200
    values = {
        0x00: mp.pi,
        0x0B: mp.log10(2),
        0x0C: mp.e,
        0x0D: 1 / mp.log(2),
        0x0E: 1 / mp.log(10),
        0x30: mp.log(2),
        0x31: mp.log(10),
        0x32: mpf(1),
    }
    values.update({0x33 + i: mpf(10) ** 2**i for i in range(13)})
    cases = []
    for index, value in values.items():
        for mode in MODES:
            expected = rounded(nearest(+value), mode)
            cases.append((Call("MoveCR", d0=index, fpcr=mode), *expected))
    cases.append((Call("MoveCR", d0=0x0F), *NOUGHT))
    check(run, cases)


def test_openers_have_private_state():
    library = harness.describe(BUILD / "softieee.library", BUILD / "driver")
    assert library.first != library.second
    assert library.other_status == 0
    assert (library.node_type, library.version, library.open_count) == (9, 40, 1)
    assert library.negative_size >= max(harness.VECTORS.values())
    assert library.positive_size >= 232


def test_status_registers(run):
    results = run(
        [
            Call("SetFPCR", d0=0x12345678, d1=0xF0, fpcr=0x90),
            Call("SetFPSR", d0=0xFFFFFFFF, d1=0, fpsr=0x08000208),
            Call("Add", ONE, ONE, fpsr=0x0F55FFF8),
        ]
    )
    assert [r.d0 for r in results[:2]] == [0x90, 0x08000208]
    assert results[1].fpsr == 0x08000208
    assert results[2].fpsr == 0x005500F8


def test_comparison_table(capsys):
    library = str(BUILD / "softieee.library")
    compare.main([library, library, "--driver", str(BUILD / "driver"), "--count", "3"])
    rows = capsys.readouterr().out.splitlines()[2:]
    assert len(rows) > 40
    assert all(row.endswith("| 1.0 | 0.0 |") for row in rows)


def test_generated_tables(capsys):
    tables.main()
    text = capsys.readouterr().out
    expected = f"{int(mpf(2) / mp.pi * 2**32):#010x}"
    assert expected in text.split("TWO_OVER_PI[]")[1].split(",")[0]


def test_hunk_conversion():
    """The load file holds one code hunk whose relocations are in range."""
    words = struct.iter_unpack(">I", (BUILD / "softieee.library").read_bytes())
    words = [word for (word,) in words]
    size = words[5]
    assert words[:8] == [0x3F3, 0, 1, 0, 0, size, 0x3E9, size]
    code, tail = words[8 : 8 + size], words[8 + size :]
    assert (tail[0], tail[2], tail[-2], tail[-1]) == (0x3EC, 0, 0, 0x3F2)
    offsets = tail[3:-2]
    assert len(offsets) == tail[1]
    data = struct.pack(f">{size}I", *code)
    targets = [struct.unpack_from(">I", data, offset)[0] for offset in offsets]
    assert max(targets) < size * 4
