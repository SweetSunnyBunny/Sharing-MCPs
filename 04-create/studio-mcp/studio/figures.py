"""The figure closet: cut-out pictures, each a named pose, that bounce, sway and spin to a song's beat.

What it is: a folder of cut-out pictures (PNG with a see-through background), one file per pose,
and the moves that make one of them dance to the real beat of a song in a HyperFrames video.
Not a rig: no joints, no mouth shapes. A flat picture that moves well.

The closet is ``figures_dir/<who>/<pose>.png`` (``figures_dir`` in studio.config.json). A figure is
called ``<who>-<pose>``, for example ``star-happy``. Names are forgiving: case, spaces, ``-`` and
``_`` don't matter. The package's own ``examples/figures`` folder is read too, so the example
character works on a first run; your own closet wins when both have the same name.

Tools (registered by ``register(mcp)``):
  figure_closet  read-only: who is in the closet, which poses, the name to ask for, the moves.
  figure_add     puts a cut-out into the closet (trimmed, never overwriting, never cutting out).
  figure_clip    a short clip of one figure doing one move, rendered as a job (a draft by default).
And ``figures=`` on lyric_video_start and music_video_assemble, which call parse_figures,
place_assets, lyric_band, title_leaves and figure_layer below.

Motion law (HyperFrames seeks frame by frame): every value is a pure function of the timeline
time. Each moving property of each figure is ONE tween over the whole film whose ease computes
the value from the beat list written into the page, so a four-minute song is about ten tweens a
figure, never one per beat or per frame, and seeking from either direction lands on the same
frame. Nothing random, no clock, no onUpdate.

Never: removes a background, overwrites a pose, or writes outside the closet or a project folder.
"""

from __future__ import annotations

import difflib
import html as _html
import json
import math
import re
import shutil
from datetime import datetime
from pathlib import Path

from . import config, jobs
from .common import (StudioRefused, clock_tenths, maker as maker_label, parse_clock, plain_word,
                     readable, run, seconds_of)

EXAMPLES_DIR = config.PACKAGE_ROOT / "examples" / "figures"

FIGURE_MOVES = {
    "bounce": "a squash-and-settle hop on every beat, bigger on the downbeat",
    "sway": "a gentle rock side to side over two beats, from the feet",
    "spin": "a paper-doll turn on every downbeat (once a bar), a little bob between",
    "hop": "a higher jump that lands on each downbeat, a small knee bob between",
    "wave": "a quick rock back and forth on every beat, like a wave hello",
    "still": "standing, breathing slowly",
}
FIGURE_PLACES = ("left", "centre", "right")
FIGURE_SIZES = {"small": 0.30, "medium": 0.42, "large": 0.55}     # of the frame's height
_PLACE_SAY = {"center": "centre", "middle": "centre", "mid": "centre"}
MAX_FIGURES = 4
CLIP_HEIGHT = 0.70                   # figure_clip: the figure's share of the frame height
CLIP_BPM = 100.0                     # figure_clip with no song
CLIP_MAX_S = 60.0
CLIP_SHAPES_DEFAULT = "square"

# Room the moves need around the picture at rest, as shares of its height.
LIFT_ROOM = 0.19                     # the highest hop (0.14) plus the drop-in (0.05), above the stretch
FLOOR = 0.06                         # feet above the bottom of the frame, of the frame height
TOP = 0.03
BAND_GAP = 24                        # px between the lyric band and a figure

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
EXAMPLE = '"star-happy bounce left"'
EXAMPLE_LONG = '"star-happy bounce left large from 0:20 until 1:10 then wave"'
ALIVE_WORD = "alive"

# The same pixels the HyperFrames page uses (hyperframes.SHAPE_SIZES); read from there when present.
_SHAPE_SIZES_FALLBACK = {"landscape": (1920, 1080), "square": (1080, 1080), "vertical": (1080, 1920)}


def _hf():
    try:
        from . import hyperframes
        return hyperframes
    except ImportError:
        return None


def shape_size(shape: str) -> tuple[int, int]:
    hf = _hf()
    if hf is not None and hasattr(hf, "shape_size"):
        return hf.shape_size(shape)
    if shape not in _SHAPE_SIZES_FALLBACK:
        raise StudioRefused(f"shape should be one of {', '.join(_SHAPE_SIZES_FALLBACK)}, not '{shape}'.")
    return _SHAPE_SIZES_FALLBACK[shape]


def check_shape(shape) -> str:
    hf = _hf()
    if hf is not None and hasattr(hf, "check_shape"):
        return hf.check_shape(shape)
    word = plain_word(shape, "landscape")
    if word not in _SHAPE_SIZES_FALLBACK:
        raise StudioRefused(f"shape should be one of {', '.join(_SHAPE_SIZES_FALLBACK)}, not '{shape}'.")
    return word


def _esc(text) -> str:
    return _html.escape(str(text), quote=True)


def _js_list(values, digits: int = 3) -> str:
    return "[" + ",".join(f"{float(v):.{digits}f}".rstrip("0").rstrip(".") if digits else str(int(v))
                          for v in values) + "]"


# ── the closet ─────────────────────────────────────────────────────────────

def _plain(text) -> str:
    return re.sub(r"[\s_]+", "-", str(text or "").strip().lower()).strip("-")


def _pose_of_file(folder: str, path: Path) -> str:
    stem = _plain(path.stem)
    for prefix in (f"{folder}-pose-", f"{folder}-"):
        if stem.startswith(prefix) and len(stem) > len(prefix):
            return stem[len(prefix):]
    return stem


def _poses(folder: Path) -> dict[str, Path]:
    """pose -> file for one closet folder. A clean <pose>.png wins over <who>_<pose>.png."""
    out: dict[str, Path] = {}
    if not folder.is_dir():
        return out
    for p in sorted(folder.iterdir()):
        if not p.is_file() or p.suffix.lower() != ".png" or p.name.startswith("."):
            continue
        pose = _pose_of_file(_plain(folder.name), p)
        if not pose:
            continue
        clean = _plain(p.stem) == pose
        if pose not in out or clean:
            out[pose] = p
    return out


def _roots() -> list[tuple[str, Path]]:
    return [("closet", config.load().figures_dir), ("example", EXAMPLES_DIR)]


def closet() -> dict[str, dict]:
    """who -> {"from": closet|example, "folder": path, "poses": {pose: file}}. Your closet wins."""
    out: dict[str, dict] = {}
    for source, root in _roots():
        if not root.is_dir():
            continue
        for folder in sorted(root.iterdir()):
            if not folder.is_dir() or folder.name.startswith((".", "_")):
                continue
            poses = _poses(folder)
            who = _plain(folder.name)
            if not poses or who in out:
                continue
            out[who] = {"from": source, "folder": str(folder), "poses": poses}
    return out


def _all_names(c: dict) -> list[str]:
    return [f"{who}-{pose}" for who in sorted(c) for pose in sorted(c[who]["poses"])]


def resolve_figure(name) -> dict:
    """'star-happy' (or 'Star happy', 'star_happy') -> {who, pose, name, file}."""
    raw = _plain(name)
    if not raw:
        raise StudioRefused("Name a figure, like star-happy. figure_closet lists them.")
    c = closet()
    parts = raw.split("-")
    for cut in range(1, len(parts)):
        who = "-".join(parts[:cut])
        pose = "-".join(parts[cut:])
        entry = c.get(who)
        if not entry:
            continue
        for p in (pose, pose[5:] if pose.startswith("pose-") else ""):
            if p and p in entry["poses"]:
                return {"who": who, "pose": p, "name": f"{who}-{p}", "file": str(entry["poses"][p])}
    names = _all_names(c)
    if not names:
        raise StudioRefused(f"The figure closet ({config.load().figures_dir}) is empty, so there is no "
                            f"'{name}'. figure_add puts a cut-out in it.")
    near = difflib.get_close_matches(raw, names, n=3, cutoff=0.5)
    raise StudioRefused(f"There is no figure '{name}' in the closet"
                        + (f" (did you mean {', '.join(near)}?)" if near else "")
                        + f". It has: {', '.join(names[:40])}" + (" ..." if len(names) > 40 else "") + ".")


