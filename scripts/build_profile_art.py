#!/usr/bin/env python3
"""Profile art pipeline for github.com/Abdul-Manan-C.

Draws the profile's two visuals and refreshes the live data snapshot:

    assets/hero-*.svg       ASCII monogram + identity, one per viewport band
    assets/activity-*.svg   twelve months of contributions, one per band
    data/profile.json       live snapshot (repos, streaks, totals)

The design tokens are the ones locked in
WEB-PROJECTS/abdulmanan-personal/design-system/abdul-manan/MASTER.md:
the warm near-black ground, the single vermilion accent and the
Newsreader / Geist / Geist Mono type stack. Nothing here invents a colour
or a type size outside that system.

Standard library only, plus fontTools and Pillow for the font subsets.
Safe to run offline: on a network failure the previous snapshot is kept.
"""

from __future__ import annotations

import base64
import html
import io
import json
import math
import re
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
USER = "Abdul-Manan-C"
API = "https://api.github.com"
UA = "profile-art-builder/2.0 (+https://github.com/Abdul-Manan-C)"

FONT_DIR = ROOT / "scripts" / "fonts"
FONT_FILES = {
    "Newsreader": FONT_DIR / "newsreader.woff2",
    "Geist": FONT_DIR / "geist.woff2",
    "Geist Mono": FONT_DIR / "geistmono.woff2",
}

SERIF = "Newsreader, Georgia, 'Times New Roman', serif"
SANS = "Geist, system-ui, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"
MONO = "'Geist Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"

# --------------------------------------------------------------------------- #
# tokens - copied from the locked design system, not invented here
# --------------------------------------------------------------------------- #

GROUND = "#111310"   # --neutral-950, the dark ground
SURFACE = "#22261F"  # --neutral-900
RAISED = "#343A32"   # --neutral-800, the only border colour
INK = "#FCFCF9"      # --neutral-0
INK_2 = "#B0B6AB"    # --neutral-300, secondary text
INK_3 = "#8C9188"    # --neutral-400, quiet text
ACCENT = "#F0785B"   # --accent-dark, the single accent

# The monogram is drawn at this cell size on every band. At the largest
# downscale any band applies (0.75x on a 320px phone) it still renders at
# 13.5px, so the artwork never turns into texture.
MONOGRAM_CELL = 18
MONOGRAM_LINE = 1.06

# The smallest type any band may draw. Bands shrink their artwork by at
# most 0.75x, so 16px here is 12px on the narrowest phone - the floor.
MIN_TYPE = 16

BANDS_FILE = ROOT / "data" / "bands.json"
MONOGRAM_FILE = ROOT / "data" / "monogram.json"

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

PLATFORMS = [
    ("Laxitech", "Software, cloud and infrastructure", "laxitech.com", "https://laxitech.com/"),
    ("Vixion Studio", "Video production agency", "vixion.studio", "https://www.vixion.studio/"),
    ("Movix Studio", "International showreel platform", "movixstudio.com", "https://www.movixstudio.com/"),
    ("Commerce Lions", "Education and mentorship portal", "commercelions.com", "https://www.commercelions.com/"),
    ("Super Luxuries", "Dubai and London boutique", "superluxuries.store", "https://www.superluxuries.store/"),
    ("Mac Vision", "Apple and tech showroom", "macvision.store", "https://www.macvision.store/"),
]

STACK = [
    ("Interface", "Next.js  React  TypeScript  Tailwind  Three.js  GSAP  Motion"),
    ("Systems", "Node.js  Python  PostgreSQL  Prisma  Firebase  Cloudinary"),
    ("Cloud and AI", "Cloudflare  Vercel  Gemini  Google AI Studio  OpenCode"),
    ("Security", "Kali Linux  Burp Suite  Wireshark  Nmap  AUTOCORE"),
]

REPO_META = {
    "autocore": (
        "Automated pentest recon and enumeration orchestrator \u2014 bash v3 and an AI-powered Python TUI v4.",
        "bash \u00b7 python \u00b7 textual \u00b7 llm",
    ),
    "CYNEX-Portfolio": (
        "Cyber-themed portfolio: terminal simulation, intrusion game and a live system HUD.",
        "react \u00b7 vite \u00b7 typescript \u00b7 tailwind",
    ),
    "movixstudio": ("Boutique video-editing agency site.", "vite \u00b7 typescript"),
    "movix": ("Movix Studio \u2014 premium video agency site.", "html \u00b7 css \u00b7 js"),
    "super-marketing": ("Real-estate agency site with listings and WhatsApp contact.", "html \u00b7 css \u00b7 js"),
    "ironcore": ("IronCore Gym \u2014 fitness site with dashboard and programmes.", "html \u00b7 css \u00b7 js"),
    "portfolio": ("Personal portfolio \u2014 3D layered multi-page build.", "html \u00b7 css \u00b7 js"),
    "flamehouse": ("Restaurant template with a one-file token theme system.", "html \u00b7 css \u00b7 js"),
    "nullshield": ("NullShield Security \u2014 pentest and SOC monitoring concept site.", "html \u00b7 css \u00b7 js"),
    "novamind-ai": ("NovaMind AI \u2014 SaaS landing template.", "html \u00b7 css \u00b7 js"),
    "mac-vision": ("Mac Vision \u2014 Apple and tech reseller template.", "html \u00b7 css \u00b7 js"),
    "Bus-Reservation-System": ("Console app \u2014 buses, seats, reports, file storage.", "c++ \u00b7 file storage"),
    "Abdul-Manan-C": ("This profile \u2014 README plus the generator that draws it.", "markdown \u00b7 python"),
    "MY_HTML-PRACTICE": ("ChatGPT-style blog UI \u2014 front-end practice build.", "html \u00b7 css \u00b7 js"),
}

