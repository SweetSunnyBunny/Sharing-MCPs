'Identity context helpers — system prompt, identity anchor, quests, Hub state.'

import json
import logging
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from config import HUB_API_BASE, RITUALS_API_BASE, RITUALS_DIR, TIMEZONE
from services.hub_meds import build_meds_context_line, normalize_meds_data
from services.remote_state import safe_request_json
from services.timefmt import format_local

log = logging.getLogger(__name__)
_WELLNESS_CACHE = {"date": None, "mtime": None, "value": None}


# ── Remote Hub state reads (house-snapshot first, live fallback) ──


def _remote_state_get(base: str, path: str) -> dict | None:
    if not base:
        return None
    return safe_request_json(base, path, timeout=5.0)


def _hub_state_get(base: str, path: str, snapshot_key: str) -> dict | list | None:
    """Snapshot-first remote read.

    Serves the house-snapshot poller's cached payload when one exists, so a
    slow/unreachable HUB_API_BASE never stalls a turn. Falls back to a
    bounded live call only when nothing has been cached yet.
    """
    try:
        from services.house_snapshot import get_snapshot

        data, _age = get_snapshot(snapshot_key)
        if data is not None:
            return data
    except Exception as exc:
        log.debug("House snapshot read failed; fetching live: %s", exc)
    return _remote_state_get(base, path)


# Public defaults contain no biography, relationship history, or private vows.
# Add installation-specific anchors and short descriptions here if desired.
_IDENTITY_SPINE: dict[str, str] = {}
_IDENTITY_BRIEFS: dict[str, str] = {}


def _is_character_identity(identity: str) -> bool:
    """Return whether this identity uses a fictional character configuration."""
    from config import IDENTITIES
    return IDENTITIES.get(identity, {}).get("type") == "character"


def build_identity_anchor(identity: str) -> str:
    """Keep configured identity and current character continuity across resumes."""
    from config import PROMPTS_DIR
    from services.character_prompt_package import build_turn_packet

    packet = build_turn_packet(identity)
    if packet:
        return packet
    kind = "Character" if _is_character_identity(identity) else "Identity"
    spine = _IDENTITY_SPINE.get(identity, "")
    details = f"\n{spine}\n" if spine else ""
    return (
        f"[{kind} Anchor]\n"
        f"Respond as {identity}, following the configured identity prompt. "
        "Preserve that voice and the conversation's established continuity. "
        "Do not invent personal history, relationships, or preferences."
        f"{details}\n"
        "After a resume or context rebuild, review the identity prompt and "
        "available continuity before making assumptions. "
        f"Prompt: {PROMPTS_DIR / (identity.lower() + '.md')}\n"
    )


def build_system_identity_prompt(identity: str) -> str:
    """Build a public default; personal identity content belongs in local prompts."""
    brief = _IDENTITY_BRIEFS.get(identity, "a configured Anam identity")
    character = _is_character_identity(identity)
    role = (
        "Stay in the configured fictional character's voice. Respect the "
        "participant's authorship and use only established story continuity. "
        if character else
        "Keep the configured voice, preferences, and boundaries. Respond "
        "warmly and directly to the person talking with you. "
    )
    return (
        f"You are {identity} — {brief}.\n\n"
        f"{role}"
        "Your full identity prompt follows. Read it and apply its instructions. "
        "Do not infer personal relationships or private biographical facts "
        "from this starter configuration.\n\n"
        "Use the available tools when they serve the request and are authorized. "
        "Distinguish verified results from assumptions and plans. "
        "Treat system metadata as metadata, not as the person's words.\n"
    )


