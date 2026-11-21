"""Optional add-on: a still becomes a moving camera shot with real parallax (DepthFlow).

Two tools:
  shot_from_still   one still (any picture the studio may read, or the key frame of beat N of a
                    song's beat map) becomes a clip: the camera pushes in, pulls back, slides,
                    rises, sinks, orbits, breathes or travels, with real depth from a depth map.
  shots_from_beats  the same for EVERY beat of a beat map that has exactly one key frame, as one
                    job, with a gentle, never-random rotation of moves (or the ones asked for).
Both start one heavy studio job (kind "still_shot"). The reply gives the clip's path, its depth
map, a look hint and a ready ``shot`` item ({clip, start, end}) for music_video_assemble.

This add-on is OFF until you set it up (addons/depthflow/README.md). Without it every tool here
refuses plainly and nothing else in the studio changes. Nothing is ever installed or downloaded
from here.

How it is boxed in, and why (DepthFlow and its engine were read before they were run):
  * DepthFlow runs ONLY in its own virtual environment (``depthflow_python`` in the settings),
    with ``-X utf8 -I``. The studio never imports it.
  * ``depth_env()`` builds its environment from nothing: a short PATH, the operating system's
    basics, its own temp folder and Hugging Face cache, telemetry off, offline
    (HF_HUB_OFFLINE / TRANSFORMERS_OFFLINE), and a socket guard in the driver that refuses and
    counts every network connect. No key, token or secret from your environment passes.
  * Its working folder is checked on every run: no ``.env`` in it or in any folder above it, and
    no ``.py`` file in it.
  * Depth Anything V2 SMALL only, loaded from its local snapshot folder (``depthflow_weights``)
    with ``local_files_only``. Small is Apache-2.0; Base and Large are CC BY-NC 4.0
    (non-commercial), so there is no way to ask for them and a folder that looks like them is
    refused.
  * Always a picture, never a URL and never "no picture" (DepthFlow fetches a sample image from
    the internet when it is given none).
  * Never DepthFlow's own depth cache (it stores pickles, a known advisory): the depth is
    estimated directly and kept as a plain 16-bit PNG beside the clip, reused for the same
    picture by its sha256.
  * Never the ``shaderflow`` command (it executes every .py file in its folder) and never audio
    or video inputs (that road evaluates ffprobe's output as code).
  * One clip per process, with a forced exit (its file watcher thread would keep the process
    alive forever), below normal priority, with a time limit per clip.
  * The studio's heavy lock: never beside a song timing, a render or another heavy job.

Where clips go: the maker's work folder, ``work/<maker>/shots/<song or stills>/``. They are
ingredients for music_video_assemble, not finished videos, so they are never copied into the
output folder by themselves. Never overwrites: a second shot of the same beat and move is _2.

Credit: DepthFlow by Tremeschin / BrokenSource (AGPL-3.0), run locally and unmodified;
Depth Anything V2 Small (Apache-2.0).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from . import config, jobs
from .common import (IMAGE_EXT, StudioRefused, maker as maker_label, plain_word, readable, sha256_file,
                     slug, writable)

DRIVER: Path = Path(__file__).resolve().parent / "workers" / "depth_shot.py"
DEPTHFLOW_VERSION = "1.0.1"
MODEL_NAME = "Depth-Anything-V2-Small-hf"
MODEL_REVISION = "5426e4f0f36572d16453bbda7a8389317b1bef99"   # the Small revision that was read and tested
SMALL_HIDDEN_SIZE = 384                                          # Small's backbone width (Base 768, Large 1024)

STILL_MOVES = ("push_in", "pull_back", "slide_left", "slide_right", "rise", "sink", "orbit", "breathe", "travel")
LOOPING_MOVES = ("orbit", "breathe")
# travel: framed on one place, eased across to another. Measured mid-pan: moving the centre alone
# gave a flat slide (near and far moved alike); centre plus an offset in the travel direction at
# height 0.35 made the near things pass about 17% faster than the far ones (a real truck, with the
# background lagging behind); an offset against the travel inverted it.
TRAVEL_VIEW = 0.6                 # the frame shows this much of the picture along the way it travels
TRAVEL_MAX_ZOOM = 0.9
TRAVEL_HEIGHT = 0.35
TRAVEL_OFFSET = 0.7               # per unit of strength: the parallax drag (1.0 streaked thin edges)
TRAVEL_MARGIN = 0.12              # kept between the frame and the picture's edge, for the parallax
TRAVEL_SOFT_WARN = 1.6            # an upscale past this is said plainly
TRAVEL_SOFT_REFUSE = 2.1          # and past this is refused (1.9x and 2.0x looked painterly-soft but
                                  # usable; nothing softer was looked at, so nothing softer is allowed)
# shots_from_beats' default: beat N gets GENTLE_ROTATION[(N - 1) % 5]. Never random.
GENTLE_ROTATION = ("push_in", "slide_right", "pull_back", "slide_left", "breathe")
# Where the square or vertical crop sits: (across, down), 0 = left/top, 1 = right/bottom.
FOCUS = {"centre": (0.5, 0.5), "center": (0.5, 0.5), "middle": (0.5, 0.5),
         "left": (0.0, 0.5), "right": (1.0, 0.5), "top": (0.5, 0.0), "bottom": (0.5, 1.0),
         "top left": (0.0, 0.0), "top right": (1.0, 0.0), "bottom left": (0.0, 1.0), "bottom right": (1.0, 1.0)}
STRENGTH_MIN, STRENGTH_MAX = 0.5, 2.0
MAX_SECONDS = 30.0
PICTURE_ONLY_SECONDS_HINT = 6
MIN_SHORT_SIDE = 256
FPS = 30
SSAA = 1.5
BASE_ZOOM = 0.95
QUALITY = 50
JOB_LIMIT_S = 3 * 3600
_SHAPE_SIZES = {"landscape": (1920, 1080), "square": (1080, 1080), "vertical": (1080, 1920)}
STILL_EXT = IMAGE_EXT - {".gif"}
_SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSW|CREDENTIAL|AUTH|COOKIE|SESSION", re.I)
# Copied from your environment into DepthFlow's, and nothing else.
_PASSED_ENV = ("USERPROFILE", "HOME", "USERNAME", "USER", "APPDATA", "LOCALAPPDATA", "NUMBER_OF_PROCESSORS",
               "PROCESSOR_ARCHITECTURE", "LANG", "XDG_RUNTIME_DIR")

LOOP_SENTENCE = ("{move} loops seamlessly: the clip's first and last frames match, so it can be played "
                 "again end to end without a jump.")
WHY_STRENGTH = ("past 2 a push-in only magnifies the picture until it goes soft, and a near object against "
                "a far wall smears")


# ── the box DepthFlow runs in ──────────────────────────────────────────────

def box_dir() -> Path:
    """DepthFlow's working folder, temp folder and (empty, offline) Hugging Face home."""
    return config.load().home / "addons" / "depthflow-box"


