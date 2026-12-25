| Fast paths for normalized operands and zeros. Anything else continues in the
| portable C code with the original operands.
|
| The result belongs at a0. The source, which is the second operand if there are
| two, is in d5 (sign and exponent in the upper word), d2 and d3. All of d0-d7
| and a1 may be used. In the trap handler the routines are entered by a jump with
| the source in place and end in a jump. The library wraps them in functions.
	.equ	FPCR, 48
	.equ	FPSR, 52
	.equ	ROUNDING, FPCR+3
	.equ	STATUS_KEPT, 0x00ff00f8
	.equ	CONVERSION_KEPT, 0x0fff00f8
	.equ	NEGATIVE, 0x08000000
	.equ	ZERO, 0x04000000
	.equ	INEXACT, 0x208
	.equ	SIGN, 0x80000000
	.equ	EXPONENT, 0x7fff0000
	.equ	UNIT, 0x00010000
	.equ	LARGE, 0x7ffc0000

#ifdef TRAP
	.macro	binary name
\name\()_core:
	.endm
	.macro	unary name
\name\()_core:
	.endm
	.macro	converter name
\name\()_core:
	.endm
	.macro	finish
	jra	completed
	.endm

| Call a C function whose arguments d0, d1, a0 and a1 are set up.
	.macro	call_portable name
	move.l	%a6,-(%sp)
	move.l	%a1,-(%sp)
	move.l	%a0,-(%sp)
	move.l	%d1,-(%sp)
	move.l	%d0,-(%sp)
	jsr	\name
	.endm

	.macro	portable_binary name
	move.l	%d3,-(%sp)
	move.l	%d2,-(%sp)
	move.l	%d5,-(%sp)
	move.l	%sp,%a1
	call_portable \name
	lea	32(%sp),%sp
	jra	completed
	.endm
	.macro	portable_unary name
	move.l	%d5,(%a0)
	move.l	%d2,4(%a0)
	move.l	%d3,8(%a0)
	call_portable \name
	lea	20(%sp),%sp
	jra	completed
	.endm
	.macro	portable_converter name, format
	moveq	#\format,%d0
	jra	store_portably
	.endm
#else
	.macro	entry name
	.globl	\name\()_entry
\name\()_entry:
	.endm

	.macro	begin name, source
	entry	\name
	movem.l	%d2-%d7/%a1,-(%sp)
	move.l	(\source),%d5
	move.l	4(\source),%d2
	move.l	8(\source),%d3
	.endm
	.macro	binary name
	begin	\name, %a1
	.endm
	.macro	unary name
	begin	\name, %a0
	.endm
	.macro	converter name
	begin	\name, %a0
	.endm
	.macro	finish
	movem.l	(%sp)+,%d2-%d7/%a1
	rts
	.endm

	.macro	slow name
\name\()_slow:
	movem.l	%d0-%d1/%a0-%a1/%a6,-(%sp)
	jsr	\name
	lea	20(%sp),%sp
	rts
	.endm
	.macro	portable_binary name
	movem.l	(%sp)+,%d2-%d7/%a1
	slow	\name
	.endm
	.macro	portable_unary name
	portable_binary \name
	.endm
	.macro	portable_converter name, format
	portable_binary \name
	.endm
#endif

| Branch if the sign and exponent word in reg denotes infinity or NaN.
	.macro	if_special reg, scratch, target
	move.w	\reg,\scratch
	not.w	\scratch
	add.w	\scratch,\scratch
	jbeq	\target
	.endm

	.macro	kept_status reg
	move.l	FPSR(%a6),\reg
	and.l	#STATUS_KEPT,\reg
	.endm

| Store the value in high and low with sign and exponent d4 and status d7.
	.macro	store high, low
	move.l	%d4,%d6
	move.l	%d4,(%a0)
	and.l	#SIGN,%d6
	move.l	\high,4(%a0)
	lsr.l	#4,%d6
	move.l	\low,8(%a0)
	or.l	%d6,%d7
	move.l	%d7,FPSR(%a6)
	finish
	.endm

	.text
| Round d0:d1:d5 with sign and exponent d4 to the format selected by FPCR and
| store it with status d7. The exponent is below LARGE unless d5 is zero.
	.balign	16
round_result:
	tst.b	ROUNDING(%a6)
	jbne	round_general
	tst.l	%d5
	jbeq	store_result
	or.w	#INEXACT,%d7
	add.l	%d5,%d5
	jbeq	round_tie
	moveq	#0,%d6
	addx.l	%d6,%d1
	addx.l	%d6,%d0
	jbcs	carried
store_result:
	store	%d0, %d1
round_tie:
	moveq	#1,%d6
	and.l	%d1,%d6
	add.l	%d6,%d1
	moveq	#0,%d6
	addx.l	%d6,%d0
	jbcc	store_result
carried:
	moveq	#1,%d0
	ror.l	#1,%d0
	add.l	#UNIT,%d4
	jra	store_result

round_general:
	move.l	%d4,%d3
	swap	%d3
	and.l	#0x7fff,%d3
	moveq	#0,%d6
	move.b	ROUNDING(%a6),%d6
	btst	#6,%d6
	jbne	1f
	tst.b	%d6
	jbmi	2f
	subq.w	#1,%d3
	cmp.w	#0x7ffd,%d3
	jbcc	round_portably
	moveq	#0,%d2
	moveq	#1,%d3
	jra	3f
1:	sub.w	#0x3f81,%d3
	cmp.w	#0x407e-0x3f81,%d3
	jbcc	round_portably
	or.l	%d1,%d5
	sne	%d5
	and.l	#1,%d5
	move.b	%d0,%d2
	ror.l	#8,%d2
	clr.w	%d2
	and.l	#0xff000000,%d2
	or.l	%d2,%d5
	clr.b	%d0
	moveq	#0,%d1
	move.l	#0x100,%d2
	moveq	#0,%d3
	jra	3f
