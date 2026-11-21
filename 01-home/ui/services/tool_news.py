"""New in your toolbox: tools that appeared in the last few days that this companion has not used yet."""

# ANAM GUIDE: THE "NEW IN YOUR TOOLBOX" NOTICE
# What: a short block shown just above IN YOUR HANDS at wake, naming tools that
#       first appeared in the live catalogue in the last NEW_TOOL_DAYS days and
#       that THIS companion has never called (no tool_audit row for it). Once the
#       companion has used one it leaves that companion's list; after NEW_TOOL_DAYS
#       it leaves everyone's. When nothing is new, the block is absent (zero characters).
# Called by: services/context_hooks.py (_hook_tool_warning, once per session).
# Keeps: data/runtime/tool_first_seen.json, {"tool_name": "<UTC ISO date first seen>"},
#       plain JSON the house can rebuild. Dates are kept BY NAME and never removed,
#       so a tool that disappears and returns (a server down for a day) keeps its
#       first date and never looks new again.
# Off switch: env ANAM_NEW_TOOLS_NOTICE=0 (or NOTICE_ENABLED below). The
#       bookkeeping file keeps being updated either way, so its dates stay true.
# Why: when many tools arrive at once, nothing else tells a companion they exist;
#       the hands card shows tools by past use, so a new one cannot appear there
#       until it has pushed something out of that companion's top 14.
# Tests: tests/test_wake_notices.py.
# Everything is best-effort: any failure returns "" and the wake goes on.

from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from config import DATA_DIR

log = logging.getLogger(__name__)

NEW_TOOL_DAYS = 7             # a tool is "new" for this many days after it first appeared
MAX_NAMES_SHOWN = 12          # then "and N more"
HINT_MAX_WORDS = 7            # at most this many words of the tool's own first line
SETTLE_HOURS = 24             # see stamp_first_seen: the first day after the file is made
NOTICE_ENABLED = os.environ.get("ANAM_NEW_TOOLS_NOTICE", "1").strip().lower() not in ("0", "false", "off", "no")
FIRST_SEEN_PATH: Path = DATA_DIR / "runtime" / "tool_first_seen.json"

# ONE-TIME SEED. When tool_first_seen.json does not exist yet, every tool present
# is stamped OLD_DATE (stamping hundreds of tools "new today" would flood every
# companion), EXCEPT these: the studio tools (the `tools` lists of the Create
# drawer's studio paths in mcp-servers.json) plus tool_friction, which were
# added together. They get SEED_DATE, the day they were added, so the notice
# could announce them once. SEED_DATE is long past on a new install, so on a new
# install these simply count as old. After the file exists this list is only
# consulted for a seeded name that shows up late; it never re-stamps anything
# already in the file.
SEED_DATE = "2026-11-18T00:00:00+00:00"
OLD_DATE = "2000-01-01T00:00:00+00:00"
SEEDED_NEW_TOOLS = frozenset({
    # Songs
    "song_find", "song_folder", "song_prepare", "song_hear_gaps",
    # Music videos
    "lyric_video_start", "shot_map", "music_video_assemble", "film_render_start",
    "film_render_status", "film_still_probe",
    # Look and cut
    "film_look", "video_cut", "video_dress", "media_info", "figure_take",
    # Colour and pictures
    "picture_grade", "picture_palette", "picture_finish",
    # Sound and scripts
    "script_make", "drama_mix", "voice_trim",
    # Print and check
    "print_make", "portrait_meter", "words_check",
    # Hand over and notes
    "studio_publish", "media_save", "note_write", "read_text",
    # Tidy up
    "studio_tidy",
    # Systems
    "tool_friction",
})
_META = "_seeded_at"          # the one non-tool key: when the file was first made

_store: dict = {"path": None, "data": None}
_cache: dict[str, tuple[float, int, str]] = {}


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def _parse(text) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(text))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _load(path: Path) -> dict | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        log.warning("tool_first_seen.json unreadable (%s); starting it again", exc)
        return None
    return data if isinstance(data, dict) else None