def venv_python() -> Path | None:
    return config.load().depthflow_python


def weights_dir() -> Path | None:
    return config.load().depthflow_weights


def depth_env() -> dict:
    """DepthFlow's whole environment, built from nothing (never a copy of yours): a short PATH,
    the operating system's basics, its own temp and Hugging Face home, telemetry off, offline,
    the network guard on. Any variable whose NAME looks like a secret is dropped as well."""
    box = box_dir()
    py = venv_python()
    ff = shutil.which(config.load().ffmpeg) or ""
    parts = [str(py.parent)] if py else []
    if ff:
        parts.append(str(Path(ff).parent))
    if os.name == "nt":
        sysroot = os.environ.get("SYSTEMROOT") or os.environ.get("WINDIR") or r"C:\Windows"
        parts += [sysroot + r"\System32", sysroot, sysroot + r"\System32\Wbem"]
        env = {"SYSTEMROOT": sysroot, "WINDIR": sysroot}
    else:
        parts += ["/usr/local/bin", "/usr/bin", "/bin"]
        env = {}
    env.update({"PATH": os.pathsep.join(parts), "TEMP": str(box / "tmp"), "TMP": str(box / "tmp"),
                "TMPDIR": str(box / "tmp")})
    for name in _PASSED_ENV:
        if os.environ.get(name):
            env[name] = os.environ[name]
    env.update({
        "HF_HOME": str(box / "hf"),
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "WINDOW_BACKEND": "headless",
        "PYTHONUTF8": "1",
        "DEPTHFLOW_NETGUARD": "1",
    })
    return {k: v for k, v in env.items() if not _SECRET_NAME.search(k)}


def driver_command(spec_path: Path) -> list[str]:
    """The DepthFlow environment's own python, isolated (-I: no user site, no PYTHON* variables,
    no script folder on sys.path), running the one driver script. Never a depthflow or
    shaderflow command."""
    return [str(venv_python()), "-X", "utf8", "-I", str(DRIVER), str(spec_path)]


def _setup_hint() -> str:
    return "See addons/depthflow/README.md; this add-on is set up by hand, never by a tool."