def _size_of(path: Path) -> list[int]:
    from PIL import Image
    try:
        with Image.open(path) as im:
            return [im.width, im.height]
    except OSError:
        return [0, 0]


def figure_closet(identity: str = "", who: str = "") -> dict:
    """What is in the closet (and the shipped example), and the moves, places and sizes."""
    c = closet()
    ask = _plain(who)
    if ask:
        if ask not in c:
            raise StudioRefused(f"Nobody called '{who}' is in the figure closet yet. It has: "
                                f"{', '.join(sorted(c)) or 'nobody'}. figure_add puts a new cut-out in.")
        c = {ask: c[ask]}
    rows = []
    for w in sorted(c):
        entry = c[w]
        rows.append({"who": w, "from": entry["from"], "folder": entry["folder"],
                     "poses": [{"pose": p, "name": f"{w}-{p}", "file": str(f), "size": _size_of(f)}
                               for p, f in sorted(entry["poses"].items())]})
    return {"ok": True, "closet": str(config.load().figures_dir), "figures": rows,
            "moves": dict(FIGURE_MOVES), "places": list(FIGURE_PLACES), "sizes": list(FIGURE_SIZES),
            "how": (f"In a lyric video or music video: figures=[{EXAMPLE}] (or {EXAMPLE_LONG}). "
                    f"On its own: figure_clip(figure='star-happy', move='bounce'). "
                    f"\"from\": example means it is the package's example character; figure_add puts your own in.")}


# ── figure_add ─────────────────────────────────────────────────────────────

def _check_name(text, what: str, example: str) -> str:
    word = _plain(text)
    if not word or not _NAME_RE.fullmatch(word) or ".." in word:
        raise StudioRefused(f"{what} should be a plain name (letters, digits, - or _), like {example}, "
                            f"not '{text}'.")
    return word


def _cut_out(im):
    """Refuse a picture with no real transparency; trim its empty margin. Returns the trimmed RGBA."""
    import numpy as np
    rgba = im.convert("RGBA")
    a = np.asarray(rgba)[..., 3]
    clear = a < 8
    if clear.mean() < 0.05:
        raise StudioRefused("That picture has no real transparency, so it isn't cut out yet. Cut the "
                            "figure out first (a PNG with a see-through background); the closet never "
                            "removes a background itself.")
    ring = np.concatenate([a[:2].ravel(), a[-2:].ravel(), a[:, :2].ravel(), a[:, -2:].ravel()])
    if (ring < 8).mean() < 0.6:
        raise StudioRefused("Most of that picture's edge is solid, so it isn't cut out yet: a figure "
                            "needs a see-through background all round. Cut it out first; the closet "
                            "never removes a background itself.")
    ys, xs = np.nonzero(a > 16)
    if not len(xs):
        raise StudioRefused("That picture is see-through all over; there is no figure in it.")
    pad = 4
    box = (max(0, int(xs.min()) - pad), max(0, int(ys.min()) - pad),
           min(rgba.width, int(xs.max()) + 1 + pad), min(rgba.height, int(ys.max()) + 1 + pad))
    return rgba.crop(box)


def store_cutout(source: Path, who: str, pose: str) -> dict:
    """Refuse, trim, write into the closet. Never overwrites."""
    from PIL import Image
    who_w = _check_name(who, "who", "star")
    pose_w = _check_name(pose, "pose", "dance or wave")
    root = config.load().figures_dir.resolve()
    folder = (root / who_w).resolve()
    try:
        folder.relative_to(root)
    except ValueError:
        raise StudioRefused("A figure can only go inside the closet.") from None
    have = _poses(folder)
    if pose_w in have:
        raise StudioRefused(f"{who_w}-{pose_w} is already in the closet ({have[pose_w].name}), and the "
                            f"closet never overwrites. Give this one another pose name, like {pose_w}-2.")
    dest = folder / f"{pose_w}.png"
    if dest.exists():
        raise StudioRefused(f"{dest.name} already exists, and the closet never overwrites.")
    try:
        with Image.open(source) as im:
            im.load()
            cut = _cut_out(im)
    except OSError:
        raise StudioRefused(f"I can't read {source.name} as a picture.") from None
    folder.mkdir(parents=True, exist_ok=True)
    cut.save(dest, "PNG", optimize=True)
    return {"ok": True, "who": who_w, "pose": pose_w, "name": f"{who_w}-{pose_w}", "file": str(dest),
            "size": [cut.width, cut.height], "from": str(source),
            "next_step": f"figure_clip(figure='{who_w}-{pose_w}', move='bounce') to see it dance, or "
                         f"figures=['{who_w}-{pose_w} bounce left'] on lyric_video_start."}


def figure_add(identity: str, picture: str, who: str, pose: str) -> dict:
    src = readable(picture, "cut-out picture")
    if src.suffix.lower() not in (".png", ".webp"):
        raise StudioRefused("A figure must be a PNG (or WebP) with a see-through background; a "
                            f"{src.suffix or 'file'} has none. Cut it out first.")
    return store_cutout(src, who, pose)


# ── reading figures= ───────────────────────────────────────────────────────

def check_move(move) -> str:
    m = plain_word(move, "bounce")
    if m not in FIGURE_MOVES:
        raise StudioRefused(f"move should be one of {', '.join(FIGURE_MOVES)}, not '{move}'.")
    return m


def _check_place(place) -> str:
    p = plain_word(place)
    p = _PLACE_SAY.get(p, p)
    if p not in FIGURE_PLACES:
        raise StudioRefused(f"A figure's place should be one of {', '.join(FIGURE_PLACES)}, not '{place}'. "
                            f"For example {EXAMPLE}.")
    return p


def _check_size(size) -> str:
    s = plain_word(size, "medium")
    if s not in FIGURE_SIZES:
        raise StudioRefused(f"A figure's size should be one of {', '.join(FIGURE_SIZES)}, not '{size}'. "
                            f"For example {EXAMPLE_LONG}.")
    return s


def _clock(value, what: str):
    try:
        return parse_clock(value, what)
    except StudioRefused as exc:
        raise StudioRefused(f"{exc} For example {EXAMPLE_LONG}.") from None


_TIME_WORDS = {"from": "from", "to": "to", "until": "until", "till": "until", "at": "at"}
# A colon that is not inside a time (0:20) starts an alive character's acting.
_ACTING_COLON = re.compile(r"(?<!\d):|:(?!\d)")


def split_acting(text: str) -> tuple[str, str | None]:
    """'x alive bounce right from 0:20: happy, 0:41 excited' -> ('x alive bounce right from 0:20',
    'happy, 0:41 excited'). No acting colon -> (text, None)."""
    m = _ACTING_COLON.search(str(text))
    if not m:
        return str(text), None
    return str(text)[:m.start()].strip(), str(text)[m.end():].strip()


def _clawd():
    try:
        from . import clawd
        return clawd
    except ImportError:
        return None


def _alive_moves() -> tuple:
    c = _clawd()
    if c is None or not callable(getattr(c, "alive_moves", None)):
        return ()
    try:
        return tuple(c.alive_moves())
    except Exception:
        return ()


