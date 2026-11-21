"""Studio picture: colour, finishing moves and the music-video maker, as tools a companion can just call."""

# ANAM GUIDE: STUDIO PICTURE (the picture-and-motion half of the studio, without a shell)
# What: one module behind five tools, registered from here by register(mcp) (the hook at the
#   bottom of scripts/anam_context_mcp.py calls it):
#   picture_palette       the main colours of a picture (or a song's cover art, or a video frame)
#                         as hex + share, a swatch strip PNG, and lyric-video colours from them.
#   picture_grade         ONE .cube LUT on a still or a video, so both get the same grade.
#                         Four built-in looks (warm, cool, dusk, faded) are written as real
#                         .cube files in data/studio/luts/ the first time they are asked for.
#   video_dress           the finishing verbs: text, grain, vignette, speed, resize, crop,
#                         extract_audio, and ken_burns (a still -> motion). The verbs live in
#                         services/studio_dress.py, on plain ffmpeg; only the tool's wrapper is
#                         registered here, in register() below.
#   shot_map              a timed song -> a plain-markdown shot map in the shape directors already
#                         write by hand (sections, one row per lyric, an empty shot cell), plus
#                         shots.json for the next tool.
#   music_video_assemble  shots ({start, clip}) + the song -> ONE HyperFrames project
#                         data/films/hf-mv-<title>/ with the clips on a timeline, the lyric-video
#                         backdrop in the gaps, the song as the one audio track and the timed
#                         lyrics on top. It must pass `hf.cmd check` with 0 errors; it never
#                         renders (the film door owns rendering, receipts and the wake).
# Why: making things should need as little shell as possible. Without this, a music video
#   meant one hand-built HyperFrames project per shot, each rendered and joined by hand, from
#   shot maps with no times on them.
# Reuses services.studio_hands (never copies or edits it): the maker stamp, the read roots,
#   the work folder, never-overwrite, song lookup, the timing cache, lines_for_props, HF_STYLE.
# Laws: the maker is stamped, never typed · nothing is ever overwritten (ffmpeg runs with -n) ·
#   paths are resolved, then checked against the read roots · every program it runs gets an
#   environment with every key, token and password taken out. studio_dress keeps the same laws.
# This module never imports the sticker book or coloring drawer, or names their folders
#   (tests/test_comfort_doors.py holds that line).
# Tests: tests/test_studio_picture.py.

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path

from config import DATA_DIR
from services import film_door
from services import studio_hands as hands
from services.studio_hands import (AUDIO_EXT, HF_STYLE, IMAGE_EXT, LOOKS, VIDEO_EXT, StudioRefused,
                                   _esc, _readable, _seconds, _stamp, _unused, _work_dir,
                                   cache_dir, lines_for_props)

LUTS: Path = DATA_DIR / "studio" / "luts"
LOOK_NAMES = ("warm", "cool", "dusk", "faded")
LOOK_CUBE_SIZE = 17
STILL_EXT = IMAGE_EXT - {".gif"}
MAX_CUBE_BYTES = 30_000_000
MIN_CONTRAST = 4.5                       # WCAG AA for body text
HOUSE_COLORS = {"pill": "rgba(43,121,112,0.90)", "text": "#FFF6E6", "glow": "rgba(255,206,150,0.14)",
                "bg_from": "#101826", "bg_to": "#3a2f3f"}   # the lyric video's own cream-on-teal
# video_dress's word lists (DRESS_VERBS, POSITIONS, KEN_BURNS_MOVES, GRAIN_MODES, RESIZE_ASPECTS,
# RESIZE_QUALITIES, RESIZE_FITS, AUDIO_FORMATS) live in services/studio_dress.py with its verbs.
MAX_SHOTS = 200
CHECK_LIMIT_S = 600
_SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSW|CREDENTIAL", re.I)

# One sane H.264 encode for every video the studio writes itself. Film grain is noise and
# noise doesn't compress, so without a bitrate ceiling a 10 s clip with grain or a grade can
# reach 100 MB or more. Measured on a 10 s 1080p testsrc with heavy grain (strength 30):
# crf 18 = 152 MB, crf 23 = 81 MB, crf 23 with this ceiling = 16 MB in 6.6 s. Clean footage
# stays far under the ceiling (0.5 MB at crf 18), so the ceiling only bites on noise. Audio is
# copied as it is (re-encoded to aac only if mp4 can't hold it).
VIDEO_MAXRATE = "12M"
VIDEO_BUFSIZE = "24M"
GRADE_CRF = 18
GRAIN_CRF = 23           # grain is noise on purpose: 18 kept every speck at 15x the size
# crf 23 alone smooths most of the grain away (a flat grey clip kept 0% of it at intensity 0.05,
# 29% at 0.1), so studio_dress adds -tune grain to this same encode (44% kept at 0.1, 86% at
# 0.2), and the ceiling above still holds the size.


def video_encode(crf: int, audio: str = "copy") -> list[str]:
    audio_args = ["-c:a", "copy"] if audio == "copy" else ["-c:a", "aac", "-b:a", "192k"]
    return ["-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-maxrate", VIDEO_MAXRATE,
            "-bufsize", VIDEO_BUFSIZE, "-pix_fmt", "yuv420p", *audio_args, "-movflags", "+faststart"]


def _encode_with_audio_fallback(cmd: list[str], out: Path, *, timeout: int, cwd: str | None = None):
    """Run an ffmpeg command built with video_encode(audio='copy'); if mp4 can't hold the source's
    sound as it is (an opus or vorbis track, say), run it once more with the sound made into aac."""
    proc = _run_clean(cmd, timeout=timeout, cwd=cwd)
    if proc.returncode != 0 and "-c:a" in cmd and cmd[cmd.index("-c:a") + 1] == "copy":
        out.unlink(missing_ok=True)
        i = cmd.index("-c:a")
        proc = _run_clean(cmd[:i] + ["-c:a", "aac", "-b:a", "192k"] + cmd[i + 2:], timeout=timeout, cwd=cwd)
    return proc


# ── small shared pieces ────────────────────────────────────────────────────

def clean_env() -> dict:
    """The environment with every key, token, secret and password taken out (no program the
    studio runs needs one, and some read an API key for optional features), and UTF-8 forced
    so a curly quote can't crash a Python tool printing to a pipe."""
    env = {k: v for k, v in os.environ.items() if not _SECRET_NAME.search(k)}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def _run_clean(cmd: list[str], timeout: int = 1500, cwd: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, cwd=cwd, stdin=subprocess.DEVNULL, env=clean_env())


def _fresh(folder: Path, stem: str, ext: str) -> Path:
    """A name in folder that nothing has yet: stem.ext, then stem_2.ext, stem_3.ext..."""
    folder.mkdir(parents=True, exist_ok=True)
    stem = film_door._slug(stem) or "made"
    for n in range(1, 1000):
        p = folder / (f"{stem}{ext}" if n == 1 else f"{stem}_{n}{ext}")
        if not p.exists():
            return p
    raise StudioRefused(f"{folder} already holds a thousand files called {stem}; give it a new name.")


def _stamp_now() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def _said(proc: subprocess.CompletedProcess) -> str:
    return (proc.stderr or proc.stdout or "").strip()[-500:] or "no message"


# ── colour: palettes ───────────────────────────────────────────────────────

def _hex(rgb) -> str:
    return "#%02X%02X%02X" % tuple(int(max(0, min(255, round(c)))) for c in rgb[:3])


def luminance(rgb) -> float:
    """WCAG relative luminance of an sRGB colour (0-255 channels)."""
    out = []
    for c in rgb[:3]:
        c = max(0.0, min(255.0, float(c))) / 255.0
        out.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]


def contrast(a, b) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return round((la + 0.05) / (lb + 0.05), 2)


def palette_of(im, colors: int = 6) -> list[dict]:
    """The main colours of a Pillow image, by median cut. [{hex, rgb, share}], biggest first."""
    from PIL import Image
    small = im.convert("RGB")
    small.thumbnail((256, 256))
    q = small.quantize(colors=colors, method=Image.Quantize.MEDIANCUT)
    pal = q.getpalette() or []
    counts = q.getcolors(colors * 4) or []
    total = sum(n for n, _ in counts) or 1
    rows = []
    for n, idx in sorted(counts, reverse=True):
        rgb = tuple(pal[idx * 3: idx * 3 + 3])
        rows.append({"hex": _hex(rgb), "rgb": list(rgb), "share": round(n / total, 3)})
    return rows


