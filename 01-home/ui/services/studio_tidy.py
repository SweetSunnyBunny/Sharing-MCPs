"""Studio tidy: each companion sees, files and clears away their OWN leftovers, and nobody else's."""

# ANAM GUIDE: STUDIO TIDY (a maker's own clean-up hand)
# What: one tool, studio_tidy, registered from register(mcp) at the bottom
#   (scripts/anam_context_mcp.py calls it; this file never edits that one).
#   action="list"    (default, changes nothing) the things THIS companion made that are worth
#                    a look: its studio work folder, its film drafts and old film-door job
#                    folders, its HyperFrames test projects and song caches (look only unless
#                    a job or receipt proves it made them), its loose videos in the Videos ROOT
#                    with a suggestion for each, and what it has in holding.
#   action="file"    move its own loose root videos into finished_music_videos\ or one of
#                    the EXISTING song folders. Never overwrites. Tells media_tidy, so the
#                    15-minute sweep still knows those bytes (media_tidy.note_moved).
#   action="remove"  move chosen things into data/studio/holding/<date>/<maker>/ (outside
#                    the synced media folder), one line each in holding_log.jsonl. A removed video's bytes
#                    count as "already there" for the sweep, so it never comes back.
#   action="restore" put a held thing back where it came from.
#   Holding is emptied by TIME, never by a companion: media_tidy.purge_holding, run by the
#   nightly media job (run_media_tidy with fold=True), deletes held things older than 30 days.
# Why: the media sweep copies every render into the Videos folder, so test renders and rough
#   cuts pile up beside the finished work. Each maker can sort out its own, and nothing is
#   deleted at once: a removed thing waits in holding first.
# Never: another companion's things or the owner's own files (no name, no receipt = not listed);
#   anything in finished_music_videos (a finished film is the owner's once given); a song folder's
#   references\ or key_frames\, or any song folder at all; a lyrics file; a film-door final
#   in out/ (or its copy) whose receipt says it was made for someone; a cloud-only synced
#   placeholder (moving one out would download it); the owner's private drawer.
# Paths are only ever the exact ones the list returned; everything is re-checked at the act.
# Tests: tests/test_studio_tidy.py.

from __future__ import annotations

import json
import os
import re
import shutil
import time
from collections import defaultdict
from pathlib import Path

from config import BONDED_PACK, DATA_DIR, PACK_VIDEOS_DIR
from services import film_door
from services import media_tidy as mt

WORK: Path = DATA_DIR / "studio" / "work"
SONGS: Path = DATA_DIR / "studio" / "songs"
FILMS: Path = DATA_DIR / "films"
JOBS: Path = DATA_DIR / "films" / "jobs"
VIDEOS: Path = PACK_VIDEOS_DIR
FINISHED: Path = mt.FINISHED_VIDEOS_DIR
HOLDING: Path = mt.HOLDING_DIR
HOLDING_LOG: Path = mt.HOLDING_LOG
MOVES_LOG: Path = mt.MOVES_LOG
STATE_PATH: Path = mt.STATE_PATH

JOB_AGE_DAYS = 14          # a finished film-door job folder is worth a look after this
SHOWN_PER_GROUP = 20
LYRIC_SUFFIXES = {".md", ".txt", ".lrc"}
SONG_REF_SUBFOLDERS = {"references", "key_frames"}
_TEST_WORDS = re.compile(r"(^|[^a-z])(test|tests|proof|probe|draft|rough|blocking|scratch|temp|tmp|trial)([^a-z]|$)")
_FINAL_WORDS = re.compile(r"(^|[^a-z])(final|finished)([^a-z]|$)")
GROUPS = {
    "work": "your studio work folder",
    "drafts": "your film drafts",
    "jobs": f"your film-door job folders, finished more than {JOB_AGE_DAYS} days ago",
    "projects": "HyperFrames projects you can be shown to have made",
    "songs": "song timing caches you made",
    "videos": "your loose videos in the Videos root",
    "holding": "what you have in holding (it goes by itself after 30 days)",
}
TIDY_ACTIONS = ("list", "file", "remove", "restore")
FINISHED_TO = ("finished", "finished_music_videos", "finished music videos")   # file's to=, besides "song:<Title>"
NOT_LISTED = ("Only things with your name or your receipt are listed: other companions' things and the owner's "
              "own files never are, so this is not the whole folder.")


class TidyRefused(ValueError):
    """Nothing was moved. The message says why, plainly."""


# ── small pieces ───────────────────────────────────────────────────────────

def _stamp(identity: str) -> str:
    try:
        return film_door._stamp(identity)
    except film_door.FilmRefused as exc:
        raise TidyRefused(str(exc).replace("no film was started", "nothing was tidied")) from None