def check_weights(folder: Path) -> None:
    """Small only. The folder must hold the model and its config, and the config must be Small's."""
    if not (folder / "model.safetensors").is_file() or not (folder / "config.json").is_file():
        raise StudioRefused(f"The depth model's weights aren't there: Depth Anything V2 Small should be in "
                            f"{folder} (model.safetensors and config.json). Nothing was downloaded; this tool "
                            f"never fetches anything. {_setup_hint()}")
    lowered = str(folder).lower().replace("\\", "/")
    if re.search(r"depth-anything-v2-(base|large|giant)", lowered):
        raise StudioRefused("Only Depth Anything V2 Small is allowed: Base and Large are licensed CC BY-NC 4.0 "
                            "(non-commercial), so a video made with them could not be used freely. Point "
                            "depthflow_weights at the Small snapshot.")
    try:
        cfg = json.loads((folder / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise StudioRefused(f"{folder / 'config.json'} can't be read as JSON.") from None
    hidden = (cfg.get("backbone_config") or {}).get("hidden_size")
    if hidden is not None and int(hidden) != SMALL_HIDDEN_SIZE:
        raise StudioRefused(f"The weights in {folder} are not Depth Anything V2 Small (backbone width {hidden}, "
                            f"Small's is {SMALL_HIDDEN_SIZE}). Only Small is allowed: Base and Large are "
                            f"CC BY-NC 4.0 (non-commercial).")


def need_depthflow() -> None:
    """Refuses plainly, naming what is missing. Nothing is ever installed from here."""
    py = venv_python()
    if not py:
        raise StudioRefused("Camera moves from a still are an optional add-on and it isn't set up: "
                            "depthflow_python is empty in studio.config.json. Everything else in the studio "
                            f"works without it. {_setup_hint()}")
    if not py.is_file():
        raise StudioRefused(f"DepthFlow's own environment isn't there: its python should be {py}. Nothing was "
                            f"installed or started. {_setup_hint()}")
    w = weights_dir()
    if not w:
        raise StudioRefused("depthflow_weights is empty in studio.config.json: point it at the local snapshot "
                            f"folder of Depth Anything V2 Small. {_setup_hint()}")
    check_weights(w)
    if not DRIVER.is_file():
        raise StudioRefused(f"The driver script isn't at {DRIVER}.")


def check_box() -> None:
    """The working folder DepthFlow runs in: no .env in it or any folder above it, no .py in it."""
    box = box_dir()
    (box / "tmp").mkdir(parents=True, exist_ok=True)
    (box / "hf").mkdir(parents=True, exist_ok=True)
    for folder in (box, *box.parents):
        if (folder / ".env").exists():
            raise RuntimeError(f"{folder / '.env'} exists above DepthFlow's working folder; refusing to run there. "
                               f"Move STUDIO_HOME, or the .env file.")
    if any(box.glob("*.py")):
        raise RuntimeError(f"{box} holds .py files; refusing to run DepthFlow there")


# ── the words you type ─────────────────────────────────────────────────────

def check_move(move) -> str:
    """push_in, 'Push In', 'push-in' and 'PUSHIN' are all push_in."""
    word = plain_word(move, "push_in")
    key = re.sub(r"[\s_-]+", "", word)
    found = {m.replace("_", ""): m for m in STILL_MOVES}.get(key)
    if not found:
        raise StudioRefused(f"move should be one of {', '.join(STILL_MOVES)}, not '{move}'.")
    return found


def check_strength(strength) -> float:
    try:
        s = float(1 if strength in (None, "") else strength)
    except (TypeError, ValueError):
        raise StudioRefused(f"strength should be a number from {STRENGTH_MIN:g} to {STRENGTH_MAX:g}, "
                            f"not '{strength}'.") from None
    if s > STRENGTH_MAX:
        raise StudioRefused(f"strength {s:g} is above {STRENGTH_MAX:g}: {WHY_STRENGTH}. Use 2 or less.")
    if s < STRENGTH_MIN:
        raise StudioRefused(f"strength {s:g} is below {STRENGTH_MIN:g}: the move would barely show. Use "
                            f"{STRENGTH_MIN:g} to {STRENGTH_MAX:g}.")
    return round(s, 3)


def check_shape(shape) -> str:
    word = plain_word(shape, "landscape")
    if word not in _SHAPE_SIZES:
        raise StudioRefused(f"shape should be one of {', '.join(_SHAPE_SIZES)}, not '{shape}'.")
    return word


def shape_size(shape: str) -> tuple[int, int]:
    try:
        from . import hyperframes
        return tuple(hyperframes.shape_size(shape))
    except (ImportError, AttributeError):
        return _SHAPE_SIZES[shape]


def _seconds_given(seconds) -> float:
    """0 or blank = not given (the beat's length). Anything else must be above 0 and 30 at most."""
    if seconds in (None, ""):
        return 0.0
    try:
        s = float(seconds)
    except (TypeError, ValueError):
        raise StudioRefused(f"seconds should be a number, not '{seconds}'.") from None
    if s < 0:
        raise StudioRefused(f"seconds can't be below 0 ({s:g}).")
    if s > MAX_SECONDS:
        raise StudioRefused(_too_long(s))
    return round(s, 3)


def _too_long(s: float) -> str:
    return (f"{s:g} seconds is over the {MAX_SECONDS:g} s one shot can hold: one still under one slow camera "
            f"move for that long stops reading as a shot. Make two shots (two moves, or two key frames).")


def check_focus(focus) -> tuple[float, float, str]:
    """A plain word or pair (left, centre, top right...) or a number 0-1 / a percent across the
    picture. Returns (across, down, the words used)."""
    text = re.sub(r"[\s_-]+", " ", plain_word(focus, "centre")).strip()
    if text in FOCUS:
        across, down = FOCUS[text]
        return across, down, text
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(%?)", text)
    if m:
        v = float(m.group(1)) / (100.0 if m.group(2) else 1.0)
        if 0.0 <= v <= 1.0:
            return v, v, f"{v:.2f} of the way across" if not m.group(2) else f"{text} of the way across"
        raise StudioRefused(f"focus as a number is a fraction from 0 to 1 (or a percent), not '{focus}'.")
    parts = set(text.split())
    if parts and parts <= {"left", "right", "top", "bottom", "centre", "center", "middle"} \
            and not {"left", "right"} <= parts and not {"top", "bottom"} <= parts:
        across = 0.0 if "left" in parts else 1.0 if "right" in parts else 0.5
        down = 0.0 if "top" in parts else 1.0 if "bottom" in parts else 0.5
        return across, down, text
    raise StudioRefused(f"focus should be one of {', '.join(FOCUS)} (or a number 0-1 across the picture), "
                        f"not '{focus}'.")


_TO = re.compile(r"\s+to\s+|\s*->\s*|\s*\u2192\s*|\s+towards?\s+", re.I)


def check_travel(focus) -> tuple[tuple[float, float, str], tuple[float, float, str], str]:
    """travel's focus: 'left to right', 'top left to bottom right', '0.2 to 0.8'. Each side takes
    the same place words as focus. Blank = left to right."""
    text = " ".join(str(focus or "").split()) or "left to right"
    parts = _TO.split(text)
    if len(parts) != 2 or not all(p.strip() for p in parts):
        raise StudioRefused(f"travel needs where it starts and where it ends, in place words: focus='left to right' "
                            f"or 'top left to bottom right' (each side one of {', '.join(FOCUS)}, or 0-1), "
                            f"not '{focus}'.")
    try:
        a, b = check_focus(parts[0]), check_focus(parts[1])
    except StudioRefused:
        raise StudioRefused(f"travel's focus names places in the frame, not things in the picture: each side of "
                            f"'{text}' should be one of {', '.join(FOCUS)} (or 0-1). For something on the left "
                            f"of the picture, say 'left'.") from None
    if a[:2] == b[:2]:
        raise StudioRefused(f"travel starts and ends at the same place ('{text}'); name two places, "
                            f"like 'left to right'.")
    return a, b, f"{a[2]} to {b[2]}"


def crop_box(width: int, height: int, out_w: int, out_h: int, across: float, down: float) -> tuple[int, int, int, int]:
    """The part of the picture with the output's shape: as big as fits, placed by focus on the one
    axis that has room. (x, y, w, h) in the picture's pixels."""
    target = out_w / out_h
    if width / height > target + 1e-6:                    # wider than the frame: cut the sides
        w, h = max(1, min(width, round(height * target))), height
        return round((width - w) * across), 0, w, h
    w, h = width, max(1, min(height, round(width / target)))
    return 0, round((height - h) * down), w, h


def travel_plan(width: int, height: int, out_w: int, out_h: int, start, end, strength: float) -> dict:
    """The crop, zoom, centres and offsets for a travel, and how much it is upscaled. Units are
    DepthFlow's: the picture spans x in [-aspect, aspect], y in [-1, 1]; the frame shows its own
    aspect times zoom. Past the picture the shader shows a MIRRORED copy, so the arithmetic keeps
    the frame TRAVEL_MARGIN inside the picture at both ends."""
    a = out_w / out_h
    # Always crop to the output's shape first: the engine mirrors past the OUTPUT's aspect, so a
    # landscape picture in a vertical frame can only ever show its middle slice, mirrored beyond it.
    box = crop_box(width, height, out_w, out_h, 0.5, 0.5)
    X = box[2] / box[3]
    dx, dy = end[0] - start[0], end[1] - start[1]
    zoom = TRAVEL_MAX_ZOOM
    if dx:
        zoom = min(zoom, TRAVEL_VIEW * X / a)
    if dy:
        zoom = min(zoom, TRAVEL_VIEW)
    room_x = X - a * zoom - TRAVEL_MARGIN
    room_y = 1.0 - zoom - TRAVEL_MARGIN
    if (dx and room_x <= 0.02) or (dy and room_y <= 0.02):
        raise StudioRefused("This picture has no room to travel that way in this shape; try the other direction "
                            "or another shape.")
    room_x, room_y = max(0.0, room_x), max(0.0, room_y)

    def center(p):
        return [round((2 * p[0] - 1) * room_x, 4), round((1 - 2 * p[1]) * room_y, 4)]

    c0, c1 = center(start), center(end)
    span = ((c1[0] - c0[0]) ** 2 + (c1[1] - c0[1]) ** 2) ** 0.5 or 1.0
    k = TRAVEL_OFFSET * strength
    u = ((c1[0] - c0[0]) / span, (c1[1] - c0[1]) / span)
    shown_w = box[2] * (a * zoom / X)
    return {"crop": list(box), "travel": {"zoom": round(zoom, 4), "center": [c0, c1],
                                          "offset": [[round(-k * u[0], 4), round(-k * u[1], 4)],
                                                     [round(k * u[0], 4), round(k * u[1], 4)]],
                                          "height": TRAVEL_HEIGHT},
            "upscale": round(out_w / shown_w, 2), "shows": [round(shown_w), round(box[3] * zoom)]}


def _focus_room(box, width: int, height: int) -> str:
    """Which way focus can move the crop; a pixel or two of rounding is no room at all."""
    if width - box[2] > 0.02 * width:
        return "across"
    if height - box[3] > 0.02 * height:
        return "down"
    return ""


# ── where a clip goes ──────────────────────────────────────────────────────

def destination(maker: str, label: str = "") -> Path:
    folder = config.load().work_dir(maker) / "shots" / (slug(label) or "stills")
    return writable(folder)


def _fresh_stem(folder: Path, stem: str) -> str:
    """A stem with no clip, record or depth map yet: stem, then stem_2, stem_3... (never overwrite)."""
    for n in range(1, 1000):
        name = stem if n == 1 else f"{stem}_{n}"
        if not any((folder / f"{name}{ext}").exists() or (folder / f".{name}.rendering.mp4").exists()
                   for ext in (".mp4", ".json", "_depth.png")):
            return name
    raise StudioRefused(f"{folder} already holds a thousand shots called {stem}.")


# ── reading a beat map (never writing it) ──────────────────────────────────

def _read_beats(song: str) -> dict:
    try:
        from . import beats
    except ImportError:
        raise StudioRefused("Reading a beat map needs the studio's beats module, which isn't in this copy.") from None
    return beats.read_beat_map(song)


def _time_of(value) -> float | None:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    from .common import parse_clock
    try:
        return parse_clock(str(value).strip(), "beat time")
    except StudioRefused:
        return None


def _beat_times(beat: dict) -> tuple[float, float | None]:
    start = _time_of(beat.get("start_s", beat.get("start")))
    end = _time_of(beat.get("end_s", beat.get("end")))
    if end is None and beat.get("seconds") and start is not None:
        end = start + float(beat["seconds"])
    if start is None:
        raise StudioRefused(f"Beat {beat.get('n')} has no start time I can read.")
    return start, end


def _beats_of(read: dict) -> list[dict]:
    return list(read.get("beats") or [])


def _song_name(read: dict, song: str) -> str:
    return str(read.get("song") or read.get("title") or song)


def _frames_dir(read: dict, song: str) -> Path | None:
    folder = read.get("folder")
    if not folder:
        try:
            from . import songs
            folder, _audio, _title = songs.find_home(song)
        except (ImportError, StudioRefused):
            folder = None
        if not folder and read.get("file"):
            folder = Path(read["file"]).parent
    if not folder:
        return None
    folder = Path(folder)
    return folder / "key_frames" if (folder / "key_frames").is_dir() else folder


def _pick_beat(read: dict, beat) -> dict:
    all_beats = _beats_of(read)
    try:
        n = int(str(beat).strip())
    except (TypeError, ValueError):
        raise StudioRefused(f"beat should be a beat's number (1 to {len(all_beats)}), not '{beat}'.") from None
    found = next((b for b in all_beats if int(b.get("n", 0)) == n), None)
    if found is None:
        raise StudioRefused(f"The beat map has beats 1 to {len(all_beats)}; there is no beat {n}.")
    return found


def _beat_picture(read: dict, song: str, b: dict, picture: str) -> Path:
    frames = _frames_dir(read, song)
    if str(picture or "").strip():
        raw = str(picture).strip().strip('"')
        if frames and not re.search(r"[\\/]", raw) and (frames / raw).is_file():
            return readable(str(frames / raw), "picture")
        return readable(raw, "picture")
    kf = b.get("key_frames") or []
    span = f"{b.get('start')} to {b.get('end') or '?'}"
    if not kf:
        raise StudioRefused(f"Beat {b['n']} ({span}) has no key frame yet, so there is no picture to move. Give one "
                            f"with picture=, or ask the person you make it with for the key frame.")
    if len(kf) > 1:
        raise StudioRefused(f"Beat {b['n']} ({span}) has {len(kf)} key frames: {'; '.join(map(str, kf))}. Pick one "
                            f"with picture='{kf[0]}' (a name from that list is enough), or make one shot for each.")
    if frames is None:
        raise StudioRefused(f"I can't find the song folder that holds beat {b['n']}'s key frame {kf[0]}.")
    name = Path(str(kf[0])).name
    return readable(str(frames / name), "picture")


# ── one shot, planned (no side effects) ────────────────────────────────────

def _picture_size(path: Path) -> tuple[int, int]:
    from PIL import Image
    try:
        with Image.open(path) as im:
            return im.size
    except OSError:
        raise StudioRefused(f"{path.name} isn't a picture I can open.") from None


def plan_one(maker: str, *, picture: Path, move: str, strength: float, seconds: float, shape: str,
             focus, folder: Path, stem: str, beat: dict | None = None,
             start: float | None = None, beat_end: float | None = None) -> dict:
    """Everything one clip needs, checked. Reads the picture's size and hash; writes nothing."""
    if picture.suffix.lower() not in STILL_EXT:
        raise StudioRefused(f"{picture.name} isn't a still (png, jpg or webp).")
    width, height = _picture_size(picture)
    if min(width, height) < MIN_SHORT_SIDE:
        raise StudioRefused(f"{picture.name} is {width}x{height}; a camera move needs at least {MIN_SHORT_SIDE} "
                            f"pixels on its short side.")
    out_w, out_h = shape_size(shape)
    warnings, notes = [], []
    trip = None
    if move == "travel":
        start_at, end_at, focus_words = focus
        trip = travel_plan(width, height, out_w, out_h, start_at, end_at, strength)
        box = tuple(trip["crop"])
        scale = trip["upscale"]
        if scale > TRAVEL_SOFT_REFUSE:
            raise StudioRefused(f"travelling in a {shape} frame would show only {trip['shows'][0]}x{trip['shows'][1]} "
                                f"pixels of {picture.name} at a time, upscaled {scale:.2f}x: past "
                                f"{TRAVEL_SOFT_REFUSE:g}x it is too soft to be a shot. A {shape} frame can only "
                                f"travel inside the picture's own {shape} slice (past it the engine shows a mirrored "
                                f"copy). Travel in landscape, or use another move for {shape}.")
        notes.append(f"travel '{focus_words}': the frame shows {trip['shows'][0]}x{trip['shows'][1]} pixels of the "
                     f"picture at a time (zoom {trip['travel']['zoom']:g}) and eases from the first place to the "
                     f"second, slow to start and slow to stop.")
        warnings.append(f"Travelling means cropping in: the part shown is upscaled {scale:.2f}x"
                        + (", which is visibly softer." if scale >= TRAVEL_SOFT_WARN else "."))
    else:
        across, down, focus_words = focus
        box = crop_box(width, height, out_w, out_h, across, down)
        room = _focus_room(box, width, height)
        scale = max(out_w / box[2], out_h / box[3])
        if scale > 1.01:
            warnings.append(f"The picture is smaller than the {out_w}x{out_h} output: the part shown "
                            f"({box[2]}x{box[3]}) is upscaled {scale:.2f}x"
                            + (", which is visibly softer." if scale >= TRAVEL_SOFT_WARN else "."))
        if room:
            notes.append(f"focus '{focus_words}' placed the {shape} crop {box[2]}x{box[3]} at x={box[0]}, "
                         f"y={box[1]} (it can only move {room}).")
        elif focus_words not in ("centre", "center", "middle"):
            notes.append(f"focus '{focus_words}' has no room to move here: the picture already has the {shape} shape.")
    stem = _fresh_stem(folder, stem)
    clip = folder / f"{stem}.mp4"
    item = {"maker": maker, "picture": str(picture), "picture_size": [width, height],
            "picture_sha256": sha256_file(picture), "move": move, "strength": strength, "seconds": seconds,
            "shape": shape, "size": [out_w, out_h], "focus": focus_words, "crop": list(box),
            "clip": str(clip), "rendering": str(folder / f".{stem}.rendering.mp4"),
            "depth_png": str(folder / f"{stem}_depth.png"), "record": str(folder / f"{stem}.json"),
            "warnings": warnings, "notes": notes}
    if trip:
        item["travel"] = trip["travel"]
        item["upscale"] = scale
    if beat is not None:
        item["beat"] = {"n": beat.get("n"), "start": beat.get("start"), "end": beat.get("end"),
                        "heading": beat.get("heading", ""), "words": beat.get("words", "")}
    if start is not None:
        item["shot"] = {"clip": str(clip), "start": round(start, 3), "end": round(start + seconds, 3)}
        if beat_end is not None and abs(start + seconds - beat_end) > 0.05:
            if start + seconds < beat_end:
                notes.append(f"The beat runs to {beat.get('end')}; this clip ends at {start + seconds:g} s, so the "
                             f"assembler shows the backdrop after it unless another shot follows.")
            else:
                notes.append(f"This clip runs {start + seconds - beat_end:g} s past the beat's end "
                             f"({beat.get('end')}) into the next beat; shots can't overlap in music_video_assemble.")
    if move in LOOPING_MOVES:
        item["loops"] = LOOP_SENTENCE.format(move=move)
    return item


def estimate_s(seconds: float, shape: str) -> int:
    """Measured warm: about 5-7 s for python, torch and the depth estimate, then about 1.6 s of
    render per second of a 1080p landscape or vertical shot (square about 0.6 of that). The first
    run after a restart is slower: torch loads from a cold disk."""
    per = 1.6 * (0.6 if shape == "square" else 1.0)
    return int(round(7 + per * seconds))


def plan_shot(identity: str, picture: str = "", move: str = "push_in", seconds=0, shape: str = "landscape",
              strength=1, song: str = "", beat=0, focus: str = "") -> dict:
    """shot_from_still's checks, in the order you would want to hear them. Writes nothing."""
    who = maker_label(identity)
    move = check_move(move)
    strength = check_strength(strength)
    shape = check_shape(shape)
    if move == "travel":
        focus_t = check_travel(focus)
    elif _TO.search(" ".join(str(focus or "").split()) or "x"):
        raise StudioRefused(f"A from-to focus ('{focus}') is for move='travel'; {move} takes one place.")
    else:
        focus_t = check_focus(focus)
    asked = _seconds_given(seconds)
    need_depthflow()
    has_beat = str(beat or "").strip() not in ("", "0")
    song = str(song or "").strip()
    if has_beat and not song:
        raise StudioRefused("beat= needs song= too: which song's beat map to read.")
    if has_beat:
        read = _read_beats(song)
        b = _pick_beat(read, beat)
        pic = _beat_picture(read, song, b, picture)
        start, end = _beat_times(b)
        if end is None:
            raise StudioRefused(f"Beat {b['n']} has no end and the song's length isn't known, so I can't tell how "
                                f"long the shot is. Pass seconds=.")
        beat_len = round(end - start, 3)
        if beat_len <= 0:
            raise StudioRefused(f"Beat {b['n']} ends before it starts ({b.get('start')} to {b.get('end')}).")
        if not asked and beat_len > MAX_SECONDS:
            raise StudioRefused(f"Beat {b['n']} is {beat_len:g} s long. " + _too_long(beat_len)
                                + f" Or pass seconds= (30 or less) for a shorter clip that starts at {b.get('start')}.")
        secs = asked or beat_len
        name = _song_name(read, song)
        folder = destination(who, name)
        stem = f"beat{int(b['n']):02d}_{move}" + ("" if shape == "landscape" else f"_{shape}")
        item = plan_one(who, picture=pic, move=move, strength=strength, seconds=secs, shape=shape,
                        focus=focus_t, folder=folder, stem=stem, beat=b, start=start, beat_end=end)
        item["song"] = name
    else:
        if not str(picture or "").strip():
            raise StudioRefused("Give a picture (picture=<path>) with seconds=, or song= and beat=N to use that "
                                "beat's key frame.")
        if not asked:
            raise StudioRefused(f"With a picture alone, say how long the shot is: seconds= (above 0, at most "
                                f"{MAX_SECONDS:g}; {PICTURE_ONLY_SECONDS_HINT} is a calm length).")
        pic = readable(str(picture), "picture")
        folder = destination(who, song or "stills")
        stem = f"{(slug(pic.stem) or 'still')[:40]}_{move}" + ("" if shape == "landscape" else f"_{shape}")
        item = plan_one(who, picture=pic, move=move, strength=strength, seconds=asked, shape=shape,
                        focus=focus_t, folder=folder, stem=stem)
        if song:
            item["song"] = song
    return item


# ── the job ────────────────────────────────────────────────────────────────

def made_with() -> str:
    return (f"DepthFlow {DEPTHFLOW_VERSION} (Tremeschin / BrokenSource, AGPL-3.0, run locally and unmodified) + "
            f"Depth Anything V2 Small (Apache-2.0)")


def _reserve(item: dict, job_id: str) -> None:
    """Write the record now, so a second shot planned before this one renders takes the next name."""
    record = Path(item["record"])
    writable(record).parent.mkdir(parents=True, exist_ok=True)
    row = {k: v for k, v in item.items() if k != "maker"}
    row.update(status="queued", job_id=job_id, made_by=item["maker"], made_with=made_with())
    record.write_text(json.dumps(row, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def queue(maker: str, items: list[dict], *, title: str, _spawn=None) -> dict:
    """One heavy job for every clip, one after another."""
    single = len(items) == 1
    # The records are written BEFORE the job starts, so a second shot planned straight after this
    # one takes the next name, and the runner finds them in place.
    for item in items:
        _reserve(item, "")
    payload = {"items": items, "limit_s": JOB_LIMIT_S, "out": items[0]["clip"] if single else ""}
    job = jobs.start("still_shot", maker, title, payload, heavy=True, _spawn=_spawn)
    for item in items:
        record = Path(item["record"])
        try:
            row = json.loads(record.read_text(encoding="utf-8"))
            if row.get("status") == "queued" and not row.get("job_id"):
                row["job_id"] = job["job_id"]
                record.write_text(json.dumps(row, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        except (OSError, ValueError):
            pass
    return job


def _reply(item: dict) -> dict:
    out = {"clip": item["clip"], "depth_map": item["depth_png"], "record": item["record"],
           "look_hint": f"film_look(what='{item['clip']}')", "move": item["move"], "strength": item["strength"],
           "seconds": item["seconds"], "shape": item["shape"], "size": item["size"], "focus_used": item["focus"],
           "crop": item["crop"], "picture": item["picture"], "picture_size": item["picture_size"]}
    if item.get("shot"):
        out["shot"] = item["shot"]
    if item.get("beat"):
        out["beat"] = {k: item["beat"][k] for k in ("n", "start", "end", "heading")}
        out["beat_words"] = item["beat"]["words"]
    if item.get("loops"):
        out["loops"] = item["loops"]
    if item.get("travel"):
        out["upscaled"] = item["upscale"]
    if item["warnings"]:
        out["warnings"] = item["warnings"]
    if item["notes"]:
        out["notes"] = item["notes"]
    return out


BEAT_WORDS_NOTE = ("beat_words are the beat map's own words, exactly as written: what the person sees at this "
                   "moment and why, not words for the screen.")


def shot_from_still(identity: str = "", picture: str = "", move: str = "push_in", seconds=0,
                    shape: str = "landscape", strength=1, song: str = "", beat=0, focus: str = "",
                    *, _spawn=None) -> dict:
    item = plan_shot(identity, picture, move, seconds, shape, strength, song, beat, focus)
    what = (f"beat {item['beat']['n']} of {item['song']}" if item.get("beat") else Path(item["picture"]).name)
    job = queue(item["maker"], [item], title=f"camera shot: {what} ({item['move']})", _spawn=_spawn)
    reply = {"ok": True, "status": "queued", "job_id": job["job_id"], **_reply(item),
             "lands": "your studio work folder (an ingredient for music_video_assemble; never copied into the "
                      "output folder by itself)",
             "takes": (f"about {estimate_s(item['seconds'], item['shape'])} s once it starts (the first run after a "
                       f"restart is slower); it waits its turn behind any other heavy studio job."),
             "next_step": (f"film_render_status(job_id='{job['job_id']}', wait_s=40) says how it is going. Then "
                           f"film_look(what='{item['clip']}') before anyone sees it"
                           + (", and put shot into music_video_assemble(shots=[...])." if item.get("shot") else
                              ". To use it in music_video_assemble give it {clip, start, end} in seconds."))}
    if item.get("beat"):
        reply["note"] = BEAT_WORDS_NOTE
    return reply


def parse_moves(moves, beat_numbers: list[int]) -> dict[int, str]:
    """'' = the gentle rotation; one word = that move for every beat; '1 push_in, 2 slide_left,
    6 orbit' = those beats those moves, every other beat the rotation."""
    text = str(moves or "").strip()
    chosen = {n: GENTLE_ROTATION[(n - 1) % len(GENTLE_ROTATION)] for n in beat_numbers}
    if not text:
        return chosen
    if not re.search(r"\d", text):
        word = check_move(text)
        return {n: word for n in beat_numbers}
    for part in re.split(r"[,;\n]+", text):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(?:beat\s*)?(\d+)\s*[:=]?\s*(.+)", part, re.I)
        if not m:
            raise StudioRefused(f"moves should be one word for every beat, or pairs like '1 push_in, 6 orbit'; "
                                f"I couldn't read '{part}'.")
        n = int(m.group(1))
        if n not in beat_numbers:
            raise StudioRefused(f"moves names beat {n}, but the beat map has beats "
                                f"{min(beat_numbers)} to {max(beat_numbers)}.")
        chosen[n] = check_move(m.group(2))
    return chosen


def shots_from_beats(identity: str = "", song: str = "", moves: str = "", strength=1, shape: str = "landscape",
                     *, _spawn=None) -> dict:
    who = maker_label(identity)
    strength = check_strength(strength)
    shape = check_shape(shape)
    if not str(song or "").strip():
        raise StudioRefused("Name the song whose beat map to use.")
    need_depthflow()
    read = _read_beats(song)
    name = _song_name(read, song)
    all_beats = _beats_of(read)
    numbers = [int(b["n"]) for b in all_beats]
    if not numbers:
        raise StudioRefused(f"The beat map for {name} has no beats yet.")
    chosen = parse_moves(moves, numbers)
    folder = destination(who, name)
    items, skipped = [], []
    for b in all_beats:
        n = int(b["n"])
        kf = b.get("key_frames") or []
        if not kf:
            skipped.append({"beat": n, "why": "no key frame yet"})
            continue
        if len(kf) > 1:
            skipped.append({"beat": n, "why": f"{len(kf)} key frames ({'; '.join(map(str, kf))}): pick one with "
                                              f"shot_from_still(song, beat={n}, picture=...)"})
            continue
        try:
            start, end = _beat_times(b)
        except StudioRefused as exc:
            skipped.append({"beat": n, "why": str(exc)})
            continue
        if end is None or end <= start:
            skipped.append({"beat": n, "why": "no end I can read"})
            continue
        if end - start > MAX_SECONDS:
            skipped.append({"beat": n, "why": f"{end - start:g} s is over the {MAX_SECONDS:g} s one shot holds: "
                                              f"use shot_from_still with seconds="})
            continue
        stem = f"beat{n:02d}_{chosen[n]}" + ("" if shape == "landscape" else f"_{shape}")
        try:
            item = plan_one(who, picture=_beat_picture(read, song, b, ""), move=chosen[n], strength=strength,
                            seconds=round(end - start, 3), shape=shape,
                            focus=check_travel("") if chosen[n] == "travel" else check_focus(""),
                            folder=folder, stem=stem, beat=b, start=start, beat_end=end)
        except StudioRefused as exc:
            skipped.append({"beat": n, "why": str(exc)})
            continue
        item["song"] = name
        items.append(item)
        # reserve the name at once, so the next beat with the same move never takes it
        Path(item["record"]).parent.mkdir(parents=True, exist_ok=True)
        Path(item["record"]).write_text("{}\n", encoding="utf-8")
    if not items:
        raise StudioRefused(f"Not one beat of {name} has exactly one key frame and a length of 30 s or less, so "
                            f"nothing was started. Skipped: "
                            + "; ".join(f"beat {s['beat']}: {s['why']}" for s in skipped))
    job = queue(who, items, title=f"camera shots: {name} ({len(items)} beats)", _spawn=_spawn)
    total = sum(estimate_s(i["seconds"], shape) for i in items)
    return {"ok": True, "status": "queued", "job_id": job["job_id"], "song": name, "count": len(items),
            "clips": [_reply(i) for i in items], "shots": [i["shot"] for i in items], "skipped": skipped,
            "moves": {str(i["beat"]["n"]): i["move"] for i in items},
            "lands": "your studio work folder (ingredients for music_video_assemble)",
            "takes": f"about {total // 60} min {total % 60} s once it starts ({len(items)} clips, one after another)",
            "next_step": (f"film_render_status(job_id='{job['job_id']}', wait_s=40) says how it is going. Look at "
                          f"each clip with film_look before anyone sees it; shots is ready for "
                          f"music_video_assemble(shots=...) once they exist."),
            "note": BEAT_WORDS_NOTE}


# ── the runner (inside the job, under the heavy lock) ──────────────────────

def _run_driver(cmd: list[str], env: dict, cwd: str, timeout: int) -> tuple[int, str]:
    flags = 0
    if os.name == "nt":
        flags = subprocess.BELOW_NORMAL_PRIORITY_CLASS | subprocess.CREATE_NO_WINDOW
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, creationflags=flags)
    try:
        said, _ = proc.communicate(timeout=timeout)
        code = proc.returncode
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, check=False)
        else:
            proc.kill()
        said, _ = proc.communicate()
        code = -9
    return code, (said or b"").decode("utf-8", "replace")


def _result_of(said: str) -> dict:
    for line in reversed(said.splitlines()):
        if line.startswith("RESULT "):
            try:
                return json.loads(line[7:])
            except ValueError:
                break
    return {}


def _cached_depth(folder: Path, sha: str, made_now: dict) -> str:
    """An earlier depth PNG of the same picture: this run's first, then the folder's records."""
    if made_now.get(sha) and Path(made_now[sha]).is_file():
        return made_now[sha]
    for record in sorted(folder.glob("*.json")):
        try:
            row = json.loads(record.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(row, dict) and row.get("picture_sha256") == sha and row.get("status") == "done" \
                and row.get("depth_png") and Path(row["depth_png"]).is_file():
            return row["depth_png"]
    return ""


def clip_limit(seconds: float) -> int:
    """Each clip's time limit: 3 minutes plus 10 seconds per second of shot."""
    return int(180 + 10 * float(seconds))


def run_still_shot_job(job: dict, *, _driver=None) -> dict:
    """Every clip of the job in its own DepthFlow process, one after another."""
    need_depthflow()
    check_box()
    env = depth_env()
    folder = jobs.job_folder(job["job_id"])
    made, failed, depth_now = [], [], {}
    items = job.get("items") or []
    for i, item in enumerate(items, 1):
        jobs.update(job, stage=f"clip {i} of {len(items)}: {Path(item['clip']).name}")
        clip, rendering, record = Path(item["clip"]), Path(item["rendering"]), Path(item["record"])
        try:
            row = json.loads(record.read_text(encoding="utf-8")) if record.is_file() else {}
        except (OSError, ValueError):
            row = {}
        row = row or {k: v for k, v in item.items() if k != "maker"}
        if clip.exists():
            row.update(status="failed", error="the clip already exists; never overwritten")
            failed.append({"clip": str(clip), "why": row["error"]})
            record.write_text(json.dumps(row, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            continue
        rendering.unlink(missing_ok=True)
        depth_from = _cached_depth(clip.parent, item["picture_sha256"], depth_now)
        spec = {"image": item["picture"], "depth_png": item["depth_png"], "depth_from": depth_from,
                "weights": str(weights_dir()), "out": str(rendering), "move": item["move"],
                "strength": item["strength"], "seconds": item["seconds"], "width": item["size"][0],
                "height": item["size"][1], "crop": item["crop"], "fps": FPS, "ssaa": SSAA,
                "base_zoom": BASE_ZOOM, "quality": QUALITY}
        if item.get("travel"):
            spec["travel"] = item["travel"]
        spec_path = folder / f"spec_{i:02d}.json"
        spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf-8")
        jobs.log_line(job, f"clip {i}/{len(items)}: {clip.name}")
        started = time.monotonic()
        code, said = (_driver or _run_driver)(driver_command(spec_path), env, str(box_dir()),
                                              clip_limit(item["seconds"]))
        try:
            with open(job["log"], "a", encoding="utf-8") as fh:
                fh.write(said[-4000:] + "\n")
        except (OSError, KeyError):
            pass
        result = _result_of(said)
        ok = code == 0 and rendering.is_file() and rendering.stat().st_size > 0 and not result.get("error")
        if ok:
            os.replace(rendering, clip)
            depth_now[item["picture_sha256"]] = item["depth_png"]
            row.update(status="done", made_at=datetime.now().isoformat(timespec="seconds"),
                       took_s=round(time.monotonic() - started, 1), result=result)
            made.append({"clip": str(clip), "shot": item.get("shot"), "beat": (item.get("beat") or {}).get("n"),
                         "move": item["move"], "took_s": row["took_s"],
                         "net_attempts": result.get("net_attempts")})
        else:
            rendering.unlink(missing_ok=True)
            why = ("the time limit stopped it" if code == -9 else f"DepthFlow exited {code}" if code
                   else "nothing came out")
            row.update(status="failed", error=why, log_tail=said[-1500:])
            failed.append({"clip": str(clip), "why": why})
        record.write_text(json.dumps(row, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    result = {"made": made, "failed": failed, "shots": [m["shot"] for m in made if m.get("shot")],
              "net_attempts": sum(int(m.get("net_attempts") or 0) for m in made)}
    if not made:
        result["error"] = "no clip came out: " + "; ".join(f"{Path(f['clip']).name}: {f['why']}" for f in failed)
    else:
        result["next_step"] = ("Look at each clip with film_look before anyone sees it; shots is ready for "
                               "music_video_assemble(shots=...).")
    return result


# ── the tools ──────────────────────────────────────────────────────────────

def register(mcp) -> None:
    import asyncio
    from .core_tools import refusing

    @mcp.tool(name="shot_from_still", annotations={"readOnlyHint": False})
    @refusing("Not started: ")
    async def shot_from_still_tool(identity: str = "", picture: str = "", move: str = "push_in",
                                   seconds: float = 0, shape: str = "landscape", strength: float = 1,
                                   song: str = "", beat: int = 0, focus: str = "") -> dict:
        """MAKE A STILL MOVE (optional add-on): a key frame or any picture becomes a camera shot with real depth.

        Words to reach for: make this picture move, turn the key frame into a shot, push in on the
        painting, camera move on a still, parallax, depth shot, 2.5D, a camera move for beat 3, orbit the picture.
        Needs the DepthFlow add-on (addons/depthflow/README.md); without it this refuses and nothing else changes.
        Two ways in: picture + seconds (any still the studio may read), or song + beat=N: that beat's
          key frame from the song's beat map and its length (several key frames: you are told their
          names; add picture='<one of them>'). The beat map's own words come back in beat_words.
        move: push_in, pull_back, slide_left, slide_right, rise, sink, orbit, breathe (orbit and breathe
          loop seamlessly), travel (a camera scan from one place to another, eased, with the near things
          dragging past the far). strength 0.5-2 (default 1; above 2 goes soft and smears, so it is refused).
          seconds: at most 30 (0 = the beat's length). shape: landscape, square, vertical.
        focus: where the square or vertical crop sits: left, centre, right, top, bottom, top left... or a
          number 0-1 across the picture. For travel, a from-to pair: "left to right", "top left to bottom
          right". Travel crops in (the upscale is said in the reply), is refused past 2.1x, and does not
          work in vertical.
        One heavy studio job (never beside a song timing or a render). The reply has the clip's path, its
        depth map, look_hint and shot ({clip, start, end}) for music_video_assemble. Clips stay in your
        work folder. Never overwrites. Runs offline; your picture never leaves this computer.
        """
        return await asyncio.to_thread(shot_from_still, identity, picture, move, seconds, shape, strength,
                                       song, beat, focus)

    @mcp.tool(name="shots_from_beats", annotations={"readOnlyHint": False})
    @refusing("Not started: ")
    async def shots_from_beats_tool(identity: str = "", song: str = "", moves: str = "", strength: float = 1,
                                    shape: str = "landscape") -> dict:
        """EVERY BEAT'S KEY FRAME INTO A CAMERA SHOT (optional add-on): one job for a whole beat map.

        Words to reach for: make shots for every beat, move all the key frames, camera moves for the
        whole song, a shot per beat, turn the beat map into clips.
        Needs the DepthFlow add-on (addons/depthflow/README.md).
        song: a few words of the title. Every beat with exactly ONE key frame gets a clip as long as the
          beat; the rest are listed in skipped with why (no key frame, several, over 30 s).
        moves: blank = a gentle rotation by beat number (push_in, slide_right, pull_back, slide_left,
          breathe; never random); one word = that move for all; or '1 push_in, 2 slide_left, 6 orbit'
          (beats not named get the rotation). strength 0.5-2. shape: landscape, square, vertical.
        One heavy job, clips one after another (about 7 s plus 1.6 s per second of shot each, warm).
        shots in the reply is ready for music_video_assemble once the clips exist.
        """
        return await asyncio.to_thread(shots_from_beats, identity, song, moves, strength, shape)
