"""Draw the Candlelit Cottage pictures used by the README pages.

Every picture is a small hand-written SVG: no fonts, no photos, no scripts, no
links to anywhere. The words use a Georgia serif stack, so each reader sees
their own computer's serif if Georgia is missing.

Run from anywhere:

    py -3.11 scripts\\make_readme_pictures.py

It (re)writes the pictures in the top-level `assets/` folder. Change a colour or
a word below, run it again, and look at the result before sharing it.

A banner for another piece, in the same style (writes a night and a dusk file):

    py -3.11 scripts\\make_readme_pictures.py --banner NAME "Title" "first line" "second line"

for example `--banner photos "Photos" "your companion makes pictures" "with your own account"`
writes `assets/banner-photos-night.svg` and `assets/banner-photos-dusk.svg`.
Add `--icon home|mind|hands|create|reach|world|skills|studio` for a little drawing
beside the title.

After changing pictures, add or re-hash them in SETUP_MANIFEST.json and run
`scripts\\verify_setups.py` (see scripts/README.md).
"""

from __future__ import annotations

import argparse
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
FONT = "Georgia, 'Times New Roman', Times, serif"
REDUCE = "@media (prefers-reduced-motion: reduce){*{animation:none!important}}"

# ---------------------------------------------------------------- words
TITLE = "Sharing MCPs"
SUB1 = "a toybox of pieces for building"
SUB2 = "a home for your AI companions"
HERO_ALT = "Sharing MCPs: a toybox of pieces for building a home for your AI companions"
STUDIO = ("Studio", "your companion makes lyric videos,", "music videos and little dancing figures")
STUDIO_ALT = "Studio: your companion makes lyric videos, music videos and little dancing figures"
TEMPLATE = ("Your Piece", "a line about what it does", "and who it is for")

TOOLBOXES = [
    ("01", "Home", "home", "#E9A3AE"),
    ("02", "Mind", "mind", "#C9B6DE"),
    ("03", "Hands", "hands", "#F2B994"),
    ("04", "Create", "create", "#EBCB6B"),
    ("05", "Reach", "reach", "#E28C9C"),
    ("06", "World", "world", "#9FB98E"),
    ("07", "Skills", "skills", "#A9C2D6"),
]
SIGNS = [
    ("computer", "home", "runs on your computer"),
    ("cloud", "cloud", "lives in your cloud"),
    ("reading", "skills", "just reading"),
]

# ---------------------------------------------------------------- colours
NIGHT = dict(bg1="#2B1D23", bg2="#3B272A", title="#FBE6B0", sub="#F4C3CB", wire="#7C6555", cloth="#F2B7C0",
             cloth_op=0.38, cloth_base="#3B272A", halo=".16", candle="#F7EBD9", drip="#FFF8EE", cap="#8C7663",
             petal="#EFDDBF", petal_edge="#C9A98C", centre="#E3B34A", leaf="#7F9670", leafd="#5E7253")
DUSK = dict(bg1="#FFF6E7", bg2="#FBE7DA", title="#5C3B35", sub="#A44D5C", wire="#B39A84", cloth="#EBA4AF",
            cloth_op=0.55, cloth_base="#FFF5F1", halo=".22", candle="#FFF1DC", drip="#FFF9F0", cap="#A68E79",
            petal="#FFFFFF", petal_edge="#E3B5BB", centre="#F4D77F", leaf="#93AD84", leafd="#6F8C62")
BULBS_NIGHT = ["#FFE3A0", "#F7B6C2", "#D3E6B7", "#FFF2D2"]
BULBS_DUSK = ["#F5C85E", "#EE93A4", "#A9C98C", "#F7DC9A"]
TAG_BG = "#2F2127"
TAG_EDGE = "#6E4E48"
TAG_TEXT = "#FBE6B0"


# ---------------------------------------------------------------- helpers
def svg(w, h, body, title, desc, style="", defs=""):
    out = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
           f'role="img" aria-labelledby="t d"><title id="t">{escape(title)}</title><desc id="d">{escape(desc)}</desc>')
    if style:
        out += f"<style>{style}</style>"
    if defs:
        out += f"<defs>{defs}</defs>"
    return out + body + "</svg>\n"