def _now_text() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _under(path: Path, folder: Path) -> bool:
    try:
        Path(path).resolve().relative_to(Path(folder).resolve())
        return True
    except (ValueError, OSError):
        return False


def _same(a, b) -> bool:
    return os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(os.path.abspath(str(b)))


def _size_and_newest(path: Path) -> tuple[int, float]:
    if path.is_file():
        info = path.stat()
        return info.st_size, info.st_mtime
    total, newest = 0, 0.0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                info = os.lstat(os.path.join(root, name))
            except OSError:
                continue
            total += info.st_size
            newest = max(newest, info.st_mtime)
    return total, newest or path.stat().st_mtime


def _item(path: Path, can: str, why: str = "", suggest: str = "") -> dict:
    size, newest = _size_and_newest(path)
    item = {"path": str(path), "mb": round(size / 1048576, 2), "bytes": size,
            "age_days": round((time.time() - newest) / 86400, 1), "mtime": newest, "can": can}
    if why:
        item["why"] = why
    if suggest:
        item["suggest"] = suggest
    return item


def _prefixes(exclude: str = "") -> tuple[str, ...]:
    """Other makers' name prefixes ('atlas_' ...) plus the owner's: never listed as this maker's."""
    names = [b.lower() for b in BONDED_PACK if b.lower() != exclude] + ["owner"]
    return tuple(n + "_" for n in names)


def _read_jsonl(path: Path) -> list[dict]:
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


