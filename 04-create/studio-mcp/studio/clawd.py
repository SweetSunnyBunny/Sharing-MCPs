"""Optional add-on: Clawd alive, the little character from the MIT kit ClaudeAnimationBase, ACTING
with the kit's own drawn animation (he blinks, his face changes with an anticipation squint, a take
and a settle, his arms move, he dances the kit's dances on the song's real beats).

Two ways in:
  * in figures= on lyric_video_start, a clawd figure with the word ``alive``:
        "clawd-happy alive dance right small"
        "clawd alive bounce right from 0:20: happy, 0:41 excited, 1:10 sleepy"
    (the figures module reads the words with ``parse_alive``; ``paint_alive`` paints him in the
    lyric video's runner, at the size his layout box gives)
  * ``clawd_clip(acting, song, seconds, shape, background)``: a short clip of him alone, draft by default.
Without ``alive`` nothing changes: a clawd still in the figure closet is bounced like any picture.

This add-on is OFF until you set it up (addons/clawd/README.md): clone the kit yourself, read it,
install its packages, and point studio.config.json at it. Every missing piece is refused plainly
("the still figures still work"). Nothing is ever cloned, installed or downloaded from here.

How it paints: studio/workers/clawd_alive_render.mjs (our driver) loads the kit's browser files
read-only into its own page in headless Chromium (every request that is not a local file is
aborted, the environment is scrubbed of every key and token) and paints one drawing per 1/12 s
(the kit's own boil rate), each drawing TWICE, on white and on black, so the real transparency
can be solved per pixel (the brush library cannot paint on a transparent canvas). The drawings are
encoded as a VP9 WebM with alpha, which HyperFrames extracts frame by frame, so seeking is exact.

Beats: the kit knows one bpm and an offset. It is given the song's median beat as its bpm, and its
clock is driven from OUR beat list: song time maps to kit time piecewise-linearly between the
song's real beats, so every song beat is exactly a whole kit beat (no drift, however long the song
or however the tempo wanders), and a bar starts on the song's first downbeat. What remains is the
drawing grid: a beat lands within half a drawing (1/24 s) of where it falls.

Cost: about 0.35-0.5 s of painting per drawing whatever his size, so about 5 s of work per second
of animation; a 3-minute song is about a quarter of an hour of painting, in the job's background.
Every painting is cached under STUDIO_HOME/clawd_cache/ by a hash of what decides its pictures
(kit commit, driver, acting, beats, size, fps), with a JSON beside it, so it is painted once.

Credit: ClaudeAnimationBase (c) John Heibel, MIT, https://github.com/JohnHeibel/ClaudeAnimationBase.
All of the character's drawing, acting and dances are the kit's; this module is only the harness.
"""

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

from . import config, jobs
from .common import (StudioRefused, clock_tenths, maker as maker_label, parse_clock, plain_word, readable,
                     run, writable)

DRIVER: Path = Path(__file__).resolve().parent / "workers" / "clawd_alive_render.mjs"
KIT_URL = "https://github.com/JohnHeibel/ClaudeAnimationBase"
KIT_COMMIT_TESTED = "0ac8bf2b31942376cb6b8c4074715595d512acd2"
KIT_CREDIT = "ClaudeAnimationBase (c) John Heibel, MIT"
_KIT_NEEDS = ("src/clawd.js", "src/core.js", "node_modules/p5/lib/p5.min.js", "node_modules/p5.brush/dist/p5.brush.js")
_ENV_KEEP = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "USERPROFILE", "HOME", "LOCALAPPDATA",
             "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "LANG",
             "DISPLAY", "XDG_RUNTIME_DIR")
_SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSW|CREDENTIAL|AUTH|COOKIE|SESSION", re.I)

FPS = 12                     # drawings a second: the kit's own boil rate
SHOW_AT = 0.3                # HyperFrames shows drawing j from about (j - 0.2)/12 to (j + 0.8)/12 s
                             # (measured); painting it for (j + 0.3)/12 centres the error on zero
WORKERS = 3                  # pages painting at once
MAX_ALIVE_S = 300.0          # one alive figure paints at most 5 minutes of animation
CLIP_MAX_S = 60.0
CLIP_HEIGHT = 0.70           # clawd_clip: his box's share of the frame height
SECONDS_PER_DRAWING = 0.45   # measured painting cost, for the estimate you are told
BODY_PER_SIZE = 0.05         # u = this x size share x frame height: his body (10u) as wide as a still's
ALIVE_WORD = "alive"
_SHAPE_SIZES = {"landscape": (1920, 1080), "square": (1080, 1080), "vertical": (1080, 1920)}

# The kit's names, as typed in its source at the tested commit. The live lists are READ from the
# kit's src/clawd.js as TEXT (never executed); these stand in when the kit isn't installed.
_EMOTIONS_TESTED = ("neutral", "happy", "excited", "laugh", "love", "shy", "proud", "smug", "relieved", "sad",
                    "cry", "angry", "furious", "scared", "surprised", "confused", "thinking", "idea", "determined",
                    "sleepy", "bored", "nervous", "suspicious", "disgusted", "dizzy", "cool", "starstruck", "ko",
                    "playful", "mischief", "hopeful")
_STYLES_TESTED = ("bounce", "hop", "roof", "sway", "spin", "wave", "walk", "run", "idle", "stomp", "shimmy", "mix")

ALIVE_EXAMPLE = '"clawd alive dance right small from 0:20: happy, 0:41 excited, 1:10 sleepy"'
ACTING_EXAMPLE = '"bounce: happy, 0:03 surprised, 0:05 love"'


# ── the kit ────────────────────────────────────────────────────────────────

def kit_dir() -> Path | None:
    return config.load().clawd_kit