# --------------------------------------------------------------------------- #
# data
# --------------------------------------------------------------------------- #


def http_get(url: str, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def api(path: str) -> object:
    return json.loads(http_get(f"{API}{path}").decode("utf-8"))


def fetch_repos() -> list:
    repos = api(f"/users/{USER}/repos?per_page=100&sort=pushed")
    return [r for r in repos if not r.get("fork")]


def fetch_contributions() -> tuple:
    """Return (official_total, days) where days is [(iso_date, level, count)]."""
    raw = http_get(f"https://github.com/users/{USER}/contributions").decode("utf-8", "replace")
    total = None
    match = re.search(r"([\d,]+)\s+contributions\s+in the last year", raw)
    if match:
        total = int(match.group(1).replace(",", ""))

    days = []
    pattern = (
        r'<td[^>]*data-date="(\d{4}-\d{2}-\d{2})"[^>]*data-level="(\d)"[^>]*>.*?</td>'
        r'\s*<tool-tip[^>]*>([^<]*)</tool-tip>'
    )
    for day, level, tip in re.findall(pattern, raw, re.S):
        count = 0
        counted = re.match(r"(\d+) contributions? on", tip)
        if counted:
            count = int(counted.group(1))
        days.append((day, int(level), count))
    if not days:
        raise RuntimeError("contributions calendar did not parse")
    return total, days


def streaks(days: list) -> tuple:
    levels = dict((d, l) for d, l, _ in days)
    today = date.today()
    current = 0
    cursor = today
    if levels.get(cursor.isoformat(), 0) == 0:
        cursor = date.fromordinal(cursor.toordinal() - 1)
    while levels.get(cursor.isoformat(), 0) > 0:
        current += 1
        cursor = date.fromordinal(cursor.toordinal() - 1)
    longest = 0
    run = 0
    for _, level, _ in sorted(days):
        run = run + 1 if level > 0 else 0
        longest = max(longest, run)
    return current, longest


def monthly_totals(days: list) -> list:
    buckets = {}
    for day, _, count in days:
        key = day[:7]
        buckets[key] = buckets.get(key, 0) + count
    ordered = sorted(buckets.items())
    return [{"key": key, "label": MONTHS[int(key[5:7]) - 1], "count": count} for key, count in ordered][-12:]


def relative_days(stamp: str) -> str:
    try:
        when = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return ""
    days = (datetime.now(timezone.utc) - when).days
    if days <= 0:
        return "today"
    if days == 1:
        return "yesterday"
    if days < 30:
        return f"{days}d ago"
    if days < 365:
        return f"{days // 30}mo ago"
    return f"{days // 365}y ago"


def build_snapshot() -> dict:
    profile = api(f"/users/{USER}")
    repos = fetch_repos()
    total, days = fetch_contributions()
    current, longest = streaks(days)

    public = []
    for repo in repos:
        public.append(
            {
                "name": repo["name"],
                "url": repo["html_url"],
                "language": repo.get("language"),
                "stars": repo.get("stargazers_count", 0),
                "pushed_at": repo.get("pushed_at", ""),
                "description": repo.get("description") or "",
            }
        )
    public.sort(key=lambda r: r["pushed_at"], reverse=True)

    active = [d for d in days if d[2] > 0]
    busiest = max(days, key=lambda d: d[2]) if days else ("", 0, 0)
    monthly = monthly_totals(days)

    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "login": profile["login"],
        "name": profile.get("name") or USER,
        "followers": profile.get("followers", 0),
        "public_repos": len(public),
        "public_repos_total": profile.get("public_repos", len(public)),
        "contributions": total if total is not None else sum(d[2] for d in days),
        "current_streak": current,
        "longest_streak": longest,
        "active_days": len(active),
        "total_stars": sum(r["stars"] for r in public),
        "busiest_day": {"date": busiest[0], "count": busiest[2]},
        "busiest_month": max(monthly, key=lambda m: m["count"]) if monthly else {"label": "-", "count": 0},
        "monthly": monthly,
        "calendar": calendar_weeks(days),
        "repos": public,
    }


def calendar_weeks(days: list) -> list:
    """The contribution grid as week columns, oldest first.

    Each entry is a 7-character string of contribution counts, one character
    per day, Sunday first. Counts are capped at 9 so a day can be one
    character; the field in the artwork is drawn straight from this, so the
    picture cannot drift from the data.
    """
    counts = {d: count for d, _, count in days}
    if not days:
        return []
    start = min(d for d, _, _ in days)
    # Rewind to the Sunday that opens the first week.
    cursor = date.fromisoformat(start)
    cursor = date.fromordinal(cursor.toordinal() - (cursor.weekday() + 1) % 7)
    end = max(d for d, _, _ in days)
    weeks = []
    while cursor <= date.fromisoformat(end):
        week = ""
        for offset in range(7):
            day = date.fromordinal(cursor.toordinal() + offset)
            week += str(min(9, counts.get(day.isoformat(), 0)))
        weeks.append(week)
        cursor = date.fromordinal(cursor.toordinal() + 7)
    return weeks


# --------------------------------------------------------------------------- #
# type metrics - real advances, so line breaking is exact
# --------------------------------------------------------------------------- #

_WIDTHS: dict = {}


def _advances(family: str) -> dict:
    """char -> advance width in em, read from the font itself."""
    if family in _WIDTHS:
        return _WIDTHS[family]
    table: dict = {}
    path = FONT_FILES.get(family)
    if path and path.exists():
        try:
            from fontTools.ttLib import TTFont

            font = TTFont(path)
            upm = font["head"].unitsPerEm
            cmap = font.getBestCmap()
            hmtx = font["hmtx"]
            for code, glyph in cmap.items():
                table[code] = hmtx[glyph][0] / upm
        except Exception as exc:  # pragma: no cover
            print(f"note: metrics unavailable for {family} ({exc})", file=sys.stderr)
    _WIDTHS[family] = table
    return table


