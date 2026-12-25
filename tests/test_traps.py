"""Check the FPU trap handler on the exception frames of a 68LC060."""

import itertools
import os
import random
import struct
from fractions import Fraction
from pathlib import Path

import pytest

from oracles import (
    FLOATS,
    INEX2,
    NEGATIVE,
    TO_ZERO,
    ZERO,
    accrue,
    arithmetic,
    narrow,
    pairs,
    rounded,
    to_integer,
)

from softieee import harness, trapcost
from softieee.cycles import EXCEPTION, MISPREDICTED, RETURN, Estimator
from softieee.harness import Call, decode, encode, raw
from softieee.traps import (
    CODE,
    CONTEXT,
    DATA,
    EXEC,
    NODE,
    TASK,
    TASK_MEMORY,
    USER_STACK,
    Emulator,
    Frame,
    Machine,
)

BUILD = Path(os.environ.get("FPU060_BUILD", "build"))
SIGNALING = raw(0x7FFF, 0x2123 << 48)
SUPERVISOR = 0x2000
ONE_OPERAND = {
    0x00: "Normalize",
    0x01: "Round",
    0x02: "Sinh",
    0x03: "RoundToZero",
    0x04: "Sqrt",
    0x06: "LogXP1",
    0x08: "ExpM1",
    0x09: "Tanh",
    0x0A: "Atan",
    0x0C: "Asin",
    0x0D: "Atanh",
    0x0E: "Sin",
    0x0F: "Tan",
    0x10: "Exp",
    0x11: "TwoToX",
    0x12: "TenToX",
    0x14: "Log",
    0x15: "Log10",
    0x16: "Log2",
    0x18: "Abs",
    0x19: "Cosh",
    0x1A: "Neg",
    0x1C: "Acos",
    0x1D: "Cos",
    0x1E: "GetExp",
    0x1F: "GetMan",
}
TWO_OPERANDS = {
    0x20: "Div",
    0x21: "Mod",
    0x22: "Add",
    0x23: "Mul",
    0x24: "SglDiv",
    0x25: "Rem",
    0x26: "Scale",
    0x27: "SglMul",
    0x28: "Sub",
    0x38: "Cmp",
}
# opcode: (operation without a fixed precision, precision)
FIXED = {
    code | double: (base, 0x80 if double else 0x40)
    for code, base in {
        0x40: 0x00,
        0x41: 0x04,
        0x58: 0x18,
        0x5A: 0x1A,
        0x60: 0x20,
        0x62: 0x22,
        0x63: 0x23,
        0x68: 0x28,
    }.items()
    for double in (0, 4)
}
OPERATIONS = ONE_OPERAND | TWO_OPERANDS
FORMATS = "lsxpwdb"
CODES = {"l": ">i", "s": ">f", "w": ">h", "d": ">d", "b": ">b"}
SIZES = dict(zip(FORMATS, (4, 4, 12, 12, 2, 8, 1)))
BASE, POINTER, TARGET = DATA + 0x100, DATA + 0x140, DATA + 0x300
VALUES = [encode(v) for v in (0.75, -0.3, 1.5, 0, -2, 100.25)]


@pytest.fixture(name="emulator")
def fixture_emulator():
    """Start afresh, as the processor is global to the process."""
    return Emulator(BUILD / "FastFPU.elf")


def command(extension, ea=0, opcode=0xF200):
    return struct.pack(">HH", opcode | ea, extension)


def registers(first, second=bytes(12)):
    """Return FP registers holding two operands and distinct markers."""
    return [first, second] + [encode(1000 + i) for i in range(6)]


def library(calls):
    return harness.replay(BUILD / "softieee.library", BUILD / "driver", calls)


def expect(before, after, **changes):
    """Check that a completed instruction changed nothing else."""
    wanted = {"vector": None, "pc": CODE + 4} | changes
    for name in ("d", "a", "sr", "fp", "fpcr", "fpsr", "fpiar", "memory"):
        wanted.setdefault(name, getattr(before, name))
    found = {name: getattr(after, name) for name in wanted}
    assert found == wanted


@pytest.mark.parametrize("disabled", (True, False))
def test_register_operations_match_the_library(emulator, disabled):
    space = ([*OPERATIONS, *FIXED], VALUES[:4], VALUES, (0, 0x50, 0xA0))
    cases = list(itertools.product(*space))
    cases, calls = random.Random(1).sample(cases, 1500), []
    for code, left, right, fpcr in cases:
        if code in FIXED:
            code, precision = FIXED[code]
            fpcr = precision | fpcr & 0x30
        operands = (left, right) if code in TWO_OPERANDS else (right,)
        calls.append(Call(OPERATIONS[code], *operands, fpcr=fpcr))
    for (code, left, right, fpcr), result in zip(cases, library(calls)):
        before = Machine(fp=registers(left, right), fpcr=fpcr)
        after = emulator.run(command(1 << 10 | code), before, Frame(disabled=disabled))
        changes = {"fpsr": result.fpsr, "fpiar": CODE}
        if code != 0x38:
            changes["fp"] = registers(result.a0, right)
        expect(before, after, **changes)


