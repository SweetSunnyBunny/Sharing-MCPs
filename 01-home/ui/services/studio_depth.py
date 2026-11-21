"""Studio depth: a still key frame becomes a moving camera shot (DepthFlow), as a tool."""

# ANAM GUIDE: STUDIO DEPTH (a still -> a camera move, without a shell)
# What: two tools, registered from here by register(mcp) (the hook at the bottom of
#   scripts/anam_context_mcp.py calls it):
#   shot_from_still   one still (any picture the companion may read, or the key frame of beat N of a
#                     song's beat map) becomes a clip: the camera pushes in, pulls back, slides, rises,
#                     sinks, orbits or breathes, with real parallax from a depth map.
#   shots_from_beats  the same for EVERY beat of a beat map that has exactly one key frame, as
#                     one job, with a deterministic gentle rotation of moves (or the ones asked for).
#   Both are house-held jobs ("command" kind, heavy) that wake the maker; the reply gives the
#   clip's path, its depth map, a look hint and a ready shot item for music_video_assemble.
# Why: a still with a slow camera move reads as a shot. DepthFlow is a third-party tool that was
#   read for safety before use; the verdict was to run it only with the limits below.
# Setup (by hand, once): make a venv at ANAM_DEPTHFLOW_VENV (default ~/tools/venvs/depthflow),
#   `pip install depthflow==1.0.1` into it, and put the Depth Anything V2 Small weights
#   (model.safetensors and config.json) in its HF cache at the snapshot folder WEIGHTS names below.
#   Rough cost: about 5 s to start plus about 1.6 s of render per second of 1080p shot.
# The limits, enforced here and in tools/depth_shot.py (the driver that runs inside the venv):
#   * DepthFlow runs ONLY from its own venv (VENV_PY), never the house python, with `-I`.
#   * depth_env(): an environment built from nothing: none of the house's keys or tokens; offline
#     (HF_HUB_OFFLINE / TRANSFORMERS_OFFLINE) plus the trial's socket netguard; weights from the
#     venv's own HF cache, pinned by their local snapshot folder (MODEL_REVISION).
#   * cwd = the venv's _cache: no .env in it or above it, and no .py in it (checked every run).
#   * Always a picture (input(None) would fetch a sample image from the internet); never a URL.
#   * Never DepthFlow's own depth cache (it pickles: CVE-2025-69872); our depth map is a plain
#     16-bit PNG beside the clip, reused for the same picture by its sha256.
#   * Depth Anything V2 SMALL only (Apache-2.0; Base/Large are CC BY-NC 4.0): no option to change.
#   * Never the `shaderflow` command; never audio or video inputs (that road eval()s ffprobe).
#   * One clip per process, with the forced exit the trial needed.
#   * The house's heavy lock (one heavy job at a time), and it also waits while a film-door render
#     is running (renders don't take the heavy lock themselves).
# Where clips land: a shot for one of the song folders goes to data/films/hf-<song>-camera/out/,
#   which media_tidy's EXISTING rule (song_names.folder_for, strict: hf-<folder>-<suffix>) copies into
#   that song's folder in the media folder within 15 minutes. Anything else stays in the maker's work
#   folder (data/studio/work/<you>/shots/). While a clip renders it is a dot-name, which the sweep
#   skips, so a half-made clip never reaches a song folder. Nothing here writes to the media folder.
# Never overwrites: a second shot of the same beat gets _2, _3...
# Tests: tests/test_studio_depth.py (the runner is faked: no DepthFlow in tests).
# Credit: DepthFlow by Tremeschin (AGPL-3.0), run locally
#   and unmodified; Depth Anything V2 Small (Apache-2.0).

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from config import PACK_VIDEOS_DIR
from services import film_door, song_names
from services import studio_hands as hands
from services.studio_hands import StudioRefused

ROOT = hands.ROOT
VENV: Path = Path(os.getenv("ANAM_DEPTHFLOW_VENV") or (Path.home() / "tools" / "venvs" / "depthflow"))
VENV_PY: Path = VENV / "Scripts" / "python.exe"
CACHE: Path = VENV / "_cache"
MODEL_REPO = "models--depth-anything--Depth-Anything-V2-small-hf"
MODEL_REVISION = "5426e4f0f36572d16453bbda7a8389317b1bef99"     # the commit the trial downloaded and read
WEIGHTS: Path = CACHE / "hf" / "hub" / MODEL_REPO / "snapshots" / MODEL_REVISION
DRIVER: Path = ROOT / "tools" / "depth_shot.py"
FILMS: Path = film_door.FILMS
VIDEOS: Path = PACK_VIDEOS_DIR

