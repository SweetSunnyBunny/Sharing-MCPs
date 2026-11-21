#!/usr/bin/env python
"""
sticker_cut.py: make one die-cut sticker (white border plus cut line) from a picture.
The picture's outline is grown by a few millimetres and traced as a CutContour
path, for a cutting plotter or for cutting by hand.

Steps:
  1. Gets the subject's outline: the picture's own transparency, or a cutout
     through rembg (isnet-anime) with --cutout, or automatically when the
     picture has no transparency at all.
  2. Drops stray specks (they'd become tiny extra cuts), grows the outline by
     the border width, rounds it, and fills any holes, because a die cut only
     follows the OUTSIDE edge.
  3. Writes three files:
       <name>_sticker.png  art on a white die-cut border, transparent outside,
                           tagged with the print DPI. This is the file you print.
       <name>_cut.svg      the cut line as a path at true size (mm), stroked in
                           magenta and named "CutContour". SVG can't carry a real
                           spot colour, so in the print shop's tool (or Inkscape)
                           you still assign the CutContour spot to that path.
       <name>_preview.png  the sticker on a dark plum ground with the cut line
                           drawn, so you can SEE the border before printing.

Usage (with the app's Python, from the app folder):
    python tools/sticker_cut.py <image> <out_dir> [--name NAME] [--border-mm 3]
        [--margin-mm 2] [--dpi 300] [--cutout] [--merge] [--alpha-threshold 16]

    --merge     several separate pieces become ONE sticker (joined by their
                hull) instead of being cut apart.
    --cutout    force a rembg cutout even if the picture has transparency.

The source picture is never changed. Needs Pillow, OpenCV and numpy, plus rembg
when a cutout is needed (imported only then).
Tests: tests/test_sticker_cut.py.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

MM_PER_INCH = 25.4
CUT_COLOR = "#EC008C"          # the conventional magenta for a cut line
PREVIEW_BG = (43, 36, 51, 255)  # dark plum, so a white border shows


def mm_to_px(mm: float, dpi: int) -> int:
    return max(0, int(round(mm / MM_PER_INCH * dpi)))


def needs_cutout(img: Image.Image) -> bool:
    """True when the picture has no usable transparency (every pixel opaque)."""
    if img.mode != "RGBA":
        return True
    alpha = np.asarray(img.getchannel("A"))
    return bool(alpha.min() >= 250)


def cutout(img: Image.Image) -> Image.Image:
    """Background removal through rembg's anime-tuned model."""
    from rembg import new_session, remove  # heavy; only when asked
    return remove(img.convert("RGBA"), session=new_session("isnet-anime"))


def _drop_specks(mask: np.ndarray) -> np.ndarray:
    """Remove islands far smaller than the subject; they would become extra cuts."""
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if count <= 2:
        return mask
    areas = stats[1:, cv2.CC_STAT_AREA]
    keep_at = max(64, int(areas.max() * 0.01))
    out = np.zeros_like(mask)
    for i, area in enumerate(areas, start=1):
        if area >= keep_at:
            out[labels == i] = 255
    return out


def make_sticker(img: Image.Image, border_px: int, margin_px: int,
                 alpha_threshold: int = 16, merge: bool = False) -> dict:
    """Build the die-cut sticker from an RGBA picture whose alpha is the subject.

    Returns {"sticker": RGBA Image, "shape": uint8 mask (255 = sticker),
             "contours": [Nx2 int arrays], "pieces": int, "pad": int}.
    """
    art = img.convert("RGBA")
    alpha = np.asarray(art.getchannel("A"))
    mask = np.where(alpha > alpha_threshold, 255, 0).astype(np.uint8)
    if not mask.any():
        raise ValueError("The picture has no visible subject (alpha is empty).")
    mask = _drop_specks(mask)

    pad = border_px + margin_px
    mask = cv2.copyMakeBorder(mask, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=0)

    if border_px > 0:
        k = 2 * border_px + 1
        grown = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
        # Round the corners the dilation leaves where the art had sharp notches.
        sigma = max(1.0, border_px / 3.0)
        grown = cv2.GaussianBlur(grown, (0, 0), sigma)
        grown = np.where(grown >= 128, 255, 0).astype(np.uint8)
        grown = np.maximum(grown, mask)  # never cut into the art itself
    else:
        grown = mask

    contours, _ = cv2.findContours(grown, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if merge and len(contours) > 1:
        hull = cv2.convexHull(np.vstack(contours))
        contours = [hull]
    shape = np.zeros_like(grown)
    cv2.drawContours(shape, contours, -1, 255, thickness=cv2.FILLED)  # fills holes

    h, w = shape.shape
    backing = np.zeros((h, w, 4), dtype=np.uint8)
    backing[shape == 255] = (255, 255, 255, 255)
    sticker = Image.fromarray(backing, "RGBA")
    placed = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    placed.paste(art, (pad, pad))
    sticker = Image.alpha_composite(sticker, placed)
    # Nothing survives outside the cut line (a dropped speck would otherwise
    # still be pasted there as stray pixels on the print file).
    clipped = np.array(sticker)
    clipped[shape == 0] = (0, 0, 0, 0)
    sticker = Image.fromarray(clipped, "RGBA")

    flat = [c.reshape(-1, 2) for c in contours]
    return {"sticker": sticker, "shape": shape, "contours": flat,
            "pieces": len(flat), "pad": pad}


def cut_svg(contours, width_px: int, height_px: int, dpi: int) -> str:
    """The cut line at true size. viewBox is in pixels; width/height in mm."""
    w_mm = width_px / dpi * MM_PER_INCH
    h_mm = height_px / dpi * MM_PER_INCH
    stroke_px = 0.25 / MM_PER_INCH * dpi
    paths = []
    for c in contours:
        simple = cv2.approxPolyDP(c.reshape(-1, 1, 2).astype(np.int32), 0.6, True).reshape(-1, 2)
        if len(simple) < 3:
            continue
        pts = " L ".join(f"{x} {y}" for x, y in simple)
        paths.append(f'    <path d="M {pts} Z"/>')
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w_mm:.2f}mm" height="{h_mm:.2f}mm" '
        f'viewBox="0 0 {width_px} {height_px}">\n'
        f'  <g id="CutContour" fill="none" stroke="{CUT_COLOR}" stroke-width="{stroke_px:.2f}">\n'
        + "\n".join(paths) + "\n  </g>\n</svg>\n"
    )


