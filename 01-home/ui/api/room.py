"""REST: room presence from NFC tags on doorframes (a trail plus "where the owner is now").

POST /api/room records a tap sent by an app; GET /api/room/tap/{room} is the
no-app path for a tag written as a plain URL; /latest and /trail are read-only.
Each tap is appended to data/room_trail.jsonl, mirrored to data/room_latest.json
and written onto the owner's hub context card as the current room. The tap URL
is public (a phone browser carries no API key), so it accepts only the room
names in the allowlist below and echoes nothing that could become markup.
"""

import asyncio
import html
import json
import os
import re
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

import config
from services import room_actions

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/room")

_DATA_DIR = Path(__file__).resolve().parents[1] / "data"
_TRAIL_FILE = _DATA_DIR / "room_trail.jsonl"
_LATEST_FILE = _DATA_DIR / "room_latest.json"

# After this long with no new tap, we stop claiming to know where the owner is.
# Deliberately generous, since someone can stay in one room for a couple of hours,
# but bounded, because "probably still in the same room" many hours later is a guess
# dressed up as a fact.
_STALE_AFTER_SECONDS = 3 * 60 * 60

_write_lock = threading.Lock()

# The ONLY slugs the public /tap/ route accepts. Anything else gets a 404 and is
# never written anywhere, so a stranger's request can't put words on the owner's
# context card. Set your own rooms with config.ROOM_TAP_ROOMS or the ANAM_TAP_ROOMS
# setting (comma separated, for example "living_room,kitchen,office,bedroom");
# each tag then points at /api/room/tap/<slug>.
_DEFAULT_TAP_ROOMS = ("living_room", "kitchen", "office", "bedroom")
_TAP_SLUG_RE = re.compile(r"[a-z0-9_-]{1,64}")


def _configured_tap_rooms() -> frozenset:
    rooms = getattr(config, "ROOM_TAP_ROOMS", None)
    if not rooms:
        rooms = [r for r in os.environ.get("ANAM_TAP_ROOMS", "").split(",") if r.strip()]
    if not rooms:
        rooms = _DEFAULT_TAP_ROOMS
    return frozenset(str(r).strip().lower() for r in rooms if _TAP_SLUG_RE.fullmatch(str(r).strip().lower()))


_TAP_ROOMS = _configured_tap_rooms()


class RoomTap(BaseModel):
    room: str
    tag: Optional[dict] = None
    source: Optional[str] = "nfc"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _freshness(received_at: Optional[str]) -> dict:
    """Age of a reading, and whether we should still believe it."""
    if not received_at:
        return {"age_seconds": None, "stale": True}
    try:
        seen = datetime.fromisoformat(received_at)
    except ValueError:
        return {"age_seconds": None, "stale": True}
    if seen.tzinfo is None:
        seen = seen.replace(tzinfo=timezone.utc)
    age = int((_now() - seen).total_seconds())
    return {"age_seconds": age, "stale": age > _STALE_AFTER_SECONDS}


@router.post("")
async def record_room(body: RoomTap):
    """A doorframe was tapped. Append it to the trail and update 'where the owner is now'.

    Never sends the phone an HTTP error. A tap that cannot be written is logged and
    answered with ok false; the phone sends each tap without waiting on the reply.
    """
    room = (body.room or "").strip()[:64] or "unknown"
    entry = {
        "room": room,
        "tag": body.tag or {},
        "source": (body.source or "nfc")[:32],
        "received_at": _now().isoformat(),
    }
    try:
        _DATA_DIR.mkdir(parents=True, exist_ok=True)
        with _write_lock:
            with _TRAIL_FILE.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")
            _LATEST_FILE.write_text(json.dumps(entry), encoding="utf-8")
    except OSError as exc:
        logger.warning("room tap not recorded (%s): %s", room, exc)
        return {"ok": False, "error": "not recorded"}

    logger.info("room tap: %s", room)

    # The tap also sets the room on the owner's context card, the line every
    # companion reads about the owner's present.
    await _update_context_card_room(room)

    # An arrival can DO something: optional actions per room live in
    # data/room_actions.json (see services/room_actions.py; no file means no actions).
    # Run in the background so a slow action never delays the reply to the tap.
    try:
        asyncio.create_task(room_actions.fire_for_room(room))
    except RuntimeError:  # no running loop (only ever in a sync test harness)
        pass

    return {"ok": True, "room": room}


