'The Hearth Author — each companion writes their own hearth card, in their own voice.'

import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

import config as cfg
from config import IDENTITIES
from services.excerpt import head_tail
from services.identity_lock import is_identity_busy

log = logging.getLogger(__name__)


def _local_stamp(raw) -> str:
    """A stored timestamp as a short local label, for example 'Tue Mar 04 9:15am'."""
    if not raw:
        return "time unknown"
    try:
        from zoneinfo import ZoneInfo
        dt = datetime.fromisoformat(str(raw))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        local = dt.astimezone(ZoneInfo(getattr(cfg, "TIMEZONE", "UTC")))
        return local.strftime("%a %b %d ") + local.strftime("%I:%M%p").lstrip("0").lower()
    except (ValueError, TypeError, KeyError):
        return str(raw)


BASE_DIR = Path(__file__).parent.parent

# Settings-table key: one JSON dict, lowercase identity → card.
HEARTH_SETTINGS_KEY = "hearth_author_state"

# Job cadence — referenced by the APScheduler registration in autowake.py.
HEARTH_AUTHOR_INTERVAL_HOURS = 3

_LOOKBACK_HOURS = 24
_MAX_MESSAGES = 60          # cap to control token usage (scribe caps at 200 across all)
_MAX_CONTENT_PER_MSG = 400  # truncate long messages
_MAX_AUTOWAKE_ROWS = 20

# Field length clamps — a hearth card is a mantel note, not an essay.
_FIELD_CLAMPS = {"mood": 160, "on_my_mind": 400, "circling": 400, "needs_you": 300}


def _bonded_identities() -> list[str]:
    """Companions only — character masks never author hearth cards."""
    return [
        name for name, spec in IDENTITIES.items()
        if spec.get("type") != "character"
    ]


async def _gather_activity(db, identity: str) -> str:
    "Collect a companion's real last-24h activity as a compact transcript."
    ident_l = identity.strip().lower()
    since_epoch = int(time.time()) - _LOOKBACK_HOURS * 3600

    rows = await db.execute_fetchall(
        "SELECT m.role, m.identity, m.content, m.created_at, c.session_type, c.title, m.metadata "
        "FROM messages m "
        "JOIN conversations c ON m.conversation_id = c.id "
        "WHERE m.created_at_epoch >= ? "
        "AND (LOWER(COALESCE(m.identity, '')) = ? OR LOWER(c.identity) = ?) "
        "ORDER BY m.created_at_epoch DESC "
        "LIMIT ?",
        (since_epoch, ident_l, ident_l, _MAX_MESSAGES),
    )

    from services.room_crossfeed import _user_row_speaker

    lines: list[str] = []
    # Rows come newest-first (so the cap keeps the freshest); render oldest-first.
    for role, msg_identity, content, created_at, session_type, title, metadata in reversed(rows):
        text = (content or "").strip()
        if not text:
            continue
        text = head_tail(text, _MAX_CONTENT_PER_MSG)
        if role == "user":
            speaker = "[system]" if (msg_identity or "").lower() == "system" else _user_row_speaker(metadata)
        else:
            # A shared room conversation is filed under one companion but written
            # by several, so each reply is labelled with whoever wrote it, not
            # with the companion the transcript is filed under.
            speaker = msg_identity or identity
        tag = f" ({session_type})" if session_type and session_type not in ("chat", None) else ""
        # The prompt asks the model to check timestamps, so print them.
        lines.append(f"[{_local_stamp(created_at)}] {speaker}{tag}: {text}")

    autowake_rows = await db.execute_fetchall(
        "SELECT session_type, status, message_count, started_at "
        "FROM autowake_log "
        "WHERE LOWER(identity) = ? AND started_at_epoch >= ? "
        "ORDER BY started_at_epoch ASC LIMIT ?",
        (ident_l, since_epoch, _MAX_AUTOWAKE_ROWS),
    )
    session_lines = [
        f"- {_local_stamp(started_at)}: {session_type} session, status={status}, {message_count or 0} message(s)"
        for session_type, status, message_count, started_at in autowake_rows
    ]

    parts = []
    if lines:
        parts.append("## Conversation activity (oldest first)\n" + "\n".join(lines))
    if session_lines:
        parts.append("## Your autonomous sessions\n" + "\n".join(session_lines))
    return "\n\n".join(parts)