def _from_text(text: str) -> dict:
    """'star-happy bounce left large from 0:20 until 1:10 then wave' -> a dict item."""
    head, acting = split_acting(text)
    toks = head.replace(",", " ").split()
    if not toks:
        raise StudioRefused(f"A figure is a few words, like {EXAMPLE}.")
    item: dict = {"figure": toks[0]}
    alive = ALIVE_WORD in (t.lower() for t in toks[1:])
    if acting is not None:
        if not alive:
            raise StudioRefused(f"A colon in a figure starts a live character's emotions; add '{ALIVE_WORD}' "
                                f"after its name (the live Clawd add-on), or leave the colon out.")
        item["acting"] = acting
    alive_moves = _alive_moves() if alive else ()
    then: list[str] = []
    i, in_then = 1, False
    while i < len(toks):
        word = toks[i].lower()
        if word == ALIVE_WORD:
            item["alive"] = True
        elif alive and not in_then and "move" not in item and plain_word(word) in alive_moves:
            item["move"] = word
        elif word == "then":
            in_then = True
        elif word in _TIME_WORDS:
            if i + 1 >= len(toks):
                raise StudioRefused(f"'{toks[i]}' needs a time after it, like {toks[i]} 1:10. "
                                    f"For example {EXAMPLE_LONG}.")
            key = _TIME_WORDS[word]
            if in_then and key in ("at", "until"):
                key = "at"
            item[key] = toks[i + 1]
            i += 1
        elif in_then:
            then.append(toks[i])
        elif plain_word(word) in FIGURE_MOVES:
            item.setdefault("move", word)
        elif _PLACE_SAY.get(word, word) in FIGURE_PLACES:
            item.setdefault("place", word)
        elif word in FIGURE_SIZES:
            item.setdefault("size", word)
        else:
            raise StudioRefused(f"I don't know '{toks[i]}' in the figure '{text}'. After the figure's name come "
                                f"a move ({', '.join(FIGURE_MOVES)}), a place ({', '.join(FIGURE_PLACES)}), "
                                f"a size ({', '.join(FIGURE_SIZES)}), 'from'/'to' times and 'then <pose>'. "
                                f"For example {EXAMPLE_LONG}.")
        i += 1
    if in_then:
        if not then:
            raise StudioRefused(f"'then' needs a pose or a move after it. For example {EXAMPLE_LONG}.")
        item["then"] = then
    return item


def _pose_or_none(token: str, who: str) -> dict | None:
    for name in (f"{who}-{_plain(token)}", token):
        try:
            return resolve_figure(name)
        except StudioRefused:
            continue
    return None


def parse_figures(figures, total: float | None = None, *, alive_ok: bool = True) -> list[dict]:
    """figures= (a string, a list of strings, or a list of small dicts) -> checked items, each with the
    closet file of its figure. Words are checked first, then names against the closet.
    alive_ok=False (music_video_assemble, which builds inside the call) refuses a live character."""
    if figures in (None, "", []):
        return []
    if isinstance(figures, (str, dict)):
        figures = [s for s in str(figures).split(";")] if isinstance(figures, str) else [figures]
    if not isinstance(figures, list):
        raise StudioRefused(f"figures should be a list like [{EXAMPLE}].")
    figures = [f for f in figures if not (isinstance(f, str) and not f.strip())]
    if len(figures) > MAX_FIGURES:
        raise StudioRefused(f"That is {len(figures)} figures; {MAX_FIGURES} is the most one video takes.")
    out = []
    for n, raw in enumerate(figures):
        item = _from_text(raw) if isinstance(raw, str) else dict(raw) if isinstance(raw, dict) else None
        if item is None:
            raise StudioRefused(f"Figure #{n + 1} should be a few words like {EXAMPLE}.")
        name = item.get("figure") or item.get("name")
        alive = bool(item.get("alive"))
        if alive and not alive_ok:
            raise StudioRefused("A live character paints for minutes, so it comes alive in lyric_video_start "
                                "(which builds in the background) or clawd_clip, not here. Leave out 'alive' "
                                "and its still picture bounces instead.")
        move = check_move(item.get("move")) if not alive else plain_word(item.get("move"))
        place = _check_place(item.get("place") or item.get("where") or FIGURE_PLACES[(0, 2, 1, 1)[n % 4]])
        size = _check_size(item.get("size"))
        start = _clock(item.get("from", item.get("start")), "from")
        end = _clock(item.get("to", item.get("end")), "to")
        at = _clock(item.get("at"), "at")
        then = item.get("then") or []
        then = then.split() if isinstance(then, str) else [str(t) for t in then]
        then_move = item.get("then_move")
        if item.get("until") is not None:
            if then:
                at = at if at is not None else _clock(item["until"], "until")
            elif end is None:
                end = _clock(item["until"], "until")
        if not name:
            raise StudioRefused(f"Figure #{n + 1} has no name. For example {EXAMPLE}.")
        if start is not None and end is not None and end <= start + 0.5:
            raise StudioRefused(f"Figure #{n + 1} ends before (or right as) it starts.")
        if total is not None:
            for label, t in (("from", start), ("to", end), ("then at", at)):
                if t is not None and t >= total:
                    raise StudioRefused(f"Figure #{n + 1}'s {label} {clock_tenths(t)} is past the end of "
                                        f"the song ({clock_tenths(total)}).")
        if alive:
            c = _clawd()
            if c is None or not hasattr(c, "alive_figure") or not hasattr(c, "parse_alive"):
                raise StudioRefused("The live Clawd add-on isn't in this copy of the studio, so 'alive' can't "
                                    "be used. The still figures still work: leave out 'alive'.")
            fig = c.alive_figure(name)
            row = {"figure": fig["name"], "who": fig["who"], "pose": fig["pose"], "file": "",
                   "move": move, "place": place, "size": size, "from": start, "to": end}
            row.update(c.parse_alive({**item, "figure": name, "move": move or None, "then": then,
                                      "then_move": then_move, "at": at, "from_s": start, "to_s": end},
                                     total, FIGURE_SIZES[size]))
            alive_info = row.get("alive")
            row["move"] = alive_info.get("move_word", move) if isinstance(alive_info, dict) else move
            out.append(row)
            continue
        fig = resolve_figure(name)
        row = {"figure": fig["name"], "who": fig["who"], "pose": fig["pose"], "file": fig["file"],
               "move": move, "place": place, "size": size, "from": start, "to": end}
        if then or then_move:
            fig2 = None
            for tok in then:
                found = _pose_or_none(tok, fig["who"]) if fig2 is None else None
                if found:
                    fig2 = found                     # "then wave": its wave pose if it has one...
                elif plain_word(tok) in FIGURE_MOVES and not then_move:
                    then_move = plain_word(tok)      # ...else the wave move, same picture
                else:
                    resolve_figure(f"{fig['who']}-{_plain(tok)}")     # refuses with the closet's names
            if at is None:
                raise StudioRefused(f"Figure #{n + 1} says 'then' but not when. Add 'at' (or 'until') "
                                    f"a time. For example {EXAMPLE_LONG}.")
            if start is not None and at <= start:
                raise StudioRefused(f"Figure #{n + 1} changes at {clock_tenths(at)}, before it arrives.")
            if end is not None and at >= end:
                raise StudioRefused(f"Figure #{n + 1} changes at {clock_tenths(at)}, after it has gone.")
            new = fig2 is not None and fig2["file"] != fig["file"]
            row["then"] = {"figure": fig2["name"] if new else fig["name"], "file": fig2["file"] if new else "",
                           "move": check_move(then_move or move), "at": at}
        out.append(row)
    return out


# ── putting figures on a page ──────────────────────────────────────────────

# The lyric look's own numbers (the HyperFrames page's style and shape CSS), so the band can be measured:
# pills: (bottom padding, font, long font, max width, side padding, top+bottom padding)
_PILLS = {"landscape": (132, 60, 50, 0.86, 46, 22), "square": (96, 54, 46, 0.90, 38, 20),
          "vertical": (330, 56, 48, 0.88, 40, 22)}
