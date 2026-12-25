"""Run the trap handler of the FPU emulator on frames like those of a 68LC060."""

import struct
from dataclasses import dataclass, field
from typing import NamedTuple

import machine68k
from amitools.binfmt.elf.ELFReader import ELFReader

R_68K_32 = 1
VECTOR_TABLE = 0
EXEC, TASK, NODE, CONTEXT = 0x4000, 0x5000, 0x5800, 0x6000
CODE, DATA, USER_STACK, SYSTEM_STACK = 0x8000, 0x9000, 0xC000, 0xE000
PROGRAM = 0x10000
THIS_TASK, TASK_MEMORY = 276, 74
IN_USE, FPCR, FPSR, FPIAR, REGISTERS = 44, 48, 52, 56, 60
CYCLES = 2_000_000
VECTORS = 0x7000


class Finished(Exception):
    """The handler has left through a vector or by returning."""


class Frame(NamedTuple):
    """The exception frame of a disabled FPU, or of an unknown instruction."""

    address: int = 0
    length: int = 4
    disabled: bool = True
    vector: int = 11


@dataclass
class Machine:  # pylint: disable=too-many-instance-attributes
    """The programmer's model before or after an instruction."""

    d: list = field(default_factory=lambda: [0] * 8)
    a: list = field(default_factory=lambda: [0] * 7 + [USER_STACK])
    sr: int = 0
    fp: list = field(default_factory=lambda: [bytes(12)] * 8)
    fpcr: int = 0
    fpsr: int = 0
    fpiar: int = 0
    pc: int = 0
    memory: dict = field(default_factory=dict)
    in_use: int = 1
    kind: int = 0x6000
    vector: int | None = None
    format: int = 0
    address: int = 0
    instructions: int = 0


class Emulator:
    """The handler, loaded next to the Exec structures that it consults."""

    def __init__(self, path):
        self.raw = machine68k.Machine(machine68k.CPUType.M68040, 1024)
        with open(path, "rb") as stream:
            image = ELFReader().load(stream)
        text = next(s for s in image.sections if s.name_str == b".text")
        self.symbols = {
            s.name_str.decode(): PROGRAM + s.value
            for s in text.get_symbols()
            if s.name_str
        }
        code = bytearray(text.data)
        for reloc in text.get_rela():
            if reloc.type_ == R_68K_32:
                value = struct.unpack_from(">I", code, reloc.offset)[0]
                struct.pack_into(">I", code, reloc.offset, value + PROGRAM)
        self.raw.mem.w_block(PROGRAM, bytes(code))
        self.trace, self.final, self.user_stack = [], [], 0
        self.vectors = {VECTORS + 16 * n: n for n in range(64)}
        self.stops = {*self.vectors, self.symbols["trap_return"]}
        self.raw.cpu.set_instr_hook_callback(self.step)
        self.write(self.symbols["sysbase"], EXEC)
        self.write(self.symbols["previous_line_f"], VECTORS + 16 * 11)
        self.write(self.symbols["previous_unimplemented_ea"], VECTORS + 16 * 60)
        self.raw.mem.w_block(VECTOR_TABLE, struct.pack(">64I", *self.vectors))
        self.link_context()

    def step(self, address):
        self.trace.append(address)
        if address in self.stops:
            cpu, registers = self.raw.cpu, machine68k.Register
            values = [cpu.r_reg(registers(number)) for number in range(16)]
            self.final = [value & 0xFFFFFFFF for value in values]
            self.user_stack = cpu.r_usp()
            raise Finished

    def write(self, address, *longs):
        self.raw.mem.w_block(address, struct.pack(f">{len(longs)}I", *longs))

    def read(self, address, size):
        return bytes(self.raw.mem.r_block(address, size))

    def link_context(self, present=True):
        """Give the running task a context, or an empty memory list."""
        self.write(EXEC + THIS_TASK, TASK)
        entry = TASK + TASK_MEMORY
        head = NODE if present else entry + 4
        self.write(entry, head, 0, head)
        name = self.symbols["context_name"]
        self.raw.mem.w_block(
            NODE, struct.pack(">IIHIHII", entry + 4, entry, 0, name, 1, CONTEXT, 156)
        )

    def prepare(self, before):
        """Store the FPU registers of a machine in the context of the task."""
        self.raw.mem.w_block(CONTEXT, bytes(FPCR))
        self.write(CONTEXT + 32, before.kind)
        self.raw.mem.w8(CONTEXT + IN_USE, before.in_use)
        self.write(CONTEXT + FPCR, before.fpcr, before.fpsr, before.fpiar)
        self.raw.mem.w_block(CONTEXT + REGISTERS, b"".join(before.fp))

    def start(self, address, before, stack=SYSTEM_STACK):
        """Execute from an address until the program stops."""
        cpu = self.raw.cpu
        cpu.w_sr(0x2700)
        cpu.w_isp(stack)
        cpu.w_reg(machine68k.Register.A7, stack)
        for number, value in enumerate(before.d + before.a[:7]):
            cpu.w_reg(machine68k.Register(number), value)
        cpu.w_usp(before.a[7])
        cpu.w_pc(address)
        self.trace.clear()
        try:
            self.raw.execute(CYCLES)
        except Finished:
            return
        raise RuntimeError(f"lost at {self.trace[-1]:#x}")

    def run(self, code, before, frame=Frame()):
        """Trap on an instruction and return the state after the handler."""
        mem = self.raw.mem
        mem.w_block(CODE, code)
        for address, data in before.memory.items():
            mem.w_block(address, data)
        self.prepare(before)
        supervisor = bool(before.sr & 0x2000)
        stack = before.a[7] if supervisor else SYSTEM_STACK
        offset = 4 * frame.vector
        if frame.disabled:
            following = CODE + frame.length
            layout = (following, 0x4000 | offset, frame.address, CODE)
            packed = struct.pack(">HIHII", before.sr, *layout)
        else:
            packed = struct.pack(">HIH", before.sr, CODE, offset)
        mem.w_block(stack - len(packed), packed)
        self.start(self.symbols["trap_entry"], before, stack - len(packed))
        return self.result(before, supervisor)

    def call(self, name, *arguments):
        """Call a function of the program and return d0."""
        stack = SYSTEM_STACK - 4 - 4 * len(arguments)
        self.write(stack, VECTORS, *arguments)
        self.start(self.symbols[name], Machine(), stack)
        return self.final[0]

    def result(self, before, supervisor):
        values = self.final
        status, following, form, address = struct.unpack(
            ">HIHI", self.read(values[15], 12)
        )
        values[15] += {0: 8, 2: 12, 3: 12, 4: 16}[form >> 12]
        assert supervisor or values[15] == SYSTEM_STACK
        if not supervisor:
            values[15] = self.user_stack
        data = self.read(CONTEXT + FPCR, REGISTERS + 96 - FPCR)
        return Machine(
            d=values[:8],
            a=values[8:],
            fp=[data[12 + 12 * i : 24 + 12 * i] for i in range(8)],
            fpcr=int.from_bytes(data[:4]),
            fpsr=int.from_bytes(data[4:8]),
            fpiar=int.from_bytes(data[8:12]),
            sr=status,
            pc=following,
            vector=self.vectors.get(self.trace[-1]),
            format=form,
            address=address,
            kind=int.from_bytes(self.read(CONTEXT + 32, 4)),
            memory={a: self.read(a, len(b)) for a, b in before.memory.items()},
            in_use=self.raw.mem.r8(CONTEXT + IN_USE),
            instructions=len(self.trace),
        )
