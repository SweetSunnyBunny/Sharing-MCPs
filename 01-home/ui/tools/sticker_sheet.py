#!/usr/bin/env python
"""
sticker_sheet.py: lay out many die-cut stickers on printable sticker-paper pages.
Uses tools/sticker_cut.py for each sticker, then packs them onto pages.

Steps:
  1. Runs every picture through sticker_cut.make_sticker (same white die-cut
     border, same speck-dropping and hole-filling, same cutout rule for opaque
     pictures), after scaling the ART so its longest side is --art-mm.
  2. Packs the stickers onto pages in rows (tallest first), inside the page
     margin, with --gap-mm between neighbours so the blade never has to choose.
     If they don't all fit, it starts another page; nothing is shrunk to cram.
  3. Writes, per page:
       <name>_p<N>.png          the print file: stickers on plain white paper,
                                true page size, tagged with the print DPI.
       <name>_p<N>_cut.svg      every cut line on that page at true size (mm),
                                magenta, in one group named "CutContour".
       <name>_p<N>_preview.png  the page on dark plum with the cut lines drawn,
                                so you can SEE the borders before you print.
     and <name>_layout.json: which picture landed where (mm from the top-left).

Usage (with the app's Python, from the app folder):
    python tools/sticker_sheet.py <out_dir> <image> [<image> ...]
        [--name sheet] [--page letter|a4] [--page-margin-mm 10] [--gap-mm 3]
        [--art-mm 40] [--border-mm 3] [--dpi 300] [--merge] [--cutout]

    --art-mm 0   keeps each picture at its own size at the print DPI.
    --merge      each picture's separate pieces become one sticker.

Print-then-cut machines want registration marks of their own; their software
adds them, so this page does not. Nothing here touches the source pictures.
Tests: tests/test_sticker_sheet.py.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

_CUT_PATH = Path(__file__).resolve().parent / "sticker_cut.py"
_spec = importlib.util.spec_from_file_location("sticker_cut", _CUT_PATH)
sticker_cut = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sticker_cut)

MM_PER_INCH = sticker_cut.MM_PER_INCH
PAGES_MM = {"letter": (215.9, 279.4), "a4": (210.0, 297.0)}


def scale_art(img: Image.Image, art_px: int) -> Image.Image:
    """Scale so the longest side of the visible art is art_px (0 = leave alone)."""
    img = img.convert("RGBA")
    if art_px <= 0:
        return img
    box = img.getchannel("A").point(lambda a: 255 if a > 16 else 0).getbbox()
    if box is None:
        return img
    img = img.crop(box)
    w, h = img.size
    f = art_px / max(w, h)
    return img.resize((max(1, round(w * f)), max(1, round(h * f))), Image.LANCZOS)


def pack(sizes, area_w: int, area_h: int, gap: int):
    """Shelf-pack (w, h) boxes, tallest first. Returns [(index, page, x, y)].

    Raises ValueError for a box that can't fit on an empty page.
    """
    order = sorted(range(len(sizes)), key=lambda i: (-sizes[i][1], -sizes[i][0], i))
    placed, page, x, y, shelf_h = [], 0, 0, 0, 0
    for i in order:
        w, h = sizes[i]
        if w > area_w or h > area_h:
            raise ValueError(f"Sticker {i} ({w}x{h}px) is bigger than the printable area.")
        if x > 0 and x + w > area_w:          # next row
            x, y, shelf_h = 0, y + shelf_h + gap, 0
        if y + h > area_h:                    # next page
            page, x, y, shelf_h = page + 1, 0, 0, 0
        placed.append((i, page, x, y))
        x += w + gap
        shelf_h = max(shelf_h, h)
    return sorted(placed)


def page_svg(contours, page_w: int, page_h: int, dpi: int) -> str:
    """All of one page's cut lines, same conventions as sticker_cut.cut_svg."""
    return sticker_cut.cut_svg(contours, page_w, page_h, dpi)