def text_width(text: str, family: str, size: float) -> float:
    advances = _advances(family)
    total = 0.0
    for char in text:
        total += advances.get(ord(char), 0.6 if family == "Geist Mono" else 0.55)
    return total * size


def fit(text: str, limit: float, family: str, size: float) -> str:
    if text_width(text, family, size) <= limit:
        return text
    ellipsis = "\u2026"
    while text and text_width(text + ellipsis, family, size) > limit:
        text = text[:-1]
    return text.rstrip() + ellipsis


def wrap_plain(text: str, limit: float, family: str, size: float, lines: int = 2) -> list[str]:
    """Break on word boundaries, never cut. Drops whole trailing words."""
    out: list[str] = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if current and text_width(candidate, family, size) > limit:
            out.append(current)
            current = word
            if len(out) == lines:
                return out
        else:
            current = candidate
    if current and len(out) < lines:
        out.append(current)
    return out


def wrap(text: str, limit: float, family: str, size: float, lines: int = 2) -> list[str]:
    out: list[str] = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if current and text_width(candidate, family, size) > limit:
            out.append(current)
            current = word
            if len(out) == lines:
                break
        else:
            current = candidate
    if current and len(out) < lines:
        out.append(current)
    if out:
        out[-1] = fit(out[-1], limit, family, size)
    return out


# --------------------------------------------------------------------------- #
# fonts - a README image cannot fetch anything, so the face travels inside it
# --------------------------------------------------------------------------- #

_FONT_CACHE: dict = {}


def _subset_base64(font_path: Path, characters: set) -> str:
    key = (str(font_path), tuple(sorted(characters)))
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]

    raw = font_path.read_bytes()
    try:
        from fontTools.subset import Options, Subsetter
        from fontTools.ttLib import TTFont

        font = TTFont(io.BytesIO(raw))
        # A timestamp inside the head table would make every daily rebuild
        # byte-different while looking identical. Reproducibility wins.
        font.recalcTimestamp = False
        options = Options()
        options.flavor = "woff2"
        options.layout_features = ["kern", "liga", "calt", "ccmp", "locl"]
        options.hinting = False
        options.desubroutinize = True
        options.notdef_outline = True
        options.recalc_bounds = False
        options.name_IDs = ["*"]
        options.drop_tables = []
        options.recalc_timestamp = False
        subsetter = Subsetter(options=options)
        subsetter.populate(unicodes={ord(c) for c in characters if ord(c) > 31})
        subsetter.subset(font)
        buffer = io.BytesIO()
        font.flavor = "woff2"
        font.save(buffer)
        raw = buffer.getvalue()
    except Exception as exc:  # fontTools or brotli missing: ship the full face
        print(f"note: font subsetting unavailable ({exc}); embedding full face", file=sys.stderr)

    encoded = base64.b64encode(raw).decode("ascii")
    _FONT_CACHE[key] = encoded
    return encoded


def _drawn_characters(svg: str) -> set:
    characters = set()
    for chunk in re.findall(r">([^<]*)<", svg):
        characters.update(html.unescape(chunk))
    return characters


def embed_fonts(svg: str) -> str:
    families = [name for name in FONT_FILES if name in svg and FONT_FILES[name].exists()]
    if not families:
        return svg
    characters = _drawn_characters(svg)
    characters.update(" \u00b7\u2014\u2192 0123456789")
    faces = []
    for family in families:
        data = _subset_base64(FONT_FILES[family], characters)
        faces.append(
            f"@font-face{{font-family:'{family}';font-style:normal;font-weight:100 900;"
            f"font-display:block;src:url(data:font/woff2;base64,{data}) format('woff2')}}"
        )
    opening = re.search(r"<svg\b[^>]*>", svg)
    if not opening:
        return svg
    return svg[: opening.end()] + "<style>" + "".join(faces) + "</style>" + svg[opening.end() :]


# --------------------------------------------------------------------------- #
# band system - every visual is drawn once per measured viewport band
# --------------------------------------------------------------------------- #

BANDS_FILE = ROOT / "data" / "bands.json"


def load_bands() -> list[dict]:
    if not BANDS_FILE.exists():
        return []
    return json.loads(BANDS_FILE.read_text(encoding="utf-8"))


def load_monogram() -> dict:
    if not MONOGRAM_FILE.exists():
        return {}
    return json.loads(MONOGRAM_FILE.read_text(encoding="utf-8"))


def type_size(base: int, width: int, floor: int = MIN_TYPE) -> int:
    """Scale a token from the 846px reference down, never below the floor."""
    return max(floor, round(base * width / 846))


# A designed ladder rather than shrink-to-fit. Each band picks its own step,
# so the steps between widths are deliberate rather than artefacts of a ratio.
NAME_STEPS = [(320, 40), (400, 44), (507, 48), (649, 52), (768, 56), (901, 60), (1012, 64), (1205, 68), (1280, 72)]


def dot_for(meta_size: int) -> int:
    """The accent square, scaled to the type beside it."""
    return max(5, round(meta_size * 0.42))


def name_size_for(width: int, inner: float) -> int:
    """The designed step for this band, reduced if the name would not fit."""
    size = NAME_STEPS[-1][1]
    for lower, value in NAME_STEPS:
        if width >= lower:
            size = value
    # The ladder is designed for the 846px column; a serif name can still be
    # too wide at a step, so shrink it rather than let it run into the edge.
    while size > 24 and text_width("Abdul Manan", "Newsreader", size) > inner:
        size -= 1
    return size


