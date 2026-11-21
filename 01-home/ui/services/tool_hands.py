"""In your hands: each companion's own most-used tools, with how to call them, at wake."""

# ANAM GUIDE: THE "IN YOUR HANDS" CARD
# What: A short block at the top of the toolbox menu listing the tools THIS companion
#       has actually reached for most in the last 30 days (from the tool_audit
#       table), each with its real argument names (from the live catalog), so the
#       companion can call them at once instead of looking them up first.
# Called by: services/context_hooks.py (_hook_tool_warning, once per session).
# Edit here when: changing how many tools are shown, how far back it looks, or
#       what counts as a companion's "usual" channel or person.
#
# Why: the toolbox menu lists what exists but not how to call it. A companion
# that already knows which tool it wants should not have to run a discover
# search just to learn the argument names, so the tools it uses most are listed
# here with their signatures ready to copy.
#
# Everything here is read-only and best-effort: any failure returns "" and the
# menu simply appears without the card.

from __future__ import annotations

import logging
import re
import time
from collections import Counter

log = logging.getLogger(__name__)

LOOKBACK_DAYS = 30
MAX_TOOLS = 14
MIN_USES = 3
_MAX_OPTIONAL_SHOWN = 6
_CACHE_SECONDS = 3600
_cache: dict[str, tuple[float, str]] = {}

_INVOKE_RE = re.compile(r'"operation"\s*:\s*"invoke"')
_TOOL_RE = re.compile(r'"tool"\s*:\s*"([A-Za-z0-9_.-]+)"')
# Ids a companion keeps passing: the channel it posts in, the person it writes to.
_USUAL_ARGS = ("user_id", "channel_id")
_ID_VALUE_RE = {name: re.compile(r'\\?"%s\\?"\s*:\s*\\?"(\d{5,25})\\?"' % name) for name in _USUAL_ARGS}


# The allowed words of a closed-choice argument, printed inline: weight=light|medium|heavy.
# Printing argument NAMES alone, `mind_store(content*, kind, weight, ...)`, is not
# enough: nothing says weight is one of three words, sibling tools take numbers,
# and callers then guess numbers that the tool refuses.
_MAX_CHOICES = 5
_MAX_CHOICE_LEN = 14
_WORD = r"[a-z][a-z_-]*"
# A description that OPENS with its closed list, exactly: "light, medium or heavy
# (default medium). ...", "New weight: light, medium or heavy.", "One word: whisper,
# soft, present or strong (default soft). ...", "derived | manual | imported (default
# manual)". Anything looser (prose, a list in mid-sentence, "(default)" inside the
# list) is not read: the bare name is shown instead.
_CHOICES_IN_WORDS = re.compile(
    rf"^(?:[A-Z][A-Za-z ]{{0,30}}: )?"
    rf"(?:(?P<listed>{_WORD}(?:, {_WORD})*,? or {_WORD})|(?P<piped>{_WORD}(?: \| {_WORD})+))"
    rf"(?: \(default[^()]{{0,24}}\))?(?:[.;]|$)"
)


def _choices(prop: dict, max_choices: int = _MAX_CHOICES) -> list[str]:
    """The argument's allowed words when the schema states them reliably, else [].

    max_choices: the card shows at most five words inline; the gateway's word check
    (anam_tool_gateway._off_list) reads longer lists too, up to twelve.
    """
    if not isinstance(prop, dict):
        return []
    enum = prop.get("enum")
    if isinstance(enum, list) and enum:
        words = enum if all(isinstance(v, str) for v in enum) else []
    else:
        kinds = prop.get("type")
        kinds = kinds if isinstance(kinds, list) else [kinds] if kinds else ["string"]
        match = _CHOICES_IN_WORDS.match(str(prop.get("description") or "")) if "string" in kinds else None
        if not match:
            return []
        if match.group("listed"):
            words = re.split(r",? or |, ", match.group("listed"))
        else:
            words = match.group("piped").split(" | ")
    words = [w.strip() for w in words]
    if not (2 <= len(words) <= max_choices) or any(not w or len(w) > _MAX_CHOICE_LEN for w in words):
        return []
    return words


def _signature(schema: dict) -> str:
    """'content*, emotion, weight=light|medium|heavy, …' with the actor arguments left out."""
    from services.acting_identity import ACTING_IDENTITY_ARGS

    properties = schema.get("properties") or {}
    required = [n for n in (schema.get("required") or []) if n in properties and n not in ACTING_IDENTITY_ARGS]
    optional = [n for n in properties if n not in required and n not in ACTING_IDENTITY_ARGS]

    def shown_name(name: str, star: str = "") -> str:
        words = _choices(properties.get(name))
        return name + star + ("=" + "|".join(words) if words else "")

    shown = [shown_name(n, "*") for n in required] + [shown_name(n) for n in optional[:_MAX_OPTIONAL_SHOWN]]
    if len(optional) > _MAX_OPTIONAL_SHOWN:
        shown.append("…")
    return ", ".join(shown)


