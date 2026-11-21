"""HyperFrames: lyric videos in one call, any project rendered as a job, and a look at the frames.

What lives here:
  lyric_video_start   time the song if needed, write a HyperFrames project for it, check it,
                      render it and copy the finished video into the output folder: one job.
  film_render_start   render any HyperFrames project folder in STUDIO_HOME/projects as a job.
  film_look           a numbered contact sheet of frames, handed back as a picture: from a video,
                      a finished job, or a project that has not been rendered yet (a snapshot).

A HyperFrames composition is one HTML page with a paused GSAP timeline. HyperFrames seeks it
frame by frame, so EVERY frame here is a pure function of the timeline time: nothing random, no
clock, no live audio, no callbacks a silent seek could skip. Backdrops that move with the music
are driven only by numbers written into the page (the song's beats and its loudness envelope).

Laws: nothing is ever overwritten (a re-cut needs a version: v2, v3); a draft renders into the
project's out/drafts/ and never reaches the output folder; a final renders into out/ and is
COPIED into the output folder by jobs.land; one heavy job at a time.

The page loads GSAP from the jsdelivr CDN (a pinned version), so the browser that renders it
fetches that one script. Everything else (the song, pictures, fonts) is copied into the
project's assets/ folder.
"""

from __future__ import annotations

import html
import io
import json
import math
import re
import shutil
import time
from datetime import datetime
from pathlib import Path

from . import config, jobs
from .common import (AUDIO_EXT, IMAGE_EXT, VIDEO_EXT, StudioRefused, check_word, clock_tenths,
                     dash_slug, maker as maker_label, plain_word, readable, run, seconds_of, slug,
                     writable)

GSAP_URL = "https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"
LOOKS = ("pills", "kinetic")
SHAPES = ("landscape", "square", "vertical")
SHAPE_SIZES = {"landscape": (1920, 1080), "square": (1080, 1080), "vertical": (1080, 1920)}
BACKDROPS = ("", "bars", "wash", "pulse")
LYRIC_COLORS = ("", "cover")
LOOK_AT_WORDS = ("beats", "lines")       # film_look's at words; it also takes "every 5" or seconds
PALETTE_KEYS = ("pill", "text", "glow", "bg_from", "bg_to")
SHEET_MAX_FRAMES = 16
RENDER_LIMIT_S = 3 * 3600
CHECK_LIMIT_S = 600
SNAPSHOT_LIMIT_S = 300
FONT_ASSET = "lyric-font"
_VERSION_RE = re.compile(r"^v\d{1,3}$")
_PROJECT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")

# The default look: cream words on a teal pill over a dark night gradient.
DEFAULT_COLORS = {"pill": "rgba(43,121,112,0.90)", "text": "#FFF6E6", "glow": "rgba(255,206,150,0.14)",
                  "bg_from": "#101826", "bg_to": "#3a2f3f"}
_DEFAULT_GLOW = (255, 206, 150)
_DEFAULT_PILL = (43, 121, 112)
SERIF_STACK = 'Georgia, "Times New Roman", "DejaVu Serif", "Liberation Serif", serif'


# ── option words ───────────────────────────────────────────────────────────

def check_look(look) -> str:
    return check_word(look, LOOKS, "look", "pills")


def check_shape(shape) -> str:
    return check_word(shape, SHAPES, "shape", "landscape")


def shape_size(shape) -> tuple[int, int]:
    """(width, height) in pixels: the one place a shape becomes a size."""
    return SHAPE_SIZES[check_shape(shape)]


def check_backdrop(backdrop) -> str:
    b = plain_word(backdrop)
    if b == "none":
        b = ""
    if b not in BACKDROPS:
        raise StudioRefused(f"backdrop should be one of {', '.join(x for x in BACKDROPS if x)}, or blank "
                            f"for none, not '{backdrop}'.")
    return b


def check_version(version) -> str:
    ver = plain_word(version)
    if ver and not _VERSION_RE.fullmatch(ver):
        raise StudioRefused(f"version should look like v2, not '{version}'.")
    return ver


def esc(text) -> str:
    return html.escape(str(text), quote=True)


# ── the page's style ───────────────────────────────────────────────────────

def base_style(font: bool) -> str:
    """The lyric look. font=True uses the font file copied into assets/ (settings.font_file);
    otherwise a plain serif stack the renderer's own system provides."""
    family = (f'"Studio Lyric", {SERIF_STACK}' if font else SERIF_STACK)
    face = (f'      @font-face {{ font-family: "Studio Lyric"; src: url("assets/{FONT_ASSET}"); }}\n'
            if font else "")
    return face + """      * { margin: 0; padding: 0; box-sizing: border-box; }
      html, body { margin: 0; overflow: hidden; background: #0c1118; }
      #root { position: relative; width: 100%; height: 100%; overflow: hidden;
              font-family: """ + family + """; color: #FFF6E6; }
      #back, #stage, .clip { position: absolute; inset: 0; }
      .night { position: absolute; inset: 0;
               background: linear-gradient(150deg, #101826 0%, #1c2b3a 45%, #2b3a44 70%, #3a2f3f 100%); }
      #glow { position: absolute; left: 10%; top: 20%; width: 80%; height: 80%;
              background: radial-gradient(closest-side, rgba(255,206,150,0.14) 0%, rgba(255,206,150,0) 100%); }
      #bg { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; display: block; }
      .veil { position: absolute; inset: 0;
              background: linear-gradient(180deg, rgba(8,12,18,0.35) 0%, rgba(8,12,18,0.15) 45%, rgba(8,12,18,0.70) 100%); }
      .centre { display: flex; flex-direction: column; justify-content: center; align-items: center; }
      .low { display: flex; justify-content: center; align-items: flex-end; padding-bottom: 132px; }
      #titlecard { display: flex; flex-direction: column; align-items: center; max-width: 84%; }
      .title { font-size: 124px; line-height: 1.1; text-align: center; text-shadow: 0 6px 30px rgba(0,0,0,0.55); }
      .title.long { font-size: 92px; }
      .credit { margin-top: 28px; font-style: italic; font-size: 40px; color: rgba(255,246,230,0.82); }
      .pill { display: block; background: rgba(43,121,112,0.90); padding: 22px 46px; border-radius: 999px;
              font-size: 60px; line-height: 1.2; max-width: 86%; text-align: center;
              box-shadow: 0 8px 26px rgba(8,24,22,0.45); }
      .pill.long { font-size: 50px; }
      .kin { display: flex; flex-wrap: wrap; justify-content: center; gap: 0 0.32em; max-width: 82%;
             font-weight: 700; font-size: 104px; line-height: 1.16; text-shadow: 0 4px 22px rgba(0,0,0,0.55); }
      .kin.long { font-size: 84px; }
      .w { display: inline-block; }
"""


# Narrower frames take smaller type, a wider share of the width, a rounder-cornered pill (a pill
# of three lines would be a stadium otherwise), and words that may break rather than run off.
_SHAPE_CSS = {
    "square": """
      .low { padding-bottom: 96px; }
      #titlecard { max-width: 88%; }
      .title { font-size: 104px; }
      .title.long { font-size: 80px; }
      .credit { font-size: 36px; }
      .pill { font-size: 54px; max-width: 90%; padding: 20px 38px; border-radius: 48px; overflow-wrap: anywhere; }
      .pill.long { font-size: 46px; }
      .kin { font-size: 92px; max-width: 88%; }
      .kin.long { font-size: 74px; }
      .w { max-width: 100%; overflow-wrap: anywhere; }
""",
    "vertical": """
      .low { padding-bottom: 330px; }
      #titlecard { max-width: 88%; }
      .title { font-size: 108px; }
      .title.long { font-size: 84px; }
      .credit { font-size: 38px; }
      .pill { font-size: 56px; max-width: 88%; padding: 22px 40px; border-radius: 48px; overflow-wrap: anywhere; }
      .pill.long { font-size: 48px; }
      .kin { font-size: 96px; max-width: 88%; }
      .kin.long { font-size: 78px; }
      .w { max-width: 100%; overflow-wrap: anywhere; }
""",
}


def shape_css(shape: str) -> str:
    """CSS for the lyric look in a square or vertical frame; "" for landscape."""
    return _SHAPE_CSS.get(check_shape(shape), "")


