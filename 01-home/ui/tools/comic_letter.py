#!/usr/bin/env python
"""
comic_letter.py: add speech balloons, captions and sound effects to comic panels
and lay the panels out on a page. Needs only Pillow. Make the panel art first with
any tool and no text in it; this adds the lettering, so the words stay editable.
Fonts (Bangers and Comic Neue, both OFL) are read from ANAM_COMIC_FONT_DIR, default
<ANAM_PACK_DIR>/shared/fonts/canvas-fonts.

Usage:
    python tools/comic_letter.py script.json out.png
    python tools/comic_letter.py --demo out.png        # sample page with placeholder panels

Script (JSON):
{
  "page": {"width": 2048, "margin": 64, "gutter": 36, "bg": "#F4EEE3",
           "border": 7, "border_color": "#17161A",
           "title": "optional", "subtitle": "optional", "credit": "optional"},
  "rows": [
    {"height": 820, "panels": [
      {"image": "panel1.png", "weight": 1, "fit": "cover",
       "balloons": [
         {"kind": "speech", "text": "Is the kettle on?",
          "at": [0.28, 0.18], "tail_to": [0.40, 0.46], "width": 0.40, "size": 46},
         {"kind": "thought", "text": "maybe tea?", "at": [0.8, 0.2], "tail_to": [0.72, 0.5]},
         {"kind": "caption", "text": "Meanwhile, upstairs.", "corner": "tl"},
         {"kind": "sfx", "text": "CLANG", "at": [0.6, 0.6], "size": 140, "color": "#F2C14E", "rotate": -12}
       ]}
    ]}
  ]
}
Positions are FRACTIONS of the panel (0..1), so a script survives re-rendering at
any size. `width` is the max balloon text width as a fraction of the panel.
Text auto-wraps and auto-shrinks (down to min_size) until it fits.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import os

FONT_DIR = Path(os.environ.get("ANAM_COMIC_FONT_DIR")
                or Path(os.environ.get("ANAM_PACK_DIR") or Path(__file__).resolve().parents[1] / "data" / "pack")
                / "shared" / "fonts" / "canvas-fonts")
FONTS = {
    "dialogue": FONT_DIR / "ComicNeue-Bold.ttf",
    "caption": FONT_DIR / "ComicNeue-Regular.ttf",
    "sfx": FONT_DIR / "Bangers-Regular.ttf",
    "title": FONT_DIR / "Bangers-Regular.ttf",
}
INK = "#17161A"
PAPER = "#FFFDF8"


# ---------------------------------------------------------------- fonts & text
def font(role: str, size: int, path: str | None = None) -> ImageFont.FreeTypeFont:
    p = Path(path) if path else FONTS[role]
    return ImageFont.truetype(str(p), int(size))


def wrap(draw: ImageDraw.ImageDraw, text: str, fnt, max_w: int) -> list[str]:
    """Greedy word wrap on measured width; honors explicit newlines."""
    lines: list[str] = []
    for para in text.split("\n"):
        words = para.split()
        if not words:
            lines.append("")
            continue
        cur = words[0]
        for w in words[1:]:
            trial = f"{cur} {w}"
            if draw.textlength(trial, font=fnt) <= max_w:
                cur = trial
            else:
                lines.append(cur)
                cur = w
        lines.append(cur)
    return lines


def fit_text(draw, text, role, max_w, max_h, size, min_size=18, path=None):
    """Shrink the font until the wrapped block fits max_w x max_h.
    Returns (font, lines, block_w, block_h, line_h)."""
    size = int(size)
    while True:
        fnt = font(role, size, path)
        lines = wrap(draw, text, fnt, max_w)
        asc, desc = fnt.getmetrics()
        line_h = int((asc + desc) * 1.08)
        block_w = max(int(draw.textlength(l, font=fnt)) for l in lines) if lines else 0
        block_h = line_h * len(lines)
        if (block_w <= max_w and block_h <= max_h) or size <= min_size:
            return fnt, lines, block_w, block_h, line_h
        size -= 2


def draw_lines(draw, lines, fnt, cx, top, line_h, fill=INK, stroke=0, stroke_fill=None, align="center"):
    y = top
    for line in lines:
        w = draw.textlength(line, font=fnt)
        x = cx - w / 2 if align == "center" else cx
        draw.text((x, y), line, font=fnt, fill=fill, stroke_width=stroke, stroke_fill=stroke_fill)
        y += line_h


# ---------------------------------------------------------------- balloons
def _ellipse_edge_point(cx, cy, rx, ry, toward):
    """Point on the ellipse boundary in the direction of `toward`."""
    dx, dy = toward[0] - cx, toward[1] - cy
    if dx == 0 and dy == 0:
        return cx, cy + ry
    ang = math.atan2(dy / max(ry, 1), dx / max(rx, 1))
    return cx + rx * math.cos(ang), cy + ry * math.sin(ang)


def speech_balloon(img, draw, pw, ph, b):
    """Classic ellipse with a triangular tail. `at` is the balloon center."""
    cx, cy = b["at"][0] * pw, b["at"][1] * ph
    max_w = int(b.get("width", 0.40) * pw)
    max_h = int(b.get("max_height", 0.42) * ph)
    fnt, lines, bw, bh, lh = fit_text(draw, b["text"], "dialogue", max_w, max_h, b.get("size", 42),
                                      b.get("min_size", 18), b.get("font"))
    pad = b.get("pad", 0.55)                 # ellipse overshoot around the text block
    rx, ry = bw / 2 * (1 + pad) + 10, bh / 2 * (1 + pad) + 10
    rx = max(rx, ry * 1.1)                   # keep balloons a touch wider than tall
    fill = b.get("fill", PAPER)
    outline = b.get("outline", INK)
    lw = b.get("line", max(3, pw // 400))

    bbox = [cx - rx, cy - ry, cx + rx, cy + ry]
    if not b.get("tail_to"):
        draw.ellipse(bbox, fill=fill, outline=outline, width=lw)
    else:
        # One joined outline: the ellipse arc stops where the tail begins, the tail
        # edges continue it to the tip. Root points sit ON the ellipse, either side
        # of the parametric angle that faces the tip (Pillow's arc uses the same
        # parametrisation: angles from 3 o'clock, clockwise, in degrees).
        tx, ty = b["tail_to"][0] * pw, b["tail_to"][1] * ph
        a = math.atan2((ty - cy) / max(ry, 1), (tx - cx) / max(rx, 1))
        spread = b.get("tail_spread", 0.30)          # radians either side of the tip direction
        r1 = (cx + rx * math.cos(a - spread), cy + ry * math.sin(a - spread))
        r2 = (cx + rx * math.cos(a + spread), cy + ry * math.sin(a + spread))
        tail = [r1, (tx, ty), r2]
        draw.ellipse(bbox, fill=fill)
        draw.polygon(tail, fill=fill)
        start = math.degrees(a + spread)
        end = math.degrees(a - spread) + 360
        draw.arc(bbox, start=start, end=end, fill=outline, width=lw)
        draw.line(tail, fill=outline, width=lw, joint="curve")
    draw_lines(draw, lines, fnt, cx, cy - bh / 2, lh, fill=b.get("color", INK))


def thought_balloon(img, draw, pw, ph, b):
    """Cloud-ish ellipse with little bubbles trailing to `tail_to`."""
    cx, cy = b["at"][0] * pw, b["at"][1] * ph
    max_w = int(b.get("width", 0.34) * pw)
    max_h = int(b.get("max_height", 0.36) * ph)
    fnt, lines, bw, bh, lh = fit_text(draw, b["text"], "dialogue", max_w, max_h, b.get("size", 38),
                                      b.get("min_size", 16), b.get("font"))
    rx, ry = bw / 2 * 1.55 + 10, bh / 2 * 1.75 + 10
    rx = max(rx, ry * 1.1)
    fill, outline = b.get("fill", PAPER), b.get("outline", INK)
    lw = b.get("line", max(3, pw // 400))
    # scalloped edge: a ring of overlapping circles, then the core ellipse
    n = max(8, int((rx + ry) / 22))
    for i in range(n):
        a = 2 * math.pi * i / n
        r = (rx + ry) / 2 * 0.22
        x, y = cx + rx * 0.92 * math.cos(a), cy + ry * 0.92 * math.sin(a)
        draw.ellipse([x - r, y - r, x + r, y + r], fill=fill, outline=outline, width=lw)
    draw.ellipse([cx - rx * 0.92, cy - ry * 0.92, cx + rx * 0.92, cy + ry * 0.92], fill=fill)
    if b.get("tail_to"):
        tx, ty = b["tail_to"][0] * pw, b["tail_to"][1] * ph
        ex, ey = _ellipse_edge_point(cx, cy, rx, ry, (tx, ty))
        for k, t in enumerate((0.28, 0.62, 0.9)):
            x, y = ex + (tx - ex) * t, ey + (ty - ey) * t
            r = max(5, 16 - k * 4) * (pw / 1000)
            draw.ellipse([x - r, y - r, x + r, y + r], fill=fill, outline=outline, width=max(2, lw - 1))
    draw_lines(draw, lines, fnt, cx, cy - bh / 2, lh, fill=b.get("color", INK))


def caption_box(img, draw, pw, ph, b):
    """Rectangular narration box, pinned to a corner or placed by `at` (top-left)."""
    max_w = int(b.get("width", 0.55) * pw)
    max_h = int(b.get("max_height", 0.3) * ph)
    fnt, lines, bw, bh, lh = fit_text(draw, b["text"], "caption", max_w, max_h, b.get("size", 36),
                                      b.get("min_size", 16), b.get("font"))
    padx, pady = int(lh * 0.6), int(lh * 0.35)
    w, h = bw + padx * 2, bh + pady * 2
    m = int(b.get("inset", 0.03) * pw)
    corner = b.get("corner")
    if corner:
        x = m if "l" in corner else pw - m - w
        y = m if "t" in corner else ph - m - h
    else:
        x, y = b["at"][0] * pw, b["at"][1] * ph
    fill = b.get("fill", "#FBE9B8")
    draw.rounded_rectangle([x, y, x + w, y + h], radius=int(lh * 0.25), fill=fill,
                           outline=b.get("outline", INK), width=b.get("line", max(3, pw // 450)))
    draw_lines(draw, lines, fnt, x + padx, y + pady, lh, fill=b.get("color", INK), align="left")


def sfx_text(img, draw, pw, ph, b):
    """Big display lettering with a thick stroke; optional rotation via a pasted layer."""
    size = int(b.get("size", 120))
    fnt = font("sfx", size, b.get("font"))
    text = b["text"]
    stroke = b.get("stroke", max(4, size // 14))
    tw = int(draw.textlength(text, font=fnt)) + stroke * 2 + 8
    th = int(sum(fnt.getmetrics())) + stroke * 2 + 8
    layer = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ld.text((stroke + 4, stroke), text, font=fnt, fill=b.get("color", "#F2C14E"),
            stroke_width=stroke, stroke_fill=b.get("stroke_fill", INK))
    rot = b.get("rotate", 0)
    if rot:
        layer = layer.rotate(rot, expand=True, resample=Image.BICUBIC)
    cx, cy = b["at"][0] * pw, b["at"][1] * ph
    img.alpha_composite(layer, (int(cx - layer.width / 2), int(cy - layer.height / 2)))


DRAWERS = {"speech": speech_balloon, "thought": thought_balloon, "caption": caption_box, "sfx": sfx_text}


# ---------------------------------------------------------------- panels & page
def fit_image(src: Image.Image, w: int, h: int, mode: str, bg: str, anchor=(0.5, 0.5)) -> Image.Image:
    src = src.convert("RGBA")
    if mode == "contain":
        canvas = Image.new("RGBA", (w, h), bg)
        s = min(w / src.width, h / src.height)
        r = src.resize((max(1, int(src.width * s)), max(1, int(src.height * s))), Image.LANCZOS)
        canvas.alpha_composite(r, ((w - r.width) // 2, (h - r.height) // 2))
        return canvas
    s = max(w / src.width, h / src.height)              # cover
    r = src.resize((max(1, int(src.width * s)), max(1, int(src.height * s))), Image.LANCZOS)
    left = int((r.width - w) * anchor[0])
    top = int((r.height - h) * anchor[1])
    return r.crop((left, top, left + w, top + h))


def render_panel(p: dict, w: int, h: int, bg: str) -> Image.Image:
    if p.get("image"):
        img = fit_image(Image.open(p["image"]), w, h, p.get("fit", "cover"), bg, tuple(p.get("anchor", (0.5, 0.5))))
    else:
        img = Image.new("RGBA", (w, h), p.get("fill", "#CFCBC2"))
    draw = ImageDraw.Draw(img)
    for b in p.get("balloons", []):
        DRAWERS[b.get("kind", "speech")](img, draw, w, h, b)
        draw = ImageDraw.Draw(img)   # sfx composites a new layer; refresh the handle
    return img


def render(script: dict) -> Image.Image:
    pg = script.get("page", {})
    W = int(pg.get("width", 2048))
    margin, gutter = int(pg.get("margin", 64)), int(pg.get("gutter", 36))
    border, bcol = int(pg.get("border", 7)), pg.get("border_color", INK)
    bg = pg.get("bg", "#F4EEE3")
    rows = script["rows"]

    title_size = int(pg.get("title_size", W // 14))
    sub_size = int(pg.get("subtitle_size", W // 48))
    credit_size = int(pg.get("credit_size", W // 70))
    title_h = 0
    if pg.get("title"):
        title_h = int(title_size * 1.25) + (int(sub_size * 1.6) if pg.get("subtitle") else 0)
    credit_h = int(credit_size * 2.2) if pg.get("credit") else 0

    H = margin * 2 + title_h + credit_h + sum(int(r["height"]) for r in rows) + gutter * (len(rows) - 1)
    page = Image.new("RGBA", (W, H), bg)
    draw = ImageDraw.Draw(page)

    y = margin
    if pg.get("title"):
        tf = font("title", title_size)
        tw = draw.textlength(pg["title"], font=tf)
        draw.text(((W - tw) / 2, y), pg["title"], font=tf, fill=pg.get("title_color", INK),
                  stroke_width=pg.get("title_stroke", 0), stroke_fill=pg.get("title_stroke_fill", PAPER))
        y += int(title_size * 1.25)
        if pg.get("subtitle"):
            sf = font("caption", sub_size)
            sw = draw.textlength(pg["subtitle"], font=sf)
            draw.text(((W - sw) / 2, y), pg["subtitle"], font=sf, fill=pg.get("subtitle_color", "#5A5560"))
            y += int(sub_size * 1.6)

    inner_w = W - margin * 2
    for r in rows:
        rh = int(r["height"])
        panels = r["panels"]
        weights = [float(p.get("weight", 1)) for p in panels]
        total = sum(weights)
        avail = inner_w - gutter * (len(panels) - 1)
        x = margin
        for p, wt in zip(panels, weights):
            pw = int(avail * wt / total)
            tile = render_panel(p, pw - border * 2, rh - border * 2, bg)
            draw.rectangle([x, y, x + pw, y + rh], fill=bcol)   # the border is the frame
            page.alpha_composite(tile, (x + border, y + border))
            x += pw + gutter
        y += rh + gutter
    y -= gutter

    if pg.get("credit"):
        cf = font("caption", credit_size)
        cw = draw.textlength(pg["credit"], font=cf)
        draw.text(((W - cw) / 2, y + int(credit_size * 0.8)), pg["credit"], font=cf,
                  fill=pg.get("credit_color", "#5A5560"))
    return page.convert("RGB")


DEMO = {
    "page": {"width": 1600, "title": "SAMPLE PAGE", "subtitle": "comic_letter.py demo with placeholder panels",
             "credit": "lettered with comic_letter.py"},
    "rows": [
        {"height": 620, "panels": [
            {"fill": "#8DB3C9", "balloons": [
                {"kind": "speech", "text": "This balloon wraps its words and shrinks the font until they fit.",
                 "at": [0.32, 0.22], "tail_to": [0.45, 0.62], "width": 0.42, "size": 40},
                {"kind": "caption", "text": "Panel one.", "corner": "tl"}]},
            {"fill": "#C9B48D", "weight": 0.8, "balloons": [
                {"kind": "thought", "text": "maybe tea?", "at": [0.72, 0.2], "tail_to": [0.6, 0.55]},
                {"kind": "sfx", "text": "CLANG", "at": [0.4, 0.68], "size": 120, "rotate": -10}]}]},
        {"height": 420, "panels": [
            {"fill": "#B48DC9", "balloons": [
                {"kind": "caption", "text": "A caption box pinned to the bottom-right corner.", "corner": "br", "width": 0.6}]}]},
    ],
}


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    if argv[0] == "--demo":
        script, out = DEMO, Path(argv[1])
    else:
        script, out = json.loads(Path(argv[0]).read_text(encoding="utf-8")), Path(argv[1])
    img = render(script)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, quality=95)
    print(f"wrote {out}  {img.width}x{img.height}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