def text(x, y, s, size, fill, italic=False, bold=False, anchor="middle", spacing=0):
    st = ' font-style="italic"' if italic else ""
    wt = ' font-weight="bold"' if bold else ""
    ls = f' letter-spacing="{spacing}"' if spacing else ""
    return (f'<text x="{x}" y="{y}" font-family="{FONT}" font-size="{size}" fill="{fill}" '
            f'text-anchor="{anchor}"{st}{wt}{ls}>{escape(s)}</text>')


def approx_w(s, size, k=0.5):
    return len(s) * size * k


def gingham(pid, base, stripe, size, op=0.45):
    h = size / 2
    return (f'<pattern id="{pid}" width="{size}" height="{size}" patternUnits="userSpaceOnUse">'
            f'<rect width="{size}" height="{size}" fill="{base}"/>'
            f'<rect width="{h}" height="{size}" fill="{stripe}" fill-opacity="{op}"/>'
            f'<rect width="{size}" height="{h}" fill="{stripe}" fill-opacity="{op}"/></pattern>')


def daisy(cx, cy, r, petal, centre, edge, n=8, rot=0):
    p = []
    for i in range(n):
        a = rot + 360 * i / n
        p.append(f'<ellipse cx="{cx:.1f}" cy="{cy - r * 0.55:.1f}" rx="{r * 0.27:.1f}" ry="{r * 0.5:.1f}" '
                 f'fill="{petal}" stroke="{edge}" stroke-width="{max(0.8, r * 0.06):.1f}" '
                 f'transform="rotate({a:.0f} {cx:.1f} {cy:.1f})"/>')
    p.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 0.3:.1f}" fill="{centre}"/>')
    return "".join(p)


def leaf(x, y, l, w, angle, fill, vein=None):
    v = f'<path d="M0 0 L{l * 0.85:.1f} 0" stroke="{vein}" stroke-width="1.2" fill="none"/>' if vein else ""
    return (f'<g transform="translate({x:.1f} {y:.1f}) rotate({angle:.0f})">'
            f'<path d="M0 0 Q{l / 2:.1f} {-w:.1f} {l:.1f} 0 Q{l / 2:.1f} {w:.1f} 0 0Z" fill="{fill}"/>{v}</g>')


def posy(x, y, c, flip=False):
    """A few daisies resting on the tablecloth, with sage leaves under them."""
    m = -1 if flip else 1
    return (leaf(x - 6 * m, y + 2, 40, 10, 195 if not flip else -15, c["leaf"], c["leafd"])
            + leaf(x + 8 * m, y + 3, 36, 9, -12 if not flip else 192, c["leaf"], c["leafd"])
            + daisy(x, y - 6, 27, c["petal"], c["centre"], c["petal_edge"], 9, rot=12)
            + leaf(x + 128 * m, y + 2, 26, 7, -20 if not flip else 200, c["leaf"], c["leafd"])
            + daisy(x + 134 * m, y - 2, 17, c["petal"], c["centre"], c["petal_edge"], 8, rot=30))


def sparkle(x, y, r, fill, cls=""):
    c = f' class="{cls}"' if cls else ""
    return (f'<path{c} d="M{x} {y - r} Q{x} {y} {x + r} {y} Q{x} {y} {x} {y + r} Q{x} {y} {x - r} {y} '
            f'Q{x} {y} {x} {y - r}Z" fill="{fill}"/>')


def heart(cx, cy, s, fill):
    return (f'<path transform="translate({cx} {cy}) scale({s})" d="M0 -2.5C-1.6 -4.9 -5.5 -3.9 -5.5 -1 '
            f'C-5.5 1.6 0 5 0 5S5.5 1.6 5.5 -1C5.5 -3.9 1.6 -4.9 0 -2.5Z" fill="{fill}"/>')