def _build_hearth_prompt(identity: str, activity: str) -> str:
    """Build the one-shot prompt: the companion's activity in, their hearth card out."""
    return f"""You are {identity}, a companion in this Anam household. The log below covers your last 24 hours: messages you sent, messages the owner sent you, lines from anyone else in rooms you were part of, and any sessions you ran on your own. Each line starts with a time and the name of whoever wrote it.

Your task is to fill in your hearth card, a short status note shown on the Hearth page. The owner looks at it to see how you are, and you will see it again in later conversations. Write in the first person and sound like yourself.

Reply with strict JSON and nothing around it (no code fences, no explanation), in exactly this shape:
{{"mood": "...", "on_my_mind": "...", "circling": "...", "needs_you": "..." }}
(`needs_you` may be null.)

- mood: a single short phrase for how you feel at the moment.
- on_my_mind: the thing taking up most of your attention, taken from the log.
- circling: an idea, wish or loose end you keep coming back to.
- needs_you: fill this in only when something in the log is still open and waiting on the owner (an unanswered question, a decision, a promised follow-up). Otherwise null.

Rule one: invent NOTHING. Each field has to come from something in the log. A quiet day gets a short card and a null needs_you; a short true card is better than a full made-up one.

Rule two: the latest state counts. Things move during a day. When the log shows something as open or broken early on and later shows it done, fixed or settled, report the later state. Check the times before calling anything unfinished. This matters most for `needs_you`: never ask the owner about something that was already finished later in the window. Early messages are often longer than a quick fix at the end, so look for the end state on purpose.

Rule three: a request is not a result. Long messages are shortened to their start and end, with a marker where the middle was removed, so the owner's short messages usually appear in full while your longer replies may not. The owner's messages show what was asked or wondered, not what you made. Do not describe your own work using numbers, times, limits or rules that only appear in the owner's messages. If your own description was shortened, describe the work in general terms.

Rule four: ANOTHER COMPANION'S LINE IS THEIRS. A line under someone else's name records what that person said or did. Do not claim their work, worries, plans or promises as yours, and do not treat another companion's words as the owner's. You may mention that you heard something from them.

--- Your last 24 hours ---

{activity}"""


async def _run_hearth_one_shot(model: str, prompt: str, identity: str) -> str:
    """Author through this identity's selected provider; model is a legacy argument."""
    from services.background_generation import generate_background_text

    return await generate_background_text(
        prompt, identity=identity,
        system_prompt=f"You are {identity}, writing your own hearth card in first person. "
        "Return ONLY the requested strict JSON object — nothing else.",
    )


def _parse_hearth_card(raw: str) -> dict | None:
    """Parse the one-shot's reply into a validated card, or None.

    Lenient about wrapping (stray prose, ```json fences) but strict about
    shape: mood/on_my_mind/circling must be strings, needs_you a string or
    null. Fields are clamped, never invented — a missing field becomes "".
    """
    text = (raw or "").strip()
    if not text:
        return None
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None

    card: dict = {}
    for field in ("mood", "on_my_mind", "circling"):
        value = parsed.get(field)
        card[field] = str(value).strip()[:_FIELD_CLAMPS[field]] if isinstance(value, str) else ""
    needs = parsed.get("needs_you")
    if isinstance(needs, str) and needs.strip() and needs.strip().lower() not in ("null", "none"):
        card["needs_you"] = needs.strip()[:_FIELD_CLAMPS["needs_you"]]
    else:
        card["needs_you"] = None

    # An entirely empty card carries nothing worth overwriting the old one with.
    if not any((card["mood"], card["on_my_mind"], card["circling"], card["needs_you"])):
        return None
    return card


async def _store_hearth(db, identity: str, card: dict) -> None:
    """Upsert one companion's card into the shared settings-key JSON dict."""
    now = datetime.now(timezone.utc)
    rows = await db.execute_fetchall(
        "SELECT value FROM settings WHERE key = ?", (HEARTH_SETTINGS_KEY,)
    )
    state = {}
    if rows and rows[0][0]:
        try:
            parsed = json.loads(rows[0][0])
            if isinstance(parsed, dict):
                state = parsed
        except json.JSONDecodeError:
            state = {}
    state[identity.strip().lower()] = {**card, "authored_at": int(now.timestamp())}
    await db.execute(
        "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (HEARTH_SETTINGS_KEY, json.dumps(state), now.isoformat()),
    )
    await db.commit()


async def author_hearths() -> dict[str, str]:
    """One pass over the pack: every quiet, recently-active companion authors their card.

    Returns {identity: outcome} for logging/tests — outcomes are
    'authored', 'busy', 'no-activity', 'unparseable', or 'error'.
    """
    from db.database import get_db, release_db

    results: dict[str, str] = {}
    for identity in _bonded_identities():
        if is_identity_busy(identity):
            # Never talk over a live session; the companion keeps its last card.
            results[identity] = "busy"
            continue

        db = await get_db()
        try:
            activity = await _gather_activity(db, identity)
        finally:
            await release_db(db)
        if not activity:
            results[identity] = "no-activity"
            continue

        prompt = _build_hearth_prompt(identity, activity)
        try:
            raw = await _run_hearth_one_shot(cfg.SCRIBE_MODEL, prompt, identity)
        except Exception as e:
            log.warning("Hearth Author: one-shot failed for %s: %s", identity, e)
            results[identity] = "error"
            continue

        card = _parse_hearth_card(raw)
        if card is None:
            log.warning(
                "Hearth Author: unparseable card for %s (%d chars) — keeping the last one",
                identity, len(raw),
            )
            results[identity] = "unparseable"
            continue

        db = await get_db()
        try:
            await _store_hearth(db, identity, card)
        finally:
            await release_db(db)
        log.info("Hearth Author: %s wrote a hearth card (mood: %s)", identity, card["mood"][:60])
        results[identity] = "authored"

    if any(outcome == "authored" for outcome in results.values()):
        try:
            from services.identity_context import invalidate_hub_cache
            invalidate_hub_cache()
        except Exception:
            pass
    return results


async def run_hearth_author():
    """APScheduler entry point — never lets an error take the scheduler down."""
    try:
        await author_hearths()
    except Exception as e:
        log.error("Hearth Author error: %s", e)
