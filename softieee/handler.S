| Trap entry of the FPU emulator for the 68LC060.
|
| The saved state on the supervisor stack is d0-d7, a0-a6, a slot for a7 and
| the exception frame. Common instructions of user programs finish here and
| everything else is left to emulate() in emulator.c.
|
| Decoding ends in one jump for the class, format and addressing mode and one
| for the operation. Both continue at completed or finished instead of
| returning, since returns are not predicted. The state is on top of the stack
| there after a trap. Otherwise a return address is, for execute() and the paths
| that have work left after an operation.
#define TRAP
	.equ	SLOT, 60
	.equ	STATUS, 64
	.equ	NEXT, 66
	.equ	FORMAT, 70
	.equ	ADDRESS, 72
	.equ	FAULT, 76
	.equ	STATE_LONGS, 20
	.equ	GAP, 112
	.equ	DISABLED_FRAME, 0x402c
	.equ	SLOW_STATUS, 0xe000

	.equ	ThisTask, 276
	.equ	tc_MemEntry, 74
	.equ	ln_Name, 10
	.equ	ml_Address, 16

	.equ	IN_USE, 44
	.equ	FPCR, 48
	.equ	ENABLED, FPCR+2
	.equ	FPIAR, 56
	.equ	REGISTERS, 60
	.equ	USER_CONTROL, 0xfff0

	.globl	trap_entry, trap_return, execute, trampoline

#include "basic.S"

	.balign	16
trap_entry:
	lea	-4(%sp),%sp
	movem.l	%d0-%d7/%a0-%a6,-(%sp)
	move.l	sysbase,%a0
	move.l	%sp,%a5
	move.l	FAULT(%sp),%a2
	moveq	#0,%d7
	move.l	ThisTask(%a0),%a0
	moveq	#0,%d0
	move.w	STATUS(%sp),%d2
	and.l	#SLOW_STATUS,%d2
	move.l	tc_MemEntry(%a0),%d3
	jbeq	slow
	move.w	(%a2),%d0
	move.l	%d3,%a0
	move.w	2(%a2),%d7
	sub.w	#0xf200,%d0
	move.w	FORMAT(%sp),%d3
	sub.w	#DISABLED_FRAME,%d3
	move.l	ln_Name(%a0),%d4
	or.w	%d3,%d2
	sub.l	#context_name,%d4
	or.l	%d4,%d2
	jbne	slow
	move.l	ml_Address(%a0),%a6
	move.l	%usp,%a1
	tst.b	ENABLED(%a6)
	jbne	slow
	move.l	%a1,SLOT(%sp)

| Emulate the instruction at a2 with the state a5 and context a6. The opcode
| less 0xf200 is in d0 and the next word in d7. The next program counter and, for
| modes with extension words, the address are in the frame.
dispatch:
	move.l	%d7,%d1
	cmp.w	#0x40,%d0
	jbcc	branch
	lsr.l	#7,%d1
	moveq	#7,%d2
	move.l	%d0,%d3
	and.l	%d1,%d2
	lsr.l	#3,%d3
	and.l	#0x1f8,%d1
	move.l	#classes,%a1
	or.l	%d1,%d3
	and.l	#0x7f,%d7
	move.l	%d1,%d4
	move.l	#operations,%a3
	lea	REGISTERS(%a6,%d2.l*8),%a0
	lsr.l	#1,%d4
	lea	(%a0,%d2.l*4),%a0
	move.l	(%a1,%d3.l*4),%a1
	move.l	(%a3,%d7.l*4),%a3
	jmp	(%a1)

| An arithmetic instruction is done.
	.balign	16
completed:
	move.l	%a2,FPIAR(%a6)
| So is one that does not set FPIAR.
finished:
	st	IN_USE(%a6)
	cmp.l	%a5,%sp
	jbne	1f
leave:
	movem.l	(%sp)+,%d0-%d7/%a0-%a6
	addq.l	#4,%sp
trap_return:
	rte
1:	moveq	#0,%d0
	rts