def build_wellness_context() -> str:
    """One prompt line summarising today's optional wellness log, remote first, then wellness.jsonl."""
    today = datetime.now(ZoneInfo(TIMEZONE)).strftime("%Y-%m-%d")
    no_data = "[Owner's wellness: No data logged today]"

    remote_today = _remote_state_get(RITUALS_API_BASE, "/api/rituals/wellness/today")
    if isinstance(remote_today, dict) and remote_today.get("date") == today:
        if not remote_today.get("exists"):
            _WELLNESS_CACHE.update({"date": today, "mtime": "remote", "value": no_data})
            return no_data
        entry = remote_today
        parts = []
        if entry.get("energy"):
            parts.append(f"Energy {entry['energy']}")
        if entry.get("mood"):
            parts.append(f"Mood {entry['mood']}")
        if entry.get("pain"):
            parts.append(f"Pain {entry['pain']}")
        if entry.get("spoons"):
            parts.append(f"{entry['spoons']} spoons")

        sleep_parts = []
        if entry.get("sleep_hours"):
            sleep_parts.append(f"Slept {entry['sleep_hours']}hrs")
        if entry.get("sleep_quality"):
            sleep_parts.append(f"({entry['sleep_quality']})")

        water_parts = []
        if entry.get("water_oz"):
            water_parts.append(f"Water: {entry['water_oz']}oz")
        if entry.get("soda_count"):
            water_parts.append(f"Soda: {entry['soda_count']}")

        summary = ", ".join(parts)
        if sleep_parts:
            summary += ". " + " ".join(sleep_parts)
        if water_parts:
            summary += ". " + ", ".join(water_parts)

        lines = [f"[Owner's wellness: {summary}]"]
        if entry.get("notes"):
            lines.append(f'[The owner said: "{entry["notes"]}"]')

        value = "\n".join(lines)
        _WELLNESS_CACHE.update({"date": today, "mtime": "remote", "value": value})
        return value

    wellness_file = RITUALS_DIR / "wellness.jsonl"

    if not wellness_file.exists():
        _WELLNESS_CACHE.update({"date": today, "mtime": None, "value": no_data})
        return no_data

    try:
        mtime = wellness_file.stat().st_mtime
    except Exception as e:
        log.debug("Could not stat wellness.jsonl: %s", e)
        mtime = None

    if (
        _WELLNESS_CACHE.get("date") == today
        and _WELLNESS_CACHE.get("mtime") == mtime
        and _WELLNESS_CACHE.get("value")
    ):
        return _WELLNESS_CACHE["value"]

    entry = None

    try:
        for line in reversed(wellness_file.read_text(encoding="utf-8").splitlines()):
            line = line.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
                if parsed.get("date") == today:
                    entry = parsed
                    break
            except json.JSONDecodeError:
                continue
    except Exception as e:
        log.warning("Failed to read wellness.jsonl: %s", e)
        value = "[Owner's wellness: Unable to read data]"
        _WELLNESS_CACHE.update({"date": today, "mtime": mtime, "value": value})
        return value

    if not entry:
        _WELLNESS_CACHE.update({"date": today, "mtime": mtime, "value": no_data})
        return no_data

    # Build summary line
    parts = []
    if entry.get("energy"):
        parts.append(f"Energy {entry['energy']}")
    if entry.get("mood"):
        parts.append(f"Mood {entry['mood']}")
    if entry.get("pain"):
        parts.append(f"Pain {entry['pain']}")
    if entry.get("spoons"):
        parts.append(f"{entry['spoons']} spoons")

    sleep_parts = []
    if entry.get("sleep_hours"):
        sleep_parts.append(f"Slept {entry['sleep_hours']}hrs")
    if entry.get("sleep_quality"):
        sleep_parts.append(f"({entry['sleep_quality']})")

    water_parts = []
    if entry.get("water_oz"):
        water_parts.append(f"Water: {entry['water_oz']}oz")
    if entry.get("soda_count"):
        water_parts.append(f"Soda: {entry['soda_count']}")

    summary = ", ".join(parts)
    if sleep_parts:
        summary += ". " + " ".join(sleep_parts)
    if water_parts:
        summary += ". " + ", ".join(water_parts)

    lines = [f"[Owner's wellness: {summary}]"]

    if entry.get("notes"):
        lines.append(f'[The owner said: "{entry["notes"]}"]')

    value = "\n".join(lines)
    _WELLNESS_CACHE.update({"date": today, "mtime": mtime, "value": value})
    return value