STILL_MOVES = ("push_in", "pull_back", "slide_left", "slide_right", "rise", "sink", "orbit", "breathe", "travel")
LOOPING_MOVES = ("orbit", "breathe")
# travel: framed on one place, eased across to another, with the near things dragging past the far.
# Moving the center alone slides the whole picture as one flat layer. Adding an offset in the
# travel direction (at TRAVEL_HEIGHT) makes near objects move faster than the background, which
# reads as a real sideways camera move; an offset against the travel direction inverts the effect.
TRAVEL_VIEW = 0.6                 # the frame shows this much of the picture along the way it travels
TRAVEL_MAX_ZOOM = 0.9
TRAVEL_HEIGHT = 0.35
TRAVEL_OFFSET = 0.7               # per unit of strength: the parallax drag (higher values streak hard edges)
TRAVEL_MARGIN = 0.12              # kept between the frame and the picture's edge (gluv), for the parallax
TRAVEL_SOFT_WARN = 1.6            # upscale past this is said plainly
TRAVEL_SOFT_REFUSE = 2.1          # and past this is refused (around 2x looks soft but usable; more is too blurry)
# shots_from_beats' default: beat N gets GENTLE_ROTATION[(N - 1) % 5]. Never random.
GENTLE_ROTATION = ("push_in", "slide_right", "pull_back", "slide_left", "breathe")
# Where to centre the crop for square and vertical: (across, down), 0 = left/top, 1 = right/bottom.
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
SHOT_SUFFIX = "camera"            # data/films/hf-<song>-camera
RENDER_WAIT_S = 2 * 3600          # how long a shot waits for a film-door render to finish
RENDER_SEEN_S = 4 * 3600          # a render job.json older than this is not looked at
JOB_LIMIT_S = 3 * 3600
STILL_EXT = hands.IMAGE_EXT - {".gif"}
_SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSW|CREDENTIAL|AUTH|COOKIE|SESSION", re.I)
# Copied from the house environment into DepthFlow's, and nothing else (the trial's list).
_PASSED_ENV = ("USERPROFILE", "USERNAME", "APPDATA", "LOCALAPPDATA", "NUMBER_OF_PROCESSORS",
               "PROCESSOR_ARCHITECTURE")

LOOP_SENTENCE = ("{move} loops seamlessly: the clip's first and last frames match, so it can be played "
                 "again end to end without a jump.")
WHY_STRENGTH = ("past 2 a push-in only magnifies the picture until it goes soft, and a near "
                "object against a far wall smears")


# ── the box DepthFlow runs in ──────────────────────────────────────────────

