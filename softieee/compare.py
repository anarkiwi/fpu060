"""Compare instruction counts and accuracy of two softieee.library builds."""

import argparse
import random
import struct
from fractions import Fraction
from pathlib import Path

import numpy as np
from tqdm import tqdm

from softieee.harness import Call, decode, encode, replay

ZERO = bytes(12)
FUNCTIONS = """Sqrt Sin Cos Tan Asin Acos Atan Sinh Cosh Tanh Atanh Exp ExpM1 TwoToX
TenToX Log LogXP1 Log2 Log10""".split()
UNIT_RANGE = {"Asin", "Acos", "Atanh"}
POSITIVE = {"Sqrt", "Log", "LogXP1", "Log2", "Log10", "Pow"}


def single(rng):
    """Return a single precision value held in extended precision."""
    value = struct.pack(">f", rng.uniform(-300, 300))
    return encode(Fraction(struct.unpack(">f", value)[0]))


def extended(rng, name=""):
    """Return a full precision value in the domain of a function."""
    value = Fraction(rng.getrandbits(64) | 1, 2**64)
    if name in UNIT_RANGE:
        return encode(value)
    if name in POSITIVE:
        return encode(20 * value)
    return encode(16 * value - 8)


def workloads(rng, count):
    """Yield labelled batches of calls covering frequent and costly work."""

    def batch(label, make):
        return label, [make() for _ in range(count)]

    for name in ("Add", "Sub", "Mul", "Div"):
        yield batch(name + " single", lambda n=name: Call(n, single(rng), single(rng)))
        yield batch(name, lambda n=name: Call(n, extended(rng), extended(rng)))
        yield batch(name + " zero", lambda n=name: Call(n, ZERO, single(rng)))
        for label, fpcr in ((" to single", 0x40), (" to double", 0x80)):
            yield batch(
                name + label,
                lambda n=name, f=fpcr: Call(n, single(rng), single(rng), fpcr=f),
            )
    for name in ("Cmp", "Tst", "Neg", "Abs", "Round", "RoundToZero"):
        yield batch(name, lambda n=name: Call(n, extended(rng), extended(rng)))
    for name in ("ToInt", "ToSingle", "ToDouble"):
        yield batch(name, lambda n=name: Call(n, extended(rng)))
    yield batch("IntTo", lambda: Call("IntTo", d0=rng.randint(-999, 999)))
    for name, code in (("SingleTo", ">f"), ("DoubleTo", ">d")):
        yield batch(
            name, lambda n=name, c=code: Call(n, struct.pack(c, rng.uniform(-9, 9)))
        )
    for name in FUNCTIONS:
        yield batch(name, lambda n=name: Call(n, extended(rng, n)))
    for name in ("Pow", "Atan2"):
        yield batch(name, lambda n=name: Call(n, extended(rng, n), extended(rng)))


def compare(reference, candidate, driver, count):
    """Return the label, both median costs and largest difference in ulp."""
    batches = list(workloads(random.Random(1), count))
    calls = [call for _, batch in batches for call in batch]
    old, new = (
        replay(library, driver, calls)
        for library in tqdm((reference, candidate), unit="library")
    )
    rows = []
    for start, (label, _) in zip(range(0, len(calls), count), batches):
        pair = [results[start : start + count] for results in (old, new)]
        costs = (np.median([r.instructions for r in results]) for results in pair)
        spread = max(map(difference, *pair))
        rows.append((label, *map(float, costs), spread))
    return rows


def difference(left, right):
    """Return the distance of two finite results in units of the last place."""
    unit = Fraction(2) ** (int.from_bytes(left.a0[:2]) % 0x8000 - 0x3FFF - 63)
    return float(abs(decode(left.a0) - decode(right.a0)) / unit)


def main(args=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--driver", type=Path, required=True)
    parser.add_argument("--count", type=int, default=100)
    opts = parser.parse_args(args)
    print("| Operation | Reference | Candidate | Ratio | Difference (ulp) |")
    print("|---|--:|--:|--:|--:|")
    rows = compare(opts.reference, opts.candidate, opts.driver, opts.count)
    for label, old, new, spread in rows:
        print(f"| {label} | {old:.0f} | {new:.0f} | {old / new:.1f} | {spread:.1f} |")


if __name__ == "__main__":
    main()