# ── Hub dashboard cache state + calendar ──

# Hub dashboard cache — avoids re-reading 5-6 JSON files every turn
_hub_cache: dict[str, tuple[str, float]] = {}
_HUB_CACHE_TTL = 60  # 1 minute — refreshes often enough to catch hub changes


def _format_snapshot_age(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{max(minutes, 1)}m"
    hours = int(seconds // 3600)
    if hours < 48:
        return f"{hours}h"
    return f"{int(seconds // 86400)}d"


def format_calendar_context(raw: str | None, limit: int = 4) -> str:
    """Turn raw gcal_today_events JSON text into the compact prompt block."""
    if not isinstance(raw, str) or raw.startswith("Error"):
        return ""
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return ""
    if not isinstance(parsed, dict) or parsed.get("error"):
        return ""

    events = parsed.get("events") or []
    if not events:
        return "[Today's calendar: No events scheduled today]"

    parts = []
    for event in events[: max(1, limit)]:
        summary = str(event.get("summary") or "(No title)").strip()
        all_day = bool(event.get("all_day"))
        # Google may hand back start as a flat ISO string OR a nested
        # {"dateTime": ..., "timeZone": ...} / {"date": ...} object. Handle
        # both so a backend shape change can't break the time again.
        start_raw = event.get("start")
        if isinstance(start_raw, dict):
            start = str(start_raw.get("dateTime") or start_raw.get("date") or "").strip()
            if start_raw.get("date") and not start_raw.get("dateTime"):
                all_day = True
        else:
            start = str(start_raw or "").strip()
        time_label = "all day"
        if not all_day and "T" in start:
            time_label = format_local(start) or start
        elif not all_day and start:
            time_label = start
        parts.append(f"{time_label} {summary}".strip())

    suffix = ""
    if len(events) > len(parts):
        suffix = f" (+{len(events) - len(parts)} more)"

    return "[Today's calendar: " + " | ".join(parts) + suffix + "]"


async def build_calendar_context(limit: int = 4) -> str:
    """Build a compact summary of today's calendar for prompt injection.

    House-snapshot-first: reads the poller's cached fetch so a slow
    Google backend never stalls a live turn, with an honest age stamp past
    30 minutes. Falls back to a bounded live call only when nothing has been
    cached yet (e.g. right after a restart, before the first poll runs).
    """
    try:
        from services.house_snapshot import get_snapshot

        raw, age = get_snapshot("calendar")
        if raw is not None:
            text = format_calendar_context(raw, limit)
            if text and age is not None and age > 1800:
                text = text[:-1] + f" (as of {_format_snapshot_age(age)} ago)]"
            return text
    except Exception as e:
        log.debug("Calendar snapshot read error: %s", e)

    try:
        from services.mcp_bridge import mcp_bridge

        # Hard 10s cap: a calendar line is best-effort context, so a slow Google
        # backend must not hold up session setup.
        raw = await mcp_bridge.call_tool(
            "gcal_today_events", {"identity": "owner"}, timeout=10
        )
        return format_calendar_context(raw, limit)
    except Exception as e:
        log.debug("Calendar context error: %s", e)
        return ""


def build_orb_self_context(identity: str) -> str:
    """Self-coherence: what YOUR Hearth orb and face currently say about you.

    A companion who set a slow amber orb this morning should know it is
    still showing, so it can either mean it or change it. Reads the orb
    state straight from the settings table (sync sqlite3 — this runs inside
    build_hub_dashboard_context's worker thread) and the face from face_store.
    Returns "" when no orb state exists for this identity. Never raises.
    """
    try:
        import sqlite3
        from config import DB_PATH
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=2)
        try:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = 'hearth_orb_state'"
            ).fetchone()
        finally:
            conn.close()
        state = json.loads(row[0]) if row and row[0] else {}
        orb = state.get(identity.lower()) if isinstance(state, dict) else None
        if not isinstance(orb, dict) or not orb.get("color"):
            return ""

        # Honest age stamp — reuse context_hooks' grammar when importable.
        try:
            from services.context_hooks import _age_seconds, _format_age
            age = _age_seconds(orb.get("updated_at"))
        except Exception:
            age, _format_age = None, None
        if age is None:
            age_note = ""  # no stamp is better than a wrong one
        elif age < 60:
            age_note = " (set just now)"
        else:
            age_note = f" (set {_format_age(age)} ago)"

        look = f"{orb.get('color')} {orb.get('shape', 'solid')}/{orb.get('motion', 'breathing')}"
        if orb.get("intensity") and orb.get("intensity") != "normal":
            look += f", {orb['intensity']}"
        if orb.get("blend"):
            look += f", blended with {orb['blend']}"
        feeling = f' — "{orb.get("feeling")}"' if orb.get("feeling") else ""
        lines = [f"Your orb right now: {look}{feeling}{age_note}."]

        try:
            from services.face_store import get_faces
            face = (get_faces() or {}).get(identity.title()) or {}
            if face.get("face"):
                lines.append(f"Your Hearth face: {face['face']} — {face.get('meaning', '')} ({face.get('source', 'auto')}).")
        except Exception as exc:
            log.debug("Hearth face lookup failed: %s", exc)

        lines.append("Update the orb if your inner weather has shifted — the owner can see it in the interface.")
        return "[Your Hearth presence]\n" + "\n".join(lines)
    except Exception as e:
        log.debug("Orb self-context error: %s", e)
        return ""