def depth_env() -> dict:
    """DepthFlow's whole environment, built from nothing (never a copy of the house's): a short
    PATH, the Windows basics, its own temp and HF cache, telemetry off, offline, the netguard on."""
    sysroot = os.environ.get("SYSTEMROOT") or r"C:\Windows"
    ffmpeg = shutil.which("ffmpeg")
    ffmpeg_dir = str(Path(ffmpeg).parent) if ffmpeg else r"C:\ffmpeg\bin"
    env = {
        "PATH": os.pathsep.join([str(VENV / "Scripts"), ffmpeg_dir, sysroot + r"\System32", sysroot,
                                 sysroot + r"\System32\Wbem"]),
        "SYSTEMROOT": sysroot,
        "WINDIR": sysroot,
        "TEMP": str(CACHE / "tmp"),
        "TMP": str(CACHE / "tmp"),
    }
    for name in _PASSED_ENV:
        if os.environ.get(name):
            env[name] = os.environ[name]
    env.update({
        "HF_HOME": str(CACHE / "hf"),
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
    """The venv's own python, isolated (-I: no user site, no PYTHON* variables, no script folder on
    sys.path), running the one driver script. Never the depthflow or shaderflow commands."""
    return [str(VENV_PY), "-X", "utf8", "-I", str(DRIVER), str(spec_path)]


def need_venv() -> None:
    """Refuses plainly, naming where things should be. Nothing is ever installed from here."""
    if not VENV_PY.is_file():
        raise StudioRefused(f"DepthFlow's own venv isn't there: its python should be {VENV_PY}. Nothing was "
                            f"installed or started; the venv is set up by hand (pip install "
                            f"depthflow==1.0.1 into a venv at ANAM_DEPTHFLOW_VENV), never by a tool.")
    if not (WEIGHTS / "model.safetensors").is_file() or not (WEIGHTS / "config.json").is_file():
        raise StudioRefused(f"The depth model's weights aren't there: Depth Anything V2 Small should be in "
                            f"{WEIGHTS} (model.safetensors and config.json). Nothing was downloaded; this tool "
                            f"never fetches anything.")
    if not DRIVER.is_file():
        raise StudioRefused(f"The driver script isn't at {DRIVER}.")


def check_box() -> None:
    """The working folder DepthFlow runs in: no .env in it or any folder above it, no .py in it."""
    CACHE.mkdir(parents=True, exist_ok=True)
    (CACHE / "tmp").mkdir(exist_ok=True)
    for folder in (CACHE, *CACHE.parents):
        if (folder / ".env").exists():
            raise RuntimeError(f"{folder / '.env'} exists above DepthFlow's working folder; refusing to run there")
    if any(CACHE.glob("*.py")):
        raise RuntimeError(f"{CACHE} holds .py files; refusing to run DepthFlow there")


# ── the words a companion types ────────────────────────────────────────────

def check_move(move) -> str:
    """push_in, 'Push In', 'push-in' and 'PUSHIN' are all push_in."""
    word = hands.plain_word(move, "push_in")
    key = re.sub(r"[\s_-]+", "", word)
    found = {m.replace("_", ""): m for m in STILL_MOVES}.get(key)
    if not found:
        raise StudioRefused(f"move should be one of {', '.join(STILL_MOVES)}, not '{move}'.")
    return found


def check_strength(strength) -> float:
    try:
        s = float(1 if strength in (None, "") else strength)
    except (TypeError, ValueError):
        raise StudioRefused(f"strength should be a number from {STRENGTH_MIN:g} to {STRENGTH_MAX:g}, not '{strength}'.") from None
    if s > STRENGTH_MAX:
        raise StudioRefused(f"strength {s:g} is above {STRENGTH_MAX:g}: {WHY_STRENGTH}. Use 2 or less.")
    if s < STRENGTH_MIN:
        raise StudioRefused(f"strength {s:g} is below {STRENGTH_MIN:g}: the move would barely show. "
                            f"Use {STRENGTH_MIN:g} to "
                            f"{STRENGTH_MAX:g}.")
    return round(s, 3)


def _seconds_given(seconds) -> float:
    """0 or blank = not given (the beat's length). Anything else must be a number above 0, 30 at most."""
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
    text = re.sub(r"[\s_-]+", " ", hands.plain_word(focus, "centre")).strip()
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
    across, down = 0.5, 0.5
    if parts and parts <= {"left", "right", "top", "bottom", "centre", "center", "middle"} \
            and not {"left", "right"} <= parts and not {"top", "bottom"} <= parts:
        across = 0.0 if "left" in parts else 1.0 if "right" in parts else 0.5
        down = 0.0 if "top" in parts else 1.0 if "bottom" in parts else 0.5
        return across, down, text
    raise StudioRefused(f"focus should be one of {', '.join(FOCUS)} (or a number 0-1 across the picture), "
                        f"not '{focus}'.")


_TO = re.compile(r"\s+to\s+|\s*->\s*|\s*→\s*|\s+towards?\s+", re.I)


def check_travel(focus) -> tuple[tuple[float, float, str], tuple[float, float, str], str]:
    """travel's focus: 'left to right', 'top left to bottom right', '0.2 to 0.8'. Each side takes the
    same place words as focus. Blank = left to right."""
    text = " ".join(str(focus or "").split())
    if not text:
        text = "left to right"
    parts = _TO.split(text)
    if len(parts) != 2 or not all(p.strip() for p in parts):
        raise StudioRefused(f"travel needs where it starts and where it ends, in place words: focus='left to right' "
                            f"or 'top left to bottom right' (each side one of {', '.join(FOCUS)}, or 0-1), "
                            f"not '{focus}'.")
    try:
        a, b = check_focus(parts[0]), check_focus(parts[1])
    except StudioRefused:
        raise StudioRefused(f"travel's focus names places in the frame, not things in the picture: each side of "
                            f"'{text}' should be one of {', '.join(FOCUS)} (or 0-1). To start from something on the "
                            f"left of the picture, say 'left'.") from None
    if a[:2] == b[:2]:
        raise StudioRefused(f"travel starts and ends at the same place ('{text}'); name two places, like 'left to right'.")
    return a, b, f"{a[2]} to {b[2]}"


def travel_plan(width: int, height: int, out_w: int, out_h: int, start, end, strength: float) -> dict:
    """The crop, zoom, centers and offsets for a travel, and how much it is upscaled. Units are
    DepthFlow's: the picture spans x in [-aspect, aspect], y in [-1, 1]; the frame shows its own
    aspect times zoom. Past the picture the shader shows a MIRRORED copy, so the arithmetic keeps
    the frame TRAVEL_MARGIN inside the picture at both ends."""
    a = out_w / out_h
    # Always the output's shape first: shaderflow mirrors past the OUTPUT's aspect (iWantAspect), so a
    # landscape picture in a vertical frame only ever shows its middle 9:16, with a mirrored copy
    # beyond it.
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
        raise StudioRefused("This picture has no room to travel that way in this shape; try the other direction or "
                            "another shape.")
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


def crop_box(width: int, height: int, out_w: int, out_h: int, across: float, down: float) -> tuple[int, int, int, int]:
    """The part of the picture with the output's shape: as big as fits, placed by focus on the one
    axis that has room. (x, y, w, h) in the picture's pixels."""
    target = out_w / out_h
    if width / height > target + 1e-6:                    # wider than the frame: cut the sides
        w, h = max(1, min(width, round(height * target))), height
        return round((width - w) * across), 0, w, h
    w, h = width, max(1, min(height, round(width / target)))
    return 0, round((height - h) * down), w, h


def _focus_room(box, width: int, height: int) -> str:
    """Which way focus can move the crop; a pixel or two of rounding is no room at all."""
    if width - box[2] > 0.02 * width:
        return "across"
    if height - box[3] > 0.02 * height:
        return "down"
    return ""


# ── where a clip lands ─────────────────────────────────────────────────────

def destination(maker: str, song_folder: Path | None, label: str = "") -> tuple[Path, str, str]:
    """(folder, project name or '', a sentence on where it ends up). A song folder's shot goes to
    data/films/hf-<song>-camera/out/ only when media_tidy's strict rule names that same folder."""
    if song_folder is not None:
        key = song_names.norm_title(Path(song_folder).name)
        project = ("hf-" + key.replace(" ", "-") + "-" + SHOT_SUFFIX) if key else ""
        if project:
            from services import media_tidy        # lazily: a scheduled job's module
            if not project.startswith(media_tidy.FINISHED_PROJECT_PREFIXES):
                songs = media_tidy.song_folders(Path(VIDEOS), Path(VIDEOS) / media_tidy.FINISHED_VIDEOS_DIR.name)
                home = song_names.folder_for(songs, project=project, strict=True)
                if home is not None and _same(home, song_folder):
                    return (FILMS / project / "out", project,
                            f"{FILMS / project / 'out'} (stays in the house for a look); the 15-minute sweep "
                            f"copies it into its song folder {home} once it has sat still for two minutes. "
                            f"Nothing here writes to the media folder.")
        why = ("its folder's name isn't one the sweep can be sure of (two folders alike, or a name it skips)")
        return (hands._work_dir(maker) / "shots" / (film_door._slug(label or Path(song_folder).name) or "shots"), "",
                f"your studio work folder; it is NOT filed into the song folder by itself because {why}. "
                f"studio_tidy can file it.")
    return (hands._work_dir(maker) / "shots" / (film_door._slug(label) or "stills"), "",
            "your studio work folder; it stays in the house (no song was named, so no song folder).")


def _same(a, b) -> bool:
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return False


def _fresh_stem(folder: Path, stem: str) -> str:
    """A stem with no clip, record or depth map yet: stem, then stem_2, stem_3... (never overwrite)."""
    for n in range(1, 1000):
        name = stem if n == 1 else f"{stem}_{n}"
        if not any((folder / f"{name}{ext}").exists() or (folder / f".{name}.rendering.mp4").exists()
                   for ext in (".mp4", ".json", "_depth.png")):
            return name
    raise StudioRefused(f"{folder} already holds a thousand shots called {stem}.")


# ── reading the beat map (never writing it) ────────────────────────────────

def _read_beats(identity: str, song: str) -> dict:
    from services import studio_beats          # lazily: it imports studio_hands
    return studio_beats.beat_map_read(identity, song)


def _beat_times(beat: dict) -> tuple[float, float | None]:
    from services import studio_beats
    start = studio_beats.cell_time(beat["start"])[0]
    end = studio_beats.cell_time(beat["end"])[0] if beat.get("end") else None
    return start, end


def _frames_dir(read: dict) -> Path:
    folder = Path(read["folder"])
    return folder / "key_frames" if (folder / "key_frames").is_dir() else folder


def _pick_beat(read: dict, beat) -> dict:
    try:
        n = int(str(beat).strip())
    except (TypeError, ValueError):
        raise StudioRefused(f"beat should be a beat's number (1 to {read['count']}), not '{beat}'.") from None
    found = next((b for b in read["beats"] if b["n"] == n), None)
    if found is None:
        raise StudioRefused(f"The beat map for {read['song']} has beats 1 to {read['count']}; there is no beat {n}.")
    return found


def _beat_picture(read: dict, b: dict, picture: str) -> Path:
    frames = _frames_dir(read)
    if str(picture or "").strip():
        raw = str(picture).strip().strip('"')
        if not re.search(r"[\\/]", raw) and (frames / raw).is_file():
            return hands._readable(str(frames / raw), "picture")
        return hands._readable(raw, "picture")
    kf = b.get("key_frames") or []
    span = f"{b['start']} to {b['end'] or '?'}"
    if not kf:
        raise StudioRefused(f"Beat {b['n']} ({span}) has no key frame yet, so there is no picture to move. "
                            f"Give one with picture=, or ask the owner for the key frame.")
    if len(kf) > 1:
        names = "; ".join(kf)
        raise StudioRefused(f"Beat {b['n']} ({span}) has {len(kf)} key frames: {names}. Pick one with "
                            f"picture='{kf[0]}' (a name from that list is enough), or make one shot for each.")
    return hands._readable(str(frames / kf[0]), "picture")


# ── one shot, planned (no side effects) ────────────────────────────────────

def _picture_size(path: Path) -> tuple[int, int]:
    from PIL import Image
    try:
        with Image.open(path) as im:
            return im.size
    except OSError:
        raise StudioRefused(f"{path.name} isn't a picture I can open.") from None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def plan_one(maker: str, *, picture: Path, move: str, strength: float, seconds: float, shape: str,
             focus: tuple[float, float, str], folder: Path, stem: str, beat: dict | None = None,
             start: float | None = None, beat_end: float | None = None) -> dict:
    """Everything one clip needs, checked. Reads the picture's size and hash; writes nothing."""
    if picture.suffix.lower() not in STILL_EXT:
        raise StudioRefused(f"{picture.name} isn't a still (png, jpg or webp).")
    width, height = _picture_size(picture)
    if min(width, height) < MIN_SHORT_SIDE:
        raise StudioRefused(f"{picture.name} is {width}x{height}; a camera move needs at least {MIN_SHORT_SIDE} "
                            f"pixels on its short side.")
    out_w, out_h = hands.shape_size(shape)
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
                                f"{TRAVEL_SOFT_REFUSE:g}x it is too soft to be a shot. A {shape} frame can only travel "
                                f"inside the picture's own {shape} slice (past it DepthFlow shows a mirrored copy). "
                                f"Travel in landscape, or use another move for {shape}.")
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
                            + (", which is visibly softer." if scale >= 1.6 else "."))
        if room:
            notes.append(f"focus '{focus_words}' placed the {shape} crop {box[2]}x{box[3]} at x={box[0]}, y={box[1]} "
                         f"(it can only move {room}).")
        elif focus_words not in ("centre", "center", "middle"):
            notes.append(f"focus '{focus_words}' has no room to move here: the picture already has the {shape} shape.")
    stem = _fresh_stem(folder, stem)
    clip = folder / f"{stem}.mp4"
    item = {"maker": maker, "picture": str(picture), "picture_size": [width, height],
            "picture_sha256": _sha256(picture), "move": move, "strength": strength, "seconds": seconds,
            "shape": shape, "size": [out_w, out_h], "focus": focus_words, "crop": list(box),
            "clip": str(clip), "rendering": str(folder / f".{stem}.rendering.mp4"),
            "depth_png": str(folder / f"{stem}_depth.png"), "record": str(folder / f"{stem}.json"),
            "warnings": warnings, "notes": notes}
    if trip:
        item["travel"] = trip["travel"]
        item["upscale"] = scale
    if beat is not None:
        item["beat"] = {"n": beat["n"], "start": beat["start"], "end": beat["end"],
                        "heading": beat.get("heading", ""), "beat_words": beat.get("words", "")}
    if start is not None:
        item["shot"] = {"clip": str(clip), "start": round(start, 3), "end": round(start + seconds, 3)}
        if beat_end is not None and abs(start + seconds - beat_end) > 0.05:
            if start + seconds < beat_end:
                notes.append(f"The beat runs to {beat['end']}; this clip ends at {start + seconds:g} s, so the "
                             f"assembler shows the backdrop after it unless another shot follows.")
            else:
                notes.append(f"This clip runs {start + seconds - beat_end:g} s past the beat's end ({beat['end']}) "
                             f"into the next beat; shots can't overlap in music_video_assemble.")
    if move in LOOPING_MOVES:
        item["loops"] = LOOP_SENTENCE.format(move=move)
    return item