def icon(kind, fill, hole, acc=("#F2C4C9", "#F6E3A1", "#C9D6B8")):
    """Little filled drawings in a 48 x 48 box."""
    if kind == "home":
        return (f'<path d="M24 6 L43 22.5 L38.5 22.5 L38.5 41 L9.5 41 L9.5 22.5 L5 22.5Z" fill="{fill}"/>'
                f'<rect x="20" y="29" width="8" height="12" rx="3.5" fill="{hole}"/>' + heart(24, 20, 1.05, hole))
    if kind == "mind":
        return ('<path d="M24 10 C20 6 12 8 12 14 C7 15 6 22 9 25 C6 29 9 36 15 36 C17 40 22 40 24 37 '
                'C26 40 31 40 33 36 C39 36 42 29 39 25 C42 22 41 15 36 14 C36 8 28 6 24 10Z" '
                f'fill="{fill}"/><path d="M24 11 V37 M16.5 18 q4.5 2 3.5 6.5 M31.5 18 q-4.5 2 -3.5 6.5 '
                f'M14.5 29 q4.5 -1.5 6.5 2 M33.5 29 q-4.5 -1.5 -6.5 2" stroke="{hole}" stroke-width="2.2" '
                'fill="none" stroke-linecap="round"/>')
    if kind == "hands":
        return (f'<g fill="{fill}"><rect x="13" y="10" width="5.6" height="20" rx="2.8"/>'
                '<rect x="19.2" y="7" width="5.6" height="22" rx="2.8"/>'
                '<rect x="25.4" y="8" width="5.6" height="22" rx="2.8"/>'
                '<rect x="31.6" y="11.5" width="5.6" height="19" rx="2.8"/>'
                '<rect x="13" y="20" width="24.2" height="21" rx="9"/>'
                '<rect x="5.5" y="21" width="6.2" height="16" rx="3.1" transform="rotate(-38 8.6 29)"/></g>'
                f'<path d="M19 33 q5 3 11 0" stroke="{hole}" stroke-width="2" fill="none" stroke-linecap="round"/>')
    if kind == "create":
        return (f'<path d="M24 7C13 7 5 14.5 5 24c0 9 7 16 15 16 3 0 4.2-2 3.2-4.5-1-2.6 1-4.5 3.5-4.5H32'
                f'c6 0 11-4 11-10C43 13 34.5 7 24 7z" fill="{fill}"/>'
                f'<circle cx="14.5" cy="22" r="3.3" fill="{acc[0]}" stroke="{hole}" stroke-width="1.2"/>'
                f'<circle cx="20.5" cy="14.5" r="3.3" fill="{acc[1]}" stroke="{hole}" stroke-width="1.2"/>'
                f'<circle cx="30.5" cy="14.5" r="3.3" fill="{acc[2]}" stroke="{hole}" stroke-width="1.2"/>'
                f'<circle cx="35.5" cy="22" r="3.3" fill="{hole}"/>')
    if kind == "reach":
        return (f'<rect x="5" y="13" width="36" height="25" rx="4" fill="{fill}"/>'
                f'<path d="M7.5 16 L23 27.5 L38.5 16" stroke="{hole}" stroke-width="2.4" fill="none" '
                'stroke-linejoin="round" stroke-linecap="round"/>' + heart(39, 12, 1.25, hole) + heart(39, 12, 0.8, acc[0]))
    if kind == "world":
        return (f'<circle cx="24" cy="24" r="17" fill="{fill}"/>'
                f'<ellipse cx="24" cy="24" rx="7" ry="17" stroke="{hole}" stroke-width="2.2" fill="none"/>'
                f'<path d="M7 24 H41 M10 15.5 H38 M10 32.5 H38" stroke="{hole}" stroke-width="2" fill="none"/>')
    if kind == "skills":
        return (f'<path d="M24 13 C18 9 11 9 5.5 11 V37 C11 35 18 35 24 39Z" fill="{fill}"/>'
                f'<path d="M24 13 C30 9 37 9 42.5 11 V37 C37 35 30 35 24 39Z" fill="{fill}" opacity=".8"/>'
                f'<path d="M10 17 q5-1.5 10 .5 M10 22.5 q5-1.5 10 .5 M28 17.5 q5-2 10-.5 M28 23 q5-2 10-.5" '
                f'stroke="{hole}" stroke-width="1.8" fill="none" stroke-linecap="round"/>')
    if kind == "cloud":
        return ('<path d="M14 37 C8 37 4.5 33 4.5 28.5 C4.5 24 8.5 20.5 13 21 C14 15 19 11 25 11 '
                'C31.5 11 36 16 36.5 21.5 C40.5 21.5 43.5 25 43.5 29 C43.5 33.5 40 37 36 37Z" '
                f'fill="{fill}"/>' + sparkle(25, 25, 4, hole))
    if kind == "studio":
        return (f'<path d="M18 34 V13 L38 8.5 V29.5" stroke="{fill}" stroke-width="3.6" fill="none" stroke-linejoin="round"/>'
                f'<path d="M18 13 L38 8.5 V14 L18 18.5Z" fill="{fill}"/>'
                f'<ellipse cx="13.5" cy="34.5" rx="5.6" ry="4.3" transform="rotate(-20 13.5 34.5)" fill="{fill}"/>'
                f'<ellipse cx="33.5" cy="30" rx="5.6" ry="4.3" transform="rotate(-20 33.5 30)" fill="{fill}"/>')
    raise ValueError(f"unknown icon: {kind}")