unhandled:
	cmp.l	%a5,%sp
	jbeq	slow
	moveq	#-1,%d0
	rts

| Work on a copy, so that a supervisor program can push registers.
slow:	lea	STATE_LONGS*4(%sp),%a0
	lea	-GAP(%sp),%sp
	lea	STATE_LONGS*4(%sp),%a1
	moveq	#STATE_LONGS-1,%d0
1:	move.l	-(%a0),-(%a1)
	dbf	%d0,1b
	move.l	%sp,-(%sp)
	jbsr	emulate
	move.l	%d0,%sp
	movem.l	(%sp)+,%d0-%d7/%a0-%a6
	rts

| int execute(state *, context *): return zero if the instruction is valid.
execute:
	movem.l	%d2-%d7/%a2-%a6,-(%sp)
	movem.l	48(%sp),%a5-%a6
	move.l	FAULT(%a5),%a2
	moveq	#0,%d0
	moveq	#0,%d7
	move.w	(%a2),%d0
	move.w	2(%a2),%d7
	sub.w	#0xf200,%d0
	jbsr	dispatch
	movem.l	(%sp)+,%d2-%d7/%a2-%a6
	rts

| Allocate a context in user mode, then run the trapped instruction again.
trampoline:
	movem.l	%d0-%d1/%a0-%a1/%a6,-(%sp)
	move.w	%ccr,-(%sp)
	jbsr	create_context
	move.w	(%sp)+,%ccr
	movem.l	(%sp)+,%d0-%d1/%a0-%a1/%a6
	rts

| Operands. Each routine leaves the address of the operand in a1 and continues
| at target. The mode and register in d0 select the saved register.
	.equ	MODE, 32

| d1 = the distance between operands of a size; bytes on the stack are padded.
	.macro	step_size size, mode
	moveq	#\size,%d1
	.if	\size == 1
	cmp.w	#\mode*8+7,%d0
	seq	%d1
	neg.b	%d1
	addq.b	#1,%d1
	.endif
	.endm

| An undefined operation is found before it can change a register.
	.macro	addresses prefix, size, target, checked
\prefix\()_indirect:
	move.l	32-2*MODE(%a5,%d0.l*4),%a1
	jra	\target
	.if	\checked
\prefix\()_invalid:
	jra	unhandled
	.endif
\prefix\()_increment:
	.if	\checked
	cmp.l	#unhandled,%a3
	jbeq	\prefix\()_invalid
	.endif
	step_size \size, 3
	move.l	32-3*MODE(%a5,%d0.l*4),%a1
	add.l	%a1,%d1
	move.l	%d1,32-3*MODE(%a5,%d0.l*4)
	cmp.w	#3*8+7,%d0
	jbne	\target
	jra	\prefix\()_stack
\prefix\()_decrement:
	.if	\checked
	cmp.l	#unhandled,%a3
	jbeq	\prefix\()_invalid
	.endif
	step_size \size, 4
	move.l	32-4*MODE(%a5,%d0.l*4),%a1
	sub.l	%d1,%a1
	move.l	%a1,32-4*MODE(%a5,%d0.l*4)
	cmp.w	#4*8+7,%d0
	jbne	\target
	move.l	%a1,%d1
\prefix\()_stack:
	cmp.l	%a5,%sp
	jbne	\target
	move.l	%d1,%a4
	move.l	%a4,%usp
	jra	\target
\prefix\()_absolute:
	cmp.w	#7*8+4,%d0
	.if	\checked
	jbcs	\prefix\()_extended
	jbne	unhandled
	lea	4(%a2),%a1
	.if	\size == 1
	addq.l	#1,%a1
	.endif
	jra	\target
	.else
	jbcc	unhandled
	.endif
\prefix\()_extended:
	move.l	ADDRESS(%a5),%a1
	jra	\target
	.endm

	.macro	data prefix, offset, target
