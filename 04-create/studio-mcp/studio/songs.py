"""Songs: find a song, read its home folder, time its KNOWN lyrics, check the timing, and place a
line by ear.

The rules this module keeps:

- **Lyrics come from the person you make videos with.** They are never transcribed or guessed.
  The aligner places the words it is given; with no words it refuses and asks for them.
- **The best lyrics are the words as sung, repeats and all.** A take often sings more than the
  sheet (an extra chorus, a hook three times). The aligner can only place words it is given, so
  it stretches sheet lines over singing it has no words for. Two checks run after every timing
  to catch that (``weak_lines`` and ``unsheeted``), written to ``song.check.json``.
- **A line placed by ear is trusted.** ``song_line_set`` marks it ``"placed_by": "ear"``; the
  checks never flag it again and count its whole span as sung.
- **Nothing is overwritten.** ``song.lines.json`` keeps ONE backup, the newest step back
  (``song.lines.json.bak``); the aligner's own first times stay on each ear-placed line.
  A hand-tuned song is never re-timed unless ``redo=true`` says so.

Where things live (all inside STUDIO_HOME except the songs themselves, which are only read):

- songs: any audio under the configured ``music_dirs`` (searched recursively), and in song
  folders: each sub-folder of a ``song_folders_dirs`` entry is one song's home (the song, its
  lyrics, ``references/`` (pictures straight in the folder count as references too),
  ``key_frames/NN_M-SS_what.png``, clips, ``beat_map.md``).
- timing caches: ``STUDIO_HOME/timing/<song>-<key>/`` holds ``lyrics.txt``, ``timing.json``,
  ``song.lines.json``, ``song.lrc``, ``song.check.json``, ``envelope.json``, ``song.tuned.md``
  and ``stems/``: all plain text, JSON or audio, readable without this package.
- an optional lyrics shelf: ``STUDIO_HOME/lyrics/`` (sheets named for their song).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shutil
import statistics
from datetime import datetime
from pathlib import Path

from . import config, jobs, lyric_lines, song_names
from .common import (AUDIO_EXT, IMAGE_EXT, VIDEO_EXT, StudioRefused, clock_tenths, ffmpeg, maker,
                     parse_clock, readable, run, seconds_of, slug, writable)

PREPARE_LIMIT_S = 2 * 3600
LYRICS_EXT = (".md", ".txt")
_NOISE_WORDS = {"take", "lyrics", "lyric", "final", "mix", "song", "mp3", "wav", "the", "a", "master", "demo"}
# The person's lyrics beside the song, same name: "Paper Boats.mp3" + "Paper Boats.md".
SIDECAR_NAMES = ("{stem}.md", "{stem}.txt", "{stem} lyrics.md", "{stem} lyrics.txt",
                 "{stem}_lyrics.md", "{stem}_lyrics.txt", "{stem}-lyrics.md", "{stem}-lyrics.txt")
# A vocal-only file beside the song makes timing much faster (no separation needed).
VOCAL_STEM_NAMES = ("{stem} (Vocals)", "{stem} (Vocal)", "{stem} Vocals", "{stem}_vocals", "{stem}-vocals",
                    "{stem} vocal", "{stem}_vocal")
HAND_EDIT_GRACE_S = 60          # song.lines.json newer than timing.json by more than this = tuned by hand
HOLD_AFTER_LINE_S = 0.6         # a line stays this long after its last word...
LINE_GAP_S = 0.6                # ...but leaves this long before the next one arrives

# Check 1: a line that lasts far longer than its words need (the aligner stretched it over
# singing the sheet does not have). Tuned on real takes: an honest slow line runs under about
# 0.75 s a word; a stretched one runs well over a second a word.
LONG_LINE_S_PER_WORD = 0.9       # never flag a line slower than this...
LONG_LINE_MEDIAN_MULTIPLE = 2.5  # ...or than this many times the song's own median pace
LONG_LINE_MIN_S = 4.0            # and never a line shorter than this (a held one- or two-word note)
FLAGGED_LINE_S_PER_WORD = 0.6    # a flagged line is shown this long a word, not frozen for its whole span
UNFLAGGED_LINE_S_PER_WORD = 1.6  # any other aligner line is shown at most this long a word (min 2.5 s)
# Check 2: singing with no sheet words under it, measured on the vocal stem (numpy + wave).
VOICE_WINDOW_S = 0.05            # RMS window
VOICE_DB_BELOW_LOUD = 12.0       # voiced = within this many dB of the stem's loud level (95th percentile)
VOICE_GAP_CLOSE_S = 0.75         # a breath does not end a phrase
WORD_COVER_MAX_S = 2.0           # one aligned word covers at most this long (the aligner stretches words)
WORD_PAD_S = 0.3                 # and this much either side of it
UNSHEETED_GAP_CLOSE_S = 1.5      # uncovered singing broken by less than this is one stretch
UNSHEETED_MIN_S = 6.0            # report stretches at least this long
UNSHEETED_MAX_COVER = 0.15       # ...in which the sheet's words cover no more than this fraction
UNSHEETED_MIN_VOICED = 0.6       # ...and there is voice at least this much of the time

# The loudness envelope the moving backdrops read.
ENVELOPE_NAME = "envelope.json"
ENVELOPE_HZ = 10                 # values a second
ENVELOPE_VERSION = 1
ENVELOPE_RATE = 8000             # ffmpeg decodes to this, mono, before the RMS
ENVELOPE_RANGE_DB = 30.0         # 0 = this far below the loud level (98th percentile), 100 = loud
ENVELOPE_RELEASE_S = 0.35        # a hit rises at once and falls back like a meter

TUNED_NOTE = "song.tuned.md"
LINES_BAK = "song.lines.json.bak"
RETIMED_BAK = "song.lines.retimed.json"   # the lines as they were before a re-timing (one, newest)
LINE_SET_TAG = "(song_line_set)"
NOTE_NEAR_S = 5.0
AROUND_S = 10.0                  # song_lines(around="3:00") shows lines within this of 3:00
_NOTE_TIME = re.compile(r"(?<![\d:.])(\d{1,2}):([0-5]\d)(?:\.\d+)?(?![\d:])")
_KEY_FRAME = re.compile(r"^(\d+)_(\d+)-(\d{2})_(.+)$")
_norm_title = song_names.norm_title


# ── small pieces ───────────────────────────────────────────────────────────

def _words(text: str) -> set[str]:
    found = re.findall(r"[a-z0-9]+", str(text or "").lower().replace("’", ""))
    return {w for w in found if w not in _NOISE_WORDS and not w.isdigit()}


def _read_text(p: Path) -> str:
    return Path(p).read_text(encoding="utf-8-sig", errors="replace")


def song_key(audio: Path) -> str:
    """A cheap, stable id for one audio file: its size and first megabyte."""
    h = hashlib.sha256(str(audio.stat().st_size).encode())
    with open(audio, "rb") as fh:
        h.update(fh.read(1 << 20))
    return h.hexdigest()[:8]


def cache_dir(audio: Path, title: str = "") -> Path:
    return config.load().timing_dir / f"{slug(title or Path(audio).stem) or 'song'}-{song_key(Path(audio))}"


def _lyric_shelf() -> Path:
    return config.load().home / "lyrics"


# ── song folders ───────────────────────────────────────────────────────────

def _song_folder_roots() -> list[Path]:
    return [Path(r) for r in config.load().song_folders_dirs]


def _song_folder_dirs() -> list[Path]:
    s = config.load()
    skip = {s.finished_folder_name}
    out = []
    for root in _song_folder_roots():
        out += song_names.subfolders(root, skip_also=skip)
    return out


def _inside_song_folder(path: Path) -> Path | None:
    """The song folder `path` sits in (at any depth), or None."""
    try:
        p = Path(path).resolve()
    except OSError:
        return None
    for root in _song_folder_roots():
        try:
            rel = p.relative_to(root.resolve())
        except (ValueError, OSError):
            continue
        if len(rel.parts) >= 2 and _norm_title(rel.parts[0]) not in song_names.NOT_SONG_FOLDERS:
            return root / rel.parts[0]
    return None


def _folder_audio(folder: Path) -> list[Path]:
    """The song(s) in one song folder: audio straight inside it, then any audio deeper down named
    for the folder. A vocal stem is never the song."""
    try:
        top = [p for p in sorted(folder.iterdir()) if p.is_file() and p.suffix.lower() in AUDIO_EXT
               and not _is_vocal_stem_name(p)]
    except OSError:
        return []
    if top:
        return top
    want = _norm_title(folder.name)
    return [p for p in sorted(folder.rglob("*"))
            if p.is_file() and p.suffix.lower() in AUDIO_EXT and _norm_title(p.stem) == want]


def _is_vocal_stem_name(p: Path) -> bool:
    n = p.stem.lower()
    return n in ("vocals", "vocal") or bool(re.search(r"[\s_(\-]vocals?\)?$", n))


def is_beat_map(text: str) -> bool:
    """Most of its lines start with a time range, or it holds a Start/End table: a beat map (the
    person's shot plan), never lyrics. Uses the beat-map reader when it is installed."""
    try:
        from . import beats
        fn = getattr(beats, "looks_like_beat_map", None)
        if fn:
            return bool(fn(text))
    except ImportError:
        pass
    rows = [l.strip() for l in str(text or "").splitlines() if l.strip()]
    if any(re.match(r"^\|?\s*start\s*\|\s*end\s*\|", l, re.I) for l in rows):
        return True
    content = [l for l in rows if not l.startswith("#")]
    timed = [l for l in content if re.match(r"^[-*\s]*\d{1,2}[:.]\d{2}\s*-", l)]
    return len(timed) >= 3 and len(timed) >= 0.5 * max(1, len(content))


def looks_like_lyric_sheet(text: str) -> bool:
    """Two or more [Section] lines on their own: a lyric sheet, not a shot list or a note."""
    return len(re.findall(r"(?m)^\s*\[[^\]\n]{2,40}\]\s*$", text or "")) >= 2


def lyrics_in_folder(folder: Path | None, title: str = "") -> Path | None:
    """The person's words in the song's home folder: a .md/.txt named for the folder or the song,
    else lyrics.* or *lyrics*. Only files straight inside the folder; an empty file doesn't
    count; a beat map or story notes are never lyrics, even when named for the song."""
    if not folder or not Path(folder).is_dir():
        return None
    names = {_norm_title(Path(folder).name), _norm_title(title)} - {""}
    ranked = []
    for p in sorted(Path(folder).iterdir()):
        if not p.is_file() or p.suffix.lower() not in LYRICS_EXT:
            continue
        stem = p.stem.lower()
        if "beat_map" in stem.replace(" ", "_") or "story" in stem or "template" in stem:
            continue
        rank = 0 if _norm_title(p.stem) in names else 1 if stem == "lyrics" else 2 if "lyric" in stem else None
        if rank is None:
            continue
        try:
            text = _read_text(p)
        except OSError:
            continue
        if text.strip() and not is_beat_map(text):
            ranked.append((rank, str(p), p))
    return min(ranked)[2] if ranked else None


def lyrics_beside(audio: Path) -> Path | None:
    """Lyrics dropped next to the song with the same name (see SIDECAR_NAMES). Empty files don't count."""
    for pattern in SIDECAR_NAMES:
        p = Path(audio).with_name(pattern.format(stem=Path(audio).stem))
        try:
            if p.is_file() and _read_text(p).strip() and not is_beat_map(_read_text(p)):
                return p
        except OSError:
            continue
    return None


def _shelf_sheets(title: str) -> list[Path]:
    shelf = _lyric_shelf()
    want = _words(title)
    if not want or not shelf.is_dir():
        return []
    hits = []
    for p in shelf.rglob("*"):
        if not p.is_file() or p.suffix.lower() not in LYRICS_EXT or not want <= _words(p.stem):
            continue
        try:
            text = _read_text(p)
        except OSError:
            continue
        if text.strip() and not is_beat_map(text):
            hits.append(p)
    return sorted(hits, key=lambda p: p.stat().st_mtime, reverse=True)


def vocal_stem_for(audio: Path) -> dict:
    """A vocal-only file for this song, if one is beside it: {"vocal": path, "folder": path} or {}.
    Looked for next to the song (VOCAL_STEM_NAMES, any audio type), in a "<song> Stems" or
    "stems" folder beside it (a file with "vocal" in its name), and in the song's home folder."""
    audio = Path(audio)
    places = [audio.parent]
    home = home_folder(audio, audio.stem)
    if home and home not in places:
        places.append(home)
    for place in places:
        for pattern in VOCAL_STEM_NAMES:
            for ext in AUDIO_EXT:
                p = place / (pattern.format(stem=audio.stem) + ext)
                if p.is_file() and p != audio:
                    return {"vocal": str(p), "folder": str(place)}
        if home is not None and place == home:      # a bare "vocals.wav" only counts in a song's own folder
            for ext in AUDIO_EXT:
                p = place / f"vocals{ext}"
                if p.is_file() and p != audio:
                    return {"vocal": str(p), "folder": str(place)}
        for sub in (place / f"{audio.stem} Stems", place / "stems"):
            if sub.is_dir():
                found = sorted(p for p in sub.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXT
                               and "vocal" in p.name.lower() and "backing" not in p.name.lower()
                               and "instrumental" not in p.name.lower())
                lead = [p for p in found if "lead" in p.name.lower()]
                pick = (lead or found)[:1]
                if pick:
                    return {"vocal": str(pick[0]), "folder": str(sub)}
    return {}


def key_frame_times(folder) -> list[dict]:
    """Key frames named 'NN_M-SS_description.png' -> [{path, seconds, label, number}], by time.
    `folder` is the song folder or its key_frames folder. Files that don't match are left out."""
    folder = Path(folder)
    if (folder / "key_frames").is_dir():
        folder = folder / "key_frames"
    if not folder.is_dir():
        return []
    out = []
    for p in folder.iterdir():
        m = _KEY_FRAME.match(p.stem) if p.is_file() and p.suffix.lower() in IMAGE_EXT else None
        if m:
            out.append({"path": str(p), "seconds": int(m.group(2)) * 60 + int(m.group(3)),
                        "label": m.group(4).replace("_", " "), "number": int(m.group(1))})
    out.sort(key=lambda r: (r["seconds"], r["number"]))
    return out


def key_frame_shots(frames: list[dict], total: float | None = None) -> tuple[list[dict], list[dict]]:
    """Timed key frames -> shots: each runs from its time to the next frame's time (the last to
    the song's end, when its length is known). Two frames stamped with the same time can't both
    have it: the later-numbered one is kept and the other is listed in skipped, with why."""
    kept: dict[int, dict] = {}
    skipped = []
    for k in frames:
        held = kept.get(k["seconds"])
        if held is None or k["number"] > held["number"]:
            if held is not None:
                skipped.append((held, k))
            kept[k["seconds"]] = k
        else:
            skipped.append((k, held))
    order = [kept[t] for t in sorted(kept)]
    shots = []
    for i, k in enumerate(order):
        end = order[i + 1]["seconds"] if i + 1 < len(order) else total
        shot = {"start": k["seconds"], "clip": k["path"], "label": k["label"]}
        if end and float(end) > k["seconds"]:
            shot["end"] = round(float(end), 3)
        shots.append(shot)
    why = [{"clip": lost["path"], "label": lost["label"],
            "reason": f"frame {lost['number']:02d} and frame {won['number']:02d} are both stamped "
                      f"{lost['seconds'] // 60}:{lost['seconds'] % 60:02d}; the later-numbered one was kept"}
           for lost, won in skipped]
    return shots, why


def _music_files():
    s = config.load()
    seen = set()
    for root in s.music_dirs:
        root = Path(root)
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("*")):
            if p.is_file() and p.suffix.lower() in AUDIO_EXT and not _is_vocal_stem_name(p) \
                    and "stems" not in [x.lower() for x in p.parent.name.split()] and str(p) not in seen:
                seen.add(str(p))
                yield p, "music", p.stem


