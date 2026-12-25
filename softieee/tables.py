"""Generate the constant and lookup tables for softieee.c."""

from mpmath import mp, mpf

mp.prec = 400
BIAS = 0x3FFF


def fixed(value, bits):
    return int(mp.nint(value * mpf(2) ** bits))


def limbs(value, count):
    return [value >> 32 * i & 0xFFFFFFFF for i in reversed(range(count))]


def wide(value):
    """A 96-bit normalized mantissa with its exponent."""
    exponent = int(mp.floor(mp.log(value, 2)))
    mantissa = fixed(value / mpf(2) ** exponent, 95)
    if mantissa >> 96:
        mantissa, exponent = mantissa >> 1, exponent + 1
    return f"{{0, {exponent + BIAS}, 0x{mantissa >> 32:x}ull, 0x{mantissa & 0xffffffff:x}u}}"


def fraction(value):
    words = limbs(min(fixed(value, 96), 2**96 - 1), 3)
    return "{" + ", ".join(f"0x{w:x}u" for w in words) + "}"


def array(kind, name, values):
    body = ",\n".join(values)
    print(f"static const {kind} {name}[] = {{\n{body}}};")


def series(name, terms, scale, gain):
    """Coefficients of sum(terms[k] * t**k), k >= 1, for t = 2**-scale * T.

    The sum is multiplied by 2**gain and evaluated from the smallest term.
    Terms below 2**-32 are held in 32 bits, scaled by 2**63.
    """
    scaled = [term * mpf(2) ** (gain - scale * (k + 1)) for k, term in enumerate(terms)]
    while scaled[-1] < mpf(2) ** -64:
        scaled.pop()
    small = [c for c in scaled if c < mpf(2) ** -32]
    large = scaled[: len(scaled) - len(small)]
    low = [fixed(c, 63) for c in reversed(small)] or [0]
    high = [fixed(c, 64) for c in reversed(large)]
    array("u32", name + "_low", [f"0x{c:x}u" for c in low])
    array("u64", name + "_high", [f"0x{c:x}ull" for c in high])


def main():
    ln2 = mp.log(2)
    for name, value in {
        "LN2": ln2,
        "LOG2E": 1 / ln2,
        "LOG10E": 1 / mp.log(10),
        "LOG2TEN": mp.log(10, 2),
        "HALFPI": mp.pi / 2,
        "PI": +mp.pi,
        "ONE": mpf(1),
        "TWO": mpf(2),
    }.items():
        print(f"static const num {name} = {wide(value)};")
    log2 = mp.log10(2)
    print(f"static const u32 LOG10_2 = {int(log2 * 2**32)}u;")
    print(f"static const u32 LOG10_2_OFFSET = {int(mp.ceil(log2 * (16448 << 16)))}u;")
    print(f"static const u32 LN2_FRACTION[3] = {fraction(ln2)};")

    array("num", "POWER10", [wide(mpf(10) ** 2**k) for k in range(13)])
    rom = [mp.pi, mp.log10(2), mp.e, 1 / ln2, 1 / mp.log(10), ln2, mp.log(10)]
    array("num", "ROM", [wide(+value) for value in rom])

    array("u8", "ROOT", [str(int(mp.sqrt(i * 256))) for i in range(64, 256)])

    array(
        "fraction", "EXP2", [fraction(mpf(2) ** (mpf(i) / 128) / 2) for i in range(128)]
    )
    inverse = [-(-(2**15) * 128 // (128 + i)) for i in range(128)]
    array("u16", "INVERSE", [str(c) for c in inverse])
    array("fraction", "LOG", [fraction(-mp.log(mpf(c) / 2**15)) for c in inverse])
    array("fraction", "SINE", [fraction(mp.sin(mpf(i) / 64)) for i in range(51)])
    array("fraction", "COSINE", [fraction(mp.cos(mpf(i) / 64)) for i in range(51)])
    array("fraction", "ARCTAN", [fraction(mp.atan(mpf(i) / 64)) for i in range(65)])
    array("u32", "TWO_OVER_PI", [f"0x{w:x}u" for w in limbs(two_over_pi(), 524)])

    series("EXP", [1 / mp.factorial(k + 1) for k in range(1, 8)], 7, 0)
    series("EXPM1", [1 / mp.factorial(k + 1) for k in range(1, 11)], 5, 5)
    series("LOG1P", [mpf(1) / (k + 1) for k in range(1, 11)], 7, 7)
    series("SIN", [1 / mp.factorial(2 * k + 1) for k in range(1, 5)], 12, 0)
    series("SIN_NEAR", [1 / mp.factorial(2 * k + 1) for k in range(1, 8)], 6, 6)
    series("COS", [1 / mp.factorial(2 * k) for k in range(1, 6)], 12, 12)
    series("SINH", [1 / mp.factorial(2 * k + 1) for k in range(1, 9)], 4, 4)
    series("ATAN", [mpf(1) / (2 * k + 1) for k in range(1, 8)], 10, 10)


def two_over_pi():
    bits = 32 * 524
    with mp.workprec(bits + 64):
        return int(mp.floor(2 / mp.pi * mpf(2) ** bits))


if __name__ == "__main__":
    main()
