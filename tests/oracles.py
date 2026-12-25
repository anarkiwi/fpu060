"""Exact results of FPU operations from rational arithmetic."""

import math
import random
import struct
from fractions import Fraction

from softieee.harness import decode, raw

NEGATIVE, ZERO, INFINITE, NAN = 0x08000000, 0x04000000, 0x02000000, 0x01000000
SNAN, OPERR, OVFL, UNFL, DZ, INEX2, INEX1 = (0x4000 >> i for i in range(7))
NEAREST, TO_ZERO, DOWN, UP = 0, 0x10, 0x20, 0x30
MODES = (NEAREST, TO_ZERO, DOWN, UP)
INFINITY = raw(0x7FFF, 0)
GENERATED_NAN = raw(0x7FFF, 2**64 - 1)
# mantissa bits, minimum and maximum biased exponent
FORMATS = {0: (64, 0, 0x7FFE), 0x40: (24, 0x3F81, 0x407E), 0x80: (53, 0x3C01, 0x43FE)}
SINGLE_MANTISSA = (24, 0, 0x7FFE)


def accrue(bits):
    """Add the accrued exceptions and return the whole status register."""
    for causes, accrued in (
        (SNAN | OPERR, 0x80),
        (OVFL, 0x48),
        (DZ, 0x10),
        (INEX2 | INEX1, 8),
    ):
        bits |= accrued if bits & causes else 0
    return bits | (0x20 if bits & UNFL and bits & INEX2 else 0)


def to_integer(value, mode):
    floor = math.floor(value)
    rest = value - floor
    if mode == UP or (mode == TO_ZERO and value < 0):
        return floor + (rest > 0)
    if mode == NEAREST:
        return floor + (rest > Fraction(1, 2) or (2 * rest == 1 and floor & 1))
    return floor


def exponent_of(value):
    """Return floor(log2(value)) of a positive rational."""
    exponent = value.numerator.bit_length() - value.denominator.bit_length()
    return exponent - (value < Fraction(2) ** exponent)


def rounded(value, fpcr=0, zero_sign=0, layout=None, extra=0):
    """Return the operand and status that represent an exact result."""
    mode = fpcr & 0x30
    bits, minimum, maximum = (
        layout or FORMATS[fpcr & 0xC0 if fpcr & 0xC0 != 0xC0 else 0x40]
    )
    if not value:
        return raw(0, 0, zero_sign), accrue(
            ZERO | extra | (NEGATIVE if zero_sign else 0)
        )
    sign = value < 0
    status = extra | (NEGATIVE if sign else 0)
    exponent = max(exponent_of(abs(value)), -0x3FFF)
    unit = Fraction(2) ** (exponent - bits + 1)
    count = abs(to_integer(value / unit, mode))
    if count * unit != abs(value):
        status |= INEX2
    if count == 2**bits:
        exponent, count = exponent + 1, count // 2
    if exponent + 0x3FFF > maximum:
        if mode in (NEAREST, DOWN if sign else UP):
            return raw(0x7FFF, 0, sign), accrue(status | OVFL | INFINITE)
        return raw(maximum, (2**bits - 1) << (64 - bits), sign), accrue(status | OVFL)
    if exponent + 0x3FFF < minimum or count < 2 ** (bits - 1):
        status |= UNFL
    if not count:
        return raw(0, 0, sign), accrue(status | ZERO)
    return raw(exponent + 0x3FFF, count << (64 - bits), sign), accrue(status)


def finite_operands(rng, count):
    """Yield values that reach carries, ties, cancellation and range limits."""
    mantissas = (1 << 63, 2**64 - 1, (1 << 63) + 1, 0xC0 << 56, 0xFFFFFF << 40)
    exponents = (0, 1, 0x3C01, 0x3F81, 0x3FBE, 0x3FFE, 0x3FFF, 0x4000, 0x401E)
    exponents += (0x403E, 0x407E, 0x43FE, 0x7FFD, 0x7FFE)
    for _ in range(count):
        width = rng.choice((8, 16, 24, 32, 53, 64))
        mantissa = (rng.getrandbits(width) | 1 << (width - 1)) << (64 - width)
        if rng.random() < 0.3:
            mantissa = rng.choice(mantissas)
        exponent = rng.choice(exponents)
        if rng.random() < 0.6:
            exponent = 0x3FFF + rng.randint(-70, 70)
        if rng.random() < 0.05:
            mantissa >>= rng.randint(1, 63)
        yield raw(exponent, mantissa, rng.getrandbits(1))


def pairs(seed, count):
    rng = random.Random(seed)
    values = finite_operands(rng, count * 2)
    for x, y in zip(values, values):
        if rng.random() < 0.3:
            near = struct.unpack(">H", x[:2])[0] & 0x7FFF
            near = min(max(near + rng.randint(-66, 66), 0), 0x7FFE)
            y = struct.pack(">H", near | (y[0] & 0x80) << 8) + y[2:]
        yield x, y, rng.choice(MODES) | rng.choice((0, 0x40, 0x80, 0xC0))


def arithmetic(name, x, y, fpcr):
    a, b = decode(x), decode(y)
    signs = (x[0] ^ y[0]) >> 7
    if name in ("Add", "Sub"):
        flip = name == "Sub"
        total = a - b if flip else a + b
        same = x[0] >> 7 == (y[0] >> 7 ^ flip)
        zero = x[0] >> 7 if not a and not b and same else fpcr & 0x30 == DOWN
        return rounded(total, fpcr, zero)
    layout = None
    if name.startswith("Sgl"):
        layout = SINGLE_MANTISSA
        a, b = (cut(value) for value in (a, b))
    if name.endswith("Mul"):
        return rounded(a * b, fpcr, signs, layout)
    if not b and not a:
        return GENERATED_NAN, accrue(NAN | OPERR)
    if not b:
        status = INFINITE | DZ | (NEGATIVE if signs else 0)
        return raw(0x7FFF, 0, signs), accrue(status)
    return rounded(a / b, fpcr, signs, layout)


def cut(value):
    if not value:
        return value
    unit = Fraction(2) ** (exponent_of(abs(value)) - 23)
    return to_integer(value / unit, TO_ZERO) * unit


FLOATS = {"Single": (">I", 23, 0x3F81, 0xFF), "Double": (">Q", 52, 0x3C01, 0x7FF)}


def narrow(value, sign, kind, mode):
    """Round an exact value to a stored format and return its exceptions."""
    code, bits, minimum, top = FLOATS[kind]
    if not value:
        return struct.pack(code, sign << (struct.calcsize(code) * 8 - 1)), 0
    exponent = max(exponent_of(abs(value)), minimum - 0x3FFF)
    unit = Fraction(2) ** (exponent - bits)
    count = abs(to_integer(value / unit, mode))
    status = 0 if count * unit == abs(value) else INEX2
    if exponent_of(abs(value)) < minimum - 0x3FFF:
        status |= UNFL
    encoded = count + ((exponent + 0x3FFF - minimum) << bits)
    if encoded >= top << bits:
        status |= OVFL
        away = mode in (NEAREST, DOWN if sign else UP)
        encoded = (top << bits) - (not away)
    return struct.pack(code, encoded | sign << (struct.calcsize(code) * 8 - 1)), status