def _kit_text(rel: str) -> str:
    kit = kit_dir()
    if not kit:
        return ""
    try:
        return (kit / rel).read_text(encoding="utf-8")
    except OSError:
        return ""


def kit_emotions(text: str | None = None) -> tuple[str, ...]:
    """The emotion names in the kit's EMO table (src/clawd.js), read as text, never run."""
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


def emotions() -> tuple[str, ...]:
    return kit_emotions() or _EMOTIONS_TESTED


def styles() -> tuple[str, ...]:
    return kit_styles() or _STYLES_TESTED


def alive_moves() -> dict[str, str]:
    """The move words an alive Clawd takes: the kit's dances by name, plus dance (= mix) and still (= idle)."""
    return {**{s: s for s in styles()}, "dance": "mix", "still": "idle"}


def emotions_and_dances() -> dict:
    """For the vocabulary tool: his emotions and dances, read from the kit's source as text."""
    read = bool(kit_emotions())
    return {"emotions": list(emotions()), "dances": list(styles()), "move_words": alive_moves(),
            "read_from": "the installed kit's src/clawd.js (as text)" if read
            else f"the names at the kit's tested commit {KIT_COMMIT_TESTED[:7]} (the kit isn't installed)",
            "example": ALIVE_EXAMPLE, "clip_example": ACTING_EXAMPLE}


def kit_commit() -> str:
    """The kit's commit, read from its .git folder as text (git is never run)."""
    kit = kit_dir()
    if not kit:
        return "unknown"
    git = kit / ".git"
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


def _node() -> str:
    s = config.load()
    if s.node_dir:
        for name in ("node.exe", "node"):
            if (Path(s.node_dir) / name).is_file():
                return str(Path(s.node_dir) / name)
    return shutil.which("node") or ""


STILLS_WORK = "The still figures still work: leave out 'alive' and a clawd picture bounces like any cut-out."


def need_kit() -> None:
    """Refuse plainly when the kit, its packages, the driver, the browser or node isn't here."""
    s = config.load()
    kit = s.clawd_kit
    if not kit:
        raise StudioRefused("Clawd alive is an optional add-on and it isn't set up: clawd_kit is empty in "
                            f"studio.config.json (see addons/clawd/README.md). {STILLS_WORK}")
    missing = [rel for rel in _KIT_NEEDS if not (kit / rel).is_file()]
    if missing:
        what = "its node_modules (run `npm ci --ignore-scripts` inside it)" \
            if all(m.startswith("node_modules") for m in missing) else ", ".join(missing)
        raise StudioRefused(f"Clawd can't come alive: the animation kit isn't ready at {kit} ({what} missing). It "
                            f"should be your own clone of {KIT_URL}; the studio never clones or installs it. "
                            f"{STILLS_WORK}")
    if not DRIVER.is_file():
        raise StudioRefused(f"Clawd can't come alive: the driver {DRIVER} is missing. {STILLS_WORK}")
    pw, chrome = s.clawd_playwright, s.clawd_chromium
    if not pw or not (Path(pw) / "package.json").is_file():
        raise StudioRefused(f"Clawd can't come alive: clawd_playwright should point at an installed Playwright "
                            f"package folder (the one holding its package.json), not '{pw or ''}'. {STILLS_WORK}")
    if not chrome or not Path(chrome).is_file():
        raise StudioRefused(f"Clawd can't come alive: clawd_chromium should point at a Chromium or Chrome "
                            f"executable, not '{chrome or ''}'. {STILLS_WORK}")
    if not _node():
        raise StudioRefused(f"Clawd can't come alive: node isn't on PATH (or set node_dir). {STILLS_WORK}")


# ── the words ──────────────────────────────────────────────────────────────

def split_acting(text: str) -> tuple[str, str | None]:
    """'clawd alive bounce right from 0:20: happy, 0:41 excited' -> ('clawd alive bounce right from 0:20',
    'happy, 0:41 excited'). The acting starts after the first word that ENDS in a colon (or a lone
    colon); a time like 0:41 is never the break because it doesn't end in one."""
    toks = str(text).split()
    for i, tok in enumerate(toks):
        if tok.endswith(":"):
            head = toks[:i] + ([tok[:-1]] if tok[:-1] else [])
            return " ".join(head), " ".join(toks[i + 1:])
    return " ".join(toks), None


def check_emotion(word: str, example: str = ALIVE_EXAMPLE) -> str:
    w = str(word or "").strip().lower()
    names = emotions()
    if w in names:
        return w
    near = difflib.get_close_matches(w, names, n=2, cutoff=0.6)
    raise StudioRefused(f"Clawd has no emotion called '{word}'" + (f" (did you mean {' or '.join(near)}?)" if near else "")
                        + f". His emotions are: {', '.join(names)}. For example {example}.")


def check_alive_move(word, example: str = ALIVE_EXAMPLE) -> str:
    """A move word -> the kit's dance style ('dance' -> mix, 'still' -> idle)."""
    moves = alive_moves()
    w = plain_word(word, "bounce")
    if w not in moves:
        raise StudioRefused(f"An alive Clawd's move should be one of {', '.join(moves)}, not '{word}'. "
                            f"For example {example}.")
    return moves[w]