def run(images, out_dir: Path, name: str = "sheet", page: str = "letter",
        page_margin_mm: float = 10.0, gap_mm: float = 3.0, art_mm: float = 40.0,
        border_mm: float = 3.0, dpi: int = 300, merge: bool = False,
        force_cutout: bool = False, alpha_threshold: int = 16) -> dict:
    mm = lambda v: sticker_cut.mm_to_px(v, dpi)
    pw, ph = (round(v / MM_PER_INCH * dpi) for v in PAGES_MM[page])
    margin, gap = mm(page_margin_mm), mm(gap_mm)
    area_w, area_h = pw - 2 * margin, ph - 2 * margin

    made = []
    for src in images:
        img = Image.open(src)
        img.load()
        used_cutout = force_cutout or sticker_cut.needs_cutout(img)
        art = sticker_cut.cutout(img) if used_cutout else img
        art = scale_art(art, mm(art_mm))
        # margin_px=0: the sheet's gap is the only space between neighbours.
        m = sticker_cut.make_sticker(art, mm(border_mm), 0,
                                     alpha_threshold=alpha_threshold, merge=merge)
        m["source"], m["cutout"] = str(src), used_cutout
        made.append(m)

    spots = pack([m["sticker"].size for m in made], area_w, area_h, gap)
    pages = max(p for _, p, _, _ in spots) + 1
    out_dir.mkdir(parents=True, exist_ok=True)
    layout, files = [], []
    for p in range(pages):
        sheet = Image.new("RGBA", (pw, ph), (255, 255, 255, 255))
        ground = Image.new("RGBA", (pw, ph), sticker_cut.PREVIEW_BG)
        contours = []
        for i, pg, x, y in spots:
            if pg != p:
                continue
            m = made[i]
            ox, oy = margin + x, margin + y
            sheet.alpha_composite(m["sticker"], (ox, oy))
            ground.alpha_composite(m["sticker"], (ox, oy))
            contours += [c + np.array([ox, oy]) for c in m["contours"]]
            w, h = m["sticker"].size
            layout.append({"source": m["source"], "page": p + 1,
                           "x_mm": round(ox / dpi * MM_PER_INCH, 1),
                           "y_mm": round(oy / dpi * MM_PER_INCH, 1),
                           "w_mm": round(w / dpi * MM_PER_INCH, 1),
                           "h_mm": round(h / dpi * MM_PER_INCH, 1),
                           "pieces": m["pieces"], "cutout": m["cutout"]})
        stem = out_dir / f"{name}_p{p + 1}"
        png, svg, prev = (Path(f"{stem}.png"), Path(f"{stem}_cut.svg"),
                          Path(f"{stem}_preview.png"))
        sheet.convert("RGB").save(png, dpi=(dpi, dpi))
        svg.write_text(page_svg(contours, pw, ph, dpi), encoding="utf-8")
        canvas = np.array(ground)
        line = tuple(int(sticker_cut.CUT_COLOR[k:k + 2], 16) for k in (1, 3, 5)) + (255,)
        cv2.polylines(canvas, [c.reshape(-1, 1, 2).astype(np.int32) for c in contours],
                      True, line, thickness=max(2, pw // 600), lineType=cv2.LINE_AA)
        Image.fromarray(canvas, "RGBA").save(prev)
        files.append({"print": str(png), "cut": str(svg), "preview": str(prev)})

    report = {"page": page, "page_mm": list(PAGES_MM[page]), "dpi": dpi,
              "pages": pages, "stickers": len(made), "art_mm": art_mm,
              "border_mm": border_mm, "gap_mm": gap_mm,
              "page_margin_mm": page_margin_mm, "files": files, "layout": layout}
    (out_dir / f"{name}_layout.json").write_text(json.dumps(report, indent=2),
                                                 encoding="utf-8")
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Many die-cut stickers on one printable page.")
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("images", type=Path, nargs="+")
    ap.add_argument("--name", default="sheet")
    ap.add_argument("--page", choices=sorted(PAGES_MM), default="letter")
    ap.add_argument("--page-margin-mm", type=float, default=10.0)
    ap.add_argument("--gap-mm", type=float, default=3.0)
    ap.add_argument("--art-mm", type=float, default=40.0)
    ap.add_argument("--border-mm", type=float, default=3.0)
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--merge", action="store_true")
    ap.add_argument("--cutout", action="store_true")
    a = ap.parse_args(argv)
    missing = [str(p) for p in a.images if not p.is_file()]
    if missing:
        print("No picture at: " + ", ".join(missing), file=sys.stderr)
        return 2
    report = run(a.images, a.out_dir, a.name, a.page, a.page_margin_mm, a.gap_mm,
                 a.art_mm, a.border_mm, a.dpi, a.merge, a.cutout)
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "layout"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