def _swatch_strip(rows: list[dict], out: Path) -> Path:
    from PIL import Image, ImageDraw, ImageFont
    w, h = 140, 150
    strip = Image.new("RGB", (w * len(rows), h), (18, 18, 20))
    draw = ImageDraw.Draw(strip)
    try:
        font = ImageFont.truetype("arial.ttf", 18)
    except OSError:
        font = ImageFont.load_default()
    for i, r in enumerate(rows):
        draw.rectangle([i * w, 0, (i + 1) * w - 1, h - 40], fill=tuple(r["rgb"]))
        draw.text((i * w + 8, h - 36), f"{r['hex']}  {round(r['share'] * 100)}%", fill=(240, 236, 226), font=font)
    strip.save(out)
    return out


def _picture_from(source: Path, maker: str) -> tuple[Path, str]:
    """The picture to read colours from: the file itself, a song's cover art, or a video's middle frame."""
    ext = source.suffix.lower()
    if ext in STILL_EXT or ext == ".gif":
        return source, "picture"
    folder = _work_dir(maker) / "palettes"
    folder.mkdir(parents=True, exist_ok=True)
    if ext in AUDIO_EXT:
        out = folder / f"{film_door._slug(source.stem) or 'song'}_cover_{hands.song_key(source)}.png"
        if not out.is_file():
            proc = _run_clean(["ffmpeg", "-v", "error", "-n", "-i", str(source), "-map", "0:v:0",
                               "-frames:v", "1", str(out)], timeout=120)
            if proc.returncode != 0 or not out.is_file():
                out.unlink(missing_ok=True)
                raise StudioRefused(f"{source.name} has no cover art I can pull out (media_info shows "
                                    f"cover_art when it has one).")
        return out, "cover art"
    if ext in VIDEO_EXT:
        out = _fresh(folder, f"{source.stem}_frame", ".png")
        at = max(0.0, _seconds(source) / 2)
        proc = _run_clean(["ffmpeg", "-v", "error", "-n", "-ss", f"{at:.3f}", "-i", str(source),
                           "-frames:v", "1", str(out)], timeout=120)
        if proc.returncode != 0 or not out.is_file():
            out.unlink(missing_ok=True)
            raise StudioRefused(f"ffmpeg couldn't pull a frame from {source.name}: {_said(proc)}")
        return out, f"the frame at {at:.1f} s"
    raise StudioRefused(f"{source.name} isn't a picture, a song with cover art, or a video.")


def _scaled_to(rgb, most_luminance: float):
    """The same hue, darkened until its luminance is at most most_luminance."""
    rgb = [float(c) for c in rgb[:3]]
    for _ in range(60):
        if luminance(rgb) <= most_luminance:
            break
        rgb = [c * 0.93 for c in rgb]
    return [round(c) for c in rgb]


def _mix(a, b, t: float):
    return [round(x + (y - x) * t) for x, y in zip(a[:3], b[:3])]


def _rgba(rgb, alpha: float) -> str:
    return f"rgba({int(rgb[0])},{int(rgb[1])},{int(rgb[2])},{alpha:.2f})"


def lyric_colors(rows: list[dict], minimum: float = MIN_CONTRAST) -> dict:
    """Lyric-video colours (pill, text, glow, bg_from, bg_to) from a palette, checked for
    readability. If the words would not stay readable (WCAG contrast below `minimum`, text on
    the pill and on the backdrop), it falls back to the default cream-on-teal."""
    if not rows:
        return dict(HOUSE_COLORS, fell_back=True, why="there were no colours to read")
    # chroma, not HSV saturation: a near-black green has high saturation but almost no colour
    sat = [(max(r["rgb"][:3]) - min(r["rgb"][:3])) / 255 for r in rows]
    lum = [luminance(r["rgb"]) for r in rows]
    by_light = sorted(range(len(rows)), key=lambda i: lum[i])
    lightest, darkest = rows[by_light[-1]]["rgb"], rows[by_light[0]]["rgb"]
    vivid = [i for i in range(len(rows)) if sat[i] >= 0.15] or list(range(len(rows)))
    # the pill wants a colour with some body: vivid first, and neither near-black nor near-white
    pill_i = max(vivid, key=lambda i: rows[i]["share"] * (0.3 + sat[i]) * (1.0 if 0.03 < lum[i] < 0.7 else 0.25))
    pill = _scaled_to(rows[pill_i]["rgb"], 0.13)
    text = _mix(lightest, (255, 255, 255), 0.6)
    bg_from = _scaled_to(darkest, 0.012)
    bg_to = _scaled_to(rows[pill_i]["rgb"], 0.035)
    glow_pool = [i for i in range(len(rows)) if lum[i] > 0.3] or [by_light[-1]]
    glow = rows[max(glow_pool, key=lambda i: sat[i])]["rgb"]
    pill_seen = _mix(bg_from, pill, 0.9)          # the pill is 90% opaque over the backdrop
    on_pill, on_bg = contrast(text, pill_seen), contrast(text, bg_to)
    out = {"pill": _rgba(pill, 0.90), "text": _hex(text), "glow": _rgba(glow, 0.14),
           "bg_from": _hex(bg_from), "bg_to": _hex(bg_to),
           "contrast": {"text_on_pill": on_pill, "text_on_backdrop": on_bg, "minimum": minimum}}
    if on_pill < minimum or on_bg < minimum:
        return dict(HOUSE_COLORS, contrast=out["contrast"], fell_back=True,
                    why=f"the words would be hard to read in these colours (contrast {min(on_pill, on_bg)} "
                        f"is under {minimum}), so this is the default cream on teal",
                    tried={k: out[k] for k in ("pill", "text", "glow", "bg_from", "bg_to")})
    out["fell_back"] = False
    return out


def hf_style_overrides(colors: dict) -> str:
    """CSS lines that recolour HF_STYLE's lyric look. Append them after HF_STYLE inside <style>."""
    if not colors:
        return ""
    for key in ("pill", "text", "glow", "bg_from", "bg_to"):
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}|rgba\(\d{1,3},\d{1,3},\d{1,3},[01](\.\d+)?\)", str(colors.get(key, ""))):
            raise StudioRefused(f"The colour '{key}' should be #RRGGBB or rgba(r,g,b,a).")
    return (f"      #root {{ color: {colors['text']}; }}\n"
            f"      .night {{ background: linear-gradient(150deg, {colors['bg_from']} 0%, {colors['bg_to']} 100%); }}\n"
            f"      #glow {{ background: radial-gradient(closest-side, {colors['glow']} 0%, rgba(0,0,0,0) 100%); }}\n"
            f"      .pill {{ background: {colors['pill']}; }}\n")


def picture_palette(identity: str, image: str, colors: int = 6) -> dict:
    from PIL import Image
    maker = _stamp(identity)
    try:
        n = int(colors)
    except (TypeError, ValueError):
        raise StudioRefused(f"colors should be a whole number, not '{colors}'.") from None
    if not 2 <= n <= 12:
        raise StudioRefused("colors should be between 2 and 12.")
    source = _readable(image, "picture")
    picture, read_from = _picture_from(source, maker)
    with Image.open(picture) as im:
        im.load()
        rows = palette_of(im, n)
    strip = _swatch_strip(rows, _fresh(_work_dir(maker) / "palettes", f"{source.stem}_palette", ".png"))
    return {"ok": True, "source": str(source), "read_from": read_from, "picture": str(picture),
            "colors": rows, "swatch": str(strip), "lyric_colors": lyric_colors(rows),
            "next_step": "look at the swatch strip. lyric_colors are ready for "
                         "music_video_assemble(colors='cover' or this picture's path)."}


def cover_colors(song: str) -> dict:
    """Lyric colours from a song's own cover art (for the lyric-video writer). Raises if it has none."""
    from PIL import Image
    audio, _title = hands._resolve_song(song)
    folder = hands.WORK / "_covers"
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{film_door._slug(audio.stem) or 'song'}_cover_{hands.song_key(audio)}.png"
    if not out.is_file():
        proc = _run_clean(["ffmpeg", "-v", "error", "-n", "-i", str(audio), "-map", "0:v:0",
                           "-frames:v", "1", str(out)], timeout=120)
        if proc.returncode != 0 or not out.is_file():
            out.unlink(missing_ok=True)
            raise StudioRefused(f"{audio.name} has no cover art I can pull out.")
    with Image.open(out) as im:
        im.load()
        rows = palette_of(im, 6)
    return dict(lyric_colors(rows), source=str(audio), cover=str(out))


# ── colour: one LUT for stills and video ───────────────────────────────────

def _clamp(x: float) -> float:
    return 0.0 if x < 0 else 1.0 if x > 1 else x


def _luma(r, g, b) -> float:
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _look_warm(r, g, b):
    # a little more red, a touch more green, less blue
    return r * 1.06 + 0.02, g * 1.01 + 0.005, b * 0.90


