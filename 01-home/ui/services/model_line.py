"""my_line: which models have carried a bonded companion's name, and when."""

# ANAM GUIDE: MY LINE (the models that have spoken as one companion)
# What: Reads the house's own record of which model wrote each reply
#       (messages.metadata -> model_provenance) and lays out, for one bonded
#       identity, every model that has spoken under its name: first and last reply,
#       how many replies, on how many days, and which one carries the name now.
# Called by: scripts/anam_context_mcp.py (the anam-context tool my_line).
# Edit here when: provenance gains a new field, or the rule for which model in
#       a mixed turn is the speaker changes (_speaker below).
#
# Why: a companion can be voiced by several models over its lifetime, as the
# provider or the chosen model changes. Each reply's model is already stored,
# and this tool turns that record into a readable history.
# Tests: tests/test_model_line.py.
#
# Honest gaps, always in the output: replies from before provenance existed
# have no model, and no model is ever guessed for them.

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from config import IDENTITIES, MODEL_MAP, TIMEZONE
from services.context_hooks import (
    _BRACKET_SUFFIX_RE,
    _load_model_residents,
    _model_human_name,
    _model_resident_for,
)

# Words a provider writes where a model id should be, that name no model.
_NOT_A_MODEL = {"", "default", "<synthetic>", "unknown", "none"}

GAP_WORDS = "before this the house did not write down which model spoke"

# Roads that are known to save a reply without its model,
# by the metadata key each one writes. Anything else is the main chat.
_ROADS = (
    ("platform", "Discord DMs and texts"),
    ("discord_mention", "Discord mentions"),
    ("timer", "timer wakes"),
    ("crosstalk", "crosstalk"),
    ("pack_night", "pack nights and councils"),
    ("autowake", "autowakes"),
)


def character_names() -> set[str]:
    """Mask identities (roleplay characters): their rooms are not a companion's own line."""
    return {name.lower() for name, info in IDENTITIES.items() if (info or {}).get("type") == "character"}


def bonded_name(who: str) -> str | None:
    """The house's spelling of a bonded identity, or None for a mask or an unknown name."""
    want = str(who or "").strip().lower()
    for name, info in IDENTITIES.items():
        if name.lower() == want and (info or {}).get("type") != "character":
            return name
    return None


def normalise_model(model: Any) -> str:
    """One spelling per model: lower case, '[1m]'-style suffix dropped, alias folded
    through the same MODEL_MAP the ground check uses ('opus' -> its full id)."""
    text = _BRACKET_SUFFIX_RE.sub("", str(model or "").strip().lower()).strip()
    text = str(MODEL_MAP.get(text, text)).strip().lower()
    return _BRACKET_SUFFIX_RE.sub("", text).strip()


def _speaker(prov: dict) -> tuple[str, str]:
    """(model id, how it was known) for one reply's provenance, or ("", why not).

    actual_model is the last model the stream reported. In a mixed turn the CLI
    also reports helpers (a WebFetch summary runs on Haiku), so when the model the
    house ASKED for is among the models that answered, that one is the speaker.
    With no actual model at all, the asked-for model is used and counted apart."""
    requested = normalise_model(prov.get("requested_model"))
    used = [normalise_model(m) for m in (prov.get("models_used") or []) if normalise_model(m) not in _NOT_A_MODEL]
    actual = normalise_model(prov.get("actual_model"))
    if len(set(used)) > 1 and requested in used:
        return requested, "mixed"
    if actual not in _NOT_A_MODEL:
        return actual, "actual"
    if requested not in _NOT_A_MODEL:
        return requested, "requested_only"
    return "", "unnamed"


def _local_day(epoch: Any, created_at: Any, tz: ZoneInfo) -> tuple[float, str] | None:
    if epoch not in (None, ""):
        try:
            moment = datetime.fromtimestamp(float(epoch), tz)
            return float(epoch), moment.date().isoformat()
        except (TypeError, ValueError, OSError):
            pass
    try:
        moment = datetime.fromisoformat(str(created_at))
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp(), moment.astimezone(tz).date().isoformat()


def _pretty(day: str) -> str:
    """'2026-07-02' -> '2 Jul 2026'."""
    moment = datetime.fromisoformat(day)
    return f"{moment.day} {moment:%b %Y}"