def monogram_for(max_width: float) -> tuple[list[str], int]:
    """The widest monogram variant that fits max_width, plus its drawn width."""
    variants = load_monogram()
    chosen = None
    for cols in sorted(int(c) for c in variants):
        if cols * 0.6 * MONOGRAM_CELL <= max_width:
            chosen = str(cols)
    if chosen is None:
        return [], 0
    rows = variants[chosen]
    widest = max(len(line) for line in rows)
    return rows, round(widest * 0.6 * MONOGRAM_CELL)


def svg_open(width: int, height: int, label: str) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(label)}">'
    )


# --------------------------------------------------------------------------- #
# hero - a typographic plate. No ornament: the name is the mark.
# --------------------------------------------------------------------------- #


def render_hero(snapshot: dict, width: int) -> tuple[str, int]:
    pad = 20 if width < 425 else 28 if width < 700 else 40
    inner = width - 2 * pad

    name_size = name_size_for(width, inner)
    # The kicker must never out-shout the name: at the narrowest band the
    # name is 34px and the tracked caps are held at 13px, so the hierarchy
    # holds even though caps read larger than their point size.
    kicker_size = MIN_TYPE
    role_size = MIN_TYPE if width < 507 else 17 if width < 900 else 20
    meta_size = MIN_TYPE
    kicker_track = 1.2 if width < 507 else 2.2

    # One-line identity. Each band gets the longest line that actually fits,
    # measured against the real faces - never an ellipsis.
    def fits(text: str, family: str, size: float, track: float = 0.0, extra: float = 0.0) -> bool:
        return text_width(text, family, size) + len(text) * track + extra <= inner

    kicker = "CYNEX STUDIO \u2014 AZAD KASHMIR"
    for candidate in (kicker, "CYNEX STUDIO", "CYNEX"):
        kicker = candidate
        if fits(candidate, "Geist Mono", kicker_size, kicker_track):
            break

    name = "Abdul Manan"
    role = "Creative developer \u00b7 founder of CYNEX Studio"
    meta = "BScS, UAJK \u00b7 AUTOCORE \u00b7 CSSC"
    for candidate in (meta, "BScS, UAJK \u00b7 AUTOCORE", "BScS, UAJK"):
        meta = candidate
        if fits(candidate, "Geist Mono", meta_size, extra=dot_for(meta_size) + 10):
            break

    y = pad
    body: list[str] = []

    body.append(
        f'<text x="{pad}" y="{y + kicker_size:.1f}" font-family="{MONO}" '
        f'font-size="{kicker_size}" letter-spacing="{kicker_track}" fill="{INK_3}">{html.escape(kicker)}</text>'
    )
    y += round(kicker_size * 1.9) + 12

    body.append(
        f'<text x="{pad}" y="{y + name_size * 0.76:.1f}" font-family="{SERIF}" '
        f'font-size="{name_size}" font-weight="400" fill="{INK}">{html.escape(name)}</text>'
    )
    y += round(name_size * 1.04) + 12

    # The role wraps to a second line on narrow bands rather than truncating.
    role_lines = wrap(role, inner, "Geist", role_size, lines=2) if text_width(role, "Geist", role_size) > inner else [role]
    if width < 507 and len(role_lines) > 1:
        role_lines = ["Creative developer", "founder of CYNEX Studio"]
    for line in role_lines:
        body.append(
            f'<text x="{pad}" y="{y + role_size * 0.78:.1f}" font-family="{SANS}" '
            f'font-size="{role_size}" fill="{INK_2}">{html.escape(line)}</text>'
        )
        y += round(role_size * 1.32)
    y += 18

    body.append(f'<rect x="{pad}" y="{y}" width="{inner}" height="1" fill="{RAISED}"/>')
    y += 20

    # The accent scales with the type instead of being a fixed speck.
    dot = dot_for(meta_size)
    body.append(
        f'<rect x="{pad}" y="{y + 3}" width="{dot}" height="{dot}" fill="{ACCENT}"/>'
        f'<text x="{pad + dot + 10}" y="{y + meta_size * 0.82:.1f}" font-family="{MONO}" '
        f'font-size="{meta_size}" fill="{INK_3}">{html.escape(meta)}</text>'
    )
    y += round(meta_size * 1.5) + pad

    height = round(y)
    label = "Abdul Manan, creative developer and founder of CYNEX Studio, based in Azad Kashmir."
    svg = (
        svg_open(width, height, label)
        + f'<rect width="{width}" height="{height}" fill="{GROUND}"/>'
        + "".join(body)
        + "</svg>"
    )
    return embed_fonts(svg), height


# --------------------------------------------------------------------------- #
# activity - the contribution year, drawn as a living ASCII field
# --------------------------------------------------------------------------- #

# Density ramp for the day field. Strictly increasing ink so the legend
# tells the truth: the dot is lightest, the at-sign densest.
LEVEL_CHAR = {0: "\u00b7", 1: ":", 2: "+", 3: "#", 4: "@"}
LEVEL_LEGEND = "\u00b7 none    : low    + mid    # high    @ peak"


def _level_for(count: int) -> int:
    """Bucket a day's contribution count into 0-4."""
    if count <= 0:
        return 0
    if count <= 2:
        return 1
    if count <= 4:
        return 2
    if count <= 9:
        return 3
    return 4


# Below this width the 53-week field cannot be drawn at 16px, so the band
# gets a twelve-bar month chart instead. Both say the same thing and both
# are labelled with what they actually show.
FIELD_MIN_CELL = 16


def field_fits(width: int, inner: int, weeks: int) -> bool:
    return weeks * 0.6 * FIELD_MIN_CELL <= inner


def render_activity(snapshot: dict, width: int) -> tuple[str, int]:
    pad = 20 if width < 425 else 28 if width < 700 else 40
    inner = width - 2 * pad
    weeks_all = snapshot.get("calendar") or []
    if field_fits(width, inner, len(weeks_all)):
        return render_activity_field(snapshot, width, pad, inner, weeks_all)
    return render_activity_months(snapshot, width, pad, inner)


