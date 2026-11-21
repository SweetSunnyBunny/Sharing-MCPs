"""Studio dress: the finishing verbs of video_dress, on plain ffmpeg (words, grain, vignette,
speed, size, crop, sound, and a still made to drift)."""

# ANAM GUIDE: STUDIO DRESS (video_dress's verbs, on plain ffmpeg)
# What: everything behind the studio tool video_dress (its wrapper sits in studio_picture's
#   register(), beside the other picture tools). One verb, one input, one NEW file in the maker's
#   studio work folder, by one ffmpeg command. No other program is run.
#   text           words on a video: drawtext, the words in a UTF-8 textfile= with expansion=none,
#                  every filter path escaped, a real font file always passed, each character drawn
#                  in the first font that has it, lines measured and wrapped, a soft fade.
#   grain          ffmpeg noise: film = brightness only, digital = brightness with chroma speckle at
#                  half strength, color = every channel; encoded with -tune grain under the ceiling.
#   vignette       a mask the size of the frame, multiplied over it: intensity = how dark the
#                  corners get, radius = where the darkening starts, smoothness = how gently.
#   speed          picture and sound retimed together (setpts + chained atempo).
#   resize         cover (crop the middle) or contain (bars); never stretched.
#   crop           a rectangle; one past the edge is refused.
#   extract_audio  the sound alone (mp3, aac, wav, ogg, flac).
#   ken_burns      a still made to drift: a sub-pixel window (perspective, bicubic, eval=frame)
#                  along a cosine ease.
# Why it is built this way (each point was measured on real frames):
#   1. The encoder smooths grain away. Grain is noise, and at crf 23 with no grain tuning a flat
#      grey 1280x720 clip kept 0% of the noise filter's grain at intensity 0.05 and 29% at 0.1.
#      With -tune grain the same clip keeps 44% at 0.1 and 86% at 0.2; 0.05 keeps only 2%, so
#      the default intensity is 0.1. crf 18 with -tune grain would keep 80% at 0.1, but at about
#      7x the size (4.5 MB against 0.66 MB for 3 s of 720p), so the encode stays at crf 23.
#   2. digital and film must look different: film is brightness only, digital adds chroma
#      speckle at half strength.
#   3. ffmpeg's zoompan moves its window by whole pixels, so a slow move steps: a slow right pan
#      moved 3.05, 2.29, 2.28, 2.30, 3.04... px a frame where the ease wanted 2.52, and a slow
#      zoom's rate see-sawed between about 10.7 and 13.6 parts in 10,000 a frame where the ease
#      wanted a smooth 12.3 (it looks like breathing). The perspective filter keeps the same pan
#      at 2.50 to 2.55 px a frame, within 0.03 px of the ease every frame.
#   drawtext draws the words exactly as written, straight quotes included, and draws other
#   scripts and emoji in whichever font on the computer has them.
# Laws shared with studio_picture: the maker is stamped, never typed · nothing is ever
#   overwritten (the name is checked first and ffmpeg runs with -n) · paths are resolved, then
#   checked against the read roots · ffmpeg runs with every key, token and password taken out of
#   its environment (studio_picture.clean_env) · every video encode has the ceiling
#   (studio_picture.video_encode).
# Long work becomes a background job: a dressing estimated over INLINE_WORK_S becomes a "command"
#   job (studio_hands._run_command_job) that takes the heavy lock, waits while a film-door render
#   runs, and wakes the maker. Short work is done while the call waits.
# No ledger receipt: video_dress makes working files in the work folder, and studio_publish is
#   what shares them.
# This module never imports the sticker book or coloring drawer (tests/test_comfort_doors.py).
# Tests: tests/test_studio_dress.py.

from __future__ import annotations

import json
import math
import re
import secrets
import shutil
import sys
import time
import unicodedata
from datetime import datetime
from pathlib import Path

from services import film_door
from services import studio_hands as hands
from services import studio_picture as picture
from services.studio_hands import IMAGE_EXT, VIDEO_EXT, StudioRefused, plain_word

DRESS_VERBS = ("text", "grain", "vignette", "speed", "resize", "crop", "extract_audio", "ken_burns")
POSITIONS = ("top-left", "top-center", "top-right", "center-left", "center", "center-right",
             "bottom-left", "bottom-center", "bottom-right")
KEN_BURNS_MOVES = ("in", "out", "left", "right", "up", "down")
GRAIN_MODES = ("film", "digital", "color")
RESIZE_ASPECTS = ("16:9", "9:16", "1:1", "4:3", "4:5", "21:9")
RESIZE_QUALITIES = ("low", "medium", "high", "ultra")
RESIZE_FITS = ("cover", "contain")
AUDIO_FORMATS = ("mp3", "aac", "wav", "ogg", "flac")      # extract_audio's format
# The option names each verb reads. Any other name is not used, and the reply says so (a
# refusal would break calls that otherwise work).
DRESS_OPTIONS = {
    "text": ("text", "position", "start", "end", "duration", "size", "color", "font", "shadow"),
    "grain": ("intensity", "mode", "static"),
    "vignette": ("intensity", "radius", "smoothness"),
    "speed": ("factor",),
    "resize": ("aspect", "quality", "fit", "width", "height"),
    "crop": ("width", "height", "x", "y"),
    "extract_audio": ("format",),
    "ken_burns": ("seconds", "move", "zoom", "size", "fps"),
}

_VERB_SAY = {"kenburns": "ken_burns", "noise": "grain", "audio": "extract_audio"}
_POSITION_SAY = {"bottom": "bottom-center", "top": "top-center", "middle": "center", "center-center": "center",
                 "left": "center-left", "right": "center-right"}