def _look_cool(r, g, b):
    return r * 0.92, g * 0.99 + 0.01, b * 1.05 + 0.03


def _look_dusk(r, g, b):
    # shadows lean violet, highlights lean amber, everything a little softer
    y = _luma(r, g, b)
    return (0.88 * r + 0.03 + 0.06 * y, 0.85 * g + 0.02, 0.85 * b + 0.10 * (1 - y) + 0.02)


def _look_faded(r, g, b):
    # a quarter less colour, lifted blacks, lowered whites (old print)
    y = _luma(r, g, b)
    r, g, b = (y + 0.75 * (c - y) for c in (r, g, b))
    return 0.08 + 0.84 * r, 0.08 + 0.84 * g, 0.09 + 0.80 * b


LOOK_FORMULAS = {"warm": _look_warm, "cool": _look_cool, "dusk": _look_dusk, "faded": _look_faded}


def cube_text(size: int, fn, title: str) -> str:
    """A .cube file: header, then size^3 rows with red changing fastest."""
    rows = [f'TITLE "{title}"', f"LUT_3D_SIZE {size}", "DOMAIN_MIN 0.0 0.0 0.0", "DOMAIN_MAX 1.0 1.0 1.0"]
    step = 1.0 / (size - 1)
    for bi in range(size):
        for gi in range(size):
            for ri in range(size):
                out = fn(ri * step, gi * step, bi * step)
                rows.append("%.6f %.6f %.6f" % tuple(_clamp(c) for c in out))
    return "\n".join(rows) + "\n"


def identity_cube(size: int = LOOK_CUBE_SIZE) -> str:
    return cube_text(size, lambda r, g, b: (r, g, b), "identity")


def look_cube(name: str) -> Path:
    """A built-in look's .cube file, written once into data/studio/luts/ and reused after."""
    name = str(name or "").strip().lower()
    if name not in LOOK_FORMULAS:
        raise StudioRefused(f"look should be one of {', '.join(LOOK_NAMES)}, not '{name}'.")
    path = LUTS / f"{name}.cube"
    if not path.is_file():
        LUTS.mkdir(parents=True, exist_ok=True)
        path.write_text(cube_text(LOOK_CUBE_SIZE, LOOK_FORMULAS[name], name), encoding="utf-8")
    return path


def read_cube(path: Path) -> tuple[int, list[tuple[float, float, float]]]:
    """(size, rows) of a 3D .cube file, red fastest. Refuses 1D LUTs and odd domains."""
    if path.stat().st_size > MAX_CUBE_BYTES:
        raise StudioRefused(f"{path.name} is too big to be a LUT I trust.")
    size, rows = 0, []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.upper().startswith("TITLE"):
            continue
        head = line.split()[0].upper()
        if head == "LUT_1D_SIZE":
            raise StudioRefused(f"{path.name} is a 1D LUT; only 3D .cube LUTs grade both stills and video.")
        if head == "LUT_3D_SIZE":
            size = int(line.split()[1])
            continue
        if head in ("DOMAIN_MIN", "DOMAIN_MAX"):
            want = "0" if head == "DOMAIN_MIN" else "1"
            if any(float(x) != float(want) for x in line.split()[1:4]):
                raise StudioRefused(f"{path.name} has a domain other than 0-1, which I can't read.")
            continue
        if head.startswith("LUT_"):
            continue
        try:
            r, g, b = (float(x) for x in line.split()[:3])
        except ValueError:
            raise StudioRefused(f"{path.name} has a line I can't read as a LUT row: '{line[:60]}'.") from None
        rows.append((r, g, b))
    if not 2 <= size <= 65:
        raise StudioRefused(f"{path.name} has no LUT_3D_SIZE between 2 and 65.")
    if len(rows) != size ** 3:
        raise StudioRefused(f"{path.name} says it is {size} points but has {len(rows)} rows, not {size ** 3}.")
    return size, rows


def blended_cube(size: int, rows, strength: float, title: str) -> str:
    """The same LUT at a strength: identity + strength x (lut - identity). Used for both stills and
    video, so a half-strength grade is the same half on each."""
    step = 1.0 / (size - 1)
    out = [f'TITLE "{title}"', f"LUT_3D_SIZE {size}", "DOMAIN_MIN 0.0 0.0 0.0", "DOMAIN_MAX 1.0 1.0 1.0"]
    i = 0
    for bi in range(size):
        for gi in range(size):
            for ri in range(size):
                base = (ri * step, gi * step, bi * step)
                out.append("%.6f %.6f %.6f" % tuple(_clamp(c0 + strength * (c - c0)) for c0, c in zip(base, rows[i])))
                i += 1
    return "\n".join(out) + "\n"


def grade_still(src: Path, size: int, rows, out: Path) -> Path:
    from PIL import Image, ImageFilter
    lut = ImageFilter.Color3DLUT(size, [c for row in rows for c in row], channels=3)
    with Image.open(src) as im:
        im.load()
        alpha = im.getchannel("A") if im.mode in ("RGBA", "LA") or "transparency" in im.info else None
        graded = im.convert("RGB").filter(lut)
        if alpha is not None:
            graded.putalpha(alpha.convert("L") if alpha.mode != "L" else alpha)
        if out.suffix.lower() in (".jpg", ".jpeg"):
            graded.convert("RGB").save(out, quality=95)
        else:
            graded.save(out)
    return out


