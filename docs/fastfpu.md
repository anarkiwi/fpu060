# FastFPU

`FastFPU` is a clean-room FPU emulator for 68LC060 systems. It replaces the SoftIEEE exception handler as well as `softieee.library`. It is based on the Motorola manuals, the published Exec interfaces and black-box behaviour. It contains no vendor code.

## Use

1. Run `make build` and copy `build/FastFPU` to `C:`.
2. Rename `LIBS:softieee.library`, so that `680x0.library` does not start the vendor emulator.
3. Add `C:FastFPU` after `SetPatch` in `S:Startup-Sequence` and reboot.

Undo steps 2 and 3 to go back. If a system does not start, boot without a startup sequence from the early startup menu first.

Storing a floating-point register as an integer drops the fraction, as with SoftIEEE. A real FPU rounds by the FPCR mode, to nearest by default. Copy `build/FastFPU-rounding` as `C:FastFPU` to get that.

[amirebound](https://github.com/anarkiwi/amirebound) does these steps in a flash image with `FAST_FPU=1`, and with `ROUND_INTEGERS=1` for rounding.

`FastFPU` reports a 68881 and 68882 in `AttnFlags`. `FastFPU HIDDEN` leaves the flags alone. It refuses to start without a 68060 family CPU or when an FPU is already reported.

## Design

- `handler.S` handles the common instructions. One jump selects the operand by class, format and addressing mode, a second one the operation. The source operand stays in registers in between.
- `emulator.c` handles everything else: `fmovem` with run-time lists or several control registers, conditional instructions other than branches, `fsave` and `frestore`, enabled exceptions, tracing and the remaining 68020 addressing modes.
- `basic.S` and `softieee.c` are the arithmetic of the [library](softieee.md). The handler assembles the fast paths of `basic.S` without their function calls.
- `traps.py` runs the handler in tests on frames like those of a 68LC060.

Each task gets its own FPU registers when it first uses the FPU. They are in the memory list of the task, so Exec frees them when the task ends. Exec is not patched.

## Speed

These are timed loops of 200,000 iterations with extended operands in a patched FS-UAE, less the loop overhead. The emulator is not cycle accurate, so treat the ratios as estimates for real hardware.

| Instruction | Speedup over SoftIEEE |
|---|--:|
| `fcmp` | 7.5 |
| `fintrz` | 6.5 |
| `fadd` | 6.3 |
| `fdiv` | 5.1 |
| `fmul` | 5.0 |
| `fmove.s` to memory | 4.4 |
| `fmove.l` to a data register | 3.5 |
| `fsqrt` | 3.0 |
| `fsin` | 2.8 |

Compare the cost of whole traps between builds with

```sh
make build
python -m softieee.trapcost REFERENCE.elf build/FastFPU.elf
```

`trapcost.py` runs each instruction with random operands. It counts instructions and estimates 68060 cycles from the rules in section 10 of the MC68060 User's Manual: pairing, address register stalls, execution times and mispredicted branches. The estimate includes the exception and `rte`. It omits cache misses, misaligned operands, instruction fetch, pipeline synchronization and the capacity of the branch cache, so real hardware is slower. The last row weights the instructions by a static mix of FPU code.

| Instruction | Instructions | Estimated cycles |
|---|--:|--:|
| `fmove.x fp1,fp0` | 84 | 125 |
| `fmove.s (a0)+,fp0` | 100 | 131 |
| `fmove.s (d16,a0),fp0` | 94 | 129 |
| `fmove.d (d16,a0),fp0` | 100 | 132 |
| `fmove.l d1,fp0` | 96 | 140 |
| `fmove.x (a0),fp0` | 84 | 125 |
| `fmove.s fp0,(a0)+` | 94 | 128 |
| `fmove.d fp0,(d16,a0)` | 96 | 130 |
| `fmove.l fp0,d1` | 91 | 126 |
| `fmul.x fp1,fp0` | 202 | 234 |
| `fmul.x fp1,fp0` (singles) | 128 | 160 |
| `fmul.s (a0),fp0` | 164 | 192 |
| `fmul.d (a0),fp0` | 217 | 240 |
| `fadd.x fp1,fp0` | 120 | 166 |
| `fadd.s (a0),fp0` | 130 | 170 |
| `fsub.x fp1,fp0` | 121 | 164 |
| `fsub.s (a0),fp0` | 131 | 168 |
| `fintrz.x fp1,fp0` | 106 | 141 |
| `fdiv.x fp1,fp0` | 238 | 361 |
| `fdiv.s (a0),fp0` | 195 | 304 |
| `fcmp.x fp1,fp0` | 87 | 131 |
| `fcmp.s (a0),fp0` | 94 | 135 |
| `fblt.w` | 53 | 97 |
| `fneg.x fp1,fp0` | 85 | 125 |
| `fabs.x fp1,fp0` | 85 | 125 |
| `fsqrt.x fp1,fp0` | 546 | 739 |
| `fsin.x fp1,fp0` | 2031 | 2424 |
| `fetox.x fp1,fp0` | 1104 | 1410 |
| `flogn.x fp1,fp0` | 1335 | 1616 |
| `fmovem.x fp2-fp4,-(sp)` | 96 | 174 |
| `fmovem.x (sp)+,fp2-fp4` | 91 | 170 |
| `fmove.l fpcr,d1` | 56 | 104 |
| `fmove.l d1,fpcr` | 58 | 104 |
| Static mix | 126 | 167 |

## Limits

- It has not been tested on a physical 68LC060.
- Instructions are emulated in supervisor mode. Interrupts stay enabled, but tasks are not switched during an instruction. The elementary functions take longest.
- Supervisor code that uses the FPU in a task without FPU registers shares one set of registers.
- MuRedox needs `softieee.resource` and does not work with it.
- MuForce attributes an invalid access by an FPU instruction to the emulator.
- Unpatched FS-UAE 3.1.66 builds the wrong exception frame for a 68LC060 and does not trap FPU stores to data registers. See [the library notes](softieee.md#speed).
