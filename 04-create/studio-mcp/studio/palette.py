"""Colour: a picture's main colours, readable lyric colours from a song's cover, and one colour grade
(a .cube LUT) that gives the same colour on a still and on a video.

  picture_palette   the main colours of a picture (or a song's cover art, or a video's middle frame),
                    a swatch strip, and lyric colours checked for readable contrast.
  picture_grade     one LUT on a still (Pillow) or a video (ffmpeg lut3d), trilinear both ways, so a
                    cover and its video match. Four built-in looks are small formulas you can read.

Every result is a NEW file in the maker's work folder; nothing is ever overwritten.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path

from . import config
from .common import (AUDIO_EXT, IMAGE_EXT, VIDEO_EXT, StudioRefused, maker as maker_label, next_free,
                     plain_word, readable, seconds_of, slug, unused)

GRADE_LOOKS = ("warm", "cool", "dusk", "faded")
LOOK_CUBE_SIZE = 17
STILL_EXT = IMAGE_EXT - {".gif"}
MAX_CUBE_BYTES = 30_000_000
MIN_CONTRAST = 4.5                       # WCAG AA for body text
COVER_NAMES = ("cover", "folder", "artwork", "front")
# One sane H.264 encode for every video this module writes: grain and noise don't compress, so a
# bitrate ceiling keeps a short clip from coming out hundreds of megabytes; clean footage stays far
# under it. Audio is copied as it is (made aac only if mp4 can't hold it).
VIDEO_MAXRATE = "12M"
VIDEO_BUFSIZE = "24M"
GRADE_CRF = 18
_SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSW|CREDENTIAL", re.I)


def default_colors() -> dict:
    from .hyperframes import DEFAULT_COLORS
    return dict(DEFAULT_COLORS)


def clean_env() -> dict:
    """The environment with every key, token, secret and password taken out, and UTF-8 forced."""
    env = {k: v for k, v in os.environ.items() if not _SECRET_NAME.search(k)}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def _run_clean(cmd: list[str], timeout: int = 1500, cwd: str | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout, cwd=cwd, stdin=subprocess.DEVNULL, env=clean_env())
    except FileNotFoundError:
        raise StudioRefused(f"{cmd[0]} isn't installed or isn't on PATH.") from None


def _said(proc) -> str:
    return (proc.stderr or proc.stdout or "").strip()[-500:] or "no message"


def video_encode(crf: int, audio: str = "copy") -> list[str]:
    audio_args = ["-c:a", "copy"] if audio == "copy" else ["-c:a", "aac", "-b:a", "192k"]
    return ["-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-maxrate", VIDEO_MAXRATE,
            "-bufsize", VIDEO_BUFSIZE, "-pix_fmt", "yuv420p", *audio_args, "-movflags", "+faststart"]


def _encode_with_audio_fallback(cmd: list[str], out: Path, *, timeout: int, cwd: str | None = None):
    proc = _run_clean(cmd, timeout=timeout, cwd=cwd)
    if proc.returncode != 0 and "-c:a" in cmd and cmd[cmd.index("-c:a") + 1] == "copy":
        out.unlink(missing_ok=True)
        i = cmd.index("-c:a")
        proc = _run_clean(cmd[:i] + ["-c:a", "aac", "-b:a", "192k"] + cmd[i + 2:], timeout=timeout, cwd=cwd)
    return proc


# ── palettes ───────────────────────────────────────────────────────────────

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


def _font(size: int):
    from PIL import ImageFont
    for name in ("DejaVuSans.ttf", "arial.ttf", "Arial.ttf", "LiberationSans-Regular.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _swatch_strip(rows: list[dict], out: Path) -> Path:
    from PIL import Image, ImageDraw
    w, h = 140, 150
    strip = Image.new("RGB", (w * max(1, len(rows)), h), (18, 18, 20))
    draw = ImageDraw.Draw(strip)
    font = _font(18)
    for i, r in enumerate(rows):
        draw.rectangle([i * w, 0, (i + 1) * w - 1, h - 40], fill=tuple(r["rgb"]))
        draw.text((i * w + 8, h - 36), f"{r['hex']}  {round(r['share'] * 100)}%", fill=(240, 236, 226), font=font)
    strip.save(out)
    return out


def _key(path: Path) -> str:
    import hashlib
    h = hashlib.sha256(str(path.stat().st_size).encode())
    with open(path, "rb") as fh:
        h.update(fh.read(1 << 20))
    return h.hexdigest()[:8]


def _embedded_cover(audio: Path, folder: Path) -> Path | None:
    """The picture a song file carries inside it (its attached cover art), pulled out once by ffmpeg."""
    out = folder / f"{slug(audio.stem) or 'song'}_cover_{_key(audio)}.png"
    if out.is_file():
        return out
    folder.mkdir(parents=True, exist_ok=True)
    proc = _run_clean([config.load().ffmpeg, "-v", "error", "-n", "-i", str(audio), "-map", "0:v:0",
                       "-frames:v", "1", str(out)], timeout=120)
    if proc.returncode != 0 or not out.is_file() or not out.stat().st_size:
        out.unlink(missing_ok=True)
        return None
    return out


def _cover_beside(audio: Path) -> Path | None:
    """A cover picture in the song's own folder: cover.png, folder.jpg, artwork.*, or <song name>.png."""
    names = [*COVER_NAMES, audio.stem]
    for p in sorted(audio.parent.iterdir()) if audio.parent.is_dir() else []:
        if p.is_file() and p.suffix.lower() in STILL_EXT and p.stem.lower() in [n.lower() for n in names]:
            return p
    return None