class _House:
    """What the app's own records say, read once per call: the ledger, the film jobs, the hash cache."""

    def __init__(self, ledger_rows=None):
        if ledger_rows is None:
            try:
                from services.studio_ledger import read_rows
                ledger_rows = read_rows()
            except Exception:
                ledger_rows = []
        self.by_film: dict[str, dict] = {}
        self.by_sha: dict[str, list[dict]] = defaultdict(list)
        for row in ledger_rows:
            file = str(row.get("file") or "")
            if "/films/" in "/" + file.replace("\\", "/").lower():
                self.by_film[mt._film_key("/" + file)] = row
            if row.get("sha256"):
                self.by_sha[row["sha256"]].append(row)
        self.jobs: list[dict] = []
        if JOBS.is_dir():
            for job_file in sorted(JOBS.glob("*/job.json")):
                try:
                    job = json.loads(job_file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                job["_folder"] = str(job_file.parent)
                self.jobs.append(job)
        self.job_by_out = {mt._film_key(j["out"]): j for j in self.jobs if j.get("out")}
        self._cache = None

    @property
    def cache(self) -> mt.HashCache:
        if self._cache is None:
            self._cache = mt.HashCache(STATE_PATH)   # read only: never saved from here
        return self._cache

    def known_sha(self, path: Path) -> str | None:
        try:
            return self.cache.known(path, os.lstat(path))
        except OSError:
            return None

    @staticmethod
    def maker_of(row: dict) -> str:
        made = str(row.get("made_by") or "").strip()
        if not made and row.get("provenance") in ("made-by", "given-to"):
            made = str(row.get("from") or "").strip()
        return made.lower()

    def film_maker(self, path: Path) -> str:
        job = self.job_by_out.get(mt._film_key(path))
        if job and job.get("made_by"):
            return str(job["made_by"]).lower()
        row = self.by_film.get(mt._film_key(path))
        return self.maker_of(row) if row else ""

    def gift_of(self, path: Path, sha: str | None = None) -> str:
        """Who a film (or a copy of it) was made for, from its receipt: '' when it is nobody's gift."""
        rows = list(self.by_sha.get(sha, [])) if sha else []
        row = self.by_film.get(mt._film_key(path))
        if row:
            rows.append(row)
        job = self.job_by_out.get(mt._film_key(path))
        if job and str(job.get("made_for") or "").strip().lower() not in ("", str(job.get("made_by") or "").lower()):
            return str(job["made_for"]).strip()
        for r in rows:
            if r.get("provenance") == "given-to" and str(r.get("to") or "").strip():
                return str(r["to"]).strip()
        return ""


def _is_lyrics(path: Path) -> bool:
    name = path.name.lower()
    if path.is_dir():
        try:
            return any(_is_lyrics(p) for p in path.rglob("*") if p.is_file())
        except OSError:
            return True
    return path.suffix.lower() == ".lrc" or (path.suffix.lower() in LYRIC_SUFFIXES and "lyric" in name)


# A file name can say who it is for (Sage_garden_timelapse_for_owner.mp4, ..._for_owner_final).
# Such a file may have no receipt, so the name alone is enough: file it, never remove it
# (the list and the act both read this).
_FOR_OWNER = re.compile(r"(^|[^a-z0-9])for[ _-](owner)([^a-z0-9]|$)")
GIFT_BY_NAME = "made for the owner: file it, never remove it"


def _named_gift(path: Path) -> bool:
    return bool(_FOR_OWNER.search(Path(path).stem.lower()))


def _never(path: Path, house: _House) -> str:
    """A reason this path may never be removed, or ''. Checked at the act, whatever the list said.
    tidy_list asks the same question, so the list never offers a removal the act would refuse."""
    if _under(path, FINISHED):
        return "it is in finished_music_videos, and a finished film is the owner's once given: ask the owner"
    if _under(path, VIDEOS):
        rel = Path(path).resolve().relative_to(Path(VIDEOS).resolve())
        if {p.lower() for p in rel.parts[:-1]} & SONG_REF_SUBFOLDERS:
            return "it is in one of the owner's song folders' references or key_frames"
        if len(rel.parts) != 1:
            return "only loose videos straight in the Videos root are ever taken from there"
        if path.suffix.lower() in LYRIC_SUFFIXES:
            return "it is a lyrics or notes file in the Videos folder"
    if _is_lyrics(path):
        return "it is (or holds) a lyrics file"
    if _under(path, SONGS):
        return "a song's timing cache is shared: any companion's lyric video reuses it"
    final = (Path(path).parent.name.lower() == "out" and _under(path, FILMS))
    if final or _under(path, VIDEOS):
        gift = house.gift_of(Path(path), house.known_sha(Path(path)) if _under(path, VIDEOS) else None)
        if gift:
            return f"its receipt says it was made for {gift}, so it is theirs: ask before it goes"
        if Path(path).suffix.lower() in mt.VIDEO_EXTENSIONS and _named_gift(path):
            return GIFT_BY_NAME
    if path.is_dir() and _under(path, FILMS) and path.parent.resolve() == Path(FILMS).resolve():
        for out in (path / "out").glob("*") if (path / "out").is_dir() else ():
            if out.is_file() and house.gift_of(out):
                return f"its out folder holds {out.name}, made for {house.gift_of(out)}: ask before it goes"
    return ""


# ── list ───────────────────────────────────────────────────────────────────

def _work_items(me: str) -> list[dict]:
    home = WORK / me
    items = []
    if not home.is_dir():
        return items
    for entry in sorted(home.iterdir()):
        if entry.name.startswith("."):
            continue
        children = [entry] if entry.is_file() else [c for c in sorted(entry.iterdir()) if not c.name.startswith(".")]
        for child in children:
            if child.is_dir() and not any(p.is_file() for p in child.rglob("*")):
                continue
            items.append(_item(child, "remove"))
    return items


def _film_projects() -> list[Path]:
    if not FILMS.is_dir():
        return []
    return [p for p in sorted(FILMS.iterdir()) if p.is_dir() and not p.name.startswith((".", "_"))
            and p.name != JOBS.name]


def _draft_items(me: str, house: _House) -> list[dict]:
    items = []
    for project in _film_projects():
        drafts = project / "out" / "drafts"
        if not drafts.is_dir():
            continue
        for path in sorted(drafts.iterdir()):
            if path.is_file() and house.film_maker(path) == me:
                items.append(_item(path, "remove"))
    return items


def _job_items(me: str, house: _House) -> list[dict]:
    items = []
    cutoff = time.time() - JOB_AGE_DAYS * 86400
    for job in house.jobs:
        folder = Path(job["_folder"])
        if not folder.name.startswith(me + "-") or str(job.get("made_by") or me).lower() != me:
            continue
        if job.get("status") not in ("done", "failed"):
            continue
        try:
            ended = time.mktime(time.strptime(str(job.get("finished_at") or job.get("created_at"))[:19],
                                              "%Y-%m-%dT%H:%M:%S"))
        except (TypeError, ValueError):
            ended = folder.stat().st_mtime
        if ended < cutoff:
            items.append(_item(folder, "remove", why=f"{job.get('title') or job.get('kind') or 'job'}, "
                                                    f"{job.get('status')}"))
    return items


def _project_items(me: str, house: _House) -> list[dict]:
    makers: dict[str, set] = defaultdict(set)
    for job in house.jobs:
        maker = str(job.get("made_by") or "").lower()
        if job.get("studio") == "hyperframes" and job.get("composition"):
            makers[str(job["composition"]).lower()].add(maker)
        if job.get("project"):
            makers[str(job["project"]).lower()].add(maker)
    for key, row in house.by_film.items():
        maker = house.maker_of(row)
        if maker and "/" in key:
            makers[key.split("/", 1)[0]].add(maker)
    items = []
    for project in _film_projects():
        if not project.name.lower().startswith("hf-"):
            continue
        proven = makers.get(project.name.lower(), set())
        out = project / "out"
        named = me in project.name.lower().split("-") or (out.is_dir() and any(
            p.name.lower().startswith(me + "_") for p in out.iterdir() if p.is_file()))
        if proven == {me}:
            items.append(_item(project, "remove", why="a film-door job or receipt says you made it"))
        elif me in proven or named:
            why = ("others made things in it too" if me in proven else
                   "no job or receipt says you made it, only its name")
            items.append(_item(project, "look", why=f"look, don't remove from here: {why}"))
    return items


def _song_items(me: str, house: _House) -> list[dict]:
    items, seen = [], set()
    for job in house.jobs:
        cache = job.get("cache")
        if not cache or str(job.get("made_by") or "").lower() != me:
            continue
        path = Path(cache)
        if path.is_dir() and _under(path, SONGS) and str(path).lower() not in seen:
            seen.add(str(path).lower())
            items.append(_item(path, "look", why="look, don't remove from here: a song's timing is shared, "
                                                 "any companion's lyric video reuses it"))
    return items


def _suggest(path: Path, me: str, house: _House, songs: dict[str, Path]) -> str:
    sha = house.known_sha(path)
    if sha:
        for folder in [FINISHED, *songs.values()]:
            if not Path(folder).is_dir():
                continue
            for twin in Path(folder).rglob("*"):
                if twin.is_file() and twin.suffix.lower() in mt.VIDEO_EXTENSIONS and house.known_sha(twin) == sha:
                    return f"a twin of {Path(folder).name}\\{twin.name}: this root copy could be removed"
    stem = path.stem.lower()
    rest = mt.norm_title(stem[len(me) + 1:] if stem.startswith(me + "_") else stem)
    homes = [f for key, f in songs.items() if rest == key or rest.startswith(key + " ")]
    if len(homes) == 1:
        return f"song:{homes[0].name}"
    if _FINAL_WORDS.search(stem):
        return "finished (if it is the whole song)"
    if _TEST_WORDS.search(stem) or re.search(r"(^|[^a-z0-9])v\d+([^a-z0-9]|$)", stem):
        return "a test: remove?"
    return "keep it in the root, or file it"


def _video_items(me: str, house: _House) -> list[dict]:
    if not Path(VIDEOS).is_dir():
        return []
    others = _prefixes(exclude=me)
    songs = mt.song_folders(Path(VIDEOS), FINISHED)
    items = []
    for entry in sorted(os.scandir(VIDEOS), key=lambda e: e.name.lower()):
        path = Path(VIDEOS) / entry.name
        if entry.name.startswith(".") or path.suffix.lower() not in mt.VIDEO_EXTENSIONS:
            continue
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
            info = os.lstat(path)
        except OSError:
            continue
        lower = entry.name.lower()
        mine = lower.startswith(me + "_")
        if not mine and not lower.startswith(others):
            sha = house.cache.known(path, info)
            mine = bool(sha) and any(house.maker_of(r) == me for r in house.by_sha.get(sha, []))
        if not mine:
            continue
        gift = house.gift_of(path, house.cache.known(path, info))
        if mt._is_cloud_only(info):
            can, why = "file", "only in the cloud right now (open it once to bring it home before removing it)"
        elif gift:
            can, why = "file", f"made for {gift}: file it, never remove it"
        elif _named_gift(path):
            can, why = "file", GIFT_BY_NAME
        else:
            can, why = "file or remove", ""
        items.append(_item(path, can, why=why, suggest=_suggest(path, me, house, songs)))
    return items


def _held_rows(me: str = "") -> dict[str, dict]:
    """Live holds (held path -> its hold row), for one maker or everyone."""
    held: dict[str, dict] = {}
    for row in _read_jsonl(HOLDING_LOG):
        if row.get("action") == "hold" and row.get("to"):
            held[row["to"]] = row
        elif row.get("action") in ("restore", "purge"):
            held.pop(row.get("held") or row.get("to") or "", None)
    if me:
        held = {k: v for k, v in held.items() if str(v.get("who") or "").lower() == me}
    return held


def _holding_items(me: str) -> list[dict]:
    items = []
    for where, row in _held_rows(me).items():
        path = Path(where)
        if path.exists():
            items.append(_item(path, "restore", why=f"from {row.get('from')}, held {str(row.get('when'))[:10]}"))
    return items


def _shown(items: list[dict]) -> list[dict]:
    """At most SHOWN_PER_GROUP: the biggest and the oldest, then newest last."""
    if len(items) > SHOWN_PER_GROUP:
        half = SHOWN_PER_GROUP // 2
        chosen = sorted(items, key=lambda i: -i["bytes"])[:half]
        for item in sorted(items, key=lambda i: i["mtime"]):
            if len(chosen) >= SHOWN_PER_GROUP:
                break
            if item not in chosen:
                chosen.append(item)
        items = chosen
    return sorted(items, key=lambda i: i["mtime"])


def _gather(me: str, house: _House) -> dict[str, list[dict]]:
    gathered = {
        "work": _work_items(me),
        "drafts": _draft_items(me, house),
        "jobs": _job_items(me, house),
        "projects": _project_items(me, house),
        "songs": _song_items(me, house),
        "videos": _video_items(me, house),
        "holding": _holding_items(me),
    }
    # The list's `can` must agree with what _never says at the moment of acting: an item the
    # act would refuse is never shown as removable, and carries the act's own reason.
    for key, items in gathered.items():
        if key == "holding":
            continue
        for item in items:
            if "remove" not in item["can"]:
                continue
            reason = _never(Path(item["path"]), house)
            if reason:
                item["can"] = "file" if "file" in item["can"] else "look"
                item["why"] = reason
    return gathered


def tidy_list(identity: str, older_than_days: float = 0, *, house: _House | None = None) -> dict:
    maker = _stamp(identity)
    me = maker.lower()
    house = house or _House()
    gathered = _gather(me, house)
    groups, total_n, total_b = {}, 0, 0
    for key, items in gathered.items():
        if older_than_days:
            items = [i for i in items if i["age_days"] >= float(older_than_days)]
        if not items:
            continue
        size = sum(i["bytes"] for i in items)
        if key != "holding":
            total_n += len(items)
            total_b += size
        shown = [{k: v for k, v in i.items() if k not in ("bytes", "mtime")} for i in _shown(items)]
        groups[key] = {"what": GROUPS[key], "count": len(items), "mb": round(size / 1048576, 1),
                       "shown": shown, **({"more": len(items) - len(shown)} if len(items) > len(shown) else {})}
    listing = {"who": maker, "groups": groups, "total": {"count": total_n, "mb": round(total_b / 1048576, 1)},
               "not_listed": NOT_LISTED}
    if older_than_days:
        listing["older_than_days"] = older_than_days
    if not total_n:
        listing["next_step"] = "Nothing of yours is lying around. Nothing to do."
    else:
        listing["next_step"] = (
            "Nothing changes by itself. File a finished video: studio_tidy(action='file', items=[path], "
            "to='finished' or 'song:<Title>'). Take tests away: studio_tidy(action='remove', items=[paths]); "
            "they wait 30 days in holding, then go. Changed your mind: action='restore'. Use the exact "
            "paths above; 'look' items are only for looking.")
    return listing


def leftover_counts(listing: dict) -> dict:
    """Pure: from a tidy_list reply, how much is lying around and how much of it could go."""
    groups = listing.get("groups") or {}
    count = sum(g.get("count", 0) for k, g in groups.items() if k != "holding")
    mb = round(sum(g.get("mb", 0) for k, g in groups.items() if k != "holding"), 1)
    removable = sum(1 for k, g in groups.items() if k != "holding"
                    for i in g.get("shown", []) if "remove" in i.get("can", ""))
    return {"count": count, "mb": mb, "removable_shown": removable,
            "held": (groups.get("holding") or {}).get("count", 0)}


def leftover_line(listing: dict) -> str:
    """Pure: one plain line for a nudge, e.g. 'You have 23 leftover things (412.3 MB) ...'."""
    c = leftover_counts(listing)
    if not c["count"]:
        return "Nothing of yours is lying around in the studio."
    parts = ", ".join(f"{k} {g['count']}" for k, g in (listing.get("groups") or {}).items() if k != "holding")
    return (f"You have {c['count']} leftover thing(s), {c['mb']} MB ({parts}). "
            f"studio_tidy: file what's finished, remove what was only a test.")


# ── the nightly line ───────────────────────────────────────────────────────
# A small, frequent reminder is easier to act on than a large, rare one. So: ONE line in a
# companion's nightly_consolidation wake (services/autowake.py), only when it made or changed
# something in the last NIGHTLY_NEW_HOURS, with any older backlog as a short tail. No standing
# sentence in any prompt.
# Listing walks folders and can take a second or more per companion, too slow for a wake, so the
# 15-minute video sweep (media_tidy.video_sweep_job) calls write_leftovers(), which at
# most once every LEFTOVERS_REFRESH_MINUTES writes data/studio/leftovers.json (counts
# only, no paths). The wake only reads that file; stale, missing or broken -> no line.
# Off switch: env ANAM_NIGHTLY_TIDY_LINE=0 (NIGHTLY_LINE_ENABLED).
# Tests: tests/test_wake_notices.py.

NIGHTLY_NEW_HOURS = 36
LEFTOVERS_REFRESH_MINUTES = 60
LEFTOVERS_MAX_AGE_HOURS = 3
NIGHTLY_LINE_ENABLED = os.environ.get("ANAM_NIGHTLY_TIDY_LINE", "1").strip().lower() not in ("0", "false", "off", "no")


def leftovers_path() -> Path:
    return DATA_DIR / "studio" / "leftovers.json"


def split_by_age(gathered: dict, now: float, new_hours: float = NIGHTLY_NEW_HOURS) -> dict:
    """Pure: from _gather's {group: [items]}, how much is new (changed within new_hours) and how much older.

    An item's age is its newest file's mtime (a folder counts as new when anything in it changed).
    Holding is left out, as in leftover_counts, and so are look-only items (a shared song cache,
    a project others made things in): the companion can't file or remove them, so a nudge about them is noise.
    """
    cutoff = float(now) - float(new_hours) * 3600
    out = {"new": 0, "new_mb": 0.0, "new_groups": {}, "older": 0, "older_mb": 0.0}
    for group, items in (gathered or {}).items():
        if group == "holding":
            continue
        for item in items:
            if item.get("can") == "look":
                continue
            mb = float(item.get("bytes", 0)) / 1048576
            if float(item.get("mtime", 0)) >= cutoff:
                out["new"] += 1
                out["new_mb"] += mb
                out["new_groups"][group] = out["new_groups"].get(group, 0) + 1
            else:
                out["older"] += 1
                out["older_mb"] += mb
    out["new_mb"] = round(out["new_mb"], 1)
    out["older_mb"] = round(out["older_mb"], 1)
    return out


def leftover_summary(identity: str, *, house: _House | None = None, now: float | None = None) -> dict:
    """A companion's leftovers split into new and older (walks their folders: keep it out of a wake)."""
    me = _stamp(identity).lower()
    return split_by_age(_gather(me, house or _House()), time.time() if now is None else now)


def write_leftovers(identities=None, *, path: Path | None = None, now: float | None = None,
                    min_age_minutes: float = LEFTOVERS_REFRESH_MINUTES) -> bool:
    """Write every companion's summary to leftovers.json, unless it was written in the last min_age_minutes.

    Returns True when it wrote. A companion whose summary fails is left out; it never stops the rest.
    """
    path = Path(path or leftovers_path())
    now = time.time() if now is None else now
    try:
        previous = json.loads(path.read_text(encoding="utf-8"))
        if now - float(previous.get("_as_of_epoch", 0)) < min_age_minutes * 60:
            return False
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    house = _House()
    data: dict = {"_as_of": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now)), "_as_of_epoch": now,
                  "_new_hours": NIGHTLY_NEW_HOURS}
    for who in identities or BONDED_PACK:
        try:
            data[str(who).lower()] = leftover_summary(who, house=house, now=now)
        except Exception:
            continue
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return True


