"""One DepthFlow camera shot from one still. Runs ONLY inside the depthflow venv, started by
services/studio_depth.py (never by hand, never from a companion's shell).

usage (what studio_depth does):
    <depthflow venv>\\Scripts\\python.exe -X utf8 -I tools\\depth_shot.py <spec.json>
    cwd = <depthflow venv>\\_cache, environment scrubbed by studio_depth.depth_env()

The spec (written by studio_depth, read here, nothing else):
    image        the still (a local file path; never a URL)
    depth_png    where this clip's depth map goes (a 16-bit PNG, the full picture)
    depth_from   an earlier depth PNG of the SAME picture to reuse, or ""
    weights      the local Depth Anything V2 Small snapshot folder (pinned by path)
    out          the clip (.mp4); refused if it already exists
    move, strength, seconds, width, height, crop [x, y, w, h], fps, ssaa, base_zoom, quality
Prints one line "RESULT {json}" and leaves with os._exit (see 2 below).

The network guard, the depth estimate that avoids DepthFlow's pickle cache, the camera
moves and their tuning, and the hard exit all have reasons:
  1. NETGUARD: with HF_HUB_OFFLINE=1 nothing should reach the network; this also refuses and
     counts any Python socket connect, so a run can prove it made none.
  2. os._exit: shaderflow starts a non-daemon watchdog thread at import, so Python never exits
     by itself after a render; the process would wait indefinitely.
  3. ONE CLIP PER PROCESS: shaderflow 0.13 cannot render a scene twice in one process.
  4. OUR OWN DEPTH CACHE: DepthFlow's own depth cache is diskcache, which stores pickles
     (CVE-2025-69872). We call the estimator ourselves and keep the depth as a plain PNG.
  5. SMALL ONLY: Depth Anything V2 Small is Apache-2.0; Base and Large are CC BY-NC 4.0. There is
     no way to ask for another size, and the weights are loaded from the pinned local snapshot.
  6. ALWAYS A PICTURE: DepthScene.input(None) downloads a sample wallpaper; an image array is
     always passed, and a URL string is refused.
  7. No audio or video ever goes in (shaderflow eval()s ffprobe output on that road), and the
     `shaderflow` CLI is never used (it executes every .py in its folder).
DepthFlow by Tremeschin (AGPL-3.0), run locally and unmodified.
"""
import json
import math
import os
import socket
import sys
import time

# ---- 1. netguard: installed before anything else is imported ------------------------------
NET_ATTEMPTS = []
if os.environ.get("DEPTHFLOW_NETGUARD") == "1":
    def _guard(self, address, *a, **k):
        NET_ATTEMPTS.append(repr(address))
        print(f"[netguard] BLOCKED connect to {address!r}", flush=True)
        raise OSError("network blocked by netguard")

    def _guard_cc(address, *a, **k):
        NET_ATTEMPTS.append(repr(address))
        print(f"[netguard] BLOCKED create_connection to {address!r}", flush=True)
        raise OSError("network blocked by netguard")

    socket.socket.connect = _guard
    socket.socket.connect_ex = _guard
    socket.create_connection = _guard_cc

MOVES = ("push_in", "pull_back", "slide_left", "slide_right", "rise", "sink", "orbit", "breathe", "travel")
WATCHED = ("soundcard", "fluidsynth", "pooch", "requests", "dotenv", "shaderflow.audio.module",
           "shaderflow.piano.module")


def smooth(t):
    t = min(max(t, 0.0), 1.0)
    return t * t * (3 - 2 * t)


def smoother(t):
    """A camera operator's ease for travel: slower to start and to settle than smooth()."""
    t = min(max(t, 0.0), 1.0)
    return t * t * t * (t * (6 * t - 15) + 10)


def lerp(a, b, e):
    return a + (b - a) * e


def load_depth_png(path):
    import numpy as np
    from PIL import Image
    with Image.open(path) as im:
        arr = np.asarray(im).astype(np.float32)
    top = 65535.0 if arr.max() > 255 else 255.0
    return np.clip(arr / top, 0.0, 1.0)


def estimate_depth(image, weights):
    """Depth Anything V2 Small, run directly so DepthFlow's pickle cache is never used.
    The model is loaded from the pinned local snapshot, never by its hub name."""
    import numpy as np
    import torch
    from transformers import AutoImageProcessor, AutoModelForDepthEstimation
    from depthflow.estimators import DepthEstimator
    from depthflow.estimators.anything import DepthAnythingV2
    est = DepthAnythingV2(model=DepthAnythingV2.Model.Small)
    model = AutoModelForDepthEstimation.from_pretrained(weights, local_files_only=True)
    est._pipelines[est.model] = model
    est._processor[est.model] = AutoImageProcessor.from_pretrained(weights, local_files_only=True)
    model.to(torch.accelerator.current_accelerator() or "cpu")
    raw = est._estimate(image)
    depth = DepthEstimator.normalize(raw, dtype=np.float32, min=0.0, max=1.0)
    depth = est._post(depth)
    return DepthEstimator.normalize(depth, dtype=np.float32, min=0.0, max=1.0)


def crop_depth(depth, crop, size):
    """The depth map is at the model's resolution: cut the same part of it as of the picture."""
    W, H = size
    x, y, w, h = crop
    dh, dw = depth.shape[:2]
    x0, x1 = round(x * dw / W), round((x + w) * dw / W)
    y0, y1 = round(y * dh / H), round((y + h) * dh / H)
    return depth[y0:max(y1, y0 + 1), x0:max(x1, x0 + 1)].copy()