def parse_acting(text, *, example: str = ALIVE_EXAMPLE, what: str = "time") -> list[list]:
    """'happy, 0:41 excited, 1:10 sleepy' -> [[None, 'happy'], [41.0, 'excited'], [70.0, 'sleepy']].
    The first emotion may have no time (it starts when he arrives); every later one needs one, later
    than the one before. 'at' is allowed (at 0:41 excited, or excited at 0:41)."""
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
                when = parse_clock(t, what)
            except StudioRefused as exc:
                raise StudioRefused(f"{exc} For example {example}.") from None
        if when is None and n > 0:
            raise StudioRefused(f"'{emo}' needs a time before it (only the first emotion can go without one), like "
                                f"'0:41 {emo}'. For example {example}.")
        if keys and when is not None and keys[-1][0] is not None and when <= keys[-1][0]:
            raise StudioRefused(f"Clawd's emotions go in order of time: {clock_tenths(when)} {emo} comes before "
                                f"(or with) the one before it. For example {example}.")
        keys.append([when, emo])
    return keys


# What a pose name means when he comes alive with no emotions given.
_POSE_ACTS = {"idle": {"emotion": "neutral", "move": "idle"},
              "wave": {"emotion": "happy", "wave": True},
              "view-q": {"emotion": "neutral", "view": "q"}, "view-side": {"emotion": "neutral", "view": "side"},
              "view-qback": {"emotion": "neutral", "view": "qback"}, "view-back": {"emotion": "neutral", "view": "back"},
              "hat-party": {"emotion": "neutral", "hat": "party"}, "hat-crown": {"emotion": "neutral", "hat": "crown"},
              "hat-beanie": {"emotion": "neutral", "hat": "beanie"}}


def alive_figure(name) -> dict:
    """An alive figure's name -> {who, pose, name}. Only clawd: 'clawd', 'clawd-happy', any of his
    emotions, or the maker script's extras (idle, wave, view-q, hat-party...)."""
    raw = re.sub(r"[\s_]+", "-", str(name or "").strip().lower()).strip("-")
    if raw != "clawd" and not raw.startswith("clawd-"):
        who = raw.split("-")[0] or str(name)
        raise StudioRefused(f"Only Clawd can come alive (the kit draws him in code); '{who}' is a cut-out picture. "
                            f"Leave out '{ALIVE_WORD}', or use clawd: {ALIVE_EXAMPLE}.")
    pose = raw[6:]
    names = emotions()
    if pose and pose not in names and pose not in _POSE_ACTS:
        near = difflib.get_close_matches(pose, list(names) + list(_POSE_ACTS), n=2, cutoff=0.6)
        raise StudioRefused(f"An alive Clawd's name is clawd or clawd-<emotion>, and '{pose}' isn't one"
                            + (f" (did you mean {' or '.join('clawd-' + x for x in near)}?)" if near else "")
                            + f". For example {ALIVE_EXAMPLE}.")
    return {"who": "clawd", "pose": pose or "neutral", "name": raw}


def pose_acting(pose: str) -> dict:
    """A pose name -> what he does alive: its emotion, and a view, hat or wave if the pose is one."""
    pose = str(pose or "").strip().lower()
    if pose in emotions():
        return {"emotion": pose}
    return dict(_POSE_ACTS.get(pose, {"emotion": "neutral"}))


# ── his box (in body units u) ──────────────────────────────────────────────

BOTTOM_U = 1.4               # under his feet: the kit's soft floor shadow
_WIDE = {"sway": 12.0, "shimmy": 10.0, "mix": 12.0, "walk": 13.0, "run": 15.0}
_PACE = {"walk": (4.0, 8), "run": (6.0, 4)}           # half the walk across his spot (u), beats each way
_HIGH = {"hop", "mix"}
_HIGH_EMOTIONS = {"excited", "starstruck", "idea", "furious"}


def box_units(style: str, emos) -> dict:
    """His painted box in body units: half its width, how far above and below his feet. Generous
    enough for every frame of that dance with those emotions (hearts, steam, a bulb, a hop); the
    driver reports any frame that still touches an edge."""
    half = _WIDE.get(style, 9.0)
    top = 15.0 + (2.5 if style in _HIGH or set(emos) & _HIGH_EMOTIONS else 0.0)
    return {"half": half, "top": top, "bottom": BOTTOM_U}


def box_aspect(units: dict) -> float:
    return round(2 * units["half"] / (units["top"] + units["bottom"]), 4)


def alive_fields(alive: dict, size_share: float) -> dict:
    """The layout fields an alive figure carries: its picture's aspect, its feet in the middle, its
    whole reach is its box (the motion is inside the picture), and the box's height as a share of
    the frame so his BODY is as wide as a still clawd at the same size word."""
    units = box_units(alive["style"], [k[1] for k in alive["keys"]])
    tall = units["top"] + units["bottom"]
    aspect = box_aspect(units)
    return {"aspect": aspect, "feet_x": 0.5, "height_share": round(tall * BODY_PER_SIZE * size_share, 4),
            "reach": {"left": aspect / 2, "right": aspect / 2, "up": 1.0, "down": 0.0}, "units": units}


# ── the song's beats -> the kit's clock ───────────────────────────────────

def kit_clock(beats, downbeats=None) -> dict:
    """The kit's tempo (bpm, offset) and the map from song time to kit time.

    bpm is the song's median beat; kit time runs piecewise-linearly between the song's REAL beats,
    so beat k of the song is exactly kit beat k + c at every beat (no drift, however long). c puts
    the first downbeat on a bar (a multiple of 4) and keeps every beat number from the song's start
    on at zero or above (the kit's 'mix' indexes a list with it). Past the ends the nearest beat gap
    carries on. Fewer than 4 beats: a plain 100 BPM."""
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
    """Song time -> kit time: offset + (song beat position) x beat."""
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
    """Song times of the drawings of a stretch: drawing j is painted for (j + SHOW_AT)/fps."""
    n = max(1, int(math.ceil(seconds * fps - 1e-6)))
    return [round(start + (j + SHOW_AT) / fps, 5) for j in range(n)]