\prefix\()_data:
	lea	\offset(%a5,%d0.l*4),%a1
	jra	\target
	.endm

	.irp	operand, load, store
	data	\operand\()_long, 0, \operand\()_long_at
	data	\operand\()_single, 0, \operand\()_single_at
	data	\operand\()_word, 2, \operand\()_word_at
	data	\operand\()_byte, 3, \operand\()_byte_at
	.endr
	.equ	load_extended_data, unhandled
	.equ	load_packed_data, unhandled
	.equ	load_double_data, unhandled
	.equ	store_extended_data, unhandled
	.equ	store_packed_data, unhandled
	.equ	store_double_data, unhandled

	.macro	both operand, size
	.balign	16
	addresses load_\operand, \size, load_\operand\()_at, 1
	addresses store_\operand, \size, store_\operand\()_at, 0
	.endm
	both	single, 4
	both	double, 8
	both	long, 4
	both	extended, 12
	both	word, 2
	both	byte, 1
	both	packed, 12

| Load the source for the operation at a3 into d5, d2 and d3. The number of a
| source register is in d1, times eight, and in d4, times four.
	.balign	16
from_register:
	lea	REGISTERS(%a6,%d1.l),%a1
	lea	(%a1,%d4.l),%a1
load_extended_at:
	move.l	(%a1),%d5
	move.l	4(%a1),%d2
	move.l	8(%a1),%d3
	jmp	(%a3)

	.balign	16
load_single_at:
	move.l	(%a1),%d2
	moveq	#0,%d3
	move.l	%d2,%d5
	move.l	%d2,%d6
	asr.l	#7,%d5
	add.l	%d6,%d6
	and.l	#0x80ff0000,%d5
	sub.l	#0x01000000,%d6
	add.l	#0x3f800000,%d5
	cmp.l	#0xfe000000,%d6
	jbcc	1f
	lsl.l	#8,%d2
	or.l	#SIGN,%d2
	jmp	(%a3)
1:	move.l	%d2,%d5
	moveq	#1,%d1
	add.l	%d2,%d2
	jbne	convert
	jmp	(%a3)

	.balign	16
load_double_at:
	move.l	(%a1),%d2
	moveq	#11,%d1
	move.l	4(%a1),%d3
	move.l	%d2,%d5
	move.l	%d2,%d6
	asr.l	#4,%d5
	add.l	%d6,%d6
	and.l	#0x87ff0000,%d5
	sub.l	#0x00200000,%d6
	add.l	#0x3c000000,%d5
	cmp.l	#0xffc00000,%d6
	jbcc	1f
	lsl.l	%d1,%d2
	rol.l	%d1,%d3
	or.l	#SIGN,%d2
	move.l	%d3,%d4
	and.l	#0x7ff,%d4
	eor.l	%d4,%d3
	or.l	%d4,%d2
	jmp	(%a3)
1:	move.l	%d2,%d5
	moveq	#5,%d1
	add.l	%d2,%d2
	or.l	%d3,%d2
	jbne	convert
	jmp	(%a3)

	.balign	16
load_long_at:
	move.l	(%a1),%d2
