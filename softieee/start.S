| Program entry and installation of the trap handler.
	.globl	_start, replace_vectors
	.section .text.start,"ax"
_start:	movem.l	%d2-%d7/%a2-%a6,-(%sp)
	move.l	4.w,-(%sp)
	move.l	%a0,-(%sp)
	jbsr	install
	addq.l	#8,%sp
	movem.l	(%sp)+,%d2-%d7/%a2-%a6
	rts

| Called through Supervisor().
replace_vectors:
	movec	%vbr,%a0
	move.w	%sr,-(%sp)
	or.w	#0x700,%sr
	move.l	11*4(%a0),previous_line_f
	move.l	60*4(%a0),previous_unimplemented_ea
	move.l	#trap_entry,%d0
	move.l	%d0,11*4(%a0)
	move.l	%d0,60*4(%a0)
	move.w	(%sp)+,%sr
	rte