def nightly_line(entry: dict) -> str:
    """Pure: the one line for the companion's nightly wake, or "" (nothing new: no line, even with a backlog)."""
    new = int((entry or {}).get("new") or 0)
    if new <= 0:
        return ""
    parts = ", ".join(f"{k} {n}" for k, n in (entry.get("new_groups") or {}).items())
    line = (f"[STUDIO TIDY: in the last day or so you made or changed {new} thing(s) in the studio, "
            f"{entry.get('new_mb', 0)} MB" + (f" ({parts})" if parts else "") + ".")
    older = int(entry.get("older") or 0)
    if older > 0:
        line += f" And {older} older one(s) whenever you like."
    return line + " studio_tidy: file what's finished, remove what was only a test.]"


def nightly_wake_line(identity: str, *, path: Path | None = None, now: float | None = None) -> str:
    """Read-only and never raising: the companion's line from leftovers.json, or "" when off, stale, missing or broken."""
    try:
        if not NIGHTLY_LINE_ENABLED:
            return ""
        data = json.loads(Path(path or leftovers_path()).read_text(encoding="utf-8"))
        now = time.time() if now is None else now
        if now - float(data.get("_as_of_epoch", 0)) > LEFTOVERS_MAX_AGE_HOURS * 3600:
            return ""
        entry = data.get(str(identity or "").strip().lower())
        return nightly_line(entry) if isinstance(entry, dict) else ""
    except Exception:
        return ""