def _picture_from(source: Path, maker: str) -> tuple[Path, str]:
    """The picture to read colours from: the file itself, a song's cover art, or a video's middle frame."""
    ext = source.suffix.lower()
    if ext in IMAGE_EXT:
        return source, "picture"
    folder = config.load().work_dir(maker) / "palettes"
    if ext in AUDIO_EXT:
        cover = _embedded_cover(source, folder)
        if cover:
            return cover, "cover art"
        beside = _cover_beside(source)
        if beside:
            return beside, f"the cover picture beside the song ({beside.name})"
        raise StudioRefused(f"{source.name} has no cover art inside it and no cover picture beside it "
                            f"(cover.png, folder.jpg or {source.stem}.png).")
    if ext in VIDEO_EXT:
        out = next_free(folder, f"{slug(source.stem) or 'video'}_frame", ".png")
        at = max(0.0, seconds_of(source) / 2)
        proc = _run_clean([config.load().ffmpeg, "-v", "error", "-n", "-ss", f"{at:.3f}", "-i", str(source),
                           "-frames:v", "1", str(out)], timeout=120)
        if proc.returncode != 0 or not out.is_file():
            out.unlink(missing_ok=True)
            raise StudioRefused(f"ffmpeg couldn't pull a frame from {source.name}: {_said(proc)}")
        return out, f"the frame at {at:.1f} s"
    raise StudioRefused(f"{source.name} isn't a picture, a song with cover art, or a video.")


def _scaled_to(rgb, most_luminance: float):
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
    """Lyric-video colours (pill, text, glow, bg_from, bg_to) from a palette, checked for readability.
    If the words would not stay readable (WCAG contrast below `minimum`, text on the pill and on the
    backdrop), it falls back to the default cream on teal and says why."""
    if not rows:
        return dict(default_colors(), fell_back=True, why="there were no colours to read")
    # chroma, not HSV saturation: a near-black green has high saturation but almost no colour
    sat = [(max(r["rgb"][:3]) - min(r["rgb"][:3])) / 255 for r in rows]
    lum = [luminance(r["rgb"]) for r in rows]
    by_light = sorted(range(len(rows)), key=lambda i: lum[i])
    lightest, darkest = rows[by_light[-1]]["rgb"], rows[by_light[0]]["rgb"]
    vivid = [i for i in range(len(rows)) if sat[i] >= 0.15] or list(range(len(rows)))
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
        return dict(default_colors(), contrast=out["contrast"], fell_back=True,
                    why=f"the words would be hard to read in these colours (contrast {min(on_pill, on_bg)} "
                        f"is under {minimum}), so this is the default cream on teal",
                    tried={k: out[k] for k in ("pill", "text", "glow", "bg_from", "bg_to")})
    out["fell_back"] = False
    return out


