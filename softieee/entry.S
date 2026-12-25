| Library header, per-opener bases for the functions of glue.S.
	.equ	LIBRARY_SIZE, 232
	.equ	OPEN_COUNT, 32
	.equ	NEGATIVE_SIZE, 16
	.equ	POSITIVE_SIZE, 18
	.equ	FLAGS, 14
	.equ	DELAYED_EXPUNGE, 3
	.equ	SYSBASE, 36
	.equ	ROOT, 40
	.equ	SEGMENT, 44
	.equ	FPCR, 48
	.equ	FPSR, 52
	.equ	VERSION, 40
	.equ	REVISION, 100
	.equ	PUBLIC_CLEAR, 0x10001
	.equ	AllocMem, -198
	.equ	FreeMem, -210
	.equ	CopyMem, -624
	.equ	Remove, -252
	.equ	CacheClearU, -636

	.globl	_start

	.macro	function name
	.word	\name\()_entry-vectors
	.endm

	.section .text.start,"ax"
_start:	moveq	#-1,%d0
	rts

resident:
	.word	0x4afc
	.long	resident
	.long	finish_tag
	.byte	0x80,VERSION,9,0
	.long	library_name
	.long	identifier
	.long	autoinit
finish_tag:

library_name:
	.asciz	"softieee.library"
identifier:
	.asciz	"softieee.library 40.100 (24.12.2026) amirebound clean-room\r\n"
	.balign	4
autoinit:
	.long	LIBRARY_SIZE,vectors,0,initialize

vectors:
	.word	-1
	.irp	name, Open,Close,Expunge,Null
	function \name
	.endr
	.irp	name, ExtToInt,IntToExt,ExtCmp,ExtTst,ExtAbs,ExtNeg,ExtAdd,ExtSub
	function \name
	.endr
	.irp	name, ExtMul,ExtDiv,ExtFloor,ExtCeil,ExtNormalize,SetFPCR,SetFPSR
	function \name
	.endr
	.irp	name, ExtRound,ExtRoundToZero,ExtMod,ExtRem,ExtGetExp,ExtGetMan
	function \name
	.endr
	.irp	name, ExtMoveCR,ExtScale,ExtSglMul,ExtSglDiv,ExtAtan,ExtSin,ExtCos
	function \name
	.endr
	.irp	name, ExtTan,ExtSinCos,ExtSinh,ExtCosh,ExtTanh,ExtExp,ExtLog,ExtPow
	function \name
	.endr
	.irp	name, ExtSqrt,ExtToSingle,SingleToExt,ExtAsin,ExtAcos,ExtLog10
	function \name
	.endr
	.irp	name, ExtToDouble,DoubleToExt,ExtToGeneric,GenericToExt,ExtToPacked
	function \name
	.endr
	.irp	name, PackedToExt,ExtAtan2,ExtAtanh,ExtLogXP1,ExtLog2,ExtExpM1
	function \name
	.endr
	.irp	name, ExtTwoToX,ExtTenToX
	function \name
	.endr
	.word	-1

| d0 library, a0 segment list, a6 exec
initialize:
	move.l	%a5,-(%sp)
	move.l	%d0,%a5
	move.b	#9,8(%a5)
	lea	library_name(%pc),%a1
	move.l	%a1,10(%a5)
	move.b	#6,FLAGS(%a5)
	move.l	#VERSION*65536+REVISION,20(%a5)
	lea	identifier(%pc),%a1
	move.l	%a1,24(%a5)
	move.l	%a6,SYSBASE(%a5)
	move.l	%a5,ROOT(%a5)
	move.l	%a0,SEGMENT(%a5)
	move.l	(%sp)+,%a5
	rts

| Every opener receives its own copy, holding a private FPCR and FPSR.
Open_entry:
	movem.l	%d2/%a2-%a3/%a6,-(%sp)
	move.l	ROOT(%a6),%a2
	addq.w	#1,OPEN_COUNT(%a2)
	moveq	#0,%d2
	move.w	NEGATIVE_SIZE(%a2),%d2
	moveq	#0,%d0
	move.w	POSITIVE_SIZE(%a2),%d0
	add.l	%d2,%d0
	move.l	#PUBLIC_CLEAR,%d1
	move.l	SYSBASE(%a2),%a6
	jsr	AllocMem(%a6)
	tst.l	%d0
	jbeq	no_memory
	move.l	%d0,%a3
	move.l	%a2,%a0
	sub.l	%d2,%a0
	move.l	%a3,%a1
	moveq	#0,%d0
	move.w	POSITIVE_SIZE(%a2),%d0
	add.l	%d2,%d0
	jsr	CopyMem(%a6)
	add.l	%d2,%a3
	clr.l	(%a3)
	clr.l	4(%a3)
	move.w	#1,OPEN_COUNT(%a3)
	move.b	#6,FLAGS(%a3)
	clr.l	FPCR(%a3)
	clr.l	FPSR(%a3)
	bclr	#DELAYED_EXPUNGE,FLAGS(%a2)
	jsr	CacheClearU(%a6)
	move.l	%a3,%d0
	jra	opened
no_memory:
	subq.w	#1,OPEN_COUNT(%a2)
opened:	movem.l	(%sp)+,%d2/%a2-%a3/%a6
	rts

Close_entry:
	movem.l	%a2/%a6,-(%sp)
	move.l	ROOT(%a6),%a2
	cmp.l	%a2,%a6
	jbeq	closed
	move.l	%a6,%a1
	moveq	#0,%d0
	move.w	NEGATIVE_SIZE(%a6),%d0
	sub.l	%d0,%a1
	moveq	#0,%d1
	move.w	POSITIVE_SIZE(%a6),%d1
	add.l	%d1,%d0
	move.l	SYSBASE(%a2),%a6
	jsr	FreeMem(%a6)
closed:	moveq	#0,%d0
	subq.w	#1,OPEN_COUNT(%a2)
	jbne	keep
	btst	#DELAYED_EXPUNGE,FLAGS(%a2)
	jbeq	keep
	move.l	%a2,%a6
	jbsr	Expunge_entry
keep:	movem.l	(%sp)+,%a2/%a6
	rts

Expunge_entry:
	movem.l	%d2/%a2/%a6,-(%sp)
	move.l	ROOT(%a6),%a2
	moveq	#0,%d0
	tst.w	OPEN_COUNT(%a2)
	jbeq	unused
	bset	#DELAYED_EXPUNGE,FLAGS(%a2)
	jra	expunged
unused:	move.l	SEGMENT(%a2),%d2
	move.l	SYSBASE(%a2),%a6
	move.l	%a2,%a1
	jsr	Remove(%a6)
	move.l	%a2,%a1
	moveq	#0,%d0
	move.w	NEGATIVE_SIZE(%a2),%d0
	sub.l	%d0,%a1
	moveq	#0,%d1
	move.w	POSITIVE_SIZE(%a2),%d1
	add.l	%d1,%d0
	jsr	FreeMem(%a6)
	move.l	%d2,%d0
expunged:
	movem.l	(%sp)+,%d2/%a2/%a6
	rts

Null_entry:
	moveq	#0,%d0
	rts

| Exchange the bits of a status register selected by d1.
	.macro	exchange name, offset
\name\()_entry:
	move.l	%d2,-(%sp)
	and.l	%d1,%d0
	not.l	%d1
	move.l	\offset(%a6),%d2
	and.l	%d2,%d1
	or.l	%d0,%d1
	move.l	%d1,\offset(%a6)
	move.l	%d2,%d0
	move.l	(%sp)+,%d2
	rts
	.endm

	exchange SetFPCR, FPCR
	exchange SetFPSR, FPSR
