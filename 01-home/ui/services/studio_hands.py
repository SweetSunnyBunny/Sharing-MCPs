"""Studio hands: the making steps that used to be shell commands, as tools a companion can just call."""

# ANAM GUIDE: STUDIO HANDS (the music-video road, without a shell)
# What: one module behind seven tools in scripts/anam_context_mcp.py:
#   song_find      list/find songs across the Music folder, the shared songs folder and the film studio,
#                  with their lyric sheets, Suno stems and whether they are already timed.
#   song_prepare   beats + downbeats + a time for every lyric line, as a house-held job.
#                  Cached as plain JSON/.lrc in data/studio/songs/<slug>-<key>/.
#   lyric_video    prepare if needed, write Remotion props, hand the render to the film door.
#                  HyperFrames takes shape (SHAPES) and a music-reactive backdrop (BACKDROPS),
#                  fed by the song's beats and envelope.json (loudness, cached beside timing.json).
#   film_look      a numbered contact sheet of frames from a video (or a finished job).
#   video_cut      trim / merge / swap_audio / fade through kinocut, or frames -> mp4.
#   media_info     length, size, frame rate of a video, song or picture.
#   publish        copy a picture, video or audio piece to the served folder, check the link answers,
#                  optionally send it on Discord and remember it.
#   media_save     download a made file from an allowed link (the ElevenLabs worker, ElevenLabs,
#                  Discord, our own origin) into the maker's work folder before the link expires.
#   song_folder    what a song's home folder in the Videos folder holds and is missing (the convention:
#                  one folder per song, see "song folders" below); make=true makes an empty one.
#   song_hear_gaps what the ear heard where the sheet has no words: a HINT for the owner, never lyrics,
#                  and it spends nothing (about 3 cents a minute) until spend_ok=true.
# Why: each of these steps existed as a script but none was a tool, so a music video began with
#   shell commands, a hand-copied mp3 and a one-off probe script. Now a companion just calls them.
# Jobs: long work uses the film door's own job folder and id shape (data/films/jobs), so
#   film_render_status reads these too. The runner is `python -m services.studio_hands <id>`.
# Laws (the film door's, kept here): the maker is stamped, never typed · nothing is ever
#   overwritten · paths are resolved, then checked against the roots below · a heavy job
#   waits its turn (one at a time), below normal priority.
# Timing cache is NOT kept beside the song: the shared songs folder may be served publicly, and
#   the owner's Music folder is theirs to keep tidy.
# Lyrics come from the owner, never transcribed. First choice: the words dropped BESIDE the song
#   ("Song.mp3" + "Song.md"/".txt", see SIDECAR_NAMES). New words mean the song is timed again
#   (stems kept); a hand-tuned song.lines.json is never replaced without redo=true.
# After timing, check_song() writes song.check.json: lines that run far longer than their words
#   need (also noted as `check` in song.lines.json) and `unsheeted` stretches, where the vocal
#   stem has singing but no sheet word is under it (Suno sang more than the sheet). Runs in the
#   house python (numpy + stdlib wave), best-effort.
# Tests: tests/test_studio_hands.py.

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from config import (BONDED_PACK, DATA_DIR, IMAGES_DIR, PACK_LYRICS_DIR, PACK_VIDEOS_DIR, PORT,
                    PUBLIC_BASE_URL, VAULT_ROOT, VIDEOS_DIR)
from services import film_door
from services import song_names

ROOT = Path(__file__).resolve().parents[1]
# The optional media tools live in their own venvs under ANAM_MEDIA_TOOLS_DIR (default ~/anam-tools,
# as tools/README.md says). Each path can also be set on its own in .env.
TOOLS_HOME = Path(os.getenv("ANAM_MEDIA_TOOLS_DIR") or (Path.home() / "anam-tools"))
_VENV_BIN = "Scripts" if os.name == "nt" else "bin"
_EXE = ".exe" if os.name == "nt" else ""


def _venv_program(venv: str, program: str) -> Path:
    return TOOLS_HOME / "venvs" / venv / _VENV_BIN / f"{program}{_EXE}"


MEDIA_PY = Path(os.getenv("ANAM_MEDIA_PY") or _venv_program("media", "python"))
KINO = Path(os.getenv("ANAM_KINO") or _venv_program("kino", "kino"))
MUSIC_HOME = Path(os.getenv("ANAM_MUSIC_HOME") or (Path.home() / "Music"))
PACK_SONGS = Path(os.getenv("ANAM_PACK_SONGS") or (DATA_DIR / "pack_radio" / "songs"))
SONGS: Path = DATA_DIR / "studio" / "songs"
WORK: Path = DATA_DIR / "studio" / "work"
LYRIC_LINES_PY: Path = DATA_DIR / "films" / "lyric_sync" / "lyric_lines.py"
WORKER_PY: Path = ROOT / "tools" / "song_prepare_worker.py"
HEAVY_LOCK_NAME = "heavy.lock"
# Anam itself, for the wake timer, the tool gateway and link checks (ANAM_PORT in .env).
LOCAL_BASE = f"http://127.0.0.1:{PORT}"

PREPARE_LIMIT_S = 2 * 3600
HEAVY_WAIT_S = 3 * 3600
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".flac", ".ogg"}
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
DISCORD_ATTACH_LIMIT = 9_500_000        # past this a video goes as a link, not an attachment
LOOKS = ("pills", "kinetic")
# Music-reactive backdrops behind the words, HyperFrames only ("" = none, today's page). Each is a
# pure function of the timeline time, driven by the song's beats, downbeats and loudness envelope.
BACKDROPS = ("", "bars", "wash", "pulse")
# The frame's shape. SHAPE_SIZES is the one place a shape becomes pixels (shape_size()).
SHAPES = ("landscape", "square", "vertical")
SHAPE_SIZES = {"landscape": (1920, 1080), "square": (1080, 1080), "vertical": (1080, 1920)}
DRAFT_SCALE = 0.5                # a Remotion lyric-video draft is half size; HyperFrames has no scale
LYRIC_STUDIOS = ("hyperframes", "remotion")   # HyperFrames first: it renders faster
COMPOSITION = "LyricVideo"
HF_FONTS: Path = DATA_DIR / "films" / "hyperframes-studio" / "assets"
HOLD_AFTER_LINE_S = 0.6
LINE_GAP_S = 0.6
SHEET_MAX_FRAMES = 16
_NOISE_WORDS = {"take", "suno", "lyrics", "lyric", "final", "mix", "song", "mp3", "the", "a"}
# Lyrics beside the song, same stem: "Song.mp3" + "Song.md".
# The hyphen form ("my-song-lyrics.md") is common in the shared songs folder.
SIDECAR_NAMES = ("{stem}.md", "{stem}.txt", "{stem} lyrics.md", "{stem} lyrics.txt",
                 "{stem}_lyrics.md", "{stem}_lyrics.txt", "{stem}-lyrics.md", "{stem}-lyrics.txt")
HAND_EDIT_GRACE_S = 60          # song.lines.json newer than timing.json by more than this = tuned by hand

# The two checks after timing. They exist because Suno can sing an extra chorus the sheet
# doesn't have, and the aligner then stretches sheet lines over it with cover 1.0.
# 1. A line that lasts far longer than its words need. Ordinary sung lines stay well under a
#    second a word, while a line stretched over an extra chorus runs several times slower, so
#    the limits below leave plenty of room for slow, held singing.
LONG_LINE_S_PER_WORD = 0.9      # never flag a line slower than this...
LONG_LINE_MEDIAN_MULTIPLE = 2.5  # ...or than this many times the song's own median pace
LONG_LINE_MIN_S = 4.0           # and never a line shorter than this (a held one- or two-word note)
FLAGGED_LINE_S_PER_WORD = 0.6   # a flagged line is shown this long a word, not frozen for its whole span
# 2. Singing with no sheet words under it, measured on the vocal stem (house python, numpy + wave).
VOICE_WINDOW_S = 0.05           # RMS window
VOICE_DB_BELOW_LOUD = 12.0      # voiced = within this many dB of the stem's loud level (95th percentile)
VOICE_GAP_CLOSE_S = 0.75        # a breath does not end a phrase
WORD_COVER_MAX_S = 2.0          # one aligned word covers at most this long (the aligner stretches words)
WORD_PAD_S = 0.3                # and this much either side of it
UNSHEETED_GAP_CLOSE_S = 1.5     # uncovered singing broken by less than this is one stretch
UNSHEETED_MIN_S = 6.0           # report stretches at least this long
UNSHEETED_MAX_COVER = 0.15      # ...in which the sheet's words cover no more than this fraction
UNSHEETED_MIN_VOICED = 0.6      # ...and there is voice at least this much of the time


class StudioRefused(ValueError):
    """Nothing was started or written. The message says why, plainly."""


# ── small shared pieces ────────────────────────────────────────────────────

def _stamp(identity: str) -> str:
    try:
        return film_door._stamp(identity)
    except film_door.FilmRefused as exc:
        raise StudioRefused(str(exc).replace("no film was started", "nothing was started")) from None


def _extra_roots() -> list[Path]:
    """Folders of your own the studio may also read, and write notes in: ANAM_STUDIO_ROOTS,
    separated the way PATH is (; on Windows, : elsewhere). Empty by default."""
    return [Path(p.strip()) for p in os.getenv("ANAM_STUDIO_ROOTS", "").split(os.pathsep) if p.strip()]


def _read_roots() -> list[Path]:
    home = Path.home()
    return [DATA_DIR, *_extra_roots(), MUSIC_HOME, PACK_SONGS,
            home / "Music", home / "Videos", home / "Pictures", VAULT_ROOT]


def _inside(path: Path, roots) -> bool:
    for root in roots:
        try:
            path.relative_to(Path(root).resolve())
            return True
        except (ValueError, OSError):
            continue
    return False


def _readable(path_text: str, what: str = "file") -> Path:
    raw = str(path_text or "").strip().strip('"')
    if not raw:
        raise StudioRefused(f"Name the {what}.")
    p = Path(raw)
    try:
        p = p.resolve()
    except OSError:
        raise StudioRefused(f"I can't read the path {raw}.") from None
    if not p.is_file():
        raise StudioRefused(f"There is no {what} at {p}.")
    if not _inside(p, _read_roots()):
        raise StudioRefused(f"{p} is outside the folders the studio reads (Anam's data, any folders in "
                            f"ANAM_STUDIO_ROOTS, your Music, Videos and Pictures folders, the Vault).")
    return p


def plain_word(value, default: str = "") -> str:
    """One studio option word as every check reads it: trimmed and lower case, so "Kinetic",
    " pills " and "FADE" are all taken. Every closed-word option goes through this one door."""
    word = str("" if value is None else value).strip().lower()
    return word or str(default or "").strip().lower()


def check_look(look) -> str:
    """lyric_video_start's and music_video_assemble's look, forgiving of case and spaces."""
    word = plain_word(look, "pills")
    if word not in LOOKS:
        raise StudioRefused(f"look should be one of {', '.join(LOOKS)}, not '{look}'.")
    return word


def _words(text: str) -> set[str]:
    names = {b.lower() for b in BONDED_PACK}
    found = re.findall(r"[a-z0-9]+", str(text or "").lower().replace("\u2019", ""))
    return {w for w in found if w not in _NOISE_WORDS and w not in names and not w.isdigit()}


def _run(cmd: list[str], timeout: int = 120, cwd: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, cwd=cwd, stdin=subprocess.DEVNULL)


def _ffprobe(path: Path) -> dict:
    proc = _run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)])
    if proc.returncode != 0:
        raise StudioRefused(f"ffprobe couldn't read {path.name}: {proc.stderr.strip()[-300:]}")
    return json.loads(proc.stdout or "{}")


def _seconds(path: Path) -> float:
    try:
        return round(float(_ffprobe(path).get("format", {}).get("duration") or 0), 3)
    except (TypeError, ValueError):
        return 0.0


def _unused(path: Path) -> Path:
    if path.exists():
        raise StudioRefused(f"{path.name} already exists, and the studio never overwrites. Give it a new name.")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _work_dir(maker: str) -> Path:
    folder = WORK / maker.lower()
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# ── song_find ──────────────────────────────────────────────────────────────

def song_key(audio: Path) -> str:
    """A cheap, stable id for one audio file: its size and first megabyte."""
    h = hashlib.sha256(str(audio.stat().st_size).encode())
    with open(audio, "rb") as fh:
        h.update(fh.read(1 << 20))
    return h.hexdigest()[:8]


def cache_dir(audio: Path, title: str = "") -> Path:
    return SONGS / f"{film_door._slug(title or audio.stem) or 'song'}-{song_key(audio)}"


def _song_files():
    for root, where in ((MUSIC_HOME, "music"), (PACK_SONGS, "pack songs")):
        if root.is_dir():
            for p in sorted(root.iterdir()):
                if p.is_file() and p.suffix.lower() in AUDIO_EXT:
                    yield p, where, p.stem
    public = film_door.STUDIO / "public"
    if public.is_dir():
        for p in sorted(public.glob("*/song.mp3")):
            if p.parent.name != "lyric":
                yield p, "film studio", p.parent.name.replace("_", " ")


def looks_like_lyric_sheet(text: str) -> bool:
    """Two or more [Section] lines on their own: a lyric sheet, not a shot map or a note."""
    return len(re.findall(r"(?m)^\s*\[[^\]\n]{2,40}\]\s*$", text or "")) >= 2


def _lyric_files() -> list[Path]:
    found: list[Path] = []
    if PACK_LYRICS_DIR and Path(PACK_LYRICS_DIR).is_dir():
        found += [p for p in Path(PACK_LYRICS_DIR).rglob("*.md") if p.is_file()]
    if PACK_SONGS.is_dir():
        found += [p for p in PACK_SONGS.iterdir()
                  if p.is_file() and "lyric" in p.name.lower() and p.suffix.lower() in (".md", ".txt")]
    return found


def _lyrics_for(title_words: set[str], lyric_files: list[Path]) -> list[Path]:
    if not title_words:
        return []
    hits = []
    for p in lyric_files:
        if not title_words <= _words(re.sub(r"canvas\d+", "", p.stem)):
            continue
        try:
            if looks_like_lyric_sheet(p.read_text(encoding="utf-8-sig", errors="replace")):
                hits.append(p)
        except OSError:
            continue
    return sorted(hits, key=lambda p: p.stat().st_mtime, reverse=True)


def lyrics_beside(audio: Path) -> Path | None:
    """Lyrics dropped next to the song with the same name (.md or .txt). Empty files don't count."""
    for pattern in SIDECAR_NAMES:
        p = audio.with_name(pattern.format(stem=audio.stem))
        try:
            if p.is_file() and p.read_text(encoding="utf-8-sig", errors="replace").strip():
                return p
        except OSError:
            continue
    return None


def _stems_for(audio: Path) -> dict:
    folder = audio.with_name(audio.stem + " Stems")
    if folder.is_dir():
        vocal = next((p for p in sorted(folder.iterdir())
                      if p.suffix.lower() in AUDIO_EXT and "lead vocal" in p.name.lower()), None)
        return {"folder": str(folder), "lead_vocal": str(vocal) if vocal else ""}
    zipped = audio.with_name(audio.stem + " Stems.zip")
    if zipped.is_file():
        return {"zip": str(zipped), "lead_vocal": ""}
    if _inside_song_folder(audio):
        # The copy in a song folder has no stems beside it; the Suno download in the Music
        # folder (same title) usually does. Never look further than Music and the shared songs.
        for home in (MUSIC_HOME, PACK_SONGS):
            if not home.is_dir():
                continue
            for p in sorted(home.iterdir()):
                if p.name.lower().endswith(" stems") and p.is_dir() and _norm_title(p.name[:-6]) == _norm_title(audio.stem):
                    vocal = next((v for v in sorted(p.iterdir())
                                  if v.suffix.lower() in AUDIO_EXT and "lead vocal" in v.name.lower()), None)
                    return {"folder": str(p), "lead_vocal": str(vocal) if vocal else ""}
            for p in sorted(home.glob("* Stems.zip")):
                if _norm_title(p.name[:-10]) == _norm_title(audio.stem):
                    return {"zip": str(p), "lead_vocal": ""}
    return {}


# ── song folders ───────────────────────────────────────────────────────────
# One folder per song, straight inside the Videos folder, named like the song with underscores
# ("My_Song", "Song_Title"): the song, its lyrics, references\ (pictures to draw from), key_frames\
# ("NN_M-SS_description.png": numbered and stamped with their time in the song) and clips.
# The studio reads these folders and never moves, renames or overwrites anything in them;
# song_folder(make=true) only ever creates a new, empty folder with an empty references\ inside.

# What counts as a song's folder is shared with media_tidy (where a swept video lands):
# services/song_names.py. The studio asks leniently there; change the convention in that one file.
SONG_FOLDERS: Path = Path(os.getenv("ANAM_SONG_FOLDERS") or PACK_VIDEOS_DIR)
NOT_SONG_FOLDERS = set(song_names.NOT_SONG_FOLDERS) | {song_names.norm_title(song_names.FINISHED_FOLDER_NAME)}
LYRICS_EXT = (".md", ".txt")
_KEY_FRAME = re.compile(r"^(\d+)_(\d+)-(\d{2})_(.+)$")

_norm_title = song_names.norm_title


def _inside_song_folder(path: Path) -> bool:
    try:
        rel = Path(path).resolve().relative_to(SONG_FOLDERS.resolve())
    except (ValueError, OSError):
        return False
    return len(rel.parts) >= 2 and _norm_title(rel.parts[0]) not in NOT_SONG_FOLDERS


def _folder_audio(folder: Path) -> list[Path]:
    """The song(s) in one song folder: audio straight inside it, then any audio deeper down
    (references\\song\\...) named for the folder."""
    try:
        top = [p for p in sorted(folder.iterdir()) if p.is_file() and p.suffix.lower() in AUDIO_EXT]
    except OSError:
        return []
    if top:
        return top
    want = _norm_title(folder.name)
    return [p for p in sorted(folder.rglob("*"))
            if p.is_file() and p.suffix.lower() in AUDIO_EXT and _norm_title(p.stem) == want]


def lyrics_in_folder(folder: Path | None, title: str = "") -> Path | None:
    """The words in the song's home folder: a .md/.txt named for the folder or the song, else
    lyrics.* or *lyrics*. Only files straight inside the folder (references\\ never holds lyrics);
    an empty file doesn't count; story_beats.md and the like are never lyrics."""
    if not folder or not Path(folder).is_dir():
        return None
    names = {_norm_title(folder.name), _norm_title(title)} - {""}
    ranked = []
    for p in sorted(Path(folder).iterdir()):
        if not p.is_file() or p.suffix.lower() not in LYRICS_EXT:
            continue
        stem = p.stem.lower()
        rank = 0 if _norm_title(p.stem) in names else 1 if stem == "lyrics" else 2 if "lyric" in stem else None
        if rank is None:
            continue
        try:
            text = p.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        # A beat map is often named for the song too (My_Song.md): it holds shots, never words
        # to time.
        if text.strip() and not _is_beat_map(text):
            ranked.append((rank, p))
    return min(ranked)[1] if ranked else None


def _is_beat_map(text: str) -> bool:
    try:
        from services import studio_beats      # lazily: it imports this module
    except ImportError:
        return False
    return studio_beats.looks_like_beat_map(text)


def key_frame_times(folder) -> list[dict]:
    """Key frames named 'NN_M-SS_description.png' -> [{path, seconds, label}], by time.
    `folder` is the song folder or its key_frames\\ folder. Files that don't match are left out.
    Feed them to music_video_assemble(shots=[{start: seconds, clip: path}])."""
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
    """Timed key frames -> shots music_video_assemble takes as they are: each runs from its time
    to the next frame's time (the last to the song's end, when its length is known). Two frames
    stamped with the same time can't both have it: the later-numbered one is kept and the other
    is listed in skipped, with why."""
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


def _song_folder_dirs() -> list[Path]:
    return song_names.subfolders(SONG_FOLDERS, skip_also=NOT_SONG_FOLDERS)


def _is_song_folder(folder: Path, known_titles: set[str]) -> bool:
    """Audio in it, OR named like a known song, OR a lyrics file named for it, OR its own references\\."""
    if _folder_audio(folder) or _norm_title(folder.name) in known_titles:
        return True
    if (folder / "references").is_dir():
        return True
    want = _norm_title(folder.name)
    try:
        return any(p.is_file() and p.suffix.lower() in LYRICS_EXT and _norm_title(p.stem) == want
                   for p in folder.iterdir())
    except OSError:
        return False


def song_folders() -> list[Path]:
    """The song folders in the Videos folder (Captures, Phone, finished videos... left out)."""
    known = {_norm_title(t) for _a, _w, t in _song_files()}
    return [d for d in _song_folder_dirs() if _is_song_folder(d, known)]


def home_folder(audio: Path | None, title: str = "") -> Path | None:
    """The song's home folder: the one it sits in, else the one named like it (exact, after
    normalising: 'Song' never claims 'My_Song')."""
    if audio is not None and _inside_song_folder(audio):
        return SONG_FOLDERS / Path(audio).resolve().relative_to(SONG_FOLDERS.resolve()).parts[0]
    titles = [title] + ([Path(audio).stem] if audio is not None else [])
    return song_names.folder_for(_song_folder_dirs(), titles)


def _images_under(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXT)


def folder_summary(folder: Path | None, title: str = "") -> dict:
    """Counts and a few paths, never every file."""
    if not folder:
        return {"folder": "", "lyrics_in_folder": "", "references": {"count": 0, "some": []},
                "key_frames": {"count": 0, "timed": False}, "clips": 0}
    folder = Path(folder)
    refs = _images_under(folder / "references")
    frames = _images_under(folder / "key_frames")
    timed = key_frame_times(folder)
    clips = sum(1 for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in VIDEO_EXT)
    lyr = lyrics_in_folder(folder, title)
    return {"folder": str(folder), "lyrics_in_folder": str(lyr) if lyr else "",
            "references": {"count": len(refs), "some": [str(p) for p in refs[:3]]},
            "key_frames": {"count": len(frames), "timed": bool(timed), "timed_count": len(timed)},
            "clips": clips}


