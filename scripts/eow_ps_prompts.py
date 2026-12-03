#!/usr/bin/env python3
"""Generate non-destructive PlayStation DualSense button prompts for Echoes of Wisdom PS5.

Reads the user's own RomFS UI archives (`region_common/ui/Keep.arc` and `GameMain.arc`),
renders crisp 4x-supersampled DualSense glyphs (Circle, Cross, Triangle, Square, L1, R1,
L2, R2, Options, Touchpad), encodes them to BC3_SRGB (DXT5, 16 bytes per 4x4 block —
identical footprint to the original ASTC_4x4_SRGB), applies Tegra X1 block-linear swizzle,
and writes patched overlay archives into `<out_dir>/romfs-patches-ps/region_common/ui/`.

Zero copyrighted assets are stored in Git; the user's original RomFS is never modified.
"""
from __future__ import annotations

import argparse
import math
import struct
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

# BNTX surface format codes
BNTX_FMT_ASTC_4X4_SRGB = 0x2D06
BNTX_FMT_BC3_SRGB = 0x1C06

# Positional mapping matching EoWRecomp bindings.c (Switch A/B/X/Y -> PS5 physical buttons)
BUTTON_SPECS = {
    "ButtonA_00^w": ("circle", (255, 108, 108, 255)),     # East  -> Circle
    "ButtonB_00^w": ("cross", (102, 178, 255, 255)),      # South -> Cross
    "ButtonX_00^w": ("triangle", (78, 232, 172, 255)),    # North -> Triangle
    "ButtonY_00^w": ("square", (236, 128, 212, 255)),     # West  -> Square
    "ButtonL_00^w": ("L1", (245, 245, 248, 255)),
    "ButtonR_00^w": ("R1", (245, 245, 248, 255)),
    "ButtonZL_00^w": ("L2", (245, 245, 248, 255)),
    "ButtonZR_00^w": ("R2", (245, 245, 248, 255)),
    "ButtonPlus_00^w": ("options", (245, 245, 248, 255)),
    "ButtonMinus_00^w": ("touchpad", (245, 245, 248, 255)),
}

FONT_CANDIDATES = (
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
)


def _load_bold_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for p in FONT_CANDIDATES:
        if Path(p).is_file():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def render_ps_button(kind: str, accent: tuple[int, int, int, int], size: int = 48) -> Image.Image:
    """Render a crisp PlayStation DualSense button icon at 4x supersampling.

    Styled after Echoes of Wisdom's native monochrome-white HUD buttons (which the
    game's UI shader tints into warm parchment/gold) with bold dark-ink PlayStation
    glyphs so they stay razor-sharp at 48x48 and match the game's art direction.
    """
    (void_accent := accent)
    S = size * 4  # 192x192
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # White solid badge (tinted by the game's UI shader) + dark ink glyph
    badge_fill = (255, 255, 255, 255)
    ink = (20, 18, 16, 255)
    cx, cy = S // 2, S // 2

    if kind in ("circle", "cross", "triangle", "square"):
        m = 10
        d.ellipse((m, m, S - m, S - m), fill=badge_fill)
        lw = 18
        if kind == "circle":
            r = 46
            d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=ink, width=lw)
        elif kind == "cross":
            r = 40
            d.line((cx - r, cy - r, cx + r, cy + r), fill=ink, width=lw)
            d.line((cx - r, cy + r, cx + r, cy - r), fill=ink, width=lw)
            cr = lw // 2
            for px, py in ((cx - r, cy - r), (cx + r, cy + r), (cx - r, cy + r), (cx + r, cy - r)):
                d.ellipse((px - cr, py - cr, px + cr, py + cr), fill=ink)
        elif kind == "square":
            r = 40
            d.rectangle((cx - r, cy - r, cx + r, cy + r), outline=ink, width=lw)
        elif kind == "triangle":
            r = 48
            pts = [
                (cx, cy - r),
                (cx - int(r * 0.92), cy + int(r * 0.72)),
                (cx + int(r * 0.92), cy + int(r * 0.72)),
            ]
            d.polygon(pts, outline=ink, width=lw)
    elif kind in ("L1", "R1", "L2", "R2"):
        mx, my = 8, 28
        rad = 42 if kind in ("L1", "R1") else 24
        d.rounded_rectangle((mx, my, S - mx, S - my), radius=rad, fill=badge_fill)
        font = _load_bold_font(82)
        bbox = d.textbbox((0, 0), kind, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        d.text((cx - tw / 2 - bbox[0], cy - th / 2 - bbox[1]), kind, fill=ink, font=font)
    elif kind == "options":
        d.rounded_rectangle((42, 12, S - 42, S - 12), radius=52, fill=badge_fill)
        for dy in (-32, 0, 32):
            d.rounded_rectangle((66, cy + dy - 7, S - 66, cy + dy + 7), radius=6, fill=ink)
    elif kind == "touchpad":
        d.rounded_rectangle((10, 28, S - 10, S - 28), radius=24, fill=badge_fill)
        d.rounded_rectangle((32, 50, S - 32, S - 50), radius=10, outline=ink, width=10)

    return img.resize((size, size), Image.Resampling.LANCZOS)


def _rgb888_to_565(r: int, g: int, b: int) -> int:
    return ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)