2:	sub.w	#0x3c01,%d3
	cmp.w	#0x43fe-0x3c01,%d3
	jbcc	round_portably
	tst.l	%d5
	sne	%d5
	and.l	#1,%d5
	move.l	%d1,%d2
	moveq	#21,%d3
	lsl.l	%d3,%d2
	or.l	%d2,%d5
	and.w	#0xf800,%d1
	moveq	#0,%d2
	move.l	#0x800,%d3
3:	tst.l	%d5
	jbeq	store_result
	or.w	#INEXACT,%d7
	and.w	#0x30,%d6
	jbeq	5f
	btst	#5,%d6
	jbeq	store_result
	btst	#4,%d6
	jbeq	4f
	tst.l	%d4
	jbpl	6f
	jra	store_result
4:	tst.l	%d4
	jbmi	6f
	jra	store_result
5:	add.l	%d5,%d5
	jbcc	store_result
	jbne	6f
	move.l	%d0,%d6
	and.l	%d2,%d6
	move.l	%d1,%d5
	and.l	%d3,%d5
	or.l	%d5,%d6
	jbeq	store_result
6:	add.l	%d3,%d1
	addx.l	%d2,%d0
	jbcc	store_result
	jra	carried

| Out of the format's normal range: build a num and let the C code round it.
| The second entry takes a signed exponent in d6 and only the sign from d4.
round_portably:
	move.l	%d4,%d6
	swap	%d6
	and.l	#0x7fff,%d6
round_extreme:
	and.l	#SIGN,%d4
	movem.l	%d0-%d1/%d5,-(%sp)
	move.l	%d6,-(%sp)
	move.l	%d4,-(%sp)
	move.l	%sp,%d0
	and.l	#0x200,%d7
	move.l	%d7,-(%sp)
	move.l	%d0,-(%sp)
	move.l	%a0,-(%sp)
	move.l	%a6,-(%sp)
	jsr	store_rounded
	lea	36(%sp),%sp
	finish

| Store a zero with the sign in d4.
store_zero:
	kept_status %d7
store_zero_status:
	and.l	#SIGN,%d4
	or.l	#ZERO,%d7
	moveq	#0,%d0
	moveq	#0,%d1
	jra	store_result

| Shift d2:d3 right by d7, leaving the lost bits in d5 with a sticky end.
	.macro	align
	moveq	#32,%d6
	sub.l	%d7,%d6
	jbls	2f
	move.l	%d3,%d5
	lsr.l	%d7,%d3
	lsl.l	%d6,%d5
	move.l	%d2,%a1
	lsl.l	%d6,%d2
	or.l	%d2,%d3
	move.l	%a1,%d2
	lsr.l	%d7,%d2
	jra	5f
2:	neg.l	%d6
	moveq	#32,%d7
	sub.l	%d6,%d7
	jbls	4f
	move.l	%d3,%d5
	lsr.l	%d6,%d5
	lsl.l	%d7,%d3
	jbeq	3f
	bset	#0,%d5
3:	move.l	%d2,%d3
	lsl.l	%d7,%d2
	or.l	%d2,%d5
	lsr.l	%d6,%d3
	moveq	#0,%d2
	jra	5f
4:	jbeq	3f
	moveq	#1,%d5
	jra	4f
3:	move.l	%d2,%d5
	tst.l	%d3
	jbeq	4f
	bset	#0,%d5
4:	moveq	#0,%d2
	moveq	#0,%d3
5:
	.endm

| Order the operands by exponent, leaving the difference in d7 and the
| difference of the signs in d6.
	.macro	addition name, flip
	binary	\name
	move.l	4(%a0),%d0
	jbpl	\name\()_general
	move.l	(%a0),%d4
	move.l	%d5,%a1
	tst.l	%d2
	jbpl	\name\()_general
	move.l	8(%a0),%d1
	.if	\flip
	eor.l	#SIGN,%d5
	.endif
	move.l	%d4,%d6
	move.l	#EXPONENT,%d7
	eor.l	%d5,%d6
	and.l	%d7,%d5
	and.l	%d4,%d7
	sub.l	%d5,%d7
	jbcs	2f
	add.l	%d7,%d5
	clr.w	%d4
	cmp.l	#LARGE,%d5
	jbcc	1f
	swap	%d7
	tst.l	%d6
	jbpl	add_magnitudes
	jra	subtract_magnitudes
1:	move.l	%a1,%d5
	jra	\name\()_general
2:	cmp.l	#LARGE,%d5
	jbcc	1b
	eor.l	%d6,%d4
	exg	%d0,%d2
	and.l	#SIGN,%d4
	exg	%d1,%d3
	or.l	%d5,%d4
	neg.l	%d7
	swap	%d7
	tst.l	%d6
	jbpl	add_magnitudes
	jra	subtract_magnitudes

| One operand may be zero.
\name\()_general:
	move.l	4(%a0),%d0
	or.l	8(%a0),%d0
	jbne	3f
	if_special (%a0), %d7, 5f
	move.l	%d5,%d4
	.if	\flip
	eor.l	#SIGN,%d4
	.endif
	move.l	%d2,%d0
	jbpl	5f
	move.l	%d3,%d1
	jra	4f
3:	move.l	%d2,%d0
	or.l	%d3,%d0
	jbne	5f
	move.l	%d5,%d0
	add.l	%d0,%d0
	cmp.l	#EXPONENT*2,%d0
	jbcc	5f
	move.l	(%a0),%d4
	move.l	8(%a0),%d1
	move.l	4(%a0),%d0
	jbpl	5f
