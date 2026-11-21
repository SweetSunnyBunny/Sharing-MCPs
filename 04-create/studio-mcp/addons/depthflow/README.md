# Optional add-on: camera moves from a still (DepthFlow)

🏠 Runs on your computer. Optional: the rest of the studio works without it.

With this add-on your companion can turn a still picture (a painting, a key frame of a song) into a
moving camera shot with real parallax: a depth map of the picture is made, and a camera moves
through it, so near things pass faster than far ones. The tools are `shot_from_still` and
`shots_from_beats`; their clips drop straight into `music_video_assemble`.

| Piece | Source | Author | Licence | What it is for here |
| --- | --- | --- | --- | --- |
| DepthFlow 1.0.1 | https://github.com/BrokenSource/DepthFlow (PyPI `depthflow`) | Tremeschin / BrokenSource | AGPL-3.0 | Renders the camera move from a picture and its depth map. Run locally, unmodified, in its own virtual environment, never imported by the studio. |
| Depth Anything V2 **Small** | https://huggingface.co/depth-anything/Depth-Anything-V2-Small-hf | Depth Anything team | Apache-2.0 | Estimates the depth map. Loaded only from a local folder, offline. |
| Depth Anything V2 Base / Large | the same team's `-Base-hf` / `-Large-hf` model cards | Depth Anything team | CC BY-NC 4.0 (non-commercial) | **Not used, and refused.** A video made with them could not be used commercially. |

**About the AGPL:** running DepthFlow on your own computer to render your own videos conveys
nothing and serves nobody over a network, so the AGPL asks nothing of you. Keep it that way: do not
put this behind a web page or service other people can use, and do not publish a modified copy of
DepthFlow without its licence. The clips it renders are your pictures' output, not the program.

Tested only on Windows 11 with an NVIDIA GPU (the depth model uses the GPU through PyTorch; the
renderer itself used the integrated GPU). It should work on Linux and macOS as far as DepthFlow
does, but that was not tried.

## How it is boxed in

DepthFlow and its engine were read before they were run. The studio runs it only like this:

- **Its own virtual environment only.** The studio starts `<that python> -X utf8 -I` with one
  driver script (`studio/workers/depth_shot.py`). Never the `depthflow` or `shaderflow` commands:
  the engine's command executes every `.py` file in its folder.
- **An environment built from nothing:** a short PATH, the operating system's basics, its own temp
  folder and an empty Hugging Face home. No key, token or secret from your environment passes.