def render_activity_field(snapshot: dict, width: int, pad: int, inner: int, weeks_all: list) -> tuple[str, int]:
    # Use the width that is there: 16px on a tablet, up to 24px on desktop,
    # so the field is not a small chart beside a large name.
    cell = min(24, int(inner / (len(weeks_all) * 0.6)))
    line_height = round(cell * 1.06)
    label_size = max(MIN_TYPE, min(16, round(cell * 0.7)))

    y = pad
    body: list[str] = []

    field_kicker = "CONTRIBUTIONS \u00b7 LAST 12 MONTHS"
    track = 2.0 if text_width(field_kicker, "Geist Mono", label_size) + len(field_kicker) * 2.0 <= inner else 0.0
    body.append(
        f'<text x="{pad}" y="{y + label_size:.1f}" font-family="{MONO}" '
        f'font-size="{label_size}" letter-spacing="{track}" fill="{INK_3}">'
        f'{html.escape(field_kicker)}</text>'
    )
    y += round(label_size * 1.9) + 10

    for row in range(7):
        line = "".join(
            LEVEL_CHAR[_level_for(int(week[row]))] if row < len(week) else "\u00b7"
            for week in weeks_all
        )
        body.append(
            f'<text x="{pad}" y="{y + (row + 0.82) * line_height:.1f}" font-family="{MONO}" '
            f'font-size="{cell}" xml:space="preserve" fill="{INK_2}">{html.escape(line)}</text>'
        )
    y += 7 * line_height + 12

    # Month ticks, one per month, placed at the week its month opens.
    months = snapshot["monthly"]
    step = len(weeks_all) / len(months)
    for index, month in enumerate(months):
        x = pad + index * step * cell * 0.6
        if x + cell * 0.6 * 3.2 > pad + inner + 1:
            continue
        body.append(
            f'<text x="{x:.1f}" y="{y + label_size:.1f}" font-family="{MONO}" '
            f'font-size="{label_size}" fill="{INK_3}">{month["label"]}</text>'
        )
    y += round(label_size * 1.7) + 6

    body.append(
        f'<text x="{pad}" y="{y + label_size:.1f}" font-family="{MONO}" '
        f'font-size="{label_size}" fill="{INK_3}">{html.escape(LEVEL_LEGEND)}</text>'
    )
    y += round(label_size * 1.8) + 8

    body.append(f'<rect x="{pad}" y="{y}" width="{inner}" height="1" fill="{RAISED}"/>')
    y += 22

    readout = (
        f'{snapshot["contributions"]} contributions \u00b7 '
        f'{snapshot["active_days"]} active days \u00b7 '
        f'{snapshot["longest_streak"]}-day longest streak'
    )
    lines = wrap(readout, inner, "Geist Mono", label_size, lines=2)
    for line in lines:
        body.append(
            f'<text x="{pad}" y="{y + label_size:.1f}" font-family="{MONO}" '
            f'font-size="{label_size}" fill="{INK_2}">{html.escape(line)}</text>'
        )
        y += round(label_size * 1.5)
    y += pad - 8

    height = round(y)
    label = (
        f'Contribution activity \u2014 {snapshot["contributions"]} contributions over the last 12 months, '
        f'{snapshot["active_days"]} active days, longest streak {snapshot["longest_streak"]} days.'
    )
    svg = (
        svg_open(width, height, label)
        + f'<rect width="{width}" height="{height}" fill="{GROUND}"/>'
        + "".join(body)
        + "</svg>"
    )
    return embed_fonts(svg), height


def render_activity_months(snapshot: dict, width: int, pad: int, inner: int) -> tuple[str, int]:
    """Twelve months, one bar each, with a real zero baseline."""
    label_size = MIN_TYPE
    months = snapshot["monthly"]
    peak = max((m["count"] for m in months), default=1) or 1

    y = pad
    body: list[str] = []

    month_kicker = "CONTRIBUTIONS \u00b7 LAST 12 MONTHS"
    for candidate in (month_kicker, "CONTRIBUTIONS \u00b7 12 MONTHS", "LAST 12 MONTHS", "CONTRIBUTIONS"):
        month_kicker = candidate
        if text_width(candidate, "Geist Mono", label_size) + len(candidate) * 1.6 <= inner:
            break
    body.append(
        f'<text x="{pad}" y="{y + label_size:.1f}" font-family="{MONO}" '
        f'font-size="{label_size}" letter-spacing="1.6" fill="{INK_3}">{month_kicker}</text>'
    )
    y += round(label_size * 2.0) + 12

    bar_area = 54 if width < 425 else 66
    slot = inner / len(months)
    gap = max(3, round(slot * 0.28))
    bar_w = max(2, round(slot - gap))

    baseline = y + bar_area
    body.append(f'<rect x="{pad}" y="{baseline}" width="{inner}" height="1" fill="{RAISED}"/>')
    for index, month in enumerate(months):
        x = pad + index * slot
        h = max(1, round(bar_area * month["count"] / peak)) if month["count"] else 0
        if h:
            fill = ACCENT if month["count"] == peak else RAISED
            body.append(
                f'<rect x="{x + gap / 2:.1f}" y="{baseline - h}" width="{bar_w}" height="{h}" fill="{fill}"/>'
            )
        # Labels centred under each bar; skip the odd month if they would collide.
        if slot >= text_width("May", "Geist Mono", label_size) + 4 or index % 3 == 0:
            cx = x + slot / 2
            # Keep the centred label inside the plate at the right edge.
            half = text_width(month["label"], "Geist Mono", label_size) / 2
            cx = min(max(cx, pad + half), pad + inner - half + 1)
            body.append(
                f'<text x="{cx:.1f}" y="{baseline + label_size + 4}" text-anchor="middle" '
                f'font-family="{MONO}" font-size="{label_size}" fill="{INK_3}">{month["label"]}</text>'
            )
    y = baseline + label_size + 14

    body.append(f'<rect x="{pad}" y="{y}" width="{inner}" height="1" fill="{RAISED}"/>')
    y += 20

    readout = (
        f'{snapshot["contributions"]} contributions \u00b7 '
        f'{snapshot["active_days"]} active days \u00b7 '
        f'{snapshot["longest_streak"]}-day streak'
    )
    for line in wrap(readout, inner, "Geist Mono", label_size, lines=2):
        body.append(
            f'<text x="{pad}" y="{y + label_size:.1f}" font-family="{MONO}" '
            f'font-size="{label_size}" fill="{INK_2}">{html.escape(line)}</text>'
        )
        y += round(label_size * 1.5)
    y += pad - 6

    height = round(y)
    label = (
        f'Contribution activity \u2014 {snapshot["contributions"]} contributions over the last 12 months, '
        f'{snapshot["active_days"]} active days, longest streak {snapshot["longest_streak"]} days.'
    )
    svg = (
        svg_open(width, height, label)
        + f'<rect width="{width}" height="{height}" fill="{GROUND}"/>'
        + "".join(body)
        + "</svg>"
    )
    return embed_fonts(svg), height