_QUALITY_SIDE = {"low": 480, "medium": 720, "high": 1080, "ultra": 2160}   # the frame's short side
# The file each format makes. aac makes a .aac file.
_AUDIO_OUT = {"mp3": ["-c:a", "libmp3lame", "-q:a", "2"], "aac": ["-c:a", "aac", "-b:a", "192k"],
              "wav": ["-c:a", "pcm_s16le"], "ogg": ["-c:a", "libvorbis", "-q:a", "5"], "flac": ["-c:a", "flac"]}

VIDEO_CRF = 18
INLINE_LIMIT_S = 540     # under the gateway's 600 s per call (services/anam_tool_gateway.py)
JOB_LIMIT_S = 2 * 3600
# Seconds of ffmpeg work per second of 1080p video, measured on a 16-thread desktop. A dressing
# estimated over INLINE_WORK_S becomes a background job: the gateway
# answers "still running" after 45 s (about 90 s for video_dress, a listed slow tool), and a call
# past 600 s is cut off.
_WORK_PER_1080P_S = {"text": 0.35, "grain": 2.4, "vignette": 0.7, "speed": 0.45, "resize": 0.6,
                     "crop": 0.2, "extract_audio": 0.02, "ken_burns": 1.0}
INLINE_WORK_S = 30.0
FADE_S = 0.25
TEXT_MAX_CHARS = 400
TEXT_MAX_RUNS = 80
MARGIN_X, MARGIN_Y = 0.05, 0.07          # of the frame's width and height, kept clear of words
_INVISIBLE = {"\ufe0e", "\ufe0f", "\u200d", "\u200b", "\u2060"}

# The words' font. Georgia first, the lyric videos' face (studio_hands.HF_FONTS), so words on a
# dressed clip match the words on the lyric videos. Then fonts on this computer that
# fill in what Georgia can't draw: a plain bold sans, Japanese, Korean, Chinese, Indic, then the
# symbol and emoji fonts (emoji drawn in one colour, the text's own).
_HOUSE_FONT = "georgia.ttf"
_FONT_DIRS = [Path(r"C:\Windows\Fonts"), Path.home() / "AppData" / "Local" / "Microsoft" / "Windows" / "Fonts"]
_FONT_NAMES = ("arialbd.ttf", "segoeuib.ttf", "arial.ttf", "segoeui.ttf", "YuGothB.ttc", "YuGothM.ttc",
               "msgothic.ttc", "malgunbd.ttf", "malgun.ttf", "msyhbd.ttc", "msyh.ttc", "Nirmala.ttc",
               "NirmalaB.ttf", "Nirmala.ttf", "ebrima.ttf", "gadugi.ttf", "seguiemj.ttf", "seguisym.ttf")


# ── small pieces ───────────────────────────────────────────────────────────

def _number(options: dict, name: str, lo: float, hi: float, default=None):
    value = options.get(name)
    if value in (None, ""):
        return default
    if isinstance(value, bool):
        raise StudioRefused(f"{name} should be a number, not {value}.")
    try:
        n = float(value)
    except (TypeError, ValueError):
        raise StudioRefused(f"{name} should be a number, not '{value}'.") from None
    if not math.isfinite(n) or not lo <= n <= hi:
        raise StudioRefused(f"{name} should be between {lo:g} and {hi:g}.")
    return n


def _word(options: dict, name: str, allowed, default: str = "") -> str:
    """One closed-word option, read through the plain-word door; refused with every allowed word."""
    raw = options.get(name)
    word = plain_word(raw, default)
    if word not in allowed:
        raise StudioRefused(f"{name} should be one of {', '.join(allowed)}, not '{raw}'.")
    return word


def _flag(options: dict, name: str, default: bool) -> bool:
    value = options.get(name)
    if value in (None, ""):
        return default
    if isinstance(value, bool):
        return value
    word = plain_word(value)
    if word in ("true", "yes", "on", "1"):
        return True
    if word in ("false", "no", "off", "0"):
        return False
    raise StudioRefused(f"{name} should be true or false, not '{value}'.")