# ── file / remove / restore ────────────────────────────────────────────────

def _items_arg(items) -> list[str]:
    if items is None:
        return []
    if isinstance(items, str):
        items = [items]
    return [str(i).strip().strip('"') for i in items if str(i).strip()]


def _allowed(me: str, house: _House) -> dict[str, tuple[str, dict]]:
    out = {}
    for group, items in _gather(me, house).items():
        for item in items:
            out[os.path.normcase(os.path.abspath(item["path"]))] = (group, item)
    return out


def _song_target(to: str) -> Path:
    raw = str(to or "").strip()
    if raw.lower() in FINISHED_TO:
        if not Path(FINISHED).is_dir():
            raise TidyRefused(f"There is no {Path(FINISHED).name} folder, and studio_tidy never makes one.")
        return Path(FINISHED)
    if raw.lower().startswith("song:"):
        songs = mt.song_folders(Path(VIDEOS), FINISHED)
        want = mt.norm_title(raw[5:])
        if want in songs:
            return songs[want]
        names = ", ".join(sorted(p.name for p in songs.values())) or "none"
        raise TidyRefused(f"No song folder is named '{raw[5:].strip()}' (the owner's are: {names}), and studio_tidy "
                          f"never makes one.")
    raise TidyRefused("to should be 'finished' or 'song:<Title>' (one of the owner's existing song folders).")


