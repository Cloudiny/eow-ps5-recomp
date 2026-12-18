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

PROJECT_ROOT = Path(__file__).resolve().parent.parent

FONT_CANDIDATES = (
    str(PROJECT_ROOT / "ps5" / "DejaVuSans-Bold.ttf"),
    str(PROJECT_ROOT / "ps5" / "DejaVuSans.ttf"),
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)


def _load_bold_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for p in FONT_CANDIDATES:
        if Path(p).is_file():
            return ImageFont.truetype(p, size)
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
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


# Unicode Private Use Area codepoints in Pictogram.bffnt -> PlayStation button kind
PICTOGRAM_CODEPOINTS = {
    0xE0A0: "circle",    # Switch A (filled)
    0xE0A1: "cross",     # Switch B (filled)
    0xE0A2: "triangle",  # Switch X (filled)
    0xE0A3: "square",    # Switch Y (filled)
    0xE0A4: "L1",        # Switch L
    0xE0A5: "R1",        # Switch R
    0xE0A6: "L2",        # Switch ZL
    0xE0A7: "R2",        # Switch ZR
    0xE0B3: "options",   # Switch +
    0xE0B4: "touchpad",  # Switch -
    0xE0E0: "circle",    # Switch A (alt)
    0xE0E1: "cross",     # Switch B (alt)
    0xE0E2: "triangle",  # Switch X (alt)
    0xE0E3: "square",    # Switch Y (alt)
    0xE0E4: "L1",        # Switch L (alt)
    0xE0E5: "R1",        # Switch R (alt)
    0xE0E6: "L2",        # Switch ZL (alt)
    0xE0E7: "R2",        # Switch ZR (alt)
    0xE0EF: "options",   # Switch + (alt)
    0xE0F0: "touchpad",  # Switch - (alt)
}

_BC7_W4 = (0, 4, 9, 13, 17, 21, 26, 30, 34, 38, 43, 47, 51, 55, 60, 64)


def encode_bc7_mode6_block(pixels: list[tuple[int, int, int, int]]) -> bytes:
    """Encode 16 RGBA pixels (4x4 block) into a 16-byte BC7 Mode 6 block (RGBA7777 + p-bits)."""
    # Find min/max endpoints across RGBA (monochrome white-on-dark glyphs are near-collinear)
    e0 = [
        min(p[0] for p in pixels),
        min(p[1] for p in pixels),
        min(p[2] for p in pixels),
        min(p[3] for p in pixels),
    ]
    e1 = [
        max(p[0] for p in pixels),
        max(p[1] for p in pixels),
        max(p[2] for p in pixels),
        max(p[3] for p in pixels),
    ]
    # Quantize to 7 bits + shared p-bit per endpoint
    p0 = (e0[3] & 1)
    p1 = (e1[3] & 1)
    r0, g0, b0, a0 = e0[0] >> 1, e0[1] >> 1, e0[2] >> 1, e0[3] >> 1
    r1, g1, b1, a1 = e1[0] >> 1, e1[1] >> 1, e1[2] >> 1, e1[3] >> 1

    c0 = ((r0 << 1) | p0, (g0 << 1) | p0, (b0 << 1) | p0, (a0 << 1) | p0)
    c1 = ((r1 << 1) | p1, (g1 << 1) | p1, (b1 << 1) | p1, (a1 << 1) | p1)

    pal = [
        (
            ((64 - w) * c0[0] + w * c1[0] + 32) >> 6,
            ((64 - w) * c0[1] + w * c1[1] + 32) >> 6,
            ((64 - w) * c0[2] + w * c1[2] + 32) >> 6,
            ((64 - w) * c0[3] + w * c1[3] + 32) >> 6,
        )
        for w in _BC7_W4
    ]
    idxs = []
    for pr, pg, pb, pa in pixels:
        best_j = min(
            range(16),
            key=lambda j: (pr - pal[j][0]) ** 2 + (pg - pal[j][1]) ** 2 + (pb - pal[j][2]) ** 2 + (pa - pal[j][3]) ** 2,
        )
        idxs.append(best_j)

    # Anchor constraint for Mode 6: index 0 MSB must be 0 (< 8)
    if idxs[0] >= 8:
        r0, r1 = r1, r0
        g0, g1 = g1, g0
        b0, b1 = b1, b0
        a0, a1 = a1, a0
        p0, p1 = p1, p0
        idxs = [15 - i for i in idxs]

    bits = 1 << 6  # Mode 6
    bits |= (r0 & 0x7F) << 7
    bits |= (r1 & 0x7F) << 14
    bits |= (g0 & 0x7F) << 21
    bits |= (g1 & 0x7F) << 28
    bits |= (b0 & 0x7F) << 35
    bits |= (b1 & 0x7F) << 42
    bits |= (a0 & 0x7F) << 49
    bits |= (a1 & 0x7F) << 56
    bits |= (p0 & 1) << 63
    bits |= (p1 & 1) << 64
    bits |= (idxs[0] & 0x7) << 65
    pos = 68
    for i in range(1, 16):
        bits |= (idxs[i] & 0xF) << pos
        pos += 4
    return bits.to_bytes(16, "little")