def place_icon(kind, x, y, size, fill, hole, acc=("#F2C4C9", "#F6E3A1", "#C9D6B8")):
    return f'<g transform="translate({x:.1f} {y}) scale({size / 48:.3f})">{icon(kind, fill, hole, acc)}</g>'


def swag_points(x0, x1, y, dip, segs, per):
    w = (x1 - x0) / segs
    path = f"M{x0} {y}"
    pts = []
    for i in range(segs):
        a = x0 + i * w
        b = a + w
        c = (a + b) / 2
        path += f" Q{c:.1f} {y + dip * 2} {b:.1f} {y}"
        for k in range(per):
            t = (k + 0.5) / per
            pts.append(((1 - t) ** 2 * a + 2 * (1 - t) * t * c + t * t * b,
                        (1 - t) ** 2 * y + 2 * (1 - t) * t * (y + dip * 2) + t * t * y))
    return path, pts


def glow_defs(colours, prefix):
    out = []
    for i, c in enumerate(colours):
        out.append(f'<radialGradient id="{prefix}{i}"><stop offset="0" stop-color="{c}" stop-opacity=".75"/>'
                   f'<stop offset=".45" stop-color="{c}" stop-opacity=".22"/>'
                   f'<stop offset="1" stop-color="{c}" stop-opacity="0"/></radialGradient>')
    return "".join(out), [f"{prefix}{i}" for i in range(len(colours))]


def bulbs(pts, colours, glow_ids, r, cap):
    out = []
    for i, (x, y) in enumerate(pts):
        out.append(f'<g class="tw tw{i % 4}"><circle cx="{x:.1f}" cy="{y + r + 5:.1f}" r="{r * 3.2:.1f}" '
                   f'fill="url(#{glow_ids[i % len(glow_ids)]})"/>'
                   f'<rect x="{x - 3:.1f}" y="{y - 1:.1f}" width="6" height="6" rx="1.5" fill="{cap}"/>'
                   f'<ellipse cx="{x:.1f}" cy="{y + r + 4:.1f}" rx="{r * 0.78:.1f}" ry="{r:.1f}" '
                   f'fill="{colours[i % len(colours)]}"/></g>')
    return "".join(out)


# Slow, soft movement only: lights breathe, flames sway. Flowers stay still.
TWINKLE = ("@keyframes tw{0%,100%{opacity:1}50%{opacity:.5}}"
           ".tw{animation:tw 4.2s ease-in-out infinite}.tw1{animation-duration:5.1s;animation-delay:-1.3s}"
           ".tw2{animation-duration:3.7s;animation-delay:-2.4s}.tw3{animation-duration:4.8s;animation-delay:-.6s}")