def test_operation_on_one_register(emulator):
    for code, wanted in ((0x22, 4.5), (0x1A, -2.25), (0x04, 1.5), (0x28, 0)):
        after = emulator.run(command(code), Machine(fp=registers(encode(2.25))))
        assert decode(after.fp[0]) == wanted


def test_tst_and_sincos(emulator):
    before = Machine(fp=registers(encode(1), encode(-2)))
    after = emulator.run(command(1 << 10 | 0x3A), before)
    expect(before, after, fpsr=0x08000000, fpiar=CODE)
    before = Machine(fp=registers(encode(1), encode(0.5)))
    sine, cosine = library([Call("Sin", encode(0.5)), Call("Cos", encode(0.5))])
    after = emulator.run(command(1 << 10 | 0x33), before)
    assert (after.fp[0], after.fp[3]) == (sine.a0, cosine.a0)
    after = emulator.run(command(1 << 10 | 0x30), before)
    assert after.fp[0] == sine.a0


def test_constants(emulator):
    for index in (0, 0x0B, 0x0F, 0x32, 0x3F):
        wanted = library([Call("MoveCR", d0=index)])[0].a0
        after = emulator.run(command(0x5C00 | index), Machine())
        assert (after.fp[0], after.vector) == (wanted, None)


def stored(value, kind):
    """Encode a small integer in a memory format."""
    if kind == "x":
        return encode(value)
    if kind == "p":
        digits = str(abs(value))
        head = (value < 0) << 15 | len(digits) - 1
        rest = int(digits[1:].ljust(16, "0"), 16)
        return struct.pack(">HHQ", head, int(digits[0]), rest)
    return struct.pack(CODES[kind], value)


# Register a2 holds BASE, d1 65504 and d3 10. A mode is its number, extension
# words, the operand address and the offset from a pointer to the operand.
MODES = {
    "(a2)": (0x12, "", BASE, None),
    "(d16,a2)": (0x2A, "fff0", BASE - 16, None),
    "abs.w": (0x38, "7a00", 0x7A00, None),
    "abs.l": (0x39, f"{BASE:08x}", BASE, None),
    "(d16,pc)": (0x3A, "0100", CODE + 4 + 0x100, None),
    "(d8,pc,d3.w)": (0x3B, "3040", CODE + 4 + 0x40 + 10, None),
    "(d8,a2,d1.w)": (0x32, "1008", BASE + 8 - 32, None),
    "(d8,a2,d1.l*4)": (0x32, "1c08", BASE + 8 + 4 * 65504, None),
    "(bd.w,a2,d3.w*4)": (0x32, "35200040", BASE + 0x40 + 40, None),
    "(bd.l)": (0x32, f"01f0{BASE:08x}", BASE, None),
    "([bd.w,a2,d3.w*4],od.w)": (0x32, "352200180004", TARGET, 4),
    "([bd.w,a2],d3.w*4,od.l)": (0x32, "3527004000000004", TARGET, 44),
    "([bd.w,a2])": (0x32, "01610040", TARGET, 0),
}


def machine(**changes):
    d = [7, 65504, 0x11111111, 10, 4, 5, 6, 7]
    a = [0, 0, BASE, 3, 4, 5, 6, USER_STACK]
    return Machine(**{"d": d, "a": a, "fp": registers(encode(20))} | changes)


@pytest.mark.parametrize("disabled", (True, False))
@pytest.mark.parametrize("mode", MODES)
def test_address_modes(emulator, mode, disabled):
    ea, words, address, offset = MODES[mode]
    pointer = {} if offset is None else {POINTER: struct.pack(">I", TARGET - offset)}
    for kind, operation in itertools.product(FORMATS, (0x00, 0x22)):
        extension = 0x4000 | FORMATS.index(kind) << 10 | operation
        code = command(extension, ea) + bytes.fromhex(words)
        before = machine(memory=pointer | {address: stored(-7, kind)})
        after = emulator.run(code, before, Frame(address, len(code), disabled))
        expect(
            before,
            after,
            fp=[encode(13 if operation else -7)] + before.fp[1:],
            fpsr=0 if operation else 0x08000000,
            fpiar=CODE,
            pc=CODE + len(code),
        )


def stepped(kind, register, down):
    """Return the operand address and address registers after a step."""
    step = 2 if (kind, register) == ("b", 7) else SIZES[kind]
    a = machine().a
    start = a[register]
    a[register] += -step if down else step
    # A 68060 reports a displaced address for extended operands.
    return (start - step, start - 4, a) if down else (start, start, a)


STEPS = list(itertools.product(FORMATS, (2, 7), (0, 1), (True, False)))


@pytest.mark.parametrize("kind,register,down,disabled", STEPS)
def test_stepping_loads(emulator, kind, register, down, disabled):
    address, reported, a = stepped(kind, register, down)
    code = command(0x4080 | FORMATS.index(kind) << 10, 0x18 + 8 * down | register)
    before = machine(memory={address: stored(20, kind)})
    after = emulator.run(code, before, Frame(reported, 4, disabled))
    fp = [before.fp[0], encode(20)] + before.fp[2:]
    expect(before, after, a=a, fp=fp, fpiar=CODE)