def style_overrides(colors: dict) -> str:
    """CSS lines that recolour the lyric look. Appended after the base style inside <style>."""
    if not colors:
        return ""
    for key in ("pill", "text", "glow", "bg_from", "bg_to"):
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}|rgba\(\d{1,3},\d{1,3},\d{1,3},[01](\.\d+)?\)", str(colors.get(key, ""))):
            raise StudioRefused(f"The colour '{key}' should be #RRGGBB or rgba(r,g,b,a).")
    return (f"      #root {{ color: {colors['text']}; }}\n"
            f"      .night {{ background: linear-gradient(150deg, {colors['bg_from']} 0%, {colors['bg_to']} 100%); }}\n"
            f"      #glow {{ background: radial-gradient(closest-side, {colors['glow']} 0%, rgba(0,0,0,0) 100%); }}\n"
            f"      .pill {{ background: {colors['pill']}; }}\n")


def colors_of(source: Path, maker: str = "") -> dict:
    """Lyric colours from any picture, song (its cover) or video (its middle frame)."""
    from PIL import Image
    picture, read_from = _picture_from(source, maker_label(maker))
    with Image.open(picture) as im:
        im.load()
        rows = palette_of(im, 6)
    return dict(lyric_colors(rows), source=str(source), read_from=read_from, picture=str(picture))


def cover_colors(audio) -> dict:
    """Lyric colours from a song's own cover art (inside the file, or a cover picture beside it)."""
    return colors_of(Path(audio), "companion")


def resolve_colors(colors, audio: Path, maker: str = "") -> dict:
    """music_video_assemble's colors: "" or "default" -> {} (the default look), "cover", or a picture's path."""
    pick = str(colors or "").strip()
    if not pick or plain_word(pick) == "default":
        return {}
    src = Path(audio) if plain_word(pick) == "cover" else readable(pick, "picture for the colours")
    read = colors_of(src, maker)
    return {k: read[k] for k in ("pill", "text", "glow", "bg_from", "bg_to")}


def picture_palette(identity: str, image: str, colors: int = 6) -> dict:
    from PIL import Image
    who = maker_label(identity)
    try:
        n = int(colors)
    except (TypeError, ValueError):
        raise StudioRefused(f"colors should be a whole number, not '{colors}'.") from None
    if not 2 <= n <= 12:
        raise StudioRefused("colors should be between 2 and 12.")
    source = readable(image, "picture")
    picture, read_from = _picture_from(source, who)
    with Image.open(picture) as im:
        im.load()
        rows = palette_of(im, n)
    strip = _swatch_strip(rows, next_free(config.load().work_dir(who) / "palettes",
                                          f"{slug(source.stem) or 'picture'}_palette", ".png"))
    return {"ok": True, "source": str(source), "read_from": read_from, "picture": str(picture),
            "colors": rows, "swatch": str(strip), "lyric_colors": lyric_colors(rows),
            "next_step": "Look at the swatch strip. lyric_colors are ready for lyric_video_start(colors='cover') "
                         "or music_video_assemble(colors='cover' or this picture's path)."}


# ── one LUT for stills and video ───────────────────────────────────────────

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
    # a quarter less colour, lifted blacks, lowered whites (an old print)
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


def look_cube(name: str) -> Path:
    """A built-in look's .cube file, written once into STUDIO_HOME/luts/ and reused after."""
    name = plain_word(name)
    if name not in LOOK_FORMULAS:
        raise StudioRefused(f"look should be one of {', '.join(GRADE_LOOKS)}, not '{name}'.")
    folder = config.load().home / "luts"
    path = folder / f"{name}.cube"
    if not path.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(cube_text(LOOK_CUBE_SIZE, LOOK_FORMULAS[name], name), encoding="utf-8")
    return path