def _even(n: float) -> int:
    return max(2, int(round(n)) // 2 * 2)


def _size(text, default=(1920, 1080)) -> tuple[int, int]:
    if text in (None, ""):
        return default
    m = re.fullmatch(r"\s*(\d{2,4})\s*[x×X,]\s*(\d{2,4})\s*", str(text))
    if not m:
        raise StudioRefused(f"size should look like 1920x1080, not '{text}'.")
    w, h = int(m.group(1)) // 2 * 2, int(m.group(2)) // 2 * 2
    if not (16 <= w <= 3840 and 16 <= h <= 3840):
        raise StudioRefused("size should be between 16 and 3840 pixels a side.")
    return w, h


def filter_value(value: str) -> str:
    """A value (a path, usually) made safe inside an ffmpeg filtergraph.

    ffmpeg reads a filter's options through two levels of quoting: the graph (where , ; [ ] split
    filters) and the option list (where : splits options). The value is escaped for the option
    level (\\ ' :), then single-quoted for the graph level. Paths are given with forward slashes."""
    inner = str(value).replace("\\", "\\\\").replace("'", "\\'").replace(":", "\\:")
    return "'" + inner.replace("'", "'\\''") + "'"


def _probe(path: Path) -> dict:
    data = hands._ffprobe(path)
    out = {"seconds": float(data.get("format", {}).get("duration") or 0), "has_audio": False,
           "has_video": False, "width": 0, "height": 0, "fps": 30.0}
    for s in data.get("streams", []):
        if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic") \
                and not out["has_video"]:
            num, _, den = str(s.get("avg_frame_rate") or "0/1").partition("/")
            try:
                fps = float(num) / float(den or 1) if float(den or 1) else 0.0
            except ValueError:
                fps = 0.0
            out.update(has_video=True, width=int(s.get("width") or 0), height=int(s.get("height") or 0),
                       fps=round(fps, 3) if 1 <= fps <= 240 else 30.0)
        elif s.get("codec_type") == "audio":
            out["has_audio"] = True
    return out


_FILTERS: dict[str, bool] = {}


def has_filter(name: str) -> bool:
    """Whether this ffmpeg has a filter (drawtext needs libfreetype, which some builds lack)."""
    if name not in _FILTERS:
        proc = picture._run_clean(["ffmpeg", "-hide_banner", "-filters"], timeout=60)
        _FILTERS[name] = bool(re.search(rf"^\s*\S+\s+{re.escape(name)}\s", proc.stdout or "", re.M))
    return _FILTERS[name]


# ── fonts and words (text) ─────────────────────────────────────────────────

def house_fonts() -> list[Path]:
    """Font files to draw words with, in the order they are tried: the studio's Georgia, then the
    fonts on this computer that fill in other scripts and symbols."""
    found, seen = [], set()
    for p in [hands.HF_FONTS / _HOUSE_FONT] + [d / n for n in _FONT_NAMES for d in _FONT_DIRS]:
        key = p.name.lower()
        if key in seen:
            continue
        try:
            if p.is_file():
                found.append(p)
                seen.add(key)
        except OSError:
            continue
    return found


class _Face:
    """One font file at one size: its Pillow face (to measure), and which characters it can draw."""

    def __init__(self, path: Path, size: int):
        from PIL import ImageFont
        self.path = Path(path)
        self.font = ImageFont.truetype(str(path), size, layout_engine=ImageFont.Layout.BASIC)
        missing = self.font.getmask("\U0010FFFD")
        self._missing = (missing.size, bytes(missing))
        self._known: dict[str, bool] = {}

    def draws(self, ch: str) -> bool:
        if ch.isspace():
            return True
        if ch not in self._known:
            try:
                m = self.font.getmask(ch)
                self._known[ch] = (m.size, bytes(m)) != self._missing
            except Exception:
                self._known[ch] = False
        return self._known[ch]

    def width(self, text: str) -> float:
        return float(self.font.getlength(text)) if text else 0.0


def _faces(paths: list[Path], size: int) -> list[_Face]:
    out = []
    for p in paths:
        try:
            out.append(_Face(p, size))
        except Exception:      # a font Pillow can't open at this size (a colour-bitmap emoji font)
            continue
    return out


def clean_words(text) -> str:
    """The words, as they were written: NFC, line breaks kept, other control characters out.
    Straight quotes stay straight (drawtext draws them as they are)."""
    text = unicodedata.normalize("NFC", str(text or "")).replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(ch if ch == "\n" or (ch not in _INVISIBLE and unicodedata.category(ch) != "Cc")
                   else (" " if ch.isspace() else "") for ch in text)
    lines = [" ".join(line.split()) for line in text.split("\n")]
    while lines and not lines[-1]:
        lines.pop()
    while lines and not lines[0]:
        lines.pop(0)
    return "\n".join(lines)


def pick_faces(size: int, font: Path | None) -> tuple[list[_Face], str]:
    """(faces, why): the leading face first, then the faces that fill in what it can't draw."""
    found = house_fonts()
    chosen, why = None, ""
    if font is not None:
        faces = _faces([font], size)
        if not faces:
            raise StudioRefused(f"{font.name} couldn't be opened as a font.")
        chosen, why = faces[0], f"your font {font.name}"
    others = _faces([p for p in found if not chosen or p != chosen.path], size)
    if chosen is None:
        if not others:
            # ffmpeg's drawtext with no font file can crash with no message, so words are never
            # sent without one.
            raise StudioRefused(f"I couldn't find a font file for the words (the studio's {_HOUSE_FONT} in "
                                f"{hands.HF_FONTS}, or Arial, Segoe UI and the others in C:\\Windows\\Fonts). "
                                f"Give one with options font='path/to/a.ttf'.")
        chosen = others[0]
        why = ("the studio's Georgia, as on the lyric videos" if chosen.path.name.lower() == _HOUSE_FONT
               else f"{chosen.path.name}, found on this computer")
        others = others[1:]
    return [chosen, *others], why


def runs_of(line: str, faces: list[_Face]) -> tuple[list[tuple[_Face, str]], list[str]]:
    """A line split into runs, each drawn in one face: the leading face where it can, else the first
    face that has the character. Characters no face has are left out (returned as `dropped`)."""
    runs: list[tuple[_Face, str]] = []
    dropped: list[str] = []
    for ch in line:
        if unicodedata.category(ch).startswith("M") and runs:     # a mark stays with its letter
            runs[-1] = (runs[-1][0], runs[-1][1] + ch)
            continue
        if ch.isspace() and runs:
            runs[-1] = (runs[-1][0], runs[-1][1] + ch)
            continue
        face = next((f for f in faces if f.draws(ch)), None)
        if face is None:
            dropped.append(ch)
            continue
        if runs and runs[-1][0] is face:
            runs[-1] = (face, runs[-1][1] + ch)
        else:
            runs.append((face, ch))
    return runs, dropped


def _line_width(line: str, faces: list[_Face]) -> float:
    return sum(face.width(text) for face, text in runs_of(line, faces)[0])


def wrap(text: str, faces: list[_Face], max_width: float) -> list[str]:
    """Greedy wrapping by measured width; a word wider than the frame is broken between letters."""
    lines: list[str] = []
    for para in text.split("\n"):
        current = ""
        for word in para.split(" "):
            trial = f"{current} {word}" if current else word
            if _line_width(trial, faces) <= max_width:
                current = trial
                continue
            if current:
                lines.append(current)
            current = ""
            while word and _line_width(word, faces) > max_width:
                cut = len(word)
                while cut > 1 and _line_width(word[:cut], faces) > max_width:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            current = word
        lines.append(current)
    return lines


def _position(value) -> str:
    """position: the nine places, plus bottom, top, middle, left, right, centre (and -centre).
    Spaces and underscores read as hyphens."""
    word = plain_word(value, "bottom-center").replace("_", "-").replace(" ", "-").replace("centre", "center")
    word = _POSITION_SAY.get(word, word)
    if word not in POSITIONS:
        raise StudioRefused(f"position should be one of {', '.join(POSITIONS)}, not '{value}'.")
    return word


def text_plan(words: str, frame_w: int, frame_h: int, options: dict, font: Path | None) -> dict:
    """Where every run of every line goes, in pixels. Pure arithmetic once the fonts are open."""
    size = int(_number(options, "size", 8, 400, default=max(12, round(frame_h * 0.055))))
    faces, why = pick_faces(size, font)
    position = _position(options.get("position"))
    row, _, col = position.partition("-") if position != "center" else ("center", "", "center")
    usable = frame_w * (1 - 2 * MARGIN_X)
    lines = wrap(words, faces, usable)
    asc, desc = faces[0].font.getmetrics()
    line_h = round((asc + desc) * 1.12)
    block_h = line_h * len(lines)
    if block_h > frame_h * (1 - 2 * MARGIN_Y):
        raise StudioRefused(f"These words need {len(lines)} lines at size {size}, more than the frame holds. "
                            f"Use fewer words or a smaller size.")
    top = {"top": frame_h * MARGIN_Y, "center": (frame_h - block_h) / 2,
           "bottom": frame_h * (1 - MARGIN_Y) - block_h}[row]
    placed, dropped = [], []
    for i, line in enumerate(lines):
        runs, lost = runs_of(line, faces)
        dropped += lost
        width = sum(f.width(t) for f, t in runs)
        x = {"left": frame_w * MARGIN_X, "right": frame_w * (1 - MARGIN_X) - width}.get(col, (frame_w - width) / 2)
        baseline = top + i * line_h + asc
        for face, run in runs:
            if run.strip():
                placed.append({"text": run, "font": face.path, "x": round(x), "baseline": round(baseline)})
            x += face.width(run)
    if not placed:
        raise StudioRefused("None of these characters can be drawn by any font I found. Give a font that has "
                            "them with options font='path/to/a.ttf'.")
    if len(placed) > TEXT_MAX_RUNS:
        raise StudioRefused("These words switch fonts too often to draw. Give one font that has them all "
                            "with options font='path/to/a.ttf'.")
    return {"size": size, "lines": lines, "runs": placed, "font": str(faces[0].path), "font_why": why,
            "dropped": sorted(set(dropped)), "position": position}


def _alpha(start: float, end: float, total: float, fade: float) -> str:
    """Fade in after `start` and out before `end` (no fade where the words meet the video's own ends)."""
    parts = []
    if start > 0.001:
        parts.append(f"if(lt(t,{start + fade:.3f}),(t-{start:.3f})/{fade:.3f},1)")
    if end < total - 0.001:
        parts.append(f"if(gt(t,{end - fade:.3f}),({end:.3f}-t)/{fade:.3f},1)")
    if not parts:
        return "1"
    return f"max(0,min(1,{'*'.join(parts)}))"


def text_filters(plan: dict, start: float, end: float, total: float, color: str, shadow: bool,
                 folder: Path) -> str:
    """The drawtext chain. Every run's words go in their own UTF-8 file in `folder`."""
    fade = min(FADE_S, max(0.04, (end - start) / 4))
    alpha = _alpha(start, end, total, fade)
    size = plan["size"]
    look = (f":shadowcolor=black@0.55:shadowx={max(1, round(size / 22))}:shadowy={max(1, round(size / 22))}"
            f":borderw={max(1, round(size / 30))}:bordercolor=black@0.45") if shadow else ""
    chain = []
    for i, run in enumerate(plan["runs"]):
        words = folder / f"run_{i:03d}.txt"
        words.write_text(run["text"], encoding="utf-8")
        chain.append(
            f"drawtext=fontfile={filter_value(Path(run['font']).as_posix())}"
            f":textfile={filter_value(words.as_posix())}:expansion=none:fontsize={size}"
            f":fontcolor={color}:x={run['x']}:y={run['baseline']}-ascent{look}"
            f":enable='between(t,{start:.3f},{end:.3f})':alpha='{alpha}'")
    return ",".join(chain)


def _color(value) -> str:
    """white, a colour name, #RRGGBB, or RRGGBB without the # (both are taken)."""
    raw = str(value or "").strip()
    if not raw:
        return "white"
    if re.fullmatch(r"#?[0-9A-Fa-f]{6}", raw):
        return "0x" + raw.lstrip("#").upper()
    if re.fullmatch(r"[A-Za-z]{3,20}", raw):
        return raw.lower()
    raise StudioRefused(f"color should be a name like white or a hex like #FFF6E6, not '{value}'.")


# ── the vignette's mask ────────────────────────────────────────────────────

def vignette_mask(width: int, height: int, intensity: float, radius: float, smoothness: float, out: Path) -> Path:
    """A grey picture the size of the frame: white in the middle, darker towards the corners.
    radius: where the darkening starts (0 = the centre, 1 = the corners); smoothness: how gently it
    falls off; intensity: how dark the corners get. It is multiplied over every frame."""
    import numpy as np
    from PIL import Image
    ys = (np.arange(height, dtype=np.float32) + 0.5) / height * 2 - 1
    xs = (np.arange(width, dtype=np.float32) + 0.5) / width * 2 - 1
    d = np.sqrt(xs[None, :] ** 2 + ys[:, None] ** 2) / math.sqrt(2)      # 0 centre .. 1 corner
    soft = max(0.02, smoothness * (1.0 - radius) + 0.05)
    t = np.clip((d - radius) / soft, 0, 1)
    t = t * t * (3 - 2 * t)
    mask = 1.0 - intensity * t
    Image.fromarray(np.clip(mask * 255 + 0.5, 0, 255).astype(np.uint8), "L").save(out)
    return out


# ── the commands ───────────────────────────────────────────────────────────

def _atempo(factor: float) -> str:
    """atempo takes 0.5 to 2 per stage, so bigger changes are chained."""
    stages = []
    f = factor
    while f > 2.0:
        stages.append(2.0)
        f /= 2.0
    while f < 0.5:
        stages.append(0.5)
        f /= 0.5
    stages.append(f)
    return ",".join(f"atempo={s:.6g}" for s in stages)


def resize_frame(probe: dict, options: dict) -> tuple[int, int, str]:
    """(width, height, fit) for resize. Never stretches: cover crops, contain adds bars."""
    sw, sh = probe["width"], probe["height"]
    fit = _word(options, "fit", RESIZE_FITS, "cover")
    aspect = plain_word(options.get("aspect"))
    if aspect and aspect not in RESIZE_ASPECTS:
        raise StudioRefused(f"aspect should be one of {', '.join(RESIZE_ASPECTS)}, not '{options.get('aspect')}'.")
    quality = plain_word(options.get("quality"))
    if quality and quality not in RESIZE_QUALITIES:
        raise StudioRefused(f"quality should be one of {', '.join(RESIZE_QUALITIES)}, not "
                            f"'{options.get('quality')}'.")
    w = _number(options, "width", 16, 7680)
    h = _number(options, "height", 16, 7680)
    if aspect:
        a, b = (int(x) for x in aspect.split(":"))
        ratio = a / b
        if w is not None and h is not None:
            raise StudioRefused("Give resize an aspect with a width or a height, not both (the aspect sets the other).")
        if w is not None:
            h = w / ratio
        elif h is not None:
            w = h * ratio
        elif quality:
            short = _QUALITY_SIDE[quality]
            w, h = (short * ratio, short) if ratio >= 1 else (short, short / ratio)
        elif fit == "cover":           # the biggest frame of that shape inside the picture: a crop only
            w, h = (sh * ratio, sh) if sw / sh >= ratio else (sw, sw / ratio)
        else:                          # the smallest frame of that shape around the picture: bars only
            w, h = (sh * ratio, sh) if sw / sh < ratio else (sw, sw / ratio)
    elif w is not None or h is not None:
        if w is None:
            w = h * sw / sh
        elif h is None:
            h = w * sh / sw
    elif quality:
        short = _QUALITY_SIDE[quality]
        w, h = (short * sw / sh, short) if sw >= sh else (short, short * sh / sw)
    else:
        raise StudioRefused("resize needs width and/or height (pixels), aspect like 9:16, or a quality "
                            "(low, medium, high, ultra).")
    w, h = _even(w), _even(h)
    if not (16 <= w <= 7680 and 16 <= h <= 7680):
        raise StudioRefused(f"That makes a {w}x{h} frame; keep it between 16 and 7680 pixels a side.")
    return w, h, fit


def ken_burns_filter(options: dict) -> tuple[str, int, int, int, float, str]:
    """(filter, width, height, frames, fps, move) for a still that drifts.

    The still is fitted to the frame once, then every frame takes a rectangle of it at sub-pixel
    precision (ffmpeg's perspective filter, bicubic) and fills the frame with it. zoompan is not
    used: it moves its window by whole pixels, so even on a canvas three times the frame's size a
    slow pan steps (3.05, 2.29, 2.28 px a frame where the ease wants 2.52) and a zoom's rate
    see-saws. The move is eased (it starts and ends gently) and the same every time."""
    seconds = _number(options, "seconds", 1, 120, default=6.0)
    fps = int(_number(options, "fps", 12, 60, default=30))
    zoom = _number(options, "zoom", 1.0, 2.0, default=1.15)
    move = _word(options, "move", KEN_BURNS_MOVES, "in")
    w, h = _size(options.get("size"))
    frames = max(2, int(round(seconds * fps)))
    if move in ("left", "right", "up", "down") and zoom <= 1.0001:
        zoom = 1.15                                     # a pan needs room to travel
    ease = f"((1-cos(PI*in/{frames - 1}))/2)"          # 0 to 1, gently; no commas, so safe in the filter
    z, px, py = f"{zoom:g}", "0.5", "0.5"
    if move == "in":
        z = f"(1+{zoom - 1:g}*{ease})"
    elif move == "out":
        z = f"({zoom:g}-{zoom - 1:g}*{ease})"
    elif move == "right":
        px = ease
    elif move == "left":
        px = f"(1-{ease})"
    elif move == "down":
        py = ease
    elif move == "up":
        py = f"(1-{ease})"
    cw, ch = f"(W/{z})", f"(H/{z})"                    # the window, in the fitted picture's pixels
    x0, y0 = f"((W-{cw})*{px})", f"((H-{ch})*{py})"
    x1, y2 = f"({x0}+{cw})", f"({y0}+{ch})"
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h},"
          f"perspective=x0='{x0}':y0='{y0}':x1='{x1}':y1='{y0}':x2='{x0}':y2='{y2}':x3='{x1}':y3='{y2}'"
          f":interpolation=cubic:eval=frame,format=yuv420p")
    return vf, w, h, frames, float(fps), move