def _is_song_folder(folder: Path, known_titles: set[str]) -> bool:
    """Audio in it, OR named like a known song, OR a lyrics file named for it, OR a references folder."""
    if _folder_audio(folder) or _norm_title(folder.name) in known_titles:
        return True
    if (folder / "references").is_dir() or (folder / "key_frames").is_dir():
        return True
    want = _norm_title(folder.name)
    try:
        return any(p.is_file() and p.suffix.lower() in LYRICS_EXT and _norm_title(p.stem) == want
                   for p in folder.iterdir())
    except OSError:
        return False


def song_folders() -> list[Path]:
    known = {_norm_title(t) for _a, _w, t in _music_files()}
    return [d for d in _song_folder_dirs() if _is_song_folder(d, known)]


def home_folder(audio: Path | None, title: str = "") -> Path | None:
    """The song's home folder: the one it sits in, else the one named like it (exact)."""
    if audio is not None:
        inside = _inside_song_folder(Path(audio))
        if inside is not None:
            return inside
    titles = [title] + ([Path(audio).stem] if audio is not None else [])
    return song_names.folder_for(_song_folder_dirs(), titles)


def _images_under(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXT)


# Pictures straight in the song folder are references too. Dropping a picture into the folder
# itself, not references/, is the natural thing to do; it used to leave song_folder saying
# "missing: references". A picture directly in the folder counts unless it is named like a key
# frame (NN_M-SS_name), carries a name only the studio gives its own output (<song>_cover_<8 hex>,
# *_depth, *_palette, frame_00000), or is a shot still (a shot word and a number, shot2.png,
# chorus1.png, b-roll.png, or the same name-before-the-number as a video beside it, shot2.png
# beside shot1.mp4): those are counted in shot_pictures, never as references. A picture named
# cover/folder/artwork/front or like the song is BOTH: the palette reads it as the song's cover
# when the song carries no art inside, and it is still a picture to draw from, so it is counted
# and listed in may_be_cover. Read-only: nothing is moved, renamed or written.
_MADE_BY_THE_STUDIO = re.compile(r"(?:_cover_[0-9a-f]{8}|_depth|_palette(?:_\d+)?)$|^frame_\d{5}$", re.I)
_SHOT_WORD = re.compile(r"^(?:shot|b[\s_-]?roll|chorus|verse|bridge|intro|outro|scene|clip|take)[\s_-]*[\d\s_-]*$", re.I)
_COVER_NAMES = {"cover", "folder", "artwork", "front"}


def _name_before_number(stem: str) -> str:
    return re.sub(r"[\d\s_-]+$", "", stem.lower())


def _root_pictures(folder: Path) -> tuple[list[Path], list[Path]]:
    """(references, shot stills) among the pictures straight inside a song folder."""
    try:
        files = sorted(p for p in Path(folder).iterdir() if p.is_file())
    except OSError:
        return [], []
    video_names = {_name_before_number(p.stem) for p in files if p.suffix.lower() in VIDEO_EXT} - {""}
    refs, shots = [], []
    for p in files:
        if p.suffix.lower() not in IMAGE_EXT or _KEY_FRAME.match(p.stem) or _MADE_BY_THE_STUDIO.search(p.stem):
            continue
        if _SHOT_WORD.match(p.stem) or (re.search(r"\d", p.stem) and _name_before_number(p.stem) in video_names):
            shots.append(p)
        else:
            refs.append(p)
    return refs, shots


def root_references(folder: Path | None) -> list[Path]:
    """Pictures straight inside a song folder (not in references/) that count as references."""
    return _root_pictures(Path(folder))[0] if folder else []


def _may_be_cover(picture: Path, folder: Path, title: str = "") -> bool:
    stem = _norm_title(picture.stem)
    return stem in _COVER_NAMES or stem in ({_norm_title(folder.name), _norm_title(title)} - {""})


def folder_summary(folder: Path | None, title: str = "") -> dict:
    """Counts and a few paths. references counts references/ and the pictures straight in the
    folder itself (in_folder_itself lists those, by path)."""
    if not folder:
        return {"folder": "", "lyrics_in_folder": "",
                "references": {"count": 0, "some": [], "in_folder_itself": []},
                "key_frames": {"count": 0, "timed": False, "timed_count": 0}, "clips": 0}
    folder = Path(folder)
    root, shot_stills = _root_pictures(folder)
    refs = root + _images_under(folder / "references")
    frames = _images_under(folder / "key_frames")
    timed = key_frame_times(folder)
    clips = sum(1 for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in VIDEO_EXT)
    lyr = lyrics_in_folder(folder, title)
    references = {"count": len(refs), "some": [str(p) for p in refs[:3]],
                  "in_folder_itself": [str(p) for p in root]}
    cover_like = [str(p) for p in root if _may_be_cover(p, folder, title)]
    if cover_like:
        references["may_be_cover"] = cover_like[:4]
    if shot_stills:
        references["shot_pictures"] = len(shot_stills)
    return {"folder": str(folder), "lyrics_in_folder": str(lyr) if lyr else "",
            "references": references,
            "key_frames": {"count": len(frames), "timed": bool(timed), "timed_count": len(timed)},
            "clips": clips}


def _references_phrase(refs: dict) -> str:
    """'1 reference (in the folder itself)', '3 references (1 in the folder itself, ...)', '2 references'."""
    n = refs["count"]
    here = len(refs.get("in_folder_itself") or [])
    words = f"{n} reference{'' if n == 1 else 's'}"
    if here and here == n:
        return words + " (in the folder itself)"
    if here:
        return words + f" ({here} in the folder itself, the rest in references)"
    return words


