"""Regression tests for Nintendo SDK 18+ (EoW v1.1.0) DT_GNU_HASH & DT_RELR loading (fixes #5)."""
from __future__ import annotations

import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / "third_party" / "upstream" / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import nso as nso_mod  # noqa: E402


def _build_synthetic_sdk18_nso(path: Path) -> Path:
    """Create a minimal uncompressed NSO0 with DT_GNU_HASH (no DT_HASH) and DT_RELR."""
    # Layout in memory:
    # 0x0000: text (0x100 bytes), word[1] = mod0_off = 0x10
    # 0x0100: rodata (0x300 bytes) -> .dynamic, .dynsym, .dynstr, .gnu.hash, .relr.dyn
    # 0x0400: data (0x100 bytes)   -> relocation targets for DT_RELR
    text = bytearray(0x100)
    mod0_off = 0x10
    struct.pack_into("<I", text, 4, mod0_off)
    dyn_off = 0x100
    struct.pack_into(
        "<4s6i",
        text,
        mod0_off,
        b"MOD0",
        dyn_off - mod0_off,  # dynamic
        0x500 - mod0_off,    # bss_start
        0x500 - mod0_off,    # bss_end
        0x500 - mod0_off,    # eh_start
        0x500 - mod0_off,    # eh_end
        0x400 - mod0_off,    # module_obj
    )

    ro = bytearray(0x300)
    strtab_off = 0x180  # mem offset 0x280
    symtab_off = 0x100  # mem offset 0x200 (4 symbols * 24 = 96 bytes -> 0x60)
    gnuhash_off = 0x200 # mem offset 0x300
    relr_off = 0x240    # mem offset 0x340

    # Strings: \0 + "_ZN2nn4init5StartEv\0" + "foo_export\0"
    s0 = b"\x00"
    s1 = b"_ZN2nn4init5StartEv\x00"
    s2 = b"foo_export\x00"
    strtab = s0 + s1 + s2
    ro[strtab_off : strtab_off + len(strtab)] = strtab

    # 3 dynsyms:
    # 0: STN_UNDEF
    # 1: _ZN2nn4init5StartEv (defined, value=0x40)
    # 2: foo_export (defined, value=0x60)
    syms = [
        (0, 0, 0, 0, 0, 0),
        (1, 0x12, 0, 1, 0x40, 0x20),
        (1 + len(s1), 0x12, 0, 1, 0x60, 0x10),
    ]
    for idx, (name, info, other, shndx, val, sz) in enumerate(syms):
        struct.pack_into("<IBBHQQ", ro, symtab_off + idx * 24, name, info, other, shndx, val, sz)

    # DT_GNU_HASH header: nbuckets=2, symoffset=1, bloom_size=1, bloom_shift=6
    # bloom[0] = 0
    # buckets[0] = 1, buckets[1] = 0
    # chains[0] (sym 1) = 0x12345678 (even -> continues), chains[1] (sym 2) = 0xabcdef01 (odd -> end)
    struct.pack_into("<IIII", ro, gnuhash_off, 2, 1, 1, 6)
    struct.pack_into("<Q", ro, gnuhash_off + 16, 0)
    struct.pack_into("<II", ro, gnuhash_off + 24, 1, 0)
    struct.pack_into("<II", ro, gnuhash_off + 32, 0x12345678, 0xABCDEF01)

    # DT_RELR entries:
    # entry 0: 0x400 (even -> relocates 0x400, sets where=0x408)
    # entry 1: ((1 << 0) | (1 << 2)) << 1 | 1 -> relocates 0x408 and 0x418
    relr_entries = [0x400, (((1 << 0) | (1 << 2)) << 1) | 1]
    for idx, ent in enumerate(relr_entries):
        struct.pack_into("<Q", ro, relr_off + idx * 8, ent)

    # .dynamic at ro[0] (mem offset 0x100)
    dyn_entries = [
        (nso_mod.DT_SYMTAB, 0x100 + symtab_off),
        (nso_mod.DT_STRTAB, 0x100 + strtab_off),
        (nso_mod.DT_GNU_HASH, 0x100 + gnuhash_off),
        (nso_mod.DT_RELR, 0x100 + relr_off),
        (nso_mod.DT_RELRSZ, len(relr_entries) * 8),
        (nso_mod.DT_NULL, 0),
    ]
    for idx, (tag, val) in enumerate(dyn_entries):
        struct.pack_into("<QQ", ro, idx * 16, tag, val)

    data = bytearray(0x100)
    struct.pack_into("<Q", data, 0x00, 0x1110)  # @ 0x400
    struct.pack_into("<Q", data, 0x08, 0x2220)  # @ 0x408
    struct.pack_into("<Q", data, 0x18, 0x3330)  # @ 0x418

    # NSO0 header (0x100 bytes)
    hdr = bytearray(0x100)
    hdr[0:4] = b"NSO0"
    struct.pack_into("<I", hdr, 0x0C, 0)  # flags=0 (uncompressed)
    # text: file_off=0x100, mem_off=0x000, size=0x100
    struct.pack_into("<III", hdr, 0x10, 0x100, 0x000, len(text))
    # ro: file_off=0x200, mem_off=0x100, size=0x300
    struct.pack_into("<III", hdr, 0x20, 0x200, 0x100, len(ro))
    # data: file_off=0x500, mem_off=0x400, size=0x100
    struct.pack_into("<III", hdr, 0x30, 0x500, 0x400, len(data))
    struct.pack_into("<I", hdr, 0x3C, 0)  # bss
    struct.pack_into("<III", hdr, 0x60, len(text), len(ro), len(data))

    path.write_bytes(bytes(hdr) + bytes(text) + bytes(ro) + bytes(data))
    return path


def test_nso_parses_gnu_hash_and_relr_without_dt_hash(tmp_path: Path) -> None:
    nso_path = _build_synthetic_sdk18_nso(tmp_path / "sdk")
    parsed = nso_mod.Nso(str(nso_path))

    export_names = {s[0]: s[3] for s in parsed.exports()}
    assert export_names["_ZN2nn4init5StartEv"] == 0x40
    assert export_names["foo_export"] == 0x60
    assert len(parsed.syms) == 3

    relr_map = {r[0]: r[3] for r in parsed.relocs if r[1] == nso_mod.R_AARCH64_RELATIVE}
    assert relr_map == {0x400: 0x1110, 0x408: 0x2220, 0x418: 0x3330}


def test_loader_c_implements_gnu_hash_and_relr() -> None:
    src = (ROOT / "third_party" / "upstream" / "runtime" / "loader.c").read_text(encoding="utf-8")
    for token in ("DT_GNU_HASH = 0x6ffffef5", "DT_RELR = 36", "DT_RELRSZ = 35", "case DT_GNU_HASH:", "if (relr && relrsz)"):
        assert token in src, f"Missing {token!r} in loader.c"
