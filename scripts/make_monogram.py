#!/usr/bin/env python3
"""Precompute the ASCII monogram from the real Newsreader face.

The profile draws its initials as ASCII art, but the shapes are not
hand-drawn: they are the actual skeleton of Newsreader, the display serif
used across the personal site. Each size is sampled once and committed to
data/monogram.json, so the published artwork never depends on which
version of Pillow happens to be installed on the runner.

    python scripts/make_monogram.py
"""

from __future__ import annotations

import io
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FONT = ROOT / "scripts" / "fonts" / "newsreader.woff2"
OUT = ROOT / "data" / "monogram.json"

# How many characters wide the monogram may be drawn. The build picks the
# widest variant that still clears the minimum type size for its band.
SIZES = (24, 28, 32, 36, 42, 48, 54, 58, 64)

# A monospace cell is roughly twice as tall as it is wide, so sampling at
# this aspect keeps the letterform proportions instead of stretching it.
ASPECT = 0.5

RAMP = ".:-=+*#%@"


def render(cols: int, glyphs: str) -> list[str]:
    from fontTools.ttLib import TTFont
    from PIL import Image, ImageDraw, ImageFont

    font = TTFont(FONT)
    font.flavor = None
    buffer = io.BytesIO()
    font.save(buffer)
    buffer.seek(0)

    canvas = Image.new("L", (2400, 800), 0)
    draw = ImageDraw.Draw(canvas)
    draw.text((60, 20), glyphs, font=ImageFont.truetype(buffer, 640), fill=255)

    box = canvas.getbbox()
    if not box:
        raise RuntimeError("monogram rendered empty")
    canvas = canvas.crop(box)

    rows = max(1, round(canvas.height / canvas.width * cols * ASPECT))
    canvas = canvas.resize((cols, rows), Image.LANCZOS)
    pixels = canvas.load()

    lines = []
    for y in range(rows):
        line = ""
        for x in range(cols):
            value = pixels[x, y] / 255
            line += " " if value < 0.06 else RAMP[min(len(RAMP) - 1, int(value * (len(RAMP) - 1) + 0.5))]
        lines.append(line.rstrip())
    return lines


def main() -> int:
    variants = {}
    for cols in SIZES:
        lines = render(cols, "AM")
        variants[str(cols)] = lines
        print(f"  {cols:>3} cols  {len(lines):>2} rows  widest {max(len(l) for l in lines)}")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(variants, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