# kinetic: (font, long font, max width)
_KINETIC = {"landscape": (104, 84, 0.82), "square": (92, 74, 0.88), "vertical": (96, 78, 0.88)}


def _rows_of(text: str, font: float, width: float, em: float) -> int:
    rows, used = 1, 0.0
    for word in str(text).split():
        w = len(word) * font * em
        if used and used + font * 0.3 + w > width:
            rows, used = rows + 1, w
        else:
            used += (font * 0.3 if used else 0) + w
        while used > width:          # a word wider than the line breaks (overflow-wrap: anywhere)
            rows, used = rows + 1, used - width
    return rows


def lyric_band(shape: str, look: str, lines: list[dict] | None) -> tuple[int, int] | None:
    """(top, bottom) in px of the strip the words can ever use, full width; None with no words."""
    if not lines:
        return None
    w, h = shape_size(shape)
    if look == "kinetic":
        font, long_font, maxw = _KINETIC[shape]
        tall = max(_rows_of(l["text"], long_font if len(str(l["text"])) > 40 else font, maxw * w, 0.6)
                   * (long_font if len(str(l["text"])) > 40 else font) * 1.16 for l in lines)
        return int(h / 2 - tall / 2) - BAND_GAP, int(h / 2 + tall / 2) + BAND_GAP
    pad, font, long_font, maxw, side, vert = _PILLS[shape]
    tall = max(_rows_of(l["text"], long_font if len(str(l["text"])) > 46 else font, maxw * w - 2 * side, 0.56)
               * (long_font if len(str(l["text"])) > 46 else font) * 1.2 + 2 * vert for l in lines)
    return int(h - pad - tall) - BAND_GAP, int(h - pad) + BAND_GAP


SIZE_BOX_ASPECT = 0.8     # a size is a person-shaped box: as tall as the size, 0.8 of that wide
SCALE_ROOM = 1.04         # the moves' squash and stretch never grow a figure by more than this
EDGE = 0.03               # of the frame width, kept clear at each side
SLOT_GAP = 0.02           # of the frame width, between two figures' slots
_PLACE_ORDER = {"left": 0, "centre": 1, "right": 2}
MOVE_TILT = {"sway": 5.0, "wave": 7.0, "spin": 2.0}   # the most each move rocks, in degrees (FIGURE_JS)


def _moves_of(f: dict) -> set:
    return {f.get("move") or "bounce", (f.get("then") or {}).get("move") or f.get("move") or "bounce"}


def _reach(aspect: float, feet_x: float, moves: set) -> dict:
    """How far a figure of height 1 can reach from its feet over every move it makes: the picture,
    mirrored too when it spins (a paper doll turns about its feet), grown by the squash and stretch,
    tilted by its rock (the top swings out, the far corner of the base dips and rises)."""
    left, right = feet_x * aspect * SCALE_ROOM, (1 - feet_x) * aspect * SCALE_ROOM
    if "spin" in moves:
        left = right = max(left, right)
    tilt = math.sin(math.radians(max(MOVE_TILT.get(m, 0.0) for m in moves)))
    swing = SCALE_ROOM * tilt                    # the top, one height above the feet
    corner = max(left, right) * tilt             # the base's far corner, up or down
    return {"left": left + swing, "right": right + swing, "up": SCALE_ROOM + LIFT_ROOM + corner, "down": corner}


def layout(figures: list[dict], shape: str, band: tuple[int, int] | None, clip_height: float | None = None) -> list[dict]:
    """Where every figure stands at rest, all at once, so no two ever meet.

    Each figure gets its own slot across the frame: one figure has the whole width and stands at its
    place's side; two or more are put in left-to-right order (left, centre, right; ties keep the order
    given) into equal slots with a gap between. Its size is a person-shaped box (size share of the
    frame height tall, 0.8 of that wide) that the picture must fit inside, so a wide mascot at "small"
    is small beside a tall figure at "small", never the same height. It then shrinks, if it must, to
    fit its slot with the room every move needs (a spin's mirror image, a rock's swing, the hop's lift),
    the space above or below the words, and the frame.
    Returns one dict per figure, in the order given: left, top, width, height, feet_x, feet_y and the
    reach (reach_left, reach_right, reach_top, reach_bottom): everything any of its moves can touch."""
    w, h = shape_size(shape)
    floor = h - FLOOR * h
    if band is None:
        feet, zone_top = floor, TOP * h
    elif band[0] - TOP * h >= floor - band[1]:
        feet, zone_top = band[0], TOP * h          # stand above the words (pills: on top of the bars)
    else:
        feet, zone_top = floor, band[1]            # stand below the words (kinetic, centred)
    n = len(figures)
    order = sorted(range(n), key=lambda i: (_PLACE_ORDER.get(figures[i].get("place") or "centre", 1), i))
    usable = w * (1 - 2 * EDGE)
    gap = SLOT_GAP * w if n > 1 else 0.0
    slot_w = (usable - gap * (n - 1)) / max(n, 1)
    out: list[dict] = [{} for _ in figures]
    for rank, i in enumerate(order):
        f = figures[i]
        aspect = float(f.get("aspect") or 0.8)
        fx = float(f.get("feet_x") or 0.5)
        size = clip_height if clip_height else FIGURE_SIZES[f.get("size") or "medium"]
        if f.get("alive") and f.get("reach"):
            # A live character's picture is its whole painted box: every move is inside it, so its
            # reach is the box itself.
            r = dict(f["reach"])
            fig_h = min((clip_height or f.get("height_share") or size) * h,
                        (feet - zone_top) / (r["up"] + r["down"]),
                        slot_w / (r["left"] + r["right"]))
        else:
            r = _reach(aspect, fx, _moves_of(f))
            fig_h = min(size * h,                                   # the size box's height...
                        SIZE_BOX_ASPECT * size * h / aspect,        # ...and its width
                        (feet - zone_top) / (r["up"] + r["down"]),  # the room above or below the words
                        slot_w / (r["left"] + r["right"]))          # its own slot, with room to move
        fig_h = max(fig_h, 1.0)
        fig_w = fig_h * aspect
        my_feet = feet - r["down"] * fig_h                      # a rocking base never dips into the words
        a = w * EDGE + rank * (slot_w + gap)
        b = a + slot_w
        place = f.get("place") or "centre"
        if place == "left":
            pivot = a + r["left"] * fig_h
        elif place == "right":
            pivot = b - r["right"] * fig_h
        else:
            pivot = (a + b) / 2 + (r["left"] - r["right"]) * fig_h / 2
        left = pivot - fx * fig_w
        top = my_feet - fig_h
        out[i] = {"left": round(left, 3), "top": round(top, 3), "width": round(fig_w, 3),
                  "height": round(fig_h, 3), "feet_y": round(my_feet, 3), "feet_x": round(pivot, 3),
                  "reach_top": round(my_feet - r["up"] * fig_h, 3),
                  "reach_bottom": round(my_feet + r["down"] * fig_h, 3),
                  "reach_left": round(pivot - r["left"] * fig_h, 3),
                  "reach_right": round(pivot + r["right"] * fig_h, 3), "slot": [round(a, 3), round(b, 3)]}
    return out


def _feet_x(im) -> float:
    """Where the feet are across the picture (0-1): the middle of the solid pixels in its lowest 4%."""
    import numpy as np
    a = np.asarray(im.convert("RGBA"))[..., 3]
    ys, xs = np.nonzero(a > 128)
    if not len(xs):
        return 0.5
    low = ys >= ys.max() - max(2, int((ys.max() - ys.min()) * 0.04))
    return float(min(0.9, max(0.1, xs[low].mean() / max(a.shape[1] - 1, 1))))


