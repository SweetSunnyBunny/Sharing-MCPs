"""The studio ledger: one provenance row per thing a companion makes, written as the file lands."""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from config import BONDED_PACK, DATA_DIR

LEDGER: Path = DATA_DIR / "studio" / "ledger.jsonl"
ALLOWED_TOOLS = ("image-gen", "krita", "anidoodle", "hand", "other")
SOURCE_MAX_CHARS = 300

_lock = threading.Lock()


class LedgerRefused(ValueError):
    """Nothing was written. The message says why, plainly."""


def _stamp(identity: str) -> str:
    name = str(identity or "").strip()
    match = next((b for b in BONDED_PACK if b.lower() == name.lower()), "")
    if not match:
        raise LedgerRefused(
            "No bonded companion to stamp, so no ledger row was written." if not name
            else f"'{name}' isn't a configured companion, so no ledger row was written."
        )
    return match


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="seconds")


def _ledger_name(path: Path) -> str:
    """The same shape the backfill uses ("data/..."), or the absolute path if outside."""
    try:
        return path.resolve().relative_to(DATA_DIR.resolve().parent).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def read_rows() -> list[dict]:
    """Every readable ledger line, oldest first. Broken lines are skipped, never fixed."""
    if not LEDGER.exists():
        return []
    rows = []
    try:
        text = LEDGER.read_text(encoding="utf-8")
    except OSError:
        return []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def append_drop(path: str, dropped_by: str, drawn_by: str = "", tool: str = "",
                source: str = "", road: str = "coloring-drawer") -> dict:
    """Write one receipt row for a file a companion dropped into the coloring drawer."""
    stamp = _stamp(dropped_by)
    p = Path(str(path or "").strip().strip('"'))
    if not p.is_file():
        raise LedgerRefused(f"No file at {p}, so no ledger row was written.")

    claim = ""
    if str(drawn_by or "").strip():
        raw = str(drawn_by).strip()
        claim = next((b for b in BONDED_PACK if b.lower() == raw.lower()), raw[:40])
    tool_raw = str(tool or "").strip().lower()
    tool_clean = tool_raw if tool_raw in ALLOWED_TOOLS else ("other" if tool_raw else "")
    origin = " ".join(str(source or "").split())[:SOURCE_MAX_CHARS]

    digest = _sha256(p)
    st = p.stat()
    name = _ledger_name(p)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    with _lock:
        existing = read_rows()
        for old in existing:
            if old.get("file") == name and old.get("sha256") == digest:
                return {"row": old, "written": False}
        twins = sorted({r["file"] for r in existing
                        if r.get("sha256") == digest and r.get("file") and r.get("file") != name})
        row = {
            "file": name,
            "sha256": digest,
            "bytes": st.st_size,
            "mtime": _iso(st.st_mtime),
            "shelf": road,
            "name_on_file": None,
            "road": road,
            "provenance": "given-to",
            "from": stamp.lower(),
            "to": "owner",
            "dropped_by": stamp,
            "drawn_by": claim,
            "drawn_by_is": "claim" if claim else "",
            "tool": tool_clean,
            "prompt_or_source": origin,
            "draft_known": None,
            "why": (f"dropped into the coloring drawer; dropped_by is stamped from the bound "
                    f"identity, drawn_by is {stamp}'s claim" if claim else
                    "dropped into the coloring drawer; dropped_by is stamped from the bound identity"),
            "evidence": [{"kind": road, "page_id": p.parent.name, "at": now}],
            "byte_twins": twins,
            "source": road,
            "ledger_written_at": now,
            "ledger_written_by": "anam:services/studio_ledger.append_drop",
        }
        LEDGER.parent.mkdir(parents=True, exist_ok=True)
        with open(LEDGER, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"row": row, "written": True}


# ─── The receipt at the door ──────────────────────────────────────────────────
#
# A companion makes the file; the app keeps the record. So the receipt is written
# by the tool that saved the file, at the moment it lands, not by the companion
# afterwards. The rules above still hold: append only, identity stamped rather than
# typed, and the same bytes at the same path give the same row.
#
# The `made_by` a door passes must be the BOUND identity. Through the Anam gateway
# that is already true: services/anam_tool_gateway._arguments forces `identity`
# to the caller's own name, so photo_generate's `identity` IS a stamp there.

# "hyperframes": the film door renders HyperFrames projects too, and its receipts
# should name their real road.
MADE_ROADS = ("photo-generate", "remotion", "hyperframes", "krita", "anidoodle", "paint", "elevenlabs", "fal", "hand", "other")


def append_made(path: str, made_by: str, made_for: str = "", road: str = "other",
                source: str = "", draft: bool | None = None, made_from: list[str] | None = None,
                title: str = "") -> dict:
    """Write one receipt row for a thing a companion just made, at the door it came out of.

    `made_by` is the bound identity (stamped, canonical case). `made_for` is who it's
    for ("owner", another companion, or blank = the maker's own). `draft` True/False when the maker
    said, None when nobody did. `made_from` lists the reference sheets or source files
    the door attached. `title` lets later revisions of one piece find each other.
    Returns {"row": ..., "written": bool}; raises LedgerRefused, writing nothing,
    if the maker isn't a configured companion or the file isn't there.
    """
    stamp = _stamp(made_by)
    p = Path(str(path or "").strip().strip('"'))
    if not p.is_file():
        raise LedgerRefused(f"No file at {p}, so no ledger row was written.")

    road_raw = str(road or "").strip().lower()
    road_clean = road_raw if road_raw in MADE_ROADS else "other"
    raw_for = str(made_for or "").strip()
    recipient = ""
    if raw_for:
        recipient = next((b for b in BONDED_PACK if b.lower() == raw_for.lower()), raw_for[:40]).lower()
    origin = " ".join(str(source or "").split())[:SOURCE_MAX_CHARS]
    refs = [str(x) for x in (made_from or []) if str(x).strip()][:12]

    digest = _sha256(p)
    st = p.stat()
    name = _ledger_name(p)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    with _lock:
        existing = read_rows()
        for old in existing:
            if old.get("file") == name and old.get("sha256") == digest:
                return {"row": old, "written": False}
        twins = sorted({r["file"] for r in existing
                        if r.get("sha256") == digest and r.get("file") and r.get("file") != name})
        given = bool(recipient) and recipient != stamp.lower()
        row = {
            "file": name,
            "sha256": digest,
            "bytes": st.st_size,
            "mtime": _iso(st.st_mtime),
            "shelf": road_clean,
            "name_on_file": None,
            "road": road_clean,
            "provenance": "given-to" if given else "made-by",
            "from": stamp.lower(),
            "to": recipient if given else "",
            "made_by": stamp,
            "title": " ".join(str(title or "").split())[:120],
            "made_from": refs,
            "prompt_or_source": origin,
            "draft_known": draft if isinstance(draft, bool) else None,
            "why": f"written by the {road_clean} door as the file landed; made_by is stamped from the bound identity",
            "evidence": [{"kind": "door", "road": road_clean, "at": now}],
            "byte_twins": twins,
            "source": road_clean,
            "ledger_written_at": now,
            "ledger_written_by": "anam:services/studio_ledger.append_made",
        }
        LEDGER.parent.mkdir(parents=True, exist_ok=True)
        with open(LEDGER, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"row": row, "written": True}
