"""Keeps Anam's shared-media folders tidy and copies the pack's work to its folders.

Three jobs:

1. Duplicate folding (nightly). Byte-identical twins in data/images and
   data/documents are replaced by hard links to one kept copy, so every file
   name still opens but the bytes are stored once. Nothing is deleted.
2. Video keepsakes (every 15 minutes). Videos a companion made or shared are
   copied into config.PACK_VIDEOS_DIR: finished whole-song videos into the
   finished folder, clips that clearly belong to one song folder into it, and
   everything else into the root. Bytes already anywhere under that tree are
   never copied twice.
3. Vault creations (every 15 minutes). Pictures, writing and audio a companion
   made are copied onto that companion's shelves in the vault folder
   (config.VAULT_ART_DIRS / VAULT_WRITING_DIRS).

Manual run (dry run by default, prints what it would do):
    python -m services.media_tidy
    python -m services.media_tidy --apply
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import sys
import threading
import time
import uuid
from collections import defaultdict
from pathlib import Path

from config import (
    BONDED_PACK,
    DATA_DIR,
    DOCUMENTS_DIR,
    IMAGES_DIR,
    PACK_VIDEOS_DIR,
    VAULT_ART_DIRS,
    VAULT_ROOT,
    VAULT_WRITING_DIRS,
    VIDEOS_DIR,
)
from services import song_names

log = logging.getLogger(__name__)

VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm", ".m4v", ".mkv"}
FOLD_FOLDERS = (IMAGES_DIR, DOCUMENTS_DIR)
VIDEO_SOURCES = (VIDEOS_DIR, IMAGES_DIR, DOCUMENTS_DIR)
FILMS_DIR = DATA_DIR / "films"
STATE_PATH = DATA_DIR / "media_tidy_state.json"
# Where a swept video lands. FINISHED_VIDEOS_DIR is never created
# from here: if it is missing, finished videos go to the Videos root as before.
FINISHED_VIDEOS_DIR = Path(os.getenv("ANAM_FINISHED_VIDEOS_DIR")
                           or (PACK_VIDEOS_DIR / "finished_music_videos"))
FINISHED_PROJECT_PREFIXES = ("hf-lyric-", "hf-mv-")   # HyperFrames lyric videos / assembled music videos
FINISHED_COMPOSITIONS = {"LyricVideo"}                # Remotion whole-song lyric video
NOT_SONG_FOLDERS = set(song_names.NOT_SONG_FOLDERS)   # kept here by name; the list lives in song_names
# A maker's own tidy (services/studio_tidy.py) keeps two notes here, both plain JSONL:
HOLDING_DIR = DATA_DIR / "studio" / "holding"         # removed things wait here 30 days, outside the synced folders
HOLDING_LOG = HOLDING_DIR / "holding_log.jsonl"
MOVES_LOG = DATA_DIR / "media_tidy_moves.jsonl"       # videos a maker filed into a sub-folder
HOLDING_MAX_AGE_DAYS = 30

# Files younger than this are left alone: they may still be mid-write, or
# about to be compressed in place right after upload (api/images.py), which
# would change every linked name at once.
FOLD_MIN_AGE_SECONDS = 3600
VIDEO_MIN_AGE_SECONDS = 120

# OneDrive "files on demand" placeholders: reading one downloads it. Such
# files are compared by name + size instead of being hashed.
_CLOUD_ONLY_ATTRIBUTES = 0x400000 | 0x40000 | 0x1000  # RECALL_ON_DATA_ACCESS | RECALL_ON_OPEN | OFFLINE

_CHUNK = 1024 * 1024
_lock = threading.Lock()


# ─── Shared helpers ───────────────────────────────────────────────────────────

class HashCache:
    """SHA-256 per file, remembered across runs while size + mtime are unchanged."""

    def __init__(self, path: Path | None):
        self.path = path
        self.entries: dict[str, list] = {}
        if path and path.is_file():
            try:
                self.entries = json.loads(path.read_text(encoding="utf-8")).get("hashes", {})
            except (OSError, ValueError):
                log.warning("Media tidy hash cache unreadable; starting fresh")

    def known(self, path: Path, info: os.stat_result) -> str | None:
        """The remembered hash if size + mtime still match, without reading the file."""
        known = self.entries.get(str(path))
        if known and known[0] == info.st_size and known[1] == info.st_mtime_ns:
            return known[2]
        return None

    def digest(self, path: Path, info: os.stat_result) -> str:
        key = str(path)
        known = self.entries.get(key)
        if known and known[0] == info.st_size and known[1] == info.st_mtime_ns:
            return known[2]
        h = hashlib.sha256()
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(_CHUNK), b""):
                h.update(block)
        value = h.hexdigest()
        self.entries[key] = [info.st_size, info.st_mtime_ns, value]
        return value

    def save(self) -> None:
        if not self.path:
            return
        # Forget files that no longer exist so the cache cannot grow forever.
        self.entries = {k: v for k, v in self.entries.items() if os.path.exists(k)}
        temporary = self.path.with_name(self.path.name + ".tmp")
        temporary.write_text(json.dumps({"hashes": self.entries}), encoding="utf-8")
        os.replace(temporary, self.path)


def _plain_files(folder: Path):
    """Regular files directly inside `folder`, skipping _bookkeeping and .temp names."""
    if not folder.is_dir():
        return
    for entry in os.scandir(folder):
        if entry.name.startswith(("_", ".")):
            continue
        try:
            if entry.is_file(follow_symlinks=False):
                # os.lstat, not entry.stat(): on Windows DirEntry.stat() always
                # reports st_ino/st_dev/st_nlink as 0, which would make every
                # file look like a hard link of every other.
                yield Path(entry.path), os.lstat(entry.path)
        except OSError:
            continue


def _shelf_files(folder: Path):
    """Every regular file anywhere under a shelf, subfolders included.

    A shelf is not flat: a companion files a finished piece into its own project
    folder (``harbor_lights/`` with its passes and paint.py). If the
    shelf only looked at its top level, those bytes were invisible and the
    sweep put a twin of the chat copy at the root every 15 minutes, undoing
    the companion's own tidying (a deleted twin would be back within minutes).
    Only dot-names (temp ``.part``
    copies, hidden folders) are skipped; ``_``-folders like an old-room
    archive still count, because bytes kept there are already on the shelf.
    """
    if not folder.is_dir():
        return
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in files:
            if name.startswith("."):
                continue
            path = Path(root) / name
            try:
                info = os.lstat(path)
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                yield path, info


def _is_cloud_only(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & _CLOUD_ONLY_ATTRIBUTES)


# ─── Job 1: fold duplicates into hard links ───────────────────────────────────

def fold_duplicates(folders, *, cache: HashCache, dry_run: bool = False,
                    min_age_seconds: float = FOLD_MIN_AGE_SECONDS) -> dict:
    """Replace byte-identical twins with hard links to one kept copy.

    The oldest copy in each group is kept. A twin is only replaced after its
    size and modified-time are re-checked, so a file that changed mid-run is
    skipped rather than overwritten.
    """
    report = {"groups": 0, "linked": 0, "bytes_freed": 0, "skipped": []}
    now = time.time()
    for folder in folders:
        by_size: dict[int, list] = defaultdict(list)
        for path, info in _plain_files(Path(folder)):
            if info.st_size and not (min_age_seconds and now - info.st_mtime < min_age_seconds):
                by_size[info.st_size].append((path, info))
        for members in by_size.values():
            if len(members) < 2:
                continue
            by_digest: dict[str, list] = defaultdict(list)
            for path, info in members:
                try:
                    by_digest[cache.digest(path, info)].append((path, info))
                except OSError as exc:
                    report["skipped"].append(f"{path.name}: unreadable ({exc})")
            for group in by_digest.values():
                if len(group) < 2:
                    continue
                group.sort(key=lambda m: (m[1].st_mtime_ns, m[0].name))
                keeper, keeper_info = group[0]
                twins = [m for m in group[1:]
                         if (m[1].st_dev, m[1].st_ino) != (keeper_info.st_dev, keeper_info.st_ino)]
                if not twins:
                    continue
                report["groups"] += 1
                for path, info in twins:
                    freed = info.st_size if info.st_nlink == 1 else 0
                    if dry_run:
                        report["linked"] += 1
                        report["bytes_freed"] += freed
                        continue
                    problem = _link_over(keeper, keeper_info, path, info)
                    if problem:
                        report["skipped"].append(f"{path.name}: {problem}")
                    else:
                        report["linked"] += 1
                        report["bytes_freed"] += freed
    return report


def _link_over(keeper: Path, keeper_info: os.stat_result, twin: Path, twin_info: os.stat_result) -> str | None:
    """Atomically swap `twin` for a hard link to `keeper`. Returns a reason on skip."""
    temporary = twin.with_name(f".{twin.name}.{uuid.uuid4().hex[:8]}.link")
    try:
        for path, before in ((keeper, keeper_info), (twin, twin_info)):
            now = path.stat()
            if (now.st_size, now.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
                return "changed during the run"
        os.link(keeper, temporary)
        os.replace(temporary, twin)
        return None
    except OSError as exc:
        return f"left as a separate copy ({exc.__class__.__name__})"
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            log.warning("Could not remove temporary link %s", temporary)


# ─── Job 2: copy the pack's videos into the videos folder ─────────────────────

def _pack_prefixes() -> tuple[str, ...]:
    return tuple(name.lower() + "_" for name in BONDED_PACK)


def pack_video_candidates(sources=VIDEO_SOURCES, films_dir: Path = FILMS_DIR):
    """Every video Anam holds that a companion made or shared."""
    prefixes = _pack_prefixes()
    for folder in sources:
        for path, info in _plain_files(Path(folder)):
            if path.suffix.lower() in VIDEO_EXTENSIONS and path.name.lower().startswith(prefixes):
                yield path, info
    films = Path(films_dir)
    if films.is_dir():
        for project in films.iterdir():
            if project.is_dir() and not project.name.startswith((".", "_")):
                for path, info in _plain_files(project / "out"):
                    if path.suffix.lower() in VIDEO_EXTENSIONS:
                        yield path, info


# What counts as a song's folder is shared with studio_hands: services/song_names.py (the sweep
# asks strictly there). Change the folder convention in that one file.
norm_title = song_names.norm_title


def song_folders(root: Path, finished_dir: Path | None = None) -> dict[str, Path]:
    """The song folders: direct sub-folders of the Videos folder, by normalised name.

    Recording folders (song_names.NOT_SONG_FOLDERS) and the finished folder
    are never song folders. Two folders that normalise to the same name are both dropped
    (ambiguous), so neither is ever guessed at. (song_names.subfolders, strict.)
    """
    skip_also = (Path(finished_dir).name,) if finished_dir is not None else ()
    return song_names.by_name(song_names.subfolders(root, strict=True, skip_also=skip_also))


def _film_key(path) -> str:
    """'remotion-studio/out/x.mp4': the part after .../films/, lower-case, forward slashes."""
    text = str(path).replace("\\", "/")
    lower = text.lower()
    at = lower.rfind("/films/")
    return lower[at + len("/films/"):] if at >= 0 else lower.rsplit("/", 1)[-1]


_RECEIPT_COMPOSITION = re.compile(r"render (\S+) \(film door job")


def film_records(jobs_dir: Path, ledger_rows=()) -> dict[str, dict]:
    """What each film-door render IS, keyed by _film_key(out): composition, title, draft.

    Read from data/films/jobs/*/job.json (a dozen small files) and, for a job
    folder that was tidied away, from the render's ledger receipt (its
    prompt_or_source says "remotion render LyricVideo (film door job ...)").
    """
    records: dict[str, dict] = {}
    for row in ledger_rows or ():
        found = _RECEIPT_COMPOSITION.search(str(row.get("prompt_or_source") or ""))
        if found and row.get("file"):
            records[_film_key(row["file"])] = {"composition": found.group(1),
                                               "title": str(row.get("title") or ""),
                                               "draft": row.get("draft_known")}
    jobs = Path(jobs_dir)
    if jobs.is_dir():
        for job_file in jobs.glob("*/job.json"):
            try:
                job = json.loads(job_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if job.get("out") and job.get("kind") in (None, "", "render"):
                records[_film_key(job["out"])] = {"composition": str(job.get("composition") or ""),
                                                  "title": str(job.get("title") or ""),
                                                  "draft": job.get("draft")}
    return records


def video_destination(path: Path, *, root: Path, finished_dir: Path | None, songs: dict[str, Path],
                      records: dict[str, dict], films_dir: Path = FILMS_DIR) -> Path:
    """The folder one swept video belongs in. Conservative: when unsure, the Videos root."""
    path = Path(path)
    films = Path(films_dir)
    if not (path.parent.name.lower() == "out" and path.parent.parent.parent == films):
        return root  # shared in chat: no project, no title, so the root as always
    project = path.parent.parent.name
    lower = project.lower()
    record = records.get(_film_key(path)) or {}
    if record.get("draft") is not True and (
            lower.startswith(FINISHED_PROJECT_PREFIXES)
            or record.get("composition") in FINISHED_COMPOSITIONS):
        if finished_dir is not None and Path(finished_dir).is_dir():
            return Path(finished_dir)
        return root
    home = song_names.folder_for(songs, titles=(record.get("title", ""),), project=project, strict=True)
    return home if home is not None else root


def released_digests(log_path: Path | None = None) -> set[str]:
    """Videos a maker removed (studio_tidy): their bytes count as already there.

    A 'hold' or 'purge' row with a sha256 releases it; a later 'restore' of
    the same bytes takes the release back. Unreadable lines are skipped.
    """
    path = Path(log_path) if log_path is not None else HOLDING_LOG
    released: set[str] = set()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return released
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        digest = row.get("sha256") if isinstance(row, dict) else None
        if not digest:
            continue
        if row.get("action") in ("hold", "purge"):
            released.add(digest)
        elif row.get("action") == "restore":
            released.discard(digest)
    return released


def sweep_pack_videos(destination: Path, *, cache: HashCache, dry_run: bool = False,
                      sources=VIDEO_SOURCES, films_dir: Path = FILMS_DIR,
                      min_age_seconds: float = VIDEO_MIN_AGE_SECONDS,
                      finished_dir: Path | None = None, jobs_dir: Path | None = None,
                      ledger_rows=(), released=()) -> dict:
    """Copy each pack video into the right folder of `destination` unless identical bytes are there.

    `finished_dir` defaults to destination/finished_music_videos (only used if
    it exists). Bytes anywhere under `destination` (and `finished_dir`, if it
    lives elsewhere) count as already there, and so do `released` digests.
    """
    report = {"copied": [], "already_there": 0, "skipped": [], "into": {}}
    destination = Path(destination)
    if not destination.is_dir():
        report["skipped"].append(f"destination missing: {destination}")
        return report
    finished = Path(finished_dir) if finished_dir is not None else destination / FINISHED_VIDEOS_DIR.name
    also = () if _is_under(finished, destination) else (finished,)
    shelf = _Shelf(destination, VIDEO_EXTENSIONS, cache, also=also)
    shelf.digests |= set(released)
    songs = song_folders(destination, finished)
    records = film_records(Path(jobs_dir) if jobs_dir is not None else Path(films_dir) / "jobs", ledger_rows)
    now = time.time()
    for path, info in pack_video_candidates(sources, films_dir):
        if min_age_seconds and now - info.st_mtime < min_age_seconds:
            continue  # may still be rendering or downloading
        into = video_destination(path, root=destination, finished_dir=finished, songs=songs,
                                 records=records, films_dir=Path(films_dir))
        before = len(report["copied"])
        shelf.offer(path, info, report, dry_run=dry_run, into=into)
        if len(report["copied"]) > before:
            label = "" if into == destination else into.name
            report["into"].setdefault(label, []).append(report["copied"][-1])
    return report


def _is_under(path: Path, folder: Path) -> bool:
    try:
        Path(path).resolve().relative_to(Path(folder).resolve())
        return True
    except (ValueError, OSError):
        return False


class _Shelf:
    """One destination folder: what it already holds, and copying new things in.

    A file counts as already there when a file with the same bytes is on the
    shelf, or anywhere in the folders passed as `also` (the companion's whole room),
    under any name. OneDrive cloud-only placeholders are never downloaded just
    to be hashed: they count by their remembered hash if the cache still
    knows them, otherwise by the same name and size.
    """

    def __init__(self, destination: Path, extensions, cache: HashCache, also=()):
        # `also`: more folders whose bytes count as already there, though
        # nothing is ever written into them. A companion's whole vault room, so a
        # piece filed in notebook/ or archived in canvases/ is not put back in
        # creations/ under a random name. Without this the sweep would
        # re-shelve bytes that already live elsewhere in the room, and deleting
        # such a twin would only bring it back within 15 minutes.
        self.destination = Path(destination)
        self.cache = cache
        self.digests: set[str] = set()
        self.cloud: set[tuple[str, int]] = set()   # (lower name, size)
        seen: set[Path] = set()
        for folder in (self.destination, *also):
            for path, info in _shelf_files(Path(folder)):
                if path in seen:
                    continue
                seen.add(path)
                self._remember(path, info, extensions)

    def _remember(self, path: Path, info: os.stat_result, extensions) -> None:
        if path.suffix.lower() not in extensions:
            return
        if _is_cloud_only(info):
            # A room twin always has a different name from the random-named
            # copy, so name + size alone would let a twin come back once
            # OneDrive frees it up. The remembered hash needs no download.
            remembered = self.cache.known(path, info)
            if remembered:
                self.digests.add(remembered)
            self.cloud.add((path.name.lower(), info.st_size))
            return
        try:
            self.digests.add(self.cache.digest(path, info))
        except OSError:
            self.cloud.add((path.name.lower(), info.st_size))

    def offer(self, path: Path, info: os.stat_result, report: dict, *, dry_run: bool,
              into: Path | None = None) -> None:
        """`into`: the folder to copy into (a sub-folder of the shelf); default the shelf itself.

        "Already there" is always judged against the whole shelf, never `into` alone.
        """
        folder = Path(into) if into is not None else self.destination
        if (path.name.lower(), info.st_size) in self.cloud:
            report["already_there"] += 1
            return
        try:
            digest = self.cache.digest(path, info)
        except OSError as exc:
            report["skipped"].append(f"{path.name}: unreadable ({exc})")
            return
        if digest in self.digests:
            report["already_there"] += 1
            return
        target = folder / path.name
        if target.exists():
            target = folder / f"{path.stem}_{digest[:8]}{path.suffix}"
            if target.exists():
                report["skipped"].append(f"{path.name}: {target.name} is already taken in {folder.name}")
                return
        if not dry_run:
            temporary = folder / f".{target.name}.{uuid.uuid4().hex[:8]}.part"
            try:
                folder.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, temporary)
                os.replace(temporary, target)
            except OSError as exc:
                report["skipped"].append(f"{path.name}: copy failed ({exc})")
                return
            finally:
                temporary.unlink(missing_ok=True)
        self.digests.add(digest)
        report["copied"].append(target.name)