def palette_css(palette: dict | None) -> str:
    """CSS that recolours the lyric look (pill, text, glow, bg_from, bg_to). None -> "" (the default)."""
    if not palette:
        return ""
    from . import palette as pal
    return pal.style_overrides({k: palette[k] for k in PALETTE_KEYS})


# ── music-reactive backdrops ───────────────────────────────────────────────
# A backdrop is ordinary tweens on the one paused timeline, laid down by a small loop over numbers
# written into the page, so every frame is a pure function of the timeline time. Each property is
# one CONTINUOUS chain of fromTo tweens with no gaps (every tween starts where the last ended), so
# seeking forwards, backwards or straight to any frame gives the same picture. Only numbers are
# tweened (opacity, scale, scaleY, percent offsets): a CSS filter string is never tweened, since
# interpolating one flashes white or grey part-way through.

ENVELOPE_HZ = 10                     # loudness values a second (songs.song_envelope writes them)
_BAR_HALVES = {"landscape": 12, "square": 9, "vertical": 7}          # bars = twice this, mirrored
_BAR_HEIGHT = {"landscape": 0.30, "square": 0.28, "vertical": 0.24}  # of the frame's height


def _rgb_of(text, fallback: tuple) -> tuple:
    s = str(text or "").strip()
    m = re.fullmatch(r"#([0-9A-Fa-f]{2})([0-9A-Fa-f]{2})([0-9A-Fa-f]{2})", s)
    if m:
        return tuple(int(g, 16) for g in m.groups())
    m = re.fullmatch(r"rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*(?:,[^)]*)?\)", s)
    if m:
        return tuple(min(255, int(g)) for g in m.groups())
    return fallback


def _rgba_css(rgb, alpha: float) -> str:
    return f"rgba({int(rgb[0])},{int(rgb[1])},{int(rgb[2])},{alpha:.2f})"


def _lifted(rgb, factor: float) -> tuple:
    return tuple(min(255, int(c * factor + 18)) for c in rgb)


def _smooth(values: list[float], width: int) -> list[float]:
    """A centred moving average `width` samples wide."""
    if width <= 1 or not values:
        return list(values)
    half, out, acc = width // 2, [], [0.0]
    for v in values:
        acc.append(acc[-1] + v)
    for i in range(len(values)):
        a, b = max(0, i - half), min(len(values), i + half + 1)
        out.append((acc[b] - acc[a]) / (b - a))
    return out


def _env_series(envelope: dict | None, key: str, total: float) -> list[float]:
    """0-1 values at ENVELOPE_HZ covering the song, padded with silence past the file's end."""
    n = max(1, int(total * ENVELOPE_HZ) + 1)
    hz = int((envelope or {}).get("hz") or ENVELOPE_HZ)
    raw = list((envelope or {}).get(key) or [])
    if hz != ENVELOPE_HZ and raw:
        raw = [raw[min(len(raw) - 1, int(i * hz / ENVELOPE_HZ))] for i in range(n)]
    return [(raw[i] / 100.0 if i < len(raw) else 0.0) for i in range(n)]


def _stretched(values: list[float]) -> list[float]:
    """This song's own quiet-to-loud range spread over 0-1 (10th to 98th percentile). A mastered song
    rarely drops far below its loud level, so without this a quiet verse and the last chorus would
    look nearly the same."""
    if not values:
        return []
    ranked = sorted(values)
    lo = ranked[int(0.10 * (len(ranked) - 1))]
    hi = ranked[int(0.98 * (len(ranked) - 1))]
    if hi - lo < 0.05:
        return [min(1.0, max(0.0, v)) for v in values]
    return [min(1.0, max(0.0, (v - lo) / (hi - lo))) for v in values]


def _js_list(values, digits: int = 3) -> str:
    return "[" + ",".join(f"{round(float(v), digits):g}" for v in values) + "]"