def _rgb565_to_888(c: int) -> tuple[int, int, int]:
    r = ((c >> 11) & 31) * 255 // 31
    g = ((c >> 5) & 63) * 255 // 63
    b = (c & 31) * 255 // 31
    return r, g, b


def encode_bc3_block(pixels: list[tuple[int, int, int, int]]) -> bytes:
    """Encode 16 RGBA pixels (4x4 block) to a 16-byte BC3 (DXT5) block."""
    # 1. Alpha block (8 bytes): 8-value interpolated range (a0 > a1)
    alphas = [p[3] for p in pixels]
    a_min, a_max = min(alphas), max(alphas)
    if a_max == a_min:
        a0, a1 = a_max, a_min
        a_bits = 0
    else:
        a0, a1 = a_max, a_min
        pal_a = [
            a0,
            a1,
            (6 * a0 + 1 * a1) // 7,
            (5 * a0 + 2 * a1) // 7,
            (4 * a0 + 3 * a1) // 7,
            (3 * a0 + 4 * a1) // 7,
            (2 * a0 + 5 * a1) // 7,
            (1 * a0 + 6 * a1) // 7,
        ]
        a_bits = 0
        for i, a in enumerate(alphas):
            best_j = min(range(8), key=lambda j: abs(a - pal_a[j]))
            a_bits |= best_j << (3 * i)
    alpha_bytes = struct.pack("<BB", a0, a1) + a_bits.to_bytes(6, "little")

    # 2. Color block (8 bytes): opaque-pixel bounding box endpoints
    opaque = [p for p in pixels if p[3] >= 16] or pixels
    r0 = max(p[0] for p in opaque)
    g0 = max(p[1] for p in opaque)
    b0 = max(p[2] for p in opaque)
    r1 = min(p[0] for p in opaque)
    g1 = min(p[1] for p in opaque)
    b1 = min(p[2] for p in opaque)

    c0 = _rgb888_to_565(r0, g0, b0)
    c1 = _rgb888_to_565(r1, g1, b1)
    if c0 < c1:
        c0, c1 = c1, c0
    if c0 == c1:
        c_bits = 0
    else:
        p0 = _rgb565_to_888(c0)
        p1 = _rgb565_to_888(c1)
        p2 = ((2 * p0[0] + p1[0]) // 3, (2 * p0[1] + p1[1]) // 3, (2 * p0[2] + p1[2]) // 3)
        p3 = ((p0[0] + 2 * p1[0]) // 3, (p0[1] + 2 * p1[1]) // 3, (p0[2] + 2 * p1[2]) // 3)
        pal_c = (p0, p1, p2, p3)
        c_bits = 0
        for i, (r, g, b, _) in enumerate(pixels):
            best_j = min(
                range(4),
                key=lambda j: (r - pal_c[j][0]) ** 2 + (g - pal_c[j][1]) ** 2 + (b - pal_c[j][2]) ** 2,
            )
            c_bits |= best_j << (2 * i)
    color_bytes = struct.pack("<HHI", c0, c1, c_bits)
    return alpha_bytes + color_bytes


def encode_image_bc3_swizzled(img: Image.Image, bh_log2: int = 0) -> bytes:
    """Encode an RGBA image to Tegra X1 block-linear BC3 bytes (matching tegra.c gob_offset)."""
    w, h = img.size
    wb, hb = (w + 3) // 4, (h + 3) // 4
    px = img.load()
    linear = bytearray(wb * hb * 16)
    for by in range(hb):
        for bx in range(wb):
            blk = []
            for py in range(4):
                yy = min(by * 4 + py, h - 1)
                for px_i in range(4):
                    xx = min(bx * 4 + px_i, w - 1)
                    blk.append(px[xx, yy])
            off = (by * wb + bx) * 16
            linear[off : off + 16] = encode_bc3_block(blk)

    row_bytes = wb * 16
    width_gobs = (row_bytes + 63) // 64
    gob_rows = 8 << bh_log2
    blocks_rows = (hb + gob_rows - 1) // gob_rows
    block_size = 512 << bh_log2
    total_size = blocks_rows * width_gobs * block_size
    swizzled = bytearray(total_size)

    for y in range(hb):
        for xb in range(0, row_bytes, 16):
            gob_x = xb >> 6
            gob_y = y >> 3
            block_y = gob_y >> bh_log2
            gob_in_block_y = gob_y & ((1 << bh_log2) - 1)
            xi = xb & 63
            yi = y & 7
            intra = (
                ((xi >> 5) << 8)
                | ((yi >> 1) << 6)
                | (((xi >> 4) & 1) << 5)
                | ((yi & 1) << 4)
                | (xi & 0x0F)
            )
            dst_off = block_y * width_gobs * block_size + gob_x * block_size + gob_in_block_y * 512 + intra
            src_off = y * row_bytes + xb
            swizzled[dst_off : dst_off + 16] = linear[src_off : src_off + 16]
    return bytes(swizzled)


def patch_ui_arc(src_arc: Path, dst_arc: Path, encoded_buttons: dict[str, bytes]) -> int:
    """Patch Button*_00^w textures in-place inside a SARC's timg/__Combined.bntx."""
    buf = bytearray(src_arc.read_bytes())
    if buf[:4] != b"SARC":
        raise ValueError(f"Not a SARC archive: {src_arc}")
    bom = "<" if buf[6:8] == b"\xff\xfe" else ">"
    doff = struct.unpack(bom + "I", buf[12:16])[0]
    sfat_off = struct.unpack(bom + "H", buf[4:6])[0]
    n = struct.unpack(bom + "H", buf[sfat_off + 6 : sfat_off + 8])[0]
    sfnt_off = sfat_off + 12 + n * 16

    patched_count = 0
    for i in range(n):
        e = sfat_off + 12 + i * 16
        attr = struct.unpack(bom + "I", buf[e + 4 : e + 8])[0]
        if not (attr & 0x01000000):
            continue
        noff = (attr & 0xFFFFFF) * 4 + sfnt_off + 8
        end = buf.index(b"\x00", noff)
        name = buf[noff:end].decode("utf-8", "replace")
        if not name.endswith(".bntx"):
            continue
        s, en = struct.unpack(bom + "II", buf[e + 8 : e + 16])
        bntx_base = doff + s
        cnt = struct.unpack("<I", buf[bntx_base + 0x24 : bntx_base + 0x28])[0]
        ptrs_off = struct.unpack("<Q", buf[bntx_base + 0x28 : bntx_base + 0x30])[0]
        for j in range(cnt):
            bo = struct.unpack("<Q", buf[bntx_base + ptrs_off + j * 8 : bntx_base + ptrs_off + j * 8 + 8])[0]
            nptr = struct.unpack("<Q", buf[bntx_base + bo + 0x60 : bntx_base + bo + 0x68])[0]
            nlen = struct.unpack("<H", buf[bntx_base + nptr : bntx_base + nptr + 2])[0]
            tname = buf[bntx_base + nptr + 2 : bntx_base + nptr + 2 + nlen].decode("utf-8", "replace")
            if tname not in encoded_buttons:
                continue
            w, h = struct.unpack("<II", buf[bntx_base + bo + 0x24 : bntx_base + bo + 0x2C])
            img_sz = struct.unpack("<I", buf[bntx_base + bo + 0x50 : bntx_base + bo + 0x54])[0]
            mip_ptr = struct.unpack("<Q", buf[bntx_base + bo + 0x70 : bntx_base + bo + 0x78])[0]
            tex_off = struct.unpack("<Q", buf[bntx_base + mip_ptr : bntx_base + mip_ptr + 8])[0]
            payload = encoded_buttons[tname]
            if w != 48 or h != 48 or img_sz != len(payload):
                continue
            # Patch format from ASTC_4x4_SRGB (0x2d06) to BC3_SRGB (0x1c06) and write swizzled pixels
            struct.pack_into("<I", buf, bntx_base + bo + 0x1C, BNTX_FMT_BC3_SRGB)
            buf[bntx_base + tex_off : bntx_base + tex_off + len(payload)] = payload
            patched_count += 1

    dst_arc.parent.mkdir(parents=True, exist_ok=True)
    dst_arc.write_bytes(buf)
    return patched_count


def generate_eow_ps_prompts(romfs_dir: Path, out_dir: Path) -> list[Path]:
    """Generate patched Keep.arc and GameMain.arc with DualSense button icons."""
    encoded: dict[str, bytes] = {}
    for tname, (kind, color) in BUTTON_SPECS.items():
        img = render_ps_button(kind, color, size=48)
        encoded[tname] = encode_image_bc3_swizzled(img, bh_log2=1)

    written: list[Path] = []
    for rel in ("region_common/ui/Keep.arc", "region_common/ui/GameMain.arc"):
        src = romfs_dir / rel
        if not src.is_file():
            continue
        dst = out_dir / "romfs-patches-ps" / rel
        count = patch_ui_arc(src, dst, encoded)
        print(f"[ps-prompts] Patched {count} DualSense button icons in {rel} -> {dst}")
        written.append(dst)
    return written


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate PlayStation DualSense button prompts for EoW PS5")
    ap.add_argument("--romfs-dir", required=True, help="Path to user's extracted romfs directory")
    ap.add_argument("--out-dir", required=True, help="Output bundle directory (writes romfs-patches-ps/)")
    args = ap.parse_args()
    written = generate_eow_ps_prompts(Path(args.romfs_dir), Path(args.out_dir))
    if not written:
        print("[ps-prompts] Warning: no UI archives found in romfs-dir", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