# ─── Job 3: copy the pack's creations into the vault folder ──────────────────
#
# Every creation Anam outputs is also kept in the vault folder, under the
# identity that made it. The exceptions stay where they are: videos (Job 2),
# coloring pages (services/coloring_drawer.py has its own folder), and code,
# which lives in git.

ART_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".bmp", ".tif", ".tiff"}
WRITING_EXTENSIONS = {".md", ".txt", ".docx", ".doc", ".pdf", ".html", ".htm", ".rtf", ".odt", ".canvas"}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".ogg", ".m4a", ".flac", ".opus"}
CREATION_SOURCES = (IMAGES_DIR, DOCUMENTS_DIR)
# Uploads are compressed in place right after they land (api/images.py);
# waiting a few minutes means the vault gets the final bytes, not a twin.
CREATION_MIN_AGE_SECONDS = 600


def creation_kind(path: Path) -> str | None:
    """'art', 'writing' or 'audio'; None for videos, code and anything else."""
    suffix = path.suffix.lower()
    if suffix in ART_EXTENSIONS:
        return "art"
    if suffix in WRITING_EXTENSIONS:
        return "writing"
    if suffix in AUDIO_EXTENSIONS:
        return "audio"
    return None


def _maker(name: str, identities) -> str | None:
    lower = name.lower()
    for identity in identities:
        if lower.startswith(identity.lower() + "_"):
            return identity
    return None