@pytest.mark.parametrize("kind,register,down,disabled", STEPS)
def test_stepping_stores(emulator, kind, register, down, disabled):
    address, reported, a = stepped(kind, register, down)
    extension = 0x6000 | FORMATS.index(kind) << 10 | (17 if kind == "p" else 0)
    code = command(extension, 0x18 + 8 * down | register)
    before = machine(memory={address: bytes(SIZES[kind])})
    after = emulator.run(code, before, Frame(reported, 4, disabled))
    expect(before, after, a=a, memory={address: stored(20, kind)}, fpiar=CODE)


@pytest.mark.parametrize("disabled", (True, False))
def test_immediate_operands(emulator, disabled):
    for kind in FORMATS:
        data = stored(-7, kind)
        data = b"\0" * (len(data) & 1) + data
        code = command(0x4022 | FORMATS.index(kind) << 10, 0x3C) + data
        before = machine()
        after = emulator.run(code, before, Frame(0, len(code), disabled))
        fp = [encode(13)] + before.fp[1:]
        expect(before, after, fp=fp, fpiar=CODE, pc=CODE + len(code))


def test_data_registers(emulator):
    """Only the low part of a register is read and replaced."""
    for kind, bits in (("l", 32), ("s", 32), ("w", 16), ("b", 8)):
        fmt, mask = FORMATS.index(kind), 2**bits - 1
        value = int.from_bytes(stored(-7, kind))
        before = machine()
        before.d[2] = 0x55555555 & ~mask | value
        after = emulator.run(command(0x4000 | fmt << 10, 2), before)
        assert (after.fp[0], after.vector) == (encode(-7), None)
        before.fp[0] = encode(-7)
        before.d[2] = 0x55555555
        after = emulator.run(command(0x6000 | fmt << 10, 2), before)
        d = list(before.d)
        d[2] = 0x55555555 & ~mask | value
        expect(before, after, d=d, fpiar=CODE)


def test_packed_store_factors(emulator):
    """The k-factor is part of the instruction or in a data register."""
    value = encode(1234.5678)
    for factor in (17, 3, -2, 0):
        wanted = library([Call("ToGeneric", value, d0=3, d1=factor)])[0]
        for extension in (0x6C00 | factor & 0x7F, 0x7C40):
            before = machine(memory={BASE: bytes(12)})
            before.fp[0], before.d[4] = value, factor & 0xFFFFFFFF
            after = emulator.run(command(extension, 0x12), before, Frame(BASE))
            assert (after.memory[BASE], after.fpsr) == (wanted.a1, wanted.fpsr)


def test_source_exceptions(emulator):
    """Converting an operand reports what a direct operation would."""
    signaling = bytes.fromhex("7f812345")
    memory = {BASE: signaling}
    for operation in (0x00, 0x22, 0x40):
        after = emulator.run(
            command(0x4400 | operation, 0x12), machine(memory=memory), Frame(BASE)
        )
        assert (after.fp[0][:2], after.fp[0][4] & 0x40) == (b"\x7f\xff", 0x40)
        assert after.fpsr == 0x01004080
    third = struct.pack(">HHQ", 0x4001, 3, 0x3333333333333333)
    for operation in (0x00, 0x18):
        before = machine(memory={BASE: third})
        after = emulator.run(command(0x4C00 | operation, 0x12), before, Frame(BASE))
        assert after.fpsr == 0x108


def test_conversion_is_not_rounded_twice(emulator):
    """The single precision sum of two integers differs if both are rounded."""
    before = machine(fpcr=0x40, fp=registers(encode(1)))
    before.d[2] = 0x1000001
    after = emulator.run(command(0x4022, 2), before)
    assert (decode(after.fp[0]), after.fpsr) == (0x1000002, 0)


NAMES = "f eq ogt oge olt ole ogl or un ueq ugt uge ult ule ne t".split()


def holds(name, codes):
    """Evaluate a predicate on a relation chosen by the condition codes."""
    if name in ("f", "t"):
        return name == "t"
    if codes & 1:
        return name[0] == "u" or name == "ne"
    relation = "eq" if codes & 4 else "lt" if codes & 8 else "gt"
    accepted = {
        "eq": ("eq",),
        "gt": ("gt",),
        "ge": ("gt", "eq"),
        "lt": ("lt",),
        "le": ("lt", "eq"),
        "gl": ("lt", "gt"),
        "ne": ("lt", "gt"),
        "or": ("lt", "eq", "gt"),
        "ogt": ("gt",),
        "n": (),
    }
    return relation in accepted[name if name in accepted else name[1:]]


CONDITIONS = [
    (number, name, codes)
    for number, name in enumerate(NAMES + NAMES)
    for codes in range(16)
    if codes & 5 != 5  # no result is both a zero and a NaN
]


def test_branches(emulator):
    for (number, name, codes), long in itertools.product(CONDITIONS, (0, 1)):
        distance = struct.pack(">i", -70000) if long else struct.pack(">h", -300)
        code = struct.pack(">H", 0xF280 | long << 6 | number) + distance
        before = machine(fpsr=codes << 24)
        after = emulator.run(code, before, Frame(0, len(code)))
        taken = CODE + 2 + (-70000 if long else -300) & 0xFFFFFFFF
        unordered = 0x8080 if number & 0x10 and codes & 1 else 0
        expect(
            before,
            after,
            pc=taken if holds(name, codes) else CODE + len(code),
            fpsr=codes << 24 | unordered,
        )


