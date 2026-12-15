#!/usr/bin/env python3
"""Draw the PNG icons from listings/icons/stoodfast.svg.

    python scripts/build_icons.py            write listings/icons/stoodfast-400.png, -512-padded.png, -1024.png
    python scripts/build_icons.py --check    exit 1 if the PNG files on disk are not what the SVG gives

Some directories take only PNG (a 400 x 400 PNG; a square logo with about 10 percent clear space around
it). The icon is a rounded square and four round-ended strokes, so it is drawn here directly from the
numbers in the SVG, with no image library: the same bytes on every machine, and small files.

Reads from the SVG: one <rect> (width, height, rx, fill) and <path> elements made of straight strokes
(M, L, H, V and their relative forms) with stroke, stroke-width, stroke-opacity and round ends. Anything
else in the SVG stops the script, so the PNGs can never quietly differ from the SVG.

Standard library only.
"""
from __future__ import annotations

import re
import struct
import sys
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ICONS = ROOT / "listings" / "icons"
SOURCE = ICONS / "stoodfast.svg"
# file name, pixels, share of the canvas the icon fills (the rest is clear space on every side)
OUTPUTS = (("stoodfast-400.png", 400, 1.0), ("stoodfast-512-padded.png", 512, 0.8), ("stoodfast-1024.png", 1024, 1.0))
SVG = "{http://www.w3.org/2000/svg}"


def colour(text: str) -> tuple:
    m = re.fullmatch(r"#([0-9A-Fa-f]{6})", text.strip())
    if not m:
        raise ValueError(f"colour {text!r}: expected #RRGGBB")
    return tuple(int(m.group(1)[i:i + 2], 16) for i in (0, 2, 4))


def strokes(d: str) -> list:
    """The straight strokes of a path, as ((x1, y1), (x2, y2)) pairs."""
    out, x, y = [], 0.0, 0.0
    for command, numbers in re.findall(r"([MmLlHhVv])([^MmLlHhVv]*)", d):
        values = [float(v) for v in re.findall(r"-?[0-9.]+", numbers)]
        if command in "Mm":
            x, y = (values[0], values[1]) if command == "M" else (x + values[0], y + values[1])
            continue
        if command in "Ll":
            nx, ny = (values[0], values[1]) if command == "L" else (x + values[0], y + values[1])
        elif command in "Hh":
            nx, ny = (values[0] if command == "H" else x + values[0]), y
        else:
            nx, ny = x, (values[0] if command == "V" else y + values[0])
        out.append(((x, y), (nx, ny)))
        x, y = nx, ny
    if re.sub(r"[MmLlHhVv0-9.\s,-]", "", d):
        raise ValueError(f"path {d!r} has a command this script does not draw")
    return out


def read_svg(path: Path) -> dict:
    root = ET.parse(path).getroot()
    box = [float(v) for v in root.get("viewBox").split()]
    if box[:2] != [0.0, 0.0] or box[2] != box[3]:
        raise ValueError("expected a square viewBox starting at 0 0")
    shapes = []
    for el in root:
        tag = el.tag.replace(SVG, "")
        if tag == "title":
            continue
        if tag == "rect":
            shapes.append(("rect", float(el.get("width")), float(el.get("height")), float(el.get("rx", "0")), colour(el.get("fill")), 1.0))
        elif tag == "path" and el.get("fill") == "none" and el.get("stroke-linecap") == "round":
            for a, b in strokes(el.get("d")):
                shapes.append(("stroke", a, b, float(el.get("stroke-width")) / 2, colour(el.get("stroke")), float(el.get("stroke-opacity", "1"))))
        else:
            raise ValueError(f"<{tag}> is not something this script draws")
    return {"size": box[2], "shapes": shapes}


def render(icon: dict, pixels: int, fill: float) -> bytes:
    """RGBA rows, top to bottom. Edges are smoothed over one pixel from the exact distance to each shape."""
    scale = pixels * fill / icon["size"]                   # pixels per SVG unit
    offset = pixels * (1 - fill) / 2
    rows = []
    for py in range(pixels):
        y = (py + 0.5 - offset) / scale
        row = bytearray()
        for px in range(pixels):
            x = (px + 0.5 - offset) / scale
            r = g = b = a = 0.0
            for shape in icon["shapes"]:
                if shape[0] == "rect":
                    _kind, w, h, rx, rgb, opacity = shape
                    qx, qy = abs(x - w / 2) - (w / 2 - rx), abs(y - h / 2) - (h / 2 - rx)
                    d = (max(qx, 0.0) ** 2 + max(qy, 0.0) ** 2) ** 0.5 + min(max(qx, qy), 0.0) - rx
                else:
                    _kind, (x1, y1), (x2, y2), half, rgb, opacity = shape
                    if not (min(x1, x2) - half - 2 <= x <= max(x1, x2) + half + 2 and min(y1, y2) - half - 2 <= y <= max(y1, y2) + half + 2):
                        continue
                    dx, dy = x2 - x1, y2 - y1
                    t = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
                    d = ((x - x1 - t * dx) ** 2 + (y - y1 - t * dy) ** 2) ** 0.5 - half
                cover = max(0.0, min(1.0, 0.5 - d * scale)) * opacity
                if cover <= 0.0:
                    continue
                # this shape over what is already there
                na = cover + a * (1 - cover)
                r, g, b = ((rgb[k] * cover + c * a * (1 - cover)) / na for k, c in enumerate((r, g, b)))
                a = na
            row += bytes((round(r), round(g), round(b), round(a * 255)))
        rows.append(bytes(row))
    return rows


def png(rows: list, pixels: int) -> bytes:
    """An 8-bit RGBA PNG with no text or time in it. Each row is stored as its difference from the row above."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    raw, above = bytearray(), bytes(pixels * 4)
    for row in rows:
        raw += b"\x02" + bytes((v - u) & 255 for v, u in zip(row, above))
        above = row
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", pixels, pixels, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def build() -> dict:
    icon = read_svg(SOURCE)
    return {name: png(render(icon, pixels, fill), pixels) for name, pixels, fill in OUTPUTS}


def main(argv) -> int:
    files = build()
    if "--check" in argv:
        stale = [name for name, data in files.items() if not (ICONS / name).is_file() or (ICONS / name).read_bytes() != data]
        print("icons are up to date" if not stale else f"not what the SVG gives: {', '.join(stale)}; run scripts/build_icons.py")
        return 1 if stale else 0
    for name, data in files.items():
        (ICONS / name).write_bytes(data)
        print(f"listings/icons/{name}: {len(data)} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