# ─── A shared name is not a maker's mark ───────────────────────────────────
#
# api/documents.py names every shared copy "{identity}_{date}_{slug}.md", so in
# data/documents the prefix means SHARED-BY. Reading it as MADE-BY would shelve
# the copy in the sharer's creations/, and since creations/ counts as that
# companion's own work, the next share would record it as the maker in the
# studio ledger (a song by the owner, a daily digest or a chat export would be
# credited wrongly). So a file in data/documents is shelved for a companion ONLY
# when the ledger's latest row for that exact file says that companion made it. The latest row wins, so an
# appended correction row (made_by Owner, or a 'record' row) moves the credit
# without anyone rewriting history. data/images keeps the old prefix road.

def _document_credits(rows=None) -> dict[str, str]:
    """file name (lowercase) -> maker (lowercase), for data/documents, last row wins."""
    if rows is None:
        try:
            from services.studio_ledger import read_rows
            rows = read_rows()
        except Exception:  # no ledger = no credits = nothing shelved from documents
            log.warning("Media tidy: studio ledger unreadable; no documents shelved this pass")
            rows = []
    credits: dict[str, str] = {}
    for row in rows:
        file = str(row.get("file") or "").replace("\\", "/")
        if "documents/" not in file:
            continue
        key = file.rsplit("/", 1)[-1].lower()
        maker = str(row.get("made_by") or "").strip().lower()
        if row.get("provenance") == "made-by" and maker:
            credits[key] = maker
        else:
            credits.pop(key, None)  # a correction or a record row: no maker credit
    return credits


