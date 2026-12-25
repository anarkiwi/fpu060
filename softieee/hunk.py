"""Convert a single-section m68k ELF image linked at zero to an AmigaOS load file."""

import struct
import sys
from pathlib import Path

from amitools.binfmt.elf.ELFReader import ELFReader

R_68K_32 = 1
HEADER, CODE, RELOC32, END = 0x3F3, 0x3E9, 0x3EC, 0x3F2


def convert(source, destination):
    with open(source, "rb") as stream:
        sections = ELFReader().load(stream).sections
    text = next(s for s in sections if s.name_str == b".text")
    code = text.data + bytes(-len(text.data) % 4)
    relocs = [r.offset for r in text.get_rela() if r.type_ == R_68K_32]
    size = len(code) // 4
    words = [HEADER, 0, 1, 0, 0, size, CODE, size]
    tail = [RELOC32, len(relocs), 0, *relocs, 0] if relocs else []
    Path(destination).write_bytes(
        struct.pack(f">{len(words)}I", *words)
        + code
        + struct.pack(f">{len(tail) + 1}I", *tail, END)
    )


if __name__ == "__main__":
    convert(*sys.argv[1:])