def render(spec, image, depth):
    from attrs import define
    from depthflow.scene import DepthScene

    @define
    class Shot(DepthScene):
        move: str = "push_in"
        s: float = 1.0
        base_zoom: float = 0.95
        travel: dict = None

        def update(self):
            # Each move's strength is tuned so it reads clearly on screen. rise and sink are
            # the vertical versions of the slides.
            st = self.state
            e = smooth(self.tau if self.tau > 0 or self.frame == 0 else 1.0)
            st.height = 0.20
            st.steady = 0.30
            st.isometric = 0.60
            st.zoom = self.base_zoom
            if self.move == "push_in":
                st.height = 0.10 + 0.15 * self.s * e
                st.zoom = 1.0 - 0.10 * self.s * e
            elif self.move == "pull_back":
                st.height = 0.10 + 0.15 * self.s * (1 - e)
                st.zoom = 1.0 - 0.10 * self.s * (1 - e)
            elif self.move == "slide_right":
                st.offset = (0.5 * self.s * (2 * e - 1), 0.0)
            elif self.move == "slide_left":
                st.offset = (-0.5 * self.s * (2 * e - 1), 0.0)
            elif self.move == "rise":
                st.offset = (0.0, 0.5 * self.s * (2 * e - 1))
            elif self.move == "sink":
                st.offset = (0.0, -0.5 * self.s * (2 * e - 1))
            elif self.move == "orbit":       # seamless loop: one full circle over the clip
                r = 0.35 * self.s
                st.offset = (r * math.cos(self.cycle), 0.6 * r * math.sin(self.cycle))
            elif self.move == "breathe":     # seamless loop: in and back out
                k = (1 - math.cos(self.cycle)) / 2
                st.height = 0.10 + 0.12 * self.s * k
                st.zoom = 1.0 - 0.06 * self.s * k
            elif self.move == "travel":      # framed on one place, eased across to another
                tr = self.travel
                e = smoother(self.tau if self.tau > 0 or self.frame == 0 else 1.0)
                st.zoom = tr["zoom"]
                st.height = tr.get("height", 0.20)
                st.isometric = tr.get("isometric", st.isometric)
                st.steady = tr.get("steady", st.steady)
                (c0, c1), (o0, o1) = tr["center"], tr["offset"]
                st.center = (lerp(c0[0], c1[0], e), lerp(c0[1], c1[1], e))
                st.offset = (lerp(o0[0], o1[0], e), lerp(o0[1], o1[1], e))
            else:
                raise SystemExit("unknown move " + self.move)

    scene = Shot(backend="headless")
    scene.ffmpeg.h264(preset="medium", crf=18)
    scene.move = spec["move"]
    scene.s = float(spec["strength"])
    scene.base_zoom = float(spec.get("base_zoom", 0.95))
    scene.travel = spec.get("travel")
    if scene.move == "travel" and not scene.travel:
        raise SystemExit("travel needs its center, offset and zoom in the spec")
    scene.input(image=image, depth=depth)          # 6: arrays, never None, never a URL
    scene.main(output=spec["out"], width=int(spec["width"]), height=int(spec["height"]),
               fps=float(spec.get("fps", 30)), time=float(spec["seconds"]), ssaa=float(spec.get("ssaa", 1.5)),
               quality=float(spec.get("quality", 50)), turbo=True)


def main(spec_path):
    import numpy as np
    from PIL import Image
    spec = json.load(open(spec_path, encoding="utf-8"))
    src = str(spec["image"])
    if "://" in src or not os.path.isfile(src):
        raise SystemExit(f"not a local picture: {src}")
    if spec["move"] not in MOVES:
        raise SystemExit(f"unknown move {spec['move']}")
    if os.path.exists(spec["out"]):
        raise SystemExit(f"{spec['out']} already exists; never overwritten")
    with Image.open(src) as im:
        picture = np.asarray(im.convert("RGB"))
    H, W = picture.shape[:2]
    t0 = time.perf_counter()
    if spec.get("depth_from") and os.path.isfile(spec["depth_from"]):
        depth = load_depth_png(spec["depth_from"])
        depth_source = "reused " + os.path.basename(spec["depth_from"])
    else:
        depth = estimate_depth(picture, spec["weights"])
        depth_source = "estimated (Depth Anything V2 Small)"
    depth_s = time.perf_counter() - t0
    if not os.path.exists(spec["depth_png"]):
        Image.fromarray((np.clip(depth, 0, 1) * 65535).astype(np.uint16)).save(spec["depth_png"])
    x, y, w, h = [int(v) for v in spec["crop"]]
    image = np.ascontiguousarray(picture[y:y + h, x:x + w])
    cut = crop_depth(depth, (x, y, w, h), (W, H))
    t1 = time.perf_counter()
    render(spec, image, cut)
    render_s = time.perf_counter() - t1
    print("RESULT " + json.dumps({
        "out": spec["out"], "depth_png": spec["depth_png"], "depth": depth_source,
        "depth_s": round(depth_s, 2), "render_s": round(render_s, 2),
        "picture": [W, H], "crop": [x, y, w, h], "depth_shape": list(depth.shape),
        "net_attempts": len(NET_ATTEMPTS), "netguard": os.environ.get("DEPTHFLOW_NETGUARD") == "1",
        "hf_offline": os.environ.get("HF_HUB_OFFLINE") == "1",
        "imported": sorted(m for m in WATCHED if m in sys.modules)}), flush=True)


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except BaseException:
        import traceback
        traceback.print_exc()
        print("RESULT " + json.dumps({"error": True, "net_attempts": len(NET_ATTEMPTS)}), flush=True)
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(1)
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)     # 2: the watchdog thread would keep the process alive forever