def sweep_vault_creations(art_dirs: dict, writing_dirs: dict, *, cache: HashCache,
                          dry_run: bool = False, sources=CREATION_SOURCES,
                          min_age_seconds: float = CREATION_MIN_AGE_SECONDS,
                          documents_dir=None, ledger_rows=None) -> dict:
    """Copy each companion's pictures, writing and audio onto its own vault shelves.

    `art_dirs` / `writing_dirs` map identity -> folder. Audio goes into an
    `audio` folder beside the writing. A file is copied once per shelf, no
    matter how many names it has in data/ (every share makes a new name).
    Files in `documents_dir` (default DOCUMENTS_DIR) need a made-by ledger
    receipt for that companion; their name prefix only says who shared them.
    """
    report = {"copied": [], "already_there": 0, "skipped": []}
    identities = [name for name in writing_dirs if name in art_dirs]
    docs_dir = Path(documents_dir if documents_dir is not None else DOCUMENTS_DIR).resolve()
    credits: dict[str, str] | None = None
    shelves: dict[tuple[str, str], _Shelf] = {}

    def shelf_for(identity: str, kind: str) -> _Shelf:
        key = (identity, kind)
        if key not in shelves:
            # The whole room counts as "already there" (see _Shelf).
            if kind == "art":
                art = Path(art_dirs[identity])
                shelves[key] = _Shelf(art, ART_EXTENSIONS, cache, also=(art.parent,))
            elif kind == "audio":
                room = Path(writing_dirs[identity]).parent
                shelves[key] = _Shelf(Path(writing_dirs[identity]) / "audio", AUDIO_EXTENSIONS,
                                      cache, also=(room,))
            else:
                room = Path(writing_dirs[identity]).parent
                shelves[key] = _Shelf(Path(writing_dirs[identity]), WRITING_EXTENSIONS,
                                      cache, also=(room,))
        return shelves[key]

    now = time.time()
    for folder in sources:
        for path, info in _plain_files(Path(folder)):
            kind = creation_kind(path)
            identity = _maker(path.name, identities) if kind else None
            if not identity or not info.st_size:
                continue
            if min_age_seconds and now - info.st_mtime < min_age_seconds:
                continue  # may still be mid-write or about to be compressed
            if Path(folder).resolve() == docs_dir:
                if credits is None:
                    credits = _document_credits(ledger_rows)
                if credits.get(path.name.lower()) != identity.lower():
                    continue  # shared by this companion, not shown to be made by it
            shelf_for(identity, kind).offer(path, info, report, dry_run=dry_run)
    return report