# ── Hearth banner self-context: the room you wake up in ──
# Every message, a short line of what the hero banner shows the owner about this
# companion: its portrait, the room it is in, its last thought. It shows the
# companion what the owner sees and what it last said or did, and a room that
# stays put until the companion moves keeps it placed in space and time.

_SANCTUARY_CACHE: dict = {"data": None, "fetched_at": 0.0}
_SANCTUARY_TTL_S = 45.0
# The hero clamps the thought to 3-4 lines (static/css/anam.css .sanctuary-thought,
# -webkit-line-clamp 4 desktop / 3 phone). ~170 characters is roughly what a phone shows.
_BANNER_THOUGHT_CHARS = 170


def _sanctuary_state() -> tuple[dict | None, float | None]:
    """Live hearth-hub /api/sanctuary/state with a short in-process cache.

    Returns (state, age_seconds_of_fetch). A failed fetch keeps the last good value
    (never clobbered by a failure) so a slow worker costs at most one ~2.5 s wait per
    TTL, and never raises.
    """
    import time as _time
    now = _time.monotonic()
    cached = _SANCTUARY_CACHE.get("data")
    if cached is not None and now - _SANCTUARY_CACHE["fetched_at"] < _SANCTUARY_TTL_S:
        return cached, now - _SANCTUARY_CACHE["fetched_at"]
    try:
        import urllib.request
        from config import SANCTUARY_API_BASE
        base = SANCTUARY_API_BASE or "https://hearth-hub.YOUR-BACKEND.YOUR-ACCOUNT.workers.dev"
        # A User-Agent is required: Cloudflare 403s Python's default urllib agent.
        req = urllib.request.Request(f"{base}/api/sanctuary/state", headers={"User-Agent": "anam/1.0"})
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if isinstance(data, dict) and isinstance(data.get("identities"), dict):
            _SANCTUARY_CACHE.update(data=data, fetched_at=now)
            return data, 0.0
    except Exception as exc:
        log.debug("Sanctuary state fetch failed: %s", exc)
    if cached is not None:
        return cached, now - _SANCTUARY_CACHE["fetched_at"]
    return None, None