def _estimate_s(seconds: float, shape: str) -> int:
    """From the trial: ~5 s for python, torch and the depth estimate, then ~1.6 s of render per second
    of a 1080p landscape or vertical shot (square about 0.6 of that)."""
    per = 1.6 * (0.6 if shape == "square" else 1.0)
    return int(round(7 + per * seconds))


def plan_shot(identity: str, picture: str = "", move: str = "push_in", seconds=0, shape: str = "landscape",
              strength=1, song: str = "", beat=0, focus: str = "") -> dict:
    """shot_from_still's checks, in the order a companion would want to hear them. Writes nothing."""
    maker = hands._stamp(identity)
    move = check_move(move)
    strength = check_strength(strength)
    shape = hands.check_shape(shape)
    if move == "travel":
        focus_t = check_travel(focus)
    elif _TO.search(" ".join(str(focus or "").split()) or "x"):
        raise StudioRefused(f"A from-to focus ('{focus}') is for move='travel'; {move} takes one place.")
    else:
        focus_t = check_focus(focus)
    asked = _seconds_given(seconds)
    need_venv()
    has_beat = str(beat or "").strip() not in ("", "0")
    song = str(song or "").strip()
    if has_beat and not song:
        raise StudioRefused("beat= needs song= too: which song's beat map to read.")
    if has_beat:
        read = _read_beats(identity, song)
        b = _pick_beat(read, beat)
        pic = _beat_picture(read, b, picture)
        start, end = _beat_times(b)
        if end is None:
            raise StudioRefused(f"Beat {b['n']} has no end and the song's length isn't known, so I can't tell how "
                                f"long the shot is. Pass seconds=.")
        beat_len = round(end - start, 3)
        if beat_len <= 0:
            raise StudioRefused(f"Beat {b['n']} ends before it starts ({b['start']} to {b['end']}).")
        if not asked and beat_len > MAX_SECONDS:
            raise StudioRefused(f"Beat {b['n']} is {beat_len:g} s long. " + _too_long(beat_len)
                                + f" Or pass seconds= (30 or less) for a shorter clip that starts at {b['start']}.")
        secs = asked or beat_len
        folder, project, lands = destination(maker, Path(read["folder"]), read["song"])
        stem = f"{maker.lower()}_beat{b['n']:02d}_{move}" + ("" if shape == "landscape" else f"_{shape}")
        item = plan_one(maker, picture=pic, move=move, strength=strength, seconds=secs, shape=shape,
                        focus=focus_t, folder=folder, stem=stem, beat=b, start=start, beat_end=end)
        item["song"] = read["song"]
    else:
        if not str(picture or "").strip():
            raise StudioRefused("Give a picture (picture=<path>) with seconds=, or song= and beat=N to use the key "
                                "frame for that beat.")
        if not asked:
            raise StudioRefused(f"With a picture alone, say how long the shot is: seconds= (above 0, at most "
                                f"{MAX_SECONDS:g}; {PICTURE_ONLY_SECONDS_HINT} is a calm length).")
        pic = hands._readable(str(picture), "picture")
        home = None
        if song:
            home, _audio, _title = hands.find_home(song)
        folder, project, lands = destination(maker, home, song or pic.stem)
        stem = f"{maker.lower()}_{(film_door._slug(pic.stem) or 'still')[:40]}_{move}" + (
            "" if shape == "landscape" else f"_{shape}")
        item = plan_one(maker, picture=pic, move=move, strength=strength, seconds=asked, shape=shape,
                        focus=focus_t, folder=folder, stem=stem)
        if song:
            item["song"] = song
    item["project"] = project
    item["lands"] = lands
    return item


