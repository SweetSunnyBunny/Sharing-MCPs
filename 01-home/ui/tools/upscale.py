"""Upscale one picture 2x (or 4x with --passes 2) so it is large enough to print.

Writes the new picture and a small JSON record beside it. Runs in the media venv
(tools/requirements-media.txt includes spandrel):

    <media venv>/Scripts/python.exe -I tools/upscale.py IN.png [--out OUT.png]
        [--passes 1|2] [--tile 384] [--overlap 24] [--dpi-width-in 5.5] [--force]

A generated picture is often about 1024 px wide, under 200 dpi on a 5.5 in page.
print_book.py's preflight warns about that; upscaling fixes it.

The model: 2x-AnimeSharpV4 Fast RCAN PU, by Kim2091 (openmodeldb.info/models/
2x-AnimeSharpV4-Fast-RCAN-PU). License CC-BY-NC-SA-4.0: fine for personal,
non-commercial things, NOT for anything sold. Credit Kim2091 where a credit line fits.
It is a safetensors file, so loading it cannot run code. The model page lists no
checksum, so the SHA-256 below was taken from the downloaded file; any other file is refused.

What it does to a picture: RGB goes through the model in overlapping tiles (each tile
is upscaled with `overlap` px of context, then only its own core is kept, so there are
no seams and memory stays small). An alpha channel is resized with Lanczos, never
through the model. It does not sharpen text or invent detail you can trust: always
LOOK at the result at full size before it goes on paper.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import os

MODEL_DIR = (Path(os.environ["ANAM_MEDIA_TOOLS_DIR"]) if os.environ.get("ANAM_MEDIA_TOOLS_DIR") else Path.home() / "anam-tools") / "models" / "upscale"
MODELS = {
    "animesharp-v4-fast": {
        "file": MODEL_DIR / "2x-AnimeSharpV4_Fast_RCAN_PU.safetensors",
        "sha256": "b641c9eb10b43f26538177aa8f0fef8b9fc2a153afd1431d0a062a84c49ce6d0",
        "scale": 2,
        "license": "CC-BY-NC-SA-4.0 (non-commercial: never for anything sold)",
        "credit": "2x-AnimeSharpV4 Fast RCAN PU by Kim2091",
        "source": "https://github.com/Kim2091/Kim2091-Models/releases/download/2x-AnimeSharpV4/2x-AnimeSharpV4_Fast_RCAN_PU.safetensors",
    },
}
DEFAULT_MODEL = "animesharp-v4-fast"


def plan_tiles(width: int, height: int, tile: int, overlap: int) -> list[dict]:
    """Split the picture into core boxes that cover every pixel exactly once.

    Each entry has `core` (x0, y0, x1, y1) and `pad`, the core grown by `overlap`
    and clipped to the picture. tile <= 0 means one tile, the whole picture.
    """
    if width <= 0 or height <= 0:
        raise ValueError("picture has no pixels")
    if overlap < 0:
        raise ValueError("overlap can't be negative")
    if tile <= 0:
        tile = max(width, height)
    out = []
    for y0 in range(0, height, tile):
        for x0 in range(0, width, tile):
            x1, y1 = min(x0 + tile, width), min(y0 + tile, height)
            pad = (max(0, x0 - overlap), max(0, y0 - overlap),
                   min(width, x1 + overlap), min(height, y1 + overlap))
            out.append({"core": (x0, y0, x1, y1), "pad": pad})
    return out


def default_out(src: Path, factor: int) -> Path:
    return src.with_name(f"{src.stem}_x{factor}.png")


def check_paths(src: Path, out: Path, force: bool) -> None:
    if not src.is_file():
        raise SystemExit(f"no such picture: {src}")
    if out.resolve() == src.resolve():
        raise SystemExit("refusing to write over the original; pick another --out")
    if out.exists() and not force:
        raise SystemExit(f"{out} already exists; pass --force to replace it")


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def verify_model(name: str) -> dict:
    if name not in MODELS:
        raise SystemExit(f"unknown model {name!r}; known: {', '.join(MODELS)}")
    spec = MODELS[name]
    path = Path(spec["file"])
    if not path.is_file():
        raise SystemExit(f"model file missing: {path}\nget it from {spec['source']}")
    got = sha256_of(path)
    if got != spec["sha256"]:
        raise SystemExit(f"model hash mismatch for {path}: {got} (expected {spec['sha256']}); not loading it")
    return spec


def _yield_to_the_house() -> None:
    # As in lyric_pipeline_probe: run at low priority so a long CPU job does not slow the app.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from lyric_pipeline_probe import yield_to_the_house
        yield_to_the_house()
    except Exception:
        pass


def upscale_rgb(model, rgb, tile: int, overlap: int):
    """rgb: HxWx3 uint8 numpy array. Returns the upscaled uint8 array."""
    import numpy as np
    import torch

    scale = model.scale
    h, w = rgb.shape[:2]
    out = np.zeros((h * scale, w * scale, 3), dtype=np.uint8)
    with torch.inference_mode():
        for t in plan_tiles(w, h, tile, overlap):
            px0, py0, px1, py1 = t["pad"]
            cx0, cy0, cx1, cy1 = t["core"]
            piece = torch.from_numpy(rgb[py0:py1, px0:px1].astype(np.float32) / 255.0)
            piece = piece.permute(2, 0, 1).unsqueeze(0)
            up = model(piece).clamp_(0, 1)[0].permute(1, 2, 0).numpy()
            ox, oy = (cx0 - px0) * scale, (cy0 - py0) * scale
            core = up[oy:oy + (cy1 - cy0) * scale, ox:ox + (cx1 - cx0) * scale]
            out[cy0 * scale:cy1 * scale, cx0 * scale:cx1 * scale] = np.rint(core * 255).astype(np.uint8)
    return out


def run(src: Path, out: Path, model_name: str = DEFAULT_MODEL, passes: int = 1, tile: int = 384,
        overlap: int = 24, dpi_width_in: float | None = None, force: bool = False,
        threads: int | None = None) -> dict:
    if passes not in (1, 2):
        raise SystemExit("--passes is 1 (2x) or 2 (4x)")
    spec = verify_model(model_name)
    factor = spec["scale"] ** passes
    check_paths(src, out, force)

    import numpy as np
    import spandrel
    import torch
    from PIL import Image

    _yield_to_the_house()
    if threads:
        torch.set_num_threads(threads)
    model = spandrel.ModelLoader().load_from_file(str(spec["file"]))
    model.eval()

    started = time.monotonic()
    img = Image.open(src)
    alpha = img.getchannel("A") if img.mode in ("RGBA", "LA", "PA") else None
    rgb = np.asarray(img.convert("RGB"))
    for _ in range(passes):
        rgb = upscale_rgb(model, rgb, tile, overlap)
    result = Image.fromarray(rgb)
    if alpha is not None:
        result.putalpha(alpha.resize(result.size, Image.LANCZOS))
    save_kw = {}
    if dpi_width_in:
        dpi = result.width / dpi_width_in
        save_kw["dpi"] = (dpi, dpi)
    out.parent.mkdir(parents=True, exist_ok=True)
    result.save(out, **save_kw)
    seconds = round(time.monotonic() - started, 1)

    receipt = {
        "made_by": "tools/upscale.py",
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "src": str(src),
        "src_size": list(img.size),
        "src_sha256": sha256_of(src),
        "out": str(out),
        "out_size": list(result.size),
        "out_sha256": sha256_of(out),
        "factor": factor,
        "passes": passes,
        "tile": tile,
        "overlap": overlap,
        "alpha": "lanczos" if alpha is not None else None,
        "model": model_name,
        "model_sha256": spec["sha256"],
        "license": spec["license"],
        "credit": spec["credit"],
        "seconds": seconds,
        "threads": torch.get_num_threads(),
    }
    if dpi_width_in:
        receipt["dpi_at_width_in"] = {"width_in": dpi_width_in, "dpi": round(result.width / dpi_width_in)}
    out.with_suffix(".upscale.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    return receipt


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Upscale one picture for print (2x, or 4x with --passes 2).")
    p.add_argument("src", type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument("--model", default=DEFAULT_MODEL, choices=sorted(MODELS))
    p.add_argument("--passes", type=int, default=1)
    p.add_argument("--tile", type=int, default=384, help="core tile size in px; 0 = whole picture at once")
    p.add_argument("--overlap", type=int, default=24)
    p.add_argument("--dpi-width-in", type=float, help="tag the output's dpi as if printed this many inches wide")
    p.add_argument("--threads", type=int)
    p.add_argument("--force", action="store_true")
    a = p.parse_args(argv)
    factor = MODELS[a.model]["scale"] ** a.passes if a.passes in (1, 2) else 0
    out = a.out or default_out(a.src, factor)
    receipt = run(a.src, out, a.model, a.passes, a.tile, a.overlap, a.dpi_width_in, a.force, a.threads)
    print(f"{receipt['src_size'][0]}x{receipt['src_size'][1]} -> {receipt['out_size'][0]}x{receipt['out_size'][1]}"
          f" in {receipt['seconds']} s -> {receipt['out']}")
    if "dpi_at_width_in" in receipt:
        d = receipt["dpi_at_width_in"]
        print(f"{d['dpi']} dpi at {d['width_in']} in wide")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