def test_setting_bytes(emulator):
    for number, name, codes in CONDITIONS:
        before = machine(fpsr=codes << 24, memory={BASE: b"\x55"})
        value = 0xFF if holds(name, codes) else 0
        after = emulator.run(command(number, 0x5A), before)
        assert after.memory[BASE][0] == value
        assert (after.a[2], after.pc) == (BASE + 1, CODE + 4)
        after = emulator.run(command(number, 0x42), before)
        assert after.d[2] == 0x11111100 | value


def test_loops(emulator):
    code = command(0x0001, 0x4A) + struct.pack(">h", -20)
    for counter, codes, leaves in ((5, 0, False), (0, 0, True), (5, 4, True)):
        before = machine(fpsr=codes << 24)
        before.d[2] = 0x70000 | counter
        after = emulator.run(code, before, Frame(0, 6))
        wanted = 0x70000 | (counter if codes else counter - 1 & 0xFFFF)
        assert after.d[2] == wanted
        assert after.pc == (CODE + 6 if leaves else CODE + 4 - 20)


def test_conditional_traps(emulator):
    for size, words in ((0x7A, 1), (0x7B, 2), (0x7C, 0)):
        code = command(0x0001, size) + bytes(2 * words)
        frame = Frame(0, len(code))
        expect(machine(), emulator.run(code, machine(), frame), pc=CODE + len(code))
        before = machine(fpsr=0x04000000)
        after = emulator.run(code, before, frame)
        expect(before, after, vector=7, pc=CODE + len(code))
        assert (after.format, after.address) == (0x201C, CODE)


def operand(rng, kind, value):
    """Return an operand of a format near a finite extended value, and its bytes."""
    if kind in "rx":
        return value, value
    code = CODES[kind]
    if kind in "lwb":
        bits = 8 * SIZES[kind]
        number = rng.getrandbits(bits) - 2 ** (bits - 1) >> rng.randrange(bits)
        return encode(number), struct.pack(code, number)
    name = {"s": "Single", "d": "Double"}[kind]
    data, _ = narrow(decode(value), value[0] >> 7, name, TO_ZERO)
    number = struct.unpack(code, data)[0]
    return encode(Fraction(number), data[0] >> 7), data


def trap(emulator, kind, operation, source, **changes):
    """Run an operation whose source is register fp1, or memory, on fp0."""
    first, second, data = source
    before = machine(fp=registers(first, second), **changes)
    extension, ea = 1 << 10, 0
    if kind != "r":
        before.memory = {BASE: data}
        extension, ea = 0x4000 | FORMATS.index(kind) << 10, 0x12
    code = command(extension | operation, ea)
    return before, emulator.run(code, before, Frame(BASE))


ARITHMETIC = {0x20: "Div", 0x22: "Add", 0x23: "Mul", 0x28: "Sub"}


@pytest.mark.parametrize("fixed", (0, 0x40, 0x44))
@pytest.mark.parametrize("operation", ARITHMETIC)
@pytest.mark.parametrize("kind", "rxsdlwb")
def test_arithmetic_is_correctly_rounded(emulator, kind, operation, fixed):
    """Add, subtract, multiply and divide by registers and by memory."""
    rng = random.Random(f"{kind}{operation}")
    for x, y, fpcr in pairs(f"{kind}{operation}{fixed}", 600):
        source = (x, *operand(rng, kind, y))
        old = rng.choice((0, 0x0F55FF08))
        run = trap(emulator, kind, operation | fixed, source, fpcr=fpcr, fpsr=old)
        if fixed:
            fpcr = FIXED[operation | fixed][1] | fpcr & 0x30
        value, status = arithmetic(ARITHMETIC[operation], *source[:2], fpcr)
        status |= old & 0x00FF00F8
        expect(*run, fp=registers(value, source[1]), fpsr=status, fpiar=CODE)


def one_operand(x, y, fpcr):
    """Return fp0 and the status after operations on y, by operation."""
    value, sign, left = decode(y), y[0] >> 7, decode(x)
    whole = to_integer(value, TO_ZERO)
    inexact = 0 if whole == value else INEX2
    less = left < value or left == value and x[0] >> 7
    return {
        0x00: rounded(value, fpcr, sign),
        0x03: rounded(Fraction(whole), fpcr, sign, extra=inexact),
        0x18: rounded(abs(value), fpcr),
        0x1A: rounded(-value, fpcr, sign ^ 1),
        0x38: (x, (ZERO if left == value else 0) | (NEGATIVE if less else 0)),
        0x3A: (x, (0 if value else ZERO) | (NEGATIVE if sign else 0)),
    }


@pytest.mark.parametrize("kind", "rxsdlwb")
def test_one_operand_and_comparisons(emulator, kind):
    """Copy, negate, truncate and compare registers and memory."""
    rng = random.Random(kind)
    for x, y, fpcr in pairs(kind, 1200):
        source = (x, *operand(rng, kind, y))
        for code, (result, status) in one_operand(*source[:2], fpcr).items():
            before, after = trap(emulator, kind, code, source, fpcr=fpcr)
            fp = registers(result, source[1])
            expect(before, after, fp=fp, fpsr=status, fpiar=CODE)