- **Offline:** `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, the weights loaded with
  `local_files_only` from the folder you name, and a socket guard that refuses and counts every
  network connect. Each clip's record says how many attempts there were (it should always say 0).
- **Its working folder** (`STUDIO_HOME/addons/depthflow-box`) is checked on every run: no `.env`
  file in it or in any folder above it, no `.py` file in it.
- **Always a picture.** Given no picture, DepthFlow downloads a sample image; the driver always
  passes a local image, and refuses URLs.
- **Never DepthFlow's own depth cache** (it stores Python pickles, which run code when read if
  anyone can write there). The depth map is estimated directly and kept as a plain 16-bit PNG beside
  each clip, reused for the same picture by its SHA-256.
- **No audio or video inputs** (that road evaluates ffprobe's output as code).
- **One clip per process**, with a forced exit (the engine's file-watcher thread would keep Python
  alive forever after a render), below normal priority, at most 3 minutes plus 10 seconds per second
  of shot.
- **One heavy studio job at a time**: never beside a song timing or a render.

## Setup

You need Python 3.11, ffmpeg on PATH, and (strongly recommended) an NVIDIA GPU. Use a folder
**outside** the studio package and outside any folder holding a `.env` file, for example
`C:\Tools\depthflow` (Windows) or `~/tools/depthflow`.

### 1. Make its own virtual environment

```powershell
py -3.11 -m venv C:\Tools\depthflow\venv
C:\Tools\depthflow\venv\Scripts\python.exe -m pip install --upgrade pip
```

Success check: `C:\Tools\depthflow\venv\Scripts\python.exe --version` prints Python 3.11.

### 2. Install PyTorch, then DepthFlow at the tested versions

Install PyTorch first, from the selector at https://pytorch.org/get-started/locally/ (pick your
CUDA version; the tested build was torch 2.11.0 with CUDA 12.8). Then:

```powershell
C:\Tools\depthflow\venv\Scripts\python.exe -m pip install depthflow==1.0.1 shaderflow==0.13.0 turbopipe==2.1.0 dearlog==0.1.1 parsenaut==0.3.0 transformers==5.23.0
```

DepthFlow pins none of its own dependencies, so pinning these is how you get what was tested. Keep a
record of what you installed: `...\python.exe -m pip freeze > C:\Tools\depthflow\FREEZE.txt`.

Success check: `...\python.exe -I -c "import depthflow, shaderflow; print('ok')"` prints `ok`.

### 3. Fetch the Small weights once, at a pinned revision, then stay offline

This is the only step that uses the network. Save this as `C:\Tools\depthflow\fetch_small.py`
(outside the venv's working folder), read it, then run it with the venv's python:

```python
from huggingface_hub import snapshot_download
path = snapshot_download(
    repo_id="depth-anything/Depth-Anything-V2-Small-hf",
    revision="5426e4f0f36572d16453bbda7a8389317b1bef99",   # the revision that was read and tested
    local_dir=r"C:\Tools\depthflow\weights\Depth-Anything-V2-Small-hf",
)
print(path)
```

Success check: that folder holds `config.json` and `model.safetensors` (about 95 MB).

### 4. Point the studio at it

In `STUDIO_HOME/studio.config.json`:

```json
{
  "depthflow_python": "C:/Tools/depthflow/venv/Scripts/python.exe",
  "depthflow_weights": "C:/Tools/depthflow/weights/Depth-Anything-V2-Small-hf"
}
```

(or the environment variables `STUDIO_DEPTHFLOW_PYTHON` and `STUDIO_DEPTHFLOW_WEIGHTS`). The studio
refuses a weights folder that is not Small, by its name and by its config.

Success check: `python server.py --check-config` shows `"depthflow": {"ready": true, ...}`.

### 5. A first shot

Ask your companion for `shot_from_still(picture="<a picture of yours, at least 256 px on its short
side>", seconds=4, move="push_in")`, then `film_render_status(job_id, wait_s=40)` until it is done,
then `film_look(what="<the clip>")`. The clip's `.json` record beside it should say
`"net_attempts": 0`.

## What it costs

Measured warm: about 5-7 seconds to start Python, PyTorch and the depth estimate, then about 1 to
1.5 seconds of compute per second of a 1080p shot (a square shot is quicker). The first run after a
restart is much slower (over a minute), because PyTorch loads from a cold disk. A 10-second shot is
3 to 5 MB, H.264, 30 fps.

## Limits worth knowing

- **strength** 0.5 to 2. Past 2 a push-in only magnifies the picture until it goes soft, and a near
  object against a far wall smears.
- **seconds** at most 30: one still under one slow move for longer stops reading as a shot.
- **Parallax breaks at edges, not at faces:** where a near object stands against a far wall (thin
  leaves against a window, a railing against the sky) the depth map has a cliff, and the camera
  move stretches it into a smear. Many thin cliffs (foliage) smear worse than one big one. There is
  no cheap way to detect this, so the studio does not guess: look at the clip.
- **travel** crops in, so it costs sharpness: the reply says how much the picture is upscaled; it
  warns from 1.6x and refuses past 2.1x. In a vertical frame a landscape picture can only travel
  inside its own middle slice (past it the engine shows a mirrored copy), so vertical travel is
  refused.
- `orbit` and `breathe` loop seamlessly (first and last frame match).
- Nobody has judged these clips at full speed for shimmer: they were checked frame by frame.