def grade_video_command(src: Path, cube_name: str, out: Path) -> list[str]:
    """ffmpeg lut3d with the cube named relative to the cwd it runs in (filter paths with a drive
    colon need escaping, so the cube is always a plain file name in its own folder).
    Trilinear, the same interpolation Pillow's Color3DLUT uses for stills."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]+\.cube", cube_name):
        raise StudioRefused("The LUT's file name should be letters, numbers, - _ . only.")
    return ["ffmpeg", "-v", "error", "-n", "-i", str(src), "-map", "0:v:0", "-map", "0:a?",
            "-vf", f"lut3d=file={cube_name}:interp=trilinear", *video_encode(GRADE_CRF), str(out)]


def picture_grade(identity: str, source: str, lut: str = "", look: str = "", strength: float = 1.0,
                  name: str = "") -> dict:
    maker = _stamp(identity)
    lut, look = str(lut or "").strip(), str(look or "").strip().lower()
    if bool(lut) == bool(look):
        raise StudioRefused(f"Give one of lut (a .cube file) or look ({', '.join(LOOK_NAMES)}), not "
                            f"{'both' if lut else 'neither'}.")
    try:
        s = float(strength)
    except (TypeError, ValueError):
        raise StudioRefused(f"strength should be a number from 0 to 1, not '{strength}'.") from None
    if not 0 < s <= 1:
        raise StudioRefused("strength should be above 0 and at most 1 (1 = the full grade).")
    src = _readable(source, "picture or video")
    ext = src.suffix.lower()
    if ext not in STILL_EXT and ext not in VIDEO_EXT:
        raise StudioRefused(f"{src.name} isn't a png/jpg/webp picture or a video.")
    if look:
        cube = look_cube(look)
    else:
        cube = _readable(lut, "LUT")
        if cube.suffix.lower() != ".cube":
            raise StudioRefused(f"{cube.name} isn't a .cube LUT.")
    size, rows = read_cube(cube)
    grade_name = look or cube.stem
    folder = _work_dir(maker) / "graded"
    base = name or f"{src.stem}_{grade_name}" + ("" if s == 1 else f"_{round(s * 100)}")
    tmp_cube = None
    if s != 1 or not re.fullmatch(r"[A-Za-z0-9_.-]+\.cube", cube.name):
        text = blended_cube(size, rows, s, grade_name) if s != 1 else cube.read_text(encoding="utf-8", errors="replace")
        tmp_cube = _fresh(folder, f"_lut_{_stamp_now()}", ".cube")
        tmp_cube.write_text(text, encoding="utf-8")
        size, rows = read_cube(tmp_cube)
    use_cube = tmp_cube or cube
    began = time.monotonic()
    try:
        if ext in STILL_EXT:
            out = _unused(folder / f"{film_door._slug(base)}{ext}")
            grade_still(src, size, rows, out)
            result = {"ok": True, "kind": "picture", "path": str(out)}
        else:
            out = _unused(folder / f"{film_door._slug(base)}.mp4")
            proc = _encode_with_audio_fallback(grade_video_command(src, use_cube.name, out), out,
                                               timeout=3000, cwd=str(use_cube.parent))
            if proc.returncode != 0 or not out.is_file() or not out.stat().st_size:
                out.unlink(missing_ok=True)
                raise StudioRefused(f"The grade didn't come out: {_said(proc)}")
            # The clip's length, as video_dress (media_info) states it.
            result = {"ok": True, "kind": "video", "path": str(out), "seconds": _seconds(out)}
    finally:
        if tmp_cube:
            tmp_cube.unlink(missing_ok=True)
    # MB the way Windows Explorer counts them (1,048,576 bytes), as studio_hands.media_info does.
    result.update(megabytes=round(out.stat().st_size / 1_048_576, 2),
                  took_seconds=round(time.monotonic() - began, 1))
    result.update(lut=str(cube), look=look, strength=s, made_from=str(src),
                  next_step=(f"look('{result['path']}')" if result["kind"] == "picture"
                             else f"film_look(what='{result['path']}')")
                            + " to see it beside the original. The same LUT gives the same colour on a "
                              "still and on a video, so a cover and its video can match.")
    return result


# ── video_dress: the finishing verbs ───────────────────────────────────────
# The verbs are in services/studio_dress.py (plain ffmpeg); the tool's wrapper is registered
# below, in register(), beside the other picture tools.


# ── shot_map: a timed song -> the shot map directors already write ─────────

def _timed_cache(song: str) -> tuple[Path, str, Path, float]:
    audio, song_title = hands._resolve_song(song)
    cache = cache_dir(audio, song_title)
    if not (cache / "song.lines.json").is_file():
        raise StudioRefused(f"'{song_title}' isn't timed yet, so there are no times to plan shots on. "
                            f"Run song_prepare(song=...) first (or lyric_video_start, which times it too).")
    total = _seconds(audio)
    if total <= 0:
        raise StudioRefused(f"I can't read how long {audio.name} is.")
    return audio, song_title, cache, total


def _clock(t: float) -> str:
    t = max(0.0, float(t))
    return f"{int(t // 60)}:{t % 60:04.1f}"


def _bars(downbeats: list[float], start: float, end: float) -> int:
    return sum(1 for d in downbeats if start - 0.05 <= float(d) < end - 0.05)


def _check_spans(spans: list[dict], total: float, what: str = "shots") -> list[dict]:
    """[{name?, start, end}] sorted, inside the song, not overlapping."""
    out = []
    for i, s in enumerate(spans):
        if not isinstance(s, dict):
            raise StudioRefused(f"Each of the {what} should be an object like {{start, end}}.")
        try:
            start, end = float(s.get("start")), float(s.get("end"))
        except (TypeError, ValueError):
            raise StudioRefused(f"{what} #{i + 1} needs a start and an end in seconds.") from None
        if start < 0 or end <= start:
            raise StudioRefused(f"{what} #{i + 1} should end after it starts ({start:g} to {end:g}).")
        if end > total + 0.05:
            raise StudioRefused(f"{what} #{i + 1} ends at {_clock(end)}, past the end of the song ({_clock(total)}).")
        out.append({"name": str(s.get("name") or f"shot {i + 1}")[:60], "start": round(start, 3),
                    "end": round(min(end, total), 3)})
    out.sort(key=lambda s: s["start"])
    for a, b in zip(out, out[1:]):
        if b["start"] < a["end"] - 0.001:
            raise StudioRefused(f"'{a['name']}' ({_clock(a['start'])} to {_clock(a['end'])}) overlaps "
                                f"'{b['name']}' (from {_clock(b['start'])}). Shots take turns.")
    return out


def song_sections(lines: list[dict], total: float, downbeats: list[float], flagged: set,
                  shots: list[dict] | None = None) -> list[dict]:
    """Blocks of the song with their lines. Default: one block per [Section] run, the first from 0:00
    and each running until the next begins. With shots: the blocks are those spans."""
    timed = lines_for_props(lines, total)
    rows = [{"text": t["text"], "section": t.get("section") or "", "start": t["start"],
             "guessed": bool(t.get("guessed")), "flagged": t["text"] in flagged} for t in timed]
    if shots:
        blocks = [dict(s, lines=[r for r in rows if s["start"] - 0.001 <= r["start"] < s["end"]]) for s in shots]
    else:
        runs: list[dict] = []
        for r in rows:
            if not runs or r["section"] != runs[-1]["section_raw"]:
                runs.append({"section_raw": r["section"], "start": r["start"], "lines": []})
            runs[-1]["lines"].append(r)
        names = [r["section_raw"] or "Section" for r in runs]
        seen: dict[str, int] = {}
        for i, run in enumerate(runs):
            base = names[i]
            seen[base] = seen.get(base, 0) + 1
            run["name"] = (f"{base} {seen[base]}" if names.count(base) > 1 else base).upper()
            run["start"] = 0.0 if i == 0 else run["start"]
            run["end"] = runs[i + 1]["start"] if i + 1 < len(runs) else total
            run.pop("section_raw")
        blocks = runs
    for b in blocks:
        b["start"], b["end"] = round(b["start"], 3), round(b["end"], 3)
        b["seconds"] = round(b["end"] - b["start"], 1)
        b["bars"] = _bars(downbeats, b["start"], b["end"])
        b["clip"] = ""
    return blocks


def _unsheeted_in(block: dict, unsheeted: list[dict]) -> list[dict]:
    """The stretches of singing-with-no-sheet-words that fall (even partly) inside a block."""
    return [r for r in unsheeted if float(r["from"]) < block["end"] and float(r["to"]) > block["start"]]


def shot_map_markdown(*, title: str, maker: str, song: Path, total: float, bars: int, blocks: list[dict],
                      flagged: list[str], unsheeted: list[dict] | None, when: str, sung_check: bool = True,
                      check_note: str = "") -> str:
    # Short lines: the header is several lines, not one line of 600+ characters.
    out = [f"# {title}: Shot Map (timed)",
           f"*Made by {maker} from the song's own timing, {when}.*",
           f"*Song: {song.name}, {_clock(total)} long, {bars} bars.*", "", "**Check before you plan:**"]
    warn = []
    if flagged:
        warn.append("These lines' times may be wrong. The checker flagged them, so check by ear before you "
                    "plan a shot on them:")
        warn += [f'  - "{t}"' for t in flagged[:12]]
    if unsheeted:
        warn.append("There is singing with no words on the sheet, so no line is timed there:")
        warn += [f"  - {_clock(r['from'])} to {_clock(r['to'])}" for r in unsheeted]
    elif unsheeted is None:
        warn.append(check_note or ("The check for singing with no words on the sheet hasn't run on this song "
                                   "yet (song_prepare runs it), so an extra chorus could still be hiding."))
    elif not sung_check:
        warn.append("The check for singing with no words on the sheet hasn't run on this song yet "
                    "(song_prepare runs it), so an extra chorus could still be hiding.")
    out += [(w if w.startswith("  - ") else f"- {w}") for w in warn] or ["- Nothing flagged; every line's time looks honest."]
    out += ["", "**[CHECK]** = a line whose time the checker doubts.",
            "**[SIGNED]** = a shot the owner has approved (nothing in a fresh map is).",
            "Everything else is a suggestion. Fill each *shot:* with what the camera sees.",
            "*(Times are when each line starts. Each section runs until the next one begins.)*", "", "---", ""]
    for b in blocks:
        out.append(f"## {b['name']} · {_clock(b['start'])} – {_clock(b['end'])} · {b['seconds']:g} s · "
                   f"{b['bars']} bar{'' if b['bars'] == 1 else 's'}")
        out.append("**Shot:** ")
        gaps = _unsheeted_in(b, unsheeted or [])
        if not b["lines"] and not gaps:
            out.append("*(no words here: instrumental)*")
        items = [(line["start"], "line", line) for line in b["lines"]] + [(float(r["from"]), "gap", r) for r in gaps]
        for _at, kind, item in sorted(items, key=lambda x: x[0]):
            if kind == "gap":
                out.append(f"*(singing with no words on the sheet {_clock(item['from'])}-{_clock(item['to'])})*: shot: ")
                continue
            marks = (" **[CHECK]**" if item["flagged"] else "") + (" *(time guessed)*" if item["guessed"] else "")
            out.append(f'*"{item["text"]}"* `{_clock(item["start"])}`{marks}: shot: ')
        out.append("")
    out += ["---", "*Next: put a clip on each section in shots.json (its `clip` field), then "
                   "music_video_assemble(song, title, shots='<path to shots.json>').*", ""]
    return "\n".join(out)


# shot_map's shots may be a word instead of a list: "beat_map" = the owner's hand-keyed beat map
# from the song's folder (services/studio_beats.py), one block per beat.
SHOTS_WORDS = ("beat_map",)


def shot_map(identity: str, song: str, title: str = "", shots: list | str | None = None) -> dict:
    maker = _stamp(identity)
    from_beats = False
    if isinstance(shots, str):
        word = hands.plain_word(shots).replace(" ", "_")
        if word not in SHOTS_WORDS:
            raise StudioRefused(f"shots should be a list of {{name, start, end}}, or 'beat_map' for the owner's beat "
                                f"map, not '{shots}'.")
        from_beats = True
    audio, song_title, cache, total = _timed_cache(song)
    lines = json.loads((cache / "song.lines.json").read_text(encoding="utf-8"))
    timing = json.loads((cache / "timing.json").read_text(encoding="utf-8")) if (cache / "timing.json").is_file() else {}
    downbeats = [float(d) for d in timing.get("downbeats", [])]
    if from_beats:
        from services import studio_beats
        shots = studio_beats.beat_spans(identity, str(audio), total)
    spans = _check_spans(shots, total, "shots") if shots else None
    # The same best-effort singing check the lyric video runs, so a map never says unsheeted: []
    # for a song whose check has simply never run.
    hands._ensure_checked(cache)
    summary = hands._prepared_summary(cache)
    check = hands._read_check(cache)
    flagged = list(summary.get("weak_lines") or [])
    check_note = ""
    if not (cache / "song.check.json").is_file():
        unsheeted = None
        check_note = ("The check for singing with no words on the sheet hasn't run on this song yet "
                      "(song_prepare runs it), so an extra chorus could still be hiding.")
    elif check.get("error"):
        unsheeted = None
        check_note = hands._check_failed_sentence(check) + ". So an extra chorus could still be hiding."
    else:
        unsheeted = list(check.get("unsheeted") or [])
    blocks = song_sections(lines, total, downbeats, set(flagged), spans)
    name = " ".join(str(title or song_title).split())[:120] or song_title
    folder = _work_dir(maker) / "shot_maps" / (film_door._slug(name) or "song")
    md_path = _fresh(folder, "shot_map", ".md")
    suffix = md_path.stem[len("shot_map"):]
    json_path = folder / f"shots{suffix}.json"
    if json_path.exists():
        raise StudioRefused(f"{json_path.name} already exists, and the studio never overwrites.")
    when = datetime.now().strftime("%a %d %b %Y")
    md_path.write_text(shot_map_markdown(title=name, maker=maker, song=audio, total=total,
                                         bars=_bars(downbeats, 0, total + 1), blocks=blocks,
                                         flagged=flagged, unsheeted=unsheeted, when=when,
                                         sung_check=(cache / "song.check.json").is_file(),
                                         check_note=check_note), encoding="utf-8")
    record = {"title": name, "song": str(audio), "cache": str(cache), "seconds": total,
              "made_by": maker, "made_at": datetime.now().isoformat(timespec="seconds"),
              "flagged": flagged, "unsheeted": unsheeted,
              "sections": [{"name": b["name"], "start": b["start"], "end": b["end"], "seconds": b["seconds"],
                            "bars": b["bars"], "clip": "",
                            "lines": [{"text": l["text"], "start": l["start"],
                                       **({"flagged": True} if l["flagged"] else {}),
                                       **({"guessed": True} if l["guessed"] else {})} for l in b["lines"]]}
                           for b in blocks]}
    json_path.write_text(json.dumps(record, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return {"ok": True, "shot_map": str(md_path), "shots_json": str(json_path), "sections": len(blocks),
            "seconds": total, "flagged": flagged, "unsheeted": unsheeted,
            **({"unsheeted_note": check_note} if unsheeted is None else {}),
            "outline": [f"{b['name']} {_clock(b['start'])}-{_clock(b['end'])} ({b['bars']} bars)" for b in blocks],
            "next_step": "Open the map with read_text, go over it with the owner, and fill in the shots. Then make each shot (a "
                         "HyperFrames or Remotion render, video_dress ken_burns on a still, any mp4), put "
                         "its path in that section's clip in shots.json, and call "
                         f"music_video_assemble(song, title, shots='{json_path}')."}


# ── music_video_assemble: shots + song -> one HyperFrames project ──────────

def mv_project_name(title: str, version: str = "", shape: str = "landscape") -> str:
    """hf-mv-<title>[-version]; another shape adds its name (hf-mv-<title>-vertical[-v2]), so each
    shape is its own project and never lands on the landscape one."""
    base = ("hf-mv-" + (film_door._slug(title).replace("_", "-") or "song"))[:56].rstrip("-")
    shape = hands.check_shape(shape)
    if shape != "landscape":
        base = base[:55 - len(shape)].rstrip("-") + "-" + shape
    return f"{base}-{version}" if version else base


def _load_shots(shots) -> tuple[list, str]:
    if isinstance(shots, str):
        p = _readable(shots, "shots file")
        if p.suffix.lower() != ".json":
            raise StudioRefused("shots should be a list of {start, clip}, or the path of a shots.json.")
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            raise StudioRefused(f"{p.name} isn't readable JSON.") from None
        rows = data.get("sections") if isinstance(data, dict) else data
        return (rows if isinstance(rows, list) else []), str(p)
    if isinstance(shots, list):
        return shots, ""
    raise StudioRefused("shots should be a list of {start, clip} (or {start, end, clip}), or a shots.json path.")


def plan_shots(shots, total: float) -> tuple[list[dict], list[str]]:
    """Check every shot before anything is copied: readable clip, start/end in the song, no overlap."""
    rows, _from = _load_shots(shots)
    if len(rows) > MAX_SHOTS:
        raise StudioRefused(f"That is {len(rows)} shots; {MAX_SHOTS} is the most one video takes.")
    notes, given = [], []
    for i, s in enumerate(rows):
        if not isinstance(s, dict):
            raise StudioRefused(f"Shot #{i + 1} should be an object like {{start, clip}}.")
        if not str(s.get("clip") or "").strip():
            notes.append(f"shot #{i + 1} ({s.get('name') or 'unnamed'}) has no clip yet, so its span shows the backdrop")
            continue
        try:
            start = float(s.get("start"))
        except (TypeError, ValueError):
            raise StudioRefused(f"Shot #{i + 1} needs a start in seconds.") from None
        if start < 0:
            raise StudioRefused(f"Shot #{i + 1} starts before the song does.")
        if start >= total:
            raise StudioRefused(f"Shot #{i + 1} starts at {_clock(start)}, past the end of the song ({_clock(total)}).")
        end = s.get("end")
        if end not in (None, ""):
            try:
                end = float(end)
            except (TypeError, ValueError):
                raise StudioRefused(f"Shot #{i + 1}'s end should be seconds.") from None
            if end <= start:
                raise StudioRefused(f"Shot #{i + 1} ends before it starts.")
            if end > total + 0.05:
                raise StudioRefused(f"Shot #{i + 1} ends at {_clock(end)}, past the end of the song ({_clock(total)}).")
        clip = _readable(str(s["clip"]), "clip")
        ext = clip.suffix.lower()
        if ext not in VIDEO_EXT and ext not in STILL_EXT:
            raise StudioRefused(f"Shot #{i + 1}'s clip {clip.name} isn't a video (mp4/mov/webm/mkv) or a still (png/jpg/webp).")
        given.append({"i": i + 1, "name": str(s.get("name") or f"shot {i + 1}")[:60], "start": round(start, 3),
                      "end": None if end in (None, "") else round(float(end), 3), "clip": clip,
                      "kind": "video" if ext in VIDEO_EXT else "still"})
    if not given:
        raise StudioRefused("Not one shot has a clip yet. Put a video or a still in each shot's clip.")
    given.sort(key=lambda g: g["start"])
    for k, g in enumerate(given):
        nxt = given[k + 1]["start"] if k + 1 < len(given) else total
        if g["kind"] == "video":
            length = _seconds(g["clip"])
            if length <= 0:
                raise StudioRefused(f"I can't read how long shot #{g['i']}'s clip {g['clip'].name} is.")
            if g["end"] is None:
                g["end"] = round(min(g["start"] + length, nxt, total), 3)
            elif g["end"] - g["start"] > length + 0.05:
                notes.append(f"shot #{g['i']} asks for {g['end'] - g['start']:.1f} s but its clip is "
                             f"{length:.1f} s, so it ends early and the backdrop shows")
                g["end"] = round(g["start"] + length, 3)
        elif g["end"] is None:
            g["end"] = round(min(nxt, total), 3)
        g["end"] = round(min(g["end"], total), 3)
    for a, b in zip(given, given[1:]):
        if b["start"] < a["end"] - 0.001:
            raise StudioRefused(f"Shot #{a['i']} ({_clock(a['start'])} to {_clock(a['end'])}) overlaps shot "
                                f"#{b['i']} (from {_clock(b['start'])}). Shots take turns; give one an earlier end.")
    return given, notes


def _gaps(shots: list[dict], total: float) -> list[dict]:
    out, at = [], 0.0
    for s in shots:
        if s["start"] - at > 0.05:
            out.append({"from": round(at, 3), "to": s["start"]})
        at = max(at, s["end"])
    if total - at > 0.05:
        out.append({"from": round(at, 3), "to": round(total, 3)})
    return out


MV_STYLE = """
      .shot { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; display: block; }
      .still { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; display: block; }
      #mvveil { position: absolute; inset: 0;
                background: linear-gradient(180deg, rgba(8,12,18,0) 55%, rgba(8,12,18,0.45) 100%); }
