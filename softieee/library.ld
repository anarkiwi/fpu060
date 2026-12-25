SECTIONS
{
  .text 0 : { *(.text.start) *(.text) *(.rodata .rodata.*) *(.text.unlikely .text.*) *(.data .data.* .bss COMMON) }
  /DISCARD/ : { *(.comment) *(.note*) *(.eh_frame*) }
}