4:	move.l	%d4,%d6
	add.l	%d6,%d6
	cmp.l	#EXPONENT*2,%d6
	jbcc	5f
	clr.w	%d4
	moveq	#0,%d5
	kept_status %d7
	jra	round_result
5:	portable_binary \name
	.endm

	.balign	16
	addition ExtAdd, 0
	addition ExtSub, 1

	.balign	16
add_magnitudes:
	align
	add.l	%d3,%d1
	addx.l	%d2,%d0
	jbcs	1f
	kept_status %d7
	jra	round_result
1:	moveq	#1,%d6
	and.l	%d5,%d6
	roxr.l	#1,%d0
	roxr.l	#1,%d1
	roxr.l	#1,%d5
	or.l	%d6,%d5
	add.l	#UNIT,%d4
	kept_status %d7
	jra	round_result

	.balign	16
subtract_magnitudes:
	align
	neg.l	%d5
	subx.l	%d3,%d1
	subx.l	%d2,%d0
	jbcs	2f
	jbpl	3f
1:	kept_status %d7
	jra	round_result
2:	neg.l	%d1
	negx.l	%d0
	eor.l	#SIGN,%d4
	tst.l	%d0
	jbmi	1b
| Normalize d0:d1:d5. The operands differ by at most one place if more than one
| bit is missing, so the lost part is then a single bit.
3:	move.l	%d4,%d7
	and.l	#EXPONENT,%d7
	eor.l	%d7,%d4
	sub.l	#UNIT,%d7
	add.l	%d5,%d5
	addx.l	%d1,%d1
	addx.l	%d0,%d0
	jbpl	5f
4:	tst.l	%d7
	jbmi	8f
	or.l	%d7,%d4
	kept_status %d7
	jra	round_result
5:	tst.l	%d0
	jbne	7f
	sub.l	#32*UNIT,%d7
	move.l	%d1,%d0
	jbeq	9f
	moveq	#0,%d1
