"""Draw the studio's example figure: a little star with three poses, on a see-through background.

It is an original character drawn here in code with Pillow, so a first run of the figure tools
has something to dance before you add cut-outs of your own.

    python make_example_figure.py             # (re)draws examples/figures/star/*.png
    python make_example_figure.py --install   # also copies them into your figure closet
                                              # (figures_dir), never over an existing pose

Poses: happy (a smile), wave (one point raised, mouth open), sleepy (eyes closed, a small "z").
"""

from __future__ import annotations

import argparse
import math
import shutil
import sys
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
OUT = HERE / "figures" / "star"
SIZE = (240, 260)            # final picture, px
SCALE = 4                    # drawn this much bigger, then shrunk, for soft edges

BODY = (255, 200, 72, 255)       # warm yellow
EDGE = (196, 120, 30, 255)       # a darker outline
CHEEK = (255, 140, 120, 200)
INK = (60, 40, 30, 255)


def _star_points(cx, cy, r_out, r_in, lift_point=None, lift=0.0):
    """Five outer points (one up top, two at the sides, two feet at the bottom) and five inner ones."""
    pts = []
    for k in range(10):
        ang = -math.pi / 2 + k * math.pi / 5
        r = r_out if k % 2 == 0 else r_in
        x, y = cx + r * math.cos(ang), cy + r * math.sin(ang)
        if lift_point is not None and k == lift_point:
            x, y = x - lift * 0.2 * r_out, y - lift * 0.9 * r_out    # a point raised like a hand
        pts.append((x, y))
    return pts


def draw(pose: str) -> Image.Image:
    w, h = SIZE[0] * SCALE, SIZE[1] * SCALE
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    cx, cy = w / 2, h * 0.53
    r_out, r_in = w * 0.46, w * 0.23
    pts = _star_points(cx, cy, r_out, r_in, lift_point=2 if pose == "wave" else None, lift=0.32)
    d.polygon(pts, fill=BODY)
    d.line(pts + [pts[0]], fill=EDGE, width=7 * SCALE, joint="curve")
    eye_y = cy - r_in * 0.15
    for ex in (cx - r_in * 0.42, cx + r_in * 0.42):
        if pose == "sleepy":
            d.arc([ex - 12 * SCALE, eye_y - 6 * SCALE, ex + 12 * SCALE, eye_y + 10 * SCALE], 20, 160,
                  fill=INK, width=4 * SCALE)
        else:
            d.ellipse([ex - 8 * SCALE, eye_y - 10 * SCALE, ex + 8 * SCALE, eye_y + 10 * SCALE], fill=INK)
            d.ellipse([ex - 2 * SCALE, eye_y - 7 * SCALE, ex + 3 * SCALE, eye_y - 2 * SCALE],
                      fill=(255, 255, 255, 255))
        d.ellipse([ex - 14 * SCALE, eye_y + 16 * SCALE, ex + 10 * SCALE, eye_y + 28 * SCALE], fill=CHEEK)
    mouth_y = cy + r_in * 0.35
    if pose == "wave":
        d.ellipse([cx - 11 * SCALE, mouth_y - 6 * SCALE, cx + 11 * SCALE, mouth_y + 14 * SCALE], fill=INK)
    elif pose == "sleepy":
        d.line([cx - 8 * SCALE, mouth_y + 4 * SCALE, cx + 8 * SCALE, mouth_y + 4 * SCALE], fill=INK,
               width=4 * SCALE)
        zx, zy = cx + r_in * 1.05, cy - r_out * 0.95
        s = 14 * SCALE
        d.line([zx, zy, zx + s, zy, zx, zy + s, zx + s, zy + s], fill=(230, 230, 255, 255), width=4 * SCALE)
    else:
        d.arc([cx - 18 * SCALE, mouth_y - 14 * SCALE, cx + 18 * SCALE, mouth_y + 12 * SCALE], 20, 160,
              fill=INK, width=5 * SCALE)
    return im.resize(SIZE, Image.LANCZOS)


POSES = ("happy", "wave", "sleepy")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--install", action="store_true",
                        help="also copy the poses into your figure closet (never over an existing pose)")
    args = parser.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    for pose in POSES:
        path = OUT / f"{pose}.png"
        draw(pose).save(path, "PNG", optimize=True)
        print(f"drew {path.name} ({path.stat().st_size // 1024} KB)")
    if args.install:
        sys.path.insert(0, str(HERE.parent))
        from studio import config
        closet = config.load().figures_dir / "star"
        closet.mkdir(parents=True, exist_ok=True)
        for pose in POSES:
            dest = closet / f"{pose}.png"
            if dest.exists():
                print(f"kept your {dest} (never overwritten)")
                continue
            shutil.copy2(OUT / f"{pose}.png", dest)
            print(f"installed {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