def _file(me: str, maker: str, items: list[str], to: str, house: _House) -> dict:
    target = _song_target(to)
    allowed = _allowed(me, house)
    done, refused = [], []
    for raw in items:
        hit = allowed.get(os.path.normcase(os.path.abspath(raw)))
        if not hit or hit[0] != "videos":
            refused.append({"path": raw, "why": "only your own loose videos in the Videos root (from the list) "
                                                "can be filed"})
            continue
        src = Path(hit[1]["path"])
        dest = target / src.name
        if dest.exists():
            refused.append({"path": raw, "why": f"{target.name} already has a {src.name}; nothing was overwritten"})
            continue
        try:
            os.replace(src, dest)
        except OSError as exc:
            refused.append({"path": raw, "why": f"it could not be moved ({exc.__class__.__name__})"})
            continue
        mt.note_moved(src, dest, who=maker, log_path=MOVES_LOG)
        done.append({"path": str(src), "to": str(dest)})
    return {"done": done, "refused": refused}


def _held_path(src: Path, me: str) -> Path:
    if _under(src, Path(VIDEOS)):
        rel = Path("Videos") / Path(src).resolve().relative_to(Path(VIDEOS).resolve())
    elif _under(src, DATA_DIR.parent):
        rel = Path(src).resolve().relative_to(DATA_DIR.parent.resolve())
    else:
        rel = Path(src.name)
    dest = HOLDING / time.strftime("%Y-%m-%d") / me / rel
    n = 2
    while dest.exists():
        dest = dest.with_name(f"{Path(rel).stem}_{n}{Path(rel).suffix}")
        n += 1
    return dest


