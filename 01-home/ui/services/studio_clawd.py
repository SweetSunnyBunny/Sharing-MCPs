"""Clawd alive: the closet's Clawd acting with his own drawn animation (blinks, acted faces, his dances)."""

# ANAM GUIDE: CLAWD ALIVE (studio_clawd)
# What: Clawd, the little terracotta block from John Heibel's MIT kit ClaudeAnimationBase, ACTING instead
#   of being bounced as a flat cut-out: he blinks, his face changes with a squint, a take and a settle,
#   his arms move, and he dances one of the kit's own dances on the song's real beats. Two ways in:
#   - in figures= on lyric_video_start, a clawd figure with the word `alive`:
#       "clawd-happy alive dance right small"
#       "clawd alive bounce right from 0:20: happy, 0:41 excited, 1:10 sleepy"
#     (studio_figures reads the words; this module paints him; the lyric runner places the paint)
#   - clawd_clip(acting, song, seconds, shape, background): a short clip of him alone, draft by default.
#   Without `alive` nothing changes: the stills are bounced exactly as before.
# How: tools/clawd_alive_render.mjs (OUR driver) loads the kit's browser files read-only into its own
#   page in headless Chromium (every non-file request blocked, a scrubbed environment) and paints one
#   drawing per 1/12 s ("on twos", the kit's own boil rate), each TWICE (on white and on black) so the
#   real transparency can be solved per pixel (p5.brush can't paint on a transparent canvas). The drawings
#   are encoded as a VP9 WebM with alpha (yuva420p), which HyperFrames extracts frame by frame as PNG, so
#   seeking is exact (tested: 120 of 120 rendered frames matched a painted drawing; 8 of them one
#   drawing early, at the same place in every cycle).
# Beats: the kit only knows one bpm and an offset. We give it the song's median beat length as its bpm
#   and drive its clock from OUR beat list: song time t -> kit time tau, piecewise linear between the
#   song's real beats, so every song beat is exactly a whole kit beat (no drift at all at any beat, over
#   any length), and a bar starts on the song's first downbeat. What remains is the drawing grid: a beat
#   lands within half a drawing (1/24 s, about 1.25 video frames at 30 fps) of where it falls.
# Cost (measured on a laptop GPU): about 0.35-0.45 s of paint per drawing whatever his size
#   (p5.brush's watercolour fills, not pixels), so about 4.5-5.5 s of compute per second of Clawd; a
#   3-minute song is about 14-17 minutes of painting, in the background. Every painting is cached by a
#   hash of (kit commit, driver, acting, beats, size, fps) in data/studio/clawd_cache/, a .webm and a
#   .json saying what it is, so the same request is never painted twice. MAX_ALIVE_S caps one figure.
# Never: edits, installs or clones the kit; runs the kit's own scripts; passes house keys to node/Chrome;
#   paints inside a tool call that would block (lyric videos paint in their detached runner; clawd_clip
#   in its own). music_video_assemble refuses alive figures (it builds inside the call).
# Tests: tests/test_studio_clawd.py (no real paint).
# Credit: ClaudeAnimationBase (c) 2026 John Heibel, MIT, commit 0ac8bf2
#   (github.com/JohnHeibel/ClaudeAnimationBase). This module only reads its files; it is not bundled.
# Paths: ANAM_CLAWD_KIT (the kit's clone), ANAM_CLAWD_PLAYWRIGHT (a playwright package folder) and
#   ANAM_CLAWD_CHROME (a Chromium chrome.exe) override the defaults below.

from __future__ import annotations

import bisect
import difflib
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import subprocess
from datetime import datetime
from pathlib import Path

from config import DATA_DIR
from services import film_door
from services import studio_hands as hands
from services.studio_hands import StudioRefused

ROOT = Path(__file__).resolve().parents[1]
KIT_DIR: Path = Path(os.getenv("ANAM_CLAWD_KIT") or (Path.home() / "ClaudeAnimationBase"))
DRIVER: Path = ROOT / "tools" / "clawd_alive_render.mjs"
CACHE: Path = DATA_DIR / "studio" / "clawd_cache"
# Defaults: the playwright that a global `npm i -g @playwright/mcp` installs, and its Chromium build.
PLAYWRIGHT_DIR = Path(os.getenv("ANAM_CLAWD_PLAYWRIGHT") or
                      (Path(os.getenv("APPDATA", "")) / "npm" / "node_modules" / "@playwright" / "mcp"
                       / "node_modules" / "playwright"))
CHROME = Path(os.getenv("ANAM_CLAWD_CHROME") or
              (Path(os.getenv("LOCALAPPDATA", "")) / "ms-playwright" / "chromium-1243" / "chrome-win64" / "chrome.exe"))
_KIT_NEEDS = ("src/clawd.js", "src/core.js", "node_modules/p5/lib/p5.min.js", "node_modules/p5.brush/dist/p5.brush.js")
_ENV_KEEP = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA", "SYSTEMDRIVE",
             "COMSPEC", "PATHEXT", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE")

FPS = 12                     # drawings a second: "on twos", the kit's own boil rate
SHOW_AT = 0.3                # HyperFrames shows drawing j from about (j - 0.2)/12 to (j + 0.8)/12 (measured);
                             # painting it for (j + 0.3)/12 centres the error on zero
WORKERS = 3                  # pages painting at once (3 was the fastest of 1, 3, 5 on this machine)
MAX_ALIVE_S = 300.0          # one alive figure paints at most 5 minutes (about 25 minutes of work)
CLIP_MAX_S = 60.0
SECONDS_PER_DRAWING = 0.45   # measured paint cost, for the estimate the maker is told
BODY_PER_SIZE = 0.05         # u = this x size share x frame height: his body (10u) as wide as the still's
ALIVE_WORD = "alive"

