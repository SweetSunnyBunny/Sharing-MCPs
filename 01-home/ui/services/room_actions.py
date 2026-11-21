"""Optional actions for room taps: a tag in a room can trigger a smart-home tool.

Each room maps to one MCP tool call in data/room_actions.json, for example
{"kitchen": {"tool": "light_on", "arguments": {"area": "kitchen"}}}. Calls go to
the MCP endpoint in ANAM_SMART_HOME_MCP_URL; with it unset, taps are only recorded.
"""

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Optional

import httpx

logger = logging.getLogger(__name__)

from config import DATA_DIR

_CONFIG_FILE = Path(DATA_DIR) / "room_actions.json"  # follows ANAM_DATA_DIR
_TIMEOUT_SECONDS = 12


def _endpoint() -> Optional[str]:
    url = (os.getenv("ANAM_SMART_HOME_MCP_URL") or "").strip()
    return url or None


def load_actions() -> dict:
    """Read the room->action map. Missing or broken config means 'no actions', never a crash."""
    try:
        if not _CONFIG_FILE.exists():
            return {}
        data = json.loads(_CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("room_actions config unreadable: %s", exc)
        return {}
    return data if isinstance(data, dict) else {}


def action_for(room: str) -> Optional[dict]:
    """The configured action for a room, if any. Room names match exactly (lowercased)."""
    entry = load_actions().get((room or "").strip().lower())
    if not isinstance(entry, dict):
        return None
    if not entry.get("tool"):
        return None
    if entry.get("enabled") is False:
        return None
    return entry


async def _call_smart_home(tool: str, arguments: dict) -> bool:
    url = _endpoint()
    if not url:
        logger.info("room action skipped (%s): ANAM_SMART_HOME_MCP_URL not set", tool)
        return False
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool, "arguments": arguments or {}},
    }
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
            resp = await client.post(
                url,
                json=payload,
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                },
            )
        if resp.status_code >= 400:
            logger.warning("room action %s failed: HTTP %s", tool, resp.status_code)
            return False
    except (httpx.HTTPError, asyncio.TimeoutError) as exc:
        logger.warning("room action %s failed: %s", tool, exc)
        return False

    logger.info("room action fired: %s %s", tool, arguments)
    return True


# Phones often open a tag's URL twice in quick succession. Both taps are still
# recorded, but the action only fires once per room within this window.
_DEBOUNCE_SECONDS = 45
_last_fired: dict[str, float] = {}


def _debounced(room: str) -> bool:
    now = asyncio.get_event_loop().time()
    last = _last_fired.get(room)
    if last is not None and (now - last) < _DEBOUNCE_SECONDS:
        return True
    _last_fired[room] = now
    return False


async def fire_for_room(room: str) -> None:
    """Run the configured action for a room. Errors are logged, never raised to the caller."""
    try:
        key = (room or "").strip().lower()
        entry = action_for(key)
        if not entry:
            return
        if _debounced(key):
            return
        await _call_smart_home(entry["tool"], entry.get("arguments") or {})
    except Exception as exc:  # noqa: BLE001 - an action failure must not break the tap request
        logger.warning("room action crashed for %s: %s", room, exc)