def backdrop_parts(name: str, *, shape: str = "landscape", palette: dict | None = None, seconds: float = 0.0,
                   beats: list | None = None, downbeats: list | None = None,
                   envelope: dict | None = None) -> dict:
    """One music-reactive backdrop as {css, html, js}: css for <style>, html to put inside #back
    (under the words), js lines that add its tweens to the page's `tl`. name "" gives empty parts.

    bars   a mirrored row of bars rising from the foot of the frame. The music starts at the centre
           and reaches each bar one envelope step later, so loudness travels outwards; centre bars
           lean on the vocal, outer bars on the whole song; every beat kicks them (a downbeat most),
           30 ms later per bar outwards. ONE tween per bar pair over the whole song, whose ease IS the
           bar's height: an ease is a pure function of the tween's progress. (One tween per audio
           sample, tens of thousands of them, makes the page too slow to load.)
    wash   two soft colour fields that breathe slowly (a nine-second sine) and swell with the song's
           loudness over a few seconds: quiet parts are dim, loud parts bloom.
    pulse  a soft glow that swells on every beat, about twice as much on a downbeat, scaled by how
           loud the song is at that beat, and settles back between them.
    """
    name = check_backdrop(name)
    if not name:
        return {"css": "", "html": "", "js": []}
    w, h = shape_size(shape)
    total = max(float(seconds), 0.001)
    glow = _rgb_of((palette or {}).get("glow"), _DEFAULT_GLOW)
    pill = _lifted(_rgb_of((palette or {}).get("pill"), _DEFAULT_PILL), 1.9)
    song = _stretched(_env_series(envelope, "song", total))
    vocal = _stretched(_env_series(envelope, "vocal", total)) if (envelope or {}).get("vocal") else list(song)
    downs = sorted(float(d) for d in (downbeats or []))
    beat_times = sorted({round(float(b), 3) for b in (beats or []) if 0 <= float(b) < total - 0.05}
                        | {round(d, 3) for d in downs if 0 <= d < total - 0.05})
    is_down = [1 if any(abs(b - d) < 0.06 for d in downs) else 0 for b in beat_times]
    css = ["      .bd { position: absolute; pointer-events: none; }"]
    js: list[str] = []
    if name == "bars":
        halves = _BAR_HALVES[check_shape(shape)]
        tall = int(h * _BAR_HEIGHT[check_shape(shape)])
        gap = max(4, int(w / (halves * 2) * 0.28))
        css.append(f"      #bd-bars {{ left: 0; right: 0; bottom: 0; height: {tall}px; display: flex; "
                   f"align-items: flex-end; gap: {gap}px; padding: 0 {gap}px; }}")
        css.append(f"      .bdb {{ flex: 1; height: 100%; transform-origin: 50% 100%; border-radius: {gap}px {gap}px 0 0; "
                   f"background: linear-gradient(0deg, {_rgba_css(glow, 0.40)} 0%, {_rgba_css(glow, 0.16)} 60%, "
                   f"{_rgba_css(glow, 0.0)} 100%); }}")
        order = list(range(halves - 1, -1, -1)) + list(range(halves))
        bars = "".join(f'<div class="bdb bk{k}"></div>' for k in order)
        html_part = f'<div id="bd-bars" class="bd">{bars}</div>'
        n = max(2, min(len(song), len(vocal)))
        js += ["(function () {  // backdrop: bars",
               f"  var HZ = {ENVELOPE_HZ}, H = {halves}, SONG = {_js_list((song + [0.0, 0.0])[:n], 2)}, "
               f"VOX = {_js_list((vocal + [0.0, 0.0])[:n], 2)};",
               f"  var BEAT = {_js_list(beat_times)}, DOWN = {_js_list(is_down, 0)};",
               "  var N = SONG.length, T = (N - 1) / HZ;",
               "  function kick(t) {  // the last beat at or before t, fading over about a sixth of a second",
               "    var lo = 0, hi = BEAT.length - 1, b = -1;",
               "    while (lo <= hi) { var m = (lo + hi) >> 1; if (BEAT[m] <= t) { b = m; lo = m + 1; } else { hi = m - 1; } }",
               "    return b < 0 ? 0 : (DOWN[b] ? 1 : 0.55) * Math.exp(-(t - BEAT[b]) / 0.16);",
               "  }",
               "  function height(k, lean, taper) {",
               "    function v(j) { j = Math.min(j, N - 1); return j < 0 ? 0 : lean * VOX[j] + (1 - lean) * SONG[j]; }",
               "    return function (p) {",
               "      var x = p * (N - 1) - k, i = Math.floor(x), y = v(i) + (v(i + 1) - v(i)) * (x - i);",
               "      var hit = kick(p * T - 0.03 * k);",
               "      return Math.min(1, 0.03 + 0.97 * taper * Math.pow(y, 1.2) * (0.66 + 0.34 * hit));",
               "    };",
               "  }",
               "  for (var k = 0; k < H; k++) {",
               "    // centre bars lean on the voice, outer ones on the whole song; loudness reaches bar k",
               "    // k envelope steps after the centre and each beat 30 ms later per bar, so both travel outwards",
               "    var lean = 1 - 0.75 * k / Math.max(H - 1, 1), taper = 1 - 0.45 * Math.pow(k / H, 2);",
               '    tl.fromTo("#bd-bars .bk" + k, {scaleY: 0}, {scaleY: 1, duration: T, ease: height(k, lean, taper)}, 0);',
               "  }",
               "})();"]
    elif name == "wash":
        step = 0.5
        s_slow = _smooth(song, int(2.5 * ENVELOPE_HZ))
        v_slow = _smooth(vocal, int(2.5 * ENVELOPE_HZ))
        rows_a, rows_b = [], []
        for k in range(max(2, int(total / step) + 1)):
            t = k * step
            i = min(len(song) - 1, int(t * ENVELOPE_HZ))
            breath = math.sin(2 * math.pi * t / 9.0)
            rows_a += [0.14 + 0.60 * s_slow[i] + 0.07 * breath, 0.92 + 0.22 * s_slow[i]]
            rows_b += [0.10 + 0.52 * v_slow[i] - 0.07 * breath, 0.95 + 0.20 * v_slow[i]]
        big = int(max(w, h) * 1.15)
        css.append(f"      #bd-wa, #bd-wb {{ width: {big}px; height: {big}px; mix-blend-mode: screen; }}")
        css.append(f"      #bd-wa {{ left: {int(-big * 0.30)}px; top: {int(-big * 0.32)}px; "
                   f"background: radial-gradient(closest-side, {_rgba_css(pill, 0.55)} 0%, {_rgba_css(pill, 0.20)} 55%, "
                   f"{_rgba_css(pill, 0.0)} 100%); }}")
        css.append(f"      #bd-wb {{ left: {int(w - big * 0.70)}px; top: {int(h - big * 0.62)}px; "
                   f"background: radial-gradient(closest-side, {_rgba_css(glow, 0.42)} 0%, {_rgba_css(glow, 0.14)} 55%, "
                   f"{_rgba_css(glow, 0.0)} 100%); }}")
        html_part = '<div id="bd-wa" class="bd"></div><div id="bd-wb" class="bd"></div>'
        js += ["(function () {  // backdrop: wash",
               f"  var STEP = {step}, A = {_js_list(rows_a)}, B = {_js_list(rows_b)};",
               '  [["#bd-wa", A], ["#bd-wb", B]].forEach(function (pair) {',
               "    var d = pair[1];",
               "    for (var i = 1; i < d.length / 2; i++) {",
               "      tl.fromTo(pair[0], {opacity: d[2 * i - 2], scale: d[2 * i - 1]}, {opacity: d[2 * i], scale: d[2 * i + 1], "
               "duration: STEP, ease: \"sine.inOut\", immediateRender: i === 1}, (i - 1) * STEP);",
               "    }",
               "  });",
               "})();",
               f'tl.fromTo("#bd-wa", {{xPercent: -6, yPercent: 5}}, {{xPercent: 7, yPercent: -4, duration: {total:.3f}, ease: "none"}}, 0);',
               f'tl.fromTo("#bd-wb", {{xPercent: 6, yPercent: -4}}, {{xPercent: -7, yPercent: 5, duration: {total:.3f}, ease: "none"}}, 0);']
    else:  # pulse
        base_o, base_s = 0.06, 1.0
        rows, at = [], 0.0          # [start, from_o, from_s, to_o, to_s, duration, eased]
        for k, b in enumerate(beat_times):
            if b - at > 0.001:
                rows.append([at, base_o, base_s, base_o, base_s, b - at, 0])
            nxt = beat_times[k + 1] if k + 1 < len(beat_times) else total
            gap = max(nxt - b, 0.001)
            down = bool(is_down[k])
            e = song[min(len(song) - 1, int(b * ENVELOPE_HZ))]
            lift = 0.35 + 0.65 * e
            peak_o = base_o + (0.58 if down else 0.30) * lift
            peak_s = 1.0 + (0.07 if down else 0.035) * lift
            fall = min(0.55, gap)
            rows.append([b, peak_o, peak_s, base_o, base_s, fall, 1])
            at = b + fall
        if total - at > 0.001 or not rows:
            rows.append([at, base_o, base_s, base_o, base_s, max(total - at, 0.001), 0])
        size = int(max(w, h) * 1.05)
        css.append(f"      #bd-pulse {{ width: {size}px; height: {size}px; left: {(w - size) // 2}px; top: {(h - size) // 2}px; "
                   f"background: radial-gradient(closest-side, {_rgba_css(glow, 0.50)} 0%, {_rgba_css(glow, 0.20)} 40%, "
                   f"{_rgba_css(pill, 0.10)} 70%, {_rgba_css(pill, 0.0)} 100%); }}")
        html_part = '<div id="bd-pulse" class="bd"></div>'
        flat = [x for r in rows for x in r]
        js += ["(function () {  // backdrop: pulse",
               f"  var P = {_js_list(flat)};",
               "  for (var i = 0; i < P.length; i += 7) {",
               '    tl.fromTo("#bd-pulse", {opacity: P[i + 1], scale: P[i + 2]}, {opacity: P[i + 3], scale: P[i + 4], '
               'duration: P[i + 5], ease: P[i + 6] ? "power2.out" : "none", immediateRender: i === 0}, P[i]);',
               "  }",
               "})();"]
    return {"css": "\n".join(css) + "\n", "html": html_part, "js": js}


# ── the lyric layers (shared with the music-video assembler) ───────────────

def title_and_lines(*, title: str, credit: str, look: str, lines: list[dict], opening: float, total: float,
                    track_base: int = 1) -> tuple[list[str], list[str]]:
    """The title card (when the song has room for one) and one timed section per lyric line.
    Returns (html parts, timeline lines)."""
    parts, moves = [], []
    if opening > 2.4:
        leave = max(opening - 0.5, 1.2)
        long = " long" if len(title) > 26 else ""
        parts.append(f'<section id="title-clip" class="clip centre" data-start="0" data-duration="{leave:.3f}" '
                     f'data-track-index="3"><div id="titlecard"><div class="title{long}">{esc(title)}</div>'
                     + (f'<div class="credit">{esc(credit)}</div>' if credit else "") + "</div></section>")
        moves.append('tl.fromTo("#titlecard", {opacity: 0, y: 18}, {opacity: 1, y: 0, duration: 0.8, ease: "power3.out"}, 0.3);')
        moves.append(f'tl.to("#titlecard", {{opacity: 0, duration: 0.6, ease: "power2.in"}}, {leave - 0.65:.3f});')
    for i, line in enumerate(lines):
        start, end = float(line["start"]), float(line["end"])
        clip_start = max(0.0, start - 0.3)
        clip_len = min(total, end + 0.4) - clip_start
        text = str(line["text"])
        head = (f'<section id="line-{i}" class="clip {"centre" if look == "kinetic" else "low"}" '
                f'data-start="{clip_start:.3f}" data-duration="{clip_len:.3f}" data-track-index="{track_base + i % 2}">')
        if look == "kinetic":
            words = text.split()
            spans = "".join(f'<span class="w" id="l{i}w{k}">{esc(w)}</span>' for k, w in enumerate(words))
            long = " long" if len(text) > 40 else ""
            parts.append(f'{head}<div class="kin{long}" id="l{i}">{spans}</div></section>')
            sung = max(end - start - 0.6, 0.4)
            for k in range(len(words)):
                at = max(clip_start, start + sung * k / max(len(words), 1) - 0.12)
                moves.append(f'tl.fromTo("#l{i}w{k}", {{opacity: 0, y: 22}}, '
                             f'{{opacity: 1, y: 0, duration: 0.22, ease: "power3.out"}}, {at:.3f});')
        else:
            long = " long" if len(text) > 46 else ""
            parts.append(f'{head}<div class="pill{long}" id="l{i}">{esc(text)}</div></section>')
            moves.append(f'tl.fromTo("#l{i}", {{opacity: 0, y: 16}}, '
                         f'{{opacity: 1, y: 0, duration: 0.22, ease: "power3.out"}}, {max(clip_start, start - 0.22):.3f});')
        moves.append(f'tl.to("#l{i}", {{opacity: 0, duration: 0.35, ease: "power2.in"}}, {end:.3f});')
    return parts, moves