# The kit's names, as typed in its source. Read from src/clawd.js as TEXT at import (never executed here);
# these are the names the kit had at commit 0ac8bf2 and stand in when the kit isn't on this machine.
# tests/test_studio_clawd.py fails when the kit's file names one that is not here.
_EMOTIONS_0AC8BF2 = ("neutral", "happy", "excited", "laugh", "love", "shy", "proud", "smug", "relieved", "sad",
                     "cry", "angry", "furious", "scared", "surprised", "confused", "thinking", "idea", "determined",
                     "sleepy", "bored", "nervous", "suspicious", "disgusted", "dizzy", "cool", "starstruck", "ko",
                     "playful", "mischief", "hopeful")
_STYLES_0AC8BF2 = ("bounce", "hop", "roof", "sway", "spin", "wave", "walk", "run", "idle", "stomp", "shimmy", "mix")


def _kit_text(rel: str) -> str:
    try:
        return (KIT_DIR / rel).read_text(encoding="utf-8")
    except OSError:
        return ""


def kit_emotions(text: str | None = None) -> tuple[str, ...]:
    """The emotion names in the kit's EMO table (src/clawd.js), read as text."""
    src = _kit_text("src/clawd.js") if text is None else text
    m = re.search(r"^const EMO = \{(.*?)^\};", src, re.S | re.M)
    if not m:
        return ()
    return tuple(re.findall(r"^\s{2}([a-z]+):\s*\{", m.group(1), re.M))


def kit_styles(text: str | None = None) -> tuple[str, ...]:
    """The dance styles of the kit's move() (src/clawd.js): every `case 'x':` in it, plus mix."""
    src = _kit_text("src/clawd.js") if text is None else text
    m = re.search(r"^function move\(style.*?^\}", src, re.S | re.M)
    if not m:
        return ()
    names = re.findall(r"case '([a-z]+)':", m.group(0))
    if "style === 'mix'" in m.group(0):
        names.append("mix")
    return tuple(names)


CLAWD_EMOTIONS: tuple[str, ...] = kit_emotions() or _EMOTIONS_0AC8BF2
CLAWD_STYLES: tuple[str, ...] = kit_styles() or _STYLES_0AC8BF2
# The move words an alive Clawd takes: the kit's own dances by name, and the closet's words that mean one.
ALIVE_MOVES: dict[str, str] = {**{s: s for s in CLAWD_STYLES}, "dance": "mix", "still": "idle"}
_MOVE_SAY = {"mix": "changes dance every two bars", "idle": "stands and breathes on the beat",
             "walk": "walks back and forth across his spot", "run": "runs back and forth across his spot"}

ALIVE_EXAMPLE = '"clawd alive dance right small from 0:20: happy, 0:41 excited, 1:10 sleepy"'
ACTING_EXAMPLE = '"bounce: happy, 0:03 surprised, 0:05 love"'


# ── the kit ────────────────────────────────────────────────────────────────

def kit_commit() -> str:
    """The kit's commit, read from its .git folder as text (git is never run)."""
    git = KIT_DIR / ".git"
    try:
        head = (git / "HEAD").read_text(encoding="ascii").strip()
        if head.startswith("ref: "):
            ref = head[5:]
            p = git / ref
            if p.is_file():
                return p.read_text(encoding="ascii").strip()
            for line in (git / "packed-refs").read_text(encoding="ascii").splitlines():
                if line.endswith(" " + ref):
                    return line.split()[0]
            return "unknown"
        return head
    except OSError:
        return "unknown"


def need_kit() -> None:
    """Refuse plainly when the kit, its node_modules, our driver or the browser isn't here."""
    missing = [rel for rel in _KIT_NEEDS if not (KIT_DIR / rel).is_file()]
    if missing:
        what = "its node_modules" if all(m.startswith("node_modules") for m in missing) else ", ".join(missing)
        raise StudioRefused(f"Clawd can't come alive: the animation kit (ClaudeAnimationBase) isn't ready at "
                            f"{KIT_DIR} ({what} missing). It should be a clone of "
                            f"github.com/JohnHeibel/ClaudeAnimationBase with `npm ci --ignore-scripts` run inside; "
                            f"the house never clones or installs it by itself. The stills still work: leave out "
                            f"'{ALIVE_WORD}' and clawd-happy bounces as a picture.")
    if not DRIVER.is_file():
        raise StudioRefused(f"Clawd can't come alive: the house's driver {DRIVER} is missing. The stills still work.")
    if not (PLAYWRIGHT_DIR / "package.json").is_file() or not CHROME.is_file():
        raise StudioRefused(f"Clawd can't come alive: the headless browser isn't where the driver looks "
                            f"({PLAYWRIGHT_DIR} and {CHROME}). The stills still work.")
    if not shutil.which("node"):
        raise StudioRefused("Clawd can't come alive: node isn't on this machine's PATH. The stills still work.")


# ── the words ──────────────────────────────────────────────────────────────

def split_acting(text: str) -> tuple[str, str | None]:
    """'clawd alive bounce right from 0:20: happy, 0:41 excited' -> ('clawd alive bounce right from 0:20',
    'happy, 0:41 excited'). The acting starts after the first word that ends in a colon (or a lone colon);
    a time like 0:41 is never the break because it doesn't END in one."""
    toks = str(text).split()
    for i, tok in enumerate(toks):
        if tok.endswith(":"):
            head = toks[:i] + ([tok[:-1]] if tok[:-1] else [])
            return " ".join(head), " ".join(toks[i + 1:])
    return " ".join(toks), None