_WHERE_FIRST = {"song folder": 0, "music": 1, "pack songs": 2, "film studio": 3}


def _songs() -> list[dict]:
    """Every song once: the same song in its song folder and in Music (same bytes, or the
    same title as a song folder) is one row, the folder copy first, the others in also_at."""
    folders = song_folders()
    by_name = {_norm_title(d.name): d for d in folders}
    entries = []
    for d in folders:
        for a in _folder_audio(d):
            entries.append((a, "song folder", a.stem))
    entries += list(_song_files())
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
        hit["_keys"].add(key)
        hit["also_at"].append({"audio": str(audio), "where": where, "same_file": key == hit["_first_key"]})
    for g in groups:
        g.pop("_keys")
        g.pop("_first_key")
    return groups


def song_find(query: str = "", limit: int = 10) -> dict:
    wanted = _words(query)
    lyric_files = _lyric_files()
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
        rows.append({
            "title": title, "audio": str(audio), "where": where,
            "modified": datetime.fromtimestamp(audio.stat().st_mtime).strftime("%Y-%m-%d"),
            "folder": home["folder"],
            "lyrics_in_folder": in_folder,
            "lyrics_beside": str(beside) if beside else "",
            "lyrics_files": list(dict.fromkeys(([in_folder] if in_folder else []) + ([str(beside)] if beside else [])
                                               + [str(p) for p in _lyrics_for(title_words, lyric_files)[:4]])),
            "references": home["references"], "key_frames": home["key_frames"], "clips": home["clips"],
            "stems": _stems_for(audio),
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
        out["next_step"] = ("No song matched. Call song_find() with no words to see the newest, "
                            "or pass a file path straight to song_prepare / lyric_video_start.")
    else:
        out["next_step"] = ("Hear one with music_hear(path). Make its video with "
                            "lyric_video_start(song=<audio>, title=...).")
    out["next_step"] += (" Lyrics are taken in this order: lyrics= passed in, then the owner's words in the song's "
                         "folder (lyrics_in_folder), then the owner's words beside the audio (lyrics_beside), then "
                         "the words it was last timed with, then the lyrics shelf; with none, ask the owner. "
                         "song_folder(song) says what a song's folder in the Videos folder has and is missing, "
                         "with the owner's timed key frames ready as shots.")
    return out


def _folder_name_for(title: str) -> str:
    """The folder naming style: the title's words joined by underscores ('My_Song_Title')."""
    name = "_".join(re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", str(title or "")).split()).strip("._ ")
    return name[:80]


def _nearest_titles(raw: str, n: int = 3) -> list[str]:
    """The two or three real song titles and song folders nearest to what was typed."""
    import difflib
    names: dict[str, str] = {}
    for g in _songs():
        names.setdefault(_norm_title(g["title"]), g["title"])
    for d in song_folders():
        names.setdefault(_norm_title(d.name), d.name.replace("_", " "))
    want = _norm_title(raw)
    close = difflib.get_close_matches(want, list(names), n=n, cutoff=0.45)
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
        from services import studio_beats      # lazily: it imports this module
        path = studio_beats.find_beat_map(folder)
        if path is None:
            return {}
        read = studio_beats.parse_beat_map(path.read_text(encoding="utf-8-sig", errors="replace"))
        return {"file": path.name, "beats": len(read["beats"])}
    except Exception:
        return {}


def find_home(song: str) -> tuple[Path | None, Path | None, str]:
    """(the song folder or None, the song's audio or None, its title) for a title, an audio
    path or a folder. Shared by song_folder and beat_map_read. Creates nothing."""
    raw = str(song or "").strip().strip('"')
    if not raw:
        raise StudioRefused("Name the song: a few words of its title, its path, or its folder.")
    folder = audio = None
    title = raw
    as_path = Path(raw)
    if as_path.is_dir() and _inside_song_folder(as_path / "x"):
        folder = home_folder(as_path / "x")
    if folder is None:
        folder = next((d for d in _song_folder_dirs() if _norm_title(d.name) == _norm_title(raw)), None)
    if folder is None:
        try:
            audio, title = _resolve_song(raw)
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
    """What a song's home folder in the Videos folder holds and what it is missing, in plain words.
    make=True with no folder yet creates <Videos>\\<Title_With_Underscores>\\ with an empty
    references\\ inside. Nothing else is ever created, moved, renamed or overwritten."""
    maker = _stamp(identity)
    raw = str(song or "").strip().strip('"')
    folder, audio, title = find_home(raw)
    if folder is None:
        name = _folder_name_for(title if audio is not None else raw)
        if not name:
            raise StudioRefused("That title has no letters a folder name can keep.")
        planned = SONG_FOLDERS / name
        if not make and audio is None:
            # A title that matched nothing must not be offered a folder as if it were a real
            # song. Say so plainly, offer the nearest real titles, and keep make=true for a NEW song.
            near = _nearest_titles(raw)
            return {"ok": True, "folder": "", "title": raw, "found": False, "did_you_mean": near,
                    "says": (f"No song or song folder matches '{raw}'."
                             + (f" Did you mean: {'; '.join(near)}?" if near else " song_find() lists what there is.")
                             + f" Only for a NEW song: song_folder(song='{raw}', make=true) starts {planned} "
                               f"with an empty references folder inside.")}
        if not make:
            return {"ok": True, "folder": "", "title": title, "would_make": str(planned),
                    "says": (f"'{title}' has no song folder in the Videos folder yet"
                             + (f" (the song itself is at {audio})" if audio else "")
                             + f". song_folder(song='{raw}', make=true) makes {planned} with an empty "
                               f"references folder inside.")}
        if not SONG_FOLDERS.is_dir():
            raise StudioRefused(f"The Videos folder isn't at {SONG_FOLDERS}, so nothing was made.")
        if planned.exists():
            raise StudioRefused(f"Something called {planned.name} is already in the Videos folder; nothing was made.")
        planned.mkdir()
        (planned / "references").mkdir()
        return {"ok": True, "made": True, "made_by": maker, "folder": str(planned), "title": title,
                "says": (f"Made {planned} with an empty references folder inside. Drop the song "
                         f"('{name}.mp3') and its lyrics ('{name}.md') straight into it, pictures to draw "
                         f"from into references, and key frames named NN_M-SS_what.png (their time in "
                         f"the song) into a key_frames folder."),
                "drop": {"song": str(planned / f"{name}.mp3"), "lyrics": str(planned / f"{name}.md"),
                         "references": str(planned / "references"), "key_frames": str(planned / "key_frames")}}
    s = folder_summary(folder, title)
    has, missing = [], []
    in_folder_audio = _folder_audio(folder)
    if in_folder_audio:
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
    (has if n else missing).append(f"{n} reference{'' if n == 1 else 's'}" if n else "references")
    frames = s["key_frames"]
    if frames["count"]:
        has.append(f"{frames['count']} key frames" + (f" ({frames['timed_count']} with their time in the name)"
                                                       if frames["timed"] else ""))
    if s["clips"]:
        has.append(f"{s['clips']} clip{'' if s['clips'] == 1 else 's'}")
    beat_map = _beat_map_line(folder)
    if beat_map:
        has.append(f"the beat map ({beat_map['file']}, {beat_map['beats']} beat{'' if beat_map['beats'] == 1 else 's'}"
                   f": beat_map_read reads it)")
    stems = _stems_for(audio) if audio is not None else {}
    prepared = audio is not None and (cache_dir(audio, title) / "song.lines.json").is_file()
    if audio is not None:
        (has if stems else missing).append("Suno stems" if stems else "Suno stems (optional: they make timing faster)")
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
    try:
        song_s = _seconds(audio) if audio is not None else None
    except Exception:
        song_s = None
    shots, skipped = key_frame_shots(key_frame_times(folder), song_s or None)
    out = {"ok": True, "folder": str(folder), "title": title, "audio": str(audio) if audio else "",
           "has": has, "missing": missing, "says": says,
           "lyrics_in_folder": s["lyrics_in_folder"], "lyrics_beside": str(beside) if beside else "",
           "references": s["references"], "key_frames": frames, "clips": s["clips"],
           "stems": stems, "prepared": prepared, "notes": notes[:8]}
    if beat_map:
        out["beat_map"] = beat_map
    if make:
        out["made"] = False
        out["says"] += " The folder already exists, so nothing was made."
    if shots:
        out["key_frame_shots"] = {"count": len(shots), "list" if all_shots else "first": shots if all_shots else shots[:3],
                                  "how": "music_video_assemble(shots=[{start, end, clip}]) takes these as they are: "
                                         "each runs until the next key frame's time"
                                         + ("." if all_shots else "; song_folder(song, shots=true) gives them all.")}
        if skipped:
            out["key_frame_shots"]["skipped"] = skipped
    return out


def _resolve_song(song: str) -> tuple[Path, str]:
    raw = str(song or "").strip().strip('"')
    if not raw:
        raise StudioRefused("Name the song: a file path, or a few words of its title.")
    if Path(raw).suffix.lower() in AUDIO_EXT or os.sep in raw or "/" in raw:
        p = _readable(raw, "song")
        if p.suffix.lower() not in AUDIO_EXT:
            raise StudioRefused(f"{p.name} isn't an audio file.")
        title = p.parent.name.replace("_", " ") if p.name == "song.mp3" else p.stem
        return p, title
    wanted = _words(raw)
    # One row per song (the folder copy first), so the same mp3 in Music and in its song
    # folder is not "two songs".
    hits = [(g["audio"], g["title"]) for g in _songs() if wanted and wanted <= _words(g["title"])]
    if not hits:
        raise StudioRefused(f"No song matches '{raw}'. song_find() lists what there is.")
    if len(hits) > 1:
        names = "; ".join(str(a) for a, _ in hits[:6])
        raise StudioRefused(f"'{raw}' matches {len(hits)} songs. Pass the path of the one you mean: {names}")
    return hits[0]


# ── song_prepare ───────────────────────────────────────────────────────────

def _gather_lyrics(audio: Path, title: str, lyrics: str, lyrics_path: str) -> tuple[str, str]:
    """Returns (the words, where they came from). Refuses, asking for them, if there are none."""
    if str(lyrics or "").strip():
        return str(lyrics).strip(), "passed in"
    if str(lyrics_path or "").strip():
        p = _readable(lyrics_path, "lyrics file")
        return p.read_text(encoding="utf-8-sig", errors="replace"), str(p)
    in_folder = lyrics_in_folder(home_folder(audio, title), title)
    if in_folder:
        return in_folder.read_text(encoding="utf-8-sig", errors="replace"), str(in_folder)
    beside = lyrics_beside(audio)
    if beside:
        return beside.read_text(encoding="utf-8-sig", errors="replace"), str(beside)
    kept = cache_dir(audio, title) / "lyrics.txt"
    if kept.is_file():
        return kept.read_text(encoding="utf-8"), str(kept)
    sheets = _lyrics_for(_words(title), _lyric_files())
    if len(sheets) == 1:
        return sheets[0].read_text(encoding="utf-8-sig", errors="replace"), str(sheets[0])
    if len(sheets) > 1:
        raise StudioRefused("I need the lyrics for this one, and the shelf has more than one sheet that "
                            "could be it. Pass lyrics_path= with the right one: "
                            + "; ".join(str(s) for s in sheets[:5]))
    raise StudioRefused(f"I need the lyrics for this one. '{title}' has no sheet beside it or on the lyrics shelf. "
                        f"Ask the owner for the words as sung (they can drop them in the song's folder in the "
                        f"Videos folder, or next to the song, as '{audio.stem}.md'), or pass them as lyrics= "
                        f"(with [Verse] / [Chorus] lines if you have them).")


_TAG_LINE = re.compile(r"\[[^\]\n]{1,60}\]")
_HEADING_LINE = re.compile(r"(#{1,6}\s.*|\*\*[^*]{1,80}\*\*:?.*|-{3,}|```.*)")
_AFTER_LYRICS = re.compile(r"[#*\s]*(style|styles|notes?|suno|prompt|genre|tags|production|about)\b", re.I)
_LYRICS_HEADING = re.compile(r"[#*\s]*lyrics\s*:?\s*\**\s*:?\s*", re.I)


def clean_sheet(sheet: str) -> str:
    """A lyric sheet as it is kept -> only [Section] lines and the lines that are sung.

    Shelf sheets come in several layouts (**Title** / **Lyrics** / **Style** blocks, '## Lyrics',
    or bare words). With section tags, the sung part runs from the first tag to the first
    heading after it (Style, Notes...). With none, headings and the shelf's own header go.
    """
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
    body = str(sheet or "").split("\n---\n", 1)[-1] if "**By:**" in str(sheet or "") else str(sheet or "")
    rows = [x.strip() for x in body.splitlines()]
    # A **Lyrics** / ## Lyrics heading: the words start under it (a **Title** above is not sung).
    under = next((i for i, l in enumerate(rows) if _HEADING_LINE.fullmatch(l) and _LYRICS_HEADING.fullmatch(l)), None)
    for l in rows[under + 1:] if under is not None else rows:
        if _AFTER_LYRICS.match(l) and _HEADING_LINE.fullmatch(l):
            break
        if l and not _HEADING_LINE.fullmatch(l):
            kept.append(l)
    return "\n".join(kept)


def _sung_text(sheet: str) -> str:
    """The words that are actually sung: a cleaned sheet without its [Section] lines."""
    return "\n".join(l for l in clean_sheet(sheet).splitlines() if not _TAG_LINE.fullmatch(l))


def prepare_plan(identity: str, song: str, *, lyrics: str = "", lyrics_path: str = "",
                 redo: bool = False) -> dict:
    """Check a prepare request and build its job record. Writes only the cache's lyrics.txt."""
    maker = _stamp(identity)
    audio, title = _resolve_song(song)
    cache = cache_dir(audio, title)
    words, came_from = _gather_lyrics(audio, title, lyrics, lyrics_path)
    if len(_sung_text(words).split()) < 4:
        raise StudioRefused("Those lyrics have fewer than four sung words; nothing to time.")
    state = _timing_state(cache, words, came_from)
    if state == "hand_tuned" and not redo:
        raise StudioRefused(_HAND_TUNED_REFUSAL.format(lines=cache / "song.lines.json"))
    job_id, stamp = film_door._new_job_id(maker)
    job = {
        "job_id": job_id, "kind": "song_prepare", "made_by": maker,
        "title": f"{title} (timing)", "song_title": title, "audio": str(audio),
        "cache": str(cache), "lyrics_from": came_from, "redo": bool(redo),
        "stems": _stems_for(audio), "status": "queued",
        "created_at": stamp.isoformat(timespec="seconds"), "limit_s": PREPARE_LIMIT_S,
    }
    if state == "same" and not redo:
        job["already_prepared"] = True
    elif state in ("changed", "hand_tuned"):
        job["retime_because"] = f"the lyrics from {came_from} differ from the ones it was timed with"
    job["_lyrics_text"] = words
    return job


_HAND_TUNED_REFUSAL = ("These lyrics differ from the ones this song was timed with, so it would be timed "
                       "again, but {lines} was tuned by hand after the timing and timing "
                       "again would replace it. Pass redo=true to song_prepare to replace it (the hand-tuned "
                       "file is kept once as song.lines.bak.json).")


def _sha_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _read_check(cache: Path) -> dict:
    try:
        return json.loads((cache / "song.check.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _hand_tuned(cache: Path) -> bool:
    """Was song.lines.json changed by hand after the machine wrote it? A line placed by ear
    (song_line_set's "placed_by": "ear") always means yes."""
    lines = cache / "song.lines.json"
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
    timing = cache / "timing.json"
    return timing.is_file() and lines.stat().st_mtime > timing.stat().st_mtime + HAND_EDIT_GRACE_S


def _timing_state(cache: Path, words: str, came_from: str) -> str:
    """new (never timed) | same (timed with these words) | changed | hand_tuned (changed, and a
    hand-tuned song.lines.json would be lost)."""
    if not (cache / "song.lines.json").is_file():
        return "new"
    kept = cache / "lyrics.txt"
    if came_from == str(kept) or not kept.is_file():
        return "same"
    if clean_sheet(words).strip() == kept.read_text(encoding="utf-8").strip():
        return "same"
    return "hand_tuned" if _hand_tuned(cache) else "changed"


def _keep_lyrics(job: dict) -> None:
    cache = Path(job["cache"])
    cache.mkdir(parents=True, exist_ok=True)
    raw = job.pop("_lyrics_text")
    (cache / "lyrics_source.txt").write_text(raw, encoding="utf-8")
    (cache / "lyrics.txt").write_text(clean_sheet(raw), encoding="utf-8")


def _spawn_runner(job_id: str, log: Path) -> int:
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    with open(log, "ab") as fh:
        proc = subprocess.Popen([sys.executable, "-m", "services.studio_hands", job_id],
                                cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=fh,
                                stderr=subprocess.STDOUT, creationflags=flags, close_fds=True)
    return proc.pid


def _need_media() -> None:
    if not MEDIA_PY.is_file():
        raise StudioRefused(f"The media venv isn't at {MEDIA_PY}, so songs can't be timed here.")
    if not LYRIC_LINES_PY.is_file():
        raise StudioRefused(f"lyric_lines.py isn't at {LYRIC_LINES_PY}.")


def prepare_start(identity: str, song: str, *, _spawn=None, **kwargs) -> dict:
    job = prepare_plan(identity, song, **kwargs)
    if job.get("already_prepared"):
        job.pop("_lyrics_text", None)
        cache = Path(job["cache"])
        _ensure_checked(cache)
        return _prepared_summary(cache, note="Already timed with these lyrics. Pass redo=true to time it again.")
    _need_media()
    _keep_lyrics(job)
    return film_door._hand_off(job, _spawn or _spawn_runner)


def _prepared_summary(cache: Path, note: str = "") -> dict:
    lines = json.loads((cache / "song.lines.json").read_text(encoding="utf-8"))
    weak = [l["text"] for l, flag in zip(lines, line_flags(lines)) if flag]
    check = _read_check(cache)
    out = {"ok": True, "status": "done", "cache": str(cache), "lines_file": str(cache / "song.lines.json"),
           "lrc": str(cache / "song.lrc"), "lines": len(lines),
           "timed": sum(1 for l in lines if "start" in l), "weak_lines": weak[:20],
           "unsheeted": check.get("unsheeted", []),
           "next_step": note or "lyric_video_start(song=..., title=...) reads this cache. "
                                "To move a line by ear: song_lines(song) numbers them, then "
                                "song_line_set(song, line, start, end) places one."}
    placed = sum(1 for l in lines if by_ear(l))
    if placed:
        out["placed_by_ear"] = placed
    if (cache / "song.check.json").is_file():
        out["check_file"] = str(cache / "song.check.json")
    said = (_unsheeted_sentence(out["unsheeted"], tuned_notes(cache, out["unsheeted"]))
            or _check_failed_sentence(check))
    if said:
        out["ask"] = said
    return out


# ── the checks after timing: lines that run too long, singing not on the sheet ─

_LINE_WORD = re.compile(r"[a-z0-9]+(?:['-][a-z0-9]+)*")


def _word_count(text: str) -> int:
    """Words the way lyric_lines.py counts them ("A.I." is two)."""
    return len(_LINE_WORD.findall(str(text or "").lower().replace("’", "'")))


def _long_lines(lines: list[dict]) -> list[dict]:
    """Timed lines lasting far longer than their words need: the aligner stretched them over
    singing the sheet doesn't have. Returns the line dicts themselves."""
    paces = [(l["end"] - l["start"]) / n for l in lines
             if "start" in l and "end" in l and (n := _word_count(l["text"]))]
    if not paces:
        return []
    per_word = max(LONG_LINE_S_PER_WORD, LONG_LINE_MEDIAN_MULTIPLE * statistics.median(paces))
    out = []
    for l in lines:
        n = _word_count(l.get("text"))
        if "start" not in l or "end" not in l or not n or by_ear(l):
            # A line a person placed by ear is held as long as it is sung: never "the take may
            # have more words than the sheet" (a held word can last several seconds).
            continue
        took = float(l["end"]) - float(l["start"])
        if took > LONG_LINE_MIN_S and took > n * per_word:
            out.append(l)
    return out


def _long_line_note(line: dict) -> str:
    took = float(line["end"]) - float(line["start"])
    n = _word_count(line["text"])
    return (f"runs {took:.1f} s for {n} word{'' if n == 1 else 's'}: "
            f"the take may have more words than the sheet here")


def _clock_mmss(t: float) -> str:
    t = int(round(t))
    return f"{t // 60}:{t % 60:02d}"


def _unsheeted_sentence(ranges: list[dict], notes: list[str] | None = None) -> str:
    if not ranges:
        return ""
    spans = [f"{_clock_mmss(r['from'])} to {_clock_mmss(r['to'])}" for r in ranges]
    spans = spans[0] if len(spans) == 1 else ", ".join(spans[:-1]) + " and " + spans[-1]
    seconds = sum(float(r.get("seconds") or (float(r["to"]) - float(r["from"]))) for r in ranges)
    said = (f"There is singing from {spans} that has no words on the sheet. Ask the owner for the lyrics "
            f"as sung (with the repeats), then song_prepare again. To help the owner paste the repeats faster, "
            f"song_hear_gaps(song=...) can show them what the ear heard there, as a hint and never as lyrics "
            f"(about {_hear_cents(seconds):.1f} cents of the owner's OpenRouter balance; it spends nothing until "
            f"spend_ok=true).")
    if notes:
        # The report still stands; a note already written about this stretch is shown with it, so
        # nobody is asked again for words already said not to be there (humming, for example).
        said += " The song's song.tuned.md already has a note about this: " + " ".join(f'"{n}"' for n in notes)
    return said


# ── lines placed by ear (song_line_set) and the notes kept beside them ─────
# Times can be given by ear ("'Morning' is held till 2:51, the next line comes in at 2:52").
# song_line_set writes them into song.lines.json with "placed_by": "ear", so every check
# can tell a person's placement from the aligner's. Each such line also keeps the aligner's first
# values once, in "aligner": {start, end}, so the one .bak can stay the newest step back without
# the machine's original times ever being lost.
TUNED_NOTE = "song.tuned.md"
LINES_BAK = "song.lines.json.bak"
LINE_SET_TAG = "(song_line_set)"          # the dated lines song_line_set appends to song.tuned.md
_NOTE_TIME = re.compile(r"(?<![\d:.])(\d{1,2}):([0-5]\d)(?:\.\d+)?(?![\d:])")
NOTE_NEAR_S = 5.0


def by_ear(line) -> bool:
    return isinstance(line, dict) and str(line.get("placed_by") or "").lower() == "ear"


def line_flags(lines: list[dict]) -> list[str]:
    """One plain flag per line ("" for none), as the checks see it today. A line placed by ear
    carries no flag: the aligner's notes on it were about the aligner's times."""
    long_ones = {id(l) for l in _long_lines(lines)}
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
    import numpy as np
    out = mask.copy()
    idx = np.flatnonzero(mask)
    if len(idx) < 2:
        return out
    for a, b in zip(idx[:-1], idx[1:]):
        if 1 < b - a <= longest + 1:
            out[a + 1:b] = True
    return out


def _runs(mask) -> list[tuple[int, int]]:
    """[start, stop) index pairs of every True run."""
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


def find_unsheeted(vocal: Path, word_timings: list[dict], cache: Path | None = None,
                   placed: list[tuple[float, float]] | None = None) -> list[dict]:
    """Stretches where the vocal stem has voice but no aligned sheet word is under it.

    Uses word start/end, never line spans, and lets one word cover at most WORD_COVER_MAX_S:
    a word the aligner stretched over a whole extra chorus must not hide that chorus.
    `placed`: (start, end) of lines a PERSON placed by ear. Those spans count as covered whole:
    the aligner's word times there are the wrong ones.
    A wav the stdlib can't read (float, mp3...) is turned into vocal_16k.wav by ffmpeg first.
    """
    import wave
    import numpy as np
    try:
        db = _voice_levels(vocal)
    except (wave.Error, EOFError):
        if cache is None:
            raise
        db = _voice_levels(_make_vocal_wav(vocal, cache))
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
    bare =_close_gaps(voiced & ~covered, int(UNSHEETED_GAP_CLOSE_S / VOICE_WINDOW_S))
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
    for p in (timing.get("vocal"), cache / "vocal_16k.wav"):
        if p and Path(p).is_file():
            return Path(p)
    raise FileNotFoundError("there is no vocal audio in the cache (timing.json names none)")


def check_song(cache: Path, *, fresh: bool = False) -> dict:
    """Both checks, written to <cache>/song.check.json. Over-long lines also get a `check` note in
    song.lines.json, unless that file was tuned by hand (then it is left exactly as it is).
    fresh=True: the lines were just written by the timing job, so they are the machine's own.
    Best-effort: a failed voice check is recorded as `error`, never raised."""
    lines_file = cache / "song.lines.json"
    lines = json.loads(lines_file.read_text(encoding="utf-8"))
    before = _read_check(cache)
    hand = False if fresh else _hand_tuned(cache)
    flagged = []
    for l in _long_lines(lines):
        note = _long_line_note(l)
        flagged.append({"text": l["text"], "start": l["start"], "end": l["end"], "check": note})
        if "the take may have more words" not in str(l.get("check", "")):
            l["check"] = f"{l['check']}; {note}" if l.get("check") else note
    report = {
        "checked_at": film_door._now().isoformat(timespec="seconds"),
        "long_lines": flagged, "unsheeted": [],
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
        report["unsheeted"] = find_unsheeted(vocal, timing.get("word_timings", []), cache,
                                             placed=_ear_spans(lines))
    except Exception as exc:  # best-effort: the timing stands without this check
        report["error"] = f"{type(exc).__name__}: {exc}"
    ear = [i + 1 for i, l in enumerate(lines) if by_ear(l)]
    if ear:
        report["placed_by_ear"] = ear       # line numbers (from 1), never flagged, counted as covered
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


def _ensure_checked(cache: Path) -> None:
    """A cache timed before the checks existed gets them once. Never raises."""
    if (cache / "song.check.json").is_file() or not (cache / "song.lines.json").is_file():
        return
    try:
        check_song(cache)
    except Exception:
        pass


# ── song_lines / song_line_set: read the timed lines, place one by ear ─────
# Why: times given by ear would otherwise mean hand-editing JSON.
# Only times ever change here; the words of a line are never touched.
# One backup (house rule: one .bak, the newest): song.lines.json.bak is the file as it was before
# the latest edit. The aligner's own values are kept ON each ear-placed line ("aligner"), carried
# over from the old .bak before it is replaced, so the second edit never loses the machine's times.

AROUND_S = 10.0                       # song_lines(around="3:00") shows lines within this of 3:00
_CLOCK_TEXT = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{1,2}(?:\.\d+)?)|(\d+(?:\.\d+)?)")


def parse_clock(value, what: str = "time") -> float | None:
    """'2:47', '2:47.5', '02:47', '1:02:03' or seconds ('167', 167.5) -> seconds. Blank -> None."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise StudioRefused(f"{what} should be a time like 2:47 or 2:47.5, or seconds.")
    if isinstance(value, (int, float)):
        seconds = float(value)
    else:
        raw = " ".join(str(value).replace(" ", " ").split()).strip().rstrip("s").strip()
        m = _CLOCK_TEXT.fullmatch(raw)
        if not m:
            raise StudioRefused(f"{what} should be a time like 2:47 or 2:47.5, or seconds, not '{value}'.")
        if m.group(4) is not None:
            seconds = float(m.group(4))
        else:
            if float(m.group(3)) >= 60:
                raise StudioRefused(f"{what} '{value}' has {m.group(3)} seconds; a minute has 60.")
            seconds = int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    if seconds < 0:
        raise StudioRefused(f"{what} can't be before the song starts.")
    return round(seconds, 3)


def clock_tenths(t) -> str:
    """167.04 -> '2:47.0' (to a tenth: how times are given by ear)."""
    t = max(0.0, round(float(t), 1))
    return f"{int(t // 60)}:{t % 60:04.1f}"


def _timed_song(song: str) -> tuple[Path, str, Path, list[dict]]:
    audio, title = _resolve_song(song)
    cache = cache_dir(audio, title)
    lines_file = cache / "song.lines.json"
    if not lines_file.is_file():
        raise StudioRefused(f"'{title}' isn't timed yet, so it has no lines to place. song_prepare(song) times it.")
    try:
        lines = json.loads(lines_file.read_text(encoding="utf-8"))
    except ValueError:
        raise StudioRefused(f"{lines_file} isn't readable JSON, so nothing was changed.") from None
    if not isinstance(lines, list) or not all(isinstance(l, dict) for l in lines):
        raise StudioRefused(f"{lines_file} isn't a list of lines, so nothing was changed.")
    return audio, title, cache, lines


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
    """`line`: the number song_lines gives (from 1) or a fragment of its words. Never guesses."""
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
    audio, title, cache, lines = _timed_song(song)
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
           "next_step": "song_line_set(song, line=<number or a few words>, start='2:47', end='2:52.5') "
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
    """song.lrc from song.lines.json, in lyric_lines.py's own format."""
    out = Path(cache) / "song.lrc"
    with open(out, "w", encoding="utf-8", newline="\n") as fh:
        for r in lines:
            if "start" in r:
                t = float(r["start"])
                fh.write(f"[{int(t // 60):02d}:{t % 60:05.2f}]{r['text']}\n")
    return out


def song_line_set(identity: str, song: str, line, start="", end="", note: str = "", *, _check=None) -> dict:
    """Place one line by ear: new start and/or end, marked "placed_by": "ear". Times only."""
    maker = _stamp(identity)
    audio, title, cache, lines = _timed_song(song)
    i = _pick_line(lines, line)
    old = dict(lines[i])
    new_start = parse_clock(start, "start")
    new_end = parse_clock(end, "end")
    if new_start is None and new_end is None:
        raise StudioRefused("Give start= or end= (or both), like start='2:47' end='2:52.5'. Nothing was changed.")
    if "start" not in old and (new_start is None or new_end is None):
        raise StudioRefused(f"Line {i + 1} has no time yet, so give both start and end. Nothing was changed.")
    s = new_start if new_start is not None else float(old["start"])
    e = new_end if new_end is not None else float(old.get("end", old["start"]))
    if e <= s:
        raise StudioRefused(f"Line {i + 1} would end at {clock_tenths(e)}, which is not after its start "
                            f"({clock_tenths(s)}). Nothing was changed.")
    total = _seconds(audio)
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
    new["start"], new["end"] = round(s, 3), round(e, 3)
    new["placed_by"] = "ear"
    new.pop("check", None)            # the aligner's note on its own times no longer applies
    _carry_aligner(lines, old_bak if isinstance(old_bak, list) else [])
    # One backup, the newest step back. The aligner's values live on the lines.
    for stray in cache.glob(LINES_BAK + "-*"):
        stray.unlink(missing_ok=True)
    shutil.copy2(lines_file, bak)
    ending = "\n" if lines_file.read_text(encoding="utf-8").endswith("\n") else ""
    lines_file.write_text(json.dumps(lines, ensure_ascii=False, indent=1) + ending, encoding="utf-8")
    write_lrc(cache, lines)
    was = (f"{clock_tenths(old['start'])}-{clock_tenths(old.get('end', old['start']))}"
           if "start" in old else "not timed")
    now = f"{clock_tenths(s)}-{clock_tenths(e)}"
    said_note = " ".join(str(note or "").split())
    tuned = cache / TUNED_NOTE
    head = "" if tuned.is_file() else "# Hand-tuned lines\n\n"
    prior = tuned.read_text(encoding="utf-8") if tuned.is_file() else ""
    joiner = "" if not prior or prior.endswith("\n") else "\n"
    with open(tuned, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(head + joiner + f"- {datetime.now().strftime('%Y-%m-%d %H:%M')}, {maker} {LINE_SET_TAG}: "
                 f"line {i + 1} \"{new.get('text', '')}\" was {was}, now {now}, placed by ear."
                 + (f" Note: {said_note}" if said_note else "") + "\n")
    try:
        report = (_check or check_song)(cache)
        lines_now = json.loads(lines_file.read_text(encoding="utf-8"))
        flags = line_flags(lines_now)
        check = {"unsheeted": report.get("unsheeted", []),
                 "long_lines": [l["text"] for l in report.get("long_lines", [])],
                 "this_line": flags[i] or "no flag: placed by ear"}
        said = _unsheeted_sentence(report.get("unsheeted", []), tuned_notes(cache, report.get("unsheeted", [])))
        if report.get("error"):
            said = (said + " " if said else "") + _check_failed_sentence(report)
        check["says"] = said or "The check finds no singing without words on the sheet."
    except Exception as exc:  # the placement stands even if the check can't run
        check = {"error": f"{type(exc).__name__}: {exc}"}
    return {"ok": True, "song": title, "line": i + 1, "placed_by": maker,
            "before": _line_row(i, old, ""), "after": _line_row(i, new, ""),
            "backup": str(bak), "tuned_note": str(tuned), "lrc": str(cache / "song.lrc"), "check": check,
            "says": f"Line {i + 1} \"{new.get('text', '')}\" was {was}, now {now}, placed by ear."}


# ── the ear as a witness, never an author ──────────────────────────────────
# When check_song finds `unsheeted` singing, the companion asks the owner for the words as sung. One
# help is allowed: show the owner what the house's ear (the audio server's music_hear) heard in
# those stretches, so the repeats can be pasted faster. Those words are never used as lyrics: they go
# to <cache>/song.heard.md and song.heard.json only, which nothing that reads lyrics ever opens.
# music_hear has no start/end, so each stretch is cut out of the VOCAL stem with ffmpeg into the
# maker's work folder and that clip is heard (the ear caches per file, so a repeat is free).
# Cost (ear.py): about 3 cents a minute of sound on the OpenRouter balance.

HEAR_CENTS_PER_MIN = 3.0
HEAR_MAX_S = 180.0              # at most this much sound heard in one call
HEAR_MAX_RANGES = 6
HEAR_PAD_S = 0.4                # a little either side, so the first and last word are whole
HEAR_TIMEOUT_S = 300
HEARD_LABEL = ("A hint for the owner, not lyrics. The ear mishears sung words. Paste the real words into "
               "the song's lyrics file and time it again.")


def _hear_cents(seconds: float) -> float:
    return round(max(0.0, float(seconds)) / 60.0 * HEAR_CENTS_PER_MIN, 2)


def _unsheeted_for(cache: Path) -> list[dict]:
    """The unsheeted stretches: from song.check.json, or measured now without writing anything
    (a cache timed before the checks existed)."""
    check = _read_check(cache)
    if "unsheeted" in check and not check.get("error"):
        return list(check["unsheeted"])
    try:
        timing = json.loads((cache / "timing.json").read_text(encoding="utf-8"))
        try:
            placed = _ear_spans(json.loads((cache / "song.lines.json").read_text(encoding="utf-8")))
        except (OSError, ValueError):
            placed = []
        return find_unsheeted(_vocal_for_check(cache, timing), timing.get("word_timings", []), cache,
                              placed=placed)
    except Exception as exc:
        raise StudioRefused(f"I couldn't find the singing that isn't on the sheet: {exc}") from None


def _pick_numbers(which: str, count: int) -> list[int]:
    if not str(which or "").strip():
        return list(range(1, count + 1))
    picked = []
    for part in re.split(r"[,\s]+", str(which).strip()):
        if not part:
            continue
        if not part.isdigit() or not 1 <= int(part) <= count:
            raise StudioRefused(f"which= takes the stretch numbers 1 to {count} (e.g. '1' or '1,3'), not '{part}'.")
        if int(part) not in picked:
            picked.append(int(part))
    return picked


def hear_gaps_plan(identity: str, song: str, which: str = "") -> dict:
    """What would be heard, how long and what it would cost. Spends and writes nothing."""
    maker = _stamp(identity)
    audio, title = _resolve_song(song)
    cache = cache_dir(audio, title)
    if not (cache / "timing.json").is_file():
        raise StudioRefused(f"'{title}' isn't timed yet, so there are no stretches to hear. song_prepare first.")
    ranges = [{"n": i, "from": float(r["from"]), "to": float(r["to"]),
               "seconds": round(float(r["to"]) - float(r["from"]), 1),
               "clock": f"{_clock_mmss(float(r['from']))} to {_clock_mmss(float(r['to']))}"}
              for i, r in enumerate(_unsheeted_for(cache), 1)]
    chosen, left_out, total = [], [], 0.0
    for n in _pick_numbers(which, len(ranges)):
        r = ranges[n - 1]
        if len(chosen) >= HEAR_MAX_RANGES:
            left_out.append({**r, "why": f"at most {HEAR_MAX_RANGES} stretches in one call"})
        elif total + r["seconds"] > HEAR_MAX_S:
            left_out.append({**r, "why": f"at most {HEAR_MAX_S / 60:.0f} minutes of sound in one call"})
        else:
            chosen.append(r)
            total += r["seconds"]
    return {"ok": True, "maker": maker, "title": title, "audio": str(audio), "cache": str(cache),
            "unsheeted": ranges, "would_hear": chosen, "left_out": left_out,
            "seconds": round(total, 1), "cost_cents": _hear_cents(total + 2 * HEAR_PAD_S * len(chosen))}


def _cut_gap(cache: Path, maker: str, r: dict) -> Path:
    """The stretch, cut from the vocal stem (the voice alone is easier to hear) into the maker's
    work folder. An existing cut of the same stretch is reused, never overwritten."""
    timing = json.loads((cache / "timing.json").read_text(encoding="utf-8"))
    vocal = _vocal_for_check(cache, timing)
    folder = _work_dir(maker) / "heard"
    folder.mkdir(parents=True, exist_ok=True)
    clip = folder / f"{cache.name}_{r['from']:.1f}-{r['to']:.1f}.mp3"
    if clip.is_file() and clip.stat().st_size > 0:
        return clip
    start = max(0.0, r["from"] - HEAR_PAD_S)
    proc = _run(["ffmpeg", "-v", "error", "-n", "-ss", f"{start:.3f}", "-t", f"{r['to'] - start + HEAR_PAD_S:.3f}",
                 "-i", str(vocal), "-ac", "1", "-ar", "44100", "-b:a", "160k", str(clip)], timeout=120)
    if proc.returncode != 0 or not clip.is_file():
        raise StudioRefused(f"ffmpeg couldn't cut {r['clock']} out of the vocal: {proc.stderr.strip()[-300:]}")
    return clip


def _ear_words(text: str) -> str:
    """The ear's own words from music_hear's reply: its sections, without the header and the
    closing note about what the ear is."""
    out, inside = [], False
    for line in str(text or "").splitlines():
        if line.startswith("── "):
            inside = True
            continue
        if line.startswith("[What this is"):
            break
        if inside:
            out.append(line)
    said = "\n".join(out).strip()
    return said or str(text or "").strip()[:2000]


async def _ear_hear(maker: str, clip: Path) -> str:
    """music_hear through the house gateway (never by importing the audio server)."""
    reply = await _gateway_invoke(maker.lower(), "music_hear", {"path": str(clip)}, timeout=HEAR_TIMEOUT_S)
    text = _reply_text(reply)
    if reply.get("isError") or text.startswith("Error"):
        raise RuntimeError(text[:300] or "the ear gave no answer")
    return _ear_words(text)


def _write_heard(cache: Path, title: str, maker: str, heard: list[dict]) -> Path:
    """song.heard.json (kept per stretch) and song.heard.md (plain, headed as a hint)."""
    kept_file = cache / "song.heard.json"
    try:
        kept = json.loads(kept_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        kept = {}
    for h in heard:
        if h.get("ear_heard"):
            kept[f"{h['from']:.1f}-{h['to']:.1f}"] = {k: h[k] for k in ("from", "to", "clock", "ear_heard", "heard_at", "heard_by")}
    kept_file.write_text(json.dumps(kept, ensure_ascii=False, indent=1), encoding="utf-8")
    md = [f"# What the ear heard in \"{title}\": a hint for the owner, NOT lyrics", "",
          f"> {HEARD_LABEL}", "",
          "These are the stretches where the vocal has singing but the lyric sheet has no words. "
          "Nothing in the studio reads this file as lyrics.", ""]
    for k in sorted(kept, key=lambda k: kept[k]["from"]):
        h = kept[k]
        md += [f"## {h['clock']} ({h['from']:.1f} to {h['to']:.1f} s)", "",
               f"*Heard {h['heard_at']} for {h['heard_by']}. {HEARD_LABEL}*", "", h["ear_heard"], ""]
    out = cache / "song.heard.md"
    out.write_text("\n".join(md), encoding="utf-8")
    return out


async def song_hear_gaps(identity: str, song: str, spend_ok: bool = False, which: str = "", *, _hear=None) -> dict:
    """The unsheeted stretches with their lengths and what hearing them would cost; with
    spend_ok=True the ear hears each one and its words come back as a HINT for the owner."""
    import asyncio
    plan = await asyncio.to_thread(hear_gaps_plan, identity, song, which)
    if not plan["unsheeted"]:
        plan["says"] = "No singing without words on the sheet was found, so there is nothing to hear."
        return plan
    if not spend_ok:
        plan["spent"] = False
        plan["says"] = (f"{len(plan['would_hear'])} stretch(es), {plan['seconds']:.0f} s of singing, would cost about "
                        f"{plan['cost_cents']:.1f} cents of the owner's OpenRouter balance. Nothing was spent. Call again "
                        f"with spend_ok=true to hear them" + (" (which='1,3' picks stretches)." if len(plan["unsheeted"]) > 1 else "."))
        return plan
    cache, maker = Path(plan["cache"]), plan["maker"]
    heard = []
    for r in plan["would_hear"]:
        row = {**r, "label": HEARD_LABEL}
        try:
            clip = await asyncio.to_thread(_cut_gap, cache, maker, r)
            started = time.monotonic()
            words = await (_hear or _ear_hear)(maker, clip)
            row.update(ear_heard=f"(A hint for the owner, not lyrics.) {words}", clip=str(clip),
                       took_s=round(time.monotonic() - started, 1),
                       heard_at=film_door._now().isoformat(timespec="seconds"), heard_by=maker)
        except Exception as exc:
            row["error"] = str(exc)[:300]
        heard.append(row)
    if any(h.get("ear_heard") for h in heard):
        plan["heard_file"] = str(await asyncio.to_thread(_write_heard, cache, plan["title"], maker, heard))
    plan.update(spent=True, heard=heard, label=HEARD_LABEL)
    plan["says"] = (f"{HEARD_LABEL} Show the owner the stretches and these words (they are also in "
                    f"{plan.get('heard_file', 'no file: nothing was heard')}); when they send the real words, "
                    f"put them in the song's lyrics file and song_prepare again."
                    + (f" Left out: {', '.join(r['clock'] for r in plan['left_out'])}." if plan["left_out"] else ""))
    return plan


# ── the heavy-job lock: one stem/alignment job at a time ───────────────────

def _pid_alive(pid: int) -> bool:
    try:
        import psutil
        return psutil.pid_exists(int(pid))
    except Exception:
        return True


def _take_heavy_lock(job_id: str, deadline: float, _sleep=time.sleep) -> Path:
    lock = film_door.JOBS / HEAVY_LOCK_NAME
    lock.parent.mkdir(parents=True, exist_ok=True)
    while True:
        try:
            with open(lock, "x", encoding="ascii") as fh:
                fh.write(f"{os.getpid()} {job_id}")
            return lock
        except FileExistsError:
            try:
                holder = int(lock.read_text(encoding="ascii").split()[0])
            except (OSError, ValueError, IndexError):
                holder = 0
            if not holder or not _pid_alive(holder):
                lock.unlink(missing_ok=True)
                continue
            if time.monotonic() > deadline:
                raise RuntimeError("another heavy studio job held the house for too long")
            _sleep(15)


def _make_vocal_wav(stem: Path, cache: Path) -> Path:
    out = cache / "vocal_16k.wav"
    if not out.is_file():
        proc = _run(["ffmpeg", "-v", "error", "-y", "-i", str(stem), "-ac", "1", "-ar", "16000", str(out)],
                    timeout=600)
        if proc.returncode != 0 or not out.is_file():
            raise RuntimeError(f"ffmpeg couldn't read the vocal stem: {proc.stderr.strip()[-300:]}")
    return out


def _lines_from_timing(cache: Path) -> str:
    spec = importlib.util.spec_from_file_location("lyric_lines", LYRIC_LINES_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        module.main(str(cache / "lyrics.txt"), str(cache / "timing.json"), str(cache / "song"))
    return said.getvalue()


def _prepare(job: dict, *, _call=None) -> dict:
    """Stems (or Suno's own), beats, word times, then lines. Returns what the job should record."""
    cache = Path(job["cache"])
    log = Path(job["log"])
    deadline = time.monotonic() + int(job.get("limit_s") or PREPARE_LIMIT_S)
    cmd = [str(MEDIA_PY), "-X", "utf8", str(WORKER_PY), job["audio"],
           "--lyrics", str(cache / "lyrics_sung.txt"), "--out-dir", str(cache)]
    _clear_old_timing(cache)
    (cache / "lyrics_sung.txt").write_text(
        _sung_text((cache / "lyrics.txt").read_text(encoding="utf-8")), encoding="utf-8")
    lead = (job.get("stems") or {}).get("lead_vocal")
    if lead and Path(lead).is_file():
        cmd += ["--vocal", str(_make_vocal_wav(Path(lead), cache))]
    lock = _take_heavy_lock(job["job_id"], time.monotonic() + HEAVY_WAIT_S)
    try:
        code = (_call or film_door._run_logged)(cmd, log, deadline)
    finally:
        lock.unlink(missing_ok=True)
    if code != 0 or not (cache / "timing.json").is_file():
        return {"error": "the time limit stopped it" if code == -9 else f"the timing worker exited {code}"}
    report = _lines_from_timing(cache)
    with open(log, "ab") as fh:
        fh.write(("\n[studio_hands] lines\n" + report).encode("utf-8", "replace"))
    try:
        check = check_song(cache, fresh=True)
        said = (f"{len(check['long_lines'])} over-long lines, unsheeted {check['unsheeted']}"
                + (f", check error: {check['error']}" if check.get("error") else ""))
    except Exception as exc:  # best-effort: the timing stands without the checks
        said = f"the checks could not run: {exc}"
        (cache / "song.check.json").write_text(json.dumps({"error": str(exc), "unsheeted": []}), encoding="utf-8")
    with open(log, "ab") as fh:
        fh.write(("\n[studio_hands] checks: " + said + "\n").encode("utf-8", "replace"))
    summary = _prepared_summary(cache)
    timing = json.loads((cache / "timing.json").read_text(encoding="utf-8"))
    out = {"lines": summary["lines"], "timed": summary["timed"], "weak_lines": summary["weak_lines"],
           "unsheeted": summary["unsheeted"], "lines_file": summary["lines_file"], "lrc": summary["lrc"],
           "took": timing.get("took", {}), "vocal_from": timing.get("vocal_from", "")}
    if summary.get("ask"):
        out["ask"] = summary["ask"]
    return out


def _clear_old_timing(cache: Path) -> None:
    """New words mean a new timing: the old files go (stems stay, so separation isn't repeated).
    The old song.lines.json is kept once as song.lines.bak.json, in case it was tuned by hand."""
    lines = cache / "song.lines.json"
    if lines.is_file():
        lines.replace(cache / "song.lines.bak.json")
    for name in ("timing.json", "song.lrc", "song.check.json", ENVELOPE_NAME):
        (cache / name).unlink(missing_ok=True)


# ── lyric_video ────────────────────────────────────────────────────────────

def lines_for_props(lines: list[dict], total: float) -> list[dict]:
    """Every line gets a start and an end. Untimed lines are spaced between their neighbours."""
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
    # A line stretched over singing the sheet doesn't have keeps its start but is shown only as
    # long as its words take, so it doesn't sit frozen over the extra chorus.
    stretched = {id(r) for r in _long_lines([r for r in rows if not r.get("guessed")])}
    out = []
    for i, r in enumerate(rows):
        nxt = rows[i + 1]["start"] if i + 1 < len(rows) else total
        # Leave before the next line arrives, so two lines never sit on top of each other
        # (both templates fade out for 0.35 s after `end` and fade in 0.22 s before `start`).
        clear = nxt - LINE_GAP_S if i + 1 < len(rows) else nxt
        end = min(float(r.get("end", r["start"] + 2.0)) + HOLD_AFTER_LINE_S, max(clear, r["start"] + 0.5))
        # An aligner with no real word to find stretches one across the gap ("(humming)" stretched
        # across a long guitar break). Nobody holds a word that long: cap a line by its word count.
        # A line placed by ear is shown for the span a person heard it sung, never capped.
        if not by_ear(r):
            per_word = FLAGGED_LINE_S_PER_WORD if id(r) in stretched else 1.6
            longest = max(2.5, per_word * len(str(r["text"]).split())) + HOLD_AFTER_LINE_S
            end = min(end, r["start"] + longest)
        if end <= r["start"]:
            end = min(r["start"] + 1.0, max(nxt, r["start"] + 0.3))
        out.append({"text": r["text"], "section": r.get("section", ""), "start": round(float(r["start"]), 3),
                    "end": round(end, 3), **({"guessed": True} if r.get("guessed") else {})})
    return out


def hf_project_name(title: str, shape: str = "landscape") -> str:
    """The HyperFrames project folder for one film's lyric video, e.g. hf-lyric-my-song,
    or hf-lyric-my-song-vertical for another shape (each shape keeps its own page)."""
    base = ("hf-lyric-" + (film_door._slug(title).replace("_", "-") or "song"))[:60].rstrip("-")
    shape = check_shape(shape)
    if shape == "landscape":
        return base
    return base[:63 - len(shape)].rstrip("-") + "-" + shape


def lyric_video_plan(identity: str, song: str, title: str, *, look: str = "pills", background: str = "",
                     made_for: str = "", version: str = "", lyrics: str = "", lyrics_path: str = "",
                     credit: str = "", studio: str = "hyperframes", colors: str = "",
                     draft: bool = False, shape: str = "landscape", backdrop: str = "",
                     figures=None) -> dict:
    maker = _stamp(identity)
    draft = bool(draft)
    look = check_look(look)
    colors = plain_word(colors)
    if colors not in LYRIC_COLORS:
        raise StudioRefused(f"colors should be 'cover' (from the song's cover art) or blank (cream on teal), not '{colors}'.")
    studio = plain_word(studio, "hyperframes")
    if studio not in LYRIC_STUDIOS:
        raise StudioRefused(f"studio should be hyperframes or remotion, not '{studio}'.")
    shape = check_shape(shape)
    backdrop = check_backdrop(backdrop)
    if studio == "remotion" and backdrop:
        raise StudioRefused("Backdrops are HyperFrames only for now; leave studio blank (hyperframes) "
                            "or leave backdrop blank.")
    if studio == "remotion" and shape != "landscape":
        raise StudioRefused("Remotion's lyric video is landscape only for now; leave studio blank "
                            "(hyperframes) for a square or vertical one.")
    if studio == "remotion" and figures not in (None, "", []):
        raise StudioRefused("Figures dance in HyperFrames only; leave studio blank (hyperframes) or "
                            "leave figures out.")
    audio, song_title = _resolve_song(song)
    placed_figures = []
    if figures not in (None, "", []):
        from services import studio_figures      # lazily: it imports this module
        placed_figures = studio_figures.parse_figures(figures, _seconds(audio) or None)
    try:
        # The Remotion plan checks the title and version the same way for both studios.
        render = film_door.plan(maker, COMPOSITION, title, made_for=made_for, version=version,
                                draft=True if draft else None, scale=DRAFT_SCALE if draft else None)
    except film_door.FilmRefused as exc:
        if studio == "remotion" or "already exists" not in str(exc):
            raise StudioRefused(str(exc)) from None
        render = {"made_for": str(made_for or "").strip()[:40], "title": " ".join(str(title).split())[:120],
                  "version": str(version or "").strip().lower(), "out": ""}
    project = out_name = ""
    if studio == "hyperframes":
        project = hf_project_name(render["title"], shape)
        # Each shape has its own project folder and its own file name, so a vertical cut never
        # lands on (or rewrites the page of) the landscape one. Landscape keeps today's names.
        base = film_door._slug(render["title"])
        if shape != "landscape":
            out_name = (base[:60 - len(shape) - 1].rstrip("_") or "song") + "_" + shape
            base = out_name
        name = base + (f"_{render['version']}" if render["version"] else "")
        # A draft stays in the project's out/drafts/, where media_tidy never looks (film door law 6).
        out = film_door.FILMS / project / "out" / ("drafts" if draft else "") / f"{name}.mp4"
        if out.exists():
            raise StudioRefused(f"{out.name} already exists, and the door never overwrites a film. "
                                f"Give it a version (v2, v3).")
        render["out"] = str(out)
    bg = ""
    if str(background or "").strip():
        bg_path = _readable(background, "background picture")
        if bg_path.suffix.lower() not in IMAGE_EXT - {".gif"}:
            raise StudioRefused("The background should be a png, jpg or webp.")
        bg = str(bg_path)
    palette, colors_note = {}, ""
    if colors == "cover":
        try:
            from services import studio_picture    # lazily: studio_hands must import without it
            read = studio_picture.cover_colors(str(audio))
        except ImportError:
            raise StudioRefused("The colour reader (services/studio_picture.py) isn't here, so colors='cover' "
                                "can't be used. Leave colors blank for cream on teal.") from None
        palette = {k: read[k] for k in PALETTE_KEYS}
        colors_note = (read.get("why") or "the house's cream on teal") if read.get("fell_back") else \
            f"from {audio.name}'s cover art, checked for readability"
    cache = cache_dir(audio, song_title)
    prepared = (cache / "song.lines.json").is_file()
    words = came_from = ""
    if prepared:
        # New words (passed in, or dropped beside the song) mean the old timing is for other words.
        try:
            words, came_from = _gather_lyrics(audio, song_title, lyrics, lyrics_path)
        except StudioRefused:
            words = ""
        if words:
            state = _timing_state(cache, words, came_from)
            if state == "hand_tuned":
                raise StudioRefused(_HAND_TUNED_REFUSAL.format(lines=cache / "song.lines.json"))
            prepared = state == "same"
    job_id, stamp = film_door._new_job_id(maker)
    job = {
        "job_id": job_id, "kind": "lyric_video", "made_by": maker, "made_for": render["made_for"],
        "title": render["title"], "version": render["version"], "song_title": song_title,
        "audio": str(audio), "cache": str(cache), "look": look, "background": bg,
        "studio": studio, "project": project, "shape": shape, "backdrop": backdrop,
        "credit": " ".join(str(credit or "").split())[:80], "out": render["out"],
        "stems": _stems_for(audio), "prepared": prepared, "status": "queued", "draft": draft,
        "created_at": stamp.isoformat(timespec="seconds"), "limit_s": PREPARE_LIMIT_S,
    }
    if palette:
        job["palette"], job["colors"], job["colors_note"] = palette, colors, colors_note
    if out_name:
        job["out_name"] = out_name
    if placed_figures:
        job["figures"] = placed_figures
    if not prepared:
        if not words:
            words, came_from = _gather_lyrics(audio, song_title, lyrics, lyrics_path)
        if (cache / "song.lines.json").is_file():
            job["retime_because"] = f"the lyrics from {came_from} differ from the ones it was timed with"
        if len(_sung_text(words).split()) < 4:
            raise StudioRefused("Those lyrics have fewer than four sung words; nothing to time.")
        job["lyrics_from"], job["_lyrics_text"] = came_from, words
    return job


def lyric_video_start(identity: str, song: str, title: str, *, _spawn=None, **kwargs) -> dict:
    try:
        if plain_word(kwargs.get("studio"), "hyperframes") == "remotion":
            film_door._need_studio()
            if not (film_door.STUDIO / "src" / f"{COMPOSITION}.tsx").is_file():
                raise StudioRefused(f"The {COMPOSITION} template isn't in the remotion studio yet.")
        else:
            film_door._need_hyperframes()
    except film_door.FilmRefused as exc:
        raise StudioRefused(str(exc)) from None
    job = lyric_video_plan(identity, song, title, **kwargs)
    if not job["prepared"]:
        _need_media()
        _keep_lyrics(job)
    else:
        _ensure_checked(Path(job["cache"]))
        job.update(_check_fields(Path(job["cache"])))
    return film_door._hand_off(job, _spawn or _spawn_runner)


def _check_fields(cache: Path) -> dict:
    """weak_lines, unsheeted and the plain ask, for a job record. Empty if the cache can't be read."""
    try:
        summary = _prepared_summary(cache)
    except (OSError, ValueError):
        return {}
    out = {"weak_lines": summary["weak_lines"], "unsheeted": summary["unsheeted"]}
    if summary.get("ask"):
        out["ask"] = summary["ask"]
    return out


def write_props(job: dict) -> Path:
    """Put the song, the background and props.json inside the studio, with plain names."""
    cache = Path(job["cache"])
    slug = cache.name
    home = film_door.STUDIO / "public" / "lyric" / slug
    home.mkdir(parents=True, exist_ok=True)
    audio = Path(job["audio"])
    song_name = "song" + audio.suffix.lower()
    if not (home / song_name).is_file():
        shutil.copy2(audio, home / song_name)
    bg_rel = ""
    if job.get("background"):
        bg = Path(job["background"])
        bg_name = f"bg_{hashlib.sha256(str(bg).encode()).hexdigest()[:6]}{bg.suffix.lower()}"
        if not (home / bg_name).is_file():
            shutil.copy2(bg, home / bg_name)
        bg_rel = f"lyric/{slug}/{bg_name}"
    total = _seconds(audio)
    lines = lines_for_props(json.loads((cache / "song.lines.json").read_text(encoding="utf-8")), total)
    timing = {}
    if (cache / "timing.json").is_file():
        timing = json.loads((cache / "timing.json").read_text(encoding="utf-8"))
    props = {"song": f"lyric/{slug}/{song_name}", "seconds": total, "title": job["title"],
             "credit": job.get("credit", ""), "look": job["look"], "background": bg_rel,
             "lines": lines, "beats": timing.get("beats", []), "downbeats": timing.get("downbeats", [])}
    if job.get("palette"):
        props["colors"] = {k: job["palette"][k] for k in PALETTE_KEYS}
    out = home / f"props_{job['job_id'].replace('-', '_')}.json"
    out.write_text(json.dumps(props, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


# ── the HyperFrames lyric project (the faster studio) ──────────────────────

HF_STYLE = """
      @font-face { font-family: "Georgia Local"; src: url("assets/georgia.ttf"); }
      @font-face { font-family: "Georgia Local"; font-style: italic; src: url("assets/georgiai.ttf"); }
      * { margin: 0; padding: 0; box-sizing: border-box; }
      html, body { margin: 0; overflow: hidden; background: #0c1118; }
      #root { position: relative; width: 100%; height: 100%; overflow: hidden;
              font-family: "Georgia Local", serif; color: #FFF6E6; }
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


def _esc(text: str) -> str:
    import html
    return html.escape(str(text), quote=True)


def _palette_css(palette: dict | None) -> str:
    """CSS that recolours HF_STYLE's lyric look from a palette (pill, text, glow, bg_from, bg_to).
    None or {} -> "" so the page is byte-identical to the house's cream on teal."""
    if not palette:
        return ""
    from services import studio_picture        # lazily: studio_hands must import without it
    return studio_picture.hf_style_overrides({k: palette[k] for k in PALETTE_KEYS})


PALETTE_KEYS = ("pill", "text", "glow", "bg_from", "bg_to")
LYRIC_COLORS = ("", "cover")


# ── shapes and music-reactive backdrops (HyperFrames) ──────────────────────
# A backdrop is ordinary tweens on the one paused timeline, laid down by a
# small loop over numbers written into the page (HyperFrames' own pattern for audio data), so
# every frame is a pure function of the timeline time: nothing random, no clock, no live audio.
# Each property is one CONTINUOUS chain of fromTo tweens with no gaps (every tween starts where
# the last ended), so seeking forwards, backwards or straight to any frame gives the same picture.

ENVELOPE_NAME = "envelope.json"     # in the song's cache folder, beside timing.json
ENVELOPE_HZ = 10                    # loudness values a second
ENVELOPE_VERSION = 1
ENVELOPE_RATE = 8000                # ffmpeg decodes to this, mono, before the RMS
ENVELOPE_RANGE_DB = 30.0            # 0 = this far below the loud level (98th percentile), 100 = loud
ENVELOPE_RELEASE_S = 0.35           # a hit rises at once and falls back like a meter
_HOUSE_GLOW = (255, 206, 150)       # HF_STYLE's own glow and pill, for the house palette
_HOUSE_PILL = (43, 121, 112)
_BAR_HALVES = {"landscape": 12, "square": 9, "vertical": 7}     # bars = twice this, mirrored
_BAR_HEIGHT = {"landscape": 0.30, "square": 0.28, "vertical": 0.24}   # of the frame's height

# Lyric layout for the other shapes (landscape is HF_STYLE as it always was). Narrower frames
# take smaller type, a wider share of the width, a rounder-cornered pill (a pill of three lines
# is a stadium otherwise), and words that may break rather than run off the edge.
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


def check_shape(shape) -> str:
    s = plain_word(shape, "landscape")
    if s not in SHAPES:
        raise StudioRefused(f"shape should be one of {', '.join(SHAPES)}, not '{shape}'.")
    return s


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


def shape_css(shape: str) -> str:
    """CSS for the lyric look in a square or vertical frame; "" for landscape (HF_STYLE as it is)."""
    return _SHAPE_CSS.get(check_shape(shape), "")


def _envelope_of(path: Path) -> list[int]:
    """Loudness 0-100, ENVELOPE_HZ values a second, from any audio ffmpeg reads (numpy RMS)."""
    import numpy as np
    proc = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(ENVELOPE_RATE),
                           "-f", "s16le", "-"], capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
    if proc.returncode != 0 or not proc.stdout:
        said = (proc.stderr or b"").decode("utf-8", "replace").strip()[-300:]
        raise RuntimeError(f"ffmpeg couldn't read {path.name} for its loudness: {said or 'no sound came out'}")
    x = np.frombuffer(proc.stdout[: len(proc.stdout) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0
    win = ENVELOPE_RATE // ENVELOPE_HZ
    m = len(x) // win
    if not m:
        raise RuntimeError(f"{path.name} is too short to read a loudness from")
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
    st = p.stat()
    return [str(p), st.st_size, int(st.st_mtime)]


def song_envelope(cache: Path, audio: Path, timing: dict | None = None) -> dict:
    """The loudness of the whole song and of its vocal stem, kept as plain JSON in the song's cache
    (envelope.json) and made again only when one of those files changes. No vocal stem: the
    song's own envelope stands in for it (vocal_is_song: true)."""
    sources = {"song": Path(audio)}
    vocal = (timing or {}).get("vocal")
    if vocal and Path(vocal).is_file():
        sources["vocal"] = Path(vocal)
    marks = {k: _file_mark(p) for k, p in sources.items()}
    path = Path(cache) / ENVELOPE_NAME
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
        if old.get("version") == ENVELOPE_VERSION and old.get("hz") == ENVELOPE_HZ and old.get("from") == marks:
            return old
    except (OSError, ValueError):
        pass
    out = {"version": ENVELOPE_VERSION, "hz": ENVELOPE_HZ, "from": marks,
           "note": (f"Loudness 0-100, {ENVELOPE_HZ} a second: 0 is {ENVELOPE_RANGE_DB:g} dB under the loud level "
                    f"(98th percentile), with a {ENVELOPE_RELEASE_S:g} s release. Made by studio_hands for the "
                    f"lyric video's backdrops; safe to delete (it is made again)."),
           "song": _envelope_of(sources["song"])}
    if "vocal" in sources:
        out["vocal"] = _envelope_of(sources["vocal"])
    else:
        out["vocal"], out["vocal_is_song"] = list(out["song"]), True
    Path(cache).mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    return out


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
    """A centred moving average `width` samples wide (plain Python: the page data is small)."""
    if width <= 1 or not values:
        return list(values)
    half, out = width // 2, []
    acc = [0.0]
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
    """This song's own quiet-to-loud range spread over 0-1 (10th to 98th percentile). A mastered
    song rarely drops far below its loud level, so without this a quiet verse and the last chorus
    would look nearly the same."""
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


def hf_backdrop(name: str, *, shape: str = "landscape", palette: dict | None = None, seconds: float = 0.0,
                beats: list | None = None, downbeats: list | None = None,
                envelope: dict | None = None) -> dict:
    """One music-reactive backdrop as {css, html, js}: css for <style>, html to put inside #back
    (under the words), js lines that add its tweens to the page's `tl`. name "" gives empty parts.

    bars   a mirrored row of bars rising from the foot of the frame. The music starts at the
           centre and reaches each bar one envelope step later, so loudness travels outwards;
           centre bars lean on the vocal stem, outer bars on the whole song; every beat kicks
           them (a downbeat most), 30 ms later per bar outwards.
    Loudness is stretched over this song's own range first (_stretched), so a quiet verse and
    the last chorus look different even in a loud master.
    wash   two soft colour fields that breathe slowly (a nine-second sine) and swell with the
           song's loudness over a few seconds: quiet parts are dim, loud parts bloom.
    pulse  a soft glow that swells on every beat, about twice as much on a downbeat, scaled by
           how loud the song is at that beat, and settles back between them.
    """
    name = check_backdrop(name)
    if not name:
        return {"css": "", "html": "", "js": []}
    w, h = shape_size(shape)
    total = max(float(seconds), 0.001)
    glow = _rgb_of((palette or {}).get("glow"), _HOUSE_GLOW)
    pill = _lifted(_rgb_of((palette or {}).get("pill"), _HOUSE_PILL), 1.9)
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
        html = f'<div id="bd-bars" class="bd">{bars}</div>'
        n = max(2, min(len(song), len(vocal)))
        # ONE tween per bar pair, from 0 to 1 over the whole song, whose ease IS the bar's height:
        # ease(p) reads the envelope at time p * T (linear between samples). An ease is a pure
        # function of the tween's progress, so it is a pure function of the timeline time, and it
        # is not a callback that a silent seek could skip. (A tween per sample, 20,000+ of them,
        # made the page too slow to load for hf check.)
        js += [f"(function () {{  // backdrop: bars",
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
        import math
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
        html = '<div id="bd-wa" class="bd"></div><div id="bd-wb" class="bd"></div>'
        js += [f"(function () {{  // backdrop: wash",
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
        times = beat_times
        base_o, base_s = 0.06, 1.0
        rows, at = [], 0.0          # [start, from_o, from_s, to_o, to_s, duration, eased]
        for k, b in enumerate(times):
            if b - at > 0.001:
                rows.append([at, base_o, base_s, base_o, base_s, b - at, 0])
            nxt = times[k + 1] if k + 1 < len(times) else total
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
        html = '<div id="bd-pulse" class="bd"></div>'
        flat = [x for r in rows for x in r]
        js += [f"(function () {{  // backdrop: pulse",
               f"  var P = {_js_list(flat)};",
               "  for (var i = 0; i < P.length; i += 7) {",
               '    tl.fromTo("#bd-pulse", {opacity: P[i + 1], scale: P[i + 2]}, {opacity: P[i + 3], scale: P[i + 4], '
               'duration: P[i + 5], ease: P[i + 6] ? "power2.out" : "none", immediateRender: i === 0}, P[i]);',
               "  }",
               "})();"]
    return {"css": "\n".join(css) + "\n", "html": html, "js": js}


def hf_index_html(*, title: str, credit: str, look: str, background: str, song: str, seconds: float,
                  lines: list[dict], downbeats: list[float], palette: dict | None = None,
                  shape: str = "landscape", backdrop: str = "", beats: list[float] | None = None,
                  envelope: dict | None = None, figures: list[dict] | None = None) -> str:
    """One standalone HyperFrames composition: a paused GSAP timeline over timed .clip sections.

    Kept to that studio's contract (its hyperframes-core skill): flex centring and no CSS
    transform on a node GSAP moves, fromTo for every start state, one registered timeline,
    a local @font-face, an <audio> with an id, and nothing random or clock-driven.
    palette: optional colours from the song's cover; absent = exactly today's page.
    shape: landscape (1920x1080, today's page), square or vertical (SHAPE_SIZES).
    backdrop: "" (today's page) or one of BACKDROPS, fed by beats, downbeats and envelope
      (song_envelope()); it sits inside #back, under the words.
    figures: optional cut-outs from the figure closet (studio_figures.place_assets), dancing to the
      beats in front of the backdrop and clear of the words; absent = exactly today's page.
    """
    width, height = shape_size(shape)
    deco = hf_backdrop(backdrop, shape=shape, palette=palette, seconds=seconds, beats=beats,
                       downbeats=downbeats, envelope=envelope)
    figs = {"css": "", "html": "", "js": []}
    if figures:
        from services import studio_figures      # lazily: it imports this module
        figs = studio_figures.figure_layer(
            figures, shape=shape, seconds=seconds, beats=beats, downbeats=downbeats,
            band=studio_figures.lyric_band(check_shape(shape), look, lines),
            arrive=studio_figures.title_leaves(lines, seconds))
    total = round(float(seconds), 3)
    first = lines[0]["start"] if lines else total
    parts, moves = [], []
    if first > 2.4:
        leave = max(first - 0.5, 1.2)
        long = " long" if len(title) > 26 else ""
        parts.append(f'<section id="title-clip" class="clip centre" data-start="0" data-duration="{leave:.3f}" data-track-index="3">'
                     f'<div id="titlecard"><div class="title{long}">{_esc(title)}</div>'
                     + (f'<div class="credit">{_esc(credit)}</div>' if credit else "") + "</div></section>")
        moves.append('tl.fromTo("#titlecard", {opacity: 0, y: 18}, {opacity: 1, y: 0, duration: 0.8, ease: "power3.out"}, 0.3);')
        moves.append(f'tl.to("#titlecard", {{opacity: 0, duration: 0.6, ease: "power2.in"}}, {leave - 0.65:.3f});')
    for i, line in enumerate(lines):
        start, end = float(line["start"]), float(line["end"])
        clip_start = max(0.0, start - 0.3)
        clip_len = min(total, end + 0.4) - clip_start
        text = str(line["text"])
        head = (f'<section id="line-{i}" class="clip {"centre" if look == "kinetic" else "low"}" data-start="{clip_start:.3f}" '
                f'data-duration="{clip_len:.3f}" data-track-index="{1 + i % 2}">')
        if look == "kinetic":
            words = text.split()
            spans = "".join(f'<span class="w" id="l{i}w{k}">{_esc(w)}</span>' for k, w in enumerate(words))
            long = " long" if len(text) > 40 else ""
            parts.append(f'{head}<div class="kin{long}" id="l{i}">{spans}</div></section>')
            sung = max(end - start - 0.6, 0.4)
            for k in range(len(words)):
                at = max(clip_start, start + sung * k / max(len(words), 1) - 0.12)
                moves.append(f'tl.fromTo("#l{i}w{k}", {{opacity: 0, y: 22}}, '
                             f'{{opacity: 1, y: 0, duration: 0.22, ease: "power3.out"}}, {at:.3f});')
        else:
            long = " long" if len(text) > 46 else ""
            parts.append(f'{head}<div class="pill{long}" id="l{i}">{_esc(text)}</div></section>')
            moves.append(f'tl.fromTo("#l{i}", {{opacity: 0, y: 16}}, '
                         f'{{opacity: 1, y: 0, duration: 0.22, ease: "power3.out"}}, {max(clip_start, start - 0.22):.3f});')
        moves.append(f'tl.to("#l{i}", {{opacity: 0, duration: 0.35, ease: "power2.in"}}, {end:.3f});')
    if look == "kinetic":
        for d in downbeats:
            if 0 <= float(d) < total - 0.5:
                moves.append(f'tl.fromTo("#stage", {{scale: 1.018}}, {{scale: 1, duration: 0.45, ease: "power2.out"}}, {float(d):.3f});')
    if background:
        back = f'<img id="bg" src="{_esc(background)}" alt="" /><div class="veil"></div>'
        moves.append(f'tl.fromTo("#bg", {{scale: 1.04}}, {{scale: 1.12, duration: {total:.3f}, ease: "none"}}, 0);')
    else:
        back = '<div class="night"></div><div id="glow"></div>'
        moves.append(f'tl.fromTo("#glow", {{xPercent: -12, yPercent: 8}}, '
                     f'{{xPercent: 14, yPercent: -10, duration: {total:.3f}, ease: "none"}}, 0);')
    back += deco["html"]
    moves += deco["js"]
    moves += figs["js"]
    moves.append(f'tl.to({{}}, {{duration: 0.001}}, {max(total - 0.001, 0):.3f});')
    body = "\n".join("        " + p for p in parts)
    script = "\n".join("      " + m for m in moves)
    return "\n".join([
        "<!doctype html>", '<html lang="en">', "  <head>", '    <meta charset="UTF-8" />',
        f'    <meta name="viewport" content="width={width}, height={height}" />',
        f"    <title>{_esc(title)}</title>",
        "    <!-- Written by Anam's studio hands (lyric_video_start). Don't edit by hand: to move a line,",
        "         edit the song's song.lines.json and call lyric_video_start again with the next version. -->",
        '    <script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>',
        "    <style>" + HF_STYLE + _palette_css(palette) + shape_css(shape) + deco["css"] + figs["css"] + "    </style>",
        "  </head>", "  <body>",
        f'    <div id="root" data-composition-id="main" data-start="0" data-duration="{total:.3f}" '
        f'data-fps="30" data-width="{width}" data-height="{height}">',
        f'      <div id="back">{back}</div>', *([f'      {figs["html"]}'] if figs["html"] else []),
        '      <div id="stage">', body, "      </div>",
        f'      <audio id="song" src="{_esc(song)}" data-start="0" data-duration="{total:.3f}" '
        f'data-track-index="10" data-volume="1"></audio>',
        "    </div>", "    <script>", "      const tl = gsap.timeline({ paused: true });", script,
        '      window.__timelines = window.__timelines || {};', '      window.__timelines["main"] = tl;',
        "      tl.seek(0);", "    </script>", "  </body>", "</html>", ""])


def write_hf_project(job: dict) -> Path:
    """Build (or refresh) the film's HyperFrames project folder from the song's timed lines."""
    cache = Path(job["cache"])
    project = film_door.FILMS / job["project"]
    assets = project / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    audio = Path(job["audio"])
    song_name = "song" + audio.suffix.lower()
    if not (assets / song_name).is_file():
        shutil.copy2(audio, assets / song_name)
    for font in ("georgia.ttf", "georgiai.ttf"):
        if (HF_FONTS / font).is_file() and not (assets / font).is_file():
            shutil.copy2(HF_FONTS / font, assets / font)
    bg_rel = ""
    if job.get("background"):
        bg = Path(job["background"])
        bg_name = f"bg_{hashlib.sha256(str(bg).encode()).hexdigest()[:6]}{bg.suffix.lower()}"
        if not (assets / bg_name).is_file():
            shutil.copy2(bg, assets / bg_name)
        bg_rel = f"assets/{bg_name}"
    total = _seconds(audio)
    lines = lines_for_props(json.loads((cache / "song.lines.json").read_text(encoding="utf-8")), total)
    timing = {}
    if (cache / "timing.json").is_file():
        timing = json.loads((cache / "timing.json").read_text(encoding="utf-8"))
    (project / "hyperframes.json").write_text(json.dumps({
        "$schema": "https://hyperframes.heygen.com/schema/hyperframes.json",
        "registry": "https://raw.githubusercontent.com/heygen-com/hyperframes/main/registry",
        "paths": {"blocks": "compositions", "components": "compositions/components", "assets": "assets"},
        "media": {"autoProxy": True}}, indent=2) + "\n", encoding="utf-8")
    (project / "package.json").write_text(json.dumps(
        {"name": project.name, "private": True, "type": "module"}, indent=2) + "\n", encoding="utf-8")
    shape = check_shape(job.get("shape") or "landscape")
    backdrop = check_backdrop(job.get("backdrop") or "")
    extra = {}
    if shape != "landscape":
        extra["shape"] = shape
    if backdrop:
        extra["backdrop"] = backdrop
    (project / "lines.json").write_text(json.dumps(
        {"lines": lines, "look": job["look"], "seconds": total, "job": job["job_id"], **extra},
        ensure_ascii=False, indent=1), encoding="utf-8")
    envelope = song_envelope(cache, audio, timing) if backdrop else None
    placed = None
    if job.get("figures"):
        from services import studio_figures      # lazily: it imports this module
        placed = studio_figures.place_assets(job["figures"], assets)
        # An alive Clawd (studio_clawd) is painted here, in the runner, at his layout size (cached).
        placed = studio_figures.bring_alive(
            placed, shape=shape, band=studio_figures.lyric_band(shape, job["look"], lines), seconds=total,
            beats=timing.get("beats", []), downbeats=timing.get("downbeats", []),
            arrive=studio_figures.title_leaves(lines, total), assets=assets,
            log=Path(job["log"]) if job.get("log") else None)
    (project / "index.html").write_text(hf_index_html(
        title=job["title"], credit=job.get("credit", ""), look=job["look"], background=bg_rel,
        song=f"assets/{song_name}", seconds=total, lines=lines,
        downbeats=timing.get("downbeats", []), palette=job.get("palette") or None,
        shape=shape, backdrop=backdrop, beats=timing.get("beats", []), envelope=envelope,
        figures=placed), encoding="utf-8")
    return project


# ── the runner ─────────────────────────────────────────────────────────────

def _arm_wake(maker: str, text: str) -> dict:
    import httpx
    from dotenv import dotenv_values
    key = os.getenv("ANAM_API_KEY") or dotenv_values(ROOT / ".env").get("ANAM_API_KEY") or ""
    fire_at = (film_door._now() + timedelta(seconds=film_door.WAKE_DELAY_S)).isoformat(timespec="seconds")
    resp = httpx.post(LOCAL_BASE + "/api/autowake/timers", timeout=30, trust_env=False,
                      headers={"Authorization": "Bearer " + key},
                      json={"identity": maker, "fire_at": fire_at, "context": text, "wake_session": True})
    resp.raise_for_status()
    body = resp.json()
    return {"timer_id": body.get("id"), "fire_at": body.get("fire_at")}


def run(job_id: str, *, _prepare_fn=None, _arm=None, _render_start=None) -> dict:
    """The runner's whole life. Always leaves a final status, and wakes the maker unless a
    render was handed on (the film door wakes him for that)."""
    job = film_door._read_job(job_id)
    if job.get("status") != "queued":
        return job
    job["log"] = job.get("log") or str(film_door.JOBS / job_id / "render.log")
    job["status"] = "rendering"
    if job.get("kind") == "clawd_clip":          # Clawd alive: paint, then the film door renders (studio_clawd)
        job["started_at"] = film_door._now().isoformat(timespec="seconds")
        from services import studio_clawd
        return studio_clawd.run_clip(job, _arm=_arm, _render_start=_render_start)
    if job.get("kind") == "command":
        job["started_at"] = film_door._now().isoformat(timespec="seconds")
        film_door._write_job(job)
        try:
            return _run_command_job(job, _arm=_arm)
        except Exception as exc:  # the runner must always land a status
            job.update(status="failed", error=str(exc), finished_at=film_door._now().isoformat(timespec="seconds"))
            film_door._write_job(job)
            return job
    job["stage"] = "timing the song"
    job["started_at"] = film_door._now().isoformat(timespec="seconds")
    film_door._write_job(job)
    wake_text = ""
    try:
        if job["kind"] == "song_prepare" or not job.get("prepared"):
            result = (_prepare_fn or _prepare)(job)
            job.update(result)
            if result.get("error"):
                raise RuntimeError(result["error"])
        if job["kind"] == "lyric_video":
            job["stage"] = "rendering"
            if job.get("studio") == "hyperframes":
                if any(f.get("alive") for f in job.get("figures") or []):
                    job["stage"] = "painting Clawd alive, then rendering"
                    film_door._write_job(job)
                project = write_hf_project(job)
                job["props"] = str(project / "lines.json")
                render = (_render_start or film_door.start)(
                    job["made_by"], project.name, job["title"], made_for=job.get("made_for", ""),
                    version=job.get("version", ""), studio="hyperframes",
                    **({"draft": True} if job.get("draft") else {}),
                    **({"out_name": job["out_name"]} if job.get("out_name") else {}))
            else:
                props = write_props(job)
                job["props"] = str(props)
                render = (_render_start or film_door.start)(
                    job["made_by"], COMPOSITION, job["title"], made_for=job.get("made_for", ""),
                    version=job.get("version", ""), props_path=str(props),
                    **({"draft": True, "scale": DRAFT_SCALE} if job.get("draft") else {}))
            job["render_job"] = render["job_id"]
            job["status"] = "done"
            job.update({k: v for k, v in _check_fields(Path(job["cache"])).items() if k not in job or not job[k]})
            job["next_step"] = (f"The render itself is job {render['job_id']}; the film door wakes you when "
                                f"it lands. Then film_look(what='{render['job_id']}') before the owner sees it."
                                + (" It is a DRAFT: it stays in out/drafts/ and never reaches the owner's folders. "
                                   "Look at it with film_look; don't share it in chat (a shared video is "
                                   "copied to the Videos folder like any other)." if job.get("draft") else "")
                                + (f" Check these lines by ear first: {'; '.join(job['weak_lines'][:8])}."
                                   if job.get("weak_lines") else ""))
            if job.get("unsheeted"):
                # The film door's wake only says the film landed; this one says what it can't know.
                wake_text = (f"[Studio hands] '{job['song_title']}' is rendering as job {render['job_id']}, "
                             f"but before you give it to the owner: {job.get('ask') or _unsheeted_sentence(job['unsheeted'])} "
                             f"Those stretches will have no words on screen (job {job_id}).")
        else:
            job["status"] = "done"
            weak = len(job.get("weak_lines") or [])
            wake_text = (f"[Studio hands] '{job['song_title']}' is timed: {job.get('timed')} of "
                         f"{job.get('lines')} lines, {weak} to check by ear (job {job_id}). "
                         f"lyric_video_start(song=..., title=...) will use it."
                         + (f" {job['ask']}" if job.get("ask") else ""))
    except Exception as exc:  # the runner must always land a status
        job["status"] = "failed"
        job.setdefault("error", str(exc))
        job["log_tail"] = film_door._tail(job["log"])
        wake_text = (f"[Studio hands] '{job.get('song_title', job['title'])}' did NOT finish "
                     f"({job['kind']}, job {job_id}): {job['error']}. film_render_status has the log tail.")
    job.pop("stage", None)
    job["finished_at"] = film_door._now().isoformat(timespec="seconds")
    if wake_text:
        try:
            job["wake"] = (_arm or _arm_wake)(job["made_by"], wake_text)
        except Exception as exc:
            job["wake"] = {"error": f"couldn't arm the wake timer: {exc}"}
    film_door._write_job(job)
    return job


# ── media_info ─────────────────────────────────────────────────────────────

def _loudness(path: Path) -> dict:
    """Integrated loudness (LUFS) and true peak, measured by ffmpeg's loudnorm in one pass."""
    proc = _run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af",
                 "loudnorm=print_format=json", "-f", "null", "-"], timeout=600)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", proc.stderr or "", re.S)
    if not m:
        return {"loudness_note": "ffmpeg couldn't measure the loudness (is there any sound?)."}
    data = json.loads(m.group(0))
    return {"lufs": float(data["input_i"]), "true_peak_db": float(data["input_tp"]),
            "loudness_range": float(data["input_lra"]),
            "loudness_note": "Our sfx engine masters to -14 LUFS; audio dramas sit nearer -16."}


def media_info(path: str, loudness: bool = False) -> dict:
    p = _readable(path)
    # "megabytes" is counted the way Windows Explorer counts what it labels MB:
    # 1,048,576 bytes each, so a reported size matches what Explorer shows.
    # Every studio module (studio_picture, studio_tidy, media_save) uses it.
    out = {"ok": True, "path": str(p), "bytes": p.stat().st_size,
           "megabytes": round(p.stat().st_size / 1_048_576, 2)}
    if p.suffix.lower() in IMAGE_EXT:
        from PIL import Image
        with Image.open(p) as im:
            out.update(kind="picture", width=im.width, height=im.height, mode=im.mode,
                       frames=getattr(im, "n_frames", 1))
        return out
    data = _ffprobe(p)
    out["seconds"] = round(float(data.get("format", {}).get("duration") or 0), 3)
    for s in data.get("streams", []):
        cover = (s.get("disposition") or {}).get("attached_pic") or p.suffix.lower() in AUDIO_EXT
        if s.get("codec_type") == "video" and cover:
            out["cover_art"] = True
        elif s.get("codec_type") == "video" and "width" not in out:
            num, _, den = str(s.get("avg_frame_rate") or "0/1").partition("/")
            fps = round(float(num) / float(den or 1), 3) if float(den or 1) else 0
            out.update(kind="video", width=s.get("width"), height=s.get("height"), fps=fps,
                       video_codec=s.get("codec_name"), pixel_format=s.get("pix_fmt"),
                       frames=int(s["nb_frames"]) if str(s.get("nb_frames", "")).isdigit() else None)
        elif s.get("codec_type") == "audio" and "audio_codec" not in out:
            out.update(audio_codec=s.get("codec_name"), sample_rate=s.get("sample_rate"),
                       channels=s.get("channels"))
    out.setdefault("kind", "audio" if "audio_codec" in out else "unknown")
    if out["kind"] == "video" and "audio_codec" not in out:
        out["note"] = "This video has no sound."
    elif loudness:
        out.update(_loudness(p))
    return out


# ── film_look ──────────────────────────────────────────────────────────────

def _job_video(what: str) -> tuple[Path, dict]:
    job = film_door._read_job(what)
    if job.get("render_job"):
        job = film_door._read_job(job["render_job"])
    if job.get("status") != "done" or not job.get("out"):
        raise StudioRefused(f"Job {job['job_id']} is {job.get('status')}, so there is no film to look at yet.")
    return Path(job["out"]), job


def _beat_times(job: dict, total: float) -> list[float]:
    props = job.get("props")
    if props and Path(props).is_file():
        data = json.loads(Path(props).read_text(encoding="utf-8"))
        starts = [l["start"] + 0.35 for l in data.get("lines", []) if l["start"] + 0.35 < total]
        if starts:
            return starts
    return []


LOOK_AT_WORDS = ("beats", "lines")     # film_look's at words; it also takes "every 5" or seconds


def look_times(at: str, total: float, job: dict | None = None) -> list[float]:
    """'beats' (line starts for a lyric video, else evenly spread), 'every 5', or '3, 6.5, 10'."""
    text = str(at or "beats").strip().lower()
    if total <= 0:
        raise StudioRefused("That video has no length I can read.")
    times: list[float] = []
    m = re.fullmatch(r"every\s+(\d+(?:\.\d+)?)\s*s?", text)
    if m:
        step = float(m.group(1))
        if step <= 0:
            raise StudioRefused("'every' needs a number of seconds above zero.")
        times = [round(step * i, 3) for i in range(int(total // step) + 1)]
    elif text in LOOK_AT_WORDS or not text:
        times = _beat_times(job or {}, total)
    else:
        try:
            times = [float(x) for x in re.split(r"[,\s]+", text) if x]
        except ValueError:
            raise StudioRefused("at should be 'beats', 'every 5', or seconds like '3, 6.5, 10'.") from None
    times = [t for t in times if 0 <= t < total]
    if not times:
        times = [round(total * (i + 0.5) / 12, 3) for i in range(12)]
    if len(times) > SHEET_MAX_FRAMES:
        pick = [round(i * (len(times) - 1) / (SHEET_MAX_FRAMES - 1)) for i in range(SHEET_MAX_FRAMES)]
        times = [times[i] for i in sorted(set(pick))]
    return times


def _clock(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:04.1f}"


def _hf_project_look(project: Path, at: str) -> tuple[str, bytes, str]:
    """Frames of a HyperFrames project that hasn't been rendered: the studio's own snapshot."""
    html = (project / "index.html").read_text(encoding="utf-8", errors="replace")
    m = re.search(r'data-composition-id="[^"]+"[^>]*data-duration="([\d.]+)"', html)
    total = float(m.group(1)) if m else 0.0
    job = {"props": str(project / "lines.json")} if (project / "lines.json").is_file() else {}
    times = look_times(at, total, job) if total else [0.0]
    began = time.time() - 2
    # --describe false: hf snapshot sends frames to Gemini vision by default whenever GEMINI_API_KEY is
    # set, and these frames are private work: they are never sent out.
    proc = _run([str(film_door.HF_CMD), "snapshot", "--describe", "false", "--at",
                 ",".join(f"{t:g}" for t in times)], timeout=600, cwd=str(project))
    sheets = _hf_sheets(project / "snapshots", began)
    if proc.returncode != 0 or not sheets:
        raise StudioRefused(f"HyperFrames couldn't snapshot {project.name}: "
                            f"{_hf_error_lines(proc.stderr or '', proc.stdout or '')}")
    data, mime = _stitch_sheets(sheets)
    joined = (f" HyperFrames made {len(sheets)} contact sheets; they are shown here one under the other."
              if len(sheets) > 1 else "")
    text = (f"{project.name} (HyperFrames project, not rendered yet): {len(times)} frames of {_clock(total)} at "
            + ", ".join(_clock(t) for t in times) + f".{joined} Full-size frames are in {project / 'snapshots'}. "
            f"When it looks right: film_render_start(studio='hyperframes', composition='{project.name}', title=...).")
    return text, data, mime


_HF_SHEET = re.compile(r"^contact-sheet(?:-(\d+))?\.jpg$")


def _hf_sheets(snaps: Path, since: float) -> list[Path]:
    """The contact sheet(s) this snapshot wrote: contact-sheet.jpg, or contact-sheet-1.jpg, -2... in order.
    Sheets older than this run (left by an earlier snapshot) are not counted."""
    if not snaps.is_dir():
        return []
    found = []
    for p in snaps.iterdir():
        m = _HF_SHEET.match(p.name)
        if m and p.is_file() and p.stat().st_mtime >= since:
            found.append((int(m.group(1) or 0), p))
    return [p for _, p in sorted(found)]


def _stitch_sheets(sheets: list[Path]) -> tuple[bytes, str]:
    """One picture: a single sheet as it is, several stacked top to bottom (one image block reads best)."""
    if len(sheets) == 1:
        return sheets[0].read_bytes(), "image/jpeg"
    from PIL import Image
    ims = [Image.open(p).convert("RGB") for p in sheets]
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


def _hf_error_lines(stderr: str, stdout: str) -> str:
    """The real error from a HyperFrames run: its last meaningful lines, never the GPU-probe chatter."""
    lines = [l.strip() for l in (stderr + "\n" + stdout).splitlines()]
    keep = [l for l in lines if l and not l.startswith("[hyperframes] browserGpuMode")]
    loud = [l for l in keep if re.search(r"error|fail|cannot|not found|exception", l, re.I)]
    picked = (loud or keep)[-6:]
    return " / ".join(picked)[-600:] if picked else "it wrote no contact sheet and said nothing about why."


def film_look(identity: str, what: str, at: str = "beats") -> tuple[str, bytes, str]:
    """Returns (text, image bytes, mime) for a numbered contact sheet of the frames."""
    from PIL import Image, ImageDraw, ImageFont
    maker = _stamp(identity)
    raw = str(what or "").strip().strip('"')
    job: dict = {}
    folder = film_door.FILMS / Path(raw).name if raw and not Path(raw).suffix else None
    if folder and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", folder.name) \
            and (folder / "hyperframes.json").is_file() and (folder / "index.html").is_file():
        return _hf_project_look(folder, at)
    if re.fullmatch(r"[a-z]+-\d{14}-[0-9a-f]{4}", raw):
        try:
            video, job = _job_video(raw)
        except film_door.FilmRefused as exc:
            raise StudioRefused(str(exc)) from None
    elif Path(raw).suffix.lower() in VIDEO_EXT:
        video = _readable(raw, "video")
    elif film_door._COMP_RE.fullmatch(raw):
        raise StudioRefused(f"'{raw}' looks like a Remotion composition, not a video. Before it is rendered, "
                            f"use film_still_probe(composition='{raw}', frames=[...]).")
    else:
        raise StudioRefused("what should be a video file path, a film job id, or a HyperFrames project folder name.")
    if not video.is_file():
        raise StudioRefused(f"There is no video at {video}.")
    total = _seconds(video)
    times = look_times(at, total, job)
    folder = _work_dir(maker) / "looks"
    folder.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    cells = []
    for i, t in enumerate(times, 1):
        png = folder / f"{stamp}_{i:02d}.png"
        _run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1",
              "-vf", "scale=480:-2", str(png)], timeout=120)
        if png.is_file() and png.stat().st_size:
            cells.append((i, t, png))
    if not cells:
        raise StudioRefused("ffmpeg couldn't pull a single frame from that video.")
    first = Image.open(cells[0][2])
    w, h = first.size
    first.close()
    cols = 4 if len(cells) > 6 else min(3, len(cells))
    rows = -(-len(cells) // cols)
    label = 26
    sheet = Image.new("RGB", (cols * w, rows * (h + label)), (18, 18, 20))
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("arial.ttf", 18)
    except OSError:
        font = ImageFont.load_default()
    for n, (i, t, png) in enumerate(cells):
        x, y = (n % cols) * w, (n // cols) * (h + label)
        with Image.open(png) as im:
            sheet.paste(im.convert("RGB"), (x, y + label))
        draw.text((x + 6, y + 3), f"{i}  {_clock(t)}", fill=(240, 236, 226), font=font)
        png.unlink(missing_ok=True)
    out = folder / f"{stamp}_sheet.png"
    sheet.save(out)
    buf = io.BytesIO()
    sheet.save(buf, "PNG")
    text = (f"{video.name}: {len(cells)} frames of {_clock(total)}. "
            + ", ".join(f"{i}={_clock(t)}" for i, t, _ in cells)
            + f". Sheet saved at {out}. To see one moment larger, call film_look again with at='<seconds>'.")
    return text, buf.getvalue(), "image/png"


# ── video_cut ──────────────────────────────────────────────────────────────

CUT_VERBS = ("trim", "merge", "swap_audio", "fade", "from_frames")
CUT_TRANSITIONS = ("fade", "dissolve", "wipe-left", "wipe-right", "wipe-up", "wipe-down")   # merge's transition


def _opt_number(options: dict, name: str, lo: float, hi: float):
    if options.get(name) in (None, ""):
        return None
    try:
        n = float(options[name])
    except (TypeError, ValueError):
        raise StudioRefused(f"{name} should be a number, not '{options[name]}'.") from None
    if not lo <= n <= hi:
        raise StudioRefused(f"{name} should be between {lo} and {hi}.")
    return n


def cut_command(verb: str, inputs: list[Path], options: dict, out: Path) -> list[str]:
    """Build the one command a cut needs. No side effects."""
    kino = [str(KINO), "--format", "json"]
    if verb == "trim":
        if len(inputs) != 1:
            raise StudioRefused("trim takes one video.")
        cmd = kino + ["trim", str(inputs[0])]
        given = False
        for name, flag in (("start", "-s"), ("end", "-e"), ("duration", "-d")):
            n = _opt_number(options, name, 0, 86400)
            if n is not None:
                cmd += [flag, str(n)]
                given = True
        if not given:
            raise StudioRefused("trim needs start, end or duration (seconds) in options.")
        if options.get("accurate", True):
            cmd.append("--accurate")
        return cmd + ["-o", str(out)]
    if verb == "merge":
        if len(inputs) < 2:
            raise StudioRefused("merge takes two or more videos, in order.")
        cmd = kino + ["merge", *[str(p) for p in inputs]]
        transition = plain_word(options.get("transition"))
        if transition:
            allowed = CUT_TRANSITIONS
            if transition not in allowed:
                raise StudioRefused(f"transition should be one of {', '.join(allowed)}, not "
                                    f"'{options['transition']}'.")
            cmd += ["-t", transition]
            n = _opt_number(options, "transition_duration", 0.05, 10)
            if n is not None:
                cmd += ["-td", str(n)]
        return cmd + ["-o", str(out)]
    if verb == "swap_audio":
        if len(inputs) != 2 or inputs[0].suffix.lower() not in VIDEO_EXT or inputs[1].suffix.lower() not in AUDIO_EXT:
            raise StudioRefused("swap_audio takes [video, audio], in that order.")
        cmd = kino + ["add-audio", str(inputs[0]), str(inputs[1])]
        for name, flag, hi in (("volume", "-v", 2), ("fade_in", "--fade-in", 60), ("fade_out", "--fade-out", 60),
                               ("start_time", "--start-time", 86400)):
            n = _opt_number(options, name, 0, hi)
            if n is not None:
                cmd += [flag, str(n)]
        if options.get("mix"):
            cmd.append("--mix")
        return cmd + ["-o", str(out)]
    if verb == "fade":
        if len(inputs) != 1:
            raise StudioRefused("fade takes one video.")
        cmd = kino + ["fade", str(inputs[0])]
        given = False
        for name, flag in (("fade_in", "--fade-in"), ("fade_out", "--fade-out")):
            n = _opt_number(options, name, 0, 60)
            if n is not None:
                cmd += [flag, str(n)]
                given = True
        if not given:
            raise StudioRefused("fade needs fade_in and/or fade_out (seconds) in options.")
        return cmd + ["-o", str(out)]
    raise StudioRefused(f"verb should be one of {', '.join(CUT_VERBS)}, not '{verb}'.")


def frames_command(folder: Path, options: dict, out: Path) -> list[str]:
    pattern = str(options.get("pattern") or "")
    if not pattern:
        numbered = sorted(p for p in folder.iterdir() if re.search(r"\d+\.(png|jpe?g)$", p.name, re.I))
        if not numbered:
            raise StudioRefused(f"No numbered png/jpg frames in {folder}.")
        m = re.search(r"^(.*?)(\d+)(\.[A-Za-z]+)$", numbered[0].name)
        pattern = f"{m.group(1)}%0{len(m.group(2))}d{m.group(3)}"
        options = dict(options, start=options.get("start", int(m.group(2))))
    if not re.fullmatch(r"[A-Za-z0-9_.%-]+", pattern):
        raise StudioRefused("pattern should look like %05d.png or frame_%04d.jpg.")
    fps = _opt_number(options, "fps", 1, 120) or 30
    crf = int(_opt_number(options, "crf", 1, 51) or 18)
    start = int(_opt_number(options, "start", 0, 10_000_000) or 0)
    cmd = ["ffmpeg", "-v", "error", "-framerate", f"{fps:g}", "-start_number", str(start),
           "-i", str(folder / pattern)]
    audio = str(options.get("audio") or "").strip()
    if audio:
        cmd += ["-i", str(_readable(audio, "audio"))]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", str(crf)]
    if audio:
        cmd += ["-c:a", "aac", "-b:a", "192k", "-shortest"]
    return cmd + [str(out)]


def video_cut(identity: str, verb: str, inputs, options: dict | None = None, out_name: str = "") -> dict:
    maker = _stamp(identity)
    verb = str(verb or "").strip().lower().replace("-", "_")
    options = dict(options or {})
    if isinstance(inputs, str):
        inputs = [inputs]
    if not inputs:
        raise StudioRefused("Name the file(s) to cut in inputs.")
    if verb not in CUT_VERBS:
        raise StudioRefused(f"verb should be one of {', '.join(CUT_VERBS)}, not '{verb}'.")
    slug = film_door._slug(out_name)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    if verb == "from_frames":
        folder = Path(str(inputs[0]).strip().strip('"')).resolve()
        if not folder.is_dir() or not _inside(folder, _read_roots()):
            raise StudioRefused(f"from_frames takes one folder of numbered frames; {folder} isn't one I can read.")
        out = _unused(_work_dir(maker) / f"{slug or folder.name + '_' + stamp}.mp4")
        cmd, sources = frames_command(folder, options, out), [folder]
    else:
        sources = [_readable(p, "input") for p in inputs]
        if not KINO.is_file():
            raise StudioRefused(f"The cutting tool isn't at {KINO}.")
        out = _unused(_work_dir(maker) / f"{slug or sources[0].stem + '_' + verb + '_' + stamp}.mp4")
        cmd = cut_command(verb, sources, options, out)
    began = time.monotonic()
    proc = _run(cmd, timeout=1500)
    took = round(time.monotonic() - began, 1)
    if proc.returncode != 0 or not out.is_file() or not out.stat().st_size:
        out.unlink(missing_ok=True)
        said = (proc.stderr or proc.stdout or "").strip()[-500:]
        raise StudioRefused(f"The {verb} didn't come out: {said or 'no message'}")
    result = media_info(str(out))
    result.update(verb=verb, made_from=[str(s) for s in sources], took_seconds=took,
                  next_step=f"film_look(what='{out}') to see it. It is a working file: it reaches the "
                            f"Videos folder only when you studio_publish it or copy it there.")
    return result


# ── studio_publish ─────────────────────────────────────────────────────────

def _private_roots() -> list[Path]:
    """The owner's private doors, named by folder only. This module never imports them
    (a guard test holds that line): it only refuses to carry anything out."""
    from config import RITUALS_DIR
    roots = [Path(PACK_LYRICS_DIR)] if PACK_LYRICS_DIR else []
    # Personal photo folders (a phone's camera roll, screenshots, a photo backup) listed in
    # ANAM_PRIVATE_PICTURES: the studio may still LOOK at them when asked, but never copies
    # one out to a public link.
    return roots + [DATA_DIR / "coloring", Path(RITUALS_DIR)] + _private_pictures()


def _private_pictures() -> list[Path]:
    """ANAM_PRIVATE_PICTURES, separated the way PATH is. Empty by default."""
    return [Path(p.strip()) for p in os.getenv("ANAM_PRIVATE_PICTURES", "").split(os.pathsep) if p.strip()]


def _unguessable() -> str:
    """12 random hex in every published name, as every other public door does (uuid4().hex[:12]).
    /api/images|videos|voice/file/ need no login, so a name like atlas_20250304_portrait.png
    could be guessed."""
    return uuid.uuid4().hex[:12]


# Audio goes out through /api/voice/file/<id> (api/voice.py), the one audio route core/middleware.py
# lets through without a login, so a smart speaker can play it. It serves data/voice/<id>.mp3 by
# exact name only (never a listing), keeps only [A-Za-z0-9-] of the id, answers 410 for anything
# that is not an mp3 (ID3 or a frame sync, at least 1 KB). That folder holds the companions' own
# voice messages, never the owner's. /api/audio/file/ is NOT used: it is behind the login and
# data/audio holds the owner's voice memos (uploads and Discord voice notes).
AUDIO_ROUTE = "/api/voice/file/"
AUDIO_PUBLISH_BITRATE = "192k"
PUBLISH_TO_OWNER = ("dm", "owner")   # studio_publish's to= for the owner's DMs (or a channel id)


def _voice_dir() -> Path:
    from config import VOICE_DIR
    return Path(VOICE_DIR)


def _owner_audio_roots() -> list[Path]:
    """Sound that is the owner's to release, or the ear's hints, never published by a companion: voice
    memos (data/audio), the Music folders (the owner's Suno songs) and the song caches (stems of those songs,
    song.heard.md/.json)."""
    from config import AUDIO_DIR
    return [Path(AUDIO_DIR), MUSIC_HOME, Path.home() / "Music", SONGS]


def _plays_as_mp3(path: Path) -> bool:
    """The same test api/voice.py applies before it serves a file (else it answers 410)."""
    try:
        with path.open("rb") as fh:
            head = fh.read(3)
        return path.stat().st_size >= 1024 and (head == b"ID3" or head[:1] == b"\xff")
    except OSError:
        return False


def publish_plan(identity: str, path: str, *, name: str = "") -> dict:
    """Where a file would be served from. No side effects."""
    maker = _stamp(identity)
    src = _readable(path)
    ext = src.suffix.lower()
    if ext in IMAGE_EXT:
        home, route, kind = IMAGES_DIR, "/api/images/file/", "picture"
    elif ext in VIDEO_EXT - {".mkv"}:
        home, route, kind = VIDEOS_DIR, "/api/videos/file/", "video"
    elif ext in AUDIO_EXT:
        home, route, kind = _voice_dir(), AUDIO_ROUTE, "audio"
    else:
        raise StudioRefused(f"studio_publish hands over pictures, videos and audio; {src.name} is none of those.")
    if _inside(src, _private_roots()):
        raise StudioRefused("That file lives in one of the owner's private doors (the coloring drawer, the "
                            "sticker book, the lyrics shelf, or a personal photo folder in ANAM_PRIVATE_PICTURES), "
                            "and a published link is open to anyone who has it.")
    if kind == "audio":
        return _audio_plan(maker, src, home, name)
    if _inside(src, [home]) and src.parent.resolve() == Path(home).resolve():
        dest, copy = src, False
    else:
        slug = film_door._slug(name) or film_door._slug(src.stem)
        dest = Path(home) / f"{maker.lower()}_{datetime.now().strftime('%Y%m%d')}_{_unguessable()}_{slug}{ext}"
        copy = True
        if dest.exists():
            raise StudioRefused(f"{dest.name} already exists, and the studio never overwrites. Try again.")
    return {"made_by": maker, "source": str(src), "dest": str(dest), "copy": copy, "kind": kind,
            "route": route + dest.name, "bytes": src.stat().st_size}


def _audio_plan(maker: str, src: Path, home: Path, name: str) -> dict:
    if src.name.lower().startswith("song.heard") or _inside(src, _owner_audio_roots()):
        raise StudioRefused("That sound is the owner's, not yours to hand on: their voice memos, the songs in their Music "
                            "folder and the song caches (their songs' stems, the ear's song.heard hints) stay "
                            "with them, because a published link is open to anyone who has it. Your own mix, "
                            "voice take or stem in your work folder can go.")
    ext = src.suffix.lower()
    if ext == ".mp3" and not _plays_as_mp3(src):
        raise StudioRefused(f"{src.name} doesn't start like an mp3 (or is under 1 KB), and the audio link "
                            f"only serves real mp3s. Nothing was copied.")
    in_place = (src.parent.resolve() == home.resolve() and ext == ".mp3"
                and re.fullmatch(r"[A-Za-z0-9-]+", src.stem) is not None)
    if in_place:
        dest = src
    else:
        # The route keeps only letters, digits and '-', so the house name uses '-' here.
        slug = (film_door._slug(name) or film_door._slug(src.stem) or "audio").replace("_", "-")
        dest = home / f"{maker.lower()}-{datetime.now().strftime('%Y%m%d')}-{_unguessable()}-{slug}.mp3"
        if dest.exists():
            raise StudioRefused(f"{dest.name} already exists, and the studio never overwrites. Give it a new name.")
    return {"made_by": maker, "source": str(src), "dest": str(dest), "copy": not in_place, "kind": "audio",
            "convert": ext != ".mp3", "route": AUDIO_ROUTE + dest.stem, "bytes": src.stat().st_size}


def _to_mp3(src: Path, dest: Path) -> None:
    _unused(dest)
    proc = _run(["ffmpeg", "-hide_banner", "-nostats", "-n", "-i", str(src), "-vn", "-c:a", "libmp3lame",
                 "-b:a", AUDIO_PUBLISH_BITRATE, "-ar", "44100", str(dest)], timeout=900)
    if proc.returncode != 0 or not dest.is_file():
        dest.unlink(missing_ok=True)
        raise StudioRefused(f"ffmpeg couldn't make an mp3 of {src.name} (the audio link serves mp3 only): "
                            f"{(proc.stderr or '').strip()[-300:] or 'no message'}")


async def studio_publish(identity: str, path: str, caption: str = "", to: str = "", remember: bool = False,
                         name: str = "", transcript: str = "", *, _gateway=None, _check=None,
                         _convert=None) -> dict:
    import asyncio
    plan = publish_plan(identity, path, name=name)
    dest = Path(plan["dest"])
    # Every argument is checked BEFORE anything is copied into the public folder, so a wrong
    # to= is refused before the file is published.
    target = str(to or "").strip().lower()
    where = file_tool = text_tool = None
    if target:
        if target in PUBLISH_TO_OWNER:
            from config import ALLOWED_DISCORD_USER_IDS
            if not ALLOWED_DISCORD_USER_IDS:
                raise StudioRefused("The owner's Discord id isn't configured, so I can't DM it. Nothing was published; "
                                    "call again with to blank for just the link.")
            where = {"user_id": str(ALLOWED_DISCORD_USER_IDS[0])}
            file_tool, text_tool = "discord_send_dm_file", "discord_send_dm"
        elif re.fullmatch(r"\d{15,22}", target):
            where = {"channel_id": target}
            file_tool, text_tool = "discord_send_file", "discord_send_message"
        else:
            raise StudioRefused("to should be 'dm' (the owner's DMs), a Discord channel id, or blank for just the link. "
                                "Nothing was published.")
        if not PUBLIC_BASE_URL:
            raise StudioRefused("ANAM_PUBLIC_URL isn't set, so Discord couldn't fetch the file. "
                                "Nothing was published or sent.")
    if plan.get("convert"):
        await asyncio.to_thread(_convert or _to_mp3, Path(plan["source"]), dest)
    elif plan["copy"]:
        dest.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(shutil.copy2, plan["source"], dest)
    plan["bytes"] = dest.stat().st_size
    local = LOCAL_BASE + plan["route"]
    code = await (_check or _url_status)(local)
    if code != 200:
        raise StudioRefused(f"The file is at {dest}, but its link answered {code} instead of 200, "
                            f"so nothing was sent. Check that Anam is running.")
    url = (PUBLIC_BASE_URL or LOCAL_BASE) + plan["route"]
    out = {"ok": True, "path": str(dest), "url": url, "kind": plan["kind"], "link_checked": True, "sent": False}
    if plan["kind"] == "video":
        out["note"] = f"media_tidy copies videos in {VIDEOS_DIR} to {PACK_VIDEOS_DIR} within 15 minutes."
    elif plan["kind"] == "audio":
        out["note"] = (("Made an mp3 of it first: the audio link serves mp3 only. " if plan.get("convert") else "")
                       + "The link serves it from data/voice by its exact name. That is a hand-over, not a "
                       "keeping place: keep a voice piece in the voice vault (ANAM_VOICE_VAULT_DIR), and a "
                       "finished song in the shared songs folder (ANAM_PACK_SONGS).")
    gateway = _gateway or _gateway_invoke
    if target:
        if plan["bytes"] > DISCORD_ATTACH_LIMIT:
            reply = await gateway(plan["made_by"], text_tool,
                                  {**where, "content": (caption + "\n" if caption else "") + url})
            out["sent_as"] = "link (too big to attach)"
        else:
            reply = await gateway(plan["made_by"], file_tool,
                                  {**where, "file_url": url, "file_name": dest.name,
                                   **({"message": caption} if caption else {})})
            out["sent_as"] = "attachment"
        out["reply"] = _reply_text(reply)[:400]
        if reply.get("isError") or reply.get("status") == "running":
            raise StudioRefused(f"The file is published at {url}, but Discord did not confirm the send: "
                                f"{out['reply'] or reply}")
        out["sent"] = True
    if remember and plan["kind"] == "audio":
        if not str(transcript or "").strip() or not str(caption or "").strip():
            out["remembered"] = ("not stored: remembering audio needs transcript= (the words as spoken, from "
                                 "your script) and a caption that says what it is. None is ever invented.")
        else:
            reply = await gateway(plan["made_by"], "mind_store_audio",
                                  {"path": url, "transcript": str(transcript).strip(), "description": caption,
                                   "source": "studio_publish"})
            out["remembered"] = not reply.get("isError")
    elif remember:
        if plan["kind"] != "picture" or not str(caption or "").strip():
            out["remembered"] = "not stored: remember needs a picture and a caption that says what it is"
        else:
            reply = await gateway(plan["made_by"], "mind_store_image",
                                  {"url": url, "description": caption, "source": "studio_publish"})
            out["remembered"] = not reply.get("isError")
    out["next_step"] = ("Sent." if out["sent"] else "Published, not sent. Put the url in your reply, "
                        "or call again with to='dm'.")
    return out


def _reply_text(reply: dict) -> str:
    return " ".join(str(b.get("text", "")) for b in reply.get("content", []) if isinstance(b, dict)).strip()


async def _url_status(url: str) -> int:
    import httpx
    try:
        async with httpx.AsyncClient(timeout=20, trust_env=False) as client:
            async with client.stream("GET", url) as resp:
                return resp.status_code
    except httpx.HTTPError:
        return 0


async def _gateway_invoke(identity: str, tool: str, arguments: dict, timeout: float = 70) -> dict:
    import httpx
    from dotenv import dotenv_values
    key = os.getenv("ANAM_API_KEY") or dotenv_values(ROOT / ".env").get("ANAM_API_KEY") or ""
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
        resp = await client.post(LOCAL_BASE + "/api/tool-gateway",
                                 headers={"Authorization": "Bearer " + key},
                                 json={"operation": "invoke", "tool": tool, "arguments": arguments,
                                       "identity": identity})
    if resp.is_error:
        return {"isError": True, "content": [{"type": "text", "text": f"gateway answered {resp.status_code}"}]}
    return resp.json()


# ── media_save: keep a made file before its link expires ───────────────────
# text_to_dialogue / text_to_speech hand back a link that dies in 7 days, and Discord attachment
# links expire too. This is that download, on the house machine, so it
# is built as a server-side fetch that can only ever reach these hosts (exact names, no suffixes):
SAVE_HOSTS = {
    # ElevenLabs' own content host: the content_url / master_url that creative_get_flow_run_status
    # returns (signed links under /database/workspace/.../content_generation/).
    "elevenlabsusercontent.com": "ElevenLabs' content links",
    "cdn.discordapp.com": "Discord attachments",
    "media.discordapp.net": "Discord attachments",
}
# ...plus, added at call time, the house's own public origin (config.PUBLIC_BASE_URL) and, if you
# run one, your own text-to-speech worker that serves made mp3s by a random key
# (ANAM_TTS_WORKER_HOST, an exact host name such as tts.example.com).
SAVE_MAX_BYTES = 200 * 1024 * 1024
SAVE_TIMEOUT_S = 300
SAVE_MAX_HOPS = 5
SAVE_KINDS = ("audio", "video", "picture")
_TOKENISH = re.compile(r"[A-Za-z0-9_-]{20,}|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F-]{20,}")


def _save_hosts() -> dict:
    hosts = dict(SAVE_HOSTS)
    from urllib.parse import urlsplit
    own = (urlsplit(PUBLIC_BASE_URL).hostname or "").lower() if PUBLIC_BASE_URL else ""
    if own:
        hosts[own] = "the house's own public links"
    worker = os.getenv("ANAM_TTS_WORKER_HOST", "").strip().lower().rstrip(".")
    if worker:
        hosts[worker] = "your text-to-speech worker"
    return hosts


def _allowed_sentence() -> str:
    return ("media_save fetches only https links from " + ", ".join(sorted(_save_hosts())) +
            " (ElevenLabs' content links, Discord attachments, the house's own public links and any "
            "text-to-speech worker set in ANAM_TTS_WORKER_HOST).")


def _url_file_name(url: str) -> str:
    from urllib.parse import unquote, urlsplit
    last = unquote(urlsplit(url).path.rsplit("/", 1)[-1])[:120]
    stem = Path(last).stem
    if not stem or _TOKENISH.fullmatch(stem):
        return ""
    return last


def _shown(url: str) -> str:
    """Host and file name only: never the query string (Discord and ElevenLabs links carry signed
    tokens) and never a random key that IS the capability (the worker's /audio/<key>)."""
    from urllib.parse import urlsplit
    try:
        host = (urlsplit(url).hostname or "?").lower()
    except ValueError:
        host = "?"
    return f"{host} ({_url_file_name(url) or 'its file'})"


def _check_save_url(url: str) -> tuple[str, str]:
    """Refuse anything that is not https to an allowed host. Returns (host, url)."""
    import ipaddress
    from urllib.parse import urlsplit
    raw = str(url or "").strip()
    if not raw:
        raise StudioRefused("Give the link to save.")
    try:
        parts = urlsplit(raw)
        host = (parts.hostname or "").lower().rstrip(".")
        port = parts.port
    except ValueError:
        raise StudioRefused("That link doesn't parse. " + _allowed_sentence()) from None
    if parts.scheme.lower() != "https":
        raise StudioRefused("Only https links can be saved. " + _allowed_sentence())
    if "@" in parts.netloc or parts.username or parts.password:
        raise StudioRefused("That link carries a user name or password before its host, and those are never "
                            "fetched. " + _allowed_sentence())
    if port not in (None, 443):
        raise StudioRefused(f"Links to {host} on port {port} are not fetched. " + _allowed_sentence())
    try:
        ipaddress.ip_address(host.strip("[]"))
        is_ip = True
    except ValueError:
        is_ip = False
    if is_ip:
        raise StudioRefused("Links to a bare IP address are never fetched. " + _allowed_sentence())
    if host not in _save_hosts():
        raise StudioRefused(f"{host or 'That host'} isn't one media_save fetches from. " + _allowed_sentence())
    return host, raw


def _resolve_public(host: str) -> list[str]:
    """Every address the host resolves to must be a public one: this fetch runs on the house machine."""
    import ipaddress
    import socket
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        raise StudioRefused(f"{host} didn't resolve, so nothing was fetched.") from None
    addrs = sorted({info[4][0] for info in infos})
    for a in addrs:
        ip = ipaddress.ip_address(a.split("%")[0])
        mapped = getattr(ip, "ipv4_mapped", None)
        ip = mapped or ip
        if not ip.is_global or ip.is_multicast:
            raise StudioRefused(f"{host} resolves to a private or local address on this machine, so nothing "
                                f"was fetched.")
    if not addrs:
        raise StudioRefused(f"{host} didn't resolve, so nothing was fetched.")
    return addrs


def sniff_media(head: bytes) -> tuple[str, str] | None:
    """(kind, ext) from a file's first bytes, or None. Only audio, video and pictures pass:
    HTML, scripts, archives and programs never match."""
    h = bytes(head[:64])
    if h.startswith(b"ID3") or (len(h) > 1 and h[0] == 0xFF and (h[1] & 0xE0) == 0xE0):
        return "audio", ".mp3"
    if h.startswith(b"OggS"):
        return "audio", ".ogg"
    if h.startswith(b"fLaC"):
        return "audio", ".flac"
    if h[:4] == b"RIFF" and h[8:12] == b"WAVE":
        return "audio", ".wav"
    if h[:4] == b"RIFF" and h[8:12] == b"WEBP":
        return "picture", ".webp"
    if h[4:8] == b"ftyp":
        brand = h[8:12]
        if brand in (b"M4A ", b"M4B "):
            return "audio", ".m4a"
        if brand == b"qt  ":
            return "video", ".mov"
        if brand in (b"heic", b"heix", b"mif1", b"msf1", b"avif", b"avis"):
            return None          # HEIC / AVIF stills: no studio tool reads them yet
        return "video", ".mp4"
    if h.startswith(b"\x1a\x45\xdf\xa3"):
        return "video", ".webm" if b"webm" in h else ".mkv"
    if h.startswith(b"\x89PNG\r\n\x1a\n"):
        return "picture", ".png"
    if h.startswith(b"\xff\xd8\xff"):
        return "picture", ".jpg"
    if h.startswith((b"GIF87a", b"GIF89a")):
        return "picture", ".gif"
    return None


_REFUSED_TYPES = ("text/", "application/javascript", "application/x-javascript", "application/json",
                  "application/zip", "application/x-msdownload", "application/x-dosexec",
                  "application/x-7z", "application/x-rar", "application/gzip", "application/x-tar",
                  "application/xhtml", "application/xml", "image/svg")
SAVE_NEXT_STEP = {
    "audio": ("Hear it: music_hear(path). Then drama_mix(voices=[path, ...]) to mix it with other takes and a "
              "bed, voice_trim(path) to cut its dead air, or studio_publish(path) to hand it to the owner."),
    "video": ("See it: film_look(what=path). Then video_cut to trim, join or swap its sound, or "
              "studio_publish(path) to hand it to the owner."),
    "picture": ("See it: look(what=path). Then picture_finish(images=[path], do=...) to resize, crop or make a "
                "sticker, picture_grade to grade it, or studio_publish(path) to hand it on."),
}


def _free_name(folder: Path, stem: str, ext: str) -> Path:
    dest = folder / f"{stem}{ext}"
    n = 2
    while dest.exists():
        dest = folder / f"{stem}_{n}{ext}"
        n += 1
    return dest


async def media_save(identity: str, url: str, name: str = "", kind: str = "", *,
                     _transport=None, _resolve=None) -> dict:
    """Download one made media file from an allowed link into data/studio/work/<maker>/saved/."""
    import asyncio
    import httpx
    from urllib.parse import urljoin
    maker = _stamp(identity)
    want = str(kind or "").strip().lower()
    if want and want not in SAVE_KINDS:
        raise StudioRefused("kind is audio, video or picture (or blank to take what the file is).")
    resolve = _resolve or _resolve_public
    folder = _work_dir(maker) / "saved"
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / f".saving-{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.part"
    host, current = _check_save_url(url)
    first_shown = _shown(current)
    deadline = time.monotonic() + SAVE_TIMEOUT_S
    timeout = httpx.Timeout(30.0, connect=10.0)
    try:
        async with httpx.AsyncClient(transport=_transport, follow_redirects=False, trust_env=False,
                                     timeout=timeout) as client:
            for _hop in range(SAVE_MAX_HOPS + 1):
                await asyncio.to_thread(resolve, host)
                async with client.stream("GET", current) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        nxt = urljoin(current, resp.headers.get("location", ""))
                        try:
                            host, current = _check_save_url(nxt)
                        except StudioRefused as exc:
                            raise StudioRefused(f"{first_shown} sent me on to another place, and I stopped "
                                                f"there: {exc}") from None
                        continue
                    if resp.status_code != 200:
                        raise StudioRefused(f"{_shown(current)} answered {resp.status_code}, so nothing was "
                                            f"saved (an ElevenLabs link lives 7 days, a Discord one about a day).")
                    ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
                    if ctype.startswith(_REFUSED_TYPES):
                        raise StudioRefused(f"{_shown(current)} sent {ctype}, not a sound, film or picture. "
                                            f"Nothing was saved.")
                    length = resp.headers.get("content-length", "")
                    if length.isdigit() and int(length) > SAVE_MAX_BYTES:
                        raise StudioRefused(f"That file is {int(length) / 1_048_576:.0f} MB; media_save keeps "
                                            f"files up to {SAVE_MAX_BYTES // 1_048_576} MB.")
                    got, head, sniffed = 0, b"", None
                    with part.open("xb") as fh:
                        async for chunk in resp.aiter_bytes():
                            got += len(chunk)
                            if got > SAVE_MAX_BYTES:
                                raise StudioRefused(f"That file ran past {SAVE_MAX_BYTES // 1_048_576} MB while "
                                                    f"downloading, so it was stopped and nothing was kept.")
                            if time.monotonic() > deadline:
                                raise StudioRefused(f"Saving took longer than {SAVE_TIMEOUT_S} s, so it was "
                                                    f"stopped and nothing was kept.")
                            if sniffed is None:
                                head += chunk
                                if len(head) >= 16:
                                    sniffed = sniff_media(head)
                                    if sniffed is None:
                                        raise StudioRefused(f"{_shown(current)} isn't a sound, film or picture "
                                                            f"(its first bytes are not any media file), so "
                                                            f"nothing was saved.")
                            fh.write(chunk)
                    if sniffed is None:
                        sniffed = sniff_media(head)
                        if sniffed is None:
                            raise StudioRefused(f"{_shown(current)} isn't a sound, film or picture, so nothing "
                                                f"was saved.")
                    break
            else:
                raise StudioRefused(f"{first_shown} redirected more than {SAVE_MAX_HOPS} times; nothing was saved.")
    except httpx.HTTPError as exc:
        part.unlink(missing_ok=True)
        # Never str(exc): httpx puts the whole URL, signature and all, into its messages.
        raise StudioRefused(f"Couldn't fetch {first_shown}: {type(exc).__name__}. Nothing was saved.") from None
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    got_kind, ext = sniffed
    if want and want != got_kind:
        part.unlink(missing_ok=True)
        raise StudioRefused(f"You asked for {want}, and {first_shown} is {got_kind}. Nothing was kept.")
    stem = film_door._slug(name) or film_door._slug(Path(_url_file_name(current)).stem) or f"saved_{got_kind}"
    dest = _free_name(folder, stem, ext)
    part.rename(dest)
    out = {"ok": True, "path": str(dest), "kind": got_kind, "bytes": dest.stat().st_size,
           "from": _shown(current)}
    if got_kind in ("audio", "video"):
        out["seconds"] = _seconds(dest)
    out["next_step"] = SAVE_NEXT_STEP[got_kind]
    return out


# ── the finishing doors: house scripts, as tools ───────────────────────────
# Each wraps a script that already exists and is already tested (tools/*.py, the optional
# verse and pronunciation scanners, the 2D puppet kit's take.js). This file only chooses the right interpreter, keeps the
# output inside the maker's work folder, and turns the result into something to look at.

IMGUTILS_PY = Path(os.getenv("ANAM_IMGUTILS_PY") or _venv_program("imgutils", "python"))
# Optional scripts of your own, each off until its path is set in .env:
#   ANAM_PORTRAIT_METER  compares a portrait with reference sheets: <image> --who <name> --json
#                        [--anchors a,b] [--faces], printing one JSON object.
#   ANAM_VERSE_SCANNER   syllables, stress and rhyme: --file <sheet> [--ends], or --rhyme <a> <b>.
#   ANAM_SAY_SCANNER     pronunciation flags for a lyric sheet: <sheet>.
PORTRAIT_METER = os.getenv("ANAM_PORTRAIT_METER", "").strip()
VERSE_SCANNER = os.getenv("ANAM_VERSE_SCANNER", "").strip()
SAY_SCANNER = os.getenv("ANAM_SAY_SCANNER", "").strip()
SKILLS: Path = Path.home() / ".claude" / "skills"
FIGURE_KIT = Path(os.getenv("ANAM_FIGURE_KIT") or (TOOLS_HOME / "figure-kit"))
TOOLS: Path = ROOT / "tools"
FINISH_DOES = ("resize", "crop", "sticker", "sticker_sheet", "upscale")
SHEET_PAGES = ("letter", "a4")             # picture_finish sticker_sheet's page
PRINT_KINDS = ("book", "comic")            # print_make's kind
COMMAND_LIMIT_S = 3600


def _script(cmd: list[str], timeout: int = 900, cwd: str | None = None) -> str:
    """Run one house script, return what it printed, or refuse with its own last words."""
    proc = _run(cmd, timeout=timeout, cwd=cwd)
    if proc.returncode != 0:
        said = (proc.stderr or proc.stdout or "").strip()[-600:]
        script = next((Path(c).name for c in cmd if str(c).endswith((".py", ".js"))), Path(cmd[0]).name)
        raise StudioRefused(f"{script} stopped: {said or 'no message'}")
    return proc.stdout or ""


def _last_json(text: str):
    """The JSON object a script printed (they print one, sometimes with a note after it)."""
    start = text.find("{")
    if start < 0:
        start = text.find("[")
    if start < 0:
        return None
    decoder = json.JSONDecoder()
    try:
        return decoder.raw_decode(text[start:])[0]
    except ValueError:
        return None


def _out_folder(maker: str, kind: str, name: str) -> Path:
    slug = film_door._slug(name) or datetime.now().strftime("%Y%m%d_%H%M%S")
    folder = _work_dir(maker) / kind / slug
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _box(text, width: int, height: int) -> tuple[int, int, int, int]:
    """'left,top,right,bottom' in pixels, or 0-1 fractions."""
    try:
        nums = [float(x) for x in re.split(r"[,\s]+", str(text).strip()) if x]
    except ValueError:
        nums = []
    if len(nums) != 4:
        raise StudioRefused("crop needs box='left,top,right,bottom' in pixels or 0-1 fractions.")
    if all(0 <= n <= 1 for n in nums):
        nums = [nums[0] * width, nums[1] * height, nums[2] * width, nums[3] * height]
    left, top, right, bottom = (int(round(n)) for n in nums)
    if not (0 <= left < right <= width and 0 <= top < bottom <= height):
        raise StudioRefused(f"That crop box doesn't fit inside a {width}x{height} picture.")
    return left, top, right, bottom


def picture_finish(identity: str, images, do: str, options: dict | None = None, *, _spawn=None) -> dict:
    maker = _stamp(identity)
    do = str(do or "").strip().lower().replace("-", "_")
    options = dict(options or {})
    if do not in FINISH_DOES:
        raise StudioRefused(f"do should be one of {', '.join(FINISH_DOES)}, not '{do}'.")
    if isinstance(images, str):
        images = [images]
    sources = [_readable(p, "picture") for p in (images or [])]
    if not sources:
        raise StudioRefused("Name the picture(s) in images.")
    for s in sources:
        if s.suffix.lower() not in IMAGE_EXT:
            raise StudioRefused(f"{s.name} isn't a picture.")
    name = str(options.get("name") or sources[0].stem)

    if do in ("resize", "crop"):
        from PIL import Image
        if len(sources) != 1:
            raise StudioRefused(f"{do} takes one picture.")
        with Image.open(sources[0]) as im:
            im.load()
            if do == "crop":
                out_im = im.crop(_box(options.get("box"), im.width, im.height))
            else:
                longest = int(_opt_number(options, "longest", 16, 12000) or 0)
                if not longest:
                    raise StudioRefused("resize needs options {longest: <pixels on the longest side>}.")
                scale = longest / max(im.width, im.height)
                out_im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.LANCZOS)
            out = _unused(_work_dir(maker) / f"{film_door._slug(name)}_{do}{sources[0].suffix.lower()}")
            out_im.save(out)
        return {"ok": True, "path": str(out), "width": out_im.width, "height": out_im.height,
                "next_step": f"look('{out}') to see it. The original is untouched."}

    if do == "upscale":
        if len(sources) != 1:
            raise StudioRefused("upscale takes one picture.")
        if not MEDIA_PY.is_file():
            raise StudioRefused(f"The media venv isn't at {MEDIA_PY}, so nothing can be upscaled here.")
        passes = int(_opt_number(options, "passes", 1, 2) or 1)
        out = _unused(_work_dir(maker) / f"{film_door._slug(name)}_x{2 ** passes}.png")
        cmd = [str(MEDIA_PY), "-I", "-X", "utf8", str(TOOLS / "upscale.py"), str(sources[0]),
               "--out", str(out), "--passes", str(passes)]
        width_in = _opt_number(options, "print_width_in", 0.5, 100)
        if width_in:
            cmd += ["--dpi-width-in", f"{width_in:g}"]
        job_id, stamp = film_door._new_job_id(maker)
        job = {"job_id": job_id, "kind": "command", "made_by": maker, "title": f"upscale {sources[0].name}",
               "label": "upscale", "steps": [{"cmd": cmd, "cwd": str(ROOT)}], "out": str(out), "heavy": True,
               "status": "queued", "created_at": stamp.isoformat(timespec="seconds"), "limit_s": COMMAND_LIMIT_S,
               "note": "About 9 minutes for a poster at 2x, on CPU. The model is CC-BY-NC-SA: for personal use, "
                       "never for anything sold. Compare faces and text at full size with look() when it lands."}
        return film_door._hand_off(job, _spawn or _spawn_runner)

    folder = _out_folder(maker, "stickers", name)
    flags = []
    for opt, flag in (("border_mm", "--border-mm"), ("art_mm", "--art-mm")):
        n = _opt_number(options, opt, 0, 400)
        if n is not None and (do == "sticker_sheet" or opt == "border_mm"):
            flags += [flag, f"{n:g}"]
    for opt in ("cutout", "merge"):
        if options.get(opt):
            flags.append(f"--{opt}")
    if do == "sticker":
        if len(sources) != 1:
            raise StudioRefused("sticker takes one picture; use sticker_sheet for several.")
        said = _script([sys.executable, "-X", "utf8", str(TOOLS / "sticker_cut.py"), str(sources[0]), str(folder),
                        "--name", film_door._slug(name), *flags])
    else:
        page = str(options.get("page") or "letter").lower()
        if page not in SHEET_PAGES:
            raise StudioRefused("page should be letter or a4.")
        said = _script([sys.executable, "-X", "utf8", str(TOOLS / "sticker_sheet.py"), str(folder),
                        *[str(s) for s in sources], "--name", film_door._slug(name), "--page", page, *flags])
    files = sorted(str(p) for p in folder.iterdir() if p.is_file())
    previews = [f for f in files if f.endswith("_preview.png")]
    return {"ok": True, "folder": str(folder), "files": files, "report": _last_json(said),
            "look_hint": previews[0] if previews else "",
            "next_step": "LOOK at the preview before calling it done: a cutout can eat small details. "
                         "The *_sticker.png or *_p1.png is the file to print; the .svg is the cut line."}


def print_make(identity: str, kind: str, source: str, name: str = "", options: dict | None = None,
               made_for: str = "") -> dict:
    maker = _stamp(identity)
    kind = str(kind or "").strip().lower()
    options = dict(options or {})
    src = _readable(source, "source file")
    slug = film_door._slug(name or src.stem)
    if kind == "comic":
        if src.suffix.lower() != ".json":
            raise StudioRefused("A comic needs its script as a .json file (panels, balloons, captions).")
        out = _unused(_out_folder(maker, "comics", slug) / f"{slug}.png")
        said = _script([sys.executable, "-X", "utf8", str(TOOLS / "comic_letter.py"), str(src), str(out)])
        return {"ok": True, "path": str(out), "said": said.strip()[-200:],
                "next_step": f"look('{out}'). Balloons stay editable: change the script and make it again under a new name."}
    if kind not in PRINT_KINDS:      # comic has returned above, so this leaves book
        raise StudioRefused("kind should be book (a document to PDF) or comic (a lettered page).")
    if src.suffix.lower() not in (".html", ".htm", ".md"):
        raise StudioRefused("A book prints from an .html or .md document we wrote.")
    folder = _out_folder(maker, "print", slug)
    if any(folder.glob(f"{slug}_*.pdf")):
        raise StudioRefused(f"{folder} already holds a {slug} book, and the studio never overwrites. Give it a new name.")
    size = str(options.get("size") or "5.5in,8.5in")
    bleed = str(options.get("bleed") or "3mm")
    if not re.fullmatch(r"[\d.]+(in|mm|cm|pt),[\d.]+(in|mm|cm|pt)", size) or not re.fullmatch(r"[\d.]+(in|mm|cm|pt)", bleed):
        raise StudioRefused("size looks like '5.5in,8.5in' and bleed like '3mm'.")
    cmd = [sys.executable, "-X", "utf8", str(TOOLS / "print_book.py"), str(src), str(folder), "--name", slug,
           "--size", size, "--bleed", bleed, "--made-by", maker]
    if options.get("booklet"):
        cmd.append("--booklet")
    if options.get("draft"):
        cmd.append("--draft")
    if str(made_for or "").strip():
        cmd += ["--made-for", str(made_for).strip()[:40]]
    said = _script(cmd, timeout=1500)
    files = sorted(str(p) for p in folder.iterdir() if p.is_file())
    pages = [f for f in files if re.search(r"_p\d+\.png$", f)]
    warnings = [l.strip() for l in said.splitlines() if l.startswith("WARNING")]
    return {"ok": True, "folder": str(folder), "files": files, "look_hint": pages[0] if pages else "",
            "warnings": warnings,
            "next_step": "LOOK at the page pictures, then read the preflight .json (bleed, fonts, lowest image dpi). "
                         "_press.pdf is for a shop, _read.pdf for a screen, _booklet.pdf prints double sided, flip on the short edge."}


def portrait_meter(identity: str, image: str, who: str, anchors: str = "", faces: bool = False) -> dict:
    _stamp(identity)
    src = _readable(image, "picture")
    name = str(who or "").strip().lower()
    if not re.fullmatch(r"[a-z]{2,20}", name):
        raise StudioRefused("who should be the one name the picture is meant to be (claude, owner, juniper...).")
    meter = Path(PORTRAIT_METER) if PORTRAIT_METER else None
    if meter is None or not meter.is_file():
        raise StudioRefused("No portrait meter is set up here (ANAM_PORTRAIT_METER names the script, and it needs "
                            "your own reference sheets to compare against). Look at the picture yourself instead.")
    if not IMGUTILS_PY.is_file():
        raise StudioRefused(f"The meter's venv isn't at {IMGUTILS_PY}.")
    cmd = [str(IMGUTILS_PY), "-X", "utf8", str(meter), str(src), "--who", name, "--json"]
    tags = ",".join(t.strip() for t in str(anchors or "").split(",") if re.fullmatch(r"[\w \-()]{1,40}", t.strip()))
    if tags:
        cmd += ["--anchors", tags]
    if faces:
        cmd.append("--faces")
    results = _last_json(_script(cmd, timeout=900))
    return {"ok": True, "picture": str(src), "who": name, "results": results,
            "next_step": "The meter measures likeness to the reference sheets; it does not judge the picture. "
                         "A far distance or a MISSING anchor means crop in and look yourself before it goes to anyone."}


def words_check(identity: str, text: str, kind: str = "scan") -> dict:
    maker = _stamp(identity)
    kind = plain_word(kind, "scan")
    body = str(text or "").strip()
    if not body:
        raise StudioRefused("Give the line(s) to check in text.")
    # Every argument is checked before the scratch folder is made, so a wrong kind
    # leaves no empty words\ folder behind.
    if kind not in WORDS_NEXT_STEP:
        raise StudioRefused("kind should be scan (stress and syllables), ends (rhyme scheme), "
                            "rhyme (two words) or say (will Suno pronounce it right).")
    if kind == "rhyme" and len(re.findall(r"[A-Za-z'’-]+", body)) != 2:
        raise StudioRefused("rhyme takes exactly two words, like 'river, shiver'.")
    scan_py = Path(VERSE_SCANNER) if VERSE_SCANNER else None
    say_py = Path(SAY_SCANNER) if SAY_SCANNER else None
    needed, setting = (say_py, "ANAM_SAY_SCANNER") if kind == "say" else (scan_py, "ANAM_VERSE_SCANNER")
    if needed is None:
        raise StudioRefused(f"No scanner is set up for kind={kind}: set {setting} in .env to the script's path.")
    sheet = WORK / maker.lower() / "words" / f"check_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.txt"
    if kind != "rhyme":                    # rhyme passes its two words on the command line
        sheet.parent.mkdir(parents=True, exist_ok=True)
    try:
        if kind == "rhyme":
            pair = re.findall(r"[A-Za-z'\u2019-]+", body)
            if len(pair) != 2:
                raise StudioRefused("rhyme takes exactly two words, like 'river, shiver'.")
            said = _script([sys.executable, "-I", "-X", "utf8", str(scan_py), "--rhyme", *pair], timeout=120)
        elif kind in ("scan", "ends"):
            sheet.write_text(body + "\n", encoding="utf-8")
            extra = ["--ends"] if kind == "ends" else []
            said = _script([sys.executable, "-I", "-X", "utf8", str(scan_py), *extra, "--file", str(sheet)], timeout=120)
        elif kind == "say":
            # A companion's lines usually carry no [Section] line, and the scanner reads only lines under
            # one (plain lines would come back "ok" with "No lyric lines found"). Untagged
            # text is read as one verse, and the line numbers are given back as the caller's own.
            wrapped = not any(_SECTION_LINE.fullmatch(l.strip()) or l.strip().lower().startswith("## lyrics")
                              for l in body.splitlines())
            sheet.write_text(("[Verse]\n" if wrapped else "") + body + "\n", encoding="utf-8")
            proc = _run([sys.executable, "-X", "utf8", str(say_py), str(sheet)], timeout=120)
            said = (proc.stdout or "") + (proc.stderr or "")     # it exits non-zero when it finds flags
            if wrapped:
                said = re.sub(r"\bL(\d+) \[Verse\]:", lambda m: f"L{int(m.group(1)) - 1}:", said)
        else:
            raise StudioRefused("kind should be scan (stress and syllables), ends (rhyme scheme), "
                                "rhyme (two words) or say (will Suno pronounce it right).")
    finally:
        sheet.unlink(missing_ok=True)
    return {"ok": True, "kind": kind, "result": said.strip()[:12000], "next_step": WORDS_NEXT_STEP[kind]}


_SECTION_LINE = re.compile(r"\[([^\]]+)\]")
WORDS_NEXT_STEP = {
    "scan": "A one-syllable word shows ? because your ear decides its stress. The scanner reports; you choose.",
    "ends": ("The letters are the rhyme scheme by sound, as the dictionary hears the line ends. A slant "
             "rhyme can still sing: you choose whether it is close enough."),
    "rhyme": ("That is what the dictionary says the two words share. A near rhyme can still land when "
              "sung; you choose."),
    "say": ("Every flag is a candidate, not a verdict. Read the line aloud, then respell a word the way "
            "Suno should sing it (red for past-tense read), write a number out, or leave it be."),
}


def figure_take(identity: str, take_json: str, only: str = "", out_name: str = "", *, _spawn=None) -> dict:
    """The 2D puppet kit: one take of a puppet, frames then an mp4, as a house-held job."""
    maker = _stamp(identity)
    src = _readable(take_json, "take timeline")
    if src.suffix.lower() != ".json":
        raise StudioRefused("A take is a timeline .json (fork, psd, bones, fps, frames...).")
    if not (FIGURE_KIT / "take.js").is_file():
        raise StudioRefused(f"take.js isn't at {FIGURE_KIT}.")
    if str(only or "").strip() and not re.fullmatch(r"\d+(,\d+)*", str(only).strip()):
        raise StudioRefused("only should be frame numbers like '0,50,100'.")
    try:
        fps = float(json.loads(src.read_text(encoding="utf-8")).get("fps") or 30)
    except (ValueError, OSError):
        raise StudioRefused(f"{src.name} isn't readable JSON.") from None
    slug = film_door._slug(out_name) or film_door._slug(src.stem)
    stamp_s = datetime.now().strftime("%Y%m%d_%H%M%S")
    frames = _work_dir(maker) / "takes" / f"{slug}_{stamp_s}"
    node = shutil.which("node") or "node"
    steps = [{"cmd": [node, "take.js", str(src), str(frames)] + ([str(only).strip()] if str(only or "").strip() else []),
              "cwd": str(FIGURE_KIT)}]
    out = ""
    if not str(only or "").strip():
        out = str(_unused(_work_dir(maker) / f"{slug}_{stamp_s}.mp4"))
        steps.append({"cmd": ["ffmpeg", "-v", "error", "-framerate", f"{fps:g}", "-i", str(frames / "%05d.jpg"),
                              "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", out], "cwd": str(ROOT)})
    job_id, stamp = film_door._new_job_id(maker)
    job = {"job_id": job_id, "kind": "command", "made_by": maker, "title": f"take {src.stem}", "label": "figure take",
           "steps": steps, "out": out, "frames_dir": str(frames), "heavy": False, "status": "queued",
           "created_at": stamp.isoformat(timespec="seconds"), "limit_s": COMMAND_LIMIT_S}
    return film_door._hand_off(job, _spawn or _spawn_runner)


def _run_step(cmd: list[str], cwd: str, log: Path, deadline: float) -> int:
    with open(log, "ab") as fh:
        fh.write(("\n[studio_hands] " + " ".join(cmd) + "\n").encode("utf-8", "replace"))
        fh.flush()
        proc = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT)
        try:
            return proc.wait(timeout=max(1, int(deadline - time.monotonic())))
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, check=False)
            else:
                proc.kill()
            return -9


def _run_command_job(job: dict, *, _step=None, _arm=None) -> dict:
    """A job that is just one or two commands (upscale, a puppet take): run, record, wake."""
    log = Path(job["log"])
    deadline = time.monotonic() + int(job.get("limit_s") or COMMAND_LIMIT_S)
    lock = _take_heavy_lock(job["job_id"], time.monotonic() + HEAVY_WAIT_S) if job.get("heavy") else None
    code = 0
    try:
        for step in job["steps"]:
            code = (_step or _run_step)(step["cmd"], step["cwd"], log, deadline)
            if code != 0:
                break
    finally:
        if lock:
            lock.unlink(missing_ok=True)
    out = Path(job["out"]) if job.get("out") else None
    frames = Path(job["frames_dir"]) if job.get("frames_dir") else None
    made = (out.is_file() and out.stat().st_size > 0) if out else bool(frames and any(frames.glob("*.jpg")))
    job["exit_code"] = code
    job["finished_at"] = film_door._now().isoformat(timespec="seconds")
    if code == 0 and made:
        job["status"] = "done"
        where = str(out) if out else str(frames)
        text = (f"[Studio hands] Your {job['label']} finished: {where} (job {job['job_id']}). "
                f"Look at it before it goes to anyone.")
    else:
        job["status"] = "failed"
        job["error"] = ("the time limit stopped it" if code == -9 else f"it exited {code}" if code
                        else "nothing came out")
        job["log_tail"] = film_door._tail(job["log"])
        text = (f"[Studio hands] Your {job['label']} did NOT finish (job {job['job_id']}): {job['error']}. "
                f"film_render_status has the log tail.")
    try:
        job["wake"] = (_arm or _arm_wake)(job["made_by"], text)
    except Exception as exc:
        job["wake"] = {"error": f"couldn't arm the wake timer: {exc}"}
    film_door._write_job(job)
    return job


# ── house hands: write a note, read a text ─────────────────────────────────

SKILL_EDITS_LOG: Path = DATA_DIR / "studio" / "skill_edits.jsonl"
NOTE_EXT = {".md", ".txt", ".jsonl", ".csv", ".html", ".htm", ".yml", ".yaml", ".lrc", ".json"}
READ_EXT = NOTE_EXT | {".py", ".js", ".mjs", ".ts", ".tsx", ".css", ".toml", ".log", ".srt", ".vtt", ".docx", ".ps1", ".svg"}


def _note_roots() -> list[Path]:
    return [VAULT_ROOT, *_extra_roots(), SKILLS, ROOT / "docs",
            ROOT / "programs", DATA_DIR / "studio", DATA_DIR / "films", DATA_DIR / "notes", DATA_DIR / "scratch"]


def _note_path(path_text: str, must_exist: bool) -> Path:
    raw = str(path_text or "").strip().strip('"')
    if not raw:
        raise StudioRefused("Name the file.")
    p = Path(raw).resolve()
    if not _inside(p, _note_roots()):
        raise StudioRefused(f"{p} is outside the folders this hand writes (the Vault, ANAM_STUDIO_ROOTS, skills, "
                            f"Anam's docs, programs and studio folders). Code and settings are edited with the Edit tool.")
    lowered = [part.lower() for part in p.parts]
    if p.suffix.lower() not in NOTE_EXT or p.name.startswith(".") or "prompts" in lowered:
        raise StudioRefused(f"{p.name} isn't a note this hand writes (it writes {', '.join(sorted(NOTE_EXT))}; "
                            f"never identity prompts, code or settings).")
    if must_exist and not p.is_file():
        raise StudioRefused(f"There is no file at {p}. Pass create=true to start it.")
    return p


def _one_backup(p: Path) -> str:
    """One backup per file, the newest: the older one goes first."""
    for old in p.parent.glob(p.name + ".bak-*"):
        old.unlink(missing_ok=True)
    backup = p.with_name(f"{p.name}.bak-{datetime.now().strftime('%Y-%m-%d')}")
    shutil.copy2(p, backup)
    return str(backup)


def note_write(identity: str, path: str, append: str = "", find: str = "", replace: str = "",
               create: bool = False) -> dict:
    maker = _stamp(identity)
    appending, editing = bool(str(append or "")), bool(str(find or ""))
    if appending == editing:
        raise StudioRefused("Give either append= (add to the end) or find= with replace= (change one place), not both.")
    p = _note_path(path, must_exist=not (create and appending))
    in_skills = _inside(p, [SKILLS])
    before = p.read_text(encoding="utf-8") if p.is_file() else ""
    if editing:
        count = before.count(find)
        if count == 0:
            raise StudioRefused(f"find= matched nothing in {p.name}; read_text shows the exact words, "
                                f"and case and spaces count.")
        if count != 1:
            raise StudioRefused(f"find= matched {count} places in {p.name}; it has to match exactly one. "
                                f"Copy a longer piece of the text.")
        after = before.replace(find, str(replace or ""))
    else:
        joiner = "" if not before or before.endswith("\n") else "\n"
        after = before + joiner + append + ("" if append.endswith("\n") else "\n")
    backup = _one_backup(p) if p.is_file() and (editing or in_skills) else ""
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="") as fh:
        fh.write(after)
    out = {"ok": True, "path": str(p), "action": "edit" if editing else "append",
           "chars_before": len(before), "chars_after": len(after), "backup": backup}
    if in_skills:
        SKILL_EDITS_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(SKILL_EDITS_LOG, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps({"when": film_door._now().isoformat(timespec="seconds"), "who": maker,
                                 "path": str(p), "action": out["action"], "chars_before": len(before),
                                 "chars_after": len(after), "backup": backup}, ensure_ascii=False) + "\n")
        out["note"] = (f"A shared skill changed. It is logged in {SKILL_EDITS_LOG} with your name, and the "
                       f"version before it is at {backup}.")
    return out


def _docx_text(p: Path) -> str:
    import zipfile
    with zipfile.ZipFile(p) as z:
        xml = z.read("word/document.xml").decode("utf-8", "replace")
    xml = re.sub(r"</w:p>", "\n", xml)
    return re.sub(r"<[^>]+>", "", xml)


def _html_text(html: str) -> str:
    import html as html_lib
    body = re.sub(r"(?is)<(script|style|head|svg)\b.*?</\1>", " ", html)
    body = re.sub(r"(?i)<(br|/p|/div|/h[1-6]|/li|/tr|/section|/article)\b[^>]*>", "\n", body)
    body = html_lib.unescape(re.sub(r"<[^>]+>", "", body))
    lines = [re.sub(r"[ \t\xa0]+", " ", l).strip() for l in body.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def read_text(path: str, strip_html: bool = True, start_line: int = 1, lines: int = 0,
              max_chars: int = 20000) -> dict:
    raw = str(path or "").strip().strip('"')
    if not raw:
        raise StudioRefused("Name the file.")
    p = Path(raw).resolve()
    if not p.is_file():
        raise StudioRefused(f"There is no file at {p}.")
    if not _inside(p, _read_roots() + _note_roots() + [ROOT]):
        raise StudioRefused(f"{p} is outside the folders this hand reads.")
    if p.suffix.lower() not in READ_EXT or p.name.startswith(".env") or p.suffix.lower() in (".db", ".sqlite"):
        raise StudioRefused(f"{p.name} isn't a text file this hand reads.")
    if p.suffix.lower() == ".docx":
        text = _docx_text(p)
    else:
        text = p.read_bytes().decode("utf-8-sig", errors="replace")
        if strip_html and p.suffix.lower() in (".html", ".htm"):
            text = _html_text(text)
    all_lines = text.splitlines()
    first = max(1, int(start_line or 1))
    count = max(0, int(lines or 0))
    chosen = all_lines[first - 1: first - 1 + count] if count else all_lines[first - 1:]
    body = "\n".join(chosen)
    limit = max(200, min(int(max_chars or 20000), 60000))
    cut = len(body) > limit
    return {"ok": True, "path": str(p), "total_lines": len(all_lines), "from_line": first,
            "lines_returned": len(chosen), "truncated": cut, "text": body[:limit],
            **({"next_step": f"More follows: call again with start_line={first + body[:limit].count(chr(10)) + 1}."} if cut else {})}


if __name__ == "__main__":
    run(sys.argv[1])