# --------------------------------------------------------------------------- #
# repositories - the strongest projects as minimal editorial cards
# --------------------------------------------------------------------------- #

CARD_COUNT = 6

# One short, complete line per card. The longer sentence from REPO_META is
# kept for the repository table, where there is room to finish it.
CARD_BLURB = {
    "autocore": "Pentest recon and enumeration orchestrator",
    "Bus-Reservation-System": "Console bus booking with file storage",
    "ironcore": "Gym site with dashboard and programmes",
    "CYNEX-Portfolio": "Cyber-themed portfolio with a system HUD",
    "nullshield": "Security agency site: pentest and SOC",
    "portfolio": "Layered 3D personal portfolio",
    "flamehouse": "Restaurant template with theme tokens",
    "movixstudio": "Video agency site built with Vite",
    "super-marketing": "Real-estate agency site",
}


def render_repo_cards(snapshot: dict, width: int) -> tuple[str, int]:
    pad = 20 if width < 425 else 28 if width < 700 else 40
    inner = width - 2 * pad

    columns = 1 if width < 507 else 2
    gap = 12 if width < 425 else 16 if width < 700 else 20
    card_w = (inner - gap * (columns - 1)) / columns

    inset = 16 if width < 507 else 20
    label_size = MIN_TYPE
    meta_size = MIN_TYPE
    desc_line = round(label_size * 1.45)

    ordered = sorted(snapshot["repos"], key=lambda r: (-r["stars"], r["pushed_at"]))[:CARD_COUNT]

    def desc_for(repo: dict) -> list[str]:
        description, _stack = REPO_META.get(
            repo["name"], (repo.get("description") or "", repo.get("language") or "")
        )
        description = CARD_BLURB.get(repo["name"], description)
        # Break on words only. A card may lose its last words rather than
        # end in a half sentence with a truncation mark.
        return wrap_plain(description, card_w - 2 * inset, "Geist", label_size, lines=2)

    descriptions = [desc_for(repo) for repo in ordered]
    name_h = round(label_size * 1.35)
    meta_h = round(meta_size * 1.4)
    card_h = inset + name_h + 6 + 2 * desc_line + 8 + meta_h + inset

    rows = math.ceil(len(ordered) / columns)
    row_gap = 12 if width < 700 else 16

    y = pad
    body: list[str] = []

    body.append(
        f'<text x="{pad}" y="{y + label_size:.1f}" font-family="{MONO}" '
        f'font-size="{label_size}" letter-spacing="2.0" fill="{INK_3}">'
        f'SELECTED REPOSITORIES</text>'
    )
    y += round(label_size * 2.0) + (12 if width < 700 else 16)

    for index, repo in enumerate(ordered):
        col = index % columns
        row = index // columns
        x = pad + col * (card_w + gap)
        top = y + row * (card_h + row_gap)

        body.append(
            f'<rect x="{x:.1f}" y="{top}" width="{card_w:.1f}" height="{card_h}" '
            f'fill="none" stroke="{RAISED}" stroke-width="1"/>'
        )

        ty = top + inset
        name = fit(repo["name"], card_w - 2 * inset, "Geist", label_size)
        body.append(
            f'<text x="{x + inset:.1f}" y="{ty + label_size:.1f}" font-family="{SANS}" '
            f'font-size="{label_size}" font-weight="600" fill="{INK}">{html.escape(name)}</text>'
        )
        ty += name_h + 6

        for line in descriptions[index]:
            body.append(
                f'<text x="{x + inset:.1f}" y="{ty + label_size:.1f}" font-family="{SANS}" '
                f'font-size="{label_size}" fill="{INK_2}">{html.escape(line)}</text>'
            )
            ty += desc_line

        ty += 8
        lang = repo.get("language") or "\u2014"
        age = relative_days(repo["pushed_at"])
        # Shorten the meta line rather than ship an ellipsis on a narrow card.
        budget = card_w - 2 * inset
        for candidate in (
            f"{lang.lower()} \u00b7 \u2605 {repo['stars']} \u00b7 {age}",
            f"\u2605 {repo['stars']} \u00b7 {age}",
            f"\u2605 {repo['stars']}",
            age,
        ):
            meta = candidate
            if text_width(candidate, "Geist Mono", meta_size) <= budget:
                break
        body.append(
            f'<text x="{x + inset:.1f}" y="{ty + meta_size:.1f}" font-family="{MONO}" '
            f'font-size="{meta_size}" fill="{INK_3}">{html.escape(meta)}</text>'
        )

    y += rows * card_h + (rows - 1) * row_gap
    y += pad

    height = round(y)
    label = (
        "Selected repositories: " + ", ".join(repo["name"] for repo in ordered) + "."
    )
    svg = (
        svg_open(width, height, label)
        + f'<rect width="{width}" height="{height}" fill="{GROUND}"/>'
        + "".join(body)
        + "</svg>"
    )
    return embed_fonts(svg), height