def read_cube(path: Path) -> tuple[int, list[tuple[float, float, float]]]:
    """(size, rows) of a 3D .cube file, red fastest. Refuses 1D LUTs and odd domains."""
    if path.stat().st_size > MAX_CUBE_BYTES:
        raise StudioRefused(f"{path.name} is too big to be a LUT this studio trusts.")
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
                raise StudioRefused(f"{path.name} has a domain other than 0-1, which this studio can't read.")
            continue
        if head.startswith("LUT_"):
            continue
        try:
            r, g, b = (float(x) for x in line.split()[:3])
        except ValueError:
            raise StudioRefused(f"{path.name} has a line that isn't a LUT row: '{line[:60]}'.") from None
        rows.append((r, g, b))
    if not 2 <= size <= 65:
        raise StudioRefused(f"{path.name} has no LUT_3D_SIZE between 2 and 65.")
    if len(rows) != size ** 3:
        raise StudioRefused(f"{path.name} says it is {size} points but has {len(rows)} rows, not {size ** 3}.")
    return size, rows


def blended_cube(size: int, rows, strength: float, title: str) -> str:
    """The same LUT at a strength: identity + strength x (lut - identity), used for stills and video
    alike, so a half-strength grade is the same half on each."""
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
        alpha = im.getchannel("A") if im.mode in ("RGBA", "LA") else None
        graded = im.convert("RGB").filter(lut)
        if alpha is not None:
            graded.putalpha(alpha)
        if out.suffix.lower() in (".jpg", ".jpeg"):
            graded.convert("RGB").save(out, quality=95)
        else:
            graded.save(out)
    return out