def page(*, title: str, width: int, height: int, total: float, style: str, back: str, middle: list[str],
         stage: list[str], song: str, moves: list[str], note: str) -> str:
    """One standalone HyperFrames composition: a paused GSAP timeline registered as "main"."""
    script = "\n".join("      " + m for m in moves + [f'tl.to({{}}, {{duration: 0.001}}, {max(total - 0.001, 0):.3f});'])
    return "\n".join([
        "<!doctype html>", '<html lang="en">', "  <head>", '    <meta charset="UTF-8" />',
        f'    <meta name="viewport" content="width={width}, height={height}" />',
        f"    <title>{esc(title)}</title>",
        f"    <!-- {note} -->",
        "    <!-- GSAP is fetched from this pinned CDN address by the browser that renders the page. -->",
        f'    <script src="{GSAP_URL}"></script>',
        "    <style>\n" + style + "    </style>", "  </head>", "  <body>",
        f'    <div id="root" data-composition-id="main" data-start="0" data-duration="{total:.3f}" '
        f'data-fps="30" data-width="{width}" data-height="{height}">',
        f'      <div id="back">{back}</div>', *[f"      {m}" for m in middle if m],
        '      <div id="stage">', *[f"        {p}" for p in stage], "      </div>",
        f'      <audio id="song" src="{esc(song)}" data-start="0" data-duration="{total:.3f}" '
        f'data-track-index="10" data-volume="1"></audio>',
        "    </div>", "    <script>", "      const tl = gsap.timeline({ paused: true });", script,
        "      window.__timelines = window.__timelines || {};", '      window.__timelines["main"] = tl;',
        "      tl.seek(0);", "    </script>", "  </body>", "</html>", ""])


def figure_parts(figures, *, shape: str, look: str, lines: list[dict], seconds: float, beats, downbeats,
                 assets: Path, log: Path | None = None, opening: float | None = None,
                 alive: bool = True) -> dict:
    """The figure closet's layer: the checked figures (from figures.parse_figures) are copied into the
    project's assets/, any live character is painted (slow: only inside a job), and the layer is laid
    out clear of the words. Empty parts when no figure is asked for."""
    if not figures:
        return {"css": "", "html": "", "js": []}
    from . import figures as fig
    band = fig.lyric_band(check_shape(shape), look, lines)
    arrive = fig.title_leaves(lines, seconds, opening)
    placed = fig.place_assets(figures, assets)
    if alive:
        placed = fig.bring_alive(placed, shape=shape, band=band, seconds=seconds, beats=beats or [],
                                 downbeats=downbeats or [], arrive=arrive, assets=assets, log=log)
    return fig.figure_layer(placed, shape=shape, seconds=seconds, beats=beats or [], downbeats=downbeats or [],
                            band=band, arrive=arrive)


def lyric_index_html(*, title: str, credit: str, look: str, background: str, song: str, seconds: float,
                     lines: list[dict], downbeats: list[float], palette: dict | None = None,
                     shape: str = "landscape", backdrop: str = "", beats: list[float] | None = None,
                     envelope: dict | None = None, figure_layer: dict | None = None, font: bool = False) -> str:
    """The lyric video's page. figure_layer is the {css, html, js} from figure_parts()."""
    width, height = shape_size(shape)
    deco = backdrop_parts(backdrop, shape=shape, palette=palette, seconds=seconds, beats=beats,
                          downbeats=downbeats, envelope=envelope)
    figs = figure_layer or {"css": "", "html": "", "js": []}
    total = round(float(seconds), 3)
    first = lines[0]["start"] if lines else total
    parts, moves = title_and_lines(title=title, credit=credit, look=look, lines=lines, opening=first, total=total)
    if look == "kinetic":
        for d in downbeats:
            if 0 <= float(d) < total - 0.5:
                moves.append(f'tl.fromTo("#stage", {{scale: 1.018}}, {{scale: 1, duration: 0.45, ease: "power2.out"}}, {float(d):.3f});')
    if background:
        back = f'<img id="bg" src="{esc(background)}" alt="" /><div class="veil"></div>'
        moves.append(f'tl.fromTo("#bg", {{scale: 1.04}}, {{scale: 1.12, duration: {total:.3f}, ease: "none"}}, 0);')
    else:
        back = '<div class="night"></div><div id="glow"></div>'
        moves.append(f'tl.fromTo("#glow", {{xPercent: -12, yPercent: 8}}, '
                     f'{{xPercent: 14, yPercent: -10, duration: {total:.3f}, ease: "none"}}, 0);')
    back += deco["html"]
    moves += deco["js"] + list(figs.get("js") or [])
    style = base_style(font) + palette_css(palette) + shape_css(shape) + deco["css"] + figs.get("css", "")
    return page(title=title, width=width, height=height, total=total, style=style, back=back,
                middle=[figs.get("html", "")], stage=parts, song=song, moves=moves,
                note="Written by the studio (lyric_video_start). Don't edit by hand: to move a line, use "
                     "song_line_set and call lyric_video_start again with the next version.")


# ── project folders ────────────────────────────────────────────────────────

HF_JSON = {"$schema": "https://hyperframes.heygen.com/schema/hyperframes.json",
           "registry": "https://raw.githubusercontent.com/heygen-com/hyperframes/main/registry",
           "paths": {"blocks": "compositions", "components": "compositions/components", "assets": "assets"},
           "media": {"autoProxy": True}}


def projects_dir() -> Path:
    d = config.load().projects_dir
    d.mkdir(parents=True, exist_ok=True)
    return d


def is_project(folder: Path) -> bool:
    return (folder / "hyperframes.json").is_file() and (folder / "index.html").is_file()


def find_project(name: str) -> Path:
    """A HyperFrames project folder directly inside STUDIO_HOME/projects."""
    raw = str(name or "").strip().strip('"')
    p = Path(raw)
    if p.is_absolute():
        try:
            p.resolve().relative_to(projects_dir().resolve())
        except ValueError:
            raise StudioRefused(f"{raw} isn't inside the studio's projects folder ({projects_dir()}).") from None
        raw = p.name
    if not _PROJECT_RE.fullmatch(raw):
        raise StudioRefused(f"'{raw}' isn't a project folder name (letters, numbers, - _).")
    folder = projects_dir() / raw
    if not is_project(folder):
        raise StudioRefused(f"{raw} isn't a HyperFrames project (no hyperframes.json and index.html in {folder}).")
    return folder


def lyric_project_name(title: str, shape: str = "landscape") -> str:
    """hf-lyric-<title>, or hf-lyric-<title>-vertical for another shape (each shape keeps its own page)."""
    base = ("hf-lyric-" + (dash_slug(title) or "song"))[:60].rstrip("-")
    shape = check_shape(shape)
    return base if shape == "landscape" else base[:63 - len(shape)].rstrip("-") + "-" + shape


def copy_font(assets: Path) -> bool:
    """Copy the configured lyric font into assets/ (once). False when none is configured."""
    font = config.load().font_file
    if not font or not Path(font).is_file():
        return False
    dest = assets / FONT_ASSET
    if not dest.is_file():
        shutil.copy2(font, dest)
    return True


def write_project_files(project: Path, index_html: str, assets: dict[str, Path] | None = None) -> Path:
    """Write a HyperFrames project: hyperframes.json, package.json, index.html, and copy each asset
    (published name -> source file) into assets/ when it isn't there yet."""
    project = writable(Path(project))
    (project / "assets").mkdir(parents=True, exist_ok=True)
    for name, src in (assets or {}).items():
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}", name):
            raise StudioRefused(f"'{name}' isn't a plain asset file name.")
        dest = project / "assets" / name
        if not dest.is_file():
            shutil.copy2(src, dest)
    (project / "hyperframes.json").write_text(json.dumps(HF_JSON, indent=2) + "\n", encoding="utf-8")
    (project / "package.json").write_text(json.dumps({"name": project.name, "private": True, "type": "module"},
                                                     indent=2) + "\n", encoding="utf-8")
    (project / "index.html").write_text(index_html, encoding="utf-8")
    return project