def _tegra_gob_offset(xb: int, y: int, width_gobs: int, bh_log2: int) -> int:
    block_size = 512 << bh_log2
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
    return block_y * width_gobs * block_size + gob_x * block_size + gob_in_block_y * 512 + intra


def patch_pictogram_bffnt(src_bffnt: Path, dst_bffnt: Path) -> int:
    """Patch PlayStation DualSense glyphs in-place inside Pictogram.bffnt (BC7 Mode 6)."""
    buf = bytearray(src_bffnt.read_bytes())
    tglp = buf.find(b"TGLP")
    bntx_off = buf.find(b"BNTX")
    if tglp < 0 or bntx_off < 0:
        return 0
    cw, ch, scnt, _maxw, _ssz, _base, _sfmt, cols, rows, sw, sh, _sdoff = struct.unpack(
        "<BBBB I HHHHHH I", buf[tglp + 8 : tglp + 32]
    )
    ptrs_off = struct.unpack("<Q", buf[bntx_off + 0x28 : bntx_off + 0x30])[0]
    bo = struct.unpack("<Q", buf[bntx_off + ptrs_off : bntx_off + ptrs_off + 8])[0]
    mip_ptr = struct.unpack("<Q", buf[bntx_off + bo + 0x70 : bntx_off + bo + 0x78])[0]
    tex_rel = struct.unpack("<Q", buf[bntx_off + mip_ptr : bntx_off + mip_ptr + 8])[0]
    tex_base = bntx_off + tex_rel

    # Build codepoint -> glyph index map from CMAP tables (BFFNT v4.1)
    cmap_dict: dict[int, int] = {}
    pos = 0
    while True:
        cm = buf.find(b"CMAP", pos)
        if cm < 0:
            break
        c0, c1, mtype, _pad, _nxt = struct.unpack("<IIHHI", buf[cm + 8 : cm + 24])
        if mtype == 0:
            g0 = struct.unpack("<H", buf[cm + 24 : cm + 26])[0]
            for c in range(c0, c1 + 1):
                cmap_dict[c] = g0 + (c - c0)
        elif mtype == 1:
            for k in range(c1 - c0 + 1):
                g = struct.unpack("<H", buf[cm + 24 + k * 2 : cm + 26 + k * 2])[0]
                if g != 0xFFFF:
                    cmap_dict[c0 + k] = g
        pos = cm + 4

    wb, hb = sw // 4, sh // 4
    row_bytes = wb * 16
    width_gobs = (row_bytes + 63) // 64
    bh_log2 = 4  # 1024x1024 BC7 array (256 block rows -> 32 GOB rows -> Tegra bh_log2=4)
    sheet_stride = (sw // 4) * (sh // 4) * 16  # 0x100000 per 1024x1024 BC7 sheet
    per_sheet = cols * rows
    cell_step_x = cw + 1
    cell_step_y = ch + 1

    # Pre-render 80x80 DualSense icons (flipped vertically because Pictogram.bffnt sheets are stored bottom-up)
    icons: dict[str, Image.Image] = {}
    for kind in set(PICTOGRAM_CODEPOINTS.values()):
        icons[kind] = render_ps_button(kind, (255, 255, 255, 255), size=80).transpose(Image.Transpose.FLIP_TOP_BOTTOM)

    patched = 0
    for code, kind in PICTOGRAM_CODEPOINTS.items():
        g = cmap_dict.get(code)
        if g is None:
            continue
        sheet = g // per_sheet
        if sheet >= scnt:
            continue
        rem = g % per_sheet
        row, col = rem // cols, rem % cols
        # Pictogram.bffnt sheets are stored bottom-up (y_tex = sh - y_top), aligned to 4x4 BC7 blocks
        x0 = col * cell_step_x + 1
        x1 = x0 + cw
        y0 = sh - (row + 1) * cell_step_y + 1
        y1 = y0 + ch
        bx0 = (x0 + 3) // 4
        by0 = (y0 + 3) // 4
        bx1 = x1 // 4
        by1 = y1 // 4
        box_w = (bx1 - bx0) * 4
        box_h = (by1 - by0) * 4
        canvas = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
        icon = icons[kind]
        canvas.paste(icon, ((box_w - icon.width) // 2, (box_h - icon.height) // 2))
        px = canvas.load()

        sheet_off = tex_base + sheet * sheet_stride
        for by in range(by0, by1):
            for bx in range(bx0, bx1):
                lx = (bx - bx0) * 4
                ly = (by - by0) * 4
                blk_px = [px[lx + dx, ly + dy] for dy in range(4) for dx in range(4)]
                bc7 = encode_bc7_mode6_block(blk_px)
                dst_off = sheet_off + _tegra_gob_offset(bx * 16, by, width_gobs, bh_log2)
                buf[dst_off : dst_off + 16] = bc7
        patched += 1

    dst_bffnt.parent.mkdir(parents=True, exist_ok=True)
    dst_bffnt.write_bytes(buf)
    return patched


def generate_eow_ps_prompts(romfs_dir: Path, out_dir: Path, layout: str = "western") -> list[Path]:
    """Generate patched Keep.arc, GameMain.arc, and Pictogram.bffnt with DualSense icons."""
    (void_layout := layout)
    romfs_root = Path(romfs_dir)
    if not (romfs_root / "region_common").is_dir() and (romfs_root / "romfs" / "region_common").is_dir():
        romfs_root = romfs_root / "romfs"

    out_path = Path(out_dir)
    patch_root = out_path if out_path.name.startswith("romfs-patches-ps") else (out_path / "romfs-patches-ps")

    encoded: dict[str, bytes] = {}
    for tname, (kind, color) in BUTTON_SPECS.items():
        img = render_ps_button(kind, color, size=48)
        encoded[tname] = encode_image_bc3_swizzled(img, bh_log2=1)

    written: list[Path] = []
    for rel in ("region_common/ui/Keep.arc", "region_common/ui/GameMain.arc"):
        src = romfs_root / rel
        if not src.is_file():
            continue
        dst = patch_root / rel
        count = patch_ui_arc(src, dst, encoded)
        print(f"[ps-prompts] Patched {count} DualSense button icons in {rel} -> {dst}")
        written.append(dst)

    pic_src = romfs_root / "region_common" / "ui" / "Pictogram.bffnt"
    if pic_src.is_file():
        pic_dst = patch_root / "region_common" / "ui" / "Pictogram.bffnt"
        pcount = patch_pictogram_bffnt(pic_src, pic_dst)
        print(f"[ps-prompts] Patched {pcount} DualSense inline glyphs in region_common/ui/Pictogram.bffnt -> {pic_dst}")
        written.append(pic_dst)
    return written


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate PlayStation DualSense button prompts for EoW PS5")
    ap.add_argument("--romfs-dir", required=True, help="Path to user's extracted romfs (or game_dir containing romfs/)")
    ap.add_argument("--out-dir", required=True, help="Output bundle or romfs-patches-ps directory")
    ap.add_argument("--layout", choices=("western", "nintendo"), default="western", help="Prompt layout label")
    args = ap.parse_args()
    written = generate_eow_ps_prompts(Path(args.romfs_dir), Path(args.out_dir), layout=args.layout)
    if not written:
        print("[ps-prompts] Warning: no UI archives found in romfs-dir", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