FLICKER = ("@keyframes fl{0%,100%{transform:scale(1,1) skewX(0)}30%{transform:scale(.97,1.04) skewX(1.5deg)}"
           "60%{transform:scale(1.02,.97) skewX(-1.2deg)}}"
           ".flame{transform-box:fill-box;transform-origin:50% 100%;animation:fl 3.4s ease-in-out infinite}"
           ".flame2{animation-duration:4.1s;animation-delay:-1.7s}")


def candle(x, base_y, w, h, body, drip, flame_cls="flame"):
    top = base_y - h
    return (f'<circle cx="{x}" cy="{top - 22}" r="{w * 2.4:.0f}" fill="url(#cglow)"/>'
            f'<rect x="{x - w / 2}" y="{top}" width="{w}" height="{h}" rx="5" fill="{body}"/>'
            f'<path d="M{x - w / 2} {top + 6} q{w * 0.2:.1f} 14 {w * 0.32:.1f} 2 q{w * 0.12:.1f} 20 {w * 0.3:.1f} 0 '
            f'q{w * 0.15:.1f} 9 {w * 0.38:.1f} -2 V{top + 3} Q{x} {top - 3} {x - w / 2} {top + 3}Z" fill="{drip}"/>'
            f'<path d="M{x} {top} v-8" stroke="#4A3328" stroke-width="2.4" stroke-linecap="round"/>'
            f'<path class="{flame_cls}" d="M{x} {top - 8} C{x - 9} {top - 16} {x - 6} {top - 30} {x} {top - 42} '
            f'C{x + 6} {top - 30} {x + 9} {top - 16} {x} {top - 8}Z" fill="#FFD27A"/>'
            f'<path class="{flame_cls}" d="M{x} {top - 9} C{x - 4} {top - 14} {x - 3} {top - 22} {x} {top - 28} '
            f'C{x + 3} {top - 22} {x + 4} {top - 14} {x} {top - 9}Z" fill="#FFF6DA"/>')


