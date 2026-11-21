"""tools/sticker_cut.py: the die-cut border follows the outside, fills holes, drops specks."""
import importlib.util
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

pytest.importorskip("cv2")

_PATH = Path(__file__).resolve().parent.parent / "tools" / "sticker_cut.py"
_spec = importlib.util.spec_from_file_location("sticker_cut", _PATH)
sticker_cut = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sticker_cut)

BORDER, MARGIN = 12, 6
PAD = BORDER + MARGIN


def _ring_with_speck():
    """A red disk with a transparent hole in the middle, plus a 2px stray speck."""
    img = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((60, 60, 140, 140), fill=(200, 30, 30, 255))
    d.ellipse((90, 90, 110, 110), fill=(0, 0, 0, 0))
    d.rectangle((5, 5, 6, 6), fill=(200, 30, 30, 255))
    return img


def _make(img=None, **kw):
    return sticker_cut.make_sticker(img or _ring_with_speck(), BORDER, MARGIN, **kw)


def test_canvas_grows_by_border_and_margin():
    made = _make()
    assert made["sticker"].size == (200 + 2 * PAD, 200 + 2 * PAD)
    assert made["pad"] == PAD


def test_speck_dropped_and_one_piece():
    made = _make()
    assert made["pieces"] == 1
    a = np.asarray(made["sticker"].getchannel("A"))
    assert a[5 + PAD, 5 + PAD] == 0  # where the speck was: nothing to cut


def test_hole_is_filled_white_and_art_is_untouched():
    made = _make()
    px = made["sticker"].getpixel((100 + PAD, 100 + PAD))  # centre of the hole
    assert px == (255, 255, 255, 255)
    assert made["sticker"].getpixel((75 + PAD, 100 + PAD)) == (200, 30, 30, 255)


def test_border_is_white_inside_and_clear_outside():
    made = _make()
    y = 100 + PAD
    just_out = 140 + PAD + BORDER // 2   # inside the white border
    beyond = 140 + PAD + BORDER + 4      # past the border
    assert made["sticker"].getpixel((just_out, y)) == (255, 255, 255, 255)
    assert made["sticker"].getpixel((beyond, y))[3] == 0


def test_two_islands_cut_apart_unless_merged():
    img = Image.new("RGBA", (300, 120), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((10, 20, 90, 100), fill=(30, 90, 200, 255))
    d.ellipse((210, 20, 290, 100), fill=(30, 90, 200, 255))
    assert sticker_cut.make_sticker(img, BORDER, MARGIN)["pieces"] == 2
    merged = sticker_cut.make_sticker(img, BORDER, MARGIN, merge=True)
    assert merged["pieces"] == 1
    a = np.asarray(merged["sticker"].getchannel("A"))
    assert a[60 + PAD, 150 + PAD] == 255  # the gap between them is now sticker


def test_empty_picture_refused():
    with pytest.raises(ValueError):
        sticker_cut.make_sticker(Image.new("RGBA", (50, 50), (0, 0, 0, 0)), BORDER, MARGIN)


def test_opaque_picture_asks_for_cutout():
    assert sticker_cut.needs_cutout(Image.new("RGB", (10, 10), "white"))
    assert not sticker_cut.needs_cutout(_ring_with_speck())


def test_run_writes_three_files_at_true_size(tmp_path):
    src = tmp_path / "ring.png"
    _ring_with_speck().save(src)
    report = sticker_cut.run(src, tmp_path / "out", "ring", border_mm=1.0, margin_mm=0.5,
                             dpi=300, force_cutout=False, merge=False, alpha_threshold=16)
    for path in report["files"].values():
        assert Path(path).is_file()
    svg = Path(report["files"]["cut"]).read_text(encoding="utf-8")
    assert 'id="CutContour"' in svg and svg.count("<path ") == 1
    w_px = report["size_px"][0]
    assert f'width="{w_px / 300 * 25.4:.2f}mm"' in svg
    with Image.open(report["files"]["sticker"]) as im:
        assert round(im.info["dpi"][0]) == 300
    assert report["cutout"] is False and report["pieces"] == 1