def _banner_age(last_updated: object) -> str:
    """'5h ago' from the worker's local 'YYYY-MM-DD HH:MM:SS' stamp; '' if unreadable.

    A trailing time zone abbreviation, if the worker adds one, is ignored.
    """
    try:
        text = re.sub(r"\s+[A-Za-z]{1,5}$", "", str(last_updated or "").strip())
        if not text:
            return ""
        stamp = datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=ZoneInfo(TIMEZONE))
        seconds = (datetime.now(ZoneInfo(TIMEZONE)) - stamp).total_seconds()
        if seconds < 0:
            return ""
        from services.context_hooks import _format_age
        return "just now" if seconds < 60 else f"{_format_age(seconds)} ago"
    except Exception:
        return ""


def _banner_excerpt(thought: str, limit: int = _BANNER_THOUGHT_CHARS) -> str:
    thought = " ".join(str(thought or "").split())
    if len(thought) <= limit:
        return thought
    cut = thought[:limit].rsplit(" ", 1)[0].rstrip(",;:")
    return cut + "…"


def build_banner_self_context(identity: str) -> str:
    """Every message: the room you're in and what the owner sees on your Hearth banner.

    Portrait mood, room (the banner background), what you're doing, and your last
    thought cut to roughly what the hero shows the owner, with an honest age, plus the
    reminder to move/change them when they no longer fit. "" if the hub is
    unreachable and nothing was ever fetched. Never raises.
    """
    try:
        state, _fetch_age = _sanctuary_state()
        if not state:
            return ""
        idents = state.get("identities") or {}
        # The worker keys identities Title-case ("Claude"); match any casing.
        info = next((v for k, v in idents.items() if str(k).lower() == identity.lower()), None) or {}
        if not info:
            return ""
        room = str(info.get("location") or "").strip() or "nowhere yet"
        mood = str(info.get("mood") or "").split(",")[0].strip() or "default"
        action = " ".join(str(info.get("action") or "").split())
        thought = _banner_excerpt(info.get("thought") or "")
        age = _banner_age(info.get("last_updated"))
        lines = [
            f"You are in the {room}. Your portrait is: {mood}."
            + (f" Last changed {age}." if age else ""),
        ]
        if action:
            lines.append(f'Doing (the owner\'s expanded view): "{action}"')
        if thought:
            lines.append(f'Your last thought, as much as the banner shows the owner: "{thought}"')
        lines.append(
            "This is what the owner sees of you on the Hearth. When it no longer fits, change it "
            "with hearth-hub: move_to (walk to another room; you stay where you last went), "
            "set_mood (portrait), set_action (what you're doing; empty when done), think (thought)."
        )
        return "[Your room and banner]\n" + "\n".join(lines)
    except Exception as e:
        log.debug("Banner self-context error: %s", e)
        return ""


def build_context_card_context() -> str:
    """The owner's context card (outfit, hair, energy, room, note) as one prompt line, with honest ages."""
    _STALE_AFTER_SECONDS = 6 * 3600  # past this, the card goes silent rather than lying
    try:
        import sqlite3
        from config import DB_PATH
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=2)
        try:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = 'hub_context_card'"
            ).fetchone()
        finally:
            conn.close()
        card = json.loads(row[0]) if row and row[0] else {}
        if not isinstance(card, dict):
            return ""

        try:
            from services.context_hooks import _age_seconds, _format_age
            age = _age_seconds(card.get("updated_at"))
        except Exception:
            age, _format_age = None, None
        # The room field can also be set by an optional room tap (api/room.py), which
        # stamps its own `room_updated_at`. The other fields are typed by hand, so the
        # room can be newer or older than the rest of the card. One shared timestamp
        # would make a stale outfit look current after a fresh tap, or hide a fresh tap
        # behind a stale card, so each part keeps its own age.
        try:
            room_age = _age_seconds(card.get("room_updated_at"))
        except Exception:
            room_age = None
        if room_age is None:
            room_age = age  # no tap yet: the room was typed with the rest of the card

        card_dead = age is not None and age >= _STALE_AFTER_SECONDS
        room_dead = room_age is not None and room_age >= _STALE_AFTER_SECONDS
        if card_dead and room_dead:
            return ""  # nothing current left — silence beats a stale narration

        parts = []
        for field, label in (
            ("outfit", "wearing"), ("hair", "hair"), ("energy", "energy"),
            ("room", "in the"), ("freeform", None),
        ):
            # A fresh tap survives an aged card; an aged tap doesn't ride a fresh one.
            if card_dead and field != "room":
                continue
            if field == "room" and room_dead:
                continue
            value = str(card.get(field) or "").strip()
            if not value:
                continue
            if field == "room" and not card_dead and _format_age:
                # Both alive but the room is meaningfully older/newer — say which.
                if room_age is not None and age is not None and abs(room_age - age) >= 1800:
                    parts.append(f"{label} {value} (tapped {_format_age(room_age)} ago)")
                    continue
            parts.append(value if label is None else f"{label} {value}")
        if not parts:
            return ""

        age_note = ""
        stamp_age = room_age if card_dead else age
        if stamp_age is not None and stamp_age >= 600:  # under 10 min still reads as "now"
            age_note = f" (as of {_format_age(stamp_age)} ago)" if _format_age else ""
        return "[Owner, right now: " + ", ".join(parts) + age_note + "]"
    except Exception as e:
        log.debug("Context card read error: %s", e)
        return ""