def check_emotion(word: str, example: str = ALIVE_EXAMPLE) -> str:
    w = str(word or "").strip().lower()
    if w in CLAWD_EMOTIONS:
        return w
    near = difflib.get_close_matches(w, CLAWD_EMOTIONS, n=2, cutoff=0.6)
    raise StudioRefused(f"Clawd has no emotion called '{word}'" + (f" (did you mean {' or '.join(near)}?)" if near else "")
                        + f". His emotions are: {', '.join(CLAWD_EMOTIONS)}. For example {example}.")


def check_alive_move(word, example: str = ALIVE_EXAMPLE) -> str:
    """A move word -> the kit's dance style ('dance' -> mix, 'still' -> idle)."""
    w = hands.plain_word(word, "bounce")
    if w not in ALIVE_MOVES:
        raise StudioRefused(f"An alive Clawd's move should be one of {', '.join(ALIVE_MOVES)}, not '{word}'. "
                            f"For example {example}.")
    return ALIVE_MOVES[w]


def parse_acting(text, *, example: str = ALIVE_EXAMPLE, what: str = "time") -> list[list]:
    """'happy, 0:41 excited, 1:10 sleepy' -> [[None, 'happy'], [41.0, 'excited'], [70.0, 'sleepy']].
    The first emotion may have no time (it starts when he arrives); every later one needs one, later than
    the one before. 'at' is allowed (at 0:41 excited, or excited at 0:41)."""
    raw = str(text or "").strip()
    if not raw:
        raise StudioRefused(f"After the colon come his emotions, like 'happy, 0:41 excited'. For example {example}.")
    parts = [p.strip() for p in re.split(r"[,;]|\bthen\b", raw) if p.strip()]
    keys: list[list] = []
    for n, part in enumerate(parts):
        toks = [t for t in part.split() if t.lower() != "at"]
        if len(toks) == 1:
            t, emo = None, toks[0]
        elif len(toks) == 2:
            a, b = toks
            if re.match(r"^[\d:.]+s?$", a):
                t, emo = a, b
            elif re.match(r"^[\d:.]+s?$", b):
                t, emo = b, a
            else:
                raise StudioRefused(f"I can't read '{part}' in Clawd's acting: each part is one emotion with a "
                                    f"time before it, like '0:41 excited'. For example {example}.")
        else:
            raise StudioRefused(f"I can't read '{part}' in Clawd's acting: each part is one emotion with a time "
                                f"before it, like '0:41 excited', separated by commas. For example {example}.")
        emo = check_emotion(emo, example)
        when = None
        if t is not None:
            try:
                when = hands.parse_clock(t, what)
            except StudioRefused as exc:
                raise StudioRefused(f"{exc} For example {example}.") from None
        if when is None and n > 0:
            raise StudioRefused(f"'{emo}' needs a time before it (only the first emotion can go without one), like "
                                f"'0:41 {emo}'. For example {example}.")
        if keys and when is not None and keys[-1][0] is not None and when <= keys[-1][0]:
            raise StudioRefused(f"Clawd's emotions go in order of time: {hands.clock_tenths(when)} {emo} comes "
                                f"before (or with) the one before it. For example {example}.")
        keys.append([when, emo])
    return keys


# What a clawd still's pose means when he comes alive with no emotions given.
_POSE_ACTS = {"idle": {"emotion": "neutral", "move": "idle"},
              "wave": {"emotion": "happy", "wave": True},
              "view-q": {"emotion": "neutral", "view": "q"}, "view-side": {"emotion": "neutral", "view": "side"},
              "view-qback": {"emotion": "neutral", "view": "qback"}, "view-back": {"emotion": "neutral", "view": "back"},
              "hat-party": {"emotion": "neutral", "hat": "party"}, "hat-crown": {"emotion": "neutral", "hat": "crown"},
              "hat-beanie": {"emotion": "neutral", "hat": "beanie"}}


def alive_figure(name) -> dict:
    """An alive figure's name -> {who, pose, name, file}. Only clawd: 'clawd', 'clawd-happy', any of his
    emotions (even suspicious, which has no still) or the closet's extras (idle, wave, view-q, hat-party...)."""
    raw = re.sub(r"[\s_]+", "-", str(name or "").strip().lower()).strip("-")
    if raw != "clawd" and not raw.startswith("clawd-"):
        who = raw.split("-")[0] or str(name)
        raise StudioRefused(f"Only Clawd can come alive (the kit draws him in code); '{who}' is a cut-out picture. "
                            f"Leave out '{ALIVE_WORD}', or use clawd: {ALIVE_EXAMPLE}.")
    pose = raw[6:]
    if pose and pose not in CLAWD_EMOTIONS and pose not in _POSE_ACTS:
        near = difflib.get_close_matches(pose, list(CLAWD_EMOTIONS) + list(_POSE_ACTS), n=2, cutoff=0.6)
        raise StudioRefused(f"An alive Clawd's name is clawd or clawd-<emotion>, and '{pose}' isn't one"
                            + (f" (did you mean {' or '.join('clawd-' + x for x in near)}?)" if near else "")
                            + f". For example {ALIVE_EXAMPLE}.")
    return {"who": "clawd", "pose": pose or "neutral", "name": raw, "file": ""}


def pose_acting(pose: str) -> dict:
    """A clawd pose name -> what he does alive: its emotion, and a view, hat or wave if the pose is one."""
    pose = str(pose or "").strip().lower()
    if pose in CLAWD_EMOTIONS:
        return {"emotion": pose}
    return dict(_POSE_ACTS.get(pose, {"emotion": "neutral"}))


# ── his box (in body units u) ──────────────────────────────────────────────

BOTTOM_U = 1.4               # under his feet: the kit's soft floor shadow
_WIDE = {"sway": 12.0, "shimmy": 10.0, "mix": 12.0, "walk": 13.0, "run": 15.0}
_PACE = {"walk": (4.0, 8), "run": (6.0, 4)}           # half the walk across his spot (u), beats each way
_HIGH = {"hop", "mix"}
_HIGH_EMOTIONS = {"excited", "starstruck", "idea", "furious"}


