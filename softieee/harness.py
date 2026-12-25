"""Replay batches of calls through any softieee.library under vamos."""

import multiprocessing
import shutil
import struct
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import NamedTuple

import numpy as np
from amitools.vamos.machine import machine as vamos_machine
from amitools.vamos.main import main as vamos

RECORD = struct.Struct(">I4I12s12sI16x")
HEADER = struct.Struct(">3I8xBb4xBx4H8xH2x")
NAMES = """ToInt IntTo Cmp Tst Abs Neg Add Sub Mul Div Floor Ceil Normalize SetFPCR
SetFPSR Round RoundToZero Mod Rem GetExp GetMan MoveCR Scale SglMul SglDiv Atan Sin
Cos Tan SinCos Sinh Cosh Tanh Exp Log Pow Sqrt ToSingle SingleTo Asin Acos Log10
ToDouble DoubleTo ToGeneric GenericTo ToPacked PackedTo Atan2 Atanh LogXP1 Log2 ExpM1
TwoToX TenToX""".split()
VECTORS = {name: 30 + 6 * i for i, name in enumerate(NAMES)}
CALL_SIZE = 2
CONTEXT = multiprocessing.get_context("forkserver")
CONTEXT.set_forkserver_preload([__name__])


class Call(NamedTuple):
    name: str
    a0: bytes = bytes(12)
    a1: bytes = bytes(12)
    d0: int = 0
    d1: int = 0
    fpcr: int = 0
    fpsr: int = 0

    def pack(self):
        words = (x & 0xFFFFFFFF for x in (self.d0, self.d1, self.fpcr, self.fpsr))
        a0, a1 = (x.ljust(12, b"\0") for x in (self.a0, self.a1))
        return RECORD.pack(VECTORS[self.name], *words, a0, a1, 0)


class Result(NamedTuple):
    d0: int
    fpsr: int
    a0: bytes
    a1: bytes
    clobbered: int
    instructions: int


class Library(NamedTuple):
    second: int
    first: int
    other_status: int
    node_type: int
    priority: int
    flags: int
    negative_size: int
    positive_size: int
    version: int
    revision: int
    open_count: int


def encode(value, sign=None):
    """Truncate a rational to extended precision."""
    value = Fraction(value)
    negative = value < 0 if sign is None else sign
    value = abs(value)
    if not value:
        return struct.pack(">HHQ", negative << 15, 0, 0)
    exponent = value.numerator.bit_length() - value.denominator.bit_length()
    exponent -= value < Fraction(2) ** exponent
    exponent = max(exponent, -0x3FFF)
    mantissa = int(value / Fraction(2) ** (exponent - 63))
    return raw(exponent + 0x3FFF, mantissa, negative)


def raw(exponent, mantissa, sign=0):
    return struct.pack(">HHQ", bool(sign) << 15 | exponent, 0, mantissa)


def decode(data):
    """Return the exact value of a finite extended precision number."""
    exponent, _, mantissa = struct.unpack(">HHQ", data)
    value = mantissa * Fraction(2) ** ((exponent & 0x7FFF) - 0x3FFF - 63)
    return -value if exponent & 0x8000 else value


def _child(folder, cpu):
    counters = []
    setup = vamos_machine.Machine.__init__

    def init(self, *args, **kwargs):
        setup(self, *args, **kwargs)
        self.cpu.set_instr_hook_callback(counters.append)

    vamos_machine.Machine.__init__ = init
    code = vamos(args=["-C", cpu, "-V", f"sys:{folder}", "sys:driver"])
    np.save(folder / "pc.npy", np.array(counters, dtype=np.uint32))
    raise SystemExit(code or 0)


def execute(library, driver, calls, cpu="68040"):
    """Return the raw results, call trace and description of the library."""
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        (folder / "libs").mkdir()
        shutil.copyfile(library, folder / "libs/softieee.library")
        shutil.copyfile(driver, folder / "driver")
        (folder / "cases").write_bytes(b"".join(call.pack() for call in calls))
        process = CONTEXT.Process(target=_child, args=(folder, cpu))
        process.start()
        process.join()
        if process.exitcode:
            raise RuntimeError(f"driver failed with {process.exitcode}")
        records = list(RECORD.iter_unpack((folder / "results").read_bytes()))
        header = (folder / "library").read_bytes()
        return records, np.load(folder / "pc.npy"), header


def describe(library, driver):
    """Open the library twice and return its public properties."""
    fields = HEADER.unpack(execute(library, driver, [Call("Tst")])[2])
    return Library(*fields)


def replay(library, driver, calls, cpu="68040"):
    """Run every call on a fresh machine and return its results in order."""
    records, trace, _ = execute(library, driver, calls, cpu)
    if len(records) != len(calls):
        raise RuntimeError(f"{len(records)} results for {len(calls)} calls")
    site = records[0][0]
    counts = np.flatnonzero(trace == site + CALL_SIZE) - np.flatnonzero(trace == site)
    return [
        Result(d0, fpsr, a0, a1, clobbered, int(count) - 1)
        for (_, d0, _, _, fpsr, a0, a1, clobbered), count in zip(records, counts)
    ]