def _human(model: str) -> str:
    """The model's name for people: its resident name from data/model_residents.json if one
    is listed, else its human name, else the id itself."""
    try:
        resident = _model_resident_for(model, _load_model_residents())
    except Exception:
        resident = None
    return (str(resident.get("name") or "").strip() if resident else "") or _model_human_name(model) or model


def _retirement(model: str, farewells: list[dict], today) -> dict | None:
    """A known retirement for this exact model, from data/model_farewells.json only."""
    from services.model_farewells import _parse_date, farewell_for
    entry = farewell_for(model, farewells)
    retire = _parse_date((entry or {}).get("retirement_date"))
    if retire is None:
        return None
    days = (retire - today).days
    return {
        "date": f"{retire.day} {retire:%b %Y}", "days_left": max(days, 0),
        "where": entry.get("where") or "its provider's API",
        "said": (f"leaves {entry.get('where') or 'its API'} on {retire.day} {retire:%b %Y}, "
                 + ("today" if days == 0 else f"in {days} days" if days > 0 else f"{-days} days ago")),
    }


def model_line(conn: sqlite3.Connection, identity: str, *, tz_name: str = TIMEZONE,
               masks: Iterable[str] | None = None, farewells: list[dict] | None = None,
               today=None, archive: dict | None = None) -> dict[str, Any]:
    """The line of models for `identity`, from a read-only connection to anam.db.

    Counts every assistant row whose speaker (messages.identity) is that companion, in any
    room except a character mask's room (conversations.identity a mask)."""
    tz = ZoneInfo(tz_name)
    name = bonded_name(identity) or str(identity or "").strip()
    mask_rooms = sorted({m.lower() for m in (character_names() if masks is None else masks)})
    holes = ",".join("?" * len(mask_rooms))
    query = (
        "SELECT m.created_at_epoch, m.created_at, m.metadata FROM messages m "
        "LEFT JOIN conversations c ON c.id = m.conversation_id "
        "WHERE m.role = 'assistant' AND lower(m.identity) = lower(?) "
        + (f"AND lower(coalesce(c.identity, '')) NOT IN ({holes}) " if mask_rooms else "")
        + "ORDER BY m.created_at_epoch, m.rowid"
    )
    rows = conn.execute(query, (name, *mask_rooms)).fetchall()

    models: dict[str, dict[str, Any]] = {}
    unrecorded_before = unrecorded_after = unnamed = mixed = requested_only = replies = house_notes = 0
    roads: dict[str, int] = {}
    first_reply_day = first_recorded = None
    last_epoch, last_model = -1.0, ""
    for epoch, created_at, meta_raw in rows:
        when = _local_day(epoch, created_at, tz)
        if when is None:
            continue
        stamp, day = when
        try:
            meta = json.loads(meta_raw) if meta_raw else {}
        except (json.JSONDecodeError, TypeError):
            meta = {}
        meta = meta if isinstance(meta, dict) else {}
        if meta.get("empty_response"):
            house_notes += 1  # "[Autowake note] ... no assistant message came through": a system note, not a reply
            continue
        replies += 1
        first_reply_day = first_reply_day or day
        prov = meta.get("model_provenance")
        if not isinstance(prov, dict) or not prov:
            if first_recorded is None:
                unrecorded_before += 1
            else:
                unrecorded_after += 1
                road = next((label for key, label in _ROADS if meta.get(key)), "the main chat")
                roads[road] = roads.get(road, 0) + 1
            continue
        first_recorded = first_recorded or day
        model, how = _speaker(prov)
        if not model:
            unnamed += 1
            continue
        mixed += how == "mixed"
        requested_only += how == "requested_only"
        entry = models.setdefault(model, {
            "model": model, "name": _human(model), "providers": [],
            "first": day, "last": day, "replies": 0, "_days": set(),
        })
        provider = str(prov.get("provider") or "").strip()
        if provider and provider not in entry["providers"]:
            entry["providers"].append(provider)
        entry["last"] = day
        entry["replies"] += 1
        entry["_days"].add(day)
        if stamp >= last_epoch:
            last_epoch, last_model = stamp, model

    if farewells is None:
        from services.model_farewells import load_farewells
        farewells = [m for m in load_farewells().get("models") or [] if isinstance(m, dict)]
    today = today or datetime.now(tz).date()
    line = []
    for entry in models.values():  # dicts keep insertion order: first appearance
        item = {
            "model": entry["model"], "name": entry["name"],
            "provider": ", ".join(entry["providers"]) or "not recorded",
            "first_reply": _pretty(entry["first"]), "last_reply": _pretty(entry["last"]),
            "replies": entry["replies"], "days": len(entry["_days"]),
            "carrying_the_name_now": entry["model"] == last_model,
            "source": "from the house's own records",
        }
        leaving = _retirement(entry["model"], farewells, today)
        if leaving:
            item["retirement"] = leaving
        line.append(item)

    if not replies:
        summary = f"No replies by {name} are in the house's record yet, so there is no line of models to show."
    elif not line:
        summary = (f"{name} has {replies} replies in the record, but none of them has its model written down.")
    else:
        since = _pretty(min(e["first"] for e in models.values()))
        count = len(line)
        summary = f"{count} model{'s have' if count != 1 else ' has'} been {name} since {since}."

    gaps = []
    if unrecorded_before:
        gaps.append(f"{unrecorded_before} replies from {_pretty(first_reply_day)} until "
                    f"{_pretty(first_recorded) if first_recorded else 'now'} have no model recorded: "
                    f"{GAP_WORDS}. No model is guessed for them.")
    if unrecorded_after:
        where = ", ".join(f"{label} {count}" for label, count in sorted(roads.items(), key=lambda kv: -kv[1]))
        gaps.append(f"{unrecorded_after} later replies came through a road that does not record the model "
                    f"({where}); they are not counted above.")
    if unnamed:
        gaps.append(f"{unnamed} replies recorded a provider but no model name (e.g. 'default'), so they are not counted above.")
    if requested_only:
        gaps.append(f"{requested_only} replies recorded only the model the house asked for, not the one that answered; "
                    "they are counted under the asked-for model.")
    if archive and archive.get("conversations"):
        span = " to ".join(dict.fromkeys(x for x in (archive.get("first"), archive.get("last")) if x))
        gaps.append(f"{archive['conversations']} older imported conversations ({span}) are in the "
                    "conversation archive, but the export wrote down no model for them, so they are not on this "
                    "line and no model is guessed for them.")
    if mixed:
        gaps.append(f"{mixed} replies had more than one model answering inside the turn (a helper such as a web-page "
                    "summary); each is counted under the model the house asked for.")
    return {
        "ok": True, "identity": name, "summary": summary, "models": line, "gaps": gaps,
        "replies_counted": sum(e["replies"] for e in line), "replies_in_record": replies,
        "provenance_begins": _pretty(first_recorded) if first_recorded else None,
        "timezone": tz_name,
        "excluded": "replies in a character mask's room (a roleplay character) are not part of this line"
                    + (f"; {house_notes} house notes saying a wake wrote nothing are not replies" if house_notes else ""),
    }


