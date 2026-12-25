"""Compare the cost of trapped FPU instructions between builds of FastFPU.elf."""

import argparse
import random
import struct
from fractions import Fraction
from pathlib import Path
from typing import NamedTuple

import numpy as np
from tqdm import tqdm

from softieee.cycles import Estimator
from softieee.harness import CONTEXT, encode
from softieee.traps import DATA, USER_STACK, Emulator, Frame, Machine

BASE = DATA + 0x100
RANGE = 300
SINGLE_STEP = Fraction(1, 2**14)


class Form(NamedTuple):
    """An instruction, its share of the mix and the source of its operands."""

    label: str
    words: tuple
    share: float = 0
    kind: str = "x"
    address: int = 0
    length: int = 4


def register(operation):
    return 0xF200, 1 << 10 | operation


FORMS = (
    Form("fmove.x fp1,fp0", register(0x00), 8),
    Form("fmove.s (a0)+,fp0", (0xF218, 0x4400), 9, "s", BASE),
    Form("fmove.s (d16,a0),fp0", (0xF228, 0x4400, 0), 6, "s", BASE, 6),
    Form("fmove.d (d16,a0),fp0", (0xF228, 0x5400, 0), 2, "d", BASE, 6),
    Form("fmove.l d1,fp0", (0xF201, 0x4000), 3, "l"),
    Form("fmove.x (a0),fp0", (0xF210, 0x4800), 1, "x", BASE),
    Form("fmove.s fp0,(a0)+", (0xF218, 0x6400), 6, "s", BASE),
    Form("fmove.d fp0,(d16,a0)", (0xF228, 0x7400, 0), 2, "s", BASE, 6),
    Form("fmove.l fp0,d1", (0xF201, 0x6000), 7, "s"),
    Form("fmul.x fp1,fp0", register(0x23), 10),
    Form("fmul.x fp1,fp0 (singles)", register(0x23), 2, "e"),
    Form("fmul.s (a0),fp0", (0xF210, 0x4423), 7, "s", BASE),
    Form("fmul.d (a0),fp0", (0xF210, 0x5423), 2, "d", BASE),
    Form("fadd.x fp1,fp0", register(0x22), 7),
    Form("fadd.s (a0),fp0", (0xF210, 0x4422), 4, "s", BASE),
    Form("fsub.x fp1,fp0", register(0x28), 6),
    Form("fsub.s (a0),fp0", (0xF210, 0x4428), 3, "s", BASE),
    Form("fintrz.x fp1,fp0", register(0x03), 6.5),
    Form("fdiv.x fp1,fp0", register(0x20), 2),
    Form("fdiv.s (a0),fp0", (0xF210, 0x4420), 1.7, "s", BASE),
    Form("fcmp.x fp1,fp0", register(0x38), 0.9),
    Form("fcmp.s (a0),fp0", (0xF210, 0x4438), 0.9, "s", BASE),
    Form("fblt.w", (0xF294, 0x0020)),
    Form("fneg.x fp1,fp0", register(0x1A)),
    Form("fabs.x fp1,fp0", register(0x18)),
    Form("fsqrt.x fp1,fp0", register(0x04), 0, "p"),
    Form("fsin.x fp1,fp0", register(0x0E)),
    Form("fetox.x fp1,fp0", register(0x10)),
    Form("flogn.x fp1,fp0", register(0x14), 0, "p"),
    Form("fmovem.x fp2-fp4,-(sp)", (0xF227, 0xE01C)),
    Form("fmovem.x (sp)+,fp2-fp4", (0xF21F, 0xD038), 0, "m", USER_STACK),
    Form("fmove.l fpcr,d1", (0xF201, 0xB000)),
    Form("fmove.l d1,fpcr", (0xF201, 0x9000), 0, "0"),
)


def single(rng):
    return Fraction(rng.randint(-RANGE * 2**14, RANGE * 2**14) | 1) * SINGLE_STEP


def extended(rng):
    return Fraction(rng.randint(-RANGE * 2**55, RANGE * 2**55) | 1, 2**55)


def machine(form, rng):
    """Return operands for a form, in registers and in memory."""
    left, right = extended(rng), extended(rng)
    before = Machine(memory={})
    if form.kind == "p":
        right = abs(right)
    if form.kind == "e":
        left, right = single(rng), single(rng)
    before.fp = [encode(left), encode(right)] + [encode(n) for n in range(2, 8)]
    before.a[0] = BASE
    before.d = [rng.getrandbits(32) for _ in range(8)]
    before.d[1] = rng.randint(-9999, 9999) % 2**32 if form.kind == "l" else 0
    data = {
        "s": struct.pack(">f", single(rng)),
        "d": struct.pack(">d", right),
        "x": encode(right),
        "m": encode(right) * 3,
    }.get(form.kind)
    if data and form.address:
        before.memory[form.address] = data
    return before


def measure(emulator, count):
    """Return median instructions and mean cycles of each form and of the mix."""
    rng = random.Random(1)

    def trap(form, estimator):
        code = struct.pack(f">{len(form.words)}H", *form.words)
        frame = Frame(form.address, form.length)
        after = emulator.run(code, machine(form, rng), frame)
        assert after.vector is None
        return after.instructions, estimator.cycles(emulator.trace)

    rows = []
    for form in tqdm(FORMS, unit="form", desc="forms"):
        estimator = Estimator(emulator.raw.cpu.disassemble)
        costs = np.array([trap(form, estimator) for _ in range(count)])
        rows.append((np.median(costs[:, 0]), costs[count // 4 :, 1].mean()))
    estimator = Estimator(emulator.raw.cpu.disassemble)
    chosen = rng.choices(FORMS, [form.share for form in FORMS], k=20 * count)
    costs = [trap(form, estimator) for form in tqdm(chosen, desc="mix")]
    rows.append(tuple(np.mean(costs, axis=0)))
    return rows


def measure_build(path, count):
    return measure(Emulator(path), count)


def main(args=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("builds", type=Path, nargs="+")
    parser.add_argument("--count", type=int, default=100)
    opts = parser.parse_args(args)
    # The processor is global, so each emulator needs a process.
    with CONTEXT.Pool(1, maxtasksperchild=1) as pool:
        jobs = [(path, opts.count) for path in opts.builds]
        results = pool.starmap(measure_build, jobs, chunksize=1)
    titles = [
        f"{unit} {i + 1}"
        for unit in ("Instructions", "Cycles")
        for i in range(len(results))
    ]
    print("| Form |", " | ".join(titles), "|")
    print("|---|" + "--:|" * len(titles))
    for label, *rows in zip([form.label for form in FORMS] + ["Static mix"], *results):
        cells = [f"{row[unit]:.0f}" for unit in (0, 1) for row in rows]
        print("|", " | ".join([label, *cells]), "|")


if __name__ == "__main__":
    main()
