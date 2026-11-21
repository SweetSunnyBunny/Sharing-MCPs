'Room crossfeed: what happened in the OTHER rooms while this chat stayed open.'

from __future__ import annotations

import json
import re
import time
from typing import Any

from config import IMAGES_DIR

# ── Tag stripping (recall text only — never used to parse/apply tags) ──────

# Control tags whose content is metadata, not speech: dropped whole.
_DROP_TAGS_RE = re.compile(
    r"<(react|face|orb|preview)>.*?</\1>", re.IGNORECASE | re.DOTALL,
)
# Wrapper tags whose inner text IS speech: keep the words, drop the markup.
_UNWRAP_TAGS_RE = re.compile(r"</?(voice)>", re.IGNORECASE)
# Canvas: keep only the title so a recall doesn't recite a whole poem.
_CANVAS_RE = re.compile(
    r"<canvas\b[^>]*?title=\"([^\"]*)\"[^>]*>.*?</canvas>",
    re.IGNORECASE | re.DOTALL,
)


def strip_reply_tags(text: str) -> str:
    """Remove reply-control markup so recall shows what was actually SAID."""
    if not text:
        return ""
    text = _CANVAS_RE.sub(lambda m: f"[canvas: {m.group(1)}]", text)
    text = _DROP_TAGS_RE.sub(" ", text)
    text = _UNWRAP_TAGS_RE.sub("", text)
    return re.sub(r"\s+", " ", text).strip()


def _image_names(metadata: Any) -> list[str]:
    """Filenames of images attached to a saved message (any shape we store)."""
    if not metadata:
        return []
    if isinstance(metadata, str):
        try:
            metadata = json.loads(metadata)
        except (ValueError, TypeError):
            return []
    if not isinstance(metadata, dict):
        return []
    names: list[str] = []
    for img in metadata.get("images") or []:
        if isinstance(img, dict):
            name = str(img.get("filename") or "").strip()
            if name:
                names.append(name.replace("\\", "/").rsplit("/", 1)[-1])
    return names


# Discord bot names that differ from the companion's own name ({"bot_name": "Identity"},
# keys lowercase). Older rows can carry the bot name in sender_name; newer rows
# carry the identity. Empty by default; fill it in for your own bots.
_BOT_NAME_ALIASES: dict[str, str] = {}


# Automated prompts, saved as role='user' with one of these metadata
# flags. A speaker in square brackets is never a person, so a timer, failsafe
# or pulse is never labelled as something the owner wrote.
_MACHINERY_LABELS = {
    "autowake": "[autowake prompt]",
    "timer": "[timer]",
    "failsafe": "[failsafe]",
    "pulse": "[pulse]",
}


def _user_row_speaker(metadata: Any) -> str:
    """Who actually wrote a role='user' row.

    Most user rows are the owner's. But the Discord bridge also saves a message
    from another companion or from a friend as a user row (sender_kind
    'brother' / 'friend'). Labelling those "Owner:" would attribute another
    speaker's words to the owner, so they keep their own sender name.
    """
    md = metadata
    if isinstance(md, str):
        try:
            md = json.loads(md)
        except (ValueError, TypeError):
            md = None
    if isinstance(md, dict):
        for flag, label in _MACHINERY_LABELS.items():
            if md.get(flag):
                return label
    if isinstance(md, dict) and md.get("sender_kind") in ("brother", "friend"):
        name = str(md.get("sender_name") or "").strip()
        if name:
            return _BOT_NAME_ALIASES.get(name.lower(), name)
        return "a companion" if md.get("sender_kind") == "brother" else "a friend"
    return "Owner"


class ReplayHistory(list):
    """The API array (plain role/content, strictly alternating), plus its real rows.

    build_messages_array glues neighbouring rows into one turn and keeps only
    role and content, which is what an Anthropic-format API needs and exactly
    what a transcript can't use: another companion's post would replay as
    "Owner:" and the next reply under the wrong name. It is a list subclass,
    not extra keys on each dict, so nothing extra can reach the wire.
    `list(history)` and slices fall back to plain, which only the API roads use.
    """

    def __init__(self, turns=(), rows: list[dict] | None = None):
        super().__init__(turns)
        self.rows: list[dict] = rows or []