def box_units(style: str, emotions) -> dict:
    """His painted box in body units: half its width, how far above and below his feet. Generous enough
    for every frame of that dance with those emotions (hearts, steam, a bulb, a hop): the driver reports
    any frame that still touches an edge."""
    half = _WIDE.get(style, 9.0)
    top = 15.0 + (2.5 if style in _HIGH or set(emotions) & _HIGH_EMOTIONS else 0.0)
    return {"half": half, "top": top, "bottom": BOTTOM_U}


def box_aspect(units: dict) -> float:
    return round(2 * units["half"] / (units["top"] + units["bottom"]), 4)


def alive_fields(alive: dict, size_share: float) -> dict:
    """The layout fields an alive figure carries (studio_figures.layout reads them): its picture's aspect,
    its feet in the middle, its whole reach is its box (the motion is inside the picture), and the box's
    height as a share of the frame so his BODY is as wide as a still clawd at the same size word."""
    units = box_units(alive["style"], [k[1] for k in alive["keys"]])
    tall = units["top"] + units["bottom"]
    aspect = box_aspect(units)
    return {"aspect": aspect, "feet_x": 0.5, "height_share": round(tall * BODY_PER_SIZE * size_share, 4),
            "reach": {"left": aspect / 2, "right": aspect / 2, "up": 1.0, "down": 0.0}, "units": units}


# ── the song's beats -> the kit's clock ───────────────────────────────────

def kit_clock(beats, downbeats=None) -> dict:
    """The kit's tempo (bpm, offset) and the map from song time to kit time.

    bpm is the song's median beat; kit time runs piecewise-linearly between the song's REAL beats, so beat k
    of the song is exactly kit beat k + c, at every beat of the song (no drift, however long). c puts the
    first downbeat on a bar (a multiple of 4) and keeps every beat number from the song's start on at zero
    or above (the kit's 'mix' indexes a list with it). Past the ends the nearest beat gap carries on."""
    b = sorted({round(float(x), 4) for x in (beats or [])})
    if len(b) < 4:
        step = 60.0 / 100.0
        b = [0.5 + k * step for k in range(int(3600 / step))]
        downbeats = b[::4]
    gaps = [y - x for x, y in zip(b, b[1:]) if y > x]
    beat_len = statistics.median(gaps)
    downs = sorted(float(d) for d in (downbeats or []))
    j = next((k for k, x in enumerate(b) if any(abs(x - d) < 0.06 for d in downs)), 0)
    c = (4 - j % 4) % 4
    first = c - b[0] / (b[1] - b[0])                   # the beat number at song time 0
    if first < 0:
        c += 8 * math.ceil(-first / 8)
    offset = b[0] - c * beat_len
    return {"bpm": round(60.0 / beat_len, 6), "offset": round(offset, 6), "beat": beat_len, "beats": b, "c": c}


def song_to_kit(clock: dict, t: float) -> float:
    """Song time -> kit time: OFF + (song beat position) x BEAT."""
    b, c, beat = clock["beats"], clock["c"], clock["beat"]
    k = bisect.bisect_right(b, t) - 1
    if k < 0:
        pos = (t - b[0]) / (b[1] - b[0])
    elif k >= len(b) - 1:
        pos = len(b) - 1 + (t - b[-1]) / (b[-1] - b[-2])
    else:
        pos = k + (t - b[k]) / (b[k + 1] - b[k])
    return round(clock["offset"] + (pos + c) * beat, 5)


def drawing_times(start: float, seconds: float, fps: int = FPS) -> list[float]:
    """Song times of the drawings of a stretch: drawing j is shown from about (j - 0.2)/fps to (j + 0.8)/fps
    of the stretch, so it is painted for (j + SHOW_AT)/fps."""
    n = max(1, int(math.ceil(seconds * fps - 1e-6)))
    return [round(start + (j + SHOW_AT) / fps, 5) for j in range(n)]


def worst_drift(clock: dict, start: float, seconds: float, fps: int = FPS) -> float:
    """How far (s) a song beat in the stretch is from the drawing that shows it: the mapping itself is exact at
    every beat, so this is only the drawing grid (at most half a drawing)."""
    worst = 0.0
    for beat in clock["beats"]:
        if start <= beat <= start + seconds:
            j = round((beat - start) * fps - SHOW_AT)
            shown = start + (j + SHOW_AT) / fps
            worst = max(worst, abs(shown - beat))
    return round(worst, 4)


def acting_from(keys, start: float) -> list[list]:
    """Emotion keys (song times, the first maybe None) as he is on screen from `start`: None means start, an
    emotion keyed at or before start is where he begins (the latest such one wins), the rest follow in order."""
    out: list[list] = []
    for t, emo in keys:
        when = start if t is None else max(float(t), start)
        if out and when <= start + 1e-6:
            out[-1] = [start, emo]
        else:
            out.append([round(when, 4), emo])
    return out or [[start, "neutral"]]


# ── painting ───────────────────────────────────────────────────────────────