# ── running HyperFrames ────────────────────────────────────────────────────

def hf_command(*args: str) -> list[str]:
    """The HyperFrames command line. The first word is looked up on the PATH HyperFrames runs with,
    so on Windows "npx" becomes npx.cmd (a bare "npx" can't be started without a shell there)."""
    s = config.load()
    argv = list(s.hyperframes)
    if argv:
        found = shutil.which(argv[0], path=s.hyperframes_env().get("PATH", ""))
        if found:
            argv[0] = found
    return [*argv, *args]


def hf_env() -> dict:
    env = config.load().hyperframes_env()
    # The studio never asks HyperFrames to describe frames with an outside vision service.
    env.pop("GEMINI_API_KEY", None)
    # HyperFrames sends anonymous usage telemetry unless told not to; the studio tells it not to.
    env.setdefault("HYPERFRAMES_NO_TELEMETRY", "1")
    env.setdefault("DO_NOT_TRACK", "1")
    return env


def need_hyperframes() -> None:
    s = config.load()
    path = s.hyperframes_env().get("PATH", "")
    first = s.hyperframes[0] if s.hyperframes else ""
    if not (shutil.which(first, path=path) or Path(first).is_file()):
        raise StudioRefused(f"HyperFrames can't be started: '{first}' isn't on PATH. Install Node.js 22 or "
                            f"newer (or set node_dir in studio.config.json); see the README.")
    if first.lower().startswith("npx") and not shutil.which("node", path=path):
        raise StudioRefused("HyperFrames needs Node.js 22 or newer, and node isn't on PATH (set node_dir in "
                            "studio.config.json).")


def error_lines(stderr: str, stdout: str) -> str:
    """The real error from a HyperFrames run: its last meaningful lines, never the GPU-probe chatter."""
    lines = [l.strip() for l in re.sub(r"\x1b\[[0-9;]*m", "", stderr + "\n" + stdout).splitlines()]
    keep = [l for l in lines if l and "browserGpuMode" not in l]
    loud = [l for l in keep if re.search(r"error|fail|cannot|not found|exception", l, re.I)]
    picked = (loud or keep)[-6:]
    return " / ".join(picked)[-600:] if picked else "it said nothing about why."


def check_counts(text: str) -> dict:
    """The numbers out of `hyperframes check`'s plain text (the fallback when --json can't be read).

    A lint with nothing to say prints "0 errors, 0 warnings" rather than "0 error(s), 0 warning(s)";
    both forms are read, so a clean project is never refused for being clean."""
    clean = re.sub(r"\x1b\[[0-9;]*m", "", text or "")
    lint = re.search(r"(\d+)\s+error\(s\),\s*(\d+)\s+warning\(s\)", clean) \
        or re.search(r"Lint\s*\n\s*\S*\s*(\d+)\s+errors?,\s*(\d+)\s+warnings?", clean)
    runtime = re.search(r"Runtime\s*\n\s*\S*\s*(\d+)\s+errors?,\s*(\d+)\s+warnings?", clean)
    return {"errors": int(lint.group(1)) if lint else None, "warnings": int(lint.group(2)) if lint else None,
            "runtime_errors": int(runtime.group(1)) if runtime else None,
            "passed": bool(re.search(r"Check passed", clean)) and not re.search(r"Check failed", clean)}


def _json_tail(text: str):
    """The last JSON object in a block of text (check --json prints one)."""
    start = text.find("{")
    while start != -1:
        try:
            return json.loads(text[start:])
        except ValueError:
            pass
        try:
            obj, _end = json.JSONDecoder().raw_decode(text[start:])
            return obj
        except ValueError:
            start = text.find("{", start + 1)
    return None


def _count_findings(data) -> tuple[int, int, list[str]]:
    """Errors, warnings and short finding lines from check --json, whatever its exact nesting."""
    errors = warnings = 0
    findings: list[str] = []

    def walk(node):
        nonlocal errors, warnings
        if isinstance(node, dict):
            sev = str(node.get("severity") or node.get("level") or "").lower()
            msg = node.get("message") or node.get("msg") or node.get("code") or node.get("rule")
            if sev in ("error", "warning", "warn") and msg:
                if sev == "error":
                    errors += 1
                else:
                    warnings += 1
                where = node.get("selector") or node.get("file") or ""
                findings.append(f"{sev}: {msg}" + (f" ({where})" if where else ""))
                return
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(data)
    return errors, warnings, findings


def hf_check(project: Path) -> dict:
    """`hyperframes check` on a project: {ok, errors, warnings, findings, raw}. ok needs 0 errors."""
    project = Path(project)
    proc = run(hf_command("check", "--json"), timeout=CHECK_LIMIT_S, cwd=str(project), env=hf_env())
    text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    data = _json_tail(proc.stdout or "")
    if isinstance(data, dict):
        errors, warnings, findings = _count_findings(data)
        # check --json reports each pass (lint, runtime, layout, motion, contrast) with its own counts
        sections = [v for v in data.values() if isinstance(v, dict) and "errorCount" in v]
        if sections:
            errors = max(errors, sum(int(v.get("errorCount") or 0) for v in sections))
            warnings = max(warnings, sum(int(v.get("warningCount") or 0) for v in sections))
        passed = data.get("ok", data.get("passed"))
        ok = proc.returncode == 0 and errors == 0 and passed is not False
    else:
        counts = check_counts(text)
        errors, warnings = counts["errors"], counts["warnings"]
        findings = [l.strip() for l in re.sub(r"\x1b\[[0-9;]*m", "", text).splitlines()
                    if "✗" in l or re.search(r"\berror\b", l, re.I)][:20]
        ok = proc.returncode == 0 and counts["passed"] and (errors or 0) == 0
    return {"ok": bool(ok), "errors": errors if errors is not None else (0 if ok else None),
            "warnings": warnings, "findings": findings[:20], "exit_code": proc.returncode,
            "raw": text[-1500:] if not ok else ""}


def render_command(out: Path, *, draft: bool = False, crf: int | None = None, workers: int | None = None) -> list[str]:
    cmd = hf_command("render", f"--output={out}")
    if draft:
        cmd.append("--quality=draft")
    if crf is not None:
        cmd.append(f"--crf={int(crf)}")
    if workers is not None:
        cmd.append(f"--workers={int(workers)}")
    return cmd


def render_project(job: dict, project: Path, out: Path, draft: bool, *, crf: int | None = None,
                   workers: int | None = None) -> int:
    """Render a project to `out` inside a running job (its log gets HyperFrames' output).
    Returns the exit code; 0 with no file counts as a failure for the caller to report."""
    out = writable(Path(out))
    out.parent.mkdir(parents=True, exist_ok=True)
    return jobs.run_logged(job, render_command(out, draft=draft, crf=crf, workers=workers), cwd=project,
                           env=hf_env(), timeout=job.get("limit_s") or RENDER_LIMIT_S)


def out_path(project: Path, base: str, version: str, draft: bool) -> Path:
    """<project>/out/<base>[_v2].mp4, or out/drafts/ for a draft. Refuses an existing file."""
    name = (slug(base) or "video") + (f"_{version}" if version else "")
    out = project / "out" / ("drafts" if draft else "") / f"{name}.mp4"
    if out.exists():
        raise StudioRefused(f"{out.name} already exists, and the studio never overwrites a video. "
                            f"Give it a version (v2, v3).")
    return out


def _check_number(name, value, lo, hi):
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        raise StudioRefused(f"{name} should be a whole number, not {value}.")
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise StudioRefused(f"{name} should be a whole number, not '{value}'.") from None
    if float(value) != n or not lo <= n <= hi:
        raise StudioRefused(f"{name} should be a whole number from {lo} to {hi}, not {value}.")
    return n


# ── the lyric video ────────────────────────────────────────────────────────