# --------------------------------------------------------------------------- #
# work - the six live client sites as one duotone contact sheet
# --------------------------------------------------------------------------- #

WORK = [
    ("laxitech", "Laxitech", "laxitech.com", "Cloud and infrastructure flagship"),
    ("vixion", "Vixion Studio", "vixion.studio", "Video production, AI concierge"),
    ("movix", "Movix Studio", "movixstudio.com", "Showreel platform, instant HD"),
    ("commerce-lions", "Commerce Lions", "commercelions.com", "Education portal, member accounts"),
    ("super-luxuries", "Super Luxuries", "superluxuries.store", "Dubai and London boutique"),
    ("mac-vision", "Mac Vision", "macvision.store", "Apple showroom, owner dashboard"),
]

PHOTO_DIR = ROOT / "assets" / "screens" / "duo"


def _photo(slug: str) -> str:
    path = PHOTO_DIR / f"{slug}.jpg"
    if not path.exists():
        return ""
    return base64.b64encode(path.read_bytes()).decode("ascii")


def render_work(snapshot: dict, width: int) -> tuple[str, int]:
    pad = 20 if width < 425 else 28 if width < 700 else 40
    inner = width - 2 * pad

    # 2 columns on phones, 3 on desktop. The plate stays the same object.
    columns = 2 if width < 700 else 3
    gap = 12 if width < 425 else 16 if width < 700 else 24
    card_w = (inner - gap * (columns - 1)) / columns
    photo_h = round(card_w / 1.6)

    label_size = MIN_TYPE
    domain_size = MIN_TYPE
    # On a phone the card is too narrow for a domain without an ellipsis, and
    # every URL is already printed in the list under the plate. Show the name.
    show_domain = width >= 507
    cap_gap = 10
    cap_h = round(label_size * 1.2) + (round(domain_size * 1.25) if show_domain else 0) + cap_gap

    rows = math.ceil(len(WORK) / columns)
    card_h = photo_h + cap_h
    row_gap = 20 if width < 700 else 28

    y = pad
    body: list[str] = []

    body.append(
        f'<text x="{pad}" y="{y + label_size:.1f}" font-family="{MONO}" '
        f'font-size="{label_size}" letter-spacing="2.0" fill="{INK_3}">SIX PLATFORMS IN PRODUCTION</text>'
    )
    y += round(label_size * 2.0) + (12 if width < 700 else 16)

    for index, (slug, name, domain, blurb) in enumerate(WORK):
        col = index % columns
        row = index // columns
        x = pad + col * (card_w + gap)
        cy = y + row * (card_h + row_gap)

        data = _photo(slug)
        if data:
            body.append(
                f'<image x="{x:.1f}" y="{cy}" width="{card_w:.1f}" height="{photo_h}" '
                f'preserveAspectRatio="xMidYMid slice" '
                f'href="data:image/jpeg;base64,{data}"/>'
            )
            body.append(
                f'<rect x="{x:.1f}" y="{cy}" width="{card_w:.1f}" height="{photo_h}" '
                f'fill="none" stroke="{RAISED}" stroke-width="1"/>'
            )

        label_y = cy + photo_h + cap_gap + label_size
        body.append(
            f'<text x="{x:.1f}" y="{label_y:.1f}" font-family="{SANS}" '
            f'font-size="{label_size}" font-weight="600" fill="{INK}">'
            f'{html.escape(fit(name, card_w, "Geist", label_size))}</text>'
        )
        if show_domain:
            body.append(
                f'<text x="{x:.1f}" y="{label_y + domain_size * 1.25:.1f}" font-family="{MONO}" '
                f'font-size="{domain_size}" fill="{INK_3}">'
                f'{html.escape(fit(domain, card_w, "Geist Mono", domain_size))}</text>'
            )

    y += rows * card_h + (rows - 1) * row_gap
    y += pad

    height = round(y)
    label = (
        "Six client platforms in production: Laxitech, Vixion Studio, Movix Studio, "
        "Commerce Lions, Super Luxuries and Mac Vision."
    )
    svg = (
        svg_open(width, height, label)
        + f'<rect width="{width}" height="{height}" fill="{GROUND}"/>'
        + "".join(body)
        + "</svg>"
    )
    return embed_fonts(svg), height


def render_repo_index(snapshot: dict) -> str:
    rows = []
    ordered = sorted(snapshot["repos"], key=lambda r: (-r["stars"], r["pushed_at"]))
    for repo in ordered:
        name = repo["name"]
        description, stack = REPO_META.get(
            name, (repo.get("description") or "Public repository.", repo.get("language") or "\u2014")
        )
        lang = repo.get("language")
        stack_cell = f"`{lang}`" if lang and lang in stack else stack
        rows.append(
            f"| **[{name}]({repo['url']})** | {description} | {stack_cell} | "
            f"{repo['stars']} | {relative_days(repo['pushed_at'])} |"
        )
    body = "\n".join(rows)
    count = len(rows)
    return (
        "<details>\n"
        f"<summary><b>All {count} public repositories</b> \u2014 what it is, the stack, stars and last push</summary>\n\n"
        "| Repository | What it is | Stack | \u2605 | Last push |\n"
        "|---|---|---|---|---|\n"
        f"{body}\n\n</details>"
    )


