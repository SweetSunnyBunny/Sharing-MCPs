"""The upscale door (tools/upscale.py).

The pure parts run in the app's own Python. The real-model tests run the door in a
separate media venv as a subprocess (set MEDIA_PYTHON to its python), and skip if
that venv or the pinned weights are missing.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import upscale  # noqa: E402

MEDIA_PY = Path(os.environ.get("MEDIA_PYTHON", "")) if os.environ.get("MEDIA_PYTHON") else None
HAVE_REAL = MEDIA_PY is not None and MEDIA_PY.is_file() and Path(upscale.MODELS[upscale.DEFAULT_MODEL]["file"]).is_file()


@pytest.mark.parametrize("w,h,tile,overlap", [(100, 70, 32, 8), (64, 64, 64, 0), (5, 900, 128, 24), (1024, 1536, 384, 24), (10, 10, 0, 4)])
def test_tiles_cover_every_pixel_exactly_once(w, h, tile, overlap):
    seen = np.zeros((h, w), dtype=int)
    for t in upscale.plan_tiles(w, h, tile, overlap):
        x0, y0, x1, y1 = t["core"]
        px0, py0, px1, py1 = t["pad"]
        seen[y0:y1, x0:x1] += 1
        assert 0 <= px0 <= x0 < x1 <= px1 <= w
        assert 0 <= py0 <= y0 < y1 <= py1 <= h
        assert x0 - px0 <= overlap and px1 - x1 <= overlap
    assert (seen == 1).all()


def test_tiles_refuse_nonsense():
    with pytest.raises(ValueError):
        upscale.plan_tiles(0, 10, 8, 0)
    with pytest.raises(ValueError):
        upscale.plan_tiles(10, 10, 8, -1)


def test_default_out_names_the_factor(tmp_path):
    assert upscale.default_out(tmp_path / "poster2.png", 2).name == "poster2_x2.png"
    assert upscale.default_out(tmp_path / "a.b.jpg", 4).name == "a.b_x4.png"


def test_never_writes_over_the_original(tmp_path):
    src = tmp_path / "p.png"
    Image.new("RGB", (4, 4)).save(src)
    with pytest.raises(SystemExit):
        upscale.check_paths(src, src, force=True)
    other = tmp_path / "q.png"
    other.write_bytes(b"x")
    with pytest.raises(SystemExit):
        upscale.check_paths(src, other, force=False)
    upscale.check_paths(src, other, force=True)


def test_refuses_a_model_whose_hash_is_wrong(tmp_path, monkeypatch):
    fake = tmp_path / "fake.safetensors"
    fake.write_bytes(b"not the model")
    monkeypatch.setitem(upscale.MODELS, "fake", {**upscale.MODELS[upscale.DEFAULT_MODEL], "file": fake})
    with pytest.raises(SystemExit, match="hash mismatch"):
        upscale.verify_model("fake")
    with pytest.raises(SystemExit, match="unknown model"):
        upscale.verify_model("nope")


def _run_door(*args):
    return subprocess.run([str(MEDIA_PY), "-I", str(ROOT / "tools" / "upscale.py"), *map(str, args)],
                          capture_output=True, text=True, timeout=600)


def _test_picture(path, size=(96, 72), alpha=False):
    rng = np.random.default_rng(7)
    w, h = size
    yy, xx = np.mgrid[0:h, 0:w]
    rgb = np.stack([(xx * 255 // w), (yy * 255 // h), ((xx + yy) % 32) * 8], -1).astype(np.uint8)
    rgb[h // 3:h // 2, w // 4:w // 2] = [240, 200, 60]  # a flat block with hard edges
    rgb = np.clip(rgb.astype(int) + rng.integers(-6, 7, rgb.shape), 0, 255).astype(np.uint8)
    img = Image.fromarray(rgb)
    if alpha:
        a = np.full((h, w), 255, np.uint8)
        a[:, : w // 3] = 0
        img.putalpha(Image.fromarray(a))
    img.save(path)
    return img


@pytest.mark.skipif(not HAVE_REAL, reason="media venv or pinned upscale weights not on this machine")
def test_real_upscale_keeps_alpha_and_writes_a_receipt(tmp_path):
    src = tmp_path / "s.png"
    _test_picture(src, alpha=True)
    r = _run_door(src, "--dpi-width-in", "1", "--tile", "40", "--overlap", "8")
    assert r.returncode == 0, r.stderr
    out = tmp_path / "s_x2.png"
    img = Image.open(out)
    assert img.size == (192, 144) and img.mode == "RGBA"
    a = np.asarray(img.getchannel("A"))
    assert a[:, :50].max() < 40 and a[:, 80:].min() > 215  # transparent third stays transparent
    assert round(img.info["dpi"][0]) == 192
    receipt = json.loads(out.with_suffix(".upscale.json").read_text(encoding="utf-8"))
    assert receipt["factor"] == 2 and receipt["out_size"] == [192, 144]
    assert receipt["model_sha256"] == upscale.MODELS[upscale.DEFAULT_MODEL]["sha256"]
    assert "Kim2091" in receipt["credit"] and "NC" in receipt["license"]


@pytest.mark.skipif(not HAVE_REAL, reason="media venv or pinned upscale weights not on this machine")
def test_real_tiling_matches_one_pass_closely(tmp_path):
    """Tiles see only their own neighbourhood, so they can't be bit-identical to one pass.
    They must be close everywhere, and closest of all away from the tile seams."""
    src = tmp_path / "t.png"
    _test_picture(src, size=(120, 90))
    assert _run_door(src, "--tile", "0", "--out", tmp_path / "whole.png").returncode == 0
    r = _run_door(src, "--tile", "40", "--overlap", "16", "--out", tmp_path / "tiled.png")
    assert r.returncode == 0, r.stderr
    whole = np.asarray(Image.open(tmp_path / "whole.png")).astype(int)
    tiled = np.asarray(Image.open(tmp_path / "tiled.png")).astype(int)
    diff = np.abs(whole - tiled)
    assert diff.mean() < 1.5, diff.mean()
    assert np.percentile(diff, 99.9) < 24, np.percentile(diff, 99.9)