def _save(path: Path, data: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def stamp_first_seen(names, now: datetime | None = None, path: Path | None = None) -> dict:
    """Record the first time each tool name was seen; return {name: date} (plus the meta key).

    Cheap: the file is read once and kept in memory, and written only when a name
    is seen for the first time. A name already recorded is never touched, so a
    server that drops and reconnects never makes its tools new again.

    First run (no file): every name present gets OLD_DATE except SEEDED_NEW_TOOLS.
    For SETTLE_HOURS after that, names arriving late (servers still connecting
    after a restart) also get OLD_DATE: they were there before, the house just
    had not seen them yet. After that, a name never seen before gets `now`.
    """
    path = Path(path or FIRST_SEEN_PATH)
    now = now or datetime.now(timezone.utc)
    if _store["path"] != str(path) or _store["data"] is None:
        _store["path"], _store["data"] = str(path), _load(path)
    data = _store["data"]
    changed = False
    if data is None:
        data = {_META: _iso(now)}
        changed = True
    seeded_at = _parse(data.get(_META)) or now
    settling = now - seeded_at < timedelta(hours=SETTLE_HOURS)
    for name in names:
        name = str(name)
        if not name or name.startswith("_") or name in data:
            continue
        if name in SEEDED_NEW_TOOLS:
            data[name] = SEED_DATE
        elif settling:
            data[name] = OLD_DATE
        else:
            data[name] = _iso(now)
        changed = True
    _store["data"] = data
    if changed:
        try:
            _save(path, data)
        except OSError as exc:
            log.warning("could not save tool_first_seen.json: %s", exc)
    return data


def reset_memory() -> None:
    """Forget the in-memory copy (tests, or after the file is edited by hand)."""
    _store["path"], _store["data"] = None, None
    _cache.clear()


# ── pure pieces ─────────────────────────────────────────────────────────────

def new_names(catalog: dict, first_seen: dict, used, now: datetime,
              days: float = NEW_TOOL_DAYS) -> list[str]:
    """Names in `catalog` (already scoped to the companion) first seen within `days` and not in `used`."""
    cutoff = now - timedelta(days=days)
    used = set(used or ())
    found = []
    for name in catalog:
        when = _parse(first_seen.get(name))
        if when is None or when < cutoff or when > now + timedelta(days=1) or name in used:
            continue
        found.append(name)
    return found


_WORD = re.compile(r"\S+")


def hint(description: str, max_words: int = HINT_MAX_WORDS) -> str:
    """A few plain words from the first line of the tool's own description."""
    first = next((line.strip() for line in str(description or "").splitlines() if line.strip()), "")
    if not first:
        return ""
    head, sep, _rest = first.partition(":")
    text = head if sep and len(head) <= 60 else first
    text = re.sub(r"\s*\([^)]*\)", "", text).strip().rstrip(".,;")
    words = _WORD.findall(text)
    # The studio tools open with a shouted heading ("FIND A SONG: ..."): say it softly.
    if words and words[0].isupper() and (len(words[0]) > 1 or (len(words) > 1 and words[1].isupper())):
        words = [w.lower() if w.isupper() and not any(c.isdigit() for c in w) else w for w in words]
    if len(words) > max_words:
        return " ".join(words[:max_words]).rstrip(".,;:") + "…"
    return " ".join(words)


def menu_groups(menu: dict) -> tuple[dict[str, str], dict[str, str]]:
    """From mcp-servers.json toolMenu: ({tool: path label}, {path label: drawer key}).

    Only paths that name their own `tools` give a label (the studio paths); a
    tool named in no path is grouped by its server instead.
    """
    by_tool: dict[str, str] = {}
    drawer_of: dict[str, str] = {}
    for key, drawer in (menu or {}).items():
        if str(key).startswith("_") or not isinstance(drawer, dict):
            continue
        for spec in drawer.get("paths") or []:
            if not isinstance(spec, dict) or not spec.get("tools"):
                continue
            label = str(spec.get("label") or "").replace("{identity} > ", "").replace("{identity}", "").strip()
            if not label:
                continue
            drawer_of.setdefault(label, str(key))
            for tool in spec["tools"]:
                by_tool.setdefault(str(tool), label)
    return by_tool, drawer_of


def format_block(identity: str, items: list[tuple[str, str, str]], groups: tuple[dict, dict] = ({}, {}),
                 max_shown: int = MAX_NAMES_SHOWN, days: float = NEW_TOOL_DAYS) -> str:
    """items: [(name, server, description)]. "" when there are none."""
    if not items:
        return ""
    by_tool, drawer_of = groups
    rank = {name: i for i, name in enumerate(by_tool)}   # each path's own order
    order: list[str] = []
    grouped: dict[str, list[tuple[str, str]]] = {}
    for label in drawer_of:                       # menu order first
        for name, _server, desc in sorted(items, key=lambda item: rank.get(item[0], 0)):
            if by_tool.get(name) == label:
                grouped.setdefault(label, []).append((name, desc))
        if label in grouped:
            order.append(label)
    for name, server, desc in items:              # then by server
        if name not in by_tool or by_tool[name] not in drawer_of:
            grouped.setdefault(server, []).append((name, desc))
            if server not in order:
                order.append(server)
    lines = [f"[NEW IN YOUR TOOLBOX, {identity}: tools added in the last {int(days)} days that you "
             "haven't used yet; a name leaves this list once you've used it."]
    # A few from each group rather than all of the first ones, so the notice
    # shows the spread of what arrived.
    share = max(2, max_shown // max(1, len(order)))
    shown = 0
    left: list[str] = []
    for label in order:
        names = grouped[label]
        room = max(0, min(share, max_shown - shown))
        here, rest = names[:room], names[room:]
        left.extend(name for name, _ in rest)
        if here:
            parts = [f"{name} ({h})" if (h := hint(desc)) else name for name, desc in here]
            lines.append(f"  {label}: " + ", ".join(parts))
            shown += len(here)
    if left:
        create = all(drawer_of.get(by_tool.get(name, ""), "") == "create" for name in left)
        where = "open the Create drawer" if create else "the toolbox menu below has them"
        lines.append(f"  and {len(left)} more: {where}.")
    lines[-1] += "]"
    return "\n".join(lines)


# ── reading the house ───────────────────────────────────────────────────────

async def live_catalog() -> dict[str, tuple[str, str]]:
    """{tool name: (server, description)} for everything connected right now (no scoping)."""
    from services import anam_tool_gateway as gateway
    from services.mcp_bridge import mcp_bridge

    found: dict[str, tuple[str, str]] = {}
    for tool in mcp_bridge.get_tools():
        server = mcp_bridge._tool_server_map.get(tool["name"])
        if server:
            found[tool["name"]] = (server, str(tool.get("description") or ""))
    for name, tool in (await gateway._local_tools()).items():
        found[name] = ("anam-context", str(getattr(tool, "description", "") or ""))
    return found


def scoped(catalog: dict, identity: str) -> dict:
    """Only what this identity reaches in ordinary use: no sibling profiles, no Vox, nothing disabled."""
    from services import anam_tool_gateway as gateway

    return {
        name: entry for name, entry in catalog.items()
        if gateway._visible(entry[0], name) and gateway._server_visible_to_identity(entry[0], identity)
    }


_INVOKE_RE = re.compile(r'"operation"\s*:\s*"invoke"')
_TOOL_RE = re.compile(r'"tool"\s*:\s*"([A-Za-z0-9_.-]+)"')


def used_from_rows(rows) -> set[str]:
    """Tool names actually called, from tool_audit (tool_name, input_summary) rows."""
    used: set[str] = set()
    for tool_name, summary in rows:
        tool_name, summary = str(tool_name or ""), str(summary or "")
        if "anam" in tool_name.lower():
            if _INVOKE_RE.search(summary) or tool_name.endswith("anam_invoke"):
                match = _TOOL_RE.search(summary)
                if match:
                    used.add(match.group(1))
            continue
        used.add(re.split(r"__|\.", tool_name)[-1])
    return used


async def used_since(db, identity: str, since_epoch: int) -> set[str]:
    key = str(identity or "").strip()
    rows = await db.execute_fetchall(
        "SELECT tool_name, input_summary FROM tool_audit "
        "WHERE identity IN (?, ?, ?) AND created_at_epoch >= ?",
        (key, key.lower(), key.capitalize(), int(since_epoch)),
    )
    return used_from_rows(rows)


def _menu() -> dict:
    try:
        path = Path(__file__).resolve().parent.parent / "mcp-servers.json"
        return json.loads(path.read_text(encoding="utf-8")).get("toolMenu") or {}
    except Exception:
        return {}


async def build_block(db, identity: str, catalog: dict | None = None, now: datetime | None = None,
                      first_seen_path: Path | None = None) -> str:
    """The block for `identity`, or "" when nothing is new for that companion."""
    now = now or datetime.now(timezone.utc)
    catalog = catalog if catalog is not None else await live_catalog()
    first_seen = stamp_first_seen(catalog, now=now, path=first_seen_path)
    if not NOTICE_ENABLED:
        return ""
    mine = scoped(catalog, identity)
    fresh = new_names(mine, first_seen, (), now)
    if not fresh:
        return ""
    since = min(_parse(first_seen[name]) for name in fresh)
    used = await used_since(db, identity, int(since.timestamp()) - 60)
    fresh = [name for name in fresh if name not in used]
    items = [(name, mine[name][0], mine[name][1]) for name in fresh]
    return format_block(identity, items, menu_groups(_menu()))


async def new_tools_block(db, identity: str) -> str:
    """Cached (the hands card's cadence) and never-raising, for the context hook."""
    key = str(identity or "").strip()
    if not key or db is None:
        return ""
    try:
        from services.tool_hands import _CACHE_SECONDS
        catalog = await live_catalog()
        fingerprint = hash(frozenset(catalog))
        cached = _cache.get(key.lower())
        if cached and cached[1] == fingerprint and time.monotonic() - cached[0] < _CACHE_SECONDS:
            return cached[2]
        block = await build_block(db, key, catalog)
    except Exception as exc:
        log.debug("new-tools notice unavailable for %s: %s", key, exc)
        return ""
    _cache[key.lower()] = (time.monotonic(), fingerprint, block)
    return block