def place_assets(figures: list[dict], assets: Path) -> list[dict]:
    """Copy each figure's picture(s) into the project's assets/ (a project is self-contained; the closet
    is never linked) and read the size and the feet. Returns the figures with src, aspect and feet_x."""
    from PIL import Image
    assets = Path(assets)
    assets.mkdir(parents=True, exist_ok=True)
    placed = []
    for n, f in enumerate(figures):
        row = dict(f)
        if f.get("alive"):              # painted later, at its layout size (bring_alive); no picture to copy
            placed.append(row)
            continue
        for key, file in (("src", f["file"]), ("src2", (f.get("then") or {}).get("file"))):
            if not file:
                continue
            p = Path(file)
            name = f"figure_{n + 1}_{'b' if key == 'src2' else 'a'}_{_plain(p.stem)[:40]}.png"
            if not (assets / name).is_file():
                shutil.copy2(p, assets / name)
            row[key] = f"assets/{name}"
            if key == "src":
                with Image.open(p) as im:
                    im.load()
                    row["aspect"] = round(im.width / max(im.height, 1), 4)
                    row["feet_x"] = round(_feet_x(im), 4)
        placed.append(row)
    return placed


FIGURE_CSS = """
      #figs { position: absolute; inset: 0; pointer-events: none; }
      .fig { position: absolute; left: 0; top: 0; width: 100%; height: 100%; }
      .fig-body { position: absolute; }
      .fig-pose { position: absolute; left: 0; top: 0; width: 100%; height: 100%; display: block;
                  object-fit: contain; object-position: 50% 100%; }
      .fig-shadow { position: absolute; border-radius: 50%;
                    background: radial-gradient(closest-side, rgba(0,0,0,0.55) 0%, rgba(0,0,0,0.30) 55%, rgba(0,0,0,0) 100%); }
"""

# The figures' motion, once per page. Every value is a pure function of t (the timeline's time), read
# by an ease over ONE tween per property that spans the film, so seeking anywhere lands on one frame.
FIGURE_JS = r"""
var FIGS = (function () {
  function clamp(x) { return x < 0 ? 0 : (x > 1 ? 1 : x); }
  function smooth(x) { x = clamp(x); return x * x * (3 - 2 * x); }
  function last(B, t) { var lo = 0, hi = B.length - 1, k = -1;
    while (lo <= hi) { var m = (lo + hi) >> 1; if (B[m] <= t) { k = m; lo = m + 1; } else { hi = m - 1; } } return k; }
  // Where t sits among the beats; past either end the nearest gap carries on, so a move is defined everywhere.
  function beat(B, t) {
    var n = B.length, k = last(B, t), d, i;
    if (k < 0) { d = B[1] - B[0]; i = Math.floor((t - B[0]) / d); return {i: i, phi: (t - B[0] - i * d) / d}; }
    if (k >= n - 1) { d = B[n - 1] - B[n - 2]; i = Math.floor((t - B[n - 1]) / d);
      return {i: n - 1 + i, phi: (t - B[n - 1] - i * d) / d}; }
    d = B[k + 1] - B[k]; return {i: k, phi: (t - B[k]) / d};
  }
  function down(D, i) { return (i >= 0 && i < D.length) ? D[i] : ((((i % 4) + 4) % 4) === 0 ? 1 : 0); }
  // One move at time t: [lift (share of height, up is +), scaleX change, scaleY change, rotation deg, facing].
  function move(name, B, D, t) {
    var b = beat(B, t), phi = b.phi, i = b.i, lift = 0, sx = 0, sy = 0, rot = 0, face = 1, u;
    var dn = down(D, i), next = down(D, i + 1);
    if (name === "bounce" || name === "hop") {
      var aIn = name === "bounce" ? (dn ? 0.075 : 0.045) : (dn ? 0.14 : 0);     // the jump that landed on beat i
      var aOut = name === "bounce" ? (next ? 0.075 : 0.045) : (next ? 0.14 : 0); // the jump landing on beat i+1
      var s0 = aIn > 0 ? 0.008 + 0.12 * aIn : 0, land = 0;                        // squash on landing, then settle
      if (phi < 0.08) { land = s0 * Math.sin(Math.PI / 2 * phi / 0.08); }
      else if (phi < 0.36) { u = (phi - 0.08) / 0.28; land = s0 * (1 - u) * (1 - u) * Math.cos(Math.PI * 1.5 * u); }
      sy -= land; sx += 0.5 * land;
      if (aOut > 0) {
        var c = 0.006 + 0.05 * aOut;                                              // anticipation: a little crouch
        if (phi >= 0.36 && phi < 0.48) { u = smooth((phi - 0.36) / 0.12); sy -= c * u; sx += 0.5 * c * u; }
        else if (phi >= 0.48) {
          u = (phi - 0.48) / 0.52;
          lift = aOut * 4 * u * (1 - u);                                          // a gravity arc, landing on the beat
          var rel = Math.max(0, 1 - u / 0.2); rel = rel * rel;
          var st = 0.07 * aOut * Math.pow(Math.sin(2 * Math.PI * u), 2);          // stretch while moving fast
          sy += -c * rel + st; sx += 0.5 * c * rel - 0.5 * st;
        }
      } else if (name === "hop") {
        sy -= 0.006 * Math.pow(Math.sin(Math.PI * phi), 2);                     // a small knee bob between hops
      }
    } else if (name === "sway") {
      var pos = i + phi, amp = (dn ? 5.0 : 4.0) + ((next ? 5.0 : 4.0) - (dn ? 5.0 : 4.0)) * smooth(phi);
      rot = amp * Math.cos(Math.PI * pos);                                        // leaning out on each beat
      sy -= 0.006 * Math.pow(Math.sin(Math.PI * pos), 2);                         // weight passing through the middle
    } else if (name === "wave") {
      rot = (dn ? 7.0 : 5.0) * Math.sin(2 * Math.PI * phi) * (1 - 0.3 * phi);     // back and forth once a beat
      sy -= 0.005 * Math.pow(Math.sin(2 * Math.PI * phi), 2);
    } else if (name === "spin") {
      if (dn) {
        var e = smooth(phi);
        face = Math.cos(2 * Math.PI * e);                                         // a paper doll turning round once
        lift = 0.035 * Math.sin(Math.PI * phi);
        rot = -2 * (1 - smooth(phi / 0.25));
      } else {
        sy -= 0.006 * Math.pow(Math.sin(Math.PI * phi), 2);
        if (next && phi > 0.75) { rot = -2 * smooth((phi - 0.75) / 0.25); }      // a wind-up before the turn
      }
    }
    return [lift, sx, sy, rot, face];
  }
  function mix(a, b, s) { var o = []; for (var k = 0; k < a.length; k++) { o.push(a[k] + (b[k] - a[k]) * s); } return o; }
  function state(o, t) {
    if (o.memoT === t) { return o.memo; }
    var B = o.B, D = o.D, n = B.length, d0 = B[1] - B[0], d1 = B[n - 1] - B[n - 2];
    // Before the first beat and after the last the figure idles: the move fades in and out over a beat.
    var w = smooth((t - B[0] + d0) / d0) * smooth((B[n - 1] + d1 - t) / d1);
    var m = move(o.m1, B, D, t);
    if (o.sw >= 0 && o.m2 !== o.m1) {
      var s = smooth((t - o.sw) / 0.4);
      if (s > 0) { m = mix(m, move(o.m2, B, D, t), s); }
    }
    var breath = Math.sin(2 * Math.PI * t / 3.4) * (1 - 0.6 * w);
    var lift = w * m[0], face = 1 + w * (m[4] - 1);
    var fin = o.f0 > 0 ? smooth((t - o.f0) / 0.45) : smooth(t / 0.45);
    var fout = o.f1 > 0 ? 1 - smooth((t - o.f1 + 0.45) / 0.45) : 1;
    lift += 0.05 * (1 - fin) * (1 - fin);                                         // arrives with a little drop
    var r = {
      y: -lift * o.h,
      sx: face * (1 + w * m[1] - 0.003 * breath),
      sy: 1 + w * m[2] + 0.008 * breath,
      rot: w * m[3],
      op: fin * fout,
      sh: 1 - 2.4 * Math.max(0, lift),
      shop: fin * fout * clamp(1 - 2.2 * Math.max(0, lift)),
      p2: o.sw >= 0 ? smooth((t - o.sw) / 0.2) : 0
    };
    o.memoT = t; o.memo = r;
    return r;
  }
  return function (o) {
    var T = o.T;
    function along(sel, prop, base, read) {
      var a = {}, b = {duration: T, ease: function (p) { return read(state(o, p * T)) - base; }, immediateRender: true};
      a[prop] = base; b[prop] = base + 1;
      tl.fromTo(sel, a, b, 0);
    }
    var id = "#" + o.id;
    if (o.alive) {                       // a live character moves in its own painted frames: only fade it in and out
      tl.fromTo(id, {opacity: 0}, {opacity: 1, duration: T, immediateRender: true, ease: function (p) {
        var t = p * T, fin = o.f0 > 0 ? smooth((t - o.f0) / 0.45) : smooth(t / 0.45);
        return fin * (o.f1 > 0 ? 1 - smooth((t - o.f1 + 0.45) / 0.45) : 1); }}, 0);
      return;
    }
    along(id + "-body", "y", 0, function (s) { return s.y; });
    along(id + "-body", "scaleX", 1, function (s) { return s.sx; });
    along(id + "-body", "scaleY", 1, function (s) { return s.sy; });
    along(id + "-body", "rotation", 0, function (s) { return s.rot; });
    along(id, "opacity", 0, function (s) { return s.op; });
    along(id + "-shadow", "scale", 1, function (s) { return s.sh; });
    along(id + "-shadow", "opacity", 0, function (s) { return s.shop; });
    if (o.swap) {
      along(id + "-a", "opacity", 1, function (s) { return 1 - s.p2; });
      along(id + "-b", "opacity", 0, function (s) { return s.p2; });
    }
  };
})();
"""