def paint_job(*, alive: dict, start: float, seconds: float, clock: dict, u: float, fps: int = FPS) -> dict:
    """The driver's job (everything but where it goes): box, tempo, one kit time per drawing, the acting."""
    units = box_units(alive["style"], [k[1] for k in alive["keys"]])
    even = lambda v: max(2, int(round(v / 2.0)) * 2)
    width, height = even(2 * units["half"] * u), even((units["top"] + units["bottom"]) * u)
    keys = []
    for when, emo in acting_from(alive["keys"], start):
        keys.append([song_to_kit(clock, when), emo])
    style = alive["style"]
    pace, pace_beats = _PACE.get(style, (0.0, 8))
    job = {"kit": str(KIT_DIR).replace("\\", "/"), "kit_commit": kit_commit(),
           "playwright": str(PLAYWRIGHT_DIR).replace("\\", "/"), "chrome": str(CHROME).replace("\\", "/"),
           "fps": fps, "u": round(float(u), 3), "width": width, "height": height,
           "gx": width / 2, "gy": round(units["top"] * u, 2), "bpm": clock["bpm"], "offset": clock["offset"],
           "duration": round(seconds, 3), "taus": [song_to_kit(clock, t) for t in drawing_times(start, seconds, fps)],
           "keys": keys, "style": style,
           "pace": pace, "pace_beats": pace_beats, "seed": int(alive.get("seed") or 0),
           "view": alive.get("view"), "hat": alive.get("hat"), "wave": bool(alive.get("wave")),
           "workers": WORKERS, "crf": 30}
    return job


def _driver_hash() -> str:
    try:
        return hashlib.sha256(DRIVER.read_bytes()).hexdigest()[:12]
    except OSError:
        return "none"


def cache_key(job: dict) -> str:
    """Same kit, driver, acting, beats (the kit times), size and fps -> same key -> painted once."""
    keep = {k: job[k] for k in ("kit_commit", "fps", "u", "width", "height", "gx", "gy", "bpm", "offset", "taus",
                                "keys", "style", "pace", "pace_beats", "seed", "view", "hat", "wave", "crf")}
    keep["driver"] = _driver_hash()
    return hashlib.sha256(json.dumps(keep, sort_keys=True).encode("utf-8")).hexdigest()[:20]


def _scrubbed_env() -> dict:
    """PATH and what Windows, Chrome and ffmpeg need. None of the house's keys."""
    return {k: os.environ[k] for k in _ENV_KEEP if k in os.environ}


def estimate_s(seconds: float, fps: int = FPS) -> float:
    return round(seconds * fps * SECONDS_PER_DRAWING + 15, 1)


