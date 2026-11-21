"""tools/sticker_sheet.py: many die-cut stickers packed onto true-size pages."""
import importlib.util
import re
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

pytest.importorskip("cv2")

_PATH = Path(__file__).resolve().parent.parent / "tools" / "sticker_sheet.py"
_spec = importlib.util.spec_from_file_location("sticker_sheet", _PATH)
sticker_sheet = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sticker_sheet)


def _disk(path, size=200, colour=(200, 30, 30, 255)):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(img).ellipse((20, 20, size - 20, size - 20), fill=colour)
    img.save(path)
    return path


def test_pack_rows_then_pages_and_never_overlaps():
    sizes = [(40, 30)] * 7
    spots = sticker_sheet.pack(sizes, area_w=100, area_h=70, gap=5)
    # two per row (40+5+40 = 85 <= 100), two rows per page (30+5+30 = 65 <= 70)
    pages = [p for _, p, _, _ in spots]
    assert pages.count(0) == 4 and pages.count(1) == 3
    for page in set(pages):
        boxes = [(x, y, x + 40, y + 30) for _, p, x, y in spots if p == page]
        for a in range(len(boxes)):
            for b in range(a + 1, len(boxes)):
                A, B = boxes[a], boxes[b]
                assert A[2] <= B[0] or B[2] <= A[0] or A[3] <= B[1] or B[3] <= A[1]
        assert all(x2 <= 100 and y2 <= 70 for _, _, x2, y2 in boxes)


def test_pack_refuses_a_sticker_bigger_than_the_page():
    with pytest.raises(ValueError):
        sticker_sheet.pack([(500, 10)], area_w=100, area_h=100, gap=2)


def test_scale_art_sets_the_longest_side_of_the_visible_art():
    img = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
    ImageDraw.Draw(img).rectangle((50, 100, 249, 149), fill=(0, 0, 255, 255))  # 200x50
    out = sticker_sheet.scale_art(img, 400)
    assert out.size == (400, 100)
    assert sticker_sheet.scale_art(img, 0).size == (300, 300)


def test_run_writes_true_size_pages_with_every_cut(tmp_path):
    srcs = [_disk(tmp_path / f"d{i}.png") for i in range(3)]
    report = sticker_sheet.run(srcs, tmp_path / "out", name="pack", page="letter",
                               art_mm=30, border_mm=2, gap_mm=3, dpi=150)
    assert report["pages"] == 1 and report["stickers"] == 3
    files = report["files"][0]
    with Image.open(files["print"]) as im:
        assert im.size == (round(215.9 / 25.4 * 150), round(279.4 / 25.4 * 150))
        assert round(im.info["dpi"][0]) == 150
        assert im.mode == "RGB"
    svg = Path(files["cut"]).read_text(encoding="utf-8")
    assert 'id="CutContour"' in svg and svg.count("<path ") == 3
    assert 'width="215.90mm"' in svg and 'height="279.40mm"' in svg
    # every cut sits inside the page margin
    nums = [float(n) for n in re.findall(r"[ML] ([\d.]+) ([\d.]+)", svg) for n in n]
    margin = sticker_sheet.sticker_cut.mm_to_px(10, 150)
    assert min(nums) >= margin - 1
    assert len(report["layout"]) == 3 and all(e["pieces"] == 1 for e in report["layout"])
    assert (tmp_path / "out" / "pack_layout.json").is_file()


def test_run_spills_onto_a_second_page_instead_of_shrinking(tmp_path):
    # 80 mm art + 3 mm border = 86 mm: A4's 190 x 277 mm area holds 2 across x 3 down.
    srcs = [_disk(tmp_path / f"d{i}.png") for i in range(7)]
    report = sticker_sheet.run(srcs, tmp_path / "out", name="big", page="a4",
                               art_mm=80, border_mm=3, gap_mm=3, dpi=100)
    assert report["pages"] == 2
    assert [e["page"] for e in report["layout"]].count(2) == 1
    widths = {e["w_mm"] for e in report["layout"]}
    assert len(widths) == 1  # every sticker kept the same size


def test_print_page_is_white_where_there_is_no_sticker(tmp_path):
    srcs = [_disk(tmp_path / "d.png")]
    report = sticker_sheet.run(srcs, tmp_path / "out", art_mm=20, dpi=100)
    with Image.open(report["files"][0]["print"]) as im:
        assert im.getpixel((im.width - 5, im.height - 5)) == (255, 255, 255)
        arr = np.asarray(im)
    assert (arr != 255).any()  # the sticker itself is on the page