def lyric_video_plan(identity: str, song: str, title: str, *, look: str = "pills", background: str = "",
                     made_for: str = "", version: str = "", lyrics: str = "", lyrics_path: str = "",
                     credit: str = "", colors: str = "", draft: bool = False, shape: str = "landscape",
                     backdrop: str = "", figures=None) -> dict:
    """Check everything and build the job's payload. No side effects."""
    from . import songs
    who = maker_label(identity)
    draft = bool(draft)
    look = check_look(look)
    colors = check_word(colors, LYRIC_COLORS, "colors")
    shape = check_shape(shape)
    backdrop = check_backdrop(backdrop)
    version = check_version(version)
    clean_title = " ".join(str(title or "").split())[:120]
    if not clean_title:
        raise StudioRefused("A lyric video needs a title, so its versions can find each other.")
    plan = songs.prepare_plan(who, song, lyrics=lyrics, lyrics_path=lyrics_path)
    audio = Path(plan["audio"])
    total = seconds_of(audio)
    wanted = []
    if figures not in (None, "", []):
        from . import figures as fig
        wanted = fig.parse_figures(figures, total or None)
    project_name = lyric_project_name(clean_title, shape)
    project = projects_dir() / project_name
    base = slug(clean_title) or "video"
    if shape != "landscape":
        base = (base[:60 - len(shape) - 1].rstrip("_") or "video") + "_" + shape
    out = out_path(project, base, version, draft)
    bg = ""
    if str(background or "").strip():
        bg_path = readable(background, "background picture")
        if bg_path.suffix.lower() not in IMAGE_EXT - {".gif"}:
            raise StudioRefused("The background should be a png, jpg or webp.")
        bg = str(bg_path)
    payload = {
        "kind_of_video": "lyric", "made_for": " ".join(str(made_for or "").split())[:40], "version": version,
        "song_title": plan.get("song_title", ""), "song": song, "look": look, "background": bg, "shape": shape,
        "backdrop": backdrop, "credit": " ".join(str(credit or "").split())[:80], "draft": draft,
        "project": project_name, "out": str(out), "seconds": total, "limit_s": RENDER_LIMIT_S,
        **{k: v for k, v in plan.items() if k != "made_by"},
    }
    if colors == "cover":
        from . import palette as pal
        read = pal.cover_colors(audio)
        payload["palette"] = {k: read[k] for k in PALETTE_KEYS}
        payload["colors"] = "cover"
        payload["colors_note"] = (read.get("why") or "the default colours") if read.get("fell_back") else \
            f"from {audio.name}'s cover art, checked for readability"
    if wanted:
        payload["figures"] = wanted
    return payload


def lyric_video_start(identity: str, song: str, title: str, *, _spawn=None, **kwargs) -> dict:
    need_hyperframes()
    payload = lyric_video_plan(identity, song, title, **kwargs)
    if payload.get("prepared"):
        from . import songs
        songs.ensure_checked(Path(payload["cache"]))
        payload.update(songs.check_fields(Path(payload["cache"])))
        payload.pop("lyrics_text", None)       # already timed: the words stay in the timing folder only
    else:
        media = config.load().media_python
        if not media or not Path(media).is_file():
            raise StudioRefused("This song isn't timed yet, and timing needs the media Python (media_python in "
                                "studio.config.json; see the README's media venv step).")
    job = jobs.start("lyric_video", identity, " ".join(str(title).split())[:120], payload, heavy=True, _spawn=_spawn)
    job.pop("lyrics_text", None)
    job["note"] = ("Working outside this call. film_render_status(job_id, wait_s=40) shows the stage; the job "
                   "is done only when the video exists.")
    return job


def write_lyric_project(job: dict) -> Path:
    """Build (or refresh) the film's HyperFrames project from the song's timed lines.
    The page is written again for each version; videos in out/ are never touched."""
    from . import songs
    cache = Path(job["cache"])
    audio = Path(job["audio"])
    project = writable(projects_dir() / job["project"])
    assets = project / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    song_name = "song" + audio.suffix.lower()
    files = {song_name: audio}
    bg_rel = ""
    if job.get("background"):
        bg = Path(job["background"])
        bg_name = f"bg_{slug(bg.stem)[:30] or 'picture'}{bg.suffix.lower()}"
        files[bg_name] = bg
        bg_rel = f"assets/{bg_name}"
    for name, src in files.items():
        if not (assets / name).is_file():
            shutil.copy2(src, assets / name)
    font = copy_font(assets)
    total = seconds_of(audio) or float(job.get("seconds") or 0)
    raw = json.loads((cache / "song.lines.json").read_text(encoding="utf-8"))
    lines = songs.lines_for_props(raw, total)
    timing = {}
    if (cache / "timing.json").is_file():
        timing = json.loads((cache / "timing.json").read_text(encoding="utf-8"))
    envelope = songs.song_envelope(cache, audio, timing) if job.get("backdrop") else None
    figs = figure_parts(job.get("figures"), shape=job["shape"], look=job["look"], lines=lines, seconds=total,
                        beats=timing.get("beats", []), downbeats=timing.get("downbeats", []),
                        assets=assets, log=Path(job["log"]) if job.get("log") else None) if job.get("figures") else None
    (project / "lines.json").write_text(json.dumps(
        {"lines": lines, "look": job["look"], "seconds": total, "job": job["job_id"], "shape": job["shape"],
         "backdrop": job.get("backdrop") or ""}, ensure_ascii=False, indent=1), encoding="utf-8")
    index = lyric_index_html(
        title=job["title"], credit=job.get("credit", ""), look=job["look"], background=bg_rel,
        song=f"assets/{song_name}", seconds=total, lines=lines, downbeats=timing.get("downbeats", []),
        palette=job.get("palette") or None, shape=job["shape"], backdrop=job.get("backdrop") or "",
        beats=timing.get("beats", []), envelope=envelope, figure_layer=figs, font=font)
    write_project_files(project, index, {})
    return project


def _check_fields(job: dict) -> dict:
    from . import songs
    try:
        return songs.check_fields(Path(job["cache"]))
    except (OSError, ValueError, KeyError):
        return {}


def run_lyric_video_job(job: dict) -> dict:
    """The lyric video, start to finish, inside one job (the heavy lock is already held)."""
    from . import songs
    if not job.get("prepared"):
        jobs.update(job, stage="timing the song")
        result = songs.prepare_in_job(job) or {}
        job.update(result)
        if result.get("error"):
            return {"error": result["error"]}
    job.update({k: v for k, v in _check_fields(job).items() if not job.get(k)})
    jobs.update(job, stage="writing the HyperFrames project"
                + (" (painting the live figure first: minutes)" if any(
                    isinstance(f, dict) and f.get("alive") for f in job.get("figures") or []) else ""))
    project = write_lyric_project(job)
    jobs.update(job, stage="checking the project", project_dir=str(project))
    check = hf_check(project)
    job["check"] = {k: check[k] for k in ("ok", "errors", "warnings") if k in check}
    if not check["ok"]:
        return {"error": "HyperFrames check found problems, so nothing was rendered: "
                         + (" | ".join(check["findings"][:6]) or check.get("raw", "")[-500:])}
    jobs.update(job, stage="rendering")
    out = Path(job["out"])
    began = time.monotonic()
    code = render_project(job, project, out, bool(job.get("draft")))
    if code != 0 or not out.is_file() or not out.stat().st_size:
        out.unlink(missing_ok=True)
        why = "its time limit stopped it" if code == -9 else f"HyperFrames exited {code}" if code else "no video came out"
        return {"error": f"The render didn't finish ({why}). The log's tail says what happened."}
    landed = jobs.land(out, whole_song=True, song_title=job.get("song_title") or job["title"],
                       draft=bool(job.get("draft")))
    fields = {"render_seconds": round(time.monotonic() - began, 1), "megabytes": round(out.stat().st_size / 1_048_576, 2),
              "landed": landed}
    steps = [f"film_look(what='{job['job_id']}') to look at it before anyone else sees it."]
    if job.get("draft"):
        steps.append("It is a DRAFT: it stays in the project's out/drafts/ and is never copied to the output folder.")
    if job.get("weak_lines"):
        steps.append("Check these lines by ear first: " + "; ".join(str(x) for x in job["weak_lines"][:8]) + ".")
    if job.get("unsheeted"):
        steps.append((job.get("ask") or songs.unsheeted_sentence(job["unsheeted"]))
                     + " Those stretches have no words on screen.")
    fields["next_step"] = " ".join(steps)
    return fields


# ── rendering any project ──────────────────────────────────────────────────