@pytest.mark.parametrize("kind", FLOATS)
def test_stores_are_correctly_rounded(emulator, kind):
    extension = {"Single": 0x6400, "Double": 0x7400}[kind]
    size = {"Single": 4, "Double": 8}[kind]
    for x, _, fpcr in pairs(kind, 3000):
        before = machine(fpcr=fpcr, fpsr=NEGATIVE, fp=registers(x))
        before.memory = {BASE - 4: bytes(size + 8)}
        data, status = narrow(decode(x), x[0] >> 7, kind, fpcr & 0x30)
        after = emulator.run(command(extension, 0x12), before, Frame(BASE))
        memory = {BASE - 4: bytes(4) + data + bytes(4)}
        expect(before, after, memory=memory, fpsr=accrue(NEGATIVE | status), fpiar=CODE)


@pytest.mark.parametrize("name", ("FastFPU", "FastFPU-rounding"))
@pytest.mark.parametrize("kind", "lwb")
def test_integer_stores(name, kind):
    """Truncate or round, and saturate, for unnormalized operands as well."""
    emulator = Emulator(BUILD / f"{name}.elf")
    limit = 2 ** (8 * SIZES[kind] - 1)
    values = [x for x, _, _ in pairs(kind, 1500)]
    values += [
        encode(s * limit + Fraction(n, 4))
        for n in range(-9, 10)
        for s in (-2, -1, 0, 1, 2)
    ]
    values += [raw(0x3FFF + 10, n << 52, n & 1) for n in (1, 2, 3, 200, 255)]
    values += [raw(0, 1), raw(0x3FFF, 1, 1)]
    values += [raw(0x3FFF + e, 2**63 | m, 1) for e in (-2, -1, 0, 1, 9) for m in (0, 1)]
    for x, fpcr in itertools.product(values, (0, 0x10, 0x20, 0x30)):
        exact = decode(x)
        whole = to_integer(exact, fpcr if name.endswith("rounding") else TO_ZERO)
        status = 0 if whole == exact else INEX2
        if not -limit <= whole < limit:
            whole, status = (-limit if whole < 0 else limit - 1), 0x2000
        before = machine(fpsr=NEGATIVE, fpcr=fpcr, fp=registers(x))
        before.memory = {BASE - 4: bytes(12)}
        extension = 0x6000 | FORMATS.index(kind) << 10
        after = emulator.run(command(extension, 0x12), before, Frame(BASE))
        data = struct.pack(CODES[kind], whole).ljust(8, b"\0")
        memory = {BASE - 4: bytes(4) + data}
        status = accrue(NEGATIVE | status)
        expect(before, after, memory=memory, fpsr=status, fpiar=CODE)


def test_register_lists_at_an_address(emulator):
    """Lists that do not step keep the address register."""
    for ea, words, address in ((0x12, "", BASE), (0x2A, "fff0", BASE - 16)):
        for bits in (0x80, 0x01, 0xA5, 0xFF):
            chosen = [i for i in range(8) if bits << i & 0x80]
            before = machine(fp=[encode(1000 + i) for i in range(8)])
            data = b"".join(encode(-1 - i) for i in chosen)
            before.memory = {address: data}
            code = command(0xD000 | bits, ea) + bytes.fromhex(words)
            frame = Frame(address, len(code))
            fp = [encode(-1 - i) if i in chosen else x for i, x in enumerate(before.fp)]
            pc = CODE + len(code)
            expect(before, emulator.run(code, before, frame), fp=fp, pc=pc)
            code = command(0xF000 | bits, ea) + bytes.fromhex(words)
            data = b"".join(before.fp[i] for i in chosen)
            after = emulator.run(code, before, frame)
            expect(before, after, memory={address: data}, pc=pc)


def test_register_lists_on_the_user_stack(emulator):
    data = encode(5) + encode(6)
    before = machine(memory={USER_STACK - 24: bytes(24)})
    before.fp[2:4] = encode(5), encode(6)
    after = emulator.run(command(0xE00C, 0x27), before)
    lower = before.a[:7] + [USER_STACK - 24]
    expect(before, after, a=lower, memory={USER_STACK - 24: data})
    before = machine(memory={USER_STACK: data})
    after = emulator.run(command(0xD030, 0x1F), before)
    upper = before.a[:7] + [USER_STACK + 24]
    fp = before.fp[:2] + [encode(5), encode(6)] + before.fp[4:]
    expect(before, after, a=upper, fp=fp)


@pytest.mark.parametrize("dynamic", (True, False))
@pytest.mark.parametrize("word,ea", ((0xD000, 0x1A), (0xF000, 0x1A), (0xE000, 0x22)))
def test_register_lists(emulator, word, ea, dynamic):
    """Load, store upwards and store downwards every list of registers."""
    for mask in range(256):
        chosen = [i for i in range(8) if mask >> i & 1]
        bits = mask if ea == 0x22 else int(f"{mask:08b}"[::-1], 2)
        before = machine(fp=[encode(1000 + i) for i in range(8)])
        before.d[5] = bits
        a, fp = list(before.a), list(before.fp)
        a[2] += 12 * len(chosen) * (-1 if ea == 0x22 else 1)
        data = b"".join(fp[i] for i in chosen)
        address = min(a[2], BASE)
        before.memory = {address: bytes(len(data))}
        if word == 0xD000:
            data = b"".join(encode(-1 - i) for i in chosen)
            before.memory = {address: data}
            fp = [encode(-1 - i) if i in chosen else v for i, v in enumerate(fp)]
        code = command(word | (0x850 if dynamic else bits), ea)
        after = emulator.run(code, before)
        expect(before, after, a=a, fp=fp, memory={address: data})