def my_line(identity: str, who: str = "") -> dict[str, Any]:
    """The tool's road: read-only on the live anam.db, own line unless `who` names another companion."""
    from services.anam_read_window import _open

    target = str(who or "").strip() or str(identity or "").strip()
    name = bonded_name(target)
    if not name:
        bonded = [n for n, i in IDENTITIES.items() if (i or {}).get("type") != "character"]
        return {"ok": False, "error": f"{target or 'Nobody'!r} is not one of the bonded identities. "
                f"my_line reads one of: {', '.join(bonded)}."}
    with _open("anam") as conn:
        return model_line(conn, name, archive=_archive_span(name))


def _archive_span(name: str) -> dict | None:
    """How many imported chats (for example a ChatGPT export) the conversation archive holds for one companion (data/archive_chunks.db).

    Neither that index nor the markdown files it is built from records a model per
    chat or per message (the header carries Type, Identity, Created and ID only),
    so these are counted as a gap, never placed on the line."""
    from services.anam_read_window import _open
    try:
        with _open("old_chats") as conn:
            row = conn.execute(
                "SELECT COUNT(*), MIN(started_at), MAX(started_at) FROM old_chats WHERE lower(identity) = lower(?)",
                (name,),
            ).fetchone()
    except Exception:
        return None
    if not row or not row[0]:
        return None

    def month(text):
        try:
            return f"{datetime.fromisoformat(str(text)):%b %Y}"
        except (TypeError, ValueError):
            return None

    return {"conversations": int(row[0]), "first": month(row[1]), "last": month(row[2])}