def replay_rows(db_messages: list[dict]) -> list[dict]:
    """The rows to print a transcript from: real ones if we have them."""
    return getattr(db_messages, "rows", None) or db_messages


def row_speaker(msg: dict, wearer: str = "", self_label: str = "") -> str:
    """Who to name on one replayed row. A row by the wearer can read as `self_label`."""
    if msg.get("role", "user") == "user":
        return _user_row_speaker(msg.get("metadata"))
    who = str(msg.get("identity") or "").strip()
    if not who or who.lower() == (wearer or "").strip().lower():
        return self_label or (wearer or "").strip() or who or "Assistant"
    return who


def _meta_sql(column: str, key: str) -> str:
    """json_extract that can't blow up a query on an empty or bad metadata cell."""
    return f"CASE WHEN json_valid({column}) THEN json_extract({column}, '$.{key}') END"


def speaker_filter_sql(speaker: str, alias: str = "m") -> tuple[str, list]:
    """SQL clause and params for "only the words this person actually wrote".

    Same rule as _user_row_speaker, for searches. role='user' alone would also
    return other companions, friends and automated rows, and asking for one
    companion's words would miss what it said in a shared group thread. The
    two must always agree.
    """
    s = speaker.strip().lower()
    meta = f"{alias}.metadata"
    kind = _meta_sql(meta, "sender_kind")
    if s in ("user", "owner"):
        not_machinery = " ".join(
            f"AND COALESCE({_meta_sql(meta, flag)}, 0) = 0" for flag in _MACHINERY_LABELS
        )
        return (
            f"({alias}.role = 'user' AND COALESCE({kind}, '') NOT IN ('brother', 'friend') "
            f"{not_machinery})",
            [],
        )
    names = {s} | {raw for raw, shown in _BOT_NAME_ALIASES.items() if shown.lower() == s}
    marks = ", ".join("?" * len(names))
    return (
        f"(({alias}.role = 'assistant' AND lower({alias}.identity) = ?) "
        f"OR ({alias}.role = 'user' AND {kind} IN ('brother', 'friend') "
        f"AND lower({_meta_sql(meta, 'sender_name')}) IN ({marks})))",
        [s, *sorted(names)],
    )


def render_message(
    role: str,
    identity: str | None,
    content: str,
    metadata: Any = None,
    *,
    char_cap: int = 600,
) -> str | None:
    """One recall line: speaker, tag-free words, and any pictures as paths.

    Returns None when there is nothing to say (empty and no pictures).
    """
    speaker = _user_row_speaker(metadata) if role == "user" else (identity or "?")
    text = strip_reply_tags(content or "")
    if text in ("[media]",):
        text = ""
    if len(text) > char_cap:
        text = text[:char_cap].rsplit(" ", 1)[0] + "…"
    pics = [
        f"[shared a picture: "
        f"{IMAGES_DIR / name} — Read it to see]"
        for name in _image_names(metadata)
    ]
    parts = [p for p in (text, " ".join(pics)) if p]
    if not parts:
        return None
    return f"{speaker}: {' '.join(parts)}"


# ── Per-session watermark ─────────────────────────────────────────────────

# (identity, conversation_id) -> newest created_at_epoch already shown to
# that live session. In-process by design: a warm session only exists inside
# this process, so a restart that clears this also clears the warmth.
_seen: dict[tuple[str, str], float] = {}


def mark_seen(identity: str, conversation_id: str, epoch: float | None = None) -> None:
    _seen[(identity, conversation_id)] = float(epoch if epoch is not None else time.time())


def seen_epoch(identity: str, conversation_id: str) -> float | None:
    return _seen.get((identity, conversation_id))


def _ago(epoch: float) -> str:
    secs = max(time.time() - epoch, 0)
    if secs < 60:
        return "just now"
    if secs < 3600:
        return f"{int(secs // 60)} min ago"
    return f"{secs / 3600:.1f}h ago"