def test_control_registers(emulator):
    values = [0xFFFFFFF0, 0x0FFFFFF8, 0x12345678]
    kept = [0xFFF0, 0x0FFFFFF8, 0x12345678]
    names = ("fpcr", "fpsr", "fpiar")
    for chosen in ((0,), (1,), (2,), (0, 1), (1, 2), (0, 2), (0, 1, 2)):
        word = 0x8000 | sum(0x1000 >> i for i in chosen)
        data = struct.pack(f">{len(chosen)}I", *(values[i] for i in chosen))
        before = machine(memory={BASE: data})
        wanted = {names[i]: kept[i] for i in chosen}
        after = emulator.run(command(word, 0x12), before)
        expect(before, after, **wanted)
        after = emulator.run(command(word, 0x3C) + data, before)
        expect(before, after, pc=CODE + 4 + len(data), **wanted)
        before = machine(memory={BASE - len(data): bytes(len(data))})
        before.fpcr, before.fpsr, before.fpiar = kept
        after = emulator.run(command(word | 0x2000, 0x22), before)
        stored_values = struct.pack(f">{len(chosen)}I", *(kept[i] for i in chosen))
        assert after.memory == {BASE - len(data): stored_values}
        assert after.a[2] == BASE - len(data)
    before = machine(fpcr=0x30)
    after = emulator.run(command(0xB000, 3), before)
    assert after.d[3] == 0x30
    before.d[3] = 0x80
    assert emulator.run(command(0x9000, 3), before).fpcr == 0x80
    before.a[3] = 0xCAFE
    assert emulator.run(command(0x8400, 0x0B), before).fpiar == 0xCAFE


@pytest.mark.parametrize("disabled", (True, False))
def test_supervisor_stack(emulator, disabled):
    """Interrupt code may push and pop through the stack holding the frame."""
    stack, frame = 0xD000, Frame(0, 4, disabled)
    data = b"".join(encode(i + 1) for i in range(8))
    before = machine(sr=SUPERVISOR, fp=[encode(i + 1) for i in range(8)])
    before.a[7], before.memory = stack, {stack - 96: bytes(96)}
    after = emulator.run(command(0xE0FF, 0x27), before, frame)
    lower = before.a[:7] + [stack - 96]
    expect(before, after, a=lower, memory={stack - 96: data})
    before = machine(sr=SUPERVISOR, memory={stack: data})
    before.a[7] = stack
    after = emulator.run(command(0xD0FF, 0x1F), before, frame)
    upper = before.a[:7] + [stack + 96]
    fp = [encode(i + 1) for i in range(8)]
    expect(before, after, a=upper, fp=fp, memory=after.memory)
    before = machine(sr=SUPERVISOR, memory={stack - 4: bytes(4)})
    before.a[7] = stack
    after = emulator.run(command(0x6400, 0x27), before, frame)
    assert after.memory == {stack - 4: stored(20, "s")}
    assert after.a[7] == stack - 4


def test_saving_and_restoring_the_state(emulator):
    code = struct.pack(">H", 0xF322)
    for in_use, kind in ((0, 0), (1, 0x6000)):
        before = machine(sr=SUPERVISOR, in_use=in_use)
        before.memory = {BASE - 12: b"x" * 12}
        after = emulator.run(code, before, Frame(0, 2))
        data = struct.pack(">III", kind, 0, 0)
        assert (after.memory, after.a[2]) == ({BASE - 12: data}, BASE - 12)
    code = struct.pack(">H", 0xF35A)
    before = machine(sr=SUPERVISOR, fpcr=0x80, fpsr=8, fpiar=4)
    before.memory = {BASE: struct.pack(">III", 0x6000, 0, 0)}
    after = emulator.run(code, before, Frame(0, 2))
    a = before.a[:2] + [BASE + 12] + before.a[3:]
    expect(before, after, pc=CODE + 2, a=a)
    before.memory = {BASE: bytes(12)}
    after = emulator.run(code, before, Frame(0, 2))
    assert after.fp == [raw(0x7FFF, 2**64 - 1)] * 8
    assert (after.fpcr, after.fpsr, after.fpiar, after.in_use) == (0, 0, 0, 0)
    before.memory = {BASE: struct.pack(">III", 0x4100, 0, 0)}
    after = emulator.run(code, before, Frame(0, 2))
    assert (after.vector, after.pc, after.format) == (14, CODE, 0x38)
    after = emulator.run(code, machine(), Frame(0, 2))
    assert (after.vector, after.pc, after.format) == (8, CODE, 0x20)


