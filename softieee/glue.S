| Register interface of the functions that are implemented only in softieee.c.
	.macro	glue name
	.globl	\name\()_entry
\name\()_entry:
	movem.l	%d0-%d1/%a0-%a1/%a6,-(%sp)
	jbsr	\name
	lea	20(%sp),%sp
	rts
	.endm

	.text
	.irp	name, ExtFloor,ExtCeil
	glue	\name
	.endr
	.irp	name, ExtMod,ExtRem,ExtGetExp,ExtGetMan
	glue	\name
	.endr
	.irp	name, ExtMoveCR,ExtScale,ExtSglMul,ExtSglDiv,ExtAtan,ExtSin,ExtCos
	glue	\name
	.endr
	.irp	name, ExtTan,ExtSinCos,ExtSinh,ExtCosh,ExtTanh,ExtExp,ExtLog,ExtPow
	glue	\name
	.endr
	.irp	name, ExtSqrt,ExtAsin,ExtAcos,ExtLog10
	glue	\name
	.endr
	.irp	name, ExtToPacked,PackedToExt,ExtAtan2,ExtAtanh,ExtLogXP1,ExtLog2,ExtExpM1
	glue	\name
	.endr
	.irp	name, ExtTwoToX,ExtTenToX
	glue	\name
	.endr
