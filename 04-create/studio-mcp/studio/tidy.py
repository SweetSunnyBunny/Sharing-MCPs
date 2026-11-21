"""Tidy up: see what you made and left lying around, take your test files away, put them back,
and file a finished video into the output folder.

What it may touch, and only when it is provably the maker's own:
- ``work/<maker>/``: the maker's working files (cuts, palettes, shot maps...);
- a project's ``out/drafts/`` and the project itself (``projects/hf-*``) when every job that
  names that project was started by this maker;
- the maker's finished job folders, more than ``JOB_AGE_DAYS`` old.
What it never touches: song folders and anything in them (references, key frames, lyrics, beat
maps), timing caches (any lyric video may reuse them), the figure closet, files already in the
output folder, other makers' things, and anything made for someone (a job with ``made_for`` set:
it can be filed, never removed).

remove never deletes: it moves things into ``STUDIO_HOME/holding/<date>/<maker>/`` and writes
one line to ``holding/holding_log.jsonl``. Holding is emptied by time: anything held longer than
``HOLDING_DAYS`` is deleted the next time studio_tidy runs. restore puts a held thing back.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import config
from .common import (VIDEO_EXT, StudioRefused, inside, maker as maker_label, next_free, read_json, slug)

TIDY_ACTIONS = ("list", "remove", "restore", "file")
FINISHED_TO = ("finished",)
HOLDING_DAYS = 30
JOB_AGE_DAYS = 14
MAX_SHOWN = 20
MB = 1_048_576
LOG_NAME = "holding_log.jsonl"
_PROJECT_KEYS = ("project", "project_dir", "folder", "out", "props")


def _size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += (Path(root) / f).stat().st_size
            except OSError:
                pass
    return total


def _age_days(path: Path) -> float:
    try:
        return (time.time() - path.stat().st_mtime) / 86400
    except OSError:
        return 0.0


def _row(path: Path, group: str, can: str, why: str = "") -> dict:
    size = _size(path)
    row = {"path": str(path), "group": group, "can": can, "megabytes": round(size / MB, 2),
           "age_days": round(_age_days(path), 1), "_bytes": size}
    if why:
        row["why"] = why
    return row


def _jobs() -> list[dict]:
    out = []
    jd = config.load().jobs_dir
    if not jd.is_dir():
        return out
    for p in jd.glob("*/job.json"):
        job = read_json(p)
        if isinstance(job, dict):
            job["_folder"] = str(p.parent)
            out.append(job)
    return out


def _project_of(job: dict) -> str:
    """The name of the project folder a job names (by path or by name), or ""."""
    projects = config.load().projects_dir
    for key in _PROJECT_KEYS:
        value = job.get(key)
        if not value or not isinstance(value, str):
            continue
        p = Path(value)
        if not p.is_absolute():
            if key == "project" and (projects / value).is_dir():
                return value
            continue
        try:
            rel = p.resolve().relative_to(projects.resolve())
        except (ValueError, OSError):
            continue
        if rel.parts:
            return rel.parts[0]
    return ""


def _owners() -> dict[str, dict]:
    """project name -> {"makers": set, "made_for": bool}."""
    owners: dict[str, dict] = {}
    for job in _jobs():
        name = _project_of(job)
        if not name:
            continue
        row = owners.setdefault(name, {"makers": set(), "made_for": False})
        row["makers"].add(slug(job.get("made_by", "")))
        if str(job.get("made_for") or "").strip():
            row["made_for"] = True
    return owners


# ── holding ────────────────────────────────────────────────────────────────

def _log_path() -> Path:
    return config.load().holding_dir / LOG_NAME


def _log() -> list[dict]:
    path = _log_path()
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _append_log(entry: dict) -> None:
    path = _log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _held(maker_slug: str | None = None) -> list[dict]:
    """Removals still in holding (not restored, not purged), newest last."""
    done = {(e.get("to"), e.get("when_removed")) for e in _log() if e.get("action") in ("restore", "purge")}
    out = []
    for e in _log():
        if e.get("action") != "remove" or (e.get("to"), e.get("when")) in done:
            continue
        if maker_slug and e.get("who") != maker_slug:
            continue
        if Path(e.get("to", "")).exists():
            out.append(e)
    return out


def purge_holding(now: datetime | None = None) -> list[str]:
    """Delete what has been held longer than HOLDING_DAYS. Emptied by time, never by a person."""
    now = now or datetime.now()
    gone = []
    for e in _held():
        try:
            when = datetime.fromisoformat(e["when"])
        except (KeyError, ValueError):
            continue
        if now - when < timedelta(days=HOLDING_DAYS):
            continue
        target = Path(e["to"])
        if not inside(target, [config.load().holding_dir]):
            continue
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
        else:
            target.unlink(missing_ok=True)
        _append_log({"when": now.isoformat(timespec="seconds"), "action": "purge", "who": e.get("who"),
                     "to": e["to"], "when_removed": e["when"]})
        gone.append(e["to"])
    return gone


# ── the list ───────────────────────────────────────────────────────────────

def listing(maker: str, older_than_days: float = 0, limit: int | None = MAX_SHOWN) -> dict:
    """The maker's own things, grouped. Changes nothing (except emptying holding by time)."""
    s = config.load()
    me = slug(maker_label(maker))
    purged = purge_holding()
    rows: list[dict] = []
    work = s.work_root / me
    if work.is_dir():
        for p in sorted(work.iterdir()):
            rows.append(_row(p, "work", "remove"))
    owners = _owners()
    if s.projects_dir.is_dir():
        for proj in sorted(s.projects_dir.iterdir()):
            if not proj.is_dir():
                continue
            own = owners.get(proj.name)
            if not own or own["makers"] != {me}:
                continue                      # not provably this maker's alone
            drafts = proj / "out" / "drafts"
            if drafts.is_dir():
                for p in sorted(drafts.iterdir()):
                    if p.is_file():
                        rows.append(_row(p, "drafts", "remove"))
            out = proj / "out"
            finals = [p for p in sorted(out.iterdir()) if p.is_file() and p.suffix.lower() in VIDEO_EXT] \
                if out.is_dir() else []
            for p in finals:
                rows.append(_row(p, "finals", "file", "a finished video: file it into the finished folder"))
            if own["made_for"]:
                rows.append(_row(proj, "projects", "look", "made for someone: it can be filed, never removed"))
            else:
                rows.append(_row(proj, "projects", "remove"))
    cutoff = datetime.now() - timedelta(days=JOB_AGE_DAYS)
    for job in _jobs():
        if slug(job.get("made_by", "")) != me or job.get("status") not in ("done", "failed"):
            continue
        try:
            finished = datetime.fromisoformat(str(job.get("finished_at")).replace("Z", "+00:00"))
            finished = finished.astimezone().replace(tzinfo=None)
        except ValueError:
            continue
        if finished > cutoff:
            continue
        if str(job.get("made_for") or "").strip():
            rows.append(_row(Path(job["_folder"]), "jobs", "look", "made for someone: kept"))
        else:
            rows.append(_row(Path(job["_folder"]), "jobs", "remove"))
    if older_than_days:
        rows = [r for r in rows if r["age_days"] >= float(older_than_days)]
    held = _held(me)
    groups: dict[str, dict] = {}
    for r in rows:
        g = groups.setdefault(r["group"], {"count": 0, "megabytes": 0.0, "items": []})
        g["count"] += 1
        g["megabytes"] = round(g["megabytes"] + r["megabytes"], 2)
        g["items"].append(r)
    for g in groups.values():
        if limit is None:
            shown = list(g["items"])
        else:
            biggest = sorted(g["items"], key=lambda r: -r["_bytes"])[:10]
            rest = sorted((r for r in g["items"] if r not in biggest), key=lambda r: -r["age_days"])
            shown = (biggest + rest)[:limit]
        g["items"] = [{k: v for k, v in r.items() if k != "_bytes"} for r in sorted(shown, key=lambda r: -r["age_days"])]
    holding = {"count": len(held), "items": [{"path": e["to"], "was": e["from"], "held_since": e["when"]}
                                             for e in held[-MAX_SHOWN:]]}
    total = sum(g["count"] for g in groups.values())
    mb = round(sum(g["megabytes"] for g in groups.values()), 1)
    out = {"ok": True, "maker": maker_label(maker), "groups": groups, "holding": holding,
           "says": (f"You have {total} thing(s) of your own here, {mb} MB. remove takes your test files away "
                    f"(held {HOLDING_DAYS} days, then gone by themselves); file copies a finished video into the "
                    f"finished folder."),
           "never": ("Song folders, timing caches, the figure closet, the output folder's files, anything made "
                     "for someone, and anything not provably yours are never listed here.")}
    if purged:
        out["emptied_from_holding"] = len(purged)
    return out