def beat_grid(beats, downbeats, seconds: float) -> tuple[list[float], list[int]]:
    """The song's beats (or a plain CLIP_BPM grid when there are too few) and a downbeat flag for each."""
    total = max(float(seconds), 0.001)
    b = sorted({round(float(x), 3) for x in (beats or []) if 0 <= float(x) <= total + 2})
    downs = sorted(float(d) for d in (downbeats or []))
    if len(b) < 2:
        step = 60.0 / CLIP_BPM
        b = [round(0.5 + k * step, 3) for k in range(max(2, int((total - 0.5) / step) + 1))]
        downs = b[::4]
    flags = [1 if any(abs(x - d) < 0.06 for d in downs) else 0 for x in b]
    if not any(flags):
        flags = [1 if k % 4 == 0 else 0 for k in range(len(b))]
    return b, flags


def figure_layer(figures: list[dict], *, shape: str, seconds: float, beats=None, downbeats=None,
                 band: tuple[int, int] | None = None, arrive: float = 0.0, clip_height: float | None = None) -> dict:
    """The figures as {css, html, js} for a page whose GSAP timeline is `tl`. figures come from
    place_assets (src, aspect, feet_x). arrive: when a figure with no `from` comes in (after a title card).
    clip_height: figure_clip's own size instead of the item's small/medium/large."""
    if not figures:
        return {"css": "", "html": "", "js": []}
    total = round(float(seconds), 3)
    grid, flags = beat_grid(beats, downbeats, total)
    css, html = [FIGURE_CSS], []
    boxes = layout(figures, shape, band, clip_height)
    js = [f"var FB = {_js_list(grid)}, FD = {_js_list(flags, 0)};", *FIGURE_JS.strip("\n").splitlines()]
    for n, f in enumerate(figures):
        fid = f"fig{n + 1}"
        box = boxes[n]
        shadow_w = round(min(box["width"], box["height"] * 0.8) * 0.62, 1)
        shadow_h = round(max(shadow_w * 0.16, 6), 1)
        origin = f"{(box['feet_x'] - box['left']) / max(box['width'], 1) * 100:.1f}% 100%"
        css.append(f"      #{fid}-body {{ left: {box['left']}px; top: {box['top']}px; width: {box['width']}px; "
                   f"height: {box['height']}px; transform-origin: {origin}; }}")
        css.append(f"      #{fid}-shadow {{ left: {box['feet_x'] - shadow_w / 2:.1f}px; "
                   f"top: {box['feet_y'] - shadow_h * 0.55:.1f}px; width: {shadow_w}px; height: {shadow_h}px; }}")
        if f.get("alive") and f.get("video"):
            # A live character: the painted WebM (with alpha) IS the motion, so nothing moves it here but
            # its arrival and leaving. HyperFrames extracts its frames by time (data-start): a seek is exact.
            html.append(f'<div id="{fid}" class="fig"><div id="{fid}-body" class="fig-body">'
                        f'<video id="{fid}-v" class="fig-pose" src="{_esc(f["video"])}" '
                        f'data-start="{float(f["video_start"]):.3f}" data-duration="{float(f["video_dur"]):.3f}" '
                        f'data-track-index="{5 + n}" muted playsinline></video></div></div>')
            start = float(f["video_start"])
            end = f.get("to")
            opts = {"id": fid, "T": total, "alive": True, "f0": round(start, 3),
                    "f1": round(float(end), 3) if end is not None else -1}
            js.append("FIGS({" + ", ".join(f"{k}: {json.dumps(v)}" for k, v in opts.items()) + ", B: FB, D: FD});")
            continue
        then = f.get("then") or None
        swap = bool(then and f.get("src2"))
        poses = f'<img id="{fid}-a" class="fig-pose" src="{_esc(f["src"])}" alt="" />'
        if swap:
            poses += f'<img id="{fid}-b" class="fig-pose" src="{_esc(f["src2"])}" alt="" />'
        html.append(f'<div id="{fid}" class="fig"><div id="{fid}-shadow" class="fig-shadow"></div>'
                    f'<div id="{fid}-body" class="fig-body">{poses}</div></div>')
        start = f.get("from")
        start = float(start) if start is not None else float(arrive)
        end = f.get("to")
        opts = {"id": fid, "T": total, "h": box["height"], "m1": f.get("move") or "bounce",
                "m2": (then or {}).get("move") or f.get("move") or "bounce",
                "f0": round(start, 3), "f1": round(float(end), 3) if end is not None else -1,
                "sw": round(float(then["at"]), 3) if then else -1, "swap": swap}
        js.append("FIGS({" + ", ".join(f"{k}: {json.dumps(v)}" for k, v in opts.items()) + ", B: FB, D: FD});")
    return {"css": "\n".join(css), "html": '<div id="figs">' + "".join(html) + "</div>", "js": js, "boxes": boxes}


def bring_alive(placed: list[dict], *, shape: str, band, seconds: float, beats, downbeats, arrive: float,
                assets: Path, log: Path | None = None, _paint=None) -> list[dict]:
    """Paint any live character among the placed figures at the size its own layout box gives (the
    same layout() figure_layer will compute), into assets/. Slow; runs only inside a job."""
    if not any(f.get("alive") for f in placed):
        return placed
    c = _clawd()
    paint = getattr(c, "place_alive", None) if c else None      # paint_alive for every live row
    if paint is None:
        raise StudioRefused("The live Clawd add-on isn't set up here, so 'alive' can't be painted. The still "
                            "figures still work: leave out 'alive'.")
    boxes = layout(placed, shape, band)
    kwargs = {"seconds": seconds, "beats": beats, "downbeats": downbeats, "arrive": arrive,
              "assets": assets, "log": log}
    if _paint is not None:
        kwargs["_paint"] = _paint
    return paint(placed, boxes, **kwargs)