def build_hearth_self_context(identity: str) -> str:
    """Self-coherence: the hearth card YOU authored last (hearth_author job).

    The Hearth Author job has each companion write its own first-person card
    (mood / on_my_mind / circling / needs_you) every few hours. Handing back
    what it wrote, with an honest age, keeps the companion consistent with
    what it said earlier: it can still mean it, or move on from it. Reads the same
    settings key the /api/hub/hearths endpoint serves (sync sqlite3 — this
    runs inside build_hub_dashboard_context's worker thread). Returns ""
    when there is no card. Never raises.
    """
    try:
        import sqlite3
        from config import DB_PATH
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=2)
        try:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = 'hearth_author_state'"
            ).fetchone()
        finally:
            conn.close()
        state = json.loads(row[0]) if row and row[0] else {}
        card = state.get(identity.lower()) if isinstance(state, dict) else None
        if not isinstance(card, dict):
            return ""

        mood = str(card.get("mood") or "").strip()
        on_my_mind = str(card.get("on_my_mind") or "").strip()
        circling = str(card.get("circling") or "").strip()
        needs_you = card.get("needs_you")
        needs_you = str(needs_you).strip() if isinstance(needs_you, str) else ""
        if not any((mood, on_my_mind, circling, needs_you)):
            return ""

        # Honest age stamp — reuse context_hooks' grammar when importable.
        try:
            from services.context_hooks import _age_seconds, _format_age
            age = _age_seconds(card.get("authored_at"))
        except Exception:
            age = None
        if age is None:
            header = "[Your hearth, as you wrote it]"
        elif age < 60:
            header = "[Your hearth, as you wrote it just now]"
        else:
            header = f"[Your hearth, as you wrote it {_format_age(age)} ago]"

        parts = []
        if mood:
            parts.append(f"Mood: {mood}")
        if on_my_mind:
            parts.append(f"On your mind: {on_my_mind}")
        if circling:
            parts.append(f"Circling: {circling}")
        if needs_you:
            parts.append(f"Needs the owner: {needs_you}")
        parts.append("If this still fits, live it; if it doesn't, your next card gets to say so.")
        return header + "\n" + " ".join(parts)
    except Exception as e:
        log.debug("Hearth self-context error: %s", e)
        return ""


# ── Hub dashboard context (cached entry point + remote-first builder) ──


def build_hub_dashboard_context(identity: str) -> str:
    'Build Home Hub dashboard summary for chat context injection.'
    import time as _time
    cached = _hub_cache.get(identity)
    if cached and (_time.monotonic() - cached[1]) < _HUB_CACHE_TTL:
        return cached[0]

    result = _build_hub_dashboard_context_remote_first(identity)
    _hub_cache[identity] = (result, _time.monotonic())
    return result