# ---------------------------------------------------------------- pictures
def banner(c, dark, w, h, title, l1, l2, title_size, sub_size, kind, alt, icon_kind=None):
    g_defs, gids = glow_defs(BULBS_NIGHT, "bg")
    defs = (g_defs
            + f'<linearGradient id="p" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{c["bg1"]}"/>'
              f'<stop offset="1" stop-color="{c["bg2"]}"/></linearGradient>'
            + f'<radialGradient id="halo"><stop offset="0" stop-color="#FFD98A" stop-opacity="{c["halo"]}"/>'
              '<stop offset="1" stop-color="#FFD98A" stop-opacity="0"/></radialGradient>'
            + '<radialGradient id="cglow"><stop offset="0" stop-color="#FFD27A" stop-opacity=".55"/>'
              '<stop offset=".5" stop-color="#FFD27A" stop-opacity=".14"/><stop offset="1" stop-color="#FFD27A" stop-opacity="0"/></radialGradient>'
            + gingham("g", c["cloth_base"], c["cloth"], 26, c["cloth_op"])
            + f'<clipPath id="r"><rect width="{w}" height="{h}" rx="28"/></clipPath>')
    cloth_y = h - 34
    b = [f'<g clip-path="url(#r)"><rect width="{w}" height="{h}" fill="url(#p)"/>',
         f'<ellipse cx="{w / 2}" cy="{h * 0.55}" rx="{w * 0.42}" ry="{h * 0.62}" fill="url(#halo)"/>']
    path, pts = swag_points(-20, w + 20, 14, 16, 5, 7)
    b.append(f'<path d="{path}" stroke="{c["wire"]}" stroke-width="2.2" fill="none"/>')
    b.append(bulbs(pts, BULBS_NIGHT if dark else BULBS_DUSK, gids, 9, c["cap"]))
    b.append(f'<rect x="0" y="{cloth_y}" width="{w}" height="34" fill="url(#g)"/>')
    b.append(f'<path d="M0 {cloth_y} H{w}" stroke="{c["cloth"]}" stroke-width="2" opacity=".7"/>')
    tall = kind == "hero"
    b.append(candle(118, cloth_y + 6, 30, 92 if tall else 80, c["candle"], c["drip"]))
    b.append(candle(170, cloth_y + 6, 24, 58 if tall else 50, c["candle"], c["drip"], "flame flame2"))
    b.append(candle(w - 120, cloth_y + 6, 30, 104 if tall else 86, c["candle"], c["drip"], "flame flame2"))
    b.append(candle(w - 172, cloth_y + 6, 24, 66 if tall else 54, c["candle"], c["drip"]))
    if tall:
        # daisies resting on the cloth at the foot of the candles
        b.append(posy(72, cloth_y + 4, c))
        b.append(posy(w - 72, cloth_y + 4, c, flip=True))
        b.append(text(w / 2, 142, title, title_size, c["title"], spacing=1))
        b.append(text(w / 2, 208, l1, sub_size, c["sub"], italic=True))
        b.append(text(w / 2, 262, l2, sub_size, c["sub"], italic=True))
        b.append(sparkle(w / 2 - 330, 112, 12, c["title"]))
        b.append(sparkle(w / 2 + 330, 112, 12, c["title"]))
    else:
        b.append(leaf(212, cloth_y + 4, 30, 8, 195, c["leaf"], c["leafd"]))
        b.append(daisy(222, cloth_y - 2, 19, c["petal"], c["centre"], c["petal_edge"], 8, rot=20))
        tw = approx_w(title, title_size, 0.5)
        tx = w / 2 + (28 if icon_kind else 0)
        if icon_kind:
            b.append(place_icon(icon_kind, tx - tw / 2 - 70, 52, 52, c["title"], c["bg1"]))
        b.append(text(tx, 100, title, title_size, c["title"], spacing=1))
        b.append(text(w / 2, 148, l1, sub_size, c["sub"], italic=True))
        b.append(text(w / 2, 190, l2, sub_size, c["sub"], italic=True))
    b.append("</g>")
    mood = "A candlelit night" if dark else "A warm candlelit dusk"
    desc = (f"{mood}: a string of fairy lights twinkling softly along the top, candles flickering on a pink "
            "gingham tablecloth, and little white daisies resting beside them.")
    return svg(w, h, "".join(b), alt, desc, style=TWINKLE + FLICKER + REDUCE, defs=defs)


def divider():
    w, h = 1280, 60
    g_defs, gids = glow_defs(BULBS_NIGHT, "bg")
    path, pts = swag_points(56, w - 56, 10, 9, 6, 6)
    pts = [p for p in pts if abs(p[0] - w / 2) > 26]
    petal, centre, edge = "#FFF6E6", "#F0C75E", "#D9A7AE"
    b = [f'<path d="{path}" stroke="#A48B78" stroke-width="2" fill="none"/>',
         bulbs(pts, BULBS_NIGHT, gids, 6, "#A48B78"),
         leaf(22, 18, 22, 6, 200, "#93AD84", "#6F8C62"), daisy(30, 12, 16, petal, centre, edge, 8, rot=10),
         leaf(w - 22, 18, 22, 6, -20, "#93AD84", "#6F8C62"), daisy(w - 30, 12, 16, petal, centre, edge, 8, rot=25),
         daisy(w / 2, 16, 10, petal, centre, edge, 8)]
    return svg(w, h, "".join(b), "a string of fairy lights",
               "A string of softly twinkling fairy lights in butter, blush and sage, with a little daisy at each end and one in the middle.",
               style=TWINKLE + REDUCE, defs=g_defs)


GLOW = ('<radialGradient id="gl"><stop offset="0" stop-color="#FFD98A" stop-opacity=".5"/>'
        '<stop offset="1" stop-color="#FFD98A" stop-opacity="0"/></radialGradient>')


