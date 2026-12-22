"""The dashboard's favicon: one design, written as SVG (modern browsers) and ICO (for /favicon.ico requests).

The ICO holds a 32x32 PNG that is drawn here from the same shapes as the SVG, so no image
library or binary file in the repo is needed.
"""
import os
import struct
import zlib

from config import DASHBOARD_HTML_PATH
from fsutil import atomic_write

# Shapes on a 64x64 grid: (x, y, width, height, corner radius, colour). Later shapes are drawn on top.
# A dark tile with a 2x2 grid of cards; the green one echoes the "online" badge.
_SHAPES = [
    (0, 0, 64, 64, 14, "#0f172a"),
    (12, 12, 18, 18, 4, "#38bdf8"),
    (34, 12, 18, 18, 4, "#38bdf8"),
    (12, 34, 18, 18, 4, "#38bdf8"),
    (34, 34, 18, 18, 4, "#22c55e"),
]
_GRID = 64


def favicon_svg():
    rects = "".join(
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{c}"/>' for x, y, w, h, r, c in _SHAPES
    )
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_GRID} {_GRID}">{rects}</svg>\n'


def _inside(px, py, x, y, w, h, r):
    if not (x <= px <= x + w and y <= py <= y + h):
        return False
    # Distance to the nearest corner centre, only relevant inside a corner square.
    cx = min(max(px, x + r), x + w - r)
    cy = min(max(py, y + r), y + h - r)
    return (px - cx) ** 2 + (py - cy) ** 2 <= r * r


def _rgb(colour):
    return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))


def _render_rgba(size, samples=4):
    """Rasterises _SHAPES to size x size RGBA bytes (PNG scanlines, filter byte included)."""
    scale = _GRID / size
    rows = bytearray()
    for row in range(size):
        rows.append(0)  # PNG filter type: none
        for col in range(size):
            r = g = b = a = 0
            for sy in range(samples):
                for sx in range(samples):
                    px = (col + (sx + 0.5) / samples) * scale
                    py = (row + (sy + 0.5) / samples) * scale
                    hit = None
                    for x, y, w, h, rad, c in _SHAPES:
                        if _inside(px, py, x, y, w, h, rad):
                            hit = c
                    if hit:
                        cr, cg, cb = _rgb(hit)
                        r, g, b, a = r + cr, g + cg, b + cb, a + 1
            n = samples * samples
            if a:
                rows += bytes((r // a, g // a, b // a, round(255 * a / n)))
            else:
                rows += b"\x00\x00\x00\x00"
    return bytes(rows)


def _png(size):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)  # 8-bit RGBA
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(_render_rgba(size), 9)) + chunk(b"IEND", b""))


def favicon_ico(size=32):
    png = _png(size)
    # ICONDIR (reserved, type 1 = icon, 1 image) + one ICONDIRENTRY pointing at the PNG right after it.
    return struct.pack("<HHH", 0, 1, 1) + struct.pack("<BBBBHHII", size, size, 0, 0, 1, 32, len(png), 22) + png


_written = False


def publish_favicon():
    """Writes favicon.svg and favicon.ico next to the dashboard HTML, once per process."""
    global _written
    if _written:
        return
    directory = os.path.dirname(DASHBOARD_HTML_PATH)
    try:
        atomic_write(os.path.join(directory, "favicon.svg"), favicon_svg())
        atomic_write(os.path.join(directory, "favicon.ico"), favicon_ico())
        _written = True
    except Exception as e:
        print(f"Dashboard: failed to write favicon: {e}")