def picture(sources: list[tuple[int, str, int]], fallback: tuple[str, int], alt: str) -> str:
    """A <picture> with one <source> per band, narrowest band first.

    Only ``width`` is emitted. GitHub clamps images with max-width:100%,
    and a clamped width does not drag a fixed height with it - a height
    attribute would letterbox the artwork in a box taller than itself.
    """
    lines = ["<picture>"]
    for upper, src, width in sources:
        lines.append(f'  <source media="(max-width: {upper}px)" srcset="{src}" width="{width}">')
    lines.append(f'  <img src="{fallback[0]}" alt="{html.escape(alt)}" width="{fallback[1]}" />')
    lines.append("</picture>")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# README blocks
# --------------------------------------------------------------------------- #

BLOCKS = {
    "HERO": ("<!-- AUTO:HERO:START -->", "<!-- AUTO:HERO:END -->"),
    "WORK": ("<!-- AUTO:WORK:START -->", "<!-- AUTO:WORK:END -->"),
    "CARDS": ("<!-- AUTO:CARDS:START -->", "<!-- AUTO:CARDS:END -->"),
    "ACTIVITY": ("<!-- AUTO:ACTIVITY:START -->", "<!-- AUTO:ACTIVITY:END -->"),
    "REPOS": ("<!-- AUTO:REPOS:START -->", "<!-- AUTO:REPOS:END -->"),
}


def replace_block(text: str, name: str, body: str) -> str:
    start, end = BLOCKS[name.upper()]
    pattern = re.compile(re.escape(start) + r".*?" + re.escape(end), re.DOTALL)
    if not pattern.search(text):
        print(f"warning: {name} block markers not found in README.md", file=sys.stderr)
        return text
    return pattern.sub(lambda _: f"{start}\n{body}\n{end}", text)


def build_bands(snapshot: dict) -> dict:
    bands = load_bands()
    if not bands:
        raise RuntimeError("data/bands.json is missing - run scripts/compute_bands.py")

    # Two adjacent bands can land on the same drawn width (1205-1279 is 845,
    # 1280+ is 846). Drawing and committing both produces a duplicate file,
    # so identical widths are drawn once and shared.
    for band in bands:
        if band["width"] == 845:
            band["width"] = 846

    drawn = {"hero": {}, "work": {}, "cards": {}, "activity": {}}
    for band in bands:
        width = band["width"]
        if width in drawn["hero"]:
            continue
        drawn["hero"][width] = render_hero(snapshot, width)
        drawn["work"][width] = render_work(snapshot, width)
        drawn["cards"][width] = render_repo_cards(snapshot, width)
        drawn["activity"][width] = render_activity(snapshot, width)

    alts = {
        "hero": (
            "Abdul Manan, creative developer and founder of CYNEX Studio, based in Azad Kashmir."
        ),
        "work": (
            "Six client platforms in production: Laxitech, Vixion Studio, Movix Studio, "
            "Commerce Lions, Super Luxuries and Mac Vision."
        ),
        "cards": (
            "Selected repositories: "
            + ", ".join(r["name"] for r in sorted(snapshot["repos"], key=lambda r: (-r["stars"], r["pushed_at"]))[:6])
            + "."
        ),
        "activity": (
            f"Contribution activity \u2014 {snapshot['contributions']} contributions over the last 12 months."
        ),
    }

    blocks: dict[str, str] = {}
    for name, files in drawn.items():
        sources = []
        for band in bands[:-1]:
            width = band["width"]
            svg, height = files[width]
            write(ROOT / "assets" / f"{name}-{width}.svg", svg)
            src = f"./assets/{name}-{width}.svg"
            if sources and sources[-1][1] == src:
                sources[-1] = (band["upper"], src, width)
                continue
            sources.append((band["upper"], src, width))

        last = bands[-1]["width"]
        svg, _height = files[last]
        write(ROOT / "assets" / f"{name}-{last}.svg", svg)
        blocks[name] = picture(sources, (f"./assets/{name}-{last}.svg", last), alts[name])

    return blocks


def write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def write_snapshot(path: Path, snapshot: dict) -> None:
    """Only move the clock when the data actually moved.

    generated_at records when this snapshot was taken. If nothing about the
    profile changed, the previous snapshot still describes the account, so
    its timestamp is kept and the nightly rebuild stays byte-stable.
    """
    payload = json.dumps(snapshot, indent=2) + "\n"
    if path.exists():
        try:
            previous = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            previous = None
        if isinstance(previous, dict):
            old = {k: v for k, v in previous.items() if k != "generated_at"}
            new = {k: v for k, v in snapshot.items() if k != "generated_at"}
            if old == new and "generated_at" in previous:
                snapshot = dict(snapshot, generated_at=previous["generated_at"])
                payload = json.dumps(snapshot, indent=2) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(payload, encoding="utf-8")


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #


def main() -> int:
    snapshot_path = ROOT / "data" / "profile.json"
    try:
        snapshot = build_snapshot()
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, RuntimeError, ValueError) as exc:
        print(f"warning: live fetch failed ({exc}); keeping previous snapshot", file=sys.stderr)
        return 0

    write_snapshot(snapshot_path, snapshot)
    blocks = build_bands(snapshot)

    readme_path = ROOT / "README.md"
    if readme_path.exists():
        current = readme_path.read_text(encoding="utf-8")
        updated = replace_block(current, "REPOS", render_repo_index(snapshot))
        for name, body in blocks.items():
            updated = replace_block(updated, name, body)
        if updated != current:
            write(readme_path, updated)

    print(
        "profile art rebuilt: "
        f"{snapshot['contributions']} contributions, "
        f"{snapshot['active_days']} active days, "
        f"{snapshot['longest_streak']}d longest streak, "
        f"{snapshot['public_repos']} public repos, "
        f"{snapshot['followers']} followers, "
        f"{snapshot['total_stars']} stars"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