def film_render_start(identity: str, project: str, title: str = "", *, version: str = "", draft: bool = False,
                      crf=None, workers=None, _spawn=None) -> dict:
    need_hyperframes()
    folder = find_project(project)
    version = check_version(version)
    crf = _check_number("crf", crf, 1, 51)
    workers = _check_number("workers", workers, 1, 16)
    clean_title = " ".join(str(title or folder.name).split())[:120]
    out = out_path(folder, clean_title, version, bool(draft))
    whole_song = folder.name.startswith(("hf-lyric-", "hf-mv-"))
    payload = {"project": folder.name, "project_dir": str(folder), "out": str(out), "draft": bool(draft),
               "version": version, "crf": crf, "workers": workers, "whole_song": whole_song,
               "limit_s": RENDER_LIMIT_S}
    record = folder / "shots.json"
    if record.is_file():
        try:
            data = json.loads(record.read_text(encoding="utf-8"))
            payload["song_title"] = data.get("song_title") or Path(data.get("song", "")).stem
        except (OSError, ValueError):
            pass
    job = jobs.start("render", identity, clean_title, payload, heavy=True, _spawn=_spawn)
    job["note"] = "Rendering outside this call. film_render_status(job_id, wait_s=40) to check."
    return job


def run_render_job(job: dict) -> dict:
    project = Path(job["project_dir"])
    out = Path(job["out"])
    jobs.update(job, stage="rendering")
    began = time.monotonic()
    code = render_project(job, project, out, bool(job.get("draft")), crf=job.get("crf"), workers=job.get("workers"))
    if code != 0 or not out.is_file() or not out.stat().st_size:
        out.unlink(missing_ok=True)
        why = "its time limit stopped it" if code == -9 else f"HyperFrames exited {code}" if code else "no video came out"
        return {"error": f"The render didn't finish ({why})."}
    landed = jobs.land(out, whole_song=bool(job.get("whole_song")), song_title=job.get("song_title") or job["title"],
                       draft=bool(job.get("draft")))
    return {"render_seconds": round(time.monotonic() - began, 1), "landed": landed,
            "megabytes": round(out.stat().st_size / 1_048_576, 2),
            "next_step": f"film_look(what='{job['job_id']}') to look at it."
                         + (" It is a draft: it stays in out/drafts/." if job.get("draft") else "")}


# ── film_look ──────────────────────────────────────────────────────────────

