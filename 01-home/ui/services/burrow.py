"""Burrow, the server side: a companion compacts its own session when it chooses.

# ANAM GUIDE: BURROW (CHOSEN COMPACTION)
# What: Small pure helpers for the Burrow mod (~/.claude/mods/burrow). The mod
#   gives every Claude Code session a context gauge on each prompt plus `peek` and
#   `burrow` tools. In a headless -p session like Anam's, the engine refuses a
#   mod's own $.session.compact ("compaction here runs inside a turn (a /compact
#   prompt)"), so Anam runs the compaction instead. claude_subprocess spots
#   the burrow tool call, and once that turn ends it sends the session a
#   `/compact <keep>` message under the same turn lock, so nothing interleaves
#   with the next user message.
# Called by: services/claude_subprocess.py (_run_one_turn notices the request;
#   _curl_up_after_turn runs it).
# Edit here when: the burrow tool's name or arguments change, or the log moves.
#
# Why: a session cannot always tell when its context window is getting full.
# The context gauge shows it, and the burrow tool lets the companion choose when
# to compact instead of waiting for the engine to do it at the very edge.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path

from config import DATA_DIR

log = logging.getLogger(__name__)

BURROW_TOOL = "mcp__burrow__burrow"
BURROW_LOG = DATA_DIR / "burrow_log.jsonl"
KEEP_MAX_CHARS = 2000
# A compaction of a very full context (hundreds of thousands of tokens) can take a
# while; the trial at 57K took under 3 seconds. Past this the session is retired
# so a half-finished compaction can never leak into the next turn.
CURL_UP_TIMEOUT_S = 600


def burrow_request_from_event(event: dict) -> str | None:
    """If this NDJSON event is an assistant message calling the burrow tool,
    return the `keep` text ('' when none was given). Otherwise None."""
    if not isinstance(event, dict) or event.get("type") != "assistant":
        return None
    blocks = (event.get("message") or {}).get("content") or []
    for block in blocks:
        if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") == BURROW_TOOL:
            raw = (block.get("input") or {}).get("keep")
            return raw.strip() if isinstance(raw, str) else ""
    return None


def build_compact_command(keep: str) -> str:
    """The `/compact` line Anam sends. Whitespace is folded to one line so
    the slash command always parses, and the text is capped."""
    clean = re.sub(r"\s+", " ", keep or "").strip()[:KEEP_MAX_CHARS]
    return f"/compact {clean}" if clean else "/compact"


def record_curl_up(identity: str, conversation_id: str, keep: str, outcome: dict,
                   path: Path | None = None) -> None:
    """Append one line per curl-up so we can see who burrowed, when, and how
    much folded. Never raises: a failed log must not break a turn."""
    row = {
        "at": datetime.now(timezone.utc).isoformat(),
        "identity": identity,
        "conversation_id": conversation_id,
        "keep": keep,
        **outcome,
    }
    try:
        target = path or BURROW_LOG
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        log.debug("burrow log write failed", exc_info=True)