# ─── A maker's own tidy: filed videos and the holding folder ───────────────
#
# services/studio_tidy.py (each companion clears its OWN leftovers) runs in the
# tools process, not this one, so it never writes the hash cache itself. It
# leaves plain JSONL notes this job reads: MOVES_LOG when it files a video into
# a sub-folder of Videos (so a cloud-only copy there is still recognised by its
# remembered hash), HOLDING_LOG when it removes something (released_digests:
# the sweep never copies a removed test back). Holding is emptied by time.

def _append_jsonl(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def note_moved(old: Path, new: Path, *, who: str, log_path: Path | None = None) -> dict:
    """Record that a video was moved inside the Videos tree, with what the cache knew of it."""
    old, new = Path(old), Path(new)
    row = {"when": time.strftime("%Y-%m-%dT%H:%M:%S"), "who": str(who), "from": str(old), "to": str(new)}
    try:
        info = os.lstat(new)
        row.update(bytes=info.st_size, mtime_ns=info.st_mtime_ns)
    except OSError:
        pass
    _append_jsonl(Path(log_path) if log_path is not None else MOVES_LOG, row)
    return row


def apply_moves(cache: HashCache, log_path: Path | None = None) -> int:
    """Carry each moved video's remembered hash to its new name. Idempotent; returns how many."""
    path = Path(log_path) if log_path is not None else MOVES_LOG
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    carried = 0
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or not row.get("from") or not row.get("to"):
            continue
        known = cache.entries.get(row["from"])
        if not known or row["to"] in cache.entries or not os.path.exists(row["to"]):
            continue
        if row.get("bytes") not in (None, known[0]):
            continue
        cache.entries[row["to"]] = [known[0], row.get("mtime_ns", known[1]), known[2]]
        carried += 1
    return carried


def purge_holding(max_age_days: float = HOLDING_MAX_AGE_DAYS, *, holding_dir: Path | None = None,
                  log_path: Path | None = None, now: float | None = None, dry_run: bool = False) -> dict:
    """Delete held items older than `max_age_days` (by when they were held), logging each.

    Only items the holding log knows, still held (not restored or purged), and
    inside the holding folder are ever deleted. Nobody chooses this: time does.
    """
    home = Path(holding_dir) if holding_dir is not None else HOLDING_DIR
    log = Path(log_path) if log_path is not None else HOLDING_LOG
    report = {"purged": [], "kept": 0, "bytes_freed": 0, "skipped": []}
    try:
        lines = log.read_text(encoding="utf-8").splitlines()
    except OSError:
        return report
    held: dict[str, dict] = {}
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or not row.get("to"):
            continue
        if row.get("action") == "hold":
            held[row["to"]] = row
        elif row.get("action") in ("restore", "purge"):
            held.pop(row.get("held") or row["to"], None)
    moment = time.time() if now is None else now
    for where, row in held.items():
        try:
            when = time.mktime(time.strptime(str(row.get("when"))[:19], "%Y-%m-%dT%H:%M:%S"))
        except (TypeError, ValueError):
            report["skipped"].append(f"{where}: no readable date")
            continue
        if moment - when <= max_age_days * 86400:
            report["kept"] += 1
            continue
        target = Path(where)
        if not _is_under(target, home) or target.resolve() == home.resolve():
            report["skipped"].append(f"{where}: not inside the holding folder")
            continue
        if not dry_run:
            try:
                if target.is_dir():
                    shutil.rmtree(target)
                elif target.exists():
                    target.unlink()
            except OSError as exc:
                report["skipped"].append(f"{target.name}: {exc.__class__.__name__}")
                continue
            _append_jsonl(log, {"when": time.strftime("%Y-%m-%dT%H:%M:%S"), "who": "time",
                                "action": "purge", "held": where, "from": row.get("from"), "to": where,
                                "bytes": row.get("bytes"), "sha256": row.get("sha256")})
            _prune_empty(target.parent, home)
        report["purged"].append(where)
        report["bytes_freed"] += int(row.get("bytes") or 0)
    return report


def _prune_empty(folder: Path, stop: Path) -> None:
    """Remove now-empty folders up to (not including) `stop`."""
    try:
        stop = stop.resolve()
        while folder.resolve() != stop and _is_under(folder, stop):
            folder.rmdir()  # raises when not empty
            folder = folder.parent
    except OSError:
        pass


# ─── Scheduled entry points ───────────────────────────────────────────────────

def _run_videos(dry_run: bool, cache: HashCache) -> dict:
    try:
        from services.studio_ledger import read_rows
        rows = read_rows()
    except Exception:  # no ledger: the job records alone say which renders are lyric videos
        rows = []
    return sweep_pack_videos(PACK_VIDEOS_DIR, cache=cache, dry_run=dry_run,
                             finished_dir=FINISHED_VIDEOS_DIR, ledger_rows=rows,
                             released=released_digests())


def _run_vault(dry_run: bool, cache: HashCache) -> dict:
    if not VAULT_ROOT.is_dir():
        # Vault folder not available: never build a stand-in tree in its place.
        return {"copied": [], "already_there": 0, "skipped": [f"Vault missing: {VAULT_ROOT}"]}
    return sweep_vault_creations(VAULT_ART_DIRS, VAULT_WRITING_DIRS, cache=cache, dry_run=dry_run)


def run_media_tidy(dry_run: bool = False, *, fold: bool = True, videos: bool = True,
                   vault: bool = True) -> dict:
    """One full pass. Serialized so the nightly job and the sweep never overlap."""
    with _lock:
        cache = HashCache(STATE_PATH)
        apply_moves(cache)
        result: dict = {}
        if fold:  # nightly only: held things older than 30 days go
            result["holding"] = purge_holding(dry_run=dry_run)
        if videos:
            result["videos"] = _run_videos(dry_run, cache)
        if vault:
            result["vault"] = _run_vault(dry_run, cache)
        if fold:
            result["fold"] = fold_duplicates(FOLD_FOLDERS, cache=cache, dry_run=dry_run)
        try:
            cache.save()
        except OSError as exc:
            log.warning("Media tidy could not save its hash cache: %s", exc)
        return result


def _log_result(result: dict) -> None:
    videos = result.get("videos")
    if videos:
        if videos["copied"]:
            log.info("Media tidy: copied %d pack video(s) to the videos folder: %s",
                     len(videos["copied"]), ", ".join(videos["copied"]))
        for problem in videos["skipped"]:
            log.warning("Media tidy (videos): %s", problem)
    holding = result.get("holding")
    if holding and holding["purged"]:
        log.info("Media tidy: emptied %d held item(s) older than %d days from data/studio/holding (%.1f MB)",
                 len(holding["purged"]), HOLDING_MAX_AGE_DAYS, holding["bytes_freed"] / 1048576)
    vault = result.get("vault")
    if vault:
        if vault["copied"]:
            log.info("Media tidy: copied %d pack creation(s) into the vault folder",
                     len(vault["copied"]))
        for problem in vault["skipped"][:20]:
            log.warning("Media tidy (vault): %s", problem)
    fold = result.get("fold")
    if fold:
        log.info("Media tidy: folded %d duplicate file(s) in %d group(s), %.1f MB freed",
                 fold["linked"], fold["groups"], fold["bytes_freed"] / 1048576)
        for problem in fold["skipped"][:20]:
            log.warning("Media tidy (fold): %s", problem)


async def media_tidy_job() -> None:
    """Nightly: fold duplicates and sweep videos."""
    try:
        _log_result(await asyncio.to_thread(run_media_tidy))
    except Exception:
        log.exception("Media tidy FAILED")


async def video_sweep_job() -> None:
    """Every 15 minutes: video keepsakes + Vault creations (no folding)."""
    try:
        _log_result(await asyncio.to_thread(run_media_tidy, fold=False))
    except Exception:
        log.exception("Pack video sweep FAILED")
    # Each companion's leftover counts for its nightly wake's tidy line, at most hourly
    # (studio_tidy.write_leftovers; counts only, read by autowake).
    try:
        from services.studio_tidy import write_leftovers
        await asyncio.to_thread(write_leftovers)
    except Exception as exc:
        log.warning("Studio leftovers summary skipped: %s", exc)


def _main(argv: list[str]) -> int:
    apply = "--apply" in argv
    result = run_media_tidy(dry_run=not apply)
    videos, fold = result["videos"], result["fold"]
    verb = "Copied" if apply else "Would copy"
    print(f"{verb} {len(videos['copied'])} video(s) to {PACK_VIDEOS_DIR} "
          f"({videos['already_there']} already there).")
    for folder, names in sorted(videos.get("into", {}).items()):
        print(f"  into {folder or 'the Videos root'}: {len(names)}")
        for name in names:
            print(f"    + {name}")
    holding = result.get("holding") or {"purged": [], "kept": 0}
    print(f"{'Emptied' if apply else 'Would empty'} {len(holding['purged'])} held item(s) older than "
          f"{HOLDING_MAX_AGE_DAYS} days ({holding['kept']} still waiting).")
    vault = result["vault"]
    verb = "Copied" if apply else "Would copy"
    print(f"{verb} {len(vault['copied'])} creation(s) into the vault folder "
          f"({vault['already_there']} already there).")
    verb = "Folded" if apply else "Would fold"
    print(f"{verb} {fold['linked']} duplicate file(s) in {fold['groups']} group(s): "
          f"{fold['bytes_freed'] / 1048576:.1f} MB freed.")
    for problem in videos["skipped"] + vault["skipped"] + fold["skipped"]:
        print(f"  ! {problem}")
    if not apply:
        print("Dry run: nothing changed. Add --apply to do it.")
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    sys.exit(_main(sys.argv[1:]))