def _songs() -> list[dict]:
    """Every song once: the same song in its song folder and in a music folder (same bytes, or the
    same title as the folder) is one row, the folder copy first, the others in also_at."""
    folders = song_folders()
    by_name = {_norm_title(d.name): d for d in folders}
    entries = []
    for d in folders:
        for a in _folder_audio(d):
            entries.append((a, "song folder", a.stem))
    entries += list(_music_files())
    groups: list[dict] = []
    for audio, where, title in entries:
        try:
            key = song_key(audio)
        except OSError:
            key = str(audio)
        norm = _norm_title(title)
        folder = home_folder(audio, title) if where == "song folder" else by_name.get(norm)
        hit = next((g for g in groups if key in g["_keys"]
                    or (folder is not None and g["folder"] is not None and g["folder"] == folder
                        and norm == _norm_title(g["title"]))), None)
        if hit is None:
            groups.append({"audio": audio, "where": where, "title": title, "folder": folder,
                           "also_at": [], "_keys": {key}, "_first_key": key})
            continue
        if str(audio) == str(hit["audio"]):
            continue
        hit["_keys"].add(key)
        hit["also_at"].append({"audio": str(audio), "where": where, "same_file": key == hit["_first_key"]})
    for g in groups:
        g.pop("_keys")
        g.pop("_first_key")
    return groups


# ── song_find / song_folder ────────────────────────────────────────────────

def song_find(query: str = "", limit: int = 10) -> dict:
    wanted = _words(query)
    rows = []
    groups = _songs()
    for g in groups:
        audio, where, title = g["audio"], g["where"], g["title"]
        title_words = _words(title)
        score = len(wanted & title_words)
        if wanted and not score:
            continue
        cache = cache_dir(audio, title)
        beside = lyrics_beside(audio)
        home = folder_summary(g["folder"], title)
        in_folder = home["lyrics_in_folder"]
        shelf = [str(p) for p in _shelf_sheets(title)[:3]]
        rows.append({
            "title": title, "audio": str(audio), "where": where,
            "modified": datetime.fromtimestamp(audio.stat().st_mtime).strftime("%Y-%m-%d"),
            "folder": home["folder"], "lyrics_in_folder": in_folder,
            "lyrics_beside": str(beside) if beside else "",
            "lyrics_files": list(dict.fromkeys(([in_folder] if in_folder else [])
                                               + ([str(beside)] if beside else []) + shelf)),
            "references": home["references"], "key_frames": home["key_frames"], "clips": home["clips"],
            "vocal_stem": vocal_stem_for(audio).get("vocal", ""),
            "prepared": (cache / "song.lines.json").is_file(),
            **({"also_at": g["also_at"][:4]} if g["also_at"] else {}),
            "_rank": (score == len(wanted) and bool(wanted), score, audio.stat().st_mtime),
        })
    rows.sort(key=lambda r: r["_rank"], reverse=True)
    total = len(rows)
    rows = rows[: max(1, min(int(limit or 10), 40))]
    for r in rows:
        r.pop("_rank")
    homed = {str(g["folder"]) for g in groups if g["folder"] is not None}
    waiting = []
    for d in song_folders():
        if str(d) in homed or (wanted and not wanted & _words(d.name.replace("_", " "))):
            continue
        s = folder_summary(d, d.name)
        waiting.append({"folder": s["folder"], "title": d.name.replace("_", " "),
                        "lyrics_in_folder": s["lyrics_in_folder"], "references": s["references"]["count"],
                        "key_frames": s["key_frames"]["count"], "clips": s["clips"],
                        "says": "a folder waiting for its song: no audio in it or anywhere by that name yet"})
    out = {"ok": True, "songs": rows, "found": total, "folders_waiting": waiting}
    if not rows:
        out["next_step"] = ("No song matched. Call song_find() with no words to see the newest, or pass a "
                            "file path straight to song_prepare / lyric_video_start. Songs are looked for "
                            "in the music folders and song folders set in studio.config.json "
                            "(studio_status shows them).")
    else:
        out["next_step"] = "Make its video with lyric_video_start(song=<audio>, title=...)."
    out["next_step"] += (" Lyrics are taken in this order: lyrics= passed in, then the words in the song's "
                         "folder (lyrics_in_folder), then the words beside the audio (lyrics_beside), then "
                         "the words it was last timed with, then the lyrics shelf; with none, ask the "
                         "person you make videos with for them. song_folder(song) says what a song's "
                         "folder has and is missing.")
    return out


def _nearest_titles(raw: str, n: int = 3) -> list[str]:
    import difflib
    names: dict[str, str] = {}
    for g in _songs():
        names.setdefault(_norm_title(g["title"]), g["title"])
    for d in song_folders():
        names.setdefault(_norm_title(d.name), d.name.replace("_", " "))
    close = difflib.get_close_matches(_norm_title(raw), list(names), n=n, cutoff=0.45)
    words = _words(raw)
    for key, title in names.items():
        if len(close) >= n:
            break
        if key not in close and words & _words(title):
            close.append(key)
    return [names[k] for k in close[:n]]


def _plain_list(items: list[str]) -> str:
    return ", ".join(items) if items else "nothing yet"


def _beat_map_line(folder: Path) -> dict:
    """{file, beats} for the beat map in this folder, or {}. Read-only; never raises."""
    try:
        from . import beats
        path = beats.find_beat_map(folder)
        if path is None:
            return {}
        read = beats.parse_beat_map(_read_text(path))
        return {"file": path.name, "beats": len(read["beats"])}
    except Exception:
        return {}


def _writable_song_root() -> Path | None:
    """The first song-folders root the studio may create a folder in (inside STUDIO_HOME or the output)."""
    for root in _song_folder_roots():
        try:
            writable(root)
            return root
        except StudioRefused:
            continue
    return None


def find_home(song: str) -> tuple[Path | None, Path | None, str]:
    """(the song folder or None, the song's audio or None, its title) for a title, an audio path or
    a folder. Creates nothing."""
    raw = str(song or "").strip().strip('"')
    if not raw:
        raise StudioRefused("Name the song: a few words of its title, its path, or its folder.")
    folder = audio = None
    title = raw
    as_path = Path(raw).expanduser()
    if as_path.is_dir():
        folder = _inside_song_folder(as_path / "x")
    if folder is None:
        folder = next((d for d in _song_folder_dirs() if _norm_title(d.name) == _norm_title(raw)), None)
    if folder is None:
        try:
            audio, title = resolve_song(raw)
            folder = home_folder(audio, title)
        except StudioRefused as exc:
            if "No song matches" not in str(exc):
                raise
    if folder is not None:
        title = title if audio is not None else folder.name.replace("_", " ")
        if audio is None:
            group = next((g for g in _songs() if g["folder"] is not None and Path(g["folder"]) == folder), None)
            if group:
                audio, title = group["audio"], group["title"]
    return folder, audio, title


def song_folder(identity: str, song: str, make: bool = False, shots: bool = False) -> dict:
    """What a song's home folder holds and what it is missing, in plain words. make=True with no
    folder yet creates <song folders>/<Title_With_Underscores>/ with an empty references/ inside.
    Nothing else is ever created, moved, renamed or overwritten."""
    who = maker(identity)
    raw = str(song or "").strip().strip('"')
    folder, audio, title = find_home(raw)
    if folder is None:
        name = song_names.folder_name_for(title if audio is not None else raw)
        if not name:
            raise StudioRefused("That title has no letters a folder name can keep.")
        root = _writable_song_root()
        planned = (root / name) if root else None
        if not make and audio is None:
            near = _nearest_titles(raw)
            return {"ok": True, "folder": "", "title": raw, "found": False, "did_you_mean": near,
                    "says": (f"No song or song folder matches '{raw}'."
                             + (f" Did you mean: {'; '.join(near)}?" if near else " song_find() lists what there is.")
                             + (f" Only for a NEW song: song_folder(song='{raw}', make=true) starts {planned} "
                                f"with an empty references folder inside." if planned else ""))}
        if not make:
            return {"ok": True, "folder": "", "title": title, "would_make": str(planned or ""),
                    "says": (f"'{title}' has no song folder yet"
                             + (f" (the song itself is at {audio})" if audio else "")
                             + (f". song_folder(song='{raw}', make=true) makes {planned} with an empty "
                                f"references folder inside." if planned else "."))}
        if planned is None:
            raise StudioRefused("None of the song folders set in studio.config.json is inside STUDIO_HOME or "
                                "the output folder, and the studio only ever writes there, so nothing was made. "
                                "Make the folder yourself, or add a song_folders_dirs entry inside STUDIO_HOME.")
        if planned.exists():
            raise StudioRefused(f"Something called {planned.name} is already there; nothing was made.")
        writable(planned)
        planned.mkdir(parents=True)
        (planned / "references").mkdir()
        return {"ok": True, "made": True, "made_by": who, "folder": str(planned), "title": title,
                "says": (f"Made {planned} with an empty references folder inside. Drop the song "
                         f"('{name}.mp3') and its lyrics ('{name}.md') straight into it, pictures to draw "
                         f"from into references (or straight into the folder: both count), and key frames named NN_M-SS_what.png (their time in "
                         f"the song) into a key_frames folder."),
                "drop": {"song": str(planned / f"{name}.mp3"), "lyrics": str(planned / f"{name}.md"),
                         "references": str(planned / "references"), "key_frames": str(planned / "key_frames")}}
    s = folder_summary(folder, title)
    has, missing = [], []
    if _folder_audio(folder):
        has.append("the song")
    elif audio is not None:
        has.append(f"the song (it lives outside the folder, at {audio})")
    else:
        missing.append("the song")
    beside = lyrics_beside(audio) if audio is not None else None
    if s["lyrics_in_folder"]:
        has.append("lyrics")
    elif beside:
        has.append(f"lyrics (beside the song, at {beside}, not in this folder)")
    else:
        missing.append("lyrics")
    n = s["references"]["count"]
    (has if n else missing).append(_references_phrase(s["references"]) if n else "references")
    frames = s["key_frames"]
    if frames["count"]:
        has.append(f"{frames['count']} key frames" + (f" ({frames['timed_count']} with their time in the name)"
                                                       if frames["timed"] else ""))
    if s["clips"]:
        has.append(f"{s['clips']} clip{'' if s['clips'] == 1 else 's'}")
    beat_map = _beat_map_line(folder)
    if beat_map:
        has.append(f"a beat map ({beat_map['file']}, {beat_map['beats']} beat{'' if beat_map['beats'] == 1 else 's'}"
                   f": beat_map_read reads it)")
    stem = vocal_stem_for(audio) if audio is not None else {}
    prepared = audio is not None and (cache_dir(audio, title) / "song.lines.json").is_file()
    if audio is not None:
        if stem:
            has.append("a vocal stem")
        if prepared:
            has.append("timed lyric lines")
        else:
            missing.append("the timing: song_prepare(song) will do it now" if (s["lyrics_in_folder"] or beside)
                           else "the timing (song_prepare, once the lyrics are there)")
    notes = [p.name for p in sorted(folder.iterdir())
             if p.is_file() and p.suffix.lower() in LYRICS_EXT and str(p) != s["lyrics_in_folder"]]
    says = f"has: {_plain_list(has)}; missing: {_plain_list(missing) if missing else 'nothing'}."
    if notes:
        says += f" Notes that are not lyrics: {', '.join(notes[:4])}."
    if audio is None:
        says += " A folder waiting for its song."
    all_shots = bool(shots)
    song_s = seconds_of(audio) if audio is not None else None
    shot_list, skipped = key_frame_shots(key_frame_times(folder), song_s or None)
    out = {"ok": True, "folder": str(folder), "title": title, "audio": str(audio) if audio else "",
           "has": has, "missing": missing, "says": says,
           "lyrics_in_folder": s["lyrics_in_folder"], "lyrics_beside": str(beside) if beside else "",
           "references": s["references"], "key_frames": frames, "clips": s["clips"],
           "vocal_stem": stem.get("vocal", ""), "prepared": prepared, "notes": notes[:8]}
    if beat_map:
        out["beat_map"] = beat_map
    if make:
        out["made"] = False
        out["says"] += " The folder already exists, so nothing was made."
    if shot_list:
        out["key_frame_shots"] = {"count": len(shot_list),
                                  ("list" if all_shots else "first"): shot_list if all_shots else shot_list[:3],
                                  "how": "music_video_assemble(shots=[{start, end, clip}]) takes these as they are: "
                                         "each runs until the next key frame's time"
                                         + ("." if all_shots else "; song_folder(song, shots=true) gives them all.")}
        if skipped:
            out["key_frame_shots"]["skipped"] = skipped
    return out


