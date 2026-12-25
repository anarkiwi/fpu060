"""Estimate 68060 cycles of instruction traces from the rules of the user manual.

The model covers section 10 of the MC68060 User's Manual: superscalar pairing,
change/use stalls of address registers, execution times and branch costs. Each
conditional branch has a two-bit predictor, as the manual does not describe the
real one. Cache misses, misaligned operands, instruction fetch, pipeline
synchronization and exhaustion of the branch cache are not modelled.
"""

import re
from collections import defaultdict
from functools import cached_property

EXCEPTION, RETURN = 19, 17
MISPREDICTED = 7
SLOW_REGISTER, SLOW_INDEX, LOADED_ADDRESS = 2, 3, 1
PRIMARY_ONLY = re.compile(
    r"(addx|subx|negx|b(chg|clr|set|tst|f\w+)|div|mul|exg|swap|rox|movem|pea|"
    r"jmp|jsr|bsr|rt|unlk|db|movec|abcd|sbcd|nbcd|tas|cas|chk|pack|unpk)"
)
CYCLES = (
    (r"mul", 2),
    (r"div[su]\.w", 22),
    (r"div", 38),
    (r"bfffo", 9),
    (r"bf(tst|ext|ins)", 6),
    (r"bf", 8),
    (r"rte", RETURN),
    (r"rt", 7),
    (r"movec", 12),
    (r"db", 2),
)
BRANCHES = "bcc bcs beq bge bgt bhi ble bls blt bmi bne bpl bvc bvs".split()
REGISTER = re.compile(r"\b([DA][0-7])\b")
STEPPED = re.compile(r"-?\(A\d\)\+?")
INDEX = re.compile(r"\b([DA][0-7])\.([wl])(?:\*(\d))?")
IMMEDIATE_MEMORY = "addi andi cmpi eori ori subi bchg bclr bset btst".split()


def split(text):
    """Separate the operands of an instruction."""
    return [x.strip() for x in re.split(r",(?![^()]*\))", text) if x.strip()]


def registers(text):
    """Expand a register list."""
    found = set()
    for first, last in re.findall(r"([DA]\d)(?:-[DA](\d))?", text):
        stop = int(last or first[1])
        found |= {f"{first[0]}{n}" for n in range(int(first[1]), stop + 1)}
    return found


