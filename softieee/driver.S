| Batch driver: replay 64-byte records from "cases" through softieee.library.
| Record: vector.l d0.l d1.l fpcr.l fpsr.l a0[12] a1[12] clobbered.l spare[16]
| The call site address replaces vector, so an instruction hook can count calls.
	.equ	SIZE, 64
	.equ	COUNT, 512
	.equ	OpenLibrary, -552
	.equ	CloseLibrary, -414
	.equ	Open, -30
	.equ	Close, -36
	.equ	Read, -42
	.equ	Write, -48
	.equ	SetFPCR, -108
	.equ	SetFPSR, -114
	.text
	.globl	_start
_start:	movem.l	%d2-%d7/%a2-%a6,-(%sp)
	move.l	4.w,%a6
	lea	dosname(%pc),%a1
	moveq	#0,%d0
	jsr	OpenLibrary(%a6)
	move.l	%d0,%a5
	lea	mathname(%pc),%a1
	moveq	#40,%d0
	jsr	OpenLibrary(%a6)
	move.l	%d0,%a4
	tst.l	%d0
	beq	fail
	jbsr	describe
	move.l	%a5,%a6
	lea	input(%pc),%a0
	move.l	%a0,%d1
	move.l	#1005,%d2
	jsr	Open(%a6)
	move.l	%d0,%d6
	lea	output(%pc),%a0
	move.l	%a0,%d1
	move.l	#1006,%d2
	jsr	Open(%a6)
	move.l	%d0,%d7
batch:	move.l	%a5,%a6
	move.l	%d6,%d1
	lea	buffer(%pc),%a2
	move.l	%a2,%d2
	move.l	#SIZE*COUNT,%d3
	jsr	Read(%a6)
	move.l	%d0,%d5
	ble	done
	move.l	%a4,%a6
	move.l	%d5,%d4
	lsr.l	#6,%d4
record:	move.l	12(%a2),%d0
	moveq	#-1,%d1
	jsr	SetFPCR(%a6)
	move.l	16(%a2),%d0
	moveq	#-1,%d1
	jsr	SetFPSR(%a6)
	move.l	%a4,%a3
	sub.l	(%a2),%a3
	lea	call(%pc),%a0
	move.l	%a0,(%a2)
	movem.l	%d2-%d7/%a2-%a6,-(%sp)
	movem.l	4(%a2),%d0-%d1
	lea	20(%a2),%a0
	lea	32(%a2),%a1
call:	jsr	(%a3)
	movem.l	%d2-%d7/%a2-%a6,-(%sp)
	lea	44(%sp),%a0
	move.l	%sp,%a1
	moveq	#0,%d2
	moveq	#10,%d1
check:	cmpm.l	(%a0)+,(%a1)+
	jbeq	same
	addq.l	#1,%d2
same:	dbf	%d1,check
	move.l	%d2,%d1
	lea	44(%sp),%sp
	movem.l	(%sp)+,%d2-%d7/%a2-%a6
	move.l	%d0,4(%a2)
	move.l	%d1,44(%a2)
	moveq	#0,%d0
	moveq	#0,%d1
	jsr	SetFPSR(%a6)
	move.l	%d0,16(%a2)
	lea	SIZE(%a2),%a2
	subq.l	#1,%d4
	bne	record
	move.l	%a5,%a6
	move.l	%d7,%d1
	lea	buffer(%pc),%a0
	move.l	%a0,%d2
	move.l	%d5,%d3
	jsr	Write(%a6)
	bra	batch
done:	move.l	%d6,%d1
	jsr	Close(%a6)
	move.l	%d7,%d1
	jsr	Close(%a6)
	move.l	4.w,%a6
	move.l	%a4,%a1
	jsr	CloseLibrary(%a6)
	moveq	#0,%d0
	jra	exit
fail:	moveq	#20,%d0
exit:	move.l	%d0,-(%sp)
	move.l	4.w,%a6
	move.l	%a5,%a1
	jsr	CloseLibrary(%a6)
	move.l	(%sp)+,%d0
	movem.l	(%sp)+,%d2-%d7/%a2-%a6
	rts
| Write the addresses of two bases, their status after setting it in the
| first, and the first base's public header to "library".
describe:
	lea	buffer(%pc),%a2
	lea	mathname(%pc),%a1
	moveq	#40,%d0
	jsr	OpenLibrary(%a6)
	move.l	%d0,%a3
	movem.l	%a3-%a4,(%a2)
	move.l	%a4,%a6
	move.l	#0x08000208,%d0
	moveq	#-1,%d1
	jsr	SetFPSR(%a6)
	move.l	%a3,%a6
	moveq	#0,%d0
	moveq	#0,%d1
	jsr	SetFPSR(%a6)
	move.l	%d0,8(%a2)
	moveq	#8,%d1
	lea	12(%a2),%a0
	move.l	%a4,%a1
copy:	move.l	(%a1)+,(%a0)+
	dbf	%d1,copy
	move.l	4.w,%a6
	move.l	%a3,%a1
	jsr	CloseLibrary(%a6)
	move.l	%a5,%a6
	lea	header(%pc),%a0
	move.l	%a0,%d1
	move.l	#1006,%d2
	jsr	Open(%a6)
	move.l	%d0,%d4
	move.l	%d4,%d1
	move.l	%a2,%d2
	moveq	#48,%d3
	jsr	Write(%a6)
	move.l	%d4,%d1
	jmp	Close(%a6)
header:	.asciz	"sys:library"
	.balign	2
dosname: .asciz	"dos.library"
mathname: .asciz "softieee.library"
input:	.asciz	"sys:cases"
output:	.asciz	"sys:results"
	.balign	4
buffer:	.space	SIZE*COUNT