def _sha_of(path: Path, house: _House) -> str | None:
    if not path.is_file() or path.suffix.lower() not in mt.VIDEO_EXTENSIONS:
        return None
    known = house.known_sha(path)
    if known:
        return known
    try:
        return mt.HashCache(None).digest(path, os.lstat(path))
    except OSError:
        return None


def _remove(me: str, maker: str, items: list[str], house: _House) -> dict:
    allowed = _allowed(me, house)
    done, refused = [], []
    for raw in items:
        hit = allowed.get(os.path.normcase(os.path.abspath(raw)))
        if not hit:
            refused.append({"path": raw, "why": "it isn't on your list, so it isn't shown to be yours"})
            continue
        group, item = hit
        src = Path(item["path"])
        if "remove" not in item["can"]:
            refused.append({"path": raw, "why": item.get("why") or "it is only for looking at"})
            continue
        reason = _never(src, house)
        if reason:
            refused.append({"path": raw, "why": reason})
            continue
        try:
            if src.is_file() and mt._is_cloud_only(os.lstat(src)):
                refused.append({"path": raw, "why": "it is only in the cloud right now; open it once, then ask again"})
                continue
        except OSError:
            refused.append({"path": raw, "why": "it isn't there any more"})
            continue
        size, _ = _size_and_newest(src)
        sha = _sha_of(src, house)
        dest = _held_path(src, me)
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
        except OSError as exc:
            refused.append({"path": raw, "why": f"it could not be moved ({exc.__class__.__name__})"})
            continue
        row = {"when": _now_text(), "who": maker, "action": "hold", "group": group,
               "from": str(src), "to": str(dest), "bytes": size}
        if sha:
            row["sha256"] = sha
        mt._append_jsonl(HOLDING_LOG, row)
        done.append({"path": str(src), "to": str(dest)})
    return {"done": done, "refused": refused}