def _no_sound(enc: list[str]) -> list[str]:
    i = enc.index("-c:a")
    return enc[:i] + enc[i + 2:]


def dress_command(verb: str, src: Path, options: dict, out: Path, probe: dict | None = None,
                  folder: Path | None = None) -> tuple[list[str], dict]:
    """(the one ffmpeg command a dressing needs, what to tell the maker). Files it needs (the
    words, the vignette's mask) are written into `folder`; nothing else is touched."""
    ff = ["ffmpeg", "-n", "-hide_banner", "-v", "error"]
    said: dict = {}
    if verb == "ken_burns":
        vf, w, h, frames, fps, move = ken_burns_filter(options)
        said.update(width=w, height=h, move=move, frames=frames)
        return ff + ["-loop", "1", "-framerate", f"{fps:g}", "-i", str(src), "-vf", vf, "-frames:v", str(frames),
                     "-an", *_no_sound(picture.video_encode(VIDEO_CRF)), str(out)], said
    probe = probe or _probe(src)
    if verb == "extract_audio":
        if not probe["has_audio"]:
            raise StudioRefused(f"{src.name} has no sound to take out.")
        fmt = _word(options, "format", AUDIO_FORMATS, "mp3")
        said["format"] = fmt
        return ff + ["-i", str(src), "-map", "0:a:0", "-vn", *_AUDIO_OUT[fmt], str(out)], said
    if not probe["has_video"]:
        raise StudioRefused(f"{src.name} has no picture to dress.")
    base = ff + ["-i", str(src)]
    maps = ["-map", "0:v:0", "-map", "0:a?"]
    if verb == "text":
        words = clean_words(options.get("text"))
        if not words:
            raise StudioRefused("text needs options {text: 'the words'}.")
        if len(words) > TEXT_MAX_CHARS:
            raise StudioRefused(f"text takes up to {TEXT_MAX_CHARS} characters; put longer words on in parts.")
        total = probe["seconds"] or 0.0
        start = hands.parse_clock(options.get("start"), "start") or 0.0
        end = hands.parse_clock(options.get("end"), "end")
        duration = hands.parse_clock(options.get("duration"), "duration")
        if end is not None and duration is not None:
            raise StudioRefused("Give text an end or a duration, not both.")
        if total and start >= total:
            raise StudioRefused(f"start ({start:g} s) is past the end of the video ({total:.1f} s).")
        if end is None:
            end = start + duration if duration is not None else total
        if end <= start:
            raise StudioRefused("end should come after start.")
        if total and end > total:
            said["note_time"] = f"The video ends at {total:.1f} s, so the words stop there."
            end = total
        font = None
        if options.get("font"):
            font = hands._readable(str(options["font"]), "font")
            if font.suffix.lower() not in (".ttf", ".otf", ".ttc"):
                raise StudioRefused("font should be a .ttf, .otf or .ttc file.")
        color = _color(options.get("color"))
        shadow = _flag(options, "shadow", True)
        if not has_filter("drawtext"):
            raise StudioRefused("This ffmpeg was built without its drawtext filter (it needs libfreetype), so it "
                                "can't put words on a video.")
        plan = text_plan(words, probe["width"], probe["height"], options, font)
        if folder is None:
            raise StudioRefused("text needs a folder for its words.")
        vf = text_filters(plan, start, end, total or end, color, shadow, folder)
        said.update(lines=plan["lines"], font=plan["font"], font_chosen=plan["font_why"], size=plan["size"],
                    position=plan["position"], shown_from=round(start, 3), shown_to=round(end, 3))
        if plan["dropped"]:
            said["left_out"] = plan["dropped"]
            said["note"] = (f"No font on this computer can draw {' '.join(plan['dropped'])}, so "
                            f"{'it was' if len(plan['dropped']) == 1 else 'they were'} left out. Give a font "
                            f"that has {'it' if len(plan['dropped']) == 1 else 'them'} with options font=.")
        return base + maps + ["-vf", vf, *picture.video_encode(VIDEO_CRF), str(out)], said
    if verb == "grain":
        n = _number(options, "intensity", 0, 1, default=0.1)
        strength = round(n * 100, 3)
        mode = _word(options, "mode", GRAIN_MODES, "film")
        flags = "u" if _flag(options, "static", False) else "t+u"
        if mode == "film":            # brightness only, like film grain
            noise = f"noise=c0s={strength:g}:c0f={flags}"
        elif mode == "digital":       # brightness, with a little colour speckle, like a camera sensor
            noise = (f"noise=c0s={strength:g}:c0f={flags}:c1s={strength / 2:g}:c1f={flags}"
                     f":c2s={strength / 2:g}:c2f={flags}")
        else:                         # every channel the same: strongly coloured specks
            noise = f"noise=alls={strength:g}:allf={flags}"
        said.update(mode=mode, intensity=n)
        # ffmpeg's own noise filter: strength = intensity x 100, t+u animated or u static, c0 for
        # brightness, c1/c2 for chroma, alls for every channel. The encode is studio_picture's, with
        # its size ceiling. crf 23 alone smooths most of the grain away (0% kept at 0.05 and 29% at
        # 0.1 on a flat grey clip), so -tune grain tells x264 to keep fine noise: 44% at 0.1.
        enc = picture.video_encode(picture.GRAIN_CRF)
        i = enc.index("-crf")
        enc[i:i] = ["-tune", "grain"]
        return base + maps + ["-vf", f"format=yuv420p,{noise}", *enc, str(out)], said
    if verb == "vignette":
        intensity = _number(options, "intensity", 0, 1, default=0.5)
        radius = _number(options, "radius", 0, 1, default=0.45)
        smooth = _number(options, "smoothness", 0, 1, default=0.5)
        if folder is None:
            raise StudioRefused("vignette needs a folder for its mask.")
        mask = vignette_mask(probe["width"], probe["height"], intensity, radius, smooth, folder / "vignette_mask.png")
        graph = ("[0:v]format=gbrp[v];[1:v]format=gbrp[m];"
                 "[v][m]blend=all_mode=multiply:shortest=1,format=yuv420p[out]")
        said.update(intensity=intensity, radius=radius, smoothness=smooth)
        return base + ["-loop", "1", "-i", str(mask), "-filter_complex", graph, "-map", "[out]", "-map", "0:a?",
                       *picture.video_encode(VIDEO_CRF), str(out)], said
    if verb == "speed":
        factor = _number(options, "factor", 0.25, 4)
        if factor is None:
            raise StudioRefused("speed needs options {factor: 0.5 for half speed, 2 for double}.")
        cmd = base + ["-vf", f"setpts=(PTS-STARTPTS)/{factor:g},fps={probe['fps']:g}"]
        if probe["has_audio"]:
            cmd += ["-af", f"asetpts=PTS-STARTPTS,{_atempo(factor)}", *picture.video_encode(VIDEO_CRF, audio="aac")]
        else:
            cmd += ["-an", *_no_sound(picture.video_encode(VIDEO_CRF))]
        said.update(factor=factor, seconds_before=round(probe["seconds"], 3),
                    note_speed=("Slowed down, every frame is shown longer (frames are repeated, not invented)."
                                if factor < 1 else "Sped up, some frames are skipped.")
                    + (" The sound is retimed with it, at the same pitch." if probe["has_audio"]
                       else " The video had no sound."))
        return cmd + [str(out)], said
    if verb == "resize":
        w, h, fit = resize_frame(probe, options)
        if fit == "cover":
            vf = f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h},setsar=1"
            said["fitted"] = ("cover: scaled until the frame is full, then the middle kept; nothing is "
                              "stretched and there are no bars")
        else:
            vf = (f"scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos,"
                  f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1")
            said["fitted"] = "contain: the whole picture kept, with black bars where the shapes differ"
        said.update(width=w, height=h, was=f"{probe['width']}x{probe['height']}")
        return base + maps + ["-vf", vf, *picture.video_encode(VIDEO_CRF), str(out)], said
    if verb == "crop":
        w = _number(options, "width", 16, 7680)
        h = _number(options, "height", 16, 7680)
        if w is None or h is None:
            raise StudioRefused("crop needs width and height in pixels (x and y are optional; blank = centred).")
        w, h = _even(w), _even(h)
        sw, sh = probe["width"], probe["height"]
        if w > sw or h > sh:
            raise StudioRefused(f"A {w}x{h} crop is bigger than the {sw}x{sh} video.")
        x = _number(options, "x", 0, 7680)
        y = _number(options, "y", 0, 7680)
        x = int((sw - w) / 2) if x is None else int(x)
        y = int((sh - h) / 2) if y is None else int(y)
        if x + w > sw or y + h > sh:
            raise StudioRefused(f"A {w}x{h} crop at x={x}, y={y} runs past the edge of the {sw}x{sh} video.")
        said.update(width=w, height=h, x=x, y=y)
        return base + maps + ["-vf", f"crop={w}:{h}:{x}:{y},setsar=1", *picture.video_encode(VIDEO_CRF),
                              str(out)], said
    raise StudioRefused(f"verb should be one of {', '.join(DRESS_VERBS)}, not '{verb}'.")


# ── the tool ───────────────────────────────────────────────────────────────

def _verb(verb) -> str:
    word = plain_word(verb).replace("-", "_").replace(" ", "_")
    return _VERB_SAY.get(word, word)


def estimate_work(verb: str, probe: dict, options: dict) -> float:
    """Seconds of ffmpeg work this dressing should take on this desktop."""
    if verb == "ken_burns":
        w, h = _size(options.get("size"))
        seconds = _number(options, "seconds", 1, 120, default=6.0)
    else:
        w, h = probe.get("width") or 1920, probe.get("height") or 1080
        seconds = probe.get("seconds") or 0.0
        if verb == "speed":
            seconds /= _number(options, "factor", 0.25, 4, default=1.0)
        if verb == "resize":
            try:
                rw, rh, _ = resize_frame(probe, options)
                w, h = max(w, rw), max(h, rh)
            except StudioRefused:
                pass
    return seconds * (w * h) / (1920 * 1080) * _WORK_PER_1080P_S.get(verb, 0.5)


def _next_step(out: Path, verb: str) -> str:
    return ((f"film_look(what='{out}') to see it." if verb != "extract_audio" else f"music_hear('{out}') to hear it.")
            + " It is a working file in your studio folder; it reaches the owner only when you studio_publish it.")


def video_dress(identity: str, verb: str, input: str, options: dict | None = None, out_name: str = "",
                *, _spawn=None) -> dict:
    maker = hands._stamp(identity)
    verb = _verb(verb)
    if verb not in DRESS_VERBS:
        raise StudioRefused(f"verb should be one of {', '.join(DRESS_VERBS)}, not '{verb}'.")
    if options is not None and not isinstance(options, dict):
        raise StudioRefused("options should be a set of names and values, like {\"factor\": 0.5}.")
    options = {str(k).strip().lower(): v for k, v in dict(options or {}).items()}
    unused = sorted(k for k in options if k not in DRESS_OPTIONS[verb])
    src = hands._readable(input, "input")
    ext = src.suffix.lower()
    if verb == "ken_burns" and ext not in picture.STILL_EXT:
        raise StudioRefused(f"ken_burns takes one still picture (png, jpg or webp); {src.name} isn't one.")
    if verb != "ken_burns" and ext not in VIDEO_EXT:
        raise StudioRefused(f"{verb} takes a video (mp4, mov, webm, mkv); {src.name} isn't one"
                            + (". To make a still move, use verb ken_burns." if ext in IMAGE_EXT else "."))
    probe = None if verb == "ken_burns" else _probe(src)
    out_ext = "." + _word(options, "format", AUDIO_FORMATS, "mp3") if verb == "extract_audio" else ".mp4"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    slug = film_door._slug(out_name)
    work = hands._work_dir(maker)
    if slug:
        out = hands._unused(work / f"{slug}{out_ext}")          # a chosen name is never overwritten
    else:                                                        # a made-up one steps on: _2, _3...
        base = f"{src.stem}_{verb}_{stamp}"
        out = next(p for p in (work / f"{base}{'' if n == 1 else f'_{n}'}{out_ext}" for n in range(1, 1000))
                   if not p.exists())
    folder = work / f".dress_{stamp}_{secrets.token_hex(3)}"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        cmd, said = dress_command(verb, src, options, out, probe, folder)
        work_s = estimate_work(verb, probe or {}, options)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    if unused:
        said["options_not_used"] = unused
        said["note_options"] = (f"{verb} doesn't use {', '.join(unused)}, so {'it was' if len(unused) == 1 else 'they were'} "
                                f"left alone. It takes {', '.join(DRESS_OPTIONS[verb])}.")
    if work_s > INLINE_WORK_S:
        return _start_job(maker, verb, src, out, cmd, folder, said, work_s, _spawn)
    began = time.monotonic()
    try:
        proc = picture._encode_with_audio_fallback(cmd, out, timeout=INLINE_LIMIT_S)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    took = round(time.monotonic() - began, 1)
    if proc.returncode != 0 or not out.is_file() or not out.stat().st_size:
        out.unlink(missing_ok=True)
        tail = (proc.stderr or proc.stdout or "").strip()[-500:]
        raise StudioRefused(f"The {verb} didn't come out: {tail or 'ffmpeg said nothing (exit ' + str(proc.returncode) + ')'}")
    result = hands.media_info(str(out))
    result.update(verb=verb, made_from=str(src), took_seconds=took, **said, next_step=_next_step(out, verb))
    return result


# ── a long dressing: a background job ──────────────────────────────────────

def _start_job(maker: str, verb: str, src: Path, out: Path, cmd: list[str], folder: Path, said: dict,
               work_s: float, _spawn=None) -> dict:
    job_id, stamp = film_door._new_job_id(maker)
    job_dir = film_door.JOBS / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    plan_file = job_dir / "dress_plan.json"
    plan_file.write_text(json.dumps({"job_id": job_id, "cmd": cmd, "out": str(out), "scratch": str(folder),
                                     "verb": verb}, ensure_ascii=False, indent=1), encoding="utf-8")
    job = {"job_id": job_id, "kind": "command", "made_by": maker, "title": f"dress {src.stem} ({verb})",
           "label": f"video dress ({verb}, {src.name})", "heavy": True, "status": "queued",
           "created_at": stamp.isoformat(timespec="seconds"), "limit_s": JOB_LIMIT_S, "out": str(out),
           "steps": [{"cmd": [sys.executable, "-X", "utf8", "-m", "services.studio_dress", "run", str(plan_file)],
                      "cwd": str(hands.ROOT)}],
           "note": "Takes the studio's heavy lock (one heavy job at a time) and waits for any film render to finish."}
    try:
        job = film_door._hand_off(job, _spawn or hands._spawn_runner)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return {"ok": True, "status": "queued", "job_id": job["job_id"], "verb": verb, "out": str(out),
            "made_from": str(src), "estimated_seconds": round(work_s), **said,
            "why_a_job": (f"This one is about {round(work_s)} s of work, longer than a tool call should wait, so the "
                          f"studio holds it as a job (under the heavy lock, never beside a song timing or a render) and wakes "
                          f"you when it lands."),
            "next_step": (f"film_render_status(job_id='{job['job_id']}') says how it is going. When it wakes you: "
                          + _next_step(out, verb))}


def run_plan(plan_path: str, *, _busy=None, _sleep=time.sleep) -> int:
    """The job's one step (python -m services.studio_dress run <plan>), inside the heavy lock: wait for
    any film render, run the command (sound made aac if mp4 can't hold it), clean up. Returns 0 if made."""
    from services import studio_depth
    plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    out = Path(plan["out"])
    try:
        studio_depth._wait_for_renders(plan["job_id"], _sleep, _busy)
        print(f"[studio_dress] {plan['verb']}: " + " ".join(plan["cmd"]), flush=True)
        proc = picture._encode_with_audio_fallback([str(c) for c in plan["cmd"]], out, timeout=JOB_LIMIT_S)
        if proc.stderr:
            print(proc.stderr[-2000:], flush=True)
    finally:
        shutil.rmtree(plan["scratch"], ignore_errors=True)
    if proc.returncode != 0 or not out.is_file() or not out.stat().st_size:
        out.unlink(missing_ok=True)
        return proc.returncode or 1
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "run":
        sys.exit(run_plan(sys.argv[2]))
    sys.exit("usage: python -m services.studio_dress run <dress_plan.json>")