def preview(sticker: Image.Image, contours) -> Image.Image:
    ground = Image.new("RGBA", sticker.size, PREVIEW_BG)
    shown = Image.alpha_composite(ground, sticker)
    canvas = np.array(shown)
    line = tuple(int(CUT_COLOR[i:i + 2], 16) for i in (1, 3, 5)) + (255,)
    thick = max(2, sticker.size[0] // 400)
    cv2.polylines(canvas, [c.reshape(-1, 1, 2).astype(np.int32) for c in contours],
                  True, line, thickness=thick, lineType=cv2.LINE_AA)
    return Image.fromarray(canvas, "RGBA")


def run(src: Path, out_dir: Path, name: str, border_mm: float, margin_mm: float,
        dpi: int, force_cutout: bool, merge: bool, alpha_threshold: int) -> dict:
    img = Image.open(src)
    img.load()
    used_cutout = force_cutout or needs_cutout(img)
    art = cutout(img) if used_cutout else img.convert("RGBA")

    made = make_sticker(art, mm_to_px(border_mm, dpi), mm_to_px(margin_mm, dpi),
                        alpha_threshold=alpha_threshold, merge=merge)
    out_dir.mkdir(parents=True, exist_ok=True)
    w, h = made["sticker"].size
    files = {
        "sticker": out_dir / f"{name}_sticker.png",
        "cut": out_dir / f"{name}_cut.svg",
        "preview": out_dir / f"{name}_preview.png",
    }
    made["sticker"].save(files["sticker"], dpi=(dpi, dpi))
    files["cut"].write_text(cut_svg(made["contours"], w, h, dpi), encoding="utf-8")
    preview(made["sticker"], made["contours"]).save(files["preview"])
    return {
        "source": str(src),
        "cutout": used_cutout,
        "pieces": made["pieces"],
        "size_px": [w, h],
        "size_mm": [round(w / dpi * MM_PER_INCH, 1), round(h / dpi * MM_PER_INCH, 1)],
        "size_in": [round(w / dpi, 2), round(h / dpi, 2)],
        "border_mm": border_mm,
        "dpi": dpi,
        "files": {k: str(v) for k, v in files.items()},
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Die-cut sticker + cut line from one picture.")
    ap.add_argument("image", type=Path)
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--name", default="")
    ap.add_argument("--border-mm", type=float, default=3.0)
    ap.add_argument("--margin-mm", type=float, default=2.0)
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--cutout", action="store_true")
    ap.add_argument("--merge", action="store_true")
    ap.add_argument("--alpha-threshold", type=int, default=16)
    a = ap.parse_args(argv)
    if not a.image.is_file():
        print(f"No picture at {a.image}", file=sys.stderr)
        return 2
    report = run(a.image, a.out_dir, a.name or a.image.stem, a.border_mm, a.margin_mm,
                 a.dpi, a.cutout, a.merge, a.alpha_threshold)
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(report, indent=2))
    if report["pieces"] > 1:
        print(f"Note: {report['pieces']} separate pieces will cut as separate stickers. "
              "Use --merge for one sticker.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