def paint(job: dict, what: str, *, _run=None, log: Path | None = None) -> dict:
    """Paint (or find in the cache) one acting. Returns the sidecar: {webm, json, key, cached, ...}."""
    CACHE.mkdir(parents=True, exist_ok=True)
    key = cache_key(job)
    webm, side = CACHE / f"{key}.webm", CACHE / f"{key}.json"
    if webm.is_file() and webm.stat().st_size > 0 and side.is_file():
        info = json.loads(side.read_text(encoding="utf-8"))
        info.update(webm=str(webm), json=str(side), key=key, cached=True)
        return info
    need_kit()
    job = dict(job, out=str(webm), frames_dir=str(CACHE / f"{key}.frames"))
    job_file = CACHE / f"{key}.job.json"
    job_file.write_text(json.dumps(job), encoding="utf-8")
    limit = int(len(job["taus"]) * 4 + 600)
    try:
        proc = (_run or subprocess.run)(["node", str(DRIVER), f"--job={job_file}"], env=_scrubbed_env(),
                                        cwd=str(CACHE), capture_output=True, text=True, timeout=limit)
    except subprocess.TimeoutExpired:
        raise StudioRefused(f"Painting Clawd ran past {limit} s and was stopped; the drawings so far are kept in "
                            f"{job['frames_dir']} and the next try carries on from them.") from None
    if log is not None:
        try:
            with open(log, "a", encoding="utf-8") as fh:
                fh.write(f"\n[studio_clawd] {what}\n{(proc.stderr or '')[-3000:]}\n{(proc.stdout or '')[-2000:]}\n")
        except OSError:
            pass
    said = {}
    for line in reversed((proc.stdout or "").strip().splitlines()):
        try:
            said = json.loads(line)
            break
        except ValueError:
            continue
    if proc.returncode != 0 or not said.get("ok") or not webm.is_file():
        raise StudioRefused(f"Painting Clawd failed: {said.get('error') or (proc.stderr or '').strip()[-400:] or 'no output'}")
    info = {"what": what, "made_at": datetime.now().isoformat(timespec="seconds"),
            "kit": "ClaudeAnimationBase (c) 2026 John Heibel, MIT", "kit_commit": job["kit_commit"],
            "seconds": job["duration"], "fps": job["fps"], "drawings": said.get("drawings"), "u": job["u"],
            "box": [job["width"], job["height"]], "feet": [job["gx"], job["gy"]], "style": job["style"],
            "keys_kit_time": job["keys"], "bpm": job["bpm"], "offset": job["offset"],
            "ms_per_drawing": said.get("ms_per_drawing"), "seconds_painting": said.get("seconds_total"),
            "renderer": said.get("renderer"), "edge_frames": said.get("edge_frames"),
            "bytes": webm.stat().st_size}
    side.write_text(json.dumps(info, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    job_file.unlink(missing_ok=True)
    info.update(webm=str(webm), json=str(side), key=key, cached=False)
    return info


# ── an alive figure in a video ─────────────────────────────────────────────

def alive_row(item: dict, fig: dict, n: int, total: float | None, size_share: float) -> dict:
    """figures= words for an alive Clawd -> the row studio_figures carries (checked, nothing painted)."""
    if fig["who"] != "clawd":
        raise StudioRefused(f"Only Clawd can come alive (the kit draws him in code); {fig['name']} is a cut-out "
                            f"picture. Leave out '{ALIVE_WORD}' for that figure, or use clawd: {ALIVE_EXAMPLE}.")
    if item.get("then") or item.get("then_move") or item.get("at") is not None:
        raise StudioRefused(f"An alive Clawd changes with emotions after a colon, not with 'then'. "
                            f"For example {ALIVE_EXAMPLE}.")
    need_kit()
    acts = pose_acting(fig["pose"])
    move_word = item.get("move") or acts.get("move") or "bounce"
    style = check_alive_move(move_word)
    if item.get("acting") is not None:
        keys = parse_acting(item["acting"])
    else:
        keys = [[None, acts["emotion"]]]
    start = item.get("from_s") or 0.0
    end = item.get("to_s") if item.get("to_s") is not None else total
    for t, emo in keys:
        if t is not None and total is not None and t >= total:
            raise StudioRefused(f"Clawd's {emo} at {hands.clock_tenths(t)} is past the end of the song "
                                f"({hands.clock_tenths(total)}).")
        if t is not None and item.get("to_s") is not None and t >= item["to_s"]:
            raise StudioRefused(f"Clawd's {emo} at {hands.clock_tenths(t)} comes after he has gone.")
    if keys[0][0] is not None:
        keys.insert(0, [None, "neutral"])        # before his first timed emotion he is plain (acting_from trims it)
    if end is not None and end - start > MAX_ALIVE_S:
        raise StudioRefused(f"An alive Clawd paints at most {MAX_ALIVE_S / 60:g} minutes (about "
                            f"{MAX_ALIVE_S * FPS * SECONDS_PER_DRAWING / 60:.0f} minutes of painting); this one would be "
                            f"{(end - start) / 60:.1f}. Give him 'from' and 'to' times, like {ALIVE_EXAMPLE}.")
    alive = {"style": style, "move_word": hands.plain_word(move_word), "keys": keys, "seed": n,
             "view": acts.get("view"), "hat": acts.get("hat"), "wave": bool(acts.get("wave"))}
    return {"alive": alive, **alive_fields(alive, size_share)}


def place_alive(rows: list[dict], boxes: list[dict], *, seconds: float, beats, downbeats, arrive: float,
                assets: Path, log: Path | None = None, _paint=None) -> list[dict]:
    """Paint every alive row (or take it from the cache) at the size its layout box gives, copy the WebM into
    the project's assets/, and say where: row['video'], row['video_start'], row['video_dur']."""
    clock = kit_clock(beats, downbeats)
    out = []
    for n, (row, box) in enumerate(zip(rows, boxes)):
        row = dict(row)
        if row.get("alive"):
            alive = row["alive"]
            start = float(row["from"]) if row.get("from") is not None else float(arrive)
            end = float(row["to"]) if row.get("to") is not None else float(seconds)
            units = box_units(alive["style"], [k[1] for k in alive["keys"]])
            u = box["height"] / (units["top"] + units["bottom"])
            job = paint_job(alive=alive, start=start, seconds=end - start, clock=clock, u=u)
            what = (f"{row.get('figure')} alive, {alive['move_word']}, "
                    + ", ".join(f"{hands.clock_tenths(t if t is not None else start)} {e}" for t, e in alive["keys"])
                    + f", {hands.clock_tenths(start)}-{hands.clock_tenths(end)} of the song")
            info = (_paint or paint)(job, what, log=log)
            name = f"figure_{n + 1}_alive_{info['key'][:10]}.webm"
            if not (assets / name).is_file():
                shutil.copy2(info["webm"], assets / name)
            row.update(video=f"assets/{name}", video_start=round(start, 3), video_dur=round(end - start, 3),
                       painted=info, drift_s=worst_drift(clock, start, end - start))
        out.append(row)
    return out


# ── clawd_clip: Clawd alone, acting, a few seconds ─────────────────────────

def _clip_words(acting: str) -> tuple[dict, list[list]]:
    """'bounce: happy, 0:03 surprised, 0:05 love' (or 'clawd-love alive sway: ...', or just 'happy, 0:03 love')
    -> ({move, pose}, keys)."""
    head, act = split_acting(acting)
    if act is None:
        head, act = "", head
    words = {"move": None, "pose": None}
    for tok in head.replace(",", " ").split():
        w = tok.lower()
        if w == ALIVE_WORD:
            continue
        if w.startswith("clawd"):
            words["pose"] = w[6:] if w.startswith("clawd-") else None
            continue
        if words["move"] is None and hands.plain_word(w) in ALIVE_MOVES:
            words["move"] = w
            continue
        raise StudioRefused(f"I don't know '{tok}' before the colon in Clawd's acting: that is where his dance goes "
                            f"({', '.join(ALIVE_MOVES)}). For example {ACTING_EXAMPLE}.")
    keys = parse_acting(act, example=ACTING_EXAMPLE) if act.strip() else []
    return words, keys


def _clip_project(first: str, move: str, shape: str) -> Path:
    base = f"hf-clawd-{first}-{move}" + ("" if shape == "square" else f"-{shape}")
    base = re.sub(r"[^a-z0-9-]+", "-", base.lower())[:58].rstrip("-")
    for k in range(1, 200):
        name = base if k == 1 else f"{base}-{k}"
        if not (film_door.FILMS / name).exists():
            return film_door.FILMS / name
    raise StudioRefused("There are too many clips of Clawd like that already; tidy some first.")


def clawd_clip(identity: str, acting: str, song: str = "", seconds: float = 8, shape: str = "square",
               background: str = "", draft: bool = True, *, _spawn=None) -> dict:
    """Build the clip's page and hand the painting and the render to a detached runner. Returns at once."""
    from services import studio_figures as figs
    maker = hands._stamp(identity)
    need_kit()
    try:
        film_door._need_hyperframes()
    except film_door.FilmRefused as exc:
        raise StudioRefused(str(exc)) from None
    shape = hands.check_shape(shape)
    try:
        seconds = float(seconds)
    except (TypeError, ValueError):
        raise StudioRefused(f"seconds should be a number, like 8, not '{seconds}'.") from None
    if not (2 <= seconds <= CLIP_MAX_S):
        raise StudioRefused(f"seconds should be between 2 and {CLIP_MAX_S:g}, not {seconds:g}.")
    words, keys = _clip_words(acting)
    acts = pose_acting(words["pose"] or "")
    if not keys:
        keys = [[None, acts["emotion"]]]
    for t, emo in keys:
        if t is not None and t >= seconds:
            raise StudioRefused(f"Clawd's {emo} at {t:g} s is past the end of a {seconds:g}-second clip (times in "
                                f"clawd_clip count from the clip's start). For example {ACTING_EXAMPLE}.")
    if keys[0][0] is not None:
        keys.insert(0, [None, "neutral"])
    move_word = words["move"] or acts.get("move") or "bounce"
    style = check_alive_move(move_word, ACTING_EXAMPLE)
    bg = ""
    if str(background or "").strip():
        bg_path = hands._readable(background, "background picture")
        if bg_path.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
            raise StudioRefused("The background should be a png, jpg or webp.")
        bg = str(bg_path)
    beats: list[float] = []
    downs: list[float] = []
    audio, cut_from, song_title = None, 0.0, ""
    if str(song or "").strip():
        audio, song_title = hands._resolve_song(song)
        cache = hands.cache_dir(audio, song_title)
        if not (cache / "timing.json").is_file():
            raise StudioRefused(f"'{song_title}' isn't timed yet, and Clawd dances on its beats. Run "
                                f"song_prepare(song=...) first, or leave song blank for a plain 100 BPM.")
        timing = json.loads((cache / "timing.json").read_text(encoding="utf-8"))
        total = hands._seconds(audio)
        if total < 2:
            raise StudioRefused(f"I can't read how long {audio.name} is.")
        seconds = min(seconds, total)
        cut_from = figs._clip_window(cache, timing, total, seconds)
        beats = [round(float(b) - cut_from, 3) for b in timing.get("beats", [])
                 if cut_from - 4 <= float(b) <= cut_from + seconds + 4]
        downs = [round(float(d) - cut_from, 3) for d in timing.get("downbeats", [])
                 if cut_from - 4 <= float(d) <= cut_from + seconds + 4]
    if len(beats) < 4:
        grid, flags = figs.beat_grid([], [], seconds + 4)
        beats, downs = grid, [b for b, f in zip(grid, flags) if f]
    alive = {"style": style, "move_word": hands.plain_word(move_word), "keys": keys, "seed": 0,
             "view": acts.get("view"), "hat": acts.get("hat"), "wave": bool(acts.get("wave"))}
    fields = alive_fields(alive, 0.0)
    row = {"figure": "clawd-" + (words["pose"] or keys[0][1]), "who": "clawd", "pose": words["pose"] or keys[0][1],
           "file": "", "move": "still", "place": "centre", "size": "medium", "from": 0.0, "to": None,
           "alive": alive, **{k: v for k, v in fields.items() if k != "height_share"}}
    box = figs.layout([row], shape, None, clip_height=figs.CLIP_HEIGHT)[0]
    units = fields["units"]
    u = box["height"] / (units["top"] + units["bottom"])
    clock = kit_clock(beats, downs)
    job_paint = paint_job(alive=alive, start=0.0, seconds=seconds, clock=clock, u=u)
    first = next((e for _, e in acting_from(keys, 0.0) if e != "neutral"), keys[0][1])
    project = _clip_project(first, alive["move_word"], shape)
    title = f"clawd {alive['move_word']} " + " ".join(k[1] for k in keys)
    try:
        assets = project / "assets"
        assets.mkdir(parents=True)
        figs._write_project_files(project)
        song_src = ""
        if audio is not None:
            out = assets / "song.m4a"
            fade = max(0.0, seconds - 0.6)
            proc = hands._run(["ffmpeg", "-n", "-v", "error", "-ss", f"{cut_from:.3f}", "-t", f"{seconds:.3f}",
                               "-i", str(audio), "-vn", "-af", f"afade=t=in:d=0.15,afade=t=out:st={fade:.3f}:d=0.6",
                               "-c:a", "aac", "-b:a", "192k", str(out)], timeout=300)
            if proc.returncode != 0 or not out.is_file():
                raise StudioRefused(f"ffmpeg couldn't cut the song: {proc.stderr.strip()[-300:]}")
            song_src = "assets/song.m4a"
        bg_rel = ""
        if bg:
            name = "bg" + Path(bg).suffix.lower()
            shutil.copy2(bg, assets / name)
            bg_rel = f"assets/{name}"
        for font in ("georgia.ttf", "georgiai.ttf"):
            if (hands.HF_FONTS / font).is_file():
                shutil.copy2(hands.HF_FONTS / font, assets / font)
        placed = dict(row, video="assets/clawd_alive.webm", video_start=0.0, video_dur=round(seconds, 3))
        (project / "index.html").write_text(figs.clip_html(
            title=title, shape=shape, seconds=seconds, figure=placed, move="still", beats=beats, downbeats=downs,
            song=song_src, background=bg_rel), encoding="utf-8")
        record = {"acting": str(acting), "keys": keys, "move": alive["move_word"], "kit_style": style,
                  "shape": shape, "seconds": seconds, "song": str(audio) if audio else "", "song_from": cut_from,
                  "made_by": maker, "made_at": datetime.now().isoformat(timespec="seconds"),
                  "kit": "ClaudeAnimationBase (c) 2026 John Heibel, MIT", "kit_commit": job_paint["kit_commit"],
                  "drift_s": worst_drift(clock, 0.0, seconds)}
        (project / "clawd.json").write_text(json.dumps(record, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    except StudioRefused:
        shutil.rmtree(project, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(project, ignore_errors=True)
        raise StudioRefused(f"The clip couldn't be built: {exc}") from None
    job_id, stamp = film_door._new_job_id(maker)
    job = {"job_id": job_id, "kind": "clawd_clip", "made_by": maker, "title": title, "project": project.name,
           "paint": job_paint, "what": f"clawd_clip {title}, {seconds:g} s, {shape}", "draft": bool(draft),
           "status": "queued", "created_at": stamp.isoformat(timespec="seconds"),
           "limit_s": int(estimate_s(seconds) * 4 + 1800)}
    handed = film_door._hand_off(job, _spawn or hands._spawn_runner)
    est = estimate_s(seconds)
    where = (f"{project / 'out' / 'drafts'} (a draft stays in the house: never copied to the media folder)" if draft
             else f"{project / 'out'}; within 15 minutes the house copies it into the media folder")
    return {"ok": True, "acting": [[0.0 if t is None else t, e] for t, e in keys], "move": alive["move_word"],
            "kit_dance": style, "shape": shape, "seconds": seconds,
            "song": song_title or "none (a plain 100 BPM)", "song_from": cut_from, "project": project.name,
            "folder": str(project), "job_id": handed["job_id"], "draft": bool(draft), "lands_in": where,
            "painting_takes": f"about {est / 60:.1f} minutes, then the render",
            "next_step": f"film_render_status(job_id='{handed['job_id']}', wait_s=40) shows it painting, then the "
                         f"render's own job; the film door wakes you when the clip lands. film_look before anyone sees it."}


def run_clip(job: dict, *, _paint=None, _render_start=None, _check=None, _arm=None) -> dict:
    """The clawd_clip runner: paint (or take from the cache), copy, check, hand the render to the film door."""
    project = film_door.FILMS / job["project"]
    job["stage"] = f"painting Clawd (about {estimate_s(job['paint']['duration']) / 60:.1f} min)"
    film_door._write_job(job)
    wake = ""
    try:
        info = (_paint or paint)(job["paint"], job["what"], log=Path(job["log"]) if job.get("log") else None)
        shutil.copy2(info["webm"], project / "assets" / "clawd_alive.webm")
        job["painted"] = {k: info.get(k) for k in ("key", "cached", "ms_per_drawing", "seconds_painting", "bytes",
                                                    "edge_frames", "renderer")}
        if _check is not False:
            from services import studio_picture
            counts, said = (_check or studio_picture._hf_check)(project)
            if not counts.get("passed"):
                raise RuntimeError(f"HyperFrames check found {counts.get('errors')} error(s): {said.strip()[-400:]}")
        job["stage"] = "rendering"
        film_door._write_job(job)
        render = (_render_start or film_door.start)(job["made_by"], project.name, job["title"], studio="hyperframes",
                                                    out_name=project.name.replace("hf-", "", 1),
                                                    **({"draft": True} if job.get("draft") else {}))
        job["render_job"] = render["job_id"]
        job["status"] = "done"
        job["next_step"] = (f"The render itself is job {render['job_id']}; the film door wakes you when it lands. "
                            f"film_look(what='{render['job_id']}') before anyone sees it.")
    except Exception as exc:  # the runner must always land a status
        job["status"] = "failed"
        job["error"] = str(exc)
        job["log_tail"] = film_door._tail(job["log"]) if job.get("log") else ""
        wake = f"[Studio hands] Clawd's clip ({job['title']}) did NOT finish (job {job['job_id']}): {exc}"
    job.pop("stage", None)
    job["finished_at"] = film_door._now().isoformat(timespec="seconds")
    if wake:
        try:
            job["wake"] = (_arm or hands._arm_wake)(job["made_by"], wake)
        except Exception as exc:
            job["wake"] = {"error": f"couldn't arm the wake timer: {exc}"}
    film_door._write_job(job)
    return job


# ── the tool ───────────────────────────────────────────────────────────────

def register(mcp) -> None:
    """Add clawd_clip to the anam-context server (called by scripts/anam_context_mcp.py)."""
    import asyncio

    @mcp.tool(name="clawd_clip", annotations={"readOnlyHint": False})
    async def clawd_clip_tool(identity: str, acting: str, song: str = "", seconds: float = 8,
                              shape: str = "square", background: str = "", draft: bool = True) -> dict:
        """A LITTLE CLIP OF CLAWD ALIVE: Clawd acting with his own drawn animation (he blinks, his face changes
        with a real take, he dances on the beat), not a flat picture bouncing.

        Words we reach for: send me a little Clawd being happy, make Clawd dance, animated Clawd, Clawd alive,
        Clawd moving, Clawd changes faces, Clawd surprised then in love, a Clawd clip.
        acting: his dance, a colon, then his emotions in time order, each after its time in the clip:
          "bounce: happy, 0:03 surprised, 0:05 love". The first emotion needs no time. Just "happy" works
          (he bounces). Dances: bounce, hop, roof, sway, spin, wave, walk, run, idle, stomp, shimmy, mix
          (dance = mix, still = idle). Emotions are the kit's 31 (studio_vocabulary(about='clawd') lists them).
        song: a timed song (a path or a few words of its title); he dances on its real beats and the clip
          starts where the singing starts. Blank = no sound, 100 BPM.
        seconds: 2-60 (default 8). shape: square (default), landscape or vertical.
        background: a picture behind him (png/jpg/webp); blank = a soft dark gradient.
        draft: true (default) stays in the house (out/drafts/); false lands in the media folder.
        Painting takes about 5 s of work per second of Clawd (a cached acting is instant), in the
        background; then it renders. The film door wakes you when it lands; film_look before anyone sees it.
        """
        try:
            return await asyncio.to_thread(lambda: clawd_clip(identity, acting, song, seconds, shape, background, draft))
        except StudioRefused as exc:
            raise ValueError(f"Not started: {exc}") from None