def worst_drift(clock: dict, start: float, seconds: float, fps: int = FPS) -> float:
    """How far (s) a song beat in the stretch is from the drawing that shows it: the mapping is exact
    at every beat, so this is only the drawing grid (at most half a drawing)."""
    worst = 0.0
    for beat in clock["beats"]:
        if start <= beat <= start + seconds:
            j = round((beat - start) * fps - SHOW_AT)
            shown = start + (j + SHOW_AT) / fps
            worst = max(worst, abs(shown - beat))
    return round(worst, 4)


def acting_from(keys, start: float) -> list[list]:
    """Emotion keys (song times, the first maybe None) as he is on screen from `start`."""
    out: list[list] = []
    for t, emo in keys:
        when = start if t is None else max(float(t), start)
        if out and when <= start + 1e-6:
            out[-1] = [start, emo]
        else:
            out.append([round(when, 4), emo])
    return out or [[start, "neutral"]]


# ── painting ───────────────────────────────────────────────────────────────

def cache_dir() -> Path:
    return writable(config.load().home / "clawd_cache")


def paint_job(*, alive: dict, start: float, seconds: float, clock: dict, u: float, fps: int = FPS) -> dict:
    """The driver's job (everything but where it goes): box, tempo, one kit time per drawing, the acting."""
    s = config.load()
    units = box_units(alive["style"], [k[1] for k in alive["keys"]])

    def even(v):
        return max(2, int(round(v / 2.0)) * 2)

    width, height = even(2 * units["half"] * u), even((units["top"] + units["bottom"]) * u)
    keys = [[song_to_kit(clock, when), emo] for when, emo in acting_from(alive["keys"], start)]
    style = alive["style"]
    pace, pace_beats = _PACE.get(style, (0.0, 8))
    as_posix = lambda p: str(p or "").replace("\\", "/")   # noqa: E731
    return {"kit": as_posix(s.clawd_kit), "kit_commit": kit_commit(),
            "playwright": as_posix(s.clawd_playwright), "chrome": as_posix(s.clawd_chromium),
            "ffmpeg": s.ffmpeg, "windows": os.name == "nt",
            "fps": fps, "u": round(float(u), 3), "width": width, "height": height,
            "gx": width / 2, "gy": round(units["top"] * u, 2), "bpm": clock["bpm"], "offset": clock["offset"],
            "duration": round(seconds, 3), "taus": [song_to_kit(clock, t) for t in drawing_times(start, seconds, fps)],
            "keys": keys, "style": style, "pace": pace, "pace_beats": pace_beats, "seed": int(alive.get("seed") or 0),
            "view": alive.get("view"), "hat": alive.get("hat"), "wave": bool(alive.get("wave")),
            "workers": WORKERS, "crf": 30}


def _driver_hash() -> str:
    try:
        return hashlib.sha256(DRIVER.read_bytes()).hexdigest()[:12]
    except OSError:
        return "none"


def cache_key(job: dict) -> str:
    """Same kit, driver, acting, beats (the kit times), size and fps -> same key -> painted once."""
    keep = {k: job.get(k) for k in ("kit_commit", "fps", "u", "width", "height", "gx", "gy", "bpm", "offset", "taus",
                                     "keys", "style", "pace", "pace_beats", "seed", "view", "hat", "wave", "crf")}
    keep["driver"] = _driver_hash()
    return hashlib.sha256(json.dumps(keep, sort_keys=True).encode("utf-8")).hexdigest()[:20]


def scrubbed_env() -> dict:
    """PATH and what the operating system, Chrome and ffmpeg need. No keys, tokens or secrets."""
    env = {k: os.environ[k] for k in _ENV_KEEP if k in os.environ}
    node = _node()
    if node:
        env["PATH"] = str(Path(node).parent) + os.pathsep + env.get("PATH", "")
    return {k: v for k, v in env.items() if not _SECRET_NAME.search(k)}


ALPHA_FLOOR = 28 / 255       # the faintest wash is dropped (a pale ghost over a dark backdrop)
PALE_ALPHA, PALE_LUMA = 0.55, 150   # and so is a see-through PALE wash


def two_ground_alpha(white: tuple, black: tuple) -> tuple[int, int, int, int]:
    """One pixel of the two-ground matte, exactly as the driver solves it: painted on white and on
    black, alpha = 1 - (white - black) / 255 and colour = black / alpha, then the two cleanups.
    (The driver does this in the page; this twin is here so the rule can be read and tested.)"""
    d = sum(w - k for w, k in zip(white[:3], black[:3])) / 3
    a = min(1.0, max(0.0, 1 - d / 255))
    if a < ALPHA_FLOOR:
        return (0, 0, 0, 0)
    rgb = [min(255, round(k / a)) for k in black[:3]]
    if a < PALE_ALPHA and (0.3 * rgb[0] + 0.59 * rgb[1] + 0.11 * rgb[2]) > PALE_LUMA:
        return (0, 0, 0, 0)
    return (rgb[0], rgb[1], rgb[2], round(a * 255))


def estimate_s(seconds: float, fps: int = FPS) -> float:
    return round(seconds * fps * SECONDS_PER_DRAWING + 15, 1)