class Instruction:  # pylint: disable=too-many-instance-attributes
    """The resources that a disassembled instruction needs."""

    def __init__(self, text):
        text = text.split(";")[0].strip()
        self.name, _, rest = text.partition(" ")
        self.stem, _, self.size = self.name.partition(".")
        self.operands = split(rest)
        self.memory = [x for x in self.operands if "(" in x or x.startswith("$")]
        self.conditional = self.stem in BRANCHES
        self.unconditional = self.stem == "bra" or (
            self.stem in ("jmp", "jsr", "bsr") and not re.search("[AD][0-7]", rest)
        )
        if self.conditional or self.stem in ("bra", "bsr", "jmp", "jsr", "lea", "pea"):
            self.memory = []
        self.bases, self.indexes, self.stepped = set(), set(), set()
        for operand in self.operands:
            if "(" not in operand:
                continue
            for register, size, scale in INDEX.findall(operand):
                fast = size == "l" and scale in ("", "1", "4")
                self.indexes.add((register, fast))
            plain = INDEX.sub("", operand)
            self.bases |= set(REGISTER.findall(plain))
            if operand[0] == "-" or operand[-1] == "+":
                self.stepped |= set(REGISTER.findall(plain))

    @cached_property
    def target(self):
        """The registers that the execution stage changes."""
        if not self.operands or self.stem in ("cmp", "cmpi", "cmpa", "tst", "btst"):
            return set()
        if self.stem == "movem":
            return registers(self.operands[1]) if "(" in self.operands[0] else set()
        chosen = self.operands if self.stem == "exg" else self.operands[-1:]
        return {x for x in chosen if REGISTER.fullmatch(x)}

    @cached_property
    def sources(self):
        """The registers that the execution stage reads."""
        plain = [x for x in self.operands if REGISTER.fullmatch(x)]
        replaced = self.stem in ("move", "movea", "moveq", "lea", "clr")
        return set(plain[:-1] if replaced and self.target else plain)

    @cached_property
    def load(self):
        """True for a long move to a register, whose result is forwarded."""
        return self.stem in ("move", "movea") and self.size == "l" and bool(self.target)

    @cached_property
    def immediate(self):
        return self.stem in ("lea", "moveq", "clr") or (
            self.load and self.operands[0].startswith("#")
        )

    @cached_property
    def primary(self):
        """True if the instruction never uses the secondary pipeline."""
        system = "USP" in self.operands or "CCR" in self.operands or "SR" in self.name
        dynamic = self.stem in ("bchg", "bclr", "bset", "btst")
        until_last = dynamic and self.operands[0].startswith("#")
        return bool(system or PRIMARY_ONLY.match(self.stem) and not until_last)

    @cached_property
    def multiple(self):
        """True if only the last cycle can be shared."""
        if self.stem in ("bchg", "bclr", "bset", "btst"):
            return True
        both = self.stem == "move" and len(self.memory) == 2
        constant = self.memory and self.operands[0].startswith("#")
        simple = constant and STEPPED.fullmatch(self.operands[-1])
        quick = self.stem in ("addq", "subq")
        return bool(
            both or constant and not quick and (self.stem == "move" or not simple)
        )

    @cached_property
    def cycles(self):
        for pattern, count in CYCLES:
            if re.match(pattern, self.name):
                return count
        if self.stem in ("jmp", "jsr", "bsr"):
            return self.stem != "jmp" if self.unconditional else 5
        if self.stem == "movem":
            return len(registers(self.operands["(" in self.operands[0]]))
        if self.stem == "move" and "USP" in self.operands[1:]:
            return 2
        displaced = self.memory and not STEPPED.fullmatch(self.operands[-1])
        constant = displaced and self.operands[0].startswith("#")
        slow = constant and self.stem in ("move", *IMMEDIATE_MEMORY)
        return 2 if slow or len(self.memory) == 2 else 1

    def follows(self, first):
        """Return whether the secondary pipeline can run this after first."""
        if self.primary or self.multiple or self.conditional or self.unconditional:
            return False
        if first.primary or (first.memory and self.memory):
            return False
        if any("PC" in x for x in self.operands):
            return False
        changed = first.target | first.stepped
        if changed & (self.bases | {name for name, _ in self.indexes}):
            return False
        conflict = first.target & self.sources
        stores = self.stem == "move" and self.size == "l" and self.memory
        forwarded = first.load or (stores and first.size == "l")
        return not conflict or bool(forwarded)


class Estimator:
    """Accumulates branch history over the traces of one program."""

    def __init__(self, disassemble):
        self.disassemble = disassemble
        self.decoded = {}
        self.history = defaultdict(lambda: 1)

    def decode(self, address):
        if address not in self.decoded:
            length, text = self.disassemble(address)
            self.decoded[address] = address + length, Instruction(text)
        return self.decoded[address]

    def branch(self, address, taken):
        """Return the cycles of a conditional branch and learn its direction."""
        state = self.history[address]
        self.history[address] = min(state + 1, 3) if taken else max(state - 1, 0)
        if (state > 1) != taken:
            return MISPREDICTED
        return 0 if taken else 1

    def cycles(self, trace):
        """Return the estimated duration of a trace that starts in a trap."""
        time, ready = EXCEPTION, defaultdict(int)
        position = 0
        while position < len(trace):
            address = trace[position]
            following, first = self.decode(address)
            position += 1
            start = max([time] + self.waits(first, ready))
            if first.conditional:
                taken = position < len(trace) and trace[position] != following
                cost = self.branch(address, taken)
                shared = cost == 1
            else:
                cost, shared = first.cycles, not first.unconditional
            time = start + cost
            self.finish(first, time, ready)
            if not shared or position == len(trace):
                continue
            _, second = self.decode(trace[position])
            if (
                second.follows(first)
                and max(self.waits(second, ready), default=0) < time
            ):
                self.finish(second, time, ready)
                position += 1
        return time

    @staticmethod
    def waits(instruction, ready):
        """Return when the registers used for addresses are available."""
        times = [ready[name, "base"] for name in instruction.bases]
        for name, fast in instruction.indexes:
            times.append(ready[name, "base" if fast else "index"])
        return times

    @staticmethod
    def finish(instruction, time, ready):
        delay = LOADED_ADDRESS if instruction.load and instruction.memory else None
        for name in instruction.target:
            base = 0 if instruction.immediate else SLOW_REGISTER
            if delay and name[0] == "A":
                base = delay
            index = 0 if instruction.immediate else SLOW_INDEX
            ready[name, "base"], ready[name, "index"] = time + base, time + index
        for name in instruction.stepped - instruction.target:
            ready[name, "base"] = ready[name, "index"] = time