def _full_rows(me: str) -> list[dict]:
    """Every row the list knows (the list itself shows at most MAX_SHOWN a group). The act asks
    the list's own question, so the list and the act always agree."""
    every = listing(me, limit=None)
    return [r for g in every["groups"].values() for r in g["items"]]


def _key(path) -> str:
    return os.path.normcase(str(Path(str(path).strip().strip('"')).expanduser().resolve()))


def remove(maker: str, items) -> dict:
    s = config.load()
    me = slug(maker_label(maker))
    allowed = {_key(r["path"]): r for r in _full_rows(me) if r["can"] == "remove"}
    looked = {_key(r["path"]): r for r in _full_rows(me)}
    day = datetime.now().strftime("%Y-%m-%d")
    moved, refused = [], []
    for item in items:
        k = _key(item)
        if k not in allowed:
            why = (looked[k].get("why") or "it can only be filed") if k in looked else \
                "it is not one of your own leftovers (use the exact paths studio_tidy(action='list') gave)"
            refused.append({"path": str(item), "why": why})
            continue
        src = Path(allowed[k]["path"])
        if not inside(src, [s.home]) or inside(src, [s.timing_dir, s.holding_dir]):
            refused.append({"path": str(item), "why": "outside what tidy may move"})
            continue
        rel = src.resolve().relative_to(s.home.resolve())
        dest = s.holding_dir / day / me / rel
        n = 2
        while dest.exists():
            dest = dest.with_name(f"{src.name}_{n}")
            n += 1
        dest.parent.mkdir(parents=True, exist_ok=True)
        size = _size(src)
        shutil.move(str(src), str(dest))
        entry = {"when": datetime.now().isoformat(timespec="seconds"), "action": "remove", "who": me,
                 "from": str(src), "to": str(dest), "bytes": size}
        _append_log(entry)
        moved.append({"path": str(src), "held_at": str(dest), "megabytes": round(size / MB, 2)})
    return {"ok": not refused, "removed": moved, "refused": refused,
            "says": f"{len(moved)} moved into holding for {HOLDING_DAYS} days; studio_tidy(action='restore', "
                    f"items=[path]) puts one back."}