def title_leaves(lines: list[dict], seconds: float, opening: float | None = None) -> float:
    """When the lyric page's title card has gone (0 with none): figures with no `from` arrive then."""
    first = opening if opening is not None else (lines[0]["start"] if lines else float(seconds))
    if lines and first > 2.4:
        return round(max(first - 0.5, 1.2), 3)
    return 0.0


# ── figure_clip: one figure, one move, a few seconds ───────────────────────

_CLIP_STYLE = """
      * { margin: 0; padding: 0; box-sizing: border-box; }
      html, body { width: 100%; height: 100%; overflow: hidden; background: #0d1f24; }
      #root { position: relative; width: 100%; height: 100%; overflow: hidden; }
      #back { position: absolute; inset: 0; overflow: hidden; }
      #back .night { position: absolute; inset: 0;
                     background: radial-gradient(ellipse at 50% 35%, #1f4b50 0%, #12292e 55%, #081316 100%); }
      #glow { position: absolute; left: 20%; top: 10%; width: 60%; height: 60%; border-radius: 50%;
              background: radial-gradient(closest-side, rgba(255,206,150,0.22), rgba(255,206,150,0)); }
      #bg { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }
      .veil { position: absolute; inset: 0; background: rgba(8,19,22,0.35); }
"""


def _projects_dir() -> Path:
    d = config.load().projects_dir
    d.mkdir(parents=True, exist_ok=True)
    return d


def _clip_project(who: str, pose: str, move: str, shape: str) -> Path:
    base = f"hf-figure-{who}-{pose}-{move}" + ("" if shape == "square" else f"-{shape}")
    base = re.sub(r"[^a-z0-9-]+", "-", base.lower())[:58].rstrip("-")
    root = _projects_dir()
    for k in range(1, 200):
        name = base if k == 1 else f"{base}-{k}"
        if not (root / name).exists():
            return root / name
    raise StudioRefused("There are too many clips of that figure and move already; tidy some first.")


def _clip_window(cache: Path, timing: dict, total: float, seconds: float) -> float:
    """Where in the song the clip starts: the bar the first sung line falls in (so there is singing and
    a beat), early enough that the clip fits."""
    downs = sorted(float(d) for d in timing.get("downbeats", []))
    try:
        lines = json.loads((cache / "song.lines.json").read_text(encoding="utf-8"))
        first = min(float(l["start"]) for l in lines if "start" in l)
        start = max((d for d in downs if d <= first), default=first)
    except (OSError, ValueError):
        start = downs[0] if downs else 0.0
    if start + seconds > total:
        start = max(0.0, total - seconds)
    return round(start, 3)


def clip_html(*, title: str, shape: str, seconds: float, figure: dict, move: str, beats, downbeats,
              song: str = "", background: str = "") -> str:
    w, h = shape_size(shape)
    total = round(float(seconds), 3)
    item = dict(figure, move=move, place="centre", **{"from": 0.0, "to": None})
    layer = figure_layer([item], shape=shape, seconds=total, beats=beats, downbeats=downbeats,
                         clip_height=CLIP_HEIGHT)
    if background:
        back = f'<img id="bg" src="{_esc(background)}" alt="" /><div class="veil"></div>'
        moves = [f'tl.fromTo("#bg", {{scale: 1.04}}, {{scale: 1.10, duration: {total:.3f}, ease: "none"}}, 0);']
    else:
        back = '<div class="night"></div><div id="glow"></div>'
        moves = [f'tl.fromTo("#glow", {{xPercent: -10, yPercent: 6}}, {{xPercent: 10, yPercent: -6, '
                 f'duration: {total:.3f}, ease: "none"}}, 0);']
    moves += layer["js"]
    moves.append(f'tl.to({{}}, {{duration: 0.001}}, {max(total - 0.001, 0):.3f});')
    audio = (f'      <audio id="song" src="{_esc(song)}" data-start="0" data-duration="{total:.3f}" '
             f'data-track-index="10" data-volume="1"></audio>') if song else ""
    return "\n".join([
        "<!doctype html>", '<html lang="en">', "  <head>", '    <meta charset="UTF-8" />',
        f'    <meta name="viewport" content="width={w}, height={h}" />', f"    <title>{_esc(title)}</title>",
        "    <!-- Written by the studio's figure closet (figure_clip). Don't edit by hand: call figure_clip again. -->",
        # GSAP from its public CDN, pinned; the renderer's browser fetches it.
        '    <script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>',
        "    <style>" + _CLIP_STYLE + layer["css"] + "\n    </style>", "  </head>", "  <body>",
        f'    <div id="root" data-composition-id="main" data-start="0" data-duration="{total:.3f}" '
        f'data-fps="30" data-width="{w}" data-height="{h}">',
        f'      <div id="back">{back}</div>', f"      {layer['html']}", *([audio] if audio else []),
        "    </div>", "    <script>", "      const tl = gsap.timeline({ paused: true });",
        "\n".join("      " + m for m in moves),
        '      window.__timelines = window.__timelines || {};', '      window.__timelines["main"] = tl;',
        "      tl.seek(0);", "    </script>", "  </body>", "</html>", ""])


def _write_project(project: Path, index_html: str, assets: dict[str, Path]) -> None:
    hf = _hf()
    if hf is not None and hasattr(hf, "write_project_files"):
        hf.write_project_files(project, index_html, assets)
        return
    raise StudioRefused("The HyperFrames part of the studio (studio/hyperframes.py) is missing, so a clip "
                        "can't be built.")