def paint(job: dict, what: str, *, _run=None, log: Path | None = None) -> dict:
    """Paint (or find in the cache) one acting. Returns the sidecar: {webm, json, key, cached, ...}."""
    cache = cache_dir()
    cache.mkdir(parents=True, exist_ok=True)
    key = cache_key(job)
    webm, side = cache / f"{key}.webm", cache / f"{key}.json"
    if webm.is_file() and webm.stat().st_size > 0 and side.is_file():
        info = json.loads(side.read_text(encoding="utf-8"))
        info.update(webm=str(webm), json=str(side), key=key, cached=True)
        return info
    need_kit()
    webm.unlink(missing_ok=True)          # a cache file with no record beside it is an unfinished paint
    job = dict(job, out=str(webm), frames_dir=str(cache / f"{key}.frames"))
    job_file = cache / f"{key}.job.json"
    job_file.write_text(json.dumps(job), encoding="utf-8")
    limit = int(len(job["taus"]) * 4 + 600)
    try:
        proc = (_run or subprocess.run)([_node(), str(DRIVER), f"--job={job_file}"], env=scrubbed_env(),
                                        cwd=str(cache), capture_output=True, text=True, timeout=limit)
    except subprocess.TimeoutExpired:
        raise StudioRefused(f"Painting Clawd ran past {limit} s and was stopped; the drawings so far are kept in "
                            f"{job['frames_dir']} and the next try carries on from them.") from None
    if log is not None:
        try:
            with open(log, "a", encoding="utf-8") as fh:
                fh.write(f"\n[clawd] {what}\n{(proc.stderr or '')[-3000:]}\n{(proc.stdout or '')[-2000:]}\n")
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
            "kit": KIT_CREDIT, "kit_commit": job["kit_commit"],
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


# ── an alive figure in a lyric video (called by the figures module) ───────

def parse_alive(spec: dict, total: float | None = None, size_share: float = 0.42) -> dict:
    """figures= words for an alive Clawd -> the fields the figures module carries for him (checked,
    nothing painted). spec keys read: figure (or name), move, from_s, to_s, acting (the words after
    the colon, or None), then / then_move / at (refused: emotions do that job)."""
    fig = alive_figure(spec.get("figure") or spec.get("name") or "clawd")
    if spec.get("then") or spec.get("then_move") or spec.get("at") is not None:
        raise StudioRefused(f"An alive Clawd changes with emotions after a colon, not with 'then'. "
                            f"For example {ALIVE_EXAMPLE}.")
    need_kit()
    acts = pose_acting(fig["pose"])
    move_word = spec.get("move") or acts.get("move") or "bounce"
    style = check_alive_move(move_word)
    keys = parse_acting(spec["acting"]) if spec.get("acting") is not None else [[None, acts["emotion"]]]
    start = float(spec.get("from_s") or 0.0)
    end = spec.get("to_s") if spec.get("to_s") is not None else total
    for t, emo in keys:
        if t is not None and total is not None and t >= total:
            raise StudioRefused(f"Clawd's {emo} at {clock_tenths(t)} is past the end of the song ({clock_tenths(total)}).")
        if t is not None and spec.get("to_s") is not None and t >= float(spec["to_s"]):
            raise StudioRefused(f"Clawd's {emo} at {clock_tenths(t)} comes after he has gone.")
    if keys[0][0] is not None:
        keys.insert(0, [None, "neutral"])        # before his first timed emotion he is plain
    if end is not None and float(end) - start > MAX_ALIVE_S:
        raise StudioRefused(f"An alive Clawd paints at most {MAX_ALIVE_S / 60:g} minutes of animation (about "
                            f"{MAX_ALIVE_S * FPS * SECONDS_PER_DRAWING / 60:.0f} minutes of painting); this one would be "
                            f"{(float(end) - start) / 60:.1f}. Give him 'from' and 'to' times, like {ALIVE_EXAMPLE}.")
    alive = {"style": style, "move_word": plain_word(move_word), "keys": keys, "seed": int(spec.get("seed") or 0),
             "view": acts.get("view"), "hat": acts.get("hat"), "wave": bool(acts.get("wave"))}
    return {"alive": alive, **alive_fields(alive, size_share)}


def paint_alive(row: dict, box: dict, *, seconds: float, beats, downbeats, arrive: float, assets: Path,
                n: int = 0, log: Path | None = None, _paint=None) -> dict:
    """Paint one alive row (or take it from the cache) at the size its layout box gives, copy the
    WebM into the project's assets/, and say where: row['video'], row['video_start'], row['video_dur'].

    row: a figure row carrying 'alive' (from parse_alive) and optional 'from' / 'to' (seconds).
    box: its layout box in pixels; only box['height'] is read (his whole painted box fits it).
    """
    row = dict(row)
    alive = row["alive"]
    clock = kit_clock(beats, downbeats)
    start = float(row["from"]) if row.get("from") is not None else float(arrive)
    end = float(row["to"]) if row.get("to") is not None else float(seconds)
    if end <= start:
        raise StudioRefused("Clawd would leave before he arrives; check his from and to times.")
    units = box_units(alive["style"], [k[1] for k in alive["keys"]])
    u = float(box["height"]) / (units["top"] + units["bottom"])
    job = paint_job(alive=alive, start=start, seconds=end - start, clock=clock, u=u)
    what = (f"{row.get('figure', 'clawd')} alive, {alive['move_word']}, "
            + ", ".join(f"{clock_tenths(t if t is not None else start)} {e}" for t, e in alive["keys"])
            + f", {clock_tenths(start)}-{clock_tenths(end)} of the song")
    info = (_paint or paint)(job, what, log=log)
    name = f"figure_{n + 1}_alive_{info['key'][:10]}.webm"
    assets = Path(assets)
    if not (assets / name).is_file():
        shutil.copy2(info["webm"], assets / name)
    row.update(video=f"assets/{name}", video_start=round(start, 3), video_dur=round(end - start, 3),
               painted={k: info.get(k) for k in ("key", "cached", "ms_per_drawing", "bytes", "edge_frames", "renderer")},
               drift_s=worst_drift(clock, start, end - start))
    return row