def _line_times(lines_json: Path, total: float) -> list[float]:
    try:
        data = json.loads(lines_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [l["start"] + 0.35 for l in data.get("lines", []) if l["start"] + 0.35 < total]


def look_times(at, total: float, lines_json: Path | None = None) -> list[float]:
    """'beats' (just after each lyric line arrives, else 12 spread evenly), 'every 5', or '3, 6.5, 10'."""
    text = str(at or "beats").strip().lower()
    if total <= 0:
        raise StudioRefused("That video has no length I can read.")
    m = re.fullmatch(r"every\s+(\d+(?:\.\d+)?)\s*s?", text)
    if m:
        step = float(m.group(1))
        if step <= 0:
            raise StudioRefused("'every' needs a number of seconds above zero.")
        times = [round(step * i, 3) for i in range(int(total // step) + 1)]
    elif text in LOOK_AT_WORDS or not text:
        times = _line_times(lines_json, total) if lines_json else []
    else:
        from .common import parse_clock
        try:
            times = [parse_clock(x, "at") for x in re.split(r"[,\s]+", text) if x]
        except StudioRefused:
            raise StudioRefused("at should be 'beats', 'every 5', or seconds like '3, 6.5, 10'.") from None
    times = [t for t in times if t is not None and 0 <= t < total]
    if not times:
        times = [round(total * (i + 0.5) / 12, 3) for i in range(12)]
    if len(times) > SHEET_MAX_FRAMES:
        pick = [round(i * (len(times) - 1) / (SHEET_MAX_FRAMES - 1)) for i in range(SHEET_MAX_FRAMES)]
        times = [times[i] for i in sorted(set(pick))]
    return times


_SHEET = re.compile(r"^contact-sheet(?:-(\d+))?\.jpg$")


def _sheets_since(snaps: Path, since: float) -> list[Path]:
    """The contact sheet(s) this snapshot wrote (contact-sheet.jpg, or -1, -2 ... in order).
    Sheets left by an earlier snapshot are not counted."""
    if not snaps.is_dir():
        return []
    found = []
    for p in snaps.iterdir():
        m = _SHEET.match(p.name)
        if m and p.is_file() and p.stat().st_mtime >= since:
            found.append((int(m.group(1) or 0), p))
    return [p for _, p in sorted(found)]


def _stack(pictures: list[Path]) -> tuple[bytes, str]:
    """One picture: a single sheet as it is, several stacked top to bottom."""
    if len(pictures) == 1:
        return pictures[0].read_bytes(), "image/jpeg" if pictures[0].suffix.lower() in (".jpg", ".jpeg") else "image/png"
    from PIL import Image
    ims = [Image.open(p).convert("RGB") for p in pictures]
    try:
        w = max(im.width for im in ims)
        out = Image.new("RGB", (w, sum(im.height for im in ims)), (18, 18, 20))
        y = 0
        for im in ims:
            out.paste(im, (0, y))
            y += im.height
        buf = io.BytesIO()
        out.save(buf, "JPEG", quality=88)
        return buf.getvalue(), "image/jpeg"
    finally:
        for im in ims:
            im.close()


def project_seconds(project: Path) -> float:
    text = (project / "index.html").read_text(encoding="utf-8", errors="replace")
    m = re.search(r'data-composition-id="[^"]+"[^>]*data-duration="([\d.]+)"', text)
    return float(m.group(1)) if m else 0.0


def snapshot_project(project: Path, at="beats", *, timeout: int = SNAPSHOT_LIMIT_S) -> tuple[str, bytes, str]:
    """Frames of a project that hasn't been rendered, from HyperFrames' own snapshot.
    --describe false: frames are never sent to an outside vision service."""
    total = project_seconds(project)
    times = look_times(at, total, project / "lines.json") if total else [0.0]
    began = time.time() - 2
    proc = run(hf_command("snapshot", "--describe", "false", "--no-end", "--at",
                          ",".join(f"{t:g}" for t in times)), timeout=timeout, cwd=str(project), env=hf_env())
    sheets = _sheets_since(project / "snapshots", began)
    if proc.returncode != 0 or not sheets:
        raise StudioRefused(f"HyperFrames couldn't snapshot {project.name}: "
                            f"{error_lines(proc.stderr or '', proc.stdout or '')}")
    data, mime = _stack(sheets)
    joined = (f" HyperFrames made {len(sheets)} contact sheets; they are shown one under the other."
              if len(sheets) > 1 else "")
    text = (f"{project.name} (a HyperFrames project, not rendered yet): {len(times)} frames of "
            f"{clock_tenths(total)} at " + ", ".join(clock_tenths(t) for t in times) + f".{joined} "
            f"Full-size frames are in {project / 'snapshots'}. When it looks right: "
            f"film_render_start(project='{project.name}', title=...).")
    return text, data, mime


def _font(size: int):
    from PIL import ImageFont
    for name in ("DejaVuSans.ttf", "arial.ttf", "Arial.ttf", "LiberationSans-Regular.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def video_sheet(video: Path, at="beats", *, lines_json: Path | None = None, maker: str = "") -> tuple[str, bytes, str]:
    """A numbered contact sheet of a video's frames, pulled by ffmpeg (saved in the maker's looks/)."""
    from PIL import Image, ImageDraw
    s = config.load()
    total = seconds_of(video)
    times = look_times(at, total, lines_json)
    folder = s.work_dir(maker or "companion") / "looks"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    cells = []
    for i, t in enumerate(times, 1):
        png = folder / f".{stamp}_{i:02d}.png"
        run([s.ffmpeg, "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1",
             "-vf", "scale=480:-2", str(png)], timeout=120)
        if png.is_file() and png.stat().st_size:
            cells.append((i, t, png))
    if not cells:
        raise StudioRefused("ffmpeg couldn't pull a single frame from that video.")
    with Image.open(cells[0][2]) as first:
        w, h = first.size
    cols = 4 if len(cells) > 6 else min(3, len(cells))
    rows = -(-len(cells) // cols)
    label = 26
    sheet = Image.new("RGB", (cols * w, rows * (h + label)), (18, 18, 20))
    draw = ImageDraw.Draw(sheet)
    font = _font(18)
    for n, (i, t, png) in enumerate(cells):
        x, y = (n % cols) * w, (n // cols) * (h + label)
        with Image.open(png) as im:
            sheet.paste(im.convert("RGB"), (x, y + label))
        draw.text((x + 6, y + 3), f"{i}  {clock_tenths(t)}", fill=(240, 236, 226), font=font)
        png.unlink(missing_ok=True)
    out = folder / f"{stamp}_sheet.png"
    n = 2
    while out.exists():
        out = folder / f"{stamp}_sheet_{n}.png"
        n += 1
    sheet.save(out)
    buf = io.BytesIO()
    sheet.save(buf, "PNG")
    text = (f"{video.name}: {len(cells)} frames of {clock_tenths(total)}. "
            + ", ".join(f"{i}={clock_tenths(t)}" for i, t, _ in cells)
            + f". Sheet saved at {out}. To see one moment larger, call film_look again with at='<seconds>'.")
    return text, buf.getvalue(), "image/png"


def contact_sheet(what, at="beats", maker: str = "") -> tuple[str, bytes, str]:
    """film_look's work: (text, picture bytes, mime) for a video path, a job id, or a project name."""
    raw = str(what or "").strip().strip('"')
    if not raw:
        raise StudioRefused("what should be a video file path, a studio job id, or a project folder name.")
    if jobs._JOB_ID.fullmatch(raw):
        job = jobs.read(raw)
        if job.get("status") != "done" or not job.get("out"):
            raise StudioRefused(f"Job {raw} is {job.get('status')}, so there is no video to look at yet.")
        video = Path(job["out"])
        if not video.is_file():
            raise StudioRefused(f"The video of job {raw} is no longer at {video}.")
        lines_json = Path(job["project_dir"]) / "lines.json" if job.get("project_dir") else None
        return video_sheet(video, at, lines_json=lines_json, maker=maker)
    folder = projects_dir() / Path(raw).name
    if not Path(raw).suffix and _PROJECT_RE.fullmatch(Path(raw).name) and is_project(folder):
        return snapshot_project(folder, at)
    if Path(raw).suffix.lower() in VIDEO_EXT:
        return video_sheet(readable(raw, "video"), at, maker=maker)
    if Path(raw).suffix.lower() in AUDIO_EXT:
        raise StudioRefused(f"{Path(raw).name} is a song, not a video; there are no frames to look at.")
    raise StudioRefused("what should be a video file path, a studio job id, or the name of a project folder in "
                        "the studio's projects folder.")


def run_snapshot_job(job: dict) -> dict:
    """A snapshot as a job, for a project too long to snapshot inside one call. Keeps the sheet as a file."""
    project = find_project(job["project"])
    text, data, mime = snapshot_project(project, job.get("at") or "beats", timeout=1800)
    ext = ".jpg" if mime == "image/jpeg" else ".png"
    out = config.load().work_dir(job.get("made_by", "")) / "looks" / f"{project.name}_{job['job_id']}{ext}"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    return {"sheet": str(out), "said": text}


# ── the tools ──────────────────────────────────────────────────────────────

def register(mcp) -> None:
    import asyncio
    import base64

    from .core_tools import refusing

    @mcp.tool(annotations={"readOnlyHint": False})
    @refusing("Not started: ")
    async def lyric_video_start(identity: str = "", song: str = "", title: str = "", look: str = "pills",
                                background: str = "", made_for: str = "", version: str = "", lyrics: str = "",
                                lyrics_path: str = "", credit: str = "", colors: str = "", draft: bool = False,
                                shape: str = "landscape", backdrop: str = "",
                                figures: list | str | None = None) -> dict:
        """MAKE A LYRIC VIDEO from a song in one call: times it if needed, then renders it.

        Words to reach for: make a lyric video, put the words on screen, karaoke video, lyrics over
        the song, vertical lyric video, square video, 9:16 for phones, visualizer, bars that move
        with the music, a pulse on the beat.
        song: a path from song_find, or a few words of its title.
        title: the video's name. Every re-cut of one video keeps the same title.
        look: "pills" (each line on a soft pill, low on the screen) or "kinetic" (big centred words
          arriving one by one, pulsing on the downbeat).
        background: a picture behind the words (png/jpg/webp). Blank = a slow dark gradient.
        made_for: who it is for (a free-text label, kept on the job), or blank.
        version: v2, v3 ... The studio NEVER overwrites, so a re-cut needs a new version.
        lyrics / lyrics_path: only needed when the song's folder and the file beside the song have no
          words. Best are the words AS SUNG, with every repeat. They always come from the person;
          the studio never transcribes or guesses them. New words make it time the song again.
        credit: one small line under the title card.
        colors: "cover" takes the colours from the song's own cover art (checked for readability;
          unreadable colours fall back to the default cream on teal, and colors_note says so).
        shape: "landscape" (1920x1080), "square" (1080x1080) or "vertical" (1080x1920). Each shape is
          its own project and its own file, so shapes never overwrite each other.
        backdrop: blank (none), "bars", "wash" or "pulse": moves with THIS song's beats and loudness.
        figures: cut-outs from the figure closet dancing to the beat, never over the words, e.g.
          ["star-happy bounce left"]. figure_closet lists names; studio_vocabulary lists the words.
        draft: true renders a quick draft into the project's out/drafts/, which is never copied to the
          output folder. false (default) renders the final, copied into the output folder when done.
        Returns at once with a job_id. The job carries weak_lines (check those by ear first) and
        unsheeted (stretches with singing but no words on the sheet: ask the person for the lyrics as
        sung, song_prepare again, then re-cut with the next version).
        """
        return await asyncio.to_thread(lambda: globals()["lyric_video_start"](
            identity, song, title, look=look, background=background, made_for=made_for, version=version,
            lyrics=lyrics, lyrics_path=lyrics_path, credit=credit, colors=colors, draft=draft, shape=shape,
            backdrop=backdrop, figures=figures))

    @mcp.tool(annotations={"readOnlyHint": False})
    @refusing("Not started: ")
    async def film_render_start(identity: str = "", project: str = "", title: str = "", version: str = "",
                                draft: bool = False, crf: int | None = None, workers: int | None = None) -> dict:
        """RENDER A HYPERFRAMES PROJECT to a video, as a job.

        Words to reach for: render it, make the mp4, render the music video, final render, draft render.
        project: a project folder name in the studio's projects folder (music_video_assemble and
          figure_clip say theirs; lyric_video_start renders its own).
        title: the video's name (blank = the project's). version: v2, v3 ... (never overwrites).
        draft: true renders HyperFrames' draft quality into out/drafts/ (never copied to the output
          folder). crf: 1-51 (lower = bigger, cleaner). workers: 1-16 parallel browser workers.
        A finished whole-song video (an hf-lyric-* or hf-mv-* project) is copied into the output
        folder; anything else lands in its clips folder. Read it with film_render_status(job_id).
        """
        return await asyncio.to_thread(lambda: globals()["film_render_start"](
            identity, project, title, version=version, draft=draft, crf=crf, workers=workers))

    @mcp.tool(annotations={"readOnlyHint": True})
    @refusing()
    async def film_look(identity: str = "", what: str = "", at: str = "beats"):
        """SEE A VIDEO as a numbered contact sheet of frames. Hands back the picture itself.

        Words to reach for: show me frames, contact sheet, check the video, look at my render, did the
        lyrics land, what does it look like at 1:20.
        what: a video file path, a studio job id, or the name of a project folder that hasn't been
          rendered yet (HyperFrames snapshots it: about a minute for a dozen frames). Several contact
          sheets from one snapshot come back stacked as one picture. Frames are never sent to any
          outside service.
        at: "beats" (just after each lyric line arrives; otherwise 12 frames spread evenly),
          "every 5" (every 5 seconds), or seconds like "3, 6.5, 80". Up to 16 frames.
        """
        from fastmcp.tools.tool import ToolResult
        from mcp.types import ImageContent, TextContent
        text, data, mime = await asyncio.to_thread(contact_sheet, what, at, maker_label(identity))
        return ToolResult(content=[TextContent(type="text", text=text),
                                   ImageContent(type="image", mimeType=mime, data=base64.b64encode(data).decode())])