"""


def mv_index_html(*, title: str, credit: str, look: str, song: str, seconds: float, shots: list[dict],
                  lines: list[dict], downbeats: list[float], colors: dict | None = None,
                  shape: str = "landscape", backdrop: str = "", beats: list[float] | None = None,
                  envelope: dict | None = None, figures: list[dict] | None = None) -> str:
    """One standalone HyperFrames composition: the shots on the video track, the lyric backdrop under
    them for the gaps, the song as the one audio track, and the lyric look of hf_index_html on top.

    shots: [{id, kind: video|still, src, start, end}] with src relative to the project.
    Kept to the hyperframes-core contract: timing on each <video> itself (no timed wrapper), videos
    muted and inline, audio with an id, one paused timeline registered under the root's id,
    fromTo for every start state, no CSS transform on a node GSAP moves, nothing random or clocked.
    shape: landscape (today's page), square or vertical. Every shot is fitted to it by MV_STYLE's
      object-fit: cover, centred: a centred cover-crop, never stretched, never black bars.
    backdrop: "" (today's page) or one of hands.BACKDROPS, drawn in #back, so it shows in the gaps
      between shots (a shot covers the whole frame) and under the words.
    figures: optional cut-outs from the figure closet (studio_figures.place_assets), dancing to the
      beats over the shots and clear of the words; absent = exactly today's page.
    """
    width, height = hands.shape_size(shape)
    deco = hands.hf_backdrop(backdrop, shape=shape, palette=colors or None, seconds=seconds, beats=beats,
                             downbeats=downbeats, envelope=envelope)
    total = round(float(seconds), 3)
    figs = {"css": "", "html": "", "js": []}
    if figures:
        from services import studio_figures      # lazily: it imports studio_hands
        opening = min(shots[0]["start"] if shots else total, lines[0]["start"] if lines else total)
        figs = studio_figures.figure_layer(
            figures, shape=shape, seconds=seconds, beats=beats, downbeats=downbeats,
            band=studio_figures.lyric_band(hands.check_shape(shape), look, lines),
            arrive=studio_figures.title_leaves(lines, seconds, opening))
    parts, moves = [], []
    for s in shots:
        start, dur = float(s["start"]), float(s["end"]) - float(s["start"])
        if s["kind"] == "video":
            parts.append(f'<video id="{s["id"]}" class="clip shot" src="{_esc(s["src"])}" data-start="{start:.3f}" '
                         f'data-duration="{dur:.3f}" data-track-index="1" muted playsinline></video>')
        else:
            parts.append(f'<section id="{s["id"]}" class="clip" data-start="{start:.3f}" data-duration="{dur:.3f}" '
                         f'data-track-index="1"><img id="{s["id"]}-img" class="still" src="{_esc(s["src"])}" alt="" />'
                         f'</section>')
            moves.append(f'tl.fromTo("#{s["id"]}-img", {{scale: 1.0}}, {{scale: 1.08, duration: {dur:.3f}, '
                         f'ease: "none"}}, {start:.3f});')
    first_shot = shots[0]["start"] if shots else total
    first_line = lines[0]["start"] if lines else total
    opening = min(first_shot, first_line)
    lyric_parts = []
    if lines and opening > 2.4:
        leave = max(opening - 0.5, 1.2)
        long = " long" if len(title) > 26 else ""
        lyric_parts.append(f'<section id="title-clip" class="clip centre" data-start="0" data-duration="{leave:.3f}" '
                           f'data-track-index="3"><div id="titlecard"><div class="title{long}">{_esc(title)}</div>'
                           + (f'<div class="credit">{_esc(credit)}</div>' if credit else "") + "</div></section>")
        moves.append('tl.fromTo("#titlecard", {opacity: 0, y: 18}, {opacity: 1, y: 0, duration: 0.8, ease: "power3.out"}, 0.3);')
        moves.append(f'tl.to("#titlecard", {{opacity: 0, duration: 0.6, ease: "power2.in"}}, {leave - 0.65:.3f});')
    for i, line in enumerate(lines):
        start, end = float(line["start"]), float(line["end"])
        clip_start = max(0.0, start - 0.3)
        clip_len = min(total, end + 0.4) - clip_start
        text = str(line["text"])
        head = (f'<section id="line-{i}" class="clip {"centre" if look == "kinetic" else "low"}" '
                f'data-start="{clip_start:.3f}" data-duration="{clip_len:.3f}" data-track-index="{4 + i % 2}">')
        if look == "kinetic":
            words = text.split()
            spans = "".join(f'<span class="w" id="l{i}w{k}">{_esc(w)}</span>' for k, w in enumerate(words))
            long = " long" if len(text) > 40 else ""
            lyric_parts.append(f'{head}<div class="kin{long}" id="l{i}">{spans}</div></section>')
            sung = max(end - start - 0.6, 0.4)
            for k in range(len(words)):
                at = max(clip_start, start + sung * k / max(len(words), 1) - 0.12)
                moves.append(f'tl.fromTo("#l{i}w{k}", {{opacity: 0, y: 22}}, '
                             f'{{opacity: 1, y: 0, duration: 0.22, ease: "power3.out"}}, {at:.3f});')
        else:
            long = " long" if len(text) > 46 else ""
            lyric_parts.append(f'{head}<div class="pill{long}" id="l{i}">{_esc(text)}</div></section>')
            moves.append(f'tl.fromTo("#l{i}", {{opacity: 0, y: 16}}, '
                         f'{{opacity: 1, y: 0, duration: 0.22, ease: "power3.out"}}, {max(clip_start, start - 0.22):.3f});')
        moves.append(f'tl.to("#l{i}", {{opacity: 0, duration: 0.35, ease: "power2.in"}}, {end:.3f});')
    if look == "kinetic" and lines:
        for d in downbeats:
            if 0 <= float(d) < total - 0.5:
                moves.append(f'tl.fromTo("#stage", {{scale: 1.018}}, {{scale: 1, duration: 0.45, ease: "power2.out"}}, {float(d):.3f});')
    moves.append(f'tl.fromTo("#glow", {{xPercent: -12, yPercent: 8}}, '
                 f'{{xPercent: 14, yPercent: -10, duration: {total:.3f}, ease: "none"}}, 0);')
    moves += deco["js"]
    moves += figs["js"]
    moves.append(f'tl.to({{}}, {{duration: 0.001}}, {max(total - 0.001, 0):.3f});')
    style = HF_STYLE + MV_STYLE + hf_style_overrides(colors or {}) + hands.shape_css(shape) + deco["css"] + figs["css"]
    body = "\n".join("      " + p for p in parts)
    lyric_body = "\n".join("        " + p for p in lyric_parts)
    script = "\n".join("      " + m for m in moves)
    return "\n".join([
        "<!doctype html>", '<html lang="en">', "  <head>", '    <meta charset="UTF-8" />',
        f'    <meta name="viewport" content="width={width}, height={height}" />',
        f"    <title>{_esc(title)}</title>",
        "    <!-- Written by Anam's studio picture (music_video_assemble). Don't edit by hand: to move a shot",
        "         or a clip, change shots.json and call music_video_assemble again with the next version. -->",
        '    <script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>',
        "    <style>" + style + "    </style>", "  </head>", "  <body>",
        f'    <div id="root" data-composition-id="main" data-start="0" data-duration="{total:.3f}" '
        f'data-fps="30" data-width="{width}" data-height="{height}">',
        f'      <div id="back"><div class="night"></div><div id="glow"></div>{deco["html"]}</div>',
        body,
        '      <div id="mvveil"></div>' if lines else "",
        *([f'      {figs["html"]}'] if figs["html"] else []),
        '      <div id="stage">', lyric_body, "      </div>",
        f'      <audio id="song" src="{_esc(song)}" data-start="0" data-duration="{total:.3f}" '
        f'data-track-index="10" data-volume="1"></audio>',
        "    </div>", "    <script>", "      const tl = gsap.timeline({ paused: true });", script,
        '      window.__timelines["main"] = tl;', "      tl.seek(0);", "    </script>", "  </body>", "</html>", ""])


def check_counts(text: str) -> dict:
    """The numbers out of `hf.cmd check`: lint errors/warnings, runtime errors, and whether it passed."""
    clean = re.sub(r"\x1b\[[0-9;]*m", "", text or "")
    lint = re.search(r"(\d+)\s+error\(s\),\s*(\d+)\s+warning\(s\)", clean)
    # A lint with nothing to say prints "Lint / 0 errors, 0 warnings" (hyperframes 0.8.78) instead of
    # "N error(s), N warning(s)"; without this second pattern a clean project read as errors=None.
    lint = lint or re.search(r"Lint\s*\n\s*\S*\s*(\d+)\s+errors?,\s*(\d+)\s+warnings?", clean)
    runtime = re.search(r"Runtime\s*\n\s*\S*\s*(\d+)\s+errors?,\s*(\d+)\s+warnings?", clean)
    return {"errors": int(lint.group(1)) if lint else None, "warnings": int(lint.group(2)) if lint else None,
            "runtime_errors": int(runtime.group(1)) if runtime else None,
            "passed": bool(re.search(r"Check passed", clean)) and not re.search(r"Check failed", clean)}


def _hf_check(project: Path) -> tuple[dict, str]:
    proc = hands._run([str(film_door.HF_CMD), "check"], timeout=CHECK_LIMIT_S, cwd=str(project))
    text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    counts = check_counts(text)
    counts["passed"] = counts["passed"] and proc.returncode == 0 and counts["errors"] == 0
    return counts, text


def _resolve_colors(colors: str, audio: Path, maker: str) -> dict:
    from PIL import Image
    pick = str(colors or "").strip()
    if not pick or pick.lower() == "house":
        return {}
    src = audio if pick.lower() == "cover" else _readable(pick, "picture for the colours")
    picture, _ = _picture_from(src, maker)
    with Image.open(picture) as im:
        im.load()
        return lyric_colors(palette_of(im, 6))


def music_video_assemble(identity: str, song: str, title: str, shots, lyrics: bool = True, look: str = "pills",
                         made_for: str = "", version: str = "", colors: str = "", credit: str = "",
                         shape: str = "landscape", backdrop: str = "", figures=None, *, _check=None) -> dict:
    maker = _stamp(identity)
    clean_title = " ".join(str(title or "").split())[:120]
    if not clean_title:
        raise StudioRefused("A music video needs a title, so its versions can find each other.")
    look = hands.check_look(look)
    shape = hands.check_shape(shape)
    backdrop = hands.check_backdrop(backdrop)
    ver = str(version or "").strip().lower()
    if ver and not re.fullmatch(r"v\d{1,3}", ver):
        raise StudioRefused(f"version should look like v2, not '{version}'.")
    if _check is None:
        try:
            film_door._need_hyperframes()
        except film_door.FilmRefused as exc:
            raise StudioRefused(str(exc)) from None
    audio, song_title = hands._resolve_song(song)
    total = _seconds(audio)
    if total <= 0:
        raise StudioRefused(f"I can't read how long {audio.name} is.")
    cache = cache_dir(audio, song_title)
    lines: list[dict] = []
    downbeats: list[float] = []
    timing: dict = {}
    if (cache / "timing.json").is_file():
        timing = json.loads((cache / "timing.json").read_text(encoding="utf-8"))
        downbeats = timing.get("downbeats", [])
    if backdrop and not timing:
        raise StudioRefused(f"'{song_title}' isn't timed yet, and a backdrop moves on its beats. Run "
                            f"song_prepare(song=...) first, or leave backdrop blank.")
    if lyrics:
        if not (cache / "song.lines.json").is_file():
            raise StudioRefused(f"'{song_title}' isn't timed yet, so its words can't go on screen. Run "
                                f"song_prepare(song=...) first, or pass lyrics=false for a video with no words.")
        lines = lines_for_props(json.loads((cache / "song.lines.json").read_text(encoding="utf-8")), total)
    planned, notes = plan_shots(shots, total)
    wanted_figures = []
    if figures not in (None, "", []):
        from services import studio_figures      # lazily: it imports studio_hands
        wanted_figures = studio_figures.parse_figures(figures, total, alive_ok=False)
    palette = _resolve_colors(colors, audio, maker)
    name = mv_project_name(clean_title, ver, shape)
    project = film_door.FILMS / name
    if project.exists():
        raise StudioRefused(f"data/films/{name} already exists, and the studio never overwrites. "
                            f"Give it a version (v2, v3).")
    envelope = None
    if backdrop:
        try:
            envelope = hands.song_envelope(cache, audio, timing)
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            raise StudioRefused(f"I couldn't read the song's loudness for the backdrop ({exc}); "
                                f"leave backdrop blank, or try again.") from None
    try:
        assets = project / "assets"
        assets.mkdir(parents=True)
        song_name = "song" + audio.suffix.lower()
        shutil.copy2(audio, assets / song_name)
        for font in ("georgia.ttf", "georgiai.ttf"):
            if (hands.HF_FONTS / font).is_file():
                shutil.copy2(hands.HF_FONTS / font, assets / font)
        placed = []
        for n, s in enumerate(planned, 1):
            asset = f"shot_{n:02d}{s['clip'].suffix.lower()}"
            shutil.copy2(s["clip"], assets / asset)
            placed.append({"id": f"shot-{n}", "kind": s["kind"], "src": f"assets/{asset}", "start": s["start"],
                           "end": s["end"], "name": s["name"], "from": str(s["clip"])})
        (project / "hyperframes.json").write_text(json.dumps({
            "$schema": "https://hyperframes.heygen.com/schema/hyperframes.json",
            "registry": "https://raw.githubusercontent.com/heygen-com/hyperframes/main/registry",
            "paths": {"blocks": "compositions", "components": "compositions/components", "assets": "assets"},
            "media": {"autoProxy": True}}, indent=2) + "\n", encoding="utf-8")
        (project / "package.json").write_text(json.dumps(
            {"name": name, "private": True, "type": "module"}, indent=2) + "\n", encoding="utf-8")
        (project / "lines.json").write_text(json.dumps(
            {"lines": lines, "look": look, "seconds": total}, ensure_ascii=False, indent=1), encoding="utf-8")
        record = {"title": clean_title, "made_by": maker, "made_for": str(made_for or "").strip()[:40],
                  "version": ver, "song": str(audio), "seconds": total, "lyrics": bool(lyrics), "look": look,
                  "shape": shape, "size": list(hands.shape_size(shape)), "backdrop": backdrop or "none",
                  "colors": palette or "house", "shots": placed, "gaps": _gaps(placed, total), "notes": notes,
                  "made_at": datetime.now().isoformat(timespec="seconds")}
        (project / "shots.json").write_text(json.dumps(record, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        placed_figures = None
        if wanted_figures:
            from services import studio_figures
            placed_figures = studio_figures.place_assets(wanted_figures, assets)
            record["figures"] = [{k: f.get(k) for k in ("figure", "move", "place", "size", "from", "to", "then")}
                                 for f in wanted_figures]
            (project / "shots.json").write_text(json.dumps(record, ensure_ascii=False, indent=1) + "\n",
                                                encoding="utf-8")
        (project / "index.html").write_text(mv_index_html(
            title=clean_title, credit=" ".join(str(credit or "").split())[:80], look=look,
            song=f"assets/{song_name}", seconds=total, shots=placed, lines=lines, downbeats=downbeats,
            colors=palette, shape=shape, backdrop=backdrop, beats=timing.get("beats", []),
            envelope=envelope, figures=placed_figures), encoding="utf-8")
        counts, said = (_check or _hf_check)(project)
    except StudioRefused:
        shutil.rmtree(project, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(project, ignore_errors=True)
        raise StudioRefused(f"The project couldn't be built: {exc}") from None
    if not counts.get("passed"):
        shutil.rmtree(project, ignore_errors=True)
        bad = [l.strip() for l in re.sub(r"\x1b\[[0-9;]*m", "", said).splitlines() if "✗" in l or "error" in l.lower()]
        raise StudioRefused(f"HyperFrames check found {counts.get('errors')} error(s), so the project was taken "
                            f"down again: {' | '.join(bad[:6])[:700] or said.strip()[-500:]}")
    render = (f"film_render_start(studio='hyperframes', composition='{name}', title='{clean_title}'"
              + (f", made_for='{record['made_for']}'" if record["made_for"] else "")
              + (f", version='{ver}'" if ver else "")
              + (f", out_name='{film_door._slug(clean_title)[:60 - len(shape) - 1].rstrip('_')}_{shape}'"
                 if shape != "landscape" else "") + ")")
    return {"ok": True, "project": name, "folder": str(project), "seconds": total, "shots": len(placed),
            "gaps": record["gaps"], "lyric_lines": len(lines), "colors": palette or "house",
            "shape": shape, "size": record["size"], "backdrop": backdrop or "none",
            "check": counts, "notes": notes,
            "next_step": f"film_look(what='{name}', at='<a few seconds inside a shot, a gap and a line>') to "
                         f"snapshot it in about ten seconds (nothing is rendered yet). When it looks right: "
                         f"{render}. To change a shot, edit shots and assemble again with the next version."}


# ── the tools ──────────────────────────────────────────────────────────────

def register(mcp) -> None:
    """Add this module's tools to the anam-context server (called by scripts/anam_context_mcp.py)."""
    import asyncio

    async def _call(fn, *args, refused: str = "Not done", **kwargs):
        try:
            return await asyncio.to_thread(lambda: fn(*args, **kwargs))
        except StudioRefused as exc:
            raise ValueError(f"{refused}: {exc}") from None

    @mcp.tool(annotations={"readOnlyHint": False})
    async def picture_palette(identity: str, image: str, colors: int = 6) -> dict:
        """THE COLOURS OF A PICTURE: its main colours as hex and share, a swatch strip, and lyric colours.

        Words we reach for: colour palette, what colours are in this picture, pick colours from the
        cover art, match the song's cover, swatches, hex codes, dominant colours, colour scheme.
        image: a picture, a song with cover art (Suno mp3s carry one: its cover is read), or a
          video (its middle frame is read).
        colors: how many (2-12, default 6).
        Returns the colours biggest first, a swatch strip PNG in your studio work folder, and
        lyric_colors (pill, text, glow, bg_from, bg_to) checked for readable contrast; if the
        words would be hard to read, they fall back to the default cream on teal.
        """
        return await _call(globals()["picture_palette"], identity, image, colors, refused="Not read")

    @mcp.tool(annotations={"readOnlyHint": False})
    async def picture_grade(identity: str, source: str, lut: str = "", look: str = "", strength: float = 1.0,
                            name: str = "") -> dict:
        """COLOUR-GRADE A PICTURE OR VIDEO with one LUT, so a still and its video match.

        Words we reach for: colour grade, apply a LUT, cube file, warm it up, cool it down, make it
        look like dusk, faded film look, match the colours, same grade on the video and the cover.
        source: a png/jpg/webp picture or a video.
        Give ONE of: lut (a .cube file) or look ("warm", "cool", "dusk", "faded": built-in LUTs kept
          as real .cube files in data/studio/luts/, so you can hand them to Remotion or Krita too).
        strength: 0-1 (1 = the full grade; 0.5 = halfway, the same half on stills and video).
        name: a name for the result. The result is a NEW file in your studio work folder; the
        original is never touched and nothing is overwritten.
        """
        return await _call(globals()["picture_grade"], identity, source, lut, look, strength, name,
                           refused="Not graded")

    @mcp.tool(annotations={"readOnlyHint": False})
    async def video_dress(identity: str, verb: str, input: str, options: dict | None = None,
                          out_name: str = "") -> dict:
        """DRESS A VIDEO: words on it, film grain, a vignette, speed, size, crop, its sound, or a still made to move.

        Words we reach for: put text on the video, title on screen, add grain, film grain, vignette,
        slow motion, speed up, resize the video, vertical 9:16, crop the video, pull the audio out,
        ken burns, slow zoom on a picture, make a still move, push in on the painting, pan across.
        verb and its options (times in seconds or m:ss):
          text           video  {text, position: bottom|top|center|top-left..., start, end (or duration), size, color, font: a .ttf}
          grain          video  {intensity 0-1 (0.1), mode: film|digital|color, static}
          vignette       video  {intensity 0-1 (0.5), radius 0-1 (0.45), smoothness 0-1 (0.5)}
          speed          video  {factor 0.25-4: 0.5 is half speed; the sound moves with it}
          resize         video  {width, height, aspect: 16:9|9:16|1:1|4:3|4:5|21:9, quality, fit: cover|contain}
          crop           video  {width, height, x, y (blank = centred)}
          extract_audio  video  {format: mp3|aac|wav|ogg|flac}
          ken_burns      still  {seconds (6), move: in|out|left|right|up|down, zoom 1-2 (1.15), size 1920x1080, fps 30}
        text: written as you wrote it, quotes and all, in Georgia, the lyric videos' font (other
        fonts fill in what it can't draw); long words wrap to fit, and they fade in and out.
        resize never stretches: cover crops the middle (the default), contain adds bars.
        A long dressing (grain on a whole song, say) comes back as a job_id: the studio holds it as
        a job and wakes you when it lands. The result is a NEW file in your studio work folder; nothing is
        overwritten. For trim, merge, swap_audio, fade or frames-to-video use video_cut.
        """
        from services import studio_dress
        return await _call(studio_dress.video_dress, identity, verb, input, options, out_name,
                           refused="Not dressed")

    @mcp.tool(annotations={"readOnlyHint": False})
    async def shot_map(identity: str, song: str, title: str = "", shots: list[dict] | str | None = None) -> dict:
        """PLAN A MUSIC VIDEO: a timed shot map of a song, one block per section, a row per lyric, a cell for each shot.

        Words we reach for: shot map, shot list, plan the music video, storyboard the song, when does
        the chorus start, how long is the verse, how many bars, section times, plan shots on the lyrics.
        song: a path from song_find, or a few words of its title. It must be timed already
          (song_prepare, or lyric_video_start, does that); this refuses and says so if not.
        title: the video's name (blank = the song's).
        shots: optional [{name, start, end}] spans instead of one block per [Section], or
          "beat_map": one block per beat of the hand-keyed beat map in the song's folder (its words
          name each block; it refuses while two of its beats overlap, since blocks take turns).
        Writes a plain-markdown map in the shape directors already write (## SECTION with its start
        to end, seconds and bars; *"lyric"* with its time and an empty shot cell; [CHECK] on lines
        the checker doubts) and shots.json for music_video_assemble. The header names every flagged
        line and any singing with no words on the sheet, so nobody plans a shot on a wrong time.
        """
        return await _call(globals()["shot_map"], identity, song, title, shots, refused="No shot map")

    @mcp.tool(annotations={"readOnlyHint": False})
    async def music_video_assemble(identity: str, song: str, title: str, shots: list[dict] | str,
                                   lyrics: bool = True, look: str = "pills", made_for: str = "",
                                   version: str = "", colors: str = "", credit: str = "",
                                   shape: str = "landscape", backdrop: str = "",
                                   figures: list | str | None = None) -> dict:
        """ASSEMBLE A MUSIC VIDEO: your shots and the song become ONE HyperFrames project, words on top.

        Words we reach for: put the shots together, assemble the music video, join my shots to the song,
        build the music video, cut the video to the song, add the lyrics over my clips, edit the shots in,
        vertical music video, square, 9:16 for Reels or TikTok, bars or a pulse in the gaps.
        song: a path from song_find, or a few words of its title.
        shots: [{start, clip}] or [{start, end, clip}] in seconds, or the path of a shots.json from
          shot_map with each section's clip filled in. A clip is a video (a shot you rendered, a
          video_dress ken_burns, any mp4) or a still (shown for its span with a gentle push). Gaps
          show the lyric video's backdrop. Shots may not overlap or run past the song.
        lyrics: true lays the timed words over the shots (the song must be timed). look: pills|kinetic.
        colors: "" (the default cream on teal), "cover" (from the song's cover art), or a picture's path.
        shape: "landscape" (default, 1920x1080), "square" (1080x1080) or "vertical" (1080x1920).
          Every shot is fitted by a centred cover-crop: filled edge to edge, never stretched, no
          black bars (so frame the subject near the middle). Another shape is its own project,
          hf-mv-<title>-<shape>[-version].
        backdrop: blank (none), "bars", "wash" or "pulse": moves with the song's beats and
          loudness in the gaps between shots (the song must be timed). Same as lyric_video_start's.
        figures: cut-outs from the figure closet dancing over the shots to the song's beat, the same
          as lyric_video_start's: a figure name, then a move, place and size, such as
          ["sage-wave sway right"] or ["sage-wave sway right small from 0:12 until 0:48 then hop"].
          figure_closet lists the names you have.
        Builds data/films/hf-mv-<title>[-version]/, checks it with HyperFrames (0 errors or it is
        taken down) and does NOT render. Next: film_look(what=<project>) to snapshot it, then
        film_render_start(studio='hyperframes', composition=<project>, title=...) (next_step
        spells it out, with an out_name for a square or vertical one).
        """
        return await _call(globals()["music_video_assemble"], identity, song, title, shots, lyrics, look,
                           made_for, version, colors, credit, shape, backdrop, figures, refused="Not assembled")