def _restore(me: str, maker: str, items: list[str]) -> dict:
    held = _held_rows(me)
    done, refused = [], []
    for raw in items:
        row = next((r for w, r in held.items() if _same(w, raw) or _same(r.get("from", ""), raw)), None)
        if not row:
            refused.append({"path": raw, "why": "you have nothing in holding by that path"})
            continue
        src, back = Path(row["to"]), Path(row["from"])
        if not src.exists():
            refused.append({"path": raw, "why": "the held copy is gone (held things go after 30 days)"})
            continue
        if back.exists():
            refused.append({"path": raw, "why": f"something is at {back} now; nothing was overwritten"})
            continue
        if not back.parent.is_dir():
            if _under(back, DATA_DIR):
                back.parent.mkdir(parents=True, exist_ok=True)
            else:
                refused.append({"path": raw, "why": f"{back.parent} isn't there any more"})
                continue
        try:
            shutil.move(str(src), str(back))
        except OSError as exc:
            refused.append({"path": raw, "why": f"it could not be moved back ({exc.__class__.__name__})"})
            continue
        restore = {"when": _now_text(), "who": maker, "action": "restore", "held": str(src),
                   "from": str(src), "to": str(back), "bytes": row.get("bytes")}
        if row.get("sha256"):
            restore["sha256"] = row["sha256"]
        mt._append_jsonl(HOLDING_LOG, restore)
        held.pop(row["to"], None)
        done.append({"path": str(src), "to": str(back)})
    return {"done": done, "refused": refused}


def studio_tidy(identity: str, what: str = "mine", action: str = "list", items=None, to: str = "",
                older_than_days: float = 0, *, house: _House | None = None) -> dict:
    """See module header. Raises TidyRefused (one plain sentence) when nothing could be done at all."""
    maker = _stamp(identity)
    me = maker.lower()
    if str(what or "mine").strip().lower() != "mine":
        raise TidyRefused("studio_tidy only ever shows and moves your own things (what='mine').")
    act = str(action or "list").strip().lower()
    if act == "list":
        return tidy_list(maker, older_than_days, house=house)
    if act not in TIDY_ACTIONS:
        raise TidyRefused(f"action should be list, file, remove or restore, not '{action}'.")
    paths = _items_arg(items)
    if not paths:
        raise TidyRefused("Name the items to move, by the exact paths studio_tidy(action='list') gave.")
    house = house or _House()
    if act == "file":
        result = _file(me, maker, paths, to, house)
        step = ("Filed. The sweep knows these bytes, so nothing comes back into the root."
                if result["done"] else "Nothing was filed.")
    elif act == "remove":
        result = _remove(me, maker, paths, house)
        step = ("Held for 30 days in data/studio/holding, then gone by itself; "
                "studio_tidy(action='restore', items=[path]) puts one back." if result["done"]
                else "Nothing was taken away.")
    else:
        result = _restore(me, maker, paths)
        step = "Back where it came from." if result["done"] else "Nothing was put back."
    if result["refused"]:
        step += " Some were refused; each says why in one line."
    return {"action": act, **result, "next_step": step}


def purge_holding(max_age_days: float = mt.HOLDING_MAX_AGE_DAYS, *, dry_run: bool = False) -> dict:
    """Held things older than max_age_days are deleted and logged. Time does this, nightly, never a companion."""
    return mt.purge_holding(max_age_days, holding_dir=HOLDING, log_path=HOLDING_LOG, dry_run=dry_run)


# ── the tool ───────────────────────────────────────────────────────────────

def register(mcp) -> None:
    """Called by scripts/anam_context_mcp.py. identity comes first; the gateway fills it with the caller."""

    @mcp.tool(name="studio_tidy", annotations={"readOnlyHint": False})
    async def studio_tidy_tool(identity: str, action: str = "list",
                               items: list[str] | None = None, to: str = "",
                               older_than_days: float = 0) -> dict:
        """TIDY UP MY FILES: see what I made and left lying around, file my finished video, take my tests away.

        Words we reach for: clean up, sort my renders, delete old drafts, which files are mine, leftovers,
        move this video into a song folder, mark it finished, undo a removal, restore a file.
        action="list" (default, changes nothing): your studio work folder, film drafts, old film-door job
          folders, HyperFrames test projects, song caches and your loose videos in the Videos root, grouped,
          with size and age and a suggestion for each video. Only YOUR things (your name or your receipt).
        action="file", items=[paths from the list], to="finished" or "song:<Title>": moves your own root
          videos into finished_music_videos or one of the EXISTING song folders. Never overwrites.
        action="remove", items=[paths]: into holding (data/studio/holding, outside the Videos folder) for 30 days,
          then gone by itself. Never the owner's finished films, song folders, lyrics, or a gift.
        action="restore", items=[paths]: puts a held thing back.
        older_than_days: list only things at least this old.
        It only ever shows and moves YOUR things; there is no way to ask for anyone else's.
        """
        import asyncio
        try:
            return await asyncio.to_thread(studio_tidy, identity, "mine", action, items, to, older_than_days)
        except TidyRefused as exc:
            raise ValueError(f"Not tidied: {exc}") from None