def place_alive(rows: list[dict], boxes: list[dict], **kwargs) -> list[dict]:
    """paint_alive for every alive row of a list (others pass through unchanged)."""
    return [paint_alive(r, b, n=i, **kwargs) if r.get("alive") else dict(r)
            for i, (r, b) in enumerate(zip(rows, boxes))]


# ── clawd_clip: Clawd alone, acting, a few seconds ─────────────────────────

def _clip_words(acting: str) -> tuple[dict, list[list]]:
    """'bounce: happy, 0:03 surprised, 0:05 love' (or 'clawd-love alive sway: ...', or just
    'happy, 0:03 love') -> ({move, pose}, keys)."""
    head, act = split_acting(acting)
    if act is None:
        head, act = "", head
    words = {"move": None, "pose": None}
    moves = alive_moves()
    for tok in head.replace(",", " ").split():
        w = tok.lower()
        if w == ALIVE_WORD:
            continue
        if w.startswith("clawd"):
            words["pose"] = w[6:] if w.startswith("clawd-") else None
            continue
        if words["move"] is None and plain_word(w) in moves:
            words["move"] = w
            continue
        raise StudioRefused(f"I don't know '{tok}' before the colon in Clawd's acting: that is where his dance goes "
                            f"({', '.join(moves)}). For example {ACTING_EXAMPLE}.")
    keys = parse_acting(act, example=ACTING_EXAMPLE) if act.strip() else []
    return words, keys


def _shape_size(shape: str) -> tuple[int, int]:
    try:
        from . import hyperframes
        return tuple(hyperframes.shape_size(shape))
    except (ImportError, AttributeError):
        return _SHAPE_SIZES[shape]


def _check_shape(shape) -> str:
    word = plain_word(shape, "square")
    if word not in _SHAPE_SIZES:
        raise StudioRefused(f"shape should be one of {', '.join(_SHAPE_SIZES)}, not '{shape}'.")
    return word


def _clip_project(first: str, move: str, shape: str) -> Path:
    base = f"hf-clawd-{first}-{move}" + ("" if shape == "square" else f"-{shape}")
    base = re.sub(r"[^a-z0-9-]+", "-", base.lower())[:58].rstrip("-")
    projects = config.load().projects_dir
    for k in range(1, 200):
        name = base if k == 1 else f"{base}-{k}"
        if not (projects / name).exists():
            return writable(projects / name)
    raise StudioRefused("There are too many clips of Clawd like that already; tidy some first.")


def clip_box(shape: str, units: dict) -> dict:
    """His box in a clip: CLIP_HEIGHT of the frame tall, never wider than 90% of it, centred, feet
    low in the frame."""
    w, h = _shape_size(shape)
    aspect = box_aspect(units)
    bh = CLIP_HEIGHT * h
    if bh * aspect > 0.9 * w:
        bh = 0.9 * w / aspect
    bw = bh * aspect
    return {"left": round((w - bw) / 2, 1), "top": round(h * 0.88 - bh, 1), "width": round(bw, 1),
            "height": round(bh, 1)}


GSAP_URL = "https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"   # fetched by the renderer's browser


def _esc(text) -> str:
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def clip_html(*, title: str, shape: str, seconds: float, box: dict, video: str, song: str = "",
              background: str = "") -> str:
    """One standalone HyperFrames page: a soft backdrop (or a picture), Clawd's painted WebM in his
    box, and the song. One paused GSAP timeline; every frame a pure function of time."""
    w, h = _shape_size(shape)
    total = round(float(seconds), 3)
    if background:
        back = f'<img id="bg" src="{_esc(background)}" alt="" /><div class="veil"></div>'
        moves = [f'tl.fromTo("#bg", {{scale: 1.04}}, {{scale: 1.10, duration: {total:.3f}, ease: "none"}}, 0);']
    else:
        back = '<div class="night"></div><div id="glow"></div>'
        moves = [f'tl.fromTo("#glow", {{xPercent: -10, yPercent: 6}}, {{xPercent: 10, yPercent: -6, '
                 f'duration: {total:.3f}, ease: "none"}}, 0);']
    moves.append('tl.fromTo("#clawd-box", {opacity: 0}, {opacity: 1, duration: 0.35, ease: "power2.out"}, 0);')
    moves.append(f'tl.to({{}}, {{duration: 0.001}}, {max(total - 0.001, 0):.3f});')
    style = f"""
      html, body {{ margin: 0; width: {w}px; height: {h}px; overflow: hidden; background: #0e2427; }}
      #root {{ position: relative; width: {w}px; height: {h}px; overflow: hidden; }}
      #back {{ position: absolute; inset: 0; }}
      .night {{ position: absolute; inset: 0; background: radial-gradient(ellipse at 50% 35%, #1f4a4c 0%, #0e2427 70%); }}
      #glow {{ position: absolute; left: 20%; top: 15%; width: 60%; height: 60%; border-radius: 50%;
              background: radial-gradient(circle, rgba(255, 206, 150, 0.18) 0%, rgba(255, 206, 150, 0) 70%); }}
      #bg {{ position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }}
      .veil {{ position: absolute; inset: 0; background: rgba(8, 20, 22, 0.28); }}
      #clawd-box {{ position: absolute; left: {box['left']}px; top: {box['top']}px; width: {box['width']}px;
                   height: {box['height']}px; }}
      #clawd-v {{ position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; }}
"""
    audio = (f'      <audio id="song" src="{_esc(song)}" data-start="0" data-duration="{total:.3f}" '
             f'data-track-index="10" data-volume="1"></audio>') if song else ""
    return "\n".join([
        "<!doctype html>", '<html lang="en">', "  <head>", '    <meta charset="UTF-8" />',
        f'    <meta name="viewport" content="width={w}, height={h}" />', f"    <title>{_esc(title)}</title>",
        "    <!-- Written by the studio's clawd_clip. Don't edit by hand: call clawd_clip again. -->",
        f'    <script src="{GSAP_URL}"></script>',
        "    <style>" + style + "    </style>", "  </head>", "  <body>",
        f'    <div id="root" data-composition-id="main" data-start="0" data-duration="{total:.3f}" '
        f'data-fps="30" data-width="{w}" data-height="{h}">',
        f'      <div id="back">{back}</div>',
        f'      <div id="clawd-box"><video id="clawd-v" src="{_esc(video)}" data-start="0" '
        f'data-duration="{total:.3f}" data-track-index="5" muted playsinline></video></div>',
        audio, "    </div>", "    <script>", "      const tl = gsap.timeline({ paused: true });",
        "\n".join("      " + m for m in moves),
        '      window.__timelines = window.__timelines || {};', '      window.__timelines["main"] = tl;',
        "      tl.seek(0);", "    </script>", "  </body>", "</html>", ""])