def resolve_song(song: str) -> tuple[Path, str]:
    """(audio path, title) for a path or a few words of a title. Two matches are refused, never guessed."""
    raw = str(song or "").strip().strip('"')
    if not raw:
        raise StudioRefused("Name the song: a file path, or a few words of its title.")
    if Path(raw).suffix.lower() in AUDIO_EXT or "/" in raw or "\\" in raw:
        p = readable(raw, "song")
        if p.suffix.lower() not in AUDIO_EXT:
            raise StudioRefused(f"{p.name} isn't an audio file.")
        title = p.stem
        home = _inside_song_folder(p)
        if home is not None and _norm_title(p.stem) in ("song", "audio", "track"):
            title = home.name.replace("_", " ")
        return p, title
    wanted = _words(raw)
    hits = [(g["audio"], g["title"]) for g in _songs() if wanted and wanted <= _words(g["title"])]
    exact = [h for h in hits if _norm_title(h[1]) == _norm_title(raw)]
    if len(exact) == 1:
        return exact[0]
    if not hits:
        raise StudioRefused(f"No song matches '{raw}'. song_find() lists what there is.")
    if len(hits) > 1:
        names = "; ".join(str(a) for a, _ in hits[:6])
        raise StudioRefused(f"'{raw}' matches {len(hits)} songs. Pass the path of the one you mean: {names}")
    return hits[0]


# ── the lyrics ─────────────────────────────────────────────────────────────

def gather_lyrics(audio: Path, title: str, lyrics: str = "", lyrics_path: str = "") -> tuple[str, str]:
    """(the words, where they came from). Refuses, asking for them, if there are none."""
    if str(lyrics or "").strip():
        return str(lyrics).strip(), "passed in"
    if str(lyrics_path or "").strip():
        p = readable(lyrics_path, "lyrics file")
        return _read_text(p), str(p)
    in_folder = lyrics_in_folder(home_folder(audio, title), title)
    if in_folder:
        return _read_text(in_folder), str(in_folder)
    beside = lyrics_beside(audio)
    if beside:
        return _read_text(beside), str(beside)
    kept = cache_dir(audio, title) / "lyrics.txt"
    if kept.is_file():
        return kept.read_text(encoding="utf-8"), str(kept)
    sheets = _shelf_sheets(title)
    if len(sheets) == 1:
        return _read_text(sheets[0]), str(sheets[0])
    if len(sheets) > 1:
        raise StudioRefused("I need the lyrics for this one, and the lyrics shelf has more than one sheet that "
                            "could be it. Pass lyrics_path= with the right one: "
                            + "; ".join(str(s) for s in sheets[:5]))
    names = ", ".join(pattern.format(stem=Path(audio).stem) for pattern in SIDECAR_NAMES[:4])
    raise StudioRefused(f"I need the lyrics for '{title}', and I never guess or transcribe them. Ask the person "
                        f"you make videos with for the words as sung (with the repeats). They can go in the "
                        f"song's folder named for the song, or beside the song as one of: {names}; or pass "
                        f"them as lyrics= (with [Verse] / [Chorus] lines if you have them).")


_TAG_LINE = re.compile(r"\[[^\]\n]{1,60}\]")
_HEADING_LINE = re.compile(r"(#{1,6}\s.*|\*\*[^*]{1,80}\*\*:?.*|-{3,}|```.*)")
_AFTER_LYRICS = re.compile(r"[#*\s]*(style|styles|notes?|prompt|genre|tags|production|about)\b", re.I)
_LYRICS_HEADING = re.compile(r"[#*\s]*lyrics\s*:?\s*\**\s*:?\s*", re.I)
_LABEL_LINE = re.compile(r"(title|style|styles|genre|tags|prompt|by|written by|bpm|key)\s*:.*", re.I)


def clean_sheet(sheet: str) -> str:
    """A lyric sheet -> only its [Section] lines and the lines that are sung.

    Sheets come in several layouts (**Title** / **Lyrics** / **Style** blocks, '## Lyrics', or bare
    words). With section tags, the sung part runs from the first tag to the first heading after it
    (Style, Notes...). With none, headings, "Title:"-style label lines and a Style block go."""
    lines = [l.strip().lstrip("﻿") for l in str(sheet or "").splitlines()]
    first = next((i for i, l in enumerate(lines) if _TAG_LINE.fullmatch(l)), None)
    kept = []
    if first is not None:
        for l in lines[first:]:
            if _TAG_LINE.fullmatch(l):
                kept.append(l)
            elif _HEADING_LINE.fullmatch(l) and (_AFTER_LYRICS.match(l) or l.startswith(("#", "---"))):
                break
            elif l and not _HEADING_LINE.fullmatch(l):
                kept.append(l)
        return "\n".join(kept)
    rows = lines
    under = next((i for i, l in enumerate(rows) if _HEADING_LINE.fullmatch(l) and _LYRICS_HEADING.fullmatch(l)), None)
    for l in rows[under + 1:] if under is not None else rows:
        if _AFTER_LYRICS.match(l) and (_HEADING_LINE.fullmatch(l) or _LABEL_LINE.fullmatch(l)):
            break
        if l and not _HEADING_LINE.fullmatch(l) and not (under is None and _LABEL_LINE.fullmatch(l)):
            kept.append(l)
    return "\n".join(kept)


def sung_text(sheet: str) -> str:
    """The words that are actually sung: a cleaned sheet without its [Section] lines."""
    return "\n".join(l for l in clean_sheet(sheet).splitlines() if not _TAG_LINE.fullmatch(l))


# ── timing state ───────────────────────────────────────────────────────────

_HAND_TUNED_REFUSAL = ("These lyrics differ from the ones this song was timed with, so it would be timed again, "
                       "but {lines} was tuned by hand after the timing and timing again would replace it. "
                       "Pass redo=true to song_prepare to replace it (the hand-tuned file is kept once as "
                       + RETIMED_BAK + ").")


def _sha_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