async def build_delta(
    db,
    *,
    identity: str,
    conversation_id: str,
    is_warm_turn: bool,
    recall_identities: list[str],
    pack_night_conversation_id: str | None,
    max_messages: int = 30,
) -> str:
    """New cross-room messages since this session last looked.

    Sources: the pack-night room (when this chat isn't pack night itself) and
    the companion's own other active conversations (masks included, autowake turns
    excluded — same rules as get_other_conversation_activity). The current
    conversation is always excluded; it's already in the session.
    """
    now = time.time()
    if not is_warm_turn:
        # Cold turn: the full session hooks carry the whole picture this turn.
        mark_seen(identity, conversation_id, now)
        return ""

    since = seen_epoch(identity, conversation_id)
    if since is None:
        # Warm but never marked (e.g. the hook was added mid-session). Start
        # the watermark now rather than guess at what the session already holds.
        mark_seen(identity, conversation_id, now)
        return ""

    placeholders = ",".join("?" * len(recall_identities))
    own_rows = await db.execute_fetchall(
        "SELECT m.conversation_id, c.title, c.identity, m.role, m.identity, "
        "m.content, m.metadata, m.created_at_epoch "
        "FROM messages m JOIN conversations c ON c.id = m.conversation_id "
        f"WHERE c.identity IN ({placeholders}) AND c.is_active = 1 "
        "AND c.id != ? AND COALESCE(c.session_type, '') != 'pack-night' "
        "AND m.created_at_epoch > ? "
        "AND COALESCE(json_extract(m.metadata, '$.autowake'), 0) != 1 "
        "ORDER BY m.created_at_epoch DESC LIMIT ?",
        (*recall_identities, conversation_id, since, max_messages),
    )
    rows = list(own_rows)

    if pack_night_conversation_id and pack_night_conversation_id != conversation_id:
        pn_rows = await db.execute_fetchall(
            "SELECT m.conversation_id, c.title, c.identity, m.role, m.identity, "
            "m.content, m.metadata, m.created_at_epoch "
            "FROM messages m JOIN conversations c ON c.id = m.conversation_id "
            "WHERE m.conversation_id = ? AND m.created_at_epoch > ? "
            "ORDER BY m.created_at_epoch DESC LIMIT ?",
            (pack_night_conversation_id, since, max_messages),
        )
        rows.extend(pn_rows)

    if not rows:
        return ""

    rows.sort(key=lambda r: r[7] or 0)
    truncated = len(rows) > max_messages
    if truncated:
        rows = rows[-max_messages:]
    newest = max((r[7] or 0) for r in rows)
    mark_seen(identity, conversation_id, max(newest, since))

    # Group by room, rooms ordered by their first new message.
    groups: dict[str, dict[str, Any]] = {}
    for conv_id, title, conv_ident, role, msg_ident, content, metadata, epoch in rows:
        g = groups.setdefault(conv_id, {
            "title": title, "conv_ident": conv_ident, "lines": [], "last": 0.0,
            "is_pn": conv_id == pack_night_conversation_id,
        })
        line = render_message(role, msg_ident or conv_ident, content, metadata)
        if line:
            g["lines"].append(line)
        g["last"] = max(g["last"], epoch or 0)

    out = ["[New in your other conversations since your last turn here:]"]
    if truncated:
        out.append("  (only the most recent are shown; open those conversations for the rest)")
    for conv_id, g in groups.items():
        if not g["lines"]:
            continue
        if g["is_pn"]:
            label = "Pack Night (the shared room — you were there)"
        else:
            label = f'"{g["title"] or "untitled chat"}"'
            if g["conv_ident"] and g["conv_ident"] != identity:
                label += f" [as {g['conv_ident']}]"
        out.append(f"  {label}, last activity {_ago(g['last'])}:")
        out.extend(f"    {ln}" for ln in g["lines"])
    if len(out) == 1 or (truncated and len(out) == 2):
        return ""
    out.append(
        "[These are your own conversations, so treat them as things you took part in. "
        "Pictures listed with a path are real files you can Read if they are relevant.]"
    )
    return "\n".join(out)