async def _update_context_card_room(room: str) -> bool:
    """Write the tapped room onto the owner's hub context card. Never raises.

    Only `room` and its own `room_updated_at` stamp change. The card's
    `updated_at` vouches for the fields the owner types (outfit, energy and so
    on), so a tap must not make an old outfit look current. Every other field
    is merged, never replaced.
    """
    try:
        from db.database import get_db, release_db
        db = await get_db()
        try:
            rows = await db.execute_fetchall(
                "SELECT value FROM settings WHERE key = ?", ("hub_context_card",)
            )
            card = {}
            if rows and rows[0][0]:
                try:
                    parsed = json.loads(rows[0][0])
                    if isinstance(parsed, dict):
                        card = parsed
                except json.JSONDecodeError:
                    card = {}
            card["room"] = room[:100]
            card["room_updated_at"] = int(_now().timestamp())
            # settings.updated_at is NOT NULL: leave it out and every card write
            # fails quietly while the trail still records.
            await db.execute(
                "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                "updated_at = excluded.updated_at",
                ("hub_context_card", json.dumps(card), _now().isoformat()),
            )
            await db.commit()
        finally:
            await release_db(db)
        return True
    except Exception:
        # A missed card write must never cost the tap itself.
        logger.warning("room tap %s: context card not updated", room, exc_info=True)
        return False


@router.get("/tap/{room}", response_class=HTMLResponse)
async def tap_room(room: str):
    """The no-app path: a doorframe tag written as a plain URL.

    Android opens a URL record in the browser with no app installed, so this
    route records the tap and shows a small confirmation page. It is public
    (see core/middleware.py) because a browser tap carries no API key; it
    writes presence only, for allowlisted rooms only.
    """
    slug = (room or "").strip().lower()
    if not _TAP_SLUG_RE.fullmatch(slug) or slug not in _TAP_ROOMS:
        # Public route: reject rather than record. Returns 404 so a probe learns nothing.
        return HTMLResponse("Not found", status_code=404)
    await record_room(RoomTap(room=slug, source="nfc-url"))
    label = slug.replace("-", " ").replace("_", " ")
    safe = html.escape(label)
    return HTMLResponse(
        "<!doctype html><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>{safe}</title>"
        "<style>html,body{margin:0;height:100%;background:#12100f;color:#e8dfd2;"
        "font-family:Georgia,serif;display:grid;place-items:center;text-align:center}"
        "p{margin:.3em;font-size:1.1rem;opacity:.72}"
        "h1{margin:0;font-size:2.1rem;font-weight:400;letter-spacing:.02em;color:#d9b26a}"
        "small{opacity:.4;font-size:.78rem;letter-spacing:.08em}</style>"
        f"<div><small>YOU ARE IN THE</small><h1>{safe}</h1>"
        "<p>Noted.</p></div>"
    )


@router.get("/latest")
async def latest_room():
    """The owner's last known room, or null once that reading is too old.

    A stale room is returned as null instead of with a warning, because a caller
    can overlook a warning but cannot mistake a null for a current room.
    """
    try:
        raw = json.loads(_LATEST_FILE.read_text(encoding="utf-8")) if _LATEST_FILE.exists() else {}
    except (OSError, json.JSONDecodeError):
        raw = {}

    fresh = _freshness(raw.get("received_at"))
    if fresh["stale"]:
        return {"room": None, "last_known": raw.get("room"), "_freshness": fresh}
    return {
        "room": raw.get("room"),
        "tag": raw.get("tag", {}),
        "received_at": raw.get("received_at"),
        "_freshness": fresh,
    }


@router.get("/trail")
async def room_trail(limit: int = 40):
    """The owner's path through the house, oldest first: the thing the context card can't hold."""
    limit = max(1, min(int(limit), 500))
    if not _TRAIL_FILE.exists():
        return {"trail": [], "count": 0}

    entries: list[dict] = []
    try:
        for line in _TRAIL_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    except OSError as exc:
        logger.warning("room trail unreadable: %s", exc)
        return {"trail": [], "count": 0, "error": "unreadable"}

    tail = entries[-limit:]
    for e in tail:
        e["_freshness"] = _freshness(e.get("received_at"))
    return {"trail": tail, "count": len(tail), "total": len(entries)}