def _clip_window(lines: list[dict], downbeats, total: float, seconds: float) -> float:
    """Where in the song the clip starts: the bar the first sung line falls in (so there is singing
    and a beat), early enough that the clip fits."""
    downs = sorted(float(d) for d in downbeats or [])
    starts = [float(ln["start"]) for ln in lines or [] if ln.get("start") is not None]
    if starts:
        first = min(starts)
        start = max((d for d in downs if d <= first), default=first)
    else:
        start = downs[0] if downs else 0.0
    if start + seconds > total:
        start = max(0.0, total - seconds)
    return round(start, 3)


def _hyperframes():
    try:
        from . import hyperframes
    except ImportError:
        raise StudioRefused("clawd_clip needs the studio's HyperFrames module, which isn't in this copy.") from None
    return hyperframes


def clawd_clip(identity: str = "", acting: str = "", song: str = "", seconds: float = 8, shape: str = "square",
               background: str = "", draft: bool = True, *, _spawn=None) -> dict:
    """Check everything, build the clip's page, and hand the painting and the render to one job."""
    who = maker_label(identity)
    need_kit()
    hf = _hyperframes()
    shape = _check_shape(shape)
    try:
        seconds = float(seconds)
    except (TypeError, ValueError):
        raise StudioRefused(f"seconds should be a number, like 8, not '{seconds}'.") from None
    if not (2 <= seconds <= CLIP_MAX_S):
        raise StudioRefused(f"seconds should be between 2 and {CLIP_MAX_S:g}, not {seconds:g}.")
    if not str(acting or "").strip():
        raise StudioRefused(f"Say what he does: acting={ACTING_EXAMPLE}, or just 'happy'.")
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
        bg_path = readable(background, "background picture")
        if bg_path.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
            raise StudioRefused("The background should be a png, jpg or webp.")
        bg = str(bg_path)
    beats: list[float] = []
    downs: list[float] = []
    audio, cut_from, song_title = None, 0.0, ""
    if str(song or "").strip():
        try:
            from . import songs
        except ImportError:
            raise StudioRefused("A song needs the studio's songs module, which isn't in this copy.") from None
        audio, song_title, cache, lines = songs.timed_song(song)
        timing = json.loads((Path(cache) / "timing.json").read_text(encoding="utf-8"))
        from .common import seconds_of
        total = seconds_of(Path(audio))
        if total < 2:
            raise StudioRefused(f"I can't read how long {Path(audio).name} is.")
        seconds = min(seconds, total)
        cut_from = _clip_window(lines, timing.get("downbeats", []), total, seconds)
        beats = [round(float(b) - cut_from, 3) for b in timing.get("beats", [])
                 if cut_from - 4 <= float(b) <= cut_from + seconds + 4]
        downs = [round(float(d) - cut_from, 3) for d in timing.get("downbeats", [])
                 if cut_from - 4 <= float(d) <= cut_from + seconds + 4]
    alive = {"style": style, "move_word": plain_word(move_word), "keys": keys, "seed": 0,
             "view": acts.get("view"), "hat": acts.get("hat"), "wave": bool(acts.get("wave"))}
    units = box_units(style, [k[1] for k in keys])
    box = clip_box(shape, units)
    u = box["height"] / (units["top"] + units["bottom"])
    clock = kit_clock(beats, downs)
    job_paint = paint_job(alive=alive, start=0.0, seconds=seconds, clock=clock, u=u)
    first = next((e for _, e in acting_from(keys, 0.0) if e != "neutral"), keys[0][1])
    project = _clip_project(first, alive["move_word"], shape)
    title = f"clawd {alive['move_word']} " + " ".join(k[1] for k in keys)
    try:
        assets_dir = project / "assets"
        assets_dir.mkdir(parents=True)
        assets: dict[str, Path] = {}
        song_src = ""
        if audio is not None:
            out = assets_dir / "song.m4a"
            fade = max(0.0, seconds - 0.6)
            proc = run([config.load().ffmpeg, "-n", "-v", "error", "-ss", f"{cut_from:.3f}", "-t", f"{seconds:.3f}",
                        "-i", str(audio), "-vn", "-af", f"afade=t=in:d=0.15,afade=t=out:st={fade:.3f}:d=0.6",
                        "-c:a", "aac", "-b:a", "192k", str(out)], timeout=300)
            if proc.returncode != 0 or not out.is_file():
                raise StudioRefused(f"ffmpeg couldn't cut the song: {proc.stderr.strip()[-300:]}")
            song_src = "assets/song.m4a"
        bg_rel = ""
        if bg:
            name = "bg" + Path(bg).suffix.lower()
            assets[name] = Path(bg)
            bg_rel = f"assets/{name}"
        html = clip_html(title=title, shape=shape, seconds=seconds, box=box, video="assets/clawd_alive.webm",
                         song=song_src, background=bg_rel)
        hf.write_project_files(project, html, assets)
        record = {"acting": str(acting), "keys": keys, "move": alive["move_word"], "kit_style": style,
                  "shape": shape, "seconds": seconds, "song": str(audio) if audio else "", "song_from": cut_from,
                  "made_by": who, "made_at": datetime.now().isoformat(timespec="seconds"),
                  "kit": KIT_CREDIT, "kit_commit": job_paint["kit_commit"],
                  "drift_s": worst_drift(clock, 0.0, seconds)}
        (project / "clawd.json").write_text(json.dumps(record, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    except StudioRefused:
        shutil.rmtree(project, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(project, ignore_errors=True)
        raise StudioRefused(f"The clip couldn't be built: {exc}") from None
    name = project.name.replace("hf-", "", 1)
    out = project / "out" / ("drafts" if draft else "") / f"{name}.mp4"
    est = estimate_s(seconds)
    job = jobs.start("clawd_clip", who, title,
                     {"project": str(project), "paint": job_paint, "what": f"clawd_clip {title}, {seconds:g} s, {shape}",
                      "draft": bool(draft), "out": str(out), "limit_s": int(est * 4 + 1800)},
                     heavy=True, _spawn=_spawn)
    where = (f"{out.parent} (a draft never leaves the studio)" if draft
             else f"{out.parent}, then a copy in the output folder's clips/ when it is done")
    return {"ok": True, "job_id": job["job_id"], "acting": [[0.0 if t is None else t, e] for t, e in keys],
            "move": alive["move_word"], "kit_dance": style, "shape": shape, "seconds": seconds,
            "song": song_title or "none (a plain 100 BPM)", "song_from": cut_from, "project": project.name,
            "folder": str(project), "draft": bool(draft), "lands_in": where,
            "painting_takes": f"about {est / 60:.1f} minutes, then the render",
            "next_step": f"film_render_status(job_id='{job['job_id']}', wait_s=40) shows it painting, then rendering. "
                         f"When it is done, film_look(what='{out}') before anyone sees it."}


def run_clawd_clip_job(job: dict, *, _paint=None) -> dict:
    """The clawd_clip runner: paint (or take from the cache), copy, check, render, and (a final) land.
    The job is done only when the video exists: nothing is handed on to another job."""
    hf = _hyperframes()
    project = Path(job["project"])
    jobs.update(job, stage=f"painting Clawd (about {estimate_s(job['paint']['duration']) / 60:.1f} min)")
    info = (_paint or paint)(job["paint"], job["what"], log=Path(job["log"]) if job.get("log") else None)
    shutil.copy2(info["webm"], project / "assets" / "clawd_alive.webm")
    painted = {k: info.get(k) for k in ("key", "cached", "ms_per_drawing", "seconds_painting", "bytes",
                                        "edge_frames", "renderer")}
    check = hf.hf_check(project)
    if not check.get("ok"):
        return {"painted": painted, "error": f"HyperFrames check found {check.get('errors')} error(s): "
                                             + "; ".join(check.get("findings", [])[:5])}
    jobs.update(job, stage="rendering")
    out = Path(job["out"])
    if out.exists():
        return {"painted": painted, "error": f"{out.name} already exists; the studio never overwrites."}
    code = hf.render_project(job, project, out, bool(job.get("draft")))
    if code != 0 or not out.is_file() or not out.stat().st_size:
        return {"painted": painted, "error": f"the render did not come out (exit {code})"}
    landed = jobs.land(out, whole_song=False, draft=bool(job.get("draft")))
    return {"painted": painted, "video": str(out), "landed": landed,
            "next_step": f"film_look(what='{out}') before anyone sees it."
                         + (" It is a draft: it stays in the project's out/drafts/." if job.get("draft") else "")}


# ── the tool ───────────────────────────────────────────────────────────────

def register(mcp) -> None:
    import asyncio
    from .core_tools import refusing

    @mcp.tool(name="clawd_clip", annotations={"readOnlyHint": False})
    @refusing("Not started: ")
    async def clawd_clip_tool(identity: str = "", acting: str = "", song: str = "", seconds: float = 8,
                              shape: str = "square", background: str = "", draft: bool = True) -> dict:
        """A LITTLE CLIP OF CLAWD ALIVE (optional add-on): Clawd acting with his own drawn animation (he
        blinks, his face changes with a real take, he dances on the beat), not a flat picture bouncing.

        Words to reach for: make Clawd dance, animated Clawd, Clawd alive, Clawd changes faces, a Clawd clip,
        Clawd surprised then in love.
        Needs the ClaudeAnimationBase kit set up by you (addons/clawd/README.md); without it this refuses
        and the still figures keep working.
        acting: his dance, a colon, then his emotions in time order, each after its time in the clip:
          "bounce: happy, 0:03 surprised, 0:05 love". The first emotion needs no time. Just "happy" works
          (he bounces). Dances and emotions: studio_vocabulary(about="clawd").
        song: a timed song (a path or a few words of its title); he dances on its real beats and the clip
          starts on the bar where the singing starts. Blank = no sound, 100 BPM.
        seconds: 2-60 (default 8). shape: square (default), landscape or vertical.
        background: a picture behind him (png/jpg/webp); blank = a soft dark gradient.
        draft: true (default) stays in the project's out/drafts/; false is a final, copied into the
          output folder's clips/ when it is done.
        Painting takes about 5 s of work per second of Clawd (the same acting again is instant, from the
        cache), then it renders, all in one job. film_look before anyone sees it.
        """
        return await asyncio.to_thread(clawd_clip, identity, acting, song, seconds, shape, background, draft)