7:	bfffo	%d0{#0:#32},%d6
	lsl.l	%d6,%d0
	moveq	#32,%d3
	sub.l	%d6,%d3
	move.l	%d1,%d2
	lsl.l	%d6,%d1
	lsr.l	%d3,%d2
	or.l	%d2,%d0
	swap	%d6
	sub.l	%d6,%d7
	jra	4b
8:	swap	%d7
	ext.l	%d7
	move.l	%d7,%d6
	kept_status %d7
	jra	round_extreme
| An exact zero is negative only when rounding down.
9:	moveq	#0x30,%d4
	and.b	ROUNDING(%a6),%d4
	cmp.b	#0x20,%d4
	jbne	9f
	move.l	#SIGN,%d4
9:	jra	store_zero

| Load the first operand for a product or quotient, leaving the sign of the
| result in d6 and the exponents in d4 and d5.
	.macro	exponents name
	move.l	4(%a0),%d0
	jbpl	\name\()_general
	move.l	(%a0),%d4
	move.l	%d5,%a1
	tst.l	%d2
	jbpl	\name\()_general
	move.l	8(%a0),%d1
	move.l	%d4,%d6
	move.l	#EXPONENT,%d7
	eor.l	%d5,%d6
	and.l	%d7,%d4
	and.l	%d7,%d5
	cmp.l	%d7,%d4
	jbeq	\name\()_restore
	cmp.l	%d7,%d5
	jbeq	\name\()_restore
	and.l	#SIGN,%d6
	.endm

| Combine the sign with the exponent, less one, of a result in d4.
	.macro	in_range name
	cmp.l	#LARGE,%d4
	jbhi	\name\()_restore
	or.l	%d6,%d4
	.endm

| high:low = the product of the longword at m and register y, whose halves are
| exchanged before if swapped is 1 and afterwards otherwise. The rest is scratch.
	.macro	half_products m, y, first, second
	move.l	\y,\first
	move.l	\y,\second
	mulu.w	2+\m,\first
	mulu.w	\m,\second
	.endm
	.macro	multiply m, y, high, low, mid, other, swapped=0
	.if	\swapped
	half_products \m, \y, \other, \high
	swap	\y
	half_products \m, \y, \low, \mid
	.else
	half_products \m, \y, \low, \mid
	swap	\y
	half_products \m, \y, \other, \high
	.endif
	add.l	\other,\mid
	moveq	#0,\other
	addx.l	\other,\other
	swap	\mid
	swap	\other
	move.w	\mid,\other
	clr.w	\mid
	add.l	\mid,\low
	addx.l	\other,\high
	.endm

	.balign	16
	binary	ExtMul
	exponents ExtMul
	add.l	%d5,%d4
	sub.l	#0x3fff0000,%d4
	in_range ExtMul
	tst.l	%d3
	jbeq	2f
	tst.l	%d1
	jbeq	1f
	multiply 8(%a0), %d3, %d5, %d1, %d6, %d7
	move.l	%d1,%a1
	multiply 4(%a0), %d3, %d0, %d1, %d6, %d7, 1
	add.l	%d1,%d5
	moveq	#0,%d6
	addx.l	%d6,%d0
	move.l	%d0,%d3
	multiply 8(%a0), %d2, %d0, %d1, %d6, %d7
	moveq	#0,%d6
	add.l	%d1,%d5
	addx.l	%d0,%d3
	addx.l	%d6,%d6
	move.l	%a1,%d1
	jbeq	3f
	bset	#0,%d5
3:	move.l	%d6,%a1
	multiply 4(%a0), %d2, %d0, %d1, %d6, %d7, 1
	add.l	%d3,%d1
	move.l	%a1,%d6
	addx.l	%d6,%d0
	jra	4f
1:	multiply 4(%a0), %d2, %d0, %d1, %d6, %d7
	multiply 4(%a0), %d3, %d2, %d5, %d6, %d7
	jra	3f
2:	tst.l	%d1
	jbeq	5f
	multiply 4(%a0), %d2, %d0, %d1, %d6, %d7
	multiply 8(%a0), %d2, %d3, %d5, %d6, %d7, 1
	move.l	%d3,%d2
3:	add.l	%d2,%d1
	moveq	#0,%d6
	addx.l	%d6,%d0
4:	jbmi	6f
	add.l	%d5,%d5
	addx.l	%d1,%d1
	addx.l	%d0,%d0
	kept_status %d7
	jra	round_result
5:	multiply 4(%a0), %d2, %d0, %d1, %d6, %d7
	moveq	#0,%d5
	tst.l	%d0
	jbpl	4b
6:	kept_status %d7
	add.l	#UNIT,%d4
	jra	round_result

ExtMul_restore:
	move.l	%a1,%d5
ExtMul_general:
	move.l	4(%a0),%d0
	or.l	8(%a0),%d0
	jbeq	1f
	move.l	%d2,%d0
	or.l	%d3,%d0
	jbne	2f
1:	move.l	(%a0),%d4
	move.l	#EXPONENT,%d7
	move.l	%d4,%d6
	and.l	%d7,%d6
	cmp.l	%d7,%d6
	jbeq	2f
	move.l	%d5,%d6
	and.l	%d7,%d6
	cmp.l	%d7,%d6
	jbeq	2f
	eor.l	%d5,%d4
	jra	store_zero
2:	portable_binary ExtMul

| Next 16 quotient bits, left in d2, of the remainder d0:d1 followed by next
| over the normalized divisor at 4(a1). The remainder is below the divisor.
| Uses d3 and d5-d7.
	.macro	quotient_word next
	divu.w	4(%a1),%d0
	bvs.s	5f
	move.w	%d0,%d2
	swap	%d1
	move.w	%d1,%d0
	move.w	\next,%d1
	move.w	%d2,%d3
	mulu.w	6(%a1),%d3
	move.w	%d2,%d5
	mulu.w	10(%a1),%d5
	move.w	%d2,%d6
	mulu.w	8(%a1),%d6
	swap	%d6
	moveq	#0,%d7
	move.w	%d6,%d7
	clr.w	%d6
	add.l	%d6,%d5
	addx.l	%d7,%d3
	jra	6f
5:	quotient_overflow \next
	jra	8f
6:	sub.l	%d5,%d1
	subx.l	%d3,%d0
	jbcc	8f
	movem.l	4(%a1),%d3/%d5
7:	subq.w	#1,%d2
	add.l	%d5,%d1
	addx.l	%d3,%d0
	jbcc	7b
8:
	.endm

| The same for a divisor whose low longword is zero.
	.macro	short_quotient_word next
	divu.w	4(%a1),%d0
	bvs.s	5f
	move.w	%d0,%d2
	swap	%d1
	move.w	%d1,%d0
	move.w	\next,%d1
	move.w	%d2,%d3
	mulu.w	6(%a1),%d3
	sub.l	%d3,%d0
	jbcc	8f
7:	subq.w	#1,%d2
	add.l	4(%a1),%d0
	jbcc	7b
	jra	8f
5:	quotient_overflow \next
8:
	.endm

| Quotient word for a divisor whose top word equals that of the remainder.
	.macro	quotient_overflow next
	move.w	\next,%d2
	jbsr	largest_word
	.endm

| The quotient word is all ones or slightly less, and the new remainder
| R * 2^16 - (2^16 - 1) * D is D - (D - R) * 2^16.
largest_word:
	movem.l	4(%a1),%d3/%d5
	sub.l	%d1,%d5
	subx.l	%d0,%d3
	swap	%d3
	swap	%d5
	move.w	%d5,%d3
	clr.w	%d5
	moveq	#0,%d7
	move.w	%d2,%d7
	moveq	#0,%d6
	sub.l	%d7,%d5
	subx.l	%d6,%d3
	movem.l	4(%a1),%d0-%d1
	moveq	#-1,%d2
	sub.l	%d5,%d1
	subx.l	%d3,%d0
	jbcc	2f
	movem.l	4(%a1),%d3/%d5
1:	subq.w	#1,%d2
	add.l	%d5,%d1
	addx.l	%d3,%d0
	jbcc	1b
2:	rts

	.balign	16
	binary	ExtDiv
	exponents ExtDiv
	sub.l	%d5,%d4
	add.l	#0x3ffe0000,%d4
	in_range ExtDiv
	move.l	%d3,-(%sp)
	move.l	%d2,-(%sp)
	lea	-4(%sp),%a1
	subq.l	#8,%sp
	moveq	#0,%d6
	move.l	%d1,%d7
	sub.l	%d3,%d7
	move.l	%d0,%d7
	subx.l	%d2,%d7
	jbcs	1f
	add.l	#UNIT,%d4
	lsr.l	#1,%d0
	roxr.l	#1,%d1
	roxr.w	#1,%d6
1:	move.w	%d6,(%sp)
	tst.l	%d3
	jbeq	2f
	quotient_word (%sp)
	move.w	%d2,(%sp)
	.irp	x, 2, 4, 6
	quotient_word #0
	move.w	%d2,\x(%sp)
	.endr
	jra	3f
2:	short_quotient_word (%sp)
	move.w	%d2,(%sp)
	.irp	x, 2, 4, 6
	short_quotient_word #0
	move.w	%d2,\x(%sp)
	.endr
3:	move.l	%d0,%d2
	move.l	%d1,%d3
	move.l	(%sp)+,%d0
	move.l	(%sp)+,%d1
	moveq	#0,%d5
	move.l	%d2,%d6
	or.l	%d3,%d6
	jbeq	5f
	moveq	#1,%d5
	add.l	%d3,%d3
	addx.l	%d2,%d2
	jbcs	4f
	sub.l	4(%sp),%d3
	move.l	(%sp),%d6
	subx.l	%d6,%d2
	jbcs	5f
4:	bset	#31,%d5
5:	addq.l	#8,%sp
	kept_status %d7
	jra	round_result

ExtDiv_restore:
	move.l	%a1,%d5
ExtDiv_general:
	move.l	4(%a0),%d0
	or.l	8(%a0),%d0
	jbne	2f
	tst.l	%d2
	jbpl	2f
	move.l	(%a0),%d4
	move.l	#EXPONENT,%d7
	move.l	%d4,%d6
	and.l	%d7,%d6
	cmp.l	%d7,%d6
	jbeq	2f
	move.l	%d5,%d6
	and.l	%d7,%d6
	cmp.l	%d7,%d6
	jbeq	2f
	eor.l	%d5,%d4
	jra	store_zero
2:	portable_binary ExtDiv

| u32 digit(u64 *remainder, u32 low, const u64 *divisor)
	.globl	digit
digit:	movem.l	%d2-%d7,-(%sp)
	move.l	28(%sp),%a0
	move.l	36(%sp),%a1
	subq.l	#4,%a1
	movem.l	(%a0),%d0-%d1
	quotient_word 32(%sp)
	move.w	%d2,%d4
	swap	%d4
	quotient_word 34(%sp)
	move.w	%d2,%d4
	movem.l	%d0-%d1,(%a0)
	move.l	%d4,%d0
	movem.l	(%sp)+,%d2-%d7
	rts

| u64 mulhi(u64 a, u64 b), at most three units low.
	.equ	A, 24
	.equ	B, 32
	.globl	mulhi
mulhi:	movem.l	%d2-%d6,-(%sp)
	moveq	#0,%d5
	move.w	A(%sp),%d0
	mulu.w	B(%sp),%d0
	move.w	A+2(%sp),%d1
	mulu.w	B+2(%sp),%d1
	.irp	x, 0, 4
	move.w	A+\x(%sp),%d2
	mulu.w	B+4-\x(%sp),%d2
	add.l	%d2,%d1
	addx.l	%d5,%d0
	.endr
	move.w	A(%sp),%d2
	mulu.w	B+2(%sp),%d2
	move.w	A+2(%sp),%d6
	mulu.w	B(%sp),%d6
	add.l	%d6,%d2
	jbcc	1f
	add.l	#0x10000,%d0
1:	move.w	A(%sp),%d3
	mulu.w	B+6(%sp),%d3
	.irp	x, 2, 4, 6
	move.w	A+\x(%sp),%d4
	mulu.w	B+6-\x(%sp),%d4
	add.l	%d4,%d3
	addx.l	%d5,%d2
	jbcc	2f
	add.l	#0x10000,%d0
2:
	.endr
	swap	%d2
	move.w	%d2,%d5
	swap	%d3
	move.w	%d3,%d2
	add.l	%d2,%d1
	addx.l	%d5,%d0
	movem.l	(%sp)+,%d2-%d6
	rts

| Copy the source after changing its sign.
	.macro	signed name, operation, operand
	unary	\name
	moveq	#-64,%d0
	move.l	%d5,%d4
	and.b	ROUNDING(%a6),%d0
	move.l	%d5,%d6
	.ifnb	\operation
	\operation \operand,%d4
	.endif
	add.l	%d6,%d6
	clr.w	%d4
	cmp.l	#EXPONENT*2,%d6
	jbcc	3f
	tst.l	%d2
	jbpl	2f
	tst.b	%d0
	jbne	1f
	kept_status %d7
	store	%d2, %d3
1:	move.l	%d2,%d0
	move.l	%d3,%d1
	moveq	#0,%d5
	kept_status %d7
	jra	round_general
2:	move.l	%d2,%d0
	or.l	%d3,%d0
	jbeq	store_zero
3:	portable_unary \name
	.endm

	.balign	16
	signed	ExtNormalize
	signed	ExtNeg, eor.l, #SIGN
	signed	ExtAbs, and.l, #~SIGN

| Prepare the integral part: the value in d0:d1, its sign and exponent in d4 and
| the number d7 of fraction bits, from 1 to 63.
	.macro	integral name, small
	move.l	%d5,%d6
	tst.l	%d2
	jbpl	\name\()_general
	swap	%d6
	move.l	%d5,%d4
	and.l	#0x7fff,%d6
	clr.w	%d4
	move.l	#0x403e,%d7
	move.l	%d2,%d0
	sub.l	%d6,%d7
	jbls	\name\()_general
	move.l	%d3,%d1
	moveq	#63,%d6
	cmp.l	%d6,%d7
	jbhi	\small
	.endm

	.balign	16
	unary	ExtRoundToZero
truncate_value:
	integral ExtRoundToZero, below_one
	moveq	#-1,%d6
	moveq	#32,%d5
	sub.l	%d5,%d7
	jbcs	1f
	lsl.l	%d7,%d6
	moveq	#0,%d1
	and.l	%d6,%d0
	eor.l	%d0,%d2
	or.l	%d2,%d3
	jra	2f
1:	add.l	%d5,%d7
	lsl.l	%d7,%d6
	and.l	%d6,%d1
	eor.l	%d1,%d3
2:	kept_status %d7
	tst.l	%d3
	jbeq	3f
	or.w	#INEXACT,%d7
3:	moveq	#0,%d5
	jra	round_result
| A normalized magnitude below one half, or below one when truncating.
below_one:
	kept_status %d7
	or.w	#INEXACT,%d7
	jra	store_zero_status

	.macro	integral_general name
\name\()_general:
	move.l	%d2,%d0
	or.l	%d3,%d0
	jbne	\name\()_portable
	move.l	%d5,%d4
	add.l	%d5,%d5
	cmp.l	#EXPONENT*2,%d5
	jbcs	store_zero
	move.l	%d4,%d5
\name\()_portable:
	portable_unary \name
	.endm
	integral_general ExtRoundToZero

| Add half a unit, then clear the fraction and, after a tie, the unit itself.
	unary	ExtRound
	moveq	#0x30,%d0
	and.b	ROUNDING(%a6),%d0
	jbeq	1f
	cmp.b	#0x10,%d0
	jbeq	truncate_value
	jra	ExtRound_portable
1:	integral ExtRound, 7f
	move.l	%d4,%a1
	subq.l	#1,%d7
	moveq	#0,%d2
	moveq	#0,%d5
	cmp.w	#32,%d7
	jbcc	2f
	bset	%d7,%d5
	jra	3f
2:	bset	%d7,%d2
3:	kept_status %d7
	move.l	%d2,%d4
	move.l	%d5,%d3
	add.l	%d3,%d3
	addx.l	%d4,%d4
	subq.l	#1,%d3
	jbcc	4f
	subq.l	#1,%d4
4:	move.l	%d3,%d6
	and.l	%d1,%d6
	jbne	5f
	move.l	%d4,%d6
	and.l	%d0,%d6
	jbeq	9f
5:	or.w	#INEXACT,%d7
	add.l	%d5,%d1
	addx.l	%d2,%d0
	scs	%d5
	move.l	%d3,%d6
	and.l	%d1,%d6
	jbne	6f
	move.l	%d4,%d6
	and.l	%d0,%d6
	jbne	6f
	add.l	%d3,%d3
	addx.l	%d4,%d4
	bset	#0,%d3
6:	not.l	%d3
	not.l	%d4
	and.l	%d3,%d1
	and.l	%d4,%d0
	tst.b	%d5
	jbeq	9f
	add.l	#UNIT,%a1
	bset	#31,%d0
9:	move.l	%a1,%d4
	moveq	#0,%d5
	jra	round_result
| Magnitudes above one half round to one.
7:	moveq	#64,%d6
	cmp.l	%d6,%d7
	jbne	below_one
	add.l	%d0,%d0
	or.l	%d1,%d0
	jbeq	below_one
	kept_status %d7
	or.w	#INEXACT,%d7
	add.l	#UNIT,%d4
	moveq	#1,%d0
	ror.l	#1,%d0
	moveq	#0,%d1
	moveq	#0,%d5
	jra	round_result
	integral_general ExtRound

| Bring the exponent of a value in the range of a format into place in d0.
	.macro	to_ieee name, format, minimum, maximum, shift
	converter \name
	moveq	#0x30,%d4
	move.l	%d5,%d0
	and.b	ROUNDING(%a6),%d4
	jbne	\name\()_portable
	tst.l	%d2
	jbpl	\name\()_special
	and.l	#EXPONENT,%d0
	sub.l	#\minimum<<16,%d0
	cmp.l	#(\maximum-\minimum-1)<<16,%d0
	jbhi	\name\()_portable
	lsl.l	#\shift,%d0
	.endm

	.macro	ieee_special name, format
\name\()_special:
	move.l	%d2,%d1
	add.l	%d0,%d0
	or.l	%d3,%d1
	jbne	\name\()_portable
	cmp.l	#EXPONENT*2,%d0
	jbcc	\name\()_portable
	and.l	#CONVERSION_KEPT,FPSR(%a6)
	and.l	#SIGN,%d5
	move.l	%d5,%d0
	move.l	%d5,(%a1)
	.if	\format == 5
	clr.l	4(%a1)
	.endif
	finish
\name\()_portable:
	portable_converter \name, \format
	.endm

	.balign	16
	to_ieee	ExtToSingle, 1, 0x3f81, 0x407e, 7
	move.l	FPSR(%a6),%d7
	move.l	%d2,%d1
	and.l	#CONVERSION_KEPT,%d7
	lsr.l	#8,%d2
	ror.l	#8,%d1
	add.l	%d2,%d0
	and.l	#0xff000000,%d1
	and.l	#SIGN,%d5
	neg.l	%d3
	addx.l	%d1,%d1
	jbeq	2f
	moveq	#0,%d6
	or.w	#INEXACT,%d7
	addx.l	%d6,%d0
1:	or.l	%d5,%d0
	move.l	%d7,FPSR(%a6)
	move.l	%d0,(%a1)
	finish
2:	jbcc	1b
	or.w	#INEXACT,%d7
	moveq	#1,%d6
	and.l	%d0,%d6
	add.l	%d6,%d0
	jra	1b
	ieee_special ExtToSingle, 1

	.balign	16
	to_ieee	ExtToDouble, 5, 0x3c01, 0x43fe, 4
	moveq	#11,%d4
	moveq	#21,%d6
	move.l	%d3,%d1
	lsl.l	%d6,%d3
	lsr.l	%d4,%d1
	move.l	%d2,%d7
	lsl.l	%d6,%d2
	lsr.l	%d4,%d7
	or.l	%d2,%d1
	add.l	%d7,%d0
	move.l	FPSR(%a6),%d7
	and.l	#SIGN,%d5
	and.l	#CONVERSION_KEPT,%d7
	add.l	%d3,%d3
	jbeq	2f
	moveq	#0,%d6
	or.w	#INEXACT,%d7
	addx.l	%d6,%d1
	addx.l	%d6,%d0
1:	or.l	%d5,%d0
	move.l	%d7,FPSR(%a6)
	move.l	%d0,(%a1)
	move.l	%d1,4(%a1)
	finish
2:	jbcc	1b
	or.w	#INEXACT,%d7
	moveq	#1,%d6
	and.l	%d1,%d6
	add.l	%d6,%d1
	moveq	#0,%d6
	addx.l	%d6,%d0
	jra	1b
	ieee_special ExtToDouble, 5

| Set the condition codes to the sign d4 and, in the library, d0 to the order.
	.macro	store_order
	and.l	#SIGN,%d4
	kept_status %d7
	lsr.l	#4,%d4
	or.l	%d4,%d7
	move.l	%d7,FPSR(%a6)
#ifndef TRAP
	moveq	#1,%d0
	tst.l	%d4
	jbeq	9f
	neg.l	%d0
9:
#endif
	finish
	.endm

	.balign	16
	binary	ExtCmp
	tst.l	%d2
	jbpl	5f
	move.l	4(%a0),%d0
	jbpl	6f
	move.l	(%a0),%d4
	move.l	#EXPONENT,%d7
	move.l	%d4,%d6
	move.l	%d5,%d1
	and.l	%d7,%d6
	and.l	%d7,%d1
	cmp.l	%d7,%d6
	jbeq	ExtCmp_portable
	cmp.l	%d7,%d1
	jbeq	ExtCmp_portable
	eor.l	%d4,%d5
	jbmi	2f
	cmp.l	%d1,%d6
	jbne	1f
	cmp.l	%d2,%d0
	jbne	1f
	move.l	8(%a0),%d0
	cmp.l	%d3,%d0
	jbeq	store_zero_order
1:	jbcc	2f
	not.l	%d4
2:	store_order

store_zero_order:
	and.l	#SIGN,%d4
	kept_status %d7
	lsr.l	#4,%d4
	or.l	#ZERO,%d7
	or.l	%d4,%d7
	moveq	#0,%d0
	move.l	%d7,FPSR(%a6)
	finish

| Comparing a finite value with zero is testing it.
5:	move.l	%d2,%d0
	or.l	%d3,%d0
	jbne	ExtCmp_portable
	if_special (%a0), %d7, ExtCmp_portable
	move.l	%d5,%d6
	add.l	%d6,%d6
	cmp.l	#EXPONENT*2,%d6
	jbcc	ExtCmp_portable
	move.l	(%a0),%d5
	move.l	4(%a0),%d2
	move.l	8(%a0),%d3
	jra	test_value
6:	or.l	8(%a0),%d0
	jbne	ExtCmp_portable
	if_special (%a0), %d7, ExtCmp_portable
	move.l	%d5,%d4
	not.l	%d4
	move.l	%d4,%d6
	and.l	#EXPONENT,%d6
	jbne	2b
ExtCmp_portable:
	portable_binary ExtCmp

	unary	ExtTst
	move.l	%d5,%d6
	add.l	%d6,%d6
	cmp.l	#EXPONENT*2,%d6
	jbcc	ExtTst_portable
test_value:
	move.l	%d5,%d4
	or.l	%d2,%d3
	jbeq	store_zero_order
	store_order
ExtTst_portable:
#ifdef TRAP
	jra	test_portably
#else
	portable_unary ExtTst
#endif

#ifndef TRAP
	entry	ExtToInt
	move.w	(%a0),%d0
	if_special %d0, %d1, ExtToInt_slow
	kept_status %d1
	tst.b	4(%a0)
	jbmi	1f
	move.l	4(%a0),%d0
	or.l	8(%a0),%d0
	jbne	1f
	or.l	#ZERO,%d1
1:	tst.b	(%a0)
	jbpl	2f
	or.l	#NEGATIVE,%d1
2:	move.l	%d1,FPSR(%a6)

| Truncate the value at a0 to d0, leaving the condition codes alone.
to_integer:
	tst.b	4(%a0)
	jbpl	3f
	move.w	(%a0),%d0
	and.l	#0x7fff,%d0
	move.l	#0x401e,%d1
	sub.l	%d0,%d1
	jbls	ExtToInt_slow
	cmp.w	#31,%d1
	jbhi	4f
	move.l	%d2,-(%sp)
	move.l	4(%a0),%d0
	move.l	%d0,%d2
	lsr.l	%d1,%d0
	ror.l	%d1,%d2
	eor.l	%d0,%d2
	move.l	FPSR(%a6),%d1
	and.l	#CONVERSION_KEPT,%d1
	or.l	8(%a0),%d2
	jbeq	1f
	or.w	#INEXACT,%d1
1:	move.l	%d1,FPSR(%a6)
	tst.b	(%a0)
	jbpl	2f
	neg.l	%d0
2:	move.l	(%sp)+,%d2
	rts
3:	move.l	4(%a0),%d0
	or.l	8(%a0),%d0
	jbne	ExtToInt_slow
	move.w	(%a0),%d0
	if_special %d0, %d1, ExtToInt_slow
	moveq	#0,%d0
	jra	5f
4:	move.l	#INEXACT,%d0
5:	move.l	FPSR(%a6),%d1
	and.l	#CONVERSION_KEPT,%d1
	or.l	%d0,%d1
	move.l	%d1,FPSR(%a6)
	moveq	#0,%d0
	rts
	slow	ExtToInt

| Convert the integer d0, exactly unless it is rounded to single precision.
	entry	IntToExt
	move.l	%d0,%d1
	jbeq	3f
	btst	#6,ROUNDING(%a6)
	jbne	IntToExt_slow
	movem.l	%d2-%d3,-(%sp)
	kept_status %d3
	move.l	#0x401e0000,%d2
	tst.l	%d0
	jbpl	1f
	neg.l	%d0
	bset	#31,%d2
	or.l	#NEGATIVE,%d3
1:	bfffo	%d0{#0:#32},%d1
	lsl.l	%d1,%d0
	swap	%d1
	sub.l	%d1,%d2
	move.l	%d2,(%a0)
	move.l	%d0,4(%a0)
	clr.l	8(%a0)
	move.l	%d3,FPSR(%a6)
	movem.l	(%sp)+,%d2-%d3
	rts
3:	kept_status %d1
	or.l	#ZERO,%d1
	move.l	%d1,FPSR(%a6)
	move.l	%d0,(%a0)
	move.l	%d0,4(%a0)
	move.l	%d0,8(%a0)
	rts
	slow	IntToExt

| The formats are numbered as in the source specifier of fmove.
	entry	GenericToExt
	and.w	#7,%d0
	jbeq	1f
	subq.w	#1,%d0
	jbeq	SingleToExt_entry
	subq.w	#1,%d0
	jbeq	5f
	subq.w	#3,%d0
	jbeq	DoubleToExt_entry
	addq.w	#1,%d0
	jbeq	2f
	subq.w	#2,%d0
	jbeq	3f
	addq.w	#6,%d0
	jra	GenericToExt_slow
1:	move.l	(%a0),%d0
	jra	4f
2:	move.w	(%a0),%d0
	ext.l	%d0
	jra	4f
3:	move.b	(%a0),%d0
	extb.l	%d0
4:	move.l	%a1,%a0
	jra	IntToExt_entry
5:	move.l	(%a0)+,(%a1)
	move.l	(%a0)+,4(%a1)
	move.l	(%a0),8(%a1)
	move.l	%a1,%a0
	jra	ExtNormalize_entry
	slow	GenericToExt

	entry	ExtToGeneric
	move.l	%d1,-(%sp)
	move.l	4(%a0),%d1
	jbmi	7f
	or.l	8(%a0),%d1
	jbne	4f
7:	move.w	(%a0),%d1
	and.w	#0x7fff,%d1
	cmp.w	#0x7fff,%d1
	jbeq	4f
	and.w	#7,%d0
	jbeq	1f
	cmp.w	#1,%d0
	jbeq	5f
	cmp.w	#5,%d0
	jbeq	6f
	cmp.w	#4,%d0
	jbeq	2f
	cmp.w	#6,%d0
	jbeq	3f
	jra	4f
1:	cmp.w	#0x3fff+31,%d1
	jbcc	4f
	addq.l	#4,%sp
	jbsr	to_integer
	move.l	%d0,(%a1)
	rts
2:	cmp.w	#0x3fff+15,%d1
	jbcc	4f
	addq.l	#4,%sp
	jbsr	to_integer
	move.w	%d0,(%a1)
	rts
3:	cmp.w	#0x3fff+7,%d1
	jbcc	4f
	addq.l	#4,%sp
	jbsr	to_integer
	move.b	%d0,(%a1)
	rts
5:	addq.l	#4,%sp
	jra	ExtToSingle_entry
6:	addq.l	#4,%sp
	jra	ExtToDouble_entry
4:	move.l	(%sp)+,%d1
	slow	ExtToGeneric

	entry	SingleToExt
	move.l	(%a0),%d0
	move.l	%d0,%d1
	lsl.l	#8,%d1
	swap	%d0
	lsr.w	#7,%d0
	and.l	#0xff,%d0
	jbeq	2f
	cmp.w	#0xff,%d0
	jbeq	SingleToExt_slow
	add.w	#0x3f80,%d0
	bset	#31,%d1
	move.l	%d1,4(%a1)
	kept_status %d1
	tst.b	(%a0)
	jbpl	1f
	bset	#15,%d0
	or.l	#NEGATIVE,%d1
1:	move.w	%d0,(%a1)
	clr.w	2(%a1)
	clr.l	8(%a1)
	move.l	%d1,FPSR(%a6)
	rts
2:	move.l	(%a0),%d1
	add.l	%d1,%d1
	jbne	SingleToExt_slow
	jra	ieee_zero
	slow	SingleToExt

| Store the zero whose sign is that of the byte at a0.
ieee_zero:
	kept_status %d1
	or.l	#ZERO,%d1
	moveq	#0,%d0
	tst.b	(%a0)
	jbpl	1f
	bset	#31,%d0
	or.l	#NEGATIVE,%d1
1:	move.l	%d0,(%a1)
	clr.l	4(%a1)
	clr.l	8(%a1)
	move.l	%d1,FPSR(%a6)
	rts

	entry	DoubleToExt
	btst	#6,ROUNDING(%a6)
	jbne	DoubleToExt_slow
	move.w	(%a0),%d0
	lsr.w	#4,%d0
	and.l	#0x7ff,%d0
	jbeq	2f
	cmp.w	#0x7ff,%d0
	jbeq	DoubleToExt_slow
	add.w	#0x3c00,%d0
	kept_status %d1
	tst.b	(%a0)
	jbpl	1f
	bset	#15,%d0
	or.l	#NEGATIVE,%d1
1:	move.l	%d1,FPSR(%a6)
	swap	%d0
	clr.w	%d0
	movem.l	%d2-%d4,-(%sp)
	movem.l	(%a0),%d1-%d2
	moveq	#11,%d3
	lsl.l	%d3,%d1
	bset	#31,%d1
	move.l	%d2,%d4
	lsl.l	%d3,%d2
	moveq	#21,%d3
	lsr.l	%d3,%d4
	or.l	%d4,%d1
	movem.l	%d0-%d2,(%a1)
	movem.l	(%sp)+,%d2-%d4
	rts
2:	move.l	(%a0),%d1
	add.l	%d1,%d1
	or.l	4(%a0),%d1
	jbeq	ieee_zero
	slow	DoubleToExt
#endif