load_integer:
	move.l	%d2,%d5
	move.l	%d2,%d3
	add.l	%d3,%d3
	subx.l	%d3,%d3
	eor.l	%d3,%d2
	and.l	#SIGN,%d5
	sub.l	%d3,%d2
	jbeq	1f
	bfffo	%d2{#0:#32},%d6
	add.l	#0x401e0000,%d5
	lsl.l	%d6,%d2
	swap	%d6
	moveq	#0,%d3
	sub.l	%d6,%d5
1:	jmp	(%a3)
load_word_at:
	move.w	(%a1),%d2
	ext.l	%d2
	jra	load_integer
load_byte_at:
	move.b	(%a1),%d2
	extb.l	%d2
	jra	load_integer

| Convert the special value at a1 in format d1. The conversion is exact, so the
| operation rounds and reports its exceptions.
convert:
	cmp.l	#unhandled,%a3
	jbeq	unhandled
	move.b	ROUNDING(%a6),%d4
	clr.b	ROUNDING(%a6)
	jbsr	load_portably
	move.w	FPSR+2(%a6),%d1
	and.w	#0x4000,%d1
	jbne	1f
	jmp	(%a3)
| The library has quieted the NaN, so restore the exception afterwards.
1:	jbsr	operate
	or.w	#0x4080,FPSR+2(%a6)
	jra	completed

operate:
	jmp	(%a3)

| Load the source in format d1 with GenericToExt(), then set ROUNDING to d4.
load_portably:
	move.l	%a0,%d6
	move.l	%a1,%a0
	lea	-12(%sp),%sp
	move.l	%sp,%a1
	move.l	%d1,%d0
	call_portable GenericToExt
	lea	20(%sp),%sp
	move.l	%d6,%a0
	move.l	(%sp)+,%d5
	move.l	(%sp)+,%d2
	move.l	(%sp)+,%d3
	move.b	%d4,ROUNDING(%a6)
	rts

| Decimal conversions round and report it as INEX1.
load_packed_at:
	cmp.l	#unhandled,%a3
	jbeq	unhandled
	move.b	ROUNDING(%a6),%d4
	moveq	#3,%d1
	tst.w	%d7
	jbeq	1f
	and.b	#0x30,ROUNDING(%a6)
1:	jbsr	load_portably
	move.w	FPSR+2(%a6),%d1
	and.l	#0x7f00,%d1
	btst	#9,%d1
	jbeq	1f
	eor.w	#0x300,%d1
1:	move.l	%d1,-(%sp)
	jbsr	operate
	move.l	(%sp)+,%d1
	or.w	%d1,FPSR+2(%a6)
	jra	completed

constant:
	tst.w	%d0
	jbne	unhandled
	move.l	%d7,%d0
	call_portable ExtMoveCR
	lea	20(%sp),%sp
	jra	completed

| Store the register at a0 at a1.
	.macro	load_stored
	move.l	(%a0),%d5
	move.l	4(%a0),%d2
	move.l	8(%a0),%d3
	.endm

	.balign	16
store_single_at:
	load_stored
	jra	ExtToSingle_core
store_double_at:
	load_stored
	jra	ExtToDouble_core

store_extended_at:
	load_stored
	move.l	%d5,%d6
	moveq	#2,%d0
	add.l	%d6,%d6
	clr.w	%d5
	cmp.l	#EXPONENT*2,%d6
	jbcc	store_portably
	move.l	%d5,(%a1)
	and.l	#CONVERSION_KEPT,FPSR(%a6)
	move.l	%d2,4(%a1)
	move.l	%d3,8(%a1)
	jra	completed

| Round the normalized value d5, d2, d3 with d4 fraction bits in d2 to the
| integer d0. The fraction moves to d6, with bit 0 set for any lower bits, and
| the mode decides what to add to it so that it carries into the integer.
	.macro	round_integer bits, overflow
	moveq	#32,%d0
	move.l	%d2,%d6
	sub.l	%d4,%d0
	jble	.Lsmall\@
	lsr.l	%d4,%d2
	lsl.l	%d0,%d6
.Lsticky\@:
	tst.l	%d3
	jbeq	.Lmode\@
	or.b	#1,%d6
.Lmode\@:
	moveq	#0x30,%d4
	and.b	ROUNDING(%a6),%d4
	jbne	.Ldirected\@
	moveq	#1,%d0
	and.l	%d2,%d0
	add.l	#0x7fffffff,%d0
	jra	.Lcarry\@
.Lsmall\@:
	moveq	#0,%d2
	tst.l	%d0
	jbeq	.Lsticky\@
	moveq	#1,%d6
	jra	.Lmode\@
.Ldirected\@:
	moveq	#0,%d0
	sub.b	#0x20,%d4
	jbmi	.Lcarry\@
	tst.l	%d5
	smi	%d0
	extb.l	%d0
	tst.b	%d4
	jbeq	.Lcarry\@
	not.l	%d0
.Lcarry\@:
	add.l	%d6,%d0
	moveq	#0,%d0
	addx.l	%d0,%d2
	cmp.l	#1<<(\bits-1),%d2
	jbeq	\overflow
	add.l	%d5,%d5
	subx.l	%d5,%d5
	eor.l	%d5,%d2
	sub.l	%d5,%d2
	move.l	%d2,%d0
	.endm

| Convert a value below 2^(bits-1) and store the low part of d0.
	.macro	store_integer size, format, bits
	load_stored
	move.l	%d5,%d1
	swap	%d1
	and.l	#0x7fff,%d1
	move.l	#0x401e,%d4
	tst.l	%d2
	jbpl	2f
	sub.l	%d1,%d4
	moveq	#32-\bits,%d0
	cmp.l	%d0,%d4
	jble	3f
#ifdef ROUND_INTEGERS
	round_integer \bits, 3f
#else
	moveq	#31,%d0
	move.l	%d2,%d6
	cmp.l	%d0,%d4
	jbhi	4f
	lsr.l	%d4,%d2
	add.l	%d5,%d5
	move.l	%d2,%d0
	subx.l	%d5,%d5
	lsl.l	%d4,%d2
	eor.l	%d5,%d0
	eor.l	%d2,%d6
	sub.l	%d5,%d0
	or.l	%d3,%d6
#endif
5:	move.l	FPSR(%a6),%d7
	and.l	#CONVERSION_KEPT,%d7
	tst.l	%d6
	jbeq	1f
	or.w	#INEXACT,%d7
1:	move.\size	%d0,(%a1)
	move.l	%d7,FPSR(%a6)
	jra	completed
2:	move.l	%d2,%d6
	or.l	%d3,%d6
	jbne	3f
	cmp.w	#0x7fff,%d1
	jbne	4f
3:	moveq	#\format,%d0
	jra	store_portably
4:	moveq	#0,%d0
	jra	5b
	.endm

	.balign	16
store_long_at:
	store_integer l, 0, 32
store_word_at:
	store_integer w, 4, 16
store_byte_at:
	store_integer b, 6, 8

| The k-factor is part of the instruction or in a data register.
store_packed_at:
	moveq	#3,%d0
	move.w	2(%a2),%d7
	move.l	%d7,%d1
	btst	#12,%d7
	jbeq	1f
	lsr.l	#4,%d1
	moveq	#7,%d2
	and.l	%d2,%d1
	move.l	(%a5,%d1.l*4),%d1
1:	add.b	%d1,%d1
	asr.b	#1,%d1
	extb.l	%d1
store_portably:
	call_portable ExtToGeneric
	lea	20(%sp),%sp
	jra	completed

| Move the registers that bits 7-0 of the instruction select. Lists for -(An)
| start with fp7, all others with fp0.
	.macro	registers name, first, step, source, destination
\name:	lea	REGISTERS+\first(%a6),%a0
	move.w	2(%a2),%d7
	jra	2f
1:	.rept	3
	move.l	\source,\destination
	.endr
2:	add.b	%d7,%d7
	jbcs	1b
	jbeq	3f
	lea	\step(%a0),%a0
	jra	2b
3:
	.endm

	.macro	list_address prefix, target
\prefix\()_indirect:
	move.l	32-2*MODE(%a5,%d0.l*4),%a1
	jra	\target
\prefix\()_displaced:
	move.l	32-5*MODE(%a5,%d0.l*4),%a1
	add.w	4(%a2),%a1
	jra	\target
	.endm

	.balign	16
	list_address load_list, load_list_at
load_list_increment:
	move.l	32-3*MODE(%a5,%d0.l*4),%a1
	registers load_stepped, 0, 12, (%a1)+, (%a0)+
	move.l	%a1,32-3*MODE(%a5,%d0.l*4)
	cmp.w	#3*8+7,%d0
	jbne	finished
	move.l	%a1,%usp
	jra	finished
	registers load_list_at, 0, 12, (%a1)+, (%a0)+
	jra	finished
store_list_decrement:
	move.l	32-4*MODE(%a5,%d0.l*4),%a1
	registers store_stepped, 96, -12, -(%a0), -(%a1)
	move.l	%a1,32-4*MODE(%a5,%d0.l*4)
	cmp.w	#4*8+7,%d0
	jbne	finished
	move.l	%a1,%usp
	jra	finished
	list_address store_list, store_list_at
	registers store_list_at, 0, 12, (%a0)+, (%a1)+
	jra	finished

control_from_data:
	move.l	(%a5,%d0.l*4),%d0
	and.l	#USER_CONTROL,%d0
	move.l	%d0,FPCR(%a6)
	jra	finished
control_to_data:
	move.l	FPCR(%a6),(%a5,%d0.l*4)
	jra	finished

| Branches, with the displacement in d7.
	.balign	16
branch:	sub.w	#0x80,%d0
	moveq	#0x3f,%d1
	and.l	%d0,%d1
	cmp.w	#0x80,%d0
	jbcc	unhandled
	moveq	#0x0f,%d2
	move.l	%d1,%d3
	and.b	FPSR(%a6),%d2
	cmp.w	#0x20,%d1
	jbcc	unhandled
	lsr.l	#4,%d3
	and.l	#0x0f,%d1
	and.l	%d2,%d3
	jbne	unhandled
	add.l	%d1,%d1
	lea	truth,%a1
	move.w	(%a1,%d1.l),%d1
	btst	%d2,%d1
	jbeq	leave
	addq.l	#2,%a2
	btst	#6,%d0
	jbeq	1f
	add.l	(%a2),%a2
	move.l	%a2,NEXT(%sp)
	jra	leave
1:	add.w	%d7,%a2
	move.l	%a2,NEXT(%sp)
	jra	leave

| Bit cc of word n tells whether predicate n holds for the condition codes
| cc, which are N, Z, I and NAN from bit 3 to bit 0.
	.balign	4
	.globl	truth
truth:	.word	0x0000,0xf0f0,0x0005,0xf0f5,0x0500,0xf5f0,0x0505,0x5555
	.word	0xaaaa,0xfafa,0xaaaf,0xfaff,0xafaa,0xfffa,0x0f0f,0xffff

	.macro	portable_operation kind, name
\name\()_core:
	portable_\kind \name
	.endm
	.irp	name, ExtSinh,ExtSqrt,ExtLogXP1,ExtExpM1,ExtTanh,ExtAtan,ExtAsin
	portable_operation unary, \name
	.endr
	.irp	name, ExtAtanh,ExtSin,ExtTan,ExtExp,ExtTwoToX,ExtTenToX,ExtLog
	portable_operation unary, \name
	.endr
	.irp	name, ExtLog10,ExtLog2,ExtCosh,ExtAcos,ExtCos,ExtGetExp,ExtGetMan
	portable_operation unary, \name
	.endr
	.irp	name, ExtMod,ExtRem,ExtScale,ExtSglMul,ExtSglDiv
	portable_operation binary, \name
	.endr

ExtSinCos_core:
	moveq	#7,%d0
	and.l	%d7,%d0
	lea	REGISTERS(%a6,%d0.l*8),%a1
	lea	(%a1,%d0.l*4),%a1
	portable_unary ExtSinCos

| ExtTst() quiets a NaN in place if it is in a register or in extended format.
test_portably:
	move.w	2(%a2),%d0
	and.w	#0x5c00,%d0
	cmp.w	#0x4800,%d0
	jbeq	1f
	btst	#14,%d0
	jbeq	1f
	movem.l	%d2-%d3,-(%sp)
	move.l	%d5,-(%sp)
	move.l	%sp,%a0
	call_portable ExtTst
	lea	32(%sp),%sp
	jra	completed
1:	move.l	%a1,%a0
	call_portable ExtTst
	lea	20(%sp),%sp
	jra	completed

| Operations with a fixed precision run with a changed rounding control.
	.macro	fixed name
\name\()_fixed:
	lea	\name\()_core(%pc),%a3
	jra	fixed_precision
	.endm
	.irp	name, ExtNormalize,ExtSqrt,ExtAbs,ExtNeg,ExtDiv,ExtAdd,ExtMul,ExtSub
	fixed	\name
	.endr
fixed_precision:
	move.b	ROUNDING(%a6),%d4
	moveq	#0x30,%d0
	move.l	%d4,%a4
	and.l	%d4,%d0
	lsl.b	#5,%d7
	and.l	#0x80,%d7
	jbne	1f
	moveq	#0x40,%d7
1:	or.l	%d7,%d0
	move.b	%d0,ROUNDING(%a6)
	jbsr	operate
	move.l	%a4,%d4
	move.b	%d4,ROUNDING(%a6)
	jra	completed

| Rows for the class and format, that is bits 15-10 of the second word, of
| entries for the addressing mode in the first word.
	.macro	row prefix
	.long	\prefix\()_data, unhandled, \prefix\()_indirect, \prefix\()_increment
	.long	\prefix\()_decrement, \prefix\()_extended, \prefix\()_extended
	.long	\prefix\()_absolute
	.endm
	.macro	invalid_rows count
	.rept	8*\count
	.long	unhandled
	.endr
	.endm

	.balign	16
classes:
	.rept	64
	.long	from_register
	.endr
	invalid_rows 8
	.irp	name, long,single,extended,packed,word,double,byte
	row	load_\name
	.endr
	.rept	8
	.long	constant
	.endr
	.irp	name, long,single,extended,packed,word,double,byte,packed
	row	store_\name
	.endr
	invalid_rows 4
	.long	control_from_data, unhandled, unhandled, unhandled
	.long	unhandled, unhandled, unhandled, unhandled
	invalid_rows 7
	.long	control_to_data, unhandled, unhandled, unhandled
	.long	unhandled, unhandled, unhandled, unhandled
	invalid_rows 7
	.long	unhandled, unhandled, load_list_indirect, load_list_increment
	.long	unhandled, load_list_displaced, unhandled, unhandled
	invalid_rows 3
	.long	unhandled, unhandled, unhandled, unhandled
	.long	store_list_decrement, unhandled, unhandled, unhandled
	invalid_rows 3
	.long	unhandled, unhandled, store_list_indirect, unhandled
	.long	unhandled, store_list_displaced, unhandled, unhandled
	invalid_rows 3

	.macro	core names:vararg
	.irp	name, \names
	.ifc	"\name","0"
	.long	unhandled
	.else
	.long	\name
	.endif
	.endr
	.endm
operations:
	core	ExtNormalize_core, ExtRound_core, ExtSinh_core, ExtRoundToZero_core
	core	ExtSqrt_core, 0, ExtLogXP1_core, 0
	core	ExtExpM1_core, ExtTanh_core, ExtAtan_core, 0
	core	ExtAsin_core, ExtAtanh_core, ExtSin_core, ExtTan_core
	core	ExtExp_core, ExtTwoToX_core, ExtTenToX_core, 0
	core	ExtLog_core, ExtLog10_core, ExtLog2_core, 0
	core	ExtAbs_core, ExtCosh_core, ExtNeg_core, 0
	core	ExtAcos_core, ExtCos_core, ExtGetExp_core, ExtGetMan_core
	core	ExtDiv_core, ExtMod_core, ExtAdd_core, ExtMul_core
	core	ExtSglDiv_core, ExtRem_core, ExtScale_core, ExtSglMul_core
	core	ExtSub_core, 0, 0, 0, 0, 0, 0, 0
	.rept	8
	core	ExtSinCos_core
	.endr
	core	ExtCmp_core, 0, ExtTst_core, 0, 0, 0, 0, 0
	core	ExtNormalize_fixed, ExtSqrt_fixed, 0, 0
	core	ExtNormalize_fixed, ExtSqrt_fixed, 0, 0
	invalid_rows 2
	core	ExtAbs_fixed, 0, ExtNeg_fixed, 0, ExtAbs_fixed, 0, ExtNeg_fixed, 0
	core	ExtDiv_fixed, 0, ExtAdd_fixed, ExtMul_fixed
	core	ExtDiv_fixed, 0, ExtAdd_fixed, ExtMul_fixed
	core	ExtSub_fixed, 0, 0, 0, ExtSub_fixed, 0, 0, 0
	invalid_rows 2
