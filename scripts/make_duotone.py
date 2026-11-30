#!/usr/bin/env python3
"""Turn the live client-site captures into duotone plates for the profile.

A raw screenshot grid reads as a scrapbook: six wildly different palettes
fighting each other. Mapped through one two-colour ramp - the warm ground
and the warm off-white from the locked design system - they read as a single
set of engineering artifacts, which is the point of a portfolio plate.

    python scripts/make_duotone.py
"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "assets" / "screens" / "m"
DST = ROOT / "assets" / "screens" / "duo"

# The two ends of the ramp: --neutral-900 warm surface and --neutral-0 ink.
DARK = (27, 30, 26)
LIGHT = (236, 235, 229)

# The plate is drawn at roughly 280px wide, so 520px covers a 2x screen
# without carrying a 1440px capture through base64 into the SVG.
TARGET_WIDTH = 520
QUALITY = 80


def duotone(path: Path) -> Image.Image:
    image = Image.open(path).convert("L")
    if image.width > TARGET_WIDTH:
        height = round(image.height * TARGET_WIDTH / image.width)
        image = image.resize((TARGET_WIDTH, height), Image.LANCZOS)

    # Stretch the tone curve a little so dark UIs do not collapse into the
    # ground and light UIs do not blow out to white.
    scale = 255 / max(1, image.getextrema()[1] - image.getextrema()[0])
    image = image.point(lambda v: max(0, min(255, (v - image.getextrema()[0]) * scale)))

    ramp = [tuple(round(d + (l - d) * (i / 255)) for d, l in zip(DARK, LIGHT)) for i in range(256)]
    out = Image.new("RGB", image.size)
    out.putdata([ramp[v] for v in image.getdata()])
    return out


def main() -> int:
    if not SRC.exists():
        print(f"no captures at {SRC}", file=__import__("sys").stderr)
        return 0
    DST.mkdir(parents=True, exist_ok=True)
    for source in sorted(SRC.glob("*.jpg")):
        plate = duotone(source)
        buffer = io.BytesIO()
        plate.save(buffer, "JPEG", quality=QUALITY, optimize=True, progressive=True)
        data = buffer.getvalue()
        (DST / source.name).write_bytes(data)
        print(f"  {source.name:<22} {source.stat().st_size / 1024:>5.1f} KB -> {len(data) / 1024:>5.1f} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