def grade_video_command(src: Path, cube_name: str, out: Path) -> list[str]:
    """ffmpeg lut3d with the cube named relative to the folder it runs in (a filter path with a drive
    colon would need escaping, so the cube is always a plain file name). Trilinear, the same
    interpolation Pillow uses for stills."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]+\.cube", cube_name):
        raise StudioRefused("The LUT's file name should be letters, numbers, - _ . only.")
    return [config.load().ffmpeg, "-v", "error", "-n", "-i", str(src), "-map", "0:v:0", "-map", "0:a?",
            "-vf", f"lut3d=file={cube_name}:interp=trilinear", *video_encode(GRADE_CRF), str(out)]


def picture_grade(identity: str, source: str, lut: str = "", look: str = "", strength: float = 1.0,
                  name: str = "") -> dict:
    who = maker_label(identity)
    lut, look = str(lut or "").strip(), plain_word(look)
    if bool(lut) == bool(look):
        raise StudioRefused(f"Give one of lut (a .cube file) or look ({', '.join(GRADE_LOOKS)}), not "
                            f"{'both' if lut else 'neither'}.")
    try:
        s = float(strength)
    except (TypeError, ValueError):
        raise StudioRefused(f"strength should be a number from 0 to 1, not '{strength}'.") from None
    if not 0 < s <= 1:
        raise StudioRefused("strength should be above 0 and at most 1 (1 = the full grade).")
    src = readable(source, "picture or video")
    ext = src.suffix.lower()
    if ext not in STILL_EXT and ext not in VIDEO_EXT:
        raise StudioRefused(f"{src.name} isn't a png/jpg/webp picture or a video.")
    cube = look_cube(look) if look else readable(lut, "LUT")
    if cube.suffix.lower() != ".cube":
        raise StudioRefused(f"{cube.name} isn't a .cube LUT.")
    size, rows = read_cube(cube)
    grade_name = look or cube.stem
    folder = config.load().work_dir(who) / "graded"
    folder.mkdir(parents=True, exist_ok=True)
    base = slug(name) or slug(f"{src.stem}_{grade_name}" + ("" if s == 1 else f"_{round(s * 100)}")) or "graded"
    tmp_cube = None
    if s != 1 or not re.fullmatch(r"[A-Za-z0-9_.-]+\.cube", cube.name):
        text = blended_cube(size, rows, s, grade_name) if s != 1 else cube.read_text(encoding="utf-8", errors="replace")
        tmp_cube = next_free(folder, f"_lut_{int(time.time())}", ".cube")
        tmp_cube.write_text(text, encoding="utf-8")
        size, rows = read_cube(tmp_cube)
    use_cube = tmp_cube or cube
    began = time.monotonic()
    try:
        if ext in STILL_EXT:
            out = unused(folder / f"{base}{ext}")
            grade_still(src, size, rows, out)
            result = {"ok": True, "kind": "picture", "path": str(out)}
        else:
            out = unused(folder / f"{base}.mp4")
            proc = _encode_with_audio_fallback(grade_video_command(src, use_cube.name, out), out,
                                               timeout=3000, cwd=str(use_cube.parent))
            if proc.returncode != 0 or not out.is_file() or not out.stat().st_size:
                out.unlink(missing_ok=True)
                raise StudioRefused(f"The grade didn't come out: {_said(proc)}")
            result = {"ok": True, "kind": "video", "path": str(out), "seconds": seconds_of(out)}
    finally:
        if tmp_cube:
            tmp_cube.unlink(missing_ok=True)
    result.update(megabytes=round(out.stat().st_size / 1_048_576, 2), took_seconds=round(time.monotonic() - began, 1),
                  lut=str(cube), look=look, strength=s, made_from=str(src),
                  next_step=("Open the picture to see it beside the original; video_dress(verb='ken_burns') can "
                             "make it drift." if result["kind"] == "picture"
                             else f"film_look(what='{result['path']}') to see it.")
                  + " The same LUT gives the same colour on a still and on a video, so a cover and its video can match.")
    return result


# ── the tools ──────────────────────────────────────────────────────────────

def register(mcp) -> None:
    import asyncio

    from .core_tools import refusing

    @mcp.tool(annotations={"readOnlyHint": False})
    @refusing("Not read: ")
    async def picture_palette(identity: str = "", image: str = "", colors: int = 6) -> dict:
        """THE COLOURS OF A PICTURE: its main colours as hex and share, a swatch strip, and lyric colours.

        Words to reach for: colour palette, what colours are in this picture, colours from the cover
        art, match the song's cover, swatches, hex codes, colour scheme.
        image: a picture, a song (its cover art is read: inside the file, or a cover.png / folder.jpg
          beside it), or a video (its middle frame is read).
        colors: how many (2-12, default 6).
        Returns the colours biggest first, a swatch strip PNG in your work folder, and lyric_colors
        (pill, text, glow, bg_from, bg_to) checked for readable contrast; if the words would be hard
        to read, they fall back to the default cream on teal.
        """
        return await asyncio.to_thread(globals()["picture_palette"], identity, image, colors)

    @mcp.tool(annotations={"readOnlyHint": False})
    @refusing("Not graded: ")
    async def picture_grade(identity: str = "", source: str = "", lut: str = "", look: str = "",
                            strength: float = 1.0, name: str = "") -> dict:
        """COLOUR-GRADE A PICTURE OR VIDEO with one LUT, so a still and its video match.

        Words to reach for: colour grade, apply a LUT, cube file, warm it up, cool it down, dusk look,
        faded film look, same grade on the video and the cover.
        source: a png/jpg/webp picture or a video.
        Give ONE of: lut (a .cube file) or look ("warm", "cool", "dusk", "faded": built-in looks, kept
          as real .cube files in STUDIO_HOME/luts so other tools can use them too).
        strength: 0-1 (1 = the full grade; 0.5 = halfway, the same half on stills and video).
        name: a name for the result. The result is a NEW file in your work folder; the original is
        never touched and nothing is overwritten.
        """
        return await asyncio.to_thread(globals()["picture_grade"], identity, source, lut, look, strength, name)