def _read_check(cache: Path) -> dict:
    try:
        return json.loads((Path(cache) / "song.check.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def by_ear(line) -> bool:
    return isinstance(line, dict) and str(line.get("placed_by") or "").lower() == "ear"


def hand_tuned(cache: Path) -> bool:
    """Was song.lines.json changed by hand after the machine wrote it? A line placed by ear always
    means yes."""
    lines = Path(cache) / "song.lines.json"
    if not lines.is_file():
        return False
    try:
        if any(by_ear(l) for l in json.loads(lines.read_text(encoding="utf-8"))):
            return True
    except (OSError, ValueError, AttributeError):
        pass
    machine = _read_check(cache).get("lines_sha")
    if machine:
        return _sha_file(lines) != machine
    timing = Path(cache) / "timing.json"
    return timing.is_file() and lines.stat().st_mtime > timing.stat().st_mtime + HAND_EDIT_GRACE_S


def timing_state(cache: Path, words: str, came_from: str) -> str:
    """new (never timed) | same (timed with these words) | changed | hand_tuned (changed, and a
    hand-tuned song.lines.json would be lost)."""
    cache = Path(cache)
    if not (cache / "song.lines.json").is_file():
        return "new"
    kept = cache / "lyrics.txt"
    if came_from == str(kept) or not kept.is_file():
        return "same"
    if clean_sheet(words).strip() == kept.read_text(encoding="utf-8").strip():
        return "same"
    return "hand_tuned" if hand_tuned(cache) else "changed"


def need_media() -> Path:
    """The media environment's python, or a plain refusal saying what to set."""
    py = config.load().media_python
    if not py:
        raise StudioRefused("Songs can't be timed yet: media_python is not set. Make the media virtual "
                            "environment (README, step 3) and put its python's path in studio.config.json "
                            "as \"media_python\" (or the STUDIO_MEDIA_PYTHON environment variable).")
    if not Path(py).is_file():
        raise StudioRefused(f"media_python is set to {py}, but there is no python there. Check the path in "
                            f"studio.config.json.")
    return Path(py)


def prepare_plan(identity: str, song: str, *, lyrics: str = "", lyrics_path: str = "", redo: bool = False) -> dict:
    """Check a timing request and describe it. Writes nothing.

    Returns: audio, song_title, cache, lyrics_from, lyrics_text, redo, vocal, state, prepared
    (already timed with these words and redo not asked), and retime_because when it will re-time."""
    audio, title = resolve_song(song)
    cache = cache_dir(audio, title)
    words, came_from = gather_lyrics(audio, title, lyrics, lyrics_path)
    if len(sung_text(words).split()) < 4:
        raise StudioRefused("Those lyrics have fewer than four sung words; there is nothing to time.")
    state = timing_state(cache, words, came_from)
    if state == "hand_tuned" and not redo:
        raise StudioRefused(_HAND_TUNED_REFUSAL.format(lines=cache / "song.lines.json"))
    plan = {"made_by": maker(identity), "song_title": title, "audio": str(audio), "cache": str(cache),
            "lyrics_from": came_from, "lyrics_text": words, "redo": bool(redo),
            "vocal": vocal_stem_for(audio).get("vocal", ""), "state": state,
            "prepared": state == "same" and not redo}
    if state in ("changed", "hand_tuned"):
        plan["retime_because"] = f"the lyrics from {came_from} differ from the ones it was timed with"
    return plan


def prepare_start(identity: str, song: str, *, lyrics: str = "", lyrics_path: str = "", redo: bool = False,
                  _spawn=None) -> dict:
    """song_prepare: already timed -> the summary at once; otherwise a heavy job."""
    plan = prepare_plan(identity, song, lyrics=lyrics, lyrics_path=lyrics_path, redo=redo)
    if plan["prepared"]:
        cache = Path(plan["cache"])
        ensure_checked(cache)
        return prepared_summary(cache, note="Already timed with these lyrics. Pass redo=true to time it again.")
    need_media()
    job = jobs.start("song_prepare", plan["made_by"], f"{plan['song_title']} (timing)", plan, heavy=True,
                     _spawn=_spawn)
    job.pop("lyrics_text", None)
    job["note"] = "Timing as a job. film_render_status(job_id, wait_s=40) shows how it is going."
    return job


def prepared_summary(cache: Path, note: str = "") -> dict:
    cache = Path(cache)
    lines = json.loads((cache / "song.lines.json").read_text(encoding="utf-8"))
    weak = [l["text"] for l, flag in zip(lines, line_flags(lines)) if flag]
    check = _read_check(cache)
    out = {"ok": True, "status": "done", "cache": str(cache), "lines_file": str(cache / "song.lines.json"),
           "lrc": str(cache / "song.lrc"), "lines": len(lines),
           "timed": sum(1 for l in lines if "start" in l), "weak_lines": weak[:20],
           "unsheeted": check.get("unsheeted", []),
           "next_step": note or ("lyric_video_start(song=..., title=...) reads this timing. To move a line by "
                                 "ear: song_lines(song) numbers them, then song_line_set(song, line, start, end) "
                                 "places one.")}
    placed = sum(1 for l in lines if by_ear(l))
    if placed:
        out["placed_by_ear"] = placed
    if (cache / "song.check.json").is_file():
        out["check_file"] = str(cache / "song.check.json")
    said = unsheeted_sentence(out["unsheeted"], tuned_notes(cache, out["unsheeted"])) or _check_failed_sentence(check)
    if said:
        out["ask"] = said
    return out


def check_fields(cache: Path) -> dict:
    """weak_lines, unsheeted and the plain ask, for a job record. Empty if the cache can't be read."""
    try:
        summary = prepared_summary(cache)
    except (OSError, ValueError):
        return {}
    out = {"weak_lines": summary["weak_lines"], "unsheeted": summary["unsheeted"]}
    if summary.get("ask"):
        out["ask"] = summary["ask"]
    return out


# ── the checks ─────────────────────────────────────────────────────────────

_LINE_WORD = re.compile(r"[a-z0-9]+(?:['-][a-z0-9]+)*")


def word_count(text: str) -> int:
    return len(_LINE_WORD.findall(str(text or "").lower().replace("’", "'")))


def long_lines(lines: list[dict]) -> list[dict]:
    """Timed lines lasting far longer than their words need. Returns the line dicts themselves.
    A line placed by ear is held as long as it is sung, so it is never one of them."""
    paces = [(l["end"] - l["start"]) / n for l in lines
             if "start" in l and "end" in l and (n := word_count(l["text"])) and not by_ear(l)]
    if not paces:
        return []
    per_word = max(LONG_LINE_S_PER_WORD, LONG_LINE_MEDIAN_MULTIPLE * statistics.median(paces))
    out = []
    for l in lines:
        n = word_count(l.get("text"))
        if "start" not in l or "end" not in l or not n or by_ear(l):
            continue
        took = float(l["end"]) - float(l["start"])
        if took > LONG_LINE_MIN_S and took > n * per_word:
            out.append(l)
    return out


def _long_line_note(line: dict) -> str:
    took = float(line["end"]) - float(line["start"])
    n = word_count(line["text"])
    return f"runs {took:.1f} s for {n} word{'' if n == 1 else 's'}: the take may have more words than the sheet here"


def _clock_mmss(t: float) -> str:
    t = int(round(float(t)))
    return f"{t // 60}:{t % 60:02d}"


def unsheeted_sentence(ranges: list[dict], notes: list[str] | None = None) -> str:
    if not ranges:
        return ""
    spans = [f"{_clock_mmss(r['from'])} to {_clock_mmss(r['to'])}" for r in ranges]
    spans = spans[0] if len(spans) == 1 else ", ".join(spans[:-1]) + " and " + spans[-1]
    said = (f"There is singing from {spans} that has no words on the sheet. Ask the person you make videos "
            f"with for the lyrics as sung (with the repeats), then song_prepare again. If they say it is only "
            f"humming or an instrument there, write that with its time in the song's {TUNED_NOTE} so nobody "
            f"asks again.")
    if notes:
        said += f" The song's {TUNED_NOTE} already has a note about this: " + " ".join(f'"{n}"' for n in notes)
    return said


def line_flags(lines: list[dict]) -> list[str]:
    """One plain flag per line ("" for none). A line placed by ear carries no flag."""
    long_ones = {id(l) for l in long_lines(lines)}
    out = []
    for l in lines:
        if by_ear(l):
            out.append("")
        elif id(l) in long_ones:
            out.append(_long_line_note(l))
        elif l.get("check"):
            out.append(str(l["check"]))
        elif "start" not in l:
            out.append("not timed: no word of it was found in the take")
        elif float(l.get("cover", 0) or 0) < 0.6:
            out.append(f"only {round(float(l.get('cover', 0)) * 100)}% of its words were heard: check by ear")
        else:
            out.append("")
    return out


def _ear_spans(lines: list[dict]) -> list[tuple[float, float]]:
    out = []
    for l in lines:
        if by_ear(l) and "start" in l and "end" in l:
            try:
                out.append((float(l["start"]), float(l["end"])))
            except (TypeError, ValueError):
                continue
    return out


def tuned_notes(cache: Path, ranges: list[dict]) -> list[str]:
    """Paragraphs of song.tuned.md (not song_line_set's own log lines) that name a time within
    NOTE_NEAR_S of one of the reported stretches."""
    try:
        text = (Path(cache) / TUNED_NOTE).read_text(encoding="utf-8-sig")
    except OSError:
        return []
    found = []
    for para in re.split(r"\n\s*\n", text):
        body = " ".join(l.strip() for l in para.splitlines()
                        if l.strip() and not l.lstrip().startswith("#") and LINE_SET_TAG not in l)
        if not body:
            continue
        times = [int(m.group(1)) * 60 + int(m.group(2)) for m in _NOTE_TIME.finditer(body)]
        if any(float(r["from"]) - NOTE_NEAR_S <= t <= float(r["to"]) + NOTE_NEAR_S for t in times for r in ranges):
            found.append(body[:400])
    return found[:3]


def _check_failed_sentence(check: dict) -> str:
    if check.get("error"):
        return f"The check for singing that isn't on the sheet could not run: {check['error']}"
    return ""


def _close_gaps(mask, longest: int):
    """Fill runs of False no longer than `longest` frames that sit between two True runs."""
    out = mask.copy()
    import numpy as np
    idx = np.flatnonzero(mask)
    if len(idx) < 2:
        return out
    for a, b in zip(idx[:-1], idx[1:]):
        if 1 < b - a <= longest + 1:
            out[a + 1:b] = True
    return out


def _runs(mask) -> list[tuple[int, int]]:
    import numpy as np
    edges = np.diff(np.concatenate(([0], mask.astype(np.int8), [0])))
    return list(zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)))


def _voice_levels(wav: Path):
    """RMS in dB per VOICE_WINDOW_S window, mono, from a plain PCM wav (stdlib wave + numpy)."""
    import wave
    import numpy as np
    with wave.open(str(wav), "rb") as w:
        rate, channels, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        if width not in (1, 2, 4):
            raise wave.Error(f"{width * 8}-bit samples")
        kind = {1: np.uint8, 2: np.int16, 4: np.int32}[width]
        scale = float(1 << (8 * width - 1))
        win = max(1, int(rate * VOICE_WINDOW_S))
        chunk = win * 200
        levels = []
        while True:
            raw = w.readframes(chunk)
            if not raw:
                break
            x = np.frombuffer(raw, dtype=kind).astype(np.float32)
            if width == 1:
                x -= 128.0
            x = x.reshape(-1, channels).mean(axis=1) / scale
            m = len(x) // win
            if m:
                levels.append(np.sqrt((x[: m * win].reshape(m, win) ** 2).mean(axis=1)))
    if not levels:
        raise ValueError("the vocal file is empty")
    return 20 * np.log10(np.concatenate(levels) + 1e-9)