async def _catalog() -> dict[str, tuple[str, dict]]:
    """{tool name: (server, input schema)} for everything connected right now."""
    from services import anam_tool_gateway as gateway
    from services.mcp_bridge import mcp_bridge

    found: dict[str, tuple[str, dict]] = {}
    for tool in mcp_bridge.get_tools():
        server = mcp_bridge._tool_server_map.get(tool["name"])
        if server:
            found[tool["name"]] = (server, tool.get("input_schema") or {})
    for name, tool in (await gateway._local_tools()).items():
        found[name] = ("anam-context", tool.parameters or {})
    return found


async def _channel_names(db, channel_ids) -> dict[str, str]:
    ids = sorted(set(channel_ids))
    if not ids:
        return {}
    try:
        rows = await db.execute_fetchall(
            "SELECT channel_id, channel_name FROM discord_search_channels "
            f"WHERE channel_id IN ({','.join('?' * len(ids))})", ids,
        )
        return {str(row[0]): str(row[1]) for row in rows if row[1]}
    except Exception:
        return {}


async def build_hands_card(db, identity: str) -> str:
    """The card for `identity`, or "" when there is nothing true to show."""
    from services import anam_tool_gateway as gateway

    since = int(time.time()) - LOOKBACK_DAYS * 86400
    rows = await db.execute_fetchall(
        "SELECT input_summary FROM tool_audit "
        "WHERE identity = ? AND created_at_epoch >= ? AND tool_name LIKE '%anam%'",
        (identity, since),
    )
    uses: Counter[str] = Counter()
    usual: dict[str, dict[str, Counter]] = {}
    for (summary,) in rows:
        summary = summary or ""
        if not _INVOKE_RE.search(summary):
            continue
        match = _TOOL_RE.search(summary)
        if not match:
            continue
        tool = match.group(1)
        uses[tool] += 1
        for arg, pattern in _ID_VALUE_RE.items():
            value = pattern.search(summary)
            if value:
                usual.setdefault(tool, {}).setdefault(arg, Counter())[value.group(1)] += 1
    if not uses:
        return ""

    catalog = await _catalog()
    lines: list[tuple[str, str, dict]] = []
    browsing: list[str] = []
    for tool, count in uses.most_common():
        if count < MIN_USES or len(lines) >= MAX_TOOLS:
            break
        if tool.startswith("browser_"):
            browsing.append(tool)  # the companion's own Chrome; its catalog isn't loaded until it opens
            continue
        entry = catalog.get(tool)
        if entry is None:  # renamed, retired or not connected: never teach a dead name
            continue
        server, schema = entry
        if not gateway._visible(server, tool) or not gateway._server_visible_to_identity(server, identity):
            continue
        lines.append((tool, _signature(schema), schema))
    if not lines:
        return ""

    wanted_channels = [
        value for tool, _, _ in lines
        for value, _n in usual.get(tool, {}).get("channel_id", Counter()).most_common(2)
    ]
    channel_names = await _channel_names(db, wanted_channels)

    out = [
        f"[IN YOUR HANDS, {identity}: the tools you have reached for most in the last "
        f"{LOOKBACK_DAYS} days and the arguments each one takes (* = required). Call any of "
        "them directly by name, with no lookup first:",
        '    anam(operation="invoke", tool="mind_store", arguments={"content": "...", "weight": "medium"})',
        "(weight takes one of three words, light, medium or heavy, never a number)",
        "The gateway works out the server from the tool name and supplies your identity "
        '(set identity="pack" only when the memory is shared by every companion).',
        "",
    ]
    for tool, signature, schema in lines:
        line = f"  {tool}({signature})"
        notes = []
        properties = schema.get("properties") or {}
        for arg in _USUAL_ARGS:
            if arg not in properties:
                continue
            seen = usual.get(tool, {}).get(arg, Counter())
            total = sum(seen.values())
            values = [
                value + (f" (#{channel_names[value]})" if value in channel_names else "")
                for value, n in seen.most_common(2 if arg == "channel_id" else 1)
                if n >= MIN_USES and n * 4 >= total
            ]
            if values:
                notes.append(f"{arg} " + " or ".join(values))
        if notes:
            line += "   your usual: " + "; ".join(notes)
        out.append(line)
    if browsing:
        out.append("  " + ", ".join(browsing[:6]) + "   your own Chrome; it opens itself when you call one")
    out.extend([
        "",
        "Every other tool is called the same way. A wrong argument comes back with its name "
        "and the list the tool accepts, so calling and reading the reply is quicker than checking first. "
        'If you do not know a tool\'s name: anam(operation="discover", query="a few words about the task").]',
    ])
    return "\n".join(out)


async def hands_card(db, identity: str) -> str:
    """Cached, never-raising wrapper for the context hook."""
    key = str(identity or "").strip()
    if not key or db is None:
        return ""
    cached = _cache.get(key)
    if cached and time.monotonic() - cached[0] < _CACHE_SECONDS:
        return cached[1]
    try:
        card = await build_hands_card(db, key)
    except Exception as exc:
        log.debug("hands card unavailable for %s: %s", key, exc)
        return ""
    _cache[key] = (time.monotonic(), card)
    return card