@pytest.mark.parametrize(
    "case",
    (
        (54, 0x4000, 0x22, encode(1), SIGNALING, False),
        (52, 0x2000, 0x04, encode(1), encode(-1), False),
        (53, 0x1000, 0x23, encode(2**16000), encode(2**16000), True),
        (50, 0x0400, 0x20, encode(1), encode(0), False),
        (49, 0x0200, 0x20, encode(1), encode(3), True),
    ),
)
def test_enabled_exceptions(emulator, case):
    vector, enabled, operation, left, right, replaced = case
    before = machine(fp=registers(left, right), fpcr=enabled)
    name = OPERATIONS[operation]
    operands = (left, right) if operation in TWO_OPERANDS else (right,)
    result = library([Call(name, *operands, fpcr=enabled)])[0]
    after = emulator.run(command(1 << 10 | operation), before)
    expect(
        before,
        after,
        vector=vector,
        fp=registers(result.a0 if replaced else left, right),
        fpsr=result.fpsr,
        fpiar=CODE,
    )
    assert after.format == 4 * vector
    assert after.kind == 0xE000 | vector - 48
    absolute = emulator.run(command(1 << 10 | 0x18), before)
    assert absolute.vector == (vector if right == SIGNALING else None)


def test_enabled_exception_of_a_store(emulator):
    before = machine(fp=registers(encode(0.3)), fpcr=0x200, memory={BASE: bytes(4)})
    after = emulator.run(command(0x6400, 0x12), before, Frame(BASE))
    assert (after.vector, after.format, after.address) == (49, 0x30C4, BASE)
    assert after.memory[BASE] == struct.pack(">f", 0.3)


def test_unordered_trap(emulator):
    code = struct.pack(">Hh", 0xF29E, 100)
    before = machine(fpsr=0x01000000, fpcr=0x8000)
    after = emulator.run(code, before)
    expect(before, after, vector=48, pc=CODE, fpsr=0x01008080)
    code = struct.pack(">Hh", 0xF28E, 100)
    expect(before, emulator.run(code, before), pc=CODE + 102)


def test_tracing(emulator):
    before = machine(sr=0x8000)
    after = emulator.run(command(0x001A), before)
    assert (after.vector, after.format, after.address) == (9, 0x2024, CODE)
    assert (after.pc, decode(after.fp[0])) == (CODE + 4, -20)
    before = machine(sr=0x4000)
    assert emulator.run(command(0x001A), before).vector is None
    for predicate, vector in ((0x0F, 9), (0x00, None)):
        code = struct.pack(">Hh", 0xF280 | predicate, 100)
        assert emulator.run(code, before).vector == vector


@pytest.mark.parametrize("vector", (11, 60))
def test_foreign_instructions_reach_the_previous_handler(emulator, vector):
    for code in ("f5480000", "f0000000", "f3c00000"):
        before = machine()
        frame = Frame(disabled=False, vector=vector)
        after = emulator.run(bytes.fromhex(code), before, frame)
        expect(before, after, vector=vector, pc=CODE)


def test_invalid_instructions(emulator):
    """Undefined operations and operands change no register."""
    codes = [command(op) for op in (0x05, 0x2F, 0x3F, 0x47, 0x7F, 0x2000)]
    codes += [command(0x4400, ea) for ea in (0x0A, 0x3D)]
    codes += [command(0x5400, 2), command(0x4405, 0x1A), command(0xD0FF, 2)]
    for code, disabled in itertools.product(codes, (True, False)):
        before = machine()
        after = emulator.run(code, before, Frame(disabled=disabled))
        expect(before, after, vector=11, pc=CODE)
    after = emulator.run(struct.pack(">Hh", 0xF2A0, 4), machine())
    assert (after.vector, after.pc) == (4, CODE)


def test_context_is_created_in_user_mode(emulator):
    """The first instruction of a task allocates its registers and runs again."""
    emulator.link_context(present=False)
    try:
        before = machine()
        after = emulator.run(command(0x0022), before)
        stack = USER_STACK - 4
        assert after.pc == emulator.symbols["trampoline"]
        assert after.a[7] == stack
        assert emulator.read(stack, 4) == struct.pack(">I", CODE)
        # AllocEntry() returns the prepared memory list.
        code = struct.pack(">HIH", 0x203C, NODE, 0x4E75)
        emulator.raw.mem.w_block(EXEC - 222, code)
        emulator.call("create_context")
        assert emulator.read(TASK + TASK_MEMORY, 4) == struct.pack(">I", NODE)
        assert emulator.read(CONTEXT + 60, 12) == raw(0x7FFF, 2**64 - 1)
        links = struct.unpack(">II", emulator.read(NODE, 8))
        entry = TASK + TASK_MEMORY
        assert links == (entry + 4, entry)
        assert emulator.read(entry + 8, 4) == struct.pack(">I", NODE)
        assert emulator.run(command(0x0422), before).pc == CODE + 4
    finally:
        emulator.link_context()


def test_context_behind_other_memory(emulator):
    """A list that the program added in front does not hide the context."""
    other = NODE + 0x100
    entry = TASK + TASK_MEMORY
    emulator.write(entry, other)
    emulator.write(other, NODE, entry, 0, 0)
    try:
        before = machine()
        expect(
            before,
            emulator.run(command(0x001A), before),
            fp=[encode(-20)] + before.fp[1:],
            fpsr=0x08000000,
            fpiar=CODE,
        )
    finally:
        emulator.link_context()


