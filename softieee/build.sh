#!/bin/sh
# Compile the library and its test driver to relocatable ELF images.
set -eu
output=${1:?Usage: build.sh OUTPUT}
cd "$(dirname "$0")"
mkdir -p "$output"
python3 tables.py >"$output/tables.h"
compile() {
    m68k-linux-gnu-gcc -m68060 -msoft-float -O2 -fomit-frame-pointer \
        -ffreestanding -fno-asynchronous-unwind-tables -fno-tree-loop-distribute-patterns \
        -nostdlib -Wall -Wextra -Werror -I"$output" -Wl,-q,-T,library.ld,-e,_start,--build-id=none "$@"
}
compile -o "$output/softieee.elf" entry.S glue.S basic.S softieee.c
compile -o "$output/FastFPU.elf" start.S handler.S emulator.c softieee.c
compile -DROUND_INTEGERS -o "$output/FastFPU-rounding.elf" start.S handler.S emulator.c softieee.c
compile -o "$output/driver.elf" driver.S