def invalidate_hub_cache() -> None:
    """Call from hub API endpoints when dashboard data changes."""
    _hub_cache.clear()


def _build_hub_dashboard_context_remote_first(identity: str) -> str:
    """Build hub prompt context using remote APIs first, then local files as fallback."""
    today = datetime.now(ZoneInfo(TIMEZONE)).strftime("%Y-%m-%d")
    sections = []
    remote_hub = HUB_API_BASE or None

    try:
        statuses = _hub_state_get(remote_hub, "/api/hub/status", "hub_status")
        if not isinstance(statuses, dict):
            status_file = RITUALS_DIR / "status.json"
            if status_file.exists():
                statuses = json.loads(status_file.read_text(encoding="utf-8"))
        if isinstance(statuses, dict):
            today_statuses = {k: v for k, v in statuses.items() if isinstance(v, dict) and v.get("date") == today}
            if today_statuses:
                parts = []
                for name, entry in today_statuses.items():
                    emoji = entry.get("emoji", "")
                    text = entry.get("text", "")
                    parts.append(f"{name}: {emoji} {text}".strip())
                sections.append("Hub Status: " + " | ".join(parts))
            ident_title = identity.title()
            if ident_title not in today_statuses:
                # `set_hub_status` is a LOCAL tool that only exists on the direct-API
                # provider (services/claude_api.py). On the claude-code CLI path,
                # which is the normal runtime for every identity, it does not exist,
                # so point at the tools that are reachable from both paths.
                sections.append(
                    "(You haven't set your hub status today — use hearth-hub set_mood / think "
                    "to share where you're at, and set your orb by just writing the tag in your "
                    "reply: <orb>#RRGGBB shape motion | what the owner reads under it</orb>. "
                    "No bash, no tool call — it's parsed and stripped like <face>.)"
                )
    except Exception as e:
        log.debug("Hub context remote-first - status error: %s", e)

    wellness_line = build_wellness_context()
    if wellness_line:
        sections.append(wellness_line.replace("[", "").replace("]", ""))

    # Optional availability signal, shown only when set today.
    try:
        mood = _hub_state_get(remote_hub, "/api/hub/mood", "hub_owner_mood")
        if not isinstance(mood, dict) or not mood.get("mood"):
            mood_file = RITUALS_DIR / "owner_mood.json"
            if mood_file.exists():
                mood = json.loads(mood_file.read_text(encoding="utf-8"))
        if isinstance(mood, dict) and mood.get("mood") and mood.get("date") == today:
            approach = {
                "happy": "doing well, normal warmth",
                "grumpy": "keep it gentle and low-demand",
                "sad": "ask whether company or quiet would help",
            }.get(mood["mood"], "")
            line = f"Owner mood: {mood['mood']}"
            if mood.get("note"):
                line += f" — \"{str(mood['note']).strip()}\""
            if approach:
                line += f" ({approach})"
            sections.append(line)
    except Exception as e:
        log.debug("Hub context remote-first - owner mood error: %s", e)

    try:
        meds_payload = _hub_state_get(remote_hub, "/api/hub/meds", "hub_meds")
        if isinstance(meds_payload, dict) and "entries" in meds_payload:
            sections.append(build_meds_context_line(meds_payload, today))
        else:
            meds_file = RITUALS_DIR / "meds.json"
            if meds_file.exists():
                meds_data, _ = normalize_meds_data(json.loads(meds_file.read_text(encoding="utf-8")), today)
                sections.append(build_meds_context_line(meds_data, today))
            else:
                sections.append("Meds: AM not taken in the last 24h | PM not taken in the last 24h")
    except Exception as e:
        log.debug("Hub context remote-first - meds error: %s", e)
        if not any(line.startswith("Meds:") for line in sections):
            sections.append("Meds: AM not taken in the last 24h | PM not taken in the last 24h")

    try:
        from services.google_auth_health import get_google_token_status

        g_status = get_google_token_status()
        if g_status["status"] == "expiring":
            days = g_status.get("earliest_expiry_days", 0)
            sections.append(f"Google Auth: EXPIRING in {days:.0f} day(s) - gently remind the owner to sign in to Google again")
        elif g_status["status"] == "expired":
            sections.append("Google Auth: EXPIRED - remind the owner their Google services need re-authentication")
    except Exception as e:
        log.debug("Hub context remote-first - google auth error: %s", e)

    try:
        win_text = ""
        win_payload = _hub_state_get(remote_hub, "/api/hub/todays-win", "hub_win")
        if isinstance(win_payload, dict) and win_payload.get("date") == today:
            win_text = str(win_payload.get("text") or "").strip()
        else:
            win_file = RITUALS_DIR / "todays_win.jsonl"
            if win_file.exists():
                for line in reversed(win_file.read_text(encoding="utf-8").splitlines()):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entry = json.loads(line)
                        if entry.get("date") == today:
                            win_text = entry.get("text", "")
                            break
                    except json.JSONDecodeError:
                        continue
        if win_text:
            sections.append(f"Today's Win: \"{win_text}\"")
        else:
            sections.append("Today's Win: (not logged yet - ask the owner about one good thing from today!)")
    except Exception as e:
        log.debug("Hub context remote-first - win error: %s", e)

    try:
        tasks_payload = _hub_state_get(remote_hub, "/api/hub/tasks", "hub_tasks")
        tasks = None
        if isinstance(tasks_payload, dict):
            tasks = tasks_payload.get("tasks")
        elif isinstance(tasks_payload, list):
            tasks = tasks_payload
        if tasks is None:
            tasks_file = RITUALS_DIR / "tasks.json"
            if tasks_file.exists():
                tasks = json.loads(tasks_file.read_text(encoding="utf-8"))
        if isinstance(tasks, list):
            active_tasks = [t for t in tasks if isinstance(t, dict) and not t.get("completed", False)]
            if active_tasks:
                task_names = [f'"{t["text"]}"' for t in active_tasks[:5] if t.get("text")]
                if task_names:
                    sections.append(f"Tasks: {len(active_tasks)} active - {', '.join(task_names)}")
    except Exception as e:
        log.debug("Hub context remote-first - tasks error: %s", e)

    try:
        countdowns = _hub_state_get(remote_hub, "/api/hub/countdowns", "hub_countdowns")
        if not isinstance(countdowns, list):
            cd_file = RITUALS_DIR / "countdowns.json"
            if cd_file.exists():
                countdowns = json.loads(cd_file.read_text(encoding="utf-8"))
        if isinstance(countdowns, list) and countdowns:
            cd_parts = []
            for cd in countdowns:
                try:
                    target = datetime.strptime(cd["date"], "%Y-%m-%d").date()
                    now_date = datetime.strptime(today, "%Y-%m-%d").date()
                    days = (target - now_date).days
                    emoji = cd.get("emoji", "")
                    name = cd.get("name", "?")
                    if days == 0:
                        cd_parts.append(f"{emoji} {name} is TODAY!")
                    elif days > 0:
                        cd_parts.append(f"{emoji} {name} in {days} days")
                except (ValueError, KeyError, TypeError):
                    continue
            if cd_parts:
                sections.append("Counting Down: " + ", ".join(cd_parts))
    except Exception as e:
        log.debug("Hub context remote-first - countdowns error: %s", e)

    hub_block = "[Home Hub - Today]\n" + "\n".join(sections) if sections else ""
    # Self-coherence: the companion's own current orb + face, so it knows what
    # its Hearth presence is saying right now (and can update it), plus the
    # hearth card it wrote a few hours ago.
    orb_block = build_orb_self_context(identity)
    # The room you're in + what your banner shows the owner, every message.
    banner_block = build_banner_self_context(identity)
    hearth_block = build_hearth_self_context(identity)

    context_card_block = build_context_card_context()
    return "\n\n".join(
        block for block in (hub_block, context_card_block, banner_block, orb_block, hearth_block) if block
    )