def test_interrupts_without_a_context(emulator):
    """Supervisor code of a task that never used the FPU gets shared registers."""
    emulator.link_context(present=False)
    try:
        before = machine(sr=SUPERVISOR)
        before.a[7] = 0xD000
        after = emulator.run(command(0x5C32), before)
        assert (after.vector, after.pc, after.fp) == (None, CODE + 4, before.fp)
    finally:
        emulator.link_context()


ATTENTION, PROCESS_CLI, CLI, CLI_MODULE = EXEC + 296, TASK + 172, 0x7800, 0x783C
# Supervisor() pushes the frame that the function at a5 returns through.
STUBS = {
    -30: "42674879000032003f3c20004ed5",
    -414: "4e75",
    -552: "203c000034004e75",
    -636: "4e75",
}


@pytest.mark.parametrize(
    "arguments,flags",
    ((b"\n", 0xB0), (b"hidden \n", 0x80), (b"HIDDEN\n", 0x80), (b"HIDE\n", 0xB0)),
)
def test_installation(emulator, arguments, flags):
    """The program takes over both vectors, stays loaded and reports an FPU."""
    memory = emulator.raw.mem
    for offset, code in STUBS.items():
        target = 0x3000 - offset // 6 * 16
        memory.w_block(EXEC + offset, struct.pack(">HI", 0x4EF9, target))
        memory.w_block(target, bytes.fromhex(code))
    memory.w_block(0x3200, bytes.fromhex("4e75"))
    memory.w_block(0x3400 - 948, bytes.fromhex("4e75"))
    memory.w_block(DATA, arguments)
    emulator.write(PROCESS_CLI, CLI >> 2)
    emulator.write(CLI_MODULE, 0x1234)
    memory.w16(ATTENTION, 0x80)
    before = emulator.read(0, 256)
    assert emulator.call("install", DATA, EXEC) == 0
    assert memory.r16(ATTENTION) == flags
    after = emulator.read(0, 256)
    changed = [n for n in range(64) if after[4 * n :][:4] != before[4 * n :][:4]]
    assert changed == [11, 60]
    entry = struct.pack(">I", emulator.symbols["trap_entry"])
    assert (after[44:48], after[240:244]) == (entry, entry)
    assert emulator.read(CLI_MODULE, 4) == bytes(4)


@pytest.mark.parametrize("flags", (0x0F, 0xF0))
def test_unsuitable_processors_are_refused(emulator, flags):
    memory = emulator.raw.mem
    memory.w_block(EXEC - 552, bytes.fromhex("70004e75"))
    memory.w16(ATTENTION, flags)
    before = emulator.read(0, 256)
    assert emulator.call("install", DATA, EXEC) == 20
    assert (emulator.read(0, 256), memory.r16(ATTENTION)) == (before, flags)


def estimate(instructions, trace):
    """Estimate a trace of two-byte instructions, given by number."""
    program = Estimator(lambda address: (2, instructions[address // 2]))
    return program.cycles([2 * n for n in trace]) - EXCEPTION


@pytest.mark.parametrize(
    "cycles,program",
    (
        (1, ("add.l D0,D1", "add.l D2,D3")),
        (2, ("add.l D0,D1", "add.l D1,D2")),
        (1, ("move.l D0,D1", "add.l D1,D2")),
        (2, ("move.l (A0),D1", "move.l (A1),D2")),
        (2, ("addx.l D0,D1", "addx.l D2,D3")),
        (4, ("adda.l D0,A1", "move.l (A1),D2")),
        (3, ("movea.l (A0),A1", "move.l (A1),D2")),
        (5, ("add.l D0,D1", "move.l (A0,D1.l*8),D2")),
        (4, ("add.l D0,D1", "move.l (A0,D1.l*4),D2")),
        (2, ("lea (4,A0),A1", "move.l (A1),D2")),
        (2 + RETURN, ("movem.l (A7)+,D0-D1", "rte")),
        (24, ("mulu.w D0,D1", "divu.w D0,D1")),
    ),
)
def test_cycle_rules(cycles, program):
    assert estimate(program, range(len(program))) == cycles


def test_branches_are_predicted_from_their_history():
    program = Estimator(lambda address: (2, ("beq $10", "moveq #0,D0")[address // 16]))
    costs = [program.cycles([0, 16]) - EXCEPTION for _ in range(3)]
    assert costs == [MISPREDICTED + 1, 1, 1]


def test_cost_of_every_form(emulator):
    rows = trapcost.measure(emulator, 4)
    assert len(rows) == len(trapcost.FORMS) + 1
    for instructions, cycles in rows:
        assert 40 < instructions < 3000 and cycles > EXCEPTION + RETURN


def test_cost_table(capsys):
    build = str(BUILD / "FastFPU.elf")
    trapcost.main([build, build, "--count", "4"])
    rows = capsys.readouterr().out.splitlines()[2:]
    assert len(rows) == len(trapcost.FORMS) + 1
    for row in rows:
        cells = row.split("|")[2:-1]
        assert cells[0] == cells[1] and cells[2] == cells[3]