def restore(maker: str, items) -> dict:
    me = slug(maker_label(maker))
    held = _held(me)
    back, refused = [], []
    for item in items:
        k = _key(item)
        entry = next((e for e in reversed(held) if _key(e["from"]) == k or _key(e["to"]) == k), None)
        if entry is None:
            refused.append({"path": str(item), "why": "nothing of yours in holding was there"})
            continue
        src, dest = Path(entry["to"]), Path(entry["from"])
        if dest.exists():
            refused.append({"path": str(item), "why": f"something is at {dest} now; move it first"})
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
        _append_log({"when": datetime.now().isoformat(timespec="seconds"), "action": "restore", "who": me,
                     "from": str(src), "to": entry["to"], "when_removed": entry["when"]})
        back.append({"path": str(dest)})
    return {"ok": not refused, "restored": back, "refused": refused}


def file_into(maker: str, items, to: str = "finished") -> dict:
    s = config.load()
    me = slug(maker_label(maker))
    where = str(to or "finished").strip().lower()
    if where not in FINISHED_TO:
        raise StudioRefused(f"to should be {', '.join(FINISHED_TO)}, not '{to}'.")
    mine = {_key(r["path"]): r for r in _full_rows(me)}
    work = s.work_root / me
    filed, refused = [], []
    for item in items:
        k = _key(item)
        p = Path(str(item).strip().strip('"')).expanduser().resolve()
        ok = (k in mine and mine[k]["group"] in ("finals", "drafts", "work")) or inside(p, [work])
        if not ok or not p.is_file() or p.suffix.lower() not in VIDEO_EXT:
            refused.append({"path": str(item), "why": "only a video file of your own (from the list) can be filed"})
            continue
        dest = next_free(s.finished_dir, p.stem, p.suffix)
        shutil.copy2(p, dest)
        filed.append({"path": str(p), "filed_as": str(dest)})
    return {"ok": not refused, "filed": filed, "refused": refused,
            "says": "Copied, never over an existing file. The original stays where it was."}


def studio_tidy(identity: str = "", action: str = "list", items=None, older_than_days: float = 0,
                to: str = "finished") -> dict:
    act = str(action or "list").strip().lower()
    if act not in TIDY_ACTIONS:
        raise StudioRefused(f"action should be one of {', '.join(TIDY_ACTIONS)}, not '{action}'.")
    if isinstance(items, str):
        items = [items]
    items = [i for i in (items or []) if str(i).strip()]
    if act == "list":
        return listing(identity, older_than_days or 0)
    if not items:
        raise StudioRefused(f"{act} needs items: the exact paths studio_tidy(action='list') gave.")
    if act == "remove":
        return remove(identity, items)
    if act == "restore":
        return restore(identity, items)
    return file_into(identity, items, to)


def register(mcp) -> None:
    import asyncio
    from .core_tools import refusing

    @mcp.tool(name="studio_tidy", annotations={"readOnlyHint": False})
    @refusing("Not tidied: ")
    async def studio_tidy_tool(identity: str = "", action: str = "list", items: list[str] | str | None = None,
                               older_than_days: float = 0, to: str = "finished") -> dict:
        """TIDY UP YOUR OWN LEFTOVERS: see what you made and left lying around, take test files away,
        put them back, or file a finished video.

        Words to reach for: tidy up my files, clean up my test videos, clear my drafts, what have I
        left lying around, leftovers, old renders, file my video, put it back, undo, restore.
        action: list (default; changes nothing), remove (into holding for 30 days, then gone by
          themselves), restore (back where it came from), file (copy a finished video of yours into
          the output folder's finished folder, never over a file).
        items: the exact paths the list gave.
        older_than_days: with list, only things at least this old.
        to: with file, "finished".
        identity: whose things (any name; the same label you made them with).
        Never touches song folders, timing caches, the figure closet, the output folder's files,
        anything made for someone, or anything not provably yours.
        """
        return await asyncio.to_thread(studio_tidy, identity, action, items, older_than_days, to)