def figure_clip(identity: str, figure: str, move: str = "bounce", song: str = "", seconds: float = 8,
                shape: str = "square", background: str = "", draft: bool = True, *, _spawn=None) -> dict:
    who_makes = maker_label(identity)
    move = check_move(move)
    shape = check_shape(shape or CLIP_SHAPES_DEFAULT)
    fig = resolve_figure(figure)
    try:
        seconds = float(seconds)
    except (TypeError, ValueError):
        raise StudioRefused(f"seconds should be a number, like 8, not '{seconds}'.") from None
    if not (2 <= seconds <= CLIP_MAX_S):
        raise StudioRefused(f"seconds should be between 2 and {CLIP_MAX_S:g}, not {seconds:g}.")
    bg = None
    if str(background or "").strip():
        bg = readable(background, "background picture")
        if bg.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
            raise StudioRefused("The background should be a png, jpg or webp.")
    beats: list[float] = []
    downs: list[float] = []
    audio = None
    cut_from = 0.0
    song_title = ""
    if str(song or "").strip():
        from . import songs
        audio, song_title = songs.resolve_song(song)
        cache = songs.cache_dir(audio, song_title)
        if not (cache / "timing.json").is_file():
            raise StudioRefused(f"'{song_title}' isn't timed yet, and the figure moves on its beats. Run "
                                f"song_prepare(song=...) first, or leave song blank for a plain {CLIP_BPM:g} BPM.")
        timing = json.loads((cache / "timing.json").read_text(encoding="utf-8"))
        total = seconds_of(audio)
        if total < 2:
            raise StudioRefused(f"I can't read how long {audio.name} is.")
        seconds = min(seconds, total)
        cut_from = _clip_window(cache, timing, total, seconds)
        beats = [round(float(b) - cut_from, 3) for b in timing.get("beats", [])
                 if cut_from - 2 <= float(b) <= cut_from + seconds + 2]
        downs = [round(float(d) - cut_from, 3) for d in timing.get("downbeats", [])
                 if cut_from - 2 <= float(d) <= cut_from + seconds + 2]
    project = _clip_project(fig["who"], fig["pose"], move, shape)
    title = f"{fig['name']} {move}"
    try:
        assets = project / "assets"
        assets.mkdir(parents=True)
        placed = place_assets([{**fig, "figure": fig["name"]}], assets)[0]
        song_src = ""
        if audio is not None:
            out = assets / "song.m4a"
            fade = max(0.0, seconds - 0.6)
            proc = run([config.load().ffmpeg, "-n", "-v", "error", "-ss", f"{cut_from:.3f}", "-t", f"{seconds:.3f}",
                        "-i", str(audio), "-vn", "-af", f"afade=t=in:d=0.15,afade=t=out:st={fade:.3f}:d=0.6",
                        "-c:a", "aac", "-b:a", "192k", str(out)], timeout=300)
            if proc.returncode != 0 or not out.is_file():
                raise StudioRefused(f"ffmpeg couldn't cut the song: {proc.stderr.strip()[-300:]}")
            song_src = "assets/song.m4a"
        extra: dict[str, Path] = {}
        bg_rel = ""
        if bg is not None:
            name = "bg" + bg.suffix.lower()
            extra[name] = bg
            bg_rel = f"assets/{name}"
        page = clip_html(title=title, shape=shape, seconds=seconds, figure=placed, move=move, beats=beats,
                         downbeats=downs, song=song_src, background=bg_rel)
        _write_project(project, page, extra)
        (project / "figure.json").write_text(json.dumps({
            "figure": fig["name"], "move": move, "shape": shape, "seconds": seconds,
            "song": song_title, "song_from": cut_from, "made_by": who_makes,
            "made_at": datetime.now().isoformat(timespec="seconds")}, ensure_ascii=False, indent=1) + "\n",
            encoding="utf-8")
    except StudioRefused:
        shutil.rmtree(project, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(project, ignore_errors=True)
        raise StudioRefused(f"The clip couldn't be built: {exc}") from None
    out_name = project.name.replace("hf-", "", 1) + ".mp4"
    out_path = project / "out" / ("drafts" if draft else "") / out_name
    job = jobs.start("figure_clip", who_makes, title, {
        "project": str(project), "out": str(out_path), "draft": bool(draft), "figure": fig["name"],
        "move": move, "shape": shape, "seconds": seconds}, heavy=True, _spawn=_spawn)
    where = (f"{out_path.parent} (a draft never lands in your output folder)" if draft
             else f"{out_path.parent}, then copied into your output folder's clips/ when it finishes")
    return {"ok": True, "figure": fig["name"], "move": move, "shape": shape, "seconds": seconds,
            "song": song_title or f"none (a plain {CLIP_BPM:g} BPM)", "song_from": cut_from,
            "project": project.name, "folder": str(project), "job_id": job["job_id"], "draft": bool(draft),
            "lands_in": where,
            "next_step": f"film_render_status(job_id='{job['job_id']}', wait_s=40) until it is done, then "
                         f"film_look(what='{job['job_id']}') before anyone sees it."}


def run_figure_clip_job(job: dict) -> dict:
    """The figure_clip job: check the project with HyperFrames, render it, and land a final."""
    hf = _hf()
    if hf is None:
        raise StudioRefused("The HyperFrames part of the studio is missing.")
    project = Path(job["project"])
    out = Path(job["out"])
    jobs.update(job, stage="checking the project")
    report = hf.hf_check(project)
    if not report.get("ok"):
        shutil.rmtree(project, ignore_errors=True)
        findings = " | ".join(report.get("findings") or [])[:600]
        raise StudioRefused(f"HyperFrames check found {report.get('errors')} error(s), so the clip was taken "
                            f"down again: {findings or 'no details'}")
    jobs.update(job, stage="rendering")
    code = hf.render_project(job, project, out, bool(job.get("draft")))
    if code != 0 or not out.is_file() or not out.stat().st_size:
        return {"error": f"the render did not come out (exit code {code}); the log's tail has why"}
    landed = jobs.land(out, whole_song=False, draft=bool(job.get("draft")))
    return {"out": str(out), "landed": landed,
            "next_step": f"film_look(what='{out}') to see it."
                         + (" It is a draft: it stays in the project's out/drafts/." if job.get("draft") else "")}


# ── the tools ──────────────────────────────────────────────────────────────

def register(mcp) -> None:
    import asyncio
    from .core_tools import refusing

    @mcp.tool(name="figure_closet", annotations={"readOnlyHint": True})
    @refusing("Not read: ")
    async def figure_closet_tool(identity: str = "", who: str = "") -> dict:
        """THE FIGURE CLOSET: the cut-out pictures you can make dance, each a named pose.

        Words to reach for: what figures do we have, which poses, cut-outs, the closet, show me the
        figures, paper doll, figure list, what can dance in the video.
        who: one character's name, or blank for everyone.
        Returns each pose with the name to ask for (like star-happy), its file and size, plus the
        moves (bounce, sway, spin, hop, wave, still), places (left, centre, right) and sizes (small,
        medium, large). The package's example character is listed with from: example. Changes nothing.
        identity: who is asking (any name).
        """
        return await asyncio.to_thread(figure_closet, identity, who)

    @mcp.tool(name="figure_add", annotations={"readOnlyHint": False})
    @refusing("Not added: ")
    async def figure_add_tool(identity: str = "", picture: str = "", who: str = "", pose: str = "") -> dict:
        """PUT A CUT-OUT IN THE FIGURE CLOSET, as one named pose, so it can dance in any video.

        Words to reach for: add this cut-out to the closet, save this figure, new pose, keep this
        cut-out, add a figure, store the transparent png.
        picture: a PNG (or WebP) with a see-through background, from a folder the studio reads. A
          picture with no real transparency is refused: cut it out first (the closet never removes
          a background itself).
        who: a plain name for the character (letters, digits, - or _), like star or grandma.
        pose: a plain name for the pose (dance, wave, cheer). The figure is then called
          <who>-<pose>. An existing pose is never overwritten: pick another name.
        The empty see-through margin is trimmed (4 px kept). Written into the closet folder only.
        """
        return await asyncio.to_thread(figure_add, identity, picture, who, pose)

    @mcp.tool(name="figure_clip", annotations={"readOnlyHint": False})
    @refusing("Not started: ")
    async def figure_clip_tool(identity: str = "", figure: str = "", move: str = "bounce", song: str = "",
                               seconds: float = 8, shape: str = "square", background: str = "",
                               draft: bool = True) -> dict:
        """A LITTLE CLIP OF ONE FIGURE DANCING: one cut-out from the closet doing one move to the beat.

        Words to reach for: a cute dancing clip, make the figure bounce, little dancing video, make it
        spin, wave hello clip, sticker animation.
        figure: a name from figure_closet, like star-happy.
        move: bounce (a hop on every beat, bigger on the downbeat), sway, spin (a paper-doll turn each
          bar), hop (a big jump onto each downbeat), wave (a quick rock like a wave hello), still.
        song: a timed song (song_prepare first) to dance to; the clip starts on the bar where the
          singing starts, with the song under it. Blank = no sound, a plain 100 BPM.
        seconds: 2-60 (default 8). shape: square (default), landscape or vertical.
        background: a picture behind it (png/jpg/webp); blank = a soft dark gradient.
        draft: true (default) renders into the project's out/drafts/, which never lands in your
          output folder. false renders a final, copied into the output folder's clips/.
        Builds projects/hf-figure-<who>-<pose>-<move>[-shape][-2] and starts a job that checks it
        with HyperFrames and renders it. Returns at once with a job_id: film_render_status(job_id,
        wait_s=40), then look with film_look before anyone sees it.
        """
        return await asyncio.to_thread(figure_clip, identity, figure, move, song, seconds, shape, background,
                                       draft)