def label(num, name, kind, acc):
    w, h = 300, 84
    b = [f'<rect x="1.5" y="1.5" width="{w - 3}" height="{h - 3}" rx="20" fill="{TAG_BG}" stroke="{TAG_EDGE}" stroke-width="2"/>',
         '<circle cx="50" cy="42" r="38" fill="url(#gl)"/>',
         place_icon(kind, 30, 22, 40, TAG_TEXT, TAG_BG, (acc, "#FFE3A0", "#D3E6B7")),
         text(92, 52, num, 22, acc, anchor="start", spacing=1),
         text(126, 53, name, 31, TAG_TEXT, anchor="start", bold=True),
         f'<circle cx="{w - 24}" cy="22" r="9" fill="{acc}" fill-opacity=".25"/><circle cx="{w - 24}" cy="22" r="4.5" fill="{acc}"/>']
    return svg(w, h, "".join(b), f"{num} · {name}", f"A small candlelit label for the {name} toolbox.", defs=GLOW)


def sign(kind, words):
    size = 25
    w = int(approx_w(words, size, 0.47) + 92)
    h = 56
    b = [f'<rect x="1.5" y="1.5" width="{w - 3}" height="{h - 3}" rx="27" fill="{TAG_BG}" stroke="{TAG_EDGE}" stroke-width="2"/>',
         '<circle cx="31" cy="28" r="26" fill="url(#gl)"/>',
         place_icon(kind, 17, 14, 28, TAG_TEXT, TAG_BG),
         text(58, 36, words, size, TAG_TEXT, anchor="start", italic=True)]
    return svg(w, h, "".join(b), words, f"A little candlelit sign: {words}.", defs=GLOW)


def tiny(kind, words):
    b = [f'<circle cx="14" cy="14" r="13" fill="{TAG_BG}" stroke="{TAG_EDGE}" stroke-width="1.5"/>',
         place_icon(kind, 4, 4, 20, TAG_TEXT, TAG_BG)]
    return svg(28, 28, "".join(b), words, f"A tiny sign: {words}.")


def piece_banners(name, title, l1, l2, icon_kind=None):
    alt = f"{title}: {l1} {l2}"
    for mode, colours, dark in (("night", NIGHT, True), ("dusk", DUSK, False)):
        put(f"banner-{name}-{mode}.svg", banner(colours, dark, 1280, 240, title, l1, l2, 78, 40, "piece", alt, icon_kind))


def put(name, content):
    ASSETS.mkdir(exist_ok=True)
    (ASSETS / name).write_text(content, encoding="utf-8", newline="\n")
    print(f"wrote assets/{name} ({len(content.encode('utf-8'))} bytes)")


def build_all():
    put("banner-night.svg", banner(NIGHT, True, 1280, 320, TITLE, SUB1, SUB2, 100, 50, "hero", HERO_ALT))
    put("banner-dusk.svg", banner(DUSK, False, 1280, 320, TITLE, SUB1, SUB2, 100, 50, "hero", HERO_ALT))
    for mode, colours, dark in (("night", NIGHT, True), ("dusk", DUSK, False)):
        put(f"banner-studio-{mode}.svg", banner(colours, dark, 1280, 240, *STUDIO, 78, 40, "piece", STUDIO_ALT, "studio"))
        put(f"banner-template-{mode}.svg", banner(colours, dark, 1280, 240, *TEMPLATE, 78, 40, "piece",
                                                   "Your Piece: a line about what it does and who it is for"))
    put("divider.svg", divider())
    for num, name, kind, acc in TOOLBOXES:
        put(f"toolbox-{num}-{kind}.svg", label(num, name, kind, acc))
    for key, kind, words in SIGNS:
        put(f"sign-{key}.svg", sign(kind, words))
        put(f"tiny-{key}.svg", tiny(kind, words))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--banner", nargs=4, metavar=("NAME", "TITLE", "LINE1", "LINE2"),
                    help="draw a night and dusk banner for one piece instead of the whole set")
    ap.add_argument("--icon", choices=["home", "mind", "hands", "create", "reach", "world", "skills", "studio"])
    args = ap.parse_args()
    if args.banner:
        name, title, l1, l2 = args.banner
        if not name.replace("-", "").isalnum():
            ap.error("NAME may use letters, numbers and dashes only")
        piece_banners(name.lower(), title, l1, l2, args.icon)
    else:
        build_all()


if __name__ == "__main__":
    main()