def make_vocal_wav(stem: Path, cache: Path) -> Path:
    """A 16 kHz mono PCM copy of a vocal file, for the checks and the aligner (made once)."""
    out = Path(cache) / "vocal_16k.wav"
    if not out.is_file():
        writable(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        proc = run([ffmpeg(), "-v", "error", "-n", "-i", str(stem), "-ac", "1", "-ar", "16000", str(out)], timeout=600)
        if proc.returncode != 0 or not out.is_file():
            raise RuntimeError(f"ffmpeg couldn't read the vocal file: {proc.stderr.strip()[-300:]}")
    return out


def find_unsheeted(vocal: Path, word_timings: list[dict], cache: Path | None = None,
                   placed: list[tuple[float, float]] | None = None) -> list[dict]:
    """Stretches where the vocal has voice but no aligned sheet word is under it.

    Uses word start/end, never line spans, and lets one word cover at most WORD_COVER_MAX_S: a
    word the aligner stretched over a whole extra chorus must not hide that chorus. `placed` are
    the (start, end) of lines a PERSON placed by ear: those spans count as covered whole. A wav the
    stdlib can't read (float samples, mp3...) is turned into vocal_16k.wav by ffmpeg first."""
    import wave
    import numpy as np
    try:
        db = _voice_levels(vocal)
    except (wave.Error, EOFError):
        if cache is None:
            raise
        db = _voice_levels(make_vocal_wav(vocal, cache))
    loud = float(np.percentile(db, 95))
    voiced = _close_gaps(db > loud - VOICE_DB_BELOW_LOUD, int(VOICE_GAP_CLOSE_S / VOICE_WINDOW_S))
    covered = np.zeros(len(db), bool)
    for w in word_timings or []:
        try:
            start, end = float(w["start"]), float(w["end"])
        except (KeyError, TypeError, ValueError):
            continue
        a = int(max(0.0, start - WORD_PAD_S) / VOICE_WINDOW_S)
        b = int((min(end, start + WORD_COVER_MAX_S) + WORD_PAD_S) / VOICE_WINDOW_S) + 1
        covered[a:b] = True
    for start, end in placed or []:
        a = int(max(0.0, start - WORD_PAD_S) / VOICE_WINDOW_S)
        b = int((end + WORD_PAD_S) / VOICE_WINDOW_S) + 1
        covered[a:b] = True
    bare = _close_gaps(voiced & ~covered, int(UNSHEETED_GAP_CLOSE_S / VOICE_WINDOW_S))
    out = []
    for a, b in _runs(bare):
        seconds = (b - a) * VOICE_WINDOW_S
        if seconds < UNSHEETED_MIN_S:
            continue
        if covered[a:b].mean() > UNSHEETED_MAX_COVER or voiced[a:b].mean() < UNSHEETED_MIN_VOICED:
            continue
        out.append({"from": round(float(a) * VOICE_WINDOW_S, 1), "to": round(float(b) * VOICE_WINDOW_S, 1),
                    "seconds": round(float(seconds), 1)})
    return out


def _vocal_for_check(cache: Path, timing: dict) -> Path:
    for p in (timing.get("vocal"), Path(cache) / "vocal_16k.wav"):
        if p and Path(p).is_file():
            return Path(p)
    raise FileNotFoundError("there is no vocal audio in the timing folder (timing.json names none)")


def check_song(cache: Path, *, fresh: bool = False) -> dict:
    """Both checks, written to <cache>/song.check.json. Over-long lines also get a `check` note in
    song.lines.json, unless that file was tuned by hand (then it is left exactly as it is).
    fresh=True: the lines were just written by the timing, so they are the machine's own.
    Best-effort: a failed voice check is recorded as `error`, never raised."""
    cache = Path(cache)
    lines_file = cache / "song.lines.json"
    lines = json.loads(lines_file.read_text(encoding="utf-8"))
    before = _read_check(cache)
    hand = False if fresh else hand_tuned(cache)
    flagged = []
    for l in long_lines(lines):
        note = _long_line_note(l)
        flagged.append({"text": l["text"], "start": l["start"], "end": l["end"], "check": note})
        if "the take may have more words" not in str(l.get("check", "")):
            l["check"] = f"{l['check']}; {note}" if l.get("check") else note
    report = {
        "checked_at": jobs.stamp(), "long_lines": flagged, "unsheeted": [],
        "thresholds": {
            "long_line": {"s_per_word_floor": LONG_LINE_S_PER_WORD, "median_multiple": LONG_LINE_MEDIAN_MULTIPLE,
                          "min_s": LONG_LINE_MIN_S},
            "unsheeted": {"window_s": VOICE_WINDOW_S, "db_below_loud": VOICE_DB_BELOW_LOUD,
                          "voice_gap_close_s": VOICE_GAP_CLOSE_S, "word_cover_max_s": WORD_COVER_MAX_S,
                          "word_pad_s": WORD_PAD_S, "gap_close_s": UNSHEETED_GAP_CLOSE_S,
                          "min_s": UNSHEETED_MIN_S, "max_cover": UNSHEETED_MAX_COVER,
                          "min_voiced": UNSHEETED_MIN_VOICED}},
    }
    try:
        timing = json.loads((cache / "timing.json").read_text(encoding="utf-8"))
        vocal = _vocal_for_check(cache, timing)
        report["vocal"] = str(vocal)
        report["unsheeted"] = find_unsheeted(vocal, timing.get("word_timings", []), cache, placed=_ear_spans(lines))
    except Exception as exc:   # best-effort: the timing stands without this check
        report["error"] = f"{type(exc).__name__}: {exc}"
    ear = [i + 1 for i, l in enumerate(lines) if by_ear(l)]
    if ear:
        report["placed_by_ear"] = ear
    notes = tuned_notes(cache, report["unsheeted"])
    if notes:
        report["tuned_notes"] = notes
    if hand:
        report["lines_hand_tuned"] = True
        if before.get("lines_sha"):
            report["lines_sha"] = before["lines_sha"]
    else:
        text = json.dumps(lines, ensure_ascii=False, indent=1)
        if text != lines_file.read_text(encoding="utf-8"):
            lines_file.write_text(text, encoding="utf-8")
        report["lines_sha"] = _sha_file(lines_file)
    (cache / "song.check.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return report


def ensure_checked(cache: Path) -> None:
    """A timing with no song.check.json gets the checks once. Never raises."""
    cache = Path(cache)
    if (cache / "song.check.json").is_file() or not (cache / "song.lines.json").is_file():
        return
    try:
        check_song(cache)
    except Exception:
        pass


# ── the timing job ─────────────────────────────────────────────────────────

def _clear_old_timing(cache: Path) -> None:
    """New words mean a new timing: the old files go (stems stay, so separation isn't repeated).
    The old song.lines.json is kept once as RETIMED_BAK, in case it was tuned by hand."""
    lines = cache / "song.lines.json"
    if lines.is_file():
        lines.replace(cache / RETIMED_BAK)
    for name in ("timing.json", "song.lrc", "song.check.json", ENVELOPE_NAME, "vocal_16k.wav"):
        (cache / name).unlink(missing_ok=True)


def _worker_cmd(job: dict, cache: Path, vocal: Path | None) -> list[str]:
    s = config.load()
    worker = config.PACKAGE_ROOT / "studio" / "workers" / "song_prepare_worker.py"
    cmd = [str(need_media()), "-X", "utf8", str(worker), job["audio"],
           "--lyrics", str(cache / "lyrics_sung.txt"), "--out-dir", str(cache),
           "--beat-checkpoint", s.beat_checkpoint, "--model-dir", str(s.separator_model_dir)]
    if vocal:
        cmd += ["--vocal", str(vocal)]
    return cmd


def _run_worker(job: dict, cmd: list[str]) -> int:
    return jobs.run_logged(job, cmd, timeout=PREPARE_LIMIT_S)


def prepare_in_job(job: dict) -> dict:
    """The timing, inside a job that is already running (the caller holds the heavy lock).
    Returns the fields the job should record."""
    cache = writable(Path(job["cache"]))
    if job.get("prepared") and not job.get("redo") and (cache / "song.lines.json").is_file():
        ensure_checked(cache)
        return {"timed_now": False, **check_fields(cache)}
    cache.mkdir(parents=True, exist_ok=True)
    raw = job.pop("lyrics_text", None)
    if raw is None:
        kept = cache / "lyrics.txt"
        if not kept.is_file():
            raise StudioRefused("The job has no lyrics to time, and none were kept before.")
        raw = kept.read_text(encoding="utf-8")
    _clear_old_timing(cache)
    (cache / "lyrics_source.txt").write_text(raw, encoding="utf-8")
    (cache / "lyrics.txt").write_text(clean_sheet(raw), encoding="utf-8")
    (cache / "lyrics_sung.txt").write_text(sung_text(raw), encoding="utf-8")
    vocal = None
    if job.get("vocal") and Path(job["vocal"]).is_file():
        vocal = make_vocal_wav(Path(job["vocal"]), cache)
    if job.get("job_id"):
        jobs.update(job, stage="timing the song (separating the voice, finding beats, placing the words)")
    code = _run_worker(job, _worker_cmd(job, cache, vocal))
    if code != 0 or not (cache / "timing.json").is_file():
        return {"error": "the time limit stopped it" if code == -9 else
                f"the timing worker exited {code} (the log's last lines say why)"}
    lyric_lines.build(cache / "lyrics.txt", cache / "timing.json", cache / "song")
    try:
        check = check_song(cache, fresh=True)
        said = (f"{len(check['long_lines'])} over-long lines, unsheeted {check['unsheeted']}"
                + (f", check error: {check['error']}" if check.get("error") else ""))
    except Exception as exc:   # best-effort: the timing stands without the checks
        said = f"the checks could not run: {exc}"
        (cache / "song.check.json").write_text(json.dumps({"error": str(exc), "unsheeted": []}), encoding="utf-8")
    jobs.log_line(job, "checks: " + said)
    summary = prepared_summary(cache)
    timing = json.loads((cache / "timing.json").read_text(encoding="utf-8"))
    out = {"timed_now": True, "lines": summary["lines"], "timed": summary["timed"],
           "weak_lines": summary["weak_lines"], "unsheeted": summary["unsheeted"],
           "lines_file": summary["lines_file"], "lrc": summary["lrc"],
           "took": timing.get("took", {}), "vocal_from": timing.get("vocal_from", "")}
    if summary.get("ask"):
        out["ask"] = summary["ask"]
    return out


def run_prepare_job(job: dict) -> dict:
    """The song_prepare job kind."""
    out = prepare_in_job(job)
    if not out.get("error"):
        out["next_step"] = ("lyric_video_start(song=..., title=...) will use this timing. Check the weak_lines "
                            "by ear first." + (f" {out['ask']}" if out.get("ask") else ""))
    return out


# ── for the video makers ───────────────────────────────────────────────────

def timed_song(song: str) -> tuple[Path, str, Path, list[dict]]:
    audio, title = resolve_song(song)
    cache = cache_dir(audio, title)
    lines_file = cache / "song.lines.json"
    if not lines_file.is_file():
        raise StudioRefused(f"'{title}' isn't timed yet. Run song_prepare(song) first.")
    try:
        lines = json.loads(lines_file.read_text(encoding="utf-8"))
    except ValueError:
        raise StudioRefused(f"{lines_file} isn't readable JSON, so nothing was changed.") from None
    if not isinstance(lines, list) or not all(isinstance(l, dict) for l in lines):
        raise StudioRefused(f"{lines_file} isn't a list of lines, so nothing was changed.")
    return audio, title, cache, lines


def lines_for_props(lines: list[dict], total: float) -> list[dict]:
    """Every line gets a start and an end for the screen. Untimed lines are spaced between their
    neighbours (marked guessed). A line stretched over singing the sheet does not have keeps its
    start but is shown only as long as its words take; a line placed by ear is shown for its
    whole span."""
    rows = [dict(l) for l in lines]
    known = [i for i, r in enumerate(rows) if "start" in r]
    if not known:
        raise StudioRefused("Not one line of the lyrics was timed, so there is nothing to show.")
    for i, r in enumerate(rows):
        if "start" in r:
            continue
        before = max((k for k in known if k < i), default=None)
        after = min((k for k in known if k > i), default=None)
        lo = rows[before].get("end", rows[before]["start"]) if before is not None else 0.0
        hi = rows[after]["start"] if after is not None else total
        gap = (after if after is not None else len(rows)) - (before if before is not None else -1)
        step = (hi - lo) / gap
        r["start"] = round(lo + step * (i - (before if before is not None else -1)), 3)
        r["guessed"] = True
    stretched = {id(r) for r in long_lines([r for r in rows if not r.get("guessed")])}
    out = []
    for i, r in enumerate(rows):
        nxt = rows[i + 1]["start"] if i + 1 < len(rows) else total
        clear = nxt - LINE_GAP_S if i + 1 < len(rows) else nxt
        end = min(float(r.get("end", r["start"] + 2.0)) + HOLD_AFTER_LINE_S, max(clear, r["start"] + 0.5))
        if not by_ear(r):
            per_word = FLAGGED_LINE_S_PER_WORD if id(r) in stretched else UNFLAGGED_LINE_S_PER_WORD
            longest = max(2.5, per_word * len(str(r["text"]).split())) + HOLD_AFTER_LINE_S
            end = min(end, r["start"] + longest)
        if end <= r["start"]:
            end = min(r["start"] + 1.0, max(nxt, r["start"] + 0.3))
        out.append({"text": r["text"], "section": r.get("section", ""), "start": round(float(r["start"]), 3),
                    "end": round(end, 3), **({"guessed": True} if r.get("guessed") else {})})
    return out


def _envelope_of(path: Path) -> list[int]:
    """Loudness 0-100, ENVELOPE_HZ values a second, from any audio ffmpeg reads (numpy RMS)."""
    import subprocess
    import numpy as np
    proc = subprocess.run([ffmpeg(), "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(ENVELOPE_RATE),
                           "-f", "s16le", "-"], capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
    if proc.returncode != 0 or not proc.stdout:
        said = (proc.stderr or b"").decode("utf-8", "replace").strip()[-300:]
        raise RuntimeError(f"ffmpeg couldn't read {Path(path).name} for its loudness: {said or 'no sound came out'}")
    x = np.frombuffer(proc.stdout[: len(proc.stdout) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0
    win = ENVELOPE_RATE // ENVELOPE_HZ
    m = len(x) // win
    if not m:
        raise RuntimeError(f"{Path(path).name} is too short to read a loudness from")
    db = 20 * np.log10(np.sqrt((x[: m * win].reshape(m, win) ** 2).mean(axis=1)) + 1e-9)
    hi = float(np.percentile(db, 98))
    level = np.clip((db - (hi - ENVELOPE_RANGE_DB)) / ENVELOPE_RANGE_DB, 0.0, 1.0)
    keep = float(np.exp(-1.0 / (ENVELOPE_HZ * ENVELOPE_RELEASE_S)))
    out, now = [], 0.0
    for v in level.tolist():
        now = v if v > now else now * keep + v * (1 - keep)
        out.append(int(round(now * 100)))
    return out


def _file_mark(p: Path) -> list:
    st = Path(p).stat()
    return [str(p), st.st_size, int(st.st_mtime)]


def song_envelope(cache: Path, audio: Path, timing: dict | None = None) -> dict:
    """The loudness of the whole song and of its vocal, kept as plain JSON in the song's timing
    folder (envelope.json) and made again only when one of those files changes. No vocal: the
    song's own envelope stands in for it (vocal_is_song: true)."""
    sources = {"song": Path(audio)}
    vocal = (timing or {}).get("vocal")
    if vocal and Path(vocal).is_file():
        sources["vocal"] = Path(vocal)
    marks = {k: _file_mark(p) for k, p in sources.items()}
    path = writable(Path(cache) / ENVELOPE_NAME)
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
        if old.get("version") == ENVELOPE_VERSION and old.get("hz") == ENVELOPE_HZ and old.get("from") == marks:
            return old
    except (OSError, ValueError):
        pass
    out = {"version": ENVELOPE_VERSION, "hz": ENVELOPE_HZ, "from": marks,
           "note": (f"Loudness 0-100, {ENVELOPE_HZ} a second: 0 is {ENVELOPE_RANGE_DB:g} dB under the loud level "
                    f"(98th percentile), with a {ENVELOPE_RELEASE_S:g} s release. Made for the moving "
                    f"backdrops; safe to delete (it is made again)."),
           "song": _envelope_of(sources["song"])}
    if "vocal" in sources:
        out["vocal"] = _envelope_of(sources["vocal"])
    else:
        out["vocal"], out["vocal_is_song"] = list(out["song"]), True
    Path(cache).mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    return out


# ── song_lines / song_line_set ─────────────────────────────────────────────

def _line_row(i: int, line: dict, flag: str) -> dict:
    row = {"line": i + 1, "text": line.get("text", ""), "section": line.get("section", "")}
    if "start" in line:
        row["start"] = clock_tenths(line["start"])
        row["end"] = clock_tenths(line.get("end", line["start"]))
        row["seconds"] = round(float(line.get("end", line["start"])) - float(line["start"]), 1)
    else:
        row["start"] = row["end"] = ""
    if by_ear(line):
        row["placed_by"] = "ear"
    if flag:
        row["flag"] = flag
    return row


def _plain_text(text: str) -> str:
    t = str(text or "").casefold().replace("’", "'").replace("‘", "'")
    return " ".join(re.sub(r"[^\w' ]+", " ", t).split())


def _pick_line(lines: list[dict], line) -> int:
    """`line`: the number song_lines gives (from 1) or a few of its words. Never guesses."""
    raw = line if isinstance(line, int) and not isinstance(line, bool) else str(line or "").strip()
    if raw == "" or raw is None:
        raise StudioRefused("Name the line: its number from song_lines(song), or a few of its words.")
    if isinstance(raw, int) or (isinstance(raw, str) and raw.isdigit()):
        n = int(raw)
        if not 1 <= n <= len(lines):
            raise StudioRefused(f"line should be 1 to {len(lines)} (song_lines numbers them), not {n}.")
        return n - 1
    want = _plain_text(raw)
    if not want:
        raise StudioRefused(f"'{raw}' has no words to look for. Give the line's number from song_lines(song).")
    hits = [i for i, l in enumerate(lines) if want in _plain_text(l.get("text"))]
    exact = [i for i in hits if _plain_text(lines[i].get("text")) == want]
    if len(exact) == 1:
        return exact[0]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise StudioRefused(f"No line has the words '{raw}'. song_lines(song) lists them with their numbers.")
    listed = "; ".join(f"line {i + 1} \"{lines[i].get('text', '')}\""
                       + (f" at {clock_tenths(lines[i]['start'])}" if "start" in lines[i] else " (not timed)")
                       for i in hits[:8])
    raise StudioRefused(f"'{raw}' is in {len(hits)} lines, so I won't guess which: {listed}. "
                        f"Pass line= with the number of the one you mean.")


def song_lines(identity: str, song: str, around: str = "") -> dict:
    """The song's timed lines, numbered, with m:ss.s times, section and any flag. Read-only."""
    audio, title, cache, lines = timed_song(song)
    flags = line_flags(lines)
    rows = [_line_row(i, l, f) for i, (l, f) in enumerate(zip(lines, flags))]
    shown = rows
    ask = str(around or "").strip()
    if ask:
        try:
            at = parse_clock(ask, "around")
        except StudioRefused:
            at = None
        if at is not None:
            shown = [r for r, l in zip(rows, lines) if "start" in l
                     and float(l.get("end", l["start"])) >= at - AROUND_S and float(l["start"]) <= at + AROUND_S]
            if not shown:
                raise StudioRefused(f"No timed line is within {AROUND_S:g} s of {clock_tenths(at)}. "
                                    f"song_lines(song) shows them all.")
        else:
            want = _plain_text(ask)
            shown = [r for r, l in zip(rows, lines) if want and want in _plain_text(l.get("text"))]
            if not shown:
                raise StudioRefused(f"No line has the words '{ask}'. song_lines(song) shows them all.")
    check = _read_check(cache)
    unsheeted = [{"from": clock_tenths(r["from"]), "to": clock_tenths(r["to"]), "seconds": r.get("seconds")}
                 for r in check.get("unsheeted", []) or []]
    timed = sum(1 for l in lines if "start" in l)
    ear = sum(1 for l in lines if by_ear(l))
    flagged = sum(1 for f in flags if f)
    says = (f"{len(lines)} lines, {timed} timed, {ear} placed by ear, {flagged} flagged by the check."
            + (f" Singing with no words on the sheet: {', '.join(u['from'] + ' to ' + u['to'] for u in unsheeted)}."
               if unsheeted else ""))
    out = {"ok": True, "song": title, "audio": str(audio), "cache": str(cache), "count": len(lines),
           "showing": len(shown), "lines": shown, "unsheeted": unsheeted, "says": says,
           "next_step": "song_line_set(song, line=<number or a few words>, start='1:03', end='1:08.5') "
                        "places one line by ear. Only times change, never the words."}
    notes = tuned_notes(cache, check.get("unsheeted", []) or [])
    if notes:
        out["tuned_notes"] = notes
    return out


def _carry_aligner(lines: list[dict], old: list[dict]) -> None:
    """Before the one .bak is replaced: an ear-placed line with no 'aligner' record takes the
    machine's values from the old backup, where that backup still holds them."""
    for i, l in enumerate(lines):
        if not by_ear(l) or "aligner" in l or i >= len(old) or not isinstance(old[i], dict):
            continue
        was = old[i]
        if not by_ear(was) and "start" in was and was.get("text") == l.get("text"):
            l["aligner"] = {"start": was["start"], "end": was.get("end", was["start"])}


def write_lrc(cache: Path, lines: list[dict]) -> Path:
    return lyric_lines.write_lrc(Path(cache) / "song.lrc", lines)


def song_line_set(identity: str, song: str, line, start="", end="", note: str = "", *, _check=None) -> dict:
    """Place one line by ear: a new start and/or end, marked "placed_by": "ear". Times only."""
    who = maker(identity)
    audio, title, cache, lines = timed_song(song)
    writable(cache)
    i = _pick_line(lines, line)
    old = dict(lines[i])
    new_start = parse_clock(start, "start")
    new_end = parse_clock(end, "end")
    if new_start is None and new_end is None:
        raise StudioRefused("Give start= or end= (or both), like start='1:03' end='1:08.5'. Nothing was changed.")
    if "start" not in old and (new_start is None or new_end is None):
        raise StudioRefused(f"Line {i + 1} has no time yet, so give both start and end. Nothing was changed.")
    s = round(new_start if new_start is not None else float(old["start"]), 3)
    e = round(new_end if new_end is not None else float(old.get("end", old["start"])), 3)
    if e <= s:
        raise StudioRefused(f"Line {i + 1} would end at {clock_tenths(e)}, which is not after its start "
                            f"({clock_tenths(s)}). Nothing was changed.")
    total = seconds_of(audio)
    if total and e > total + 0.05:
        raise StudioRefused(f"Line {i + 1} would end at {clock_tenths(e)}, past the end of the song "
                            f"({clock_tenths(total)}). Nothing was changed.")
    before = next((j for j in range(i - 1, -1, -1) if "start" in lines[j]), None)
    after = next((j for j in range(i + 1, len(lines)) if "start" in lines[j]), None)
    if before is not None:
        b_end = float(lines[before].get("end", lines[before]["start"]))
        if s < b_end - 0.001:
            raise StudioRefused(
                f"Line {i + 1} would start at {clock_tenths(s)}, but line {before + 1} "
                f"\"{lines[before].get('text', '')}\" runs until {clock_tenths(b_end)}: they would overlap by "
                f"{b_end - s:.1f} s. Move line {before + 1} first (song_line_set(song, line={before + 1}, "
                f"end='{clock_tenths(s)}')), or start this one at {clock_tenths(b_end)} or later. Nothing was changed.")
    if after is not None:
        a_start = float(lines[after]["start"])
        if e > a_start + 0.001:
            raise StudioRefused(
                f"Line {i + 1} would end at {clock_tenths(e)}, but line {after + 1} "
                f"\"{lines[after].get('text', '')}\" starts at {clock_tenths(a_start)}: they would overlap by "
                f"{e - a_start:.1f} s. Move line {after + 1} first (song_line_set(song, line={after + 1}, "
                f"start='{clock_tenths(e)}')), or end this one at {clock_tenths(a_start)} or earlier. Nothing was changed.")
    lines_file = cache / "song.lines.json"
    bak = cache / LINES_BAK
    try:
        old_bak = json.loads(bak.read_text(encoding="utf-8")) if bak.is_file() else []
    except ValueError:
        old_bak = []
    new = lines[i]
    if "aligner" not in new and not by_ear(old) and "start" in old:
        new["aligner"] = {"start": old["start"], "end": old.get("end", old["start"])}
    new["start"], new["end"] = s, e
    new["placed_by"] = "ear"
    new.pop("check", None)            # the aligner's note on its own times no longer applies
    _carry_aligner(lines, old_bak if isinstance(old_bak, list) else [])
    # One backup, the newest step back.
    shutil.copy2(lines_file, bak)
    ending = "\n" if lines_file.read_text(encoding="utf-8").endswith("\n") else ""
    lines_file.write_text(json.dumps(lines, ensure_ascii=False, indent=1) + ending, encoding="utf-8")
    write_lrc(cache, lines)
    was = (f"{clock_tenths(old['start'])}-{clock_tenths(old.get('end', old['start']))}"
           if "start" in old else "not timed")
    now = f"{clock_tenths(s)}-{clock_tenths(e)}"
    said_note = " ".join(str(note or "").split())
    tuned = cache / TUNED_NOTE
    head = "" if tuned.is_file() else "# Lines placed by ear\n\n"
    prior = tuned.read_text(encoding="utf-8") if tuned.is_file() else ""
    joiner = "" if not prior or prior.endswith("\n") else "\n"
    with open(tuned, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(head + joiner + f"- {datetime.now().strftime('%Y-%m-%d %H:%M')}, {who} {LINE_SET_TAG}: "
                 f"line {i + 1} \"{new.get('text', '')}\" was {was}, now {now}, placed by ear."
                 + (f" Note: {said_note}" if said_note else "") + "\n")
    try:
        report = (_check or check_song)(cache)
        lines_now = json.loads(lines_file.read_text(encoding="utf-8"))
        flags = line_flags(lines_now)
        check = {"unsheeted": report.get("unsheeted", []),
                 "long_lines": [l["text"] for l in report.get("long_lines", [])],
                 "this_line": flags[i] or "no flag: placed by ear"}
        said = unsheeted_sentence(report.get("unsheeted", []), tuned_notes(cache, report.get("unsheeted", [])))
        if report.get("error"):
            said = (said + " " if said else "") + _check_failed_sentence(report)
        check["says"] = said or "The check finds no singing without words on the sheet."
    except Exception as exc:   # the placement stands even if the check can't run
        check = {"error": f"{type(exc).__name__}: {exc}"}
    return {"ok": True, "song": title, "line": i + 1, "placed_by": who,
            "before": _line_row(i, old, ""), "after": _line_row(i, new, ""),
            "backup": str(bak), "tuned_note": str(tuned), "lrc": str(cache / "song.lrc"), "check": check,
            "says": f"Line {i + 1} \"{new.get('text', '')}\" was {was}, now {now}, placed by ear."}


# ── the MCP tools ──────────────────────────────────────────────────────────

def register(mcp) -> None:
    from .core_tools import refusing

    @mcp.tool(annotations={"readOnlyHint": True})
    @refusing()
    async def song_find(identity: str = "", query: str = "", limit: int = 10) -> dict:
        """FIND A SONG in the music folders and song folders set up for the studio, one row per song.

        Words to reach for: find the song, where is the mp3, list our songs, which songs do we have,
        is there a lyric sheet, is it timed yet.
        query: a few words of the title, or blank for the newest.
        Each row: the audio path, its home folder (one folder per song, named like the song), the
          lyrics found (lyrics_in_folder, lyrics_beside: "Song.mp3" + "Song.md" or .txt), references,
          key_frames (NN_M-SS_what.png, stamped with their time in the song), clips, a vocal stem if
          one sits beside it (timing is faster with one), and whether it is already timed (prepared).
          The same song in its folder and in a music folder is one row (the others in also_at).
        folders_waiting: song folders with no song in them yet.
        identity: who is asking (any name; it is only a label).
        """
        return await asyncio.to_thread(globals()["song_find"], query, limit)

    @mcp.tool(annotations={"readOnlyHint": False})
    @refusing()
    async def song_folder(identity: str = "", song: str = "", make: bool = False, shots: bool = False) -> dict:
        """A SONG'S FOLDER: what its home folder holds and what it is missing, in plain words.

        Words to reach for: song folder, where do the references go, what does this song have,
        set up a folder for the song, is everything here for the video, key frames as shots.
        song: a few words of the title, the song's path, or the folder's name.
        says: e.g. "has: the song, lyrics, 3 references; missing: the timing".
        A picture straight in the folder itself counts as a reference too (never a key-frame name,
        never one the studio made, never a shot still like shot2.png beside shot1.mp4, which is
        counted in references.shot_pictures): references.in_folder_itself lists them and says
        reads "1 reference (in the folder itself)". cover.png or <song>.png is both a reference
        and the cover the palette may read (may_be_cover).
        key_frame_shots: timed key frames as {start, end, clip, label}, ready for
          music_video_assemble(shots=...): each runs until the next key frame's time. Two frames
          stamped with the same time keep the later-numbered one (the other is in skipped, with why).
          shots=true gives all of them (default: the first 3).
        A title that matches no song and no folder says so and offers the nearest real titles.
        make: true creates <song folders>/<Title_With_Underscores>/ with an empty references/ inside,
          only when there is no folder yet and only inside STUDIO_HOME. Nothing else is ever created,
          moved, renamed or overwritten.
        """
        return await asyncio.to_thread(globals()["song_folder"], identity, song, make, shots)

    @mcp.tool(annotations={"readOnlyHint": False})
    @refusing("Not started: ")
    async def song_prepare(identity: str = "", song: str = "", lyrics: str = "", lyrics_path: str = "",
                           redo: bool = False) -> dict:
        """TIME A SONG: its beats, downbeats and when each lyric line is sung, kept as plain files.

        Words to reach for: time the lyrics, sync the words, find the beats, line timings, make an
        lrc, when is each line sung, separate the vocals.
        song: a path from song_find, or a few words of its title.
        Lyrics come from the person you make videos with, never guessed or transcribed: first the
          words in the song's folder, then the words beside the song ("Song.mp3" + "Song.md"/.txt),
          then the words it was last timed with, then the lyrics shelf (STUDIO_HOME/lyrics). With
          none, this refuses and asks. The best lyrics are the words AS SUNG, with every repeat.
        lyrics: the words, if you have them in hand. [Verse]/[Chorus] lines are kept as section
          names and never sung. A Title:/Style: block is dropped.
        lyrics_path: a lyric file to use instead.
        redo: time it again even with the same words. New words time it again by themselves (the
          separated voice is kept), unless the lines were tuned by hand: then redo=true replaces them.
        Runs as a job, one heavy job at a time: read it with film_render_status(job_id, wait_s=40).
        weak_lines: lines to check by ear: heard poorly, squashed, or running far longer than their
          words need (the take may have more words than the sheet there).
        unsheeted: stretches [{from, to, seconds}] where the voice sings but no sheet word is under
          it. If any, ask the person for the lyrics as sung (with the repeats), then call this again.
        lyric_video_start does this step itself; call this when you want the timing alone.
        """
        return await asyncio.to_thread(
            lambda: prepare_start(identity, song, lyrics=lyrics, lyrics_path=lyrics_path, redo=redo))

    @mcp.tool(annotations={"readOnlyHint": True})
    @refusing("Not read: ")
    async def song_lines(identity: str = "", song: str = "", around: str = "") -> dict:
        """THE SONG'S TIMED LINES, numbered: when each lyric line starts and ends, and what the check says.

        Words to reach for: when does this line start, list the timed lines, which line is at 1:00,
        line numbers for the song, the lrc times.
        song: a timed song (song_prepare first): a few words of the title or its path.
        around: "1:00" (lines within 10 s of it) or a few words of a line, to narrow the list.
        Each line: its number, text, section, start and end as m:ss.s, seconds, placed_by "ear" when a
        person placed it, and flag when the check doubts its time. Read-only. To move one, use
        song_line_set with its number.
        """
        return await asyncio.to_thread(globals()["song_lines"], identity, song, around)

    @mcp.tool(annotations={"readOnlyHint": False})
    @refusing("Not changed: ")
    async def song_line_set(identity: str = "", song: str = "", line: int | str = "", start: str | float = "",
                            end: str | float = "", note: str = "") -> dict:
        """PLACE A LINE BY EAR: give one lyric line the start and end the person hears, in one call.

        Words to reach for: the line starts at 1:03, the word is held till 1:08, move this line, fix
        the timing of a line, the line is late, place a line by ear, retime one line, nudge the lyric.
        line: its number from song_lines(song), or a few of its words. Words that are in more than one
          line are refused with every match and its number; it never guesses.
        start / end: "1:03", "1:03.5" or seconds. Leave one blank to keep it.
        note: what the person said, kept with the change (song.tuned.md beside the timing).
        Refuses an end before its start, a time past the song's end, and an overlap with the line
        before or after (it names that line and by how much: move it first). Only times change, never
        the words. The line is marked placed_by "ear", so the check never calls it stretched and counts
        its span as sung; the file before is kept as its one backup (song.lines.json.bak) and the
        aligner's own times stay on the line. song.lrc is remade and the check runs again.
        """
        return await asyncio.to_thread(globals()["song_line_set"], identity, song, line, start, end, note)