# ── the job ────────────────────────────────────────────────────────────────

README = """# {project}

Camera shots made from still key frames by `shot_from_still` / `shots_from_beats`
(services/studio_depth.py, DepthFlow + Depth Anything V2 Small). This is NOT a HyperFrames project:
the folder is named hf-<song>-{suffix} so the 15-minute sweep (services/media_tidy.py) files each
finished clip in out/ into the song folder by its existing rule. Beside each clip: its depth map
(*_depth.png, a plain 16-bit PNG) and its record (*.json: picture, move, strength, crop, timings).
While a clip renders it is a dot-name (.<name>.rendering.mp4), which the sweep never copies.
"""


def _reserve(item: dict, job_id: str) -> None:
    """Write the record now, so a second shot planned before this one renders takes the next name."""
    record = Path(item["record"])
    record.parent.mkdir(parents=True, exist_ok=True)
    if item.get("project"):
        readme = FILMS / item["project"] / "README.md"
        if not readme.exists():
            readme.write_text(README.format(project=item["project"], suffix=SHOT_SUFFIX), encoding="utf-8")
    row = {k: v for k, v in item.items() if k not in ("maker",)}
    row.update(status="queued", job_id=job_id, made_by=item["maker"],
               made_with="DepthFlow 1.0.1 (Tremeschin, AGPL-3.0, local, unmodified) + Depth Anything V2 Small "
                         f"(Apache-2.0, revision {MODEL_REVISION[:12]})")
    record.write_text(json.dumps(row, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def queue(maker: str, items: list[dict], *, title: str, label: str, _spawn=None) -> dict:
    job_id, stamp = film_door._new_job_id(maker)
    job_dir = film_door.JOBS / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    for item in items:
        _reserve(item, job_id)
    single = len(items) == 1
    out = items[0]["clip"] if single else str(job_dir / "made.json")
    plan = {"job_id": job_id, "made_by": maker, "items": items, "out": out}
    plan_file = job_dir / "shots_plan.json"
    plan_file.write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    projects = sorted({i["project"] for i in items if i.get("project")})
    job = {"job_id": job_id, "kind": "command", "made_by": maker, "title": title, "label": label,
           "heavy": True, "status": "queued", "created_at": stamp.isoformat(timespec="seconds"),
           "limit_s": JOB_LIMIT_S, "out": out,
           "steps": [{"cmd": [sys.executable, "-X", "utf8", "-m", "services.studio_depth", "run", str(plan_file)],
                      "cwd": str(ROOT)}],
           "note": "Takes the house's heavy lock (one heavy job at a time) and waits for any film render to finish."}
    if projects:
        job["project"] = projects[0]
    return film_door._hand_off(job, _spawn or hands._spawn_runner)


def _reply(item: dict) -> dict:
    out = {"clip": item["clip"], "depth_map": item["depth_png"], "record": item["record"],
           "look_hint": f"film_look(what='{item['clip']}')", "move": item["move"], "strength": item["strength"],
           "seconds": item["seconds"], "shape": item["shape"], "size": item["size"], "focus_used": item["focus"],
           "crop": item["crop"], "picture": item["picture"], "picture_size": item["picture_size"]}
    if item.get("shot"):
        out["shot"] = item["shot"]
    if item.get("beat"):
        out["beat"] = {k: item["beat"][k] for k in ("n", "start", "end", "heading")}
        out["beat_words"] = item["beat"]["beat_words"]
    if item.get("loops"):
        out["loops"] = item["loops"]
    if item.get("travel"):
        out["upscaled"] = item["upscale"]
    if item["warnings"]:
        out["warnings"] = item["warnings"]
    if item["notes"]:
        out["notes"] = item["notes"]
    return out


def shot_from_still(identity: str, picture: str = "", move: str = "push_in", seconds=0, shape: str = "landscape",
                    strength=1, song: str = "", beat=0, focus: str = "", *, _spawn=None) -> dict:
    item = plan_shot(identity, picture, move, seconds, shape, strength, song, beat, focus)
    what = (f"beat {item['beat']['n']} of {item['song']}" if item.get("beat") else Path(item["picture"]).name)
    job = queue(item["maker"], [item], title=f"camera shot: {what} ({item['move']})",
                label=f"camera shot ({what}, {item['move']})", _spawn=_spawn)
    reply = {"ok": True, "status": "queued", "job_id": job["job_id"], **_reply(item), "lands": item["lands"],
             "takes": (f"about {_estimate_s(item['seconds'], item['shape'])} s once it starts; it waits its turn "
                       f"behind a song timing, another heavy job or a film render."),
             "next_step": (f"The house wakes you when it lands (film_render_status(job_id='{job['job_id']}') says "
                           f"how it is going). Then {reply_look(item)}"
                           + (" and put shot into music_video_assemble(shots=[...])." if item.get("shot") else
                              ". To use it in music_video_assemble give it {clip, start, end} in seconds."))}
    if item.get("beat"):
        reply["note"] = ("beat_words are returned exactly as written in the beat map. They describe what "
                         "is seen at this moment, not text for the screen.")
    return reply


def reply_look(item: dict) -> str:
    return f"film_look(what='{item['clip']}') before anyone sees it"


# ── every beat at once ─────────────────────────────────────────────────────

def parse_moves(moves, beat_numbers: list[int]) -> dict[int, str]:
    """'' = the gentle rotation; one word = that move for every beat; '1 push_in, 2 slide_left, 6
    orbit' = those beats those moves, every other beat the rotation."""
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


def shots_from_beats(identity: str, song: str, moves: str = "", strength=1, shape: str = "landscape",
                     *, _spawn=None) -> dict:
    maker = hands._stamp(identity)
    strength = check_strength(strength)
    shape = hands.check_shape(shape)
    if not str(song or "").strip():
        raise StudioRefused("Name the song whose beat map to use.")
    need_venv()
    read = _read_beats(identity, song)
    numbers = [b["n"] for b in read["beats"]]
    if not numbers:
        raise StudioRefused(f"The beat map for {read['song']} has no beats yet.")
    chosen = parse_moves(moves, numbers)
    folder, project, lands = destination(maker, Path(read["folder"]), read["song"])
    items, skipped = [], []
    for b in read["beats"]:
        kf = b.get("key_frames") or []
        if not kf:
            skipped.append({"beat": b["n"], "why": "no key frame yet"})
            continue
        if len(kf) > 1:
            skipped.append({"beat": b["n"], "why": f"{len(kf)} key frames ({'; '.join(kf)}): pick one with "
                                                   f"shot_from_still(song, beat={b['n']}, picture=...)"})
            continue
        start, end = _beat_times(b)
        if end is None or end <= start:
            skipped.append({"beat": b["n"], "why": "no end I can read"})
            continue
        if end - start > MAX_SECONDS:
            skipped.append({"beat": b["n"], "why": f"{end - start:g} s is over the {MAX_SECONDS:g} s one shot holds: "
                                                   f"use shot_from_still with seconds="})
            continue
        stem = f"{maker.lower()}_beat{b['n']:02d}_{chosen[b['n']]}" + ("" if shape == "landscape" else f"_{shape}")
        try:
            item = plan_one(maker, picture=_beat_picture(read, b, ""), move=chosen[b["n"]], strength=strength,
                            seconds=round(end - start, 3), shape=shape,
                            focus=check_travel("") if chosen[b["n"]] == "travel" else check_focus(""), folder=folder,
                            stem=stem, beat=b, start=start, beat_end=end)
        except StudioRefused as exc:
            skipped.append({"beat": b["n"], "why": str(exc)})
            continue
        item["song"], item["project"], item["lands"] = read["song"], project, lands
        items.append(item)
    if not items:
        raise StudioRefused(f"Not one beat of {read['song']} has exactly one key frame and a length of 30 s or "
                            f"less, so nothing was started. Skipped: "
                            + "; ".join(f"beat {s['beat']}: {s['why']}" for s in skipped))
    job = queue(maker, items, title=f"camera shots: {read['song']} ({len(items)} beats)",
                label=f"camera shots for {read['song']} ({len(items)} beats; the list and every shot item is in "
                      f"this file)", _spawn=_spawn)
    total = sum(_estimate_s(i["seconds"], shape) for i in items)
    return {"ok": True, "status": "queued", "job_id": job["job_id"], "song": read["song"], "count": len(items),
            "clips": [_reply(i) for i in items], "shots": [i["shot"] for i in items], "skipped": skipped,
            "moves": {str(i["beat"]["n"]): i["move"] for i in items},
            "lands": lands,
            "takes": f"about {total // 60} min {total % 60} s once it starts ({len(items)} clips, one after another)",
            "next_step": (f"The house wakes you when all of them are done (film_render_status(job_id='{job['job_id']}')). "
                          f"Look at each with film_look before anyone sees it; shots is ready for "
                          f"music_video_assemble(shots=...) once they exist."),
            "note": ("beat_words in each clip are returned exactly as written in the beat map. They describe "
                     "what is seen then, not text for the screen.")}


# ── the runner (inside the house's job, under the heavy lock) ──────────────

def _renders_running(own: str = "") -> list[str]:
    """Film-door renders (Remotion or HyperFrames) running right now, by job id."""
    busy = []
    if not film_door.JOBS.is_dir():
        return busy
    cutoff = time.time() - RENDER_SEEN_S
    for job_file in film_door.JOBS.glob("*/job.json"):
        try:
            if job_file.stat().st_mtime < cutoff or job_file.parent.name == own:
                continue
            job = json.loads(job_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if job.get("status") != "rendering" or job.get("studio") not in film_door.STUDIOS \
                or job.get("kind") not in (None, "", "render"):
            continue
        try:
            pid = int((job_file.parent / "runner.pid").read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            continue
        if hands._pid_alive(pid):
            busy.append(job_file.parent.name)
    return busy


def _wait_for_renders(own: str, _sleep=time.sleep, _busy=None) -> None:
    deadline = time.monotonic() + RENDER_WAIT_S
    said = False
    while True:
        busy = (_busy or _renders_running)(own)
        if not busy:
            return
        if not said:
            print(f"[studio_depth] waiting for film render(s) to finish: {', '.join(busy)}", flush=True)
            said = True
        if time.monotonic() > deadline:
            print("[studio_depth] still rendering after two hours; going ahead", flush=True)
            return
        _sleep(15)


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
    return int(180 + 10 * float(seconds))


def run_plan(plan_path: str, *, _driver=None, _sleep=time.sleep, _busy=None) -> int:
    """One job: every clip in its own DepthFlow process, one after another. Returns 0 if any was made."""
    plan_path = Path(plan_path)
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    need_venv()
    check_box()
    _wait_for_renders(plan["job_id"], _sleep, _busy)
    env = depth_env()
    made, failed, depth_now = [], [], {}
    for i, item in enumerate(plan["items"], 1):
        clip, rendering, record = Path(item["clip"]), Path(item["rendering"]), Path(item["record"])
        row = json.loads(record.read_text(encoding="utf-8")) if record.is_file() else dict(item)
        if clip.exists():
            row.update(status="failed", error="the clip already exists; never overwritten")
            failed.append({"clip": str(clip), "why": row["error"]})
            record.write_text(json.dumps(row, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            continue
        rendering.unlink(missing_ok=True)
        depth_from = _cached_depth(clip.parent, item["picture_sha256"], depth_now)
        spec = {"image": item["picture"], "depth_png": item["depth_png"], "depth_from": depth_from,
                "weights": str(WEIGHTS), "out": str(rendering), "move": item["move"],
                "strength": item["strength"], "seconds": item["seconds"], "width": item["size"][0],
                "height": item["size"][1], "crop": item["crop"], "fps": FPS, "ssaa": SSAA,
                "base_zoom": BASE_ZOOM, "quality": QUALITY}
        if item.get("travel"):
            spec["travel"] = item["travel"]
        spec_path = plan_path.parent / f"spec_{i:02d}.json"
        spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"[studio_depth] clip {i}/{len(plan['items'])}: {clip.name}", flush=True)
        started = time.monotonic()
        code, said = (_driver or _run_driver)(driver_command(spec_path), env, str(CACHE), clip_limit(item["seconds"]))
        print(said[-4000:], flush=True)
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
    summary = {"job_id": plan["job_id"], "made": made, "failed": failed,
               "shots": [m["shot"] for m in made if m.get("shot")],
               "net_attempts": sum(int(m.get("net_attempts") or 0) for m in made)}
    if len(plan["items"]) > 1:
        Path(plan["out"]).write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print("[studio_depth] " + json.dumps({"made": len(made), "failed": len(failed)}), flush=True)
    return 0 if made else 1


# ── the tools ──────────────────────────────────────────────────────────────

def register(mcp) -> None:
    """Add this module's tools to the anam-context server (called by scripts/anam_context_mcp.py)."""
    import asyncio

    async def _call(fn, *args, refused: str = "Not started"):
        try:
            return await asyncio.to_thread(lambda: fn(*args))
        except StudioRefused as exc:
            raise ValueError(f"{refused}: {exc}") from None

    @mcp.tool(annotations={"readOnlyHint": False})
    async def shot_from_still(identity: str, picture: str = "", move: str = "push_in", seconds: float = 0,
                              shape: str = "landscape", strength: float = 1, song: str = "", beat: int = 0,
                              focus: str = "") -> dict:
        """MAKE A STILL MOVE: a key frame (or any picture) becomes a camera shot with real depth.

        Words we reach for: make this picture move, turn the key frame into a shot, push in on the
        painting, camera move on a still, parallax, depth shot, 2.5D, a camera move for beat 3,
        slide past the painting, orbit the picture, a moving shot from a key frame.
        Two ways in: picture + seconds (any still you may read), or song + beat=N: that beat's key
          frame from the song's beat map and its length (if it has several key frames you are told
          their names: add picture='<one of them>'). The beat map's words for that beat come back
          in beat_words.
        move: push_in, pull_back, slide_left, slide_right, rise, sink, orbit, breathe (orbit and
          breathe loop seamlessly), travel (a camera scan from one place to another, eased, with
          the near things dragging past the far: focus="left to right").
          strength 0.5-2 (default 1; above 2 is refused: it goes soft and smears). seconds: at most
          30 (0 = the beat's length). shape: landscape, square, vertical.
        focus: where the square or vertical crop sits: left, centre, right, top, bottom, top left...
          or a number 0-1 across the picture (0.6 = a little right of the middle). For travel, a
          from-to pair: focus="left to right" or "top left to bottom right". Travel crops in (about
          1.9x upscaled on a typical key frame, said in the reply) and is landscape or square only.
        A house job: it waits its turn (heavy lock, never beside a song timing or a render) and
        wakes you. The reply has the clip's path, its depth map, look_hint and shot ({clip, start,
        end}) for music_video_assemble. A song's shots go to data/films/hf-<song>-camera/out/ and
        the sweep files them into that song's folder. Never overwrites; never touches the song folder.
        """
        return await _call(globals()["shot_from_still"], identity, picture, move, seconds, shape, strength, song,
                           beat, focus)

    @mcp.tool(annotations={"readOnlyHint": False})
    async def shots_from_beats(identity: str, song: str, moves: str = "", strength: float = 1,
                               shape: str = "landscape") -> dict:
        """EVERY BEAT'S KEY FRAME INTO A CAMERA SHOT: one job for a whole song's beat map.

        Words we reach for: make shots for every beat, move all the key frames, camera moves for
        the whole song, a shot per beat, turn the beat map into clips.
        song: a few words of the title. Every beat of its beat map with exactly ONE key frame gets
          a clip as long as the beat; the rest are listed in skipped with why (no key frame,
          several, over 30 s).
        moves: blank = a gentle rotation by beat number (push_in, slide_right, pull_back,
          slide_left, breathe); one word = that move for all; or '1 push_in, 2 slide_left, 6 orbit'
          (beats not named get the rotation). strength 0.5-2. shape: landscape, square, vertical.
        One house job under the heavy lock (about 7 s plus 1.6 s per second of shot, each); it
        wakes you. shots in the reply is ready for music_video_assemble once the clips exist.
        """
        return await _call(globals()["shots_from_beats"], identity, song, moves, strength, shape)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "run":
        sys.exit(run_plan(sys.argv[2]))
    print("usage: python -m services.studio_depth run <shots_plan.json>", file=sys.stderr)
    sys.exit(2)
