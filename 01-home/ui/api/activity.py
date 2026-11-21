"""Cross-session activity tracking helpers."""

import json
import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from config import RITUALS_DIR, TIMEZONE

log = logging.getLogger(__name__)

ACTIVITY_FILE = RITUALS_DIR / "activity_log.json"


def _read_log() -> list[dict]:
    if ACTIVITY_FILE.exists():
        try:
            return json.loads(ACTIVITY_FILE.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return []
    return []


def get_recent_external_activity(identity: str, hours: int = 24) -> str | None:
    """Build an orientation context block for external activity.

    Called by build_orientation_context() to inject cross-session awareness.
    """
    entries = _read_log()
    cutoff = time.time() - (hours * 3600)
    tz = ZoneInfo(TIMEZONE)
    now = datetime.now(tz)

    # Get all recent activity for this identity from external sources
    relevant = [
        e for e in entries
        if e.get("epoch", 0) > cutoff
        and e.get("identity", "").lower() == identity.lower()
    ]

    if not relevant:
        return None

    lines = ["[External sessions today:]"]
    for entry in relevant[-5:]:  # Last 5 entries max
        try:
            ts = datetime.fromisoformat(entry["timestamp"])
            ago_seconds = (now - ts).total_seconds()
            if ago_seconds < 60:
                ago = "just now"
            elif ago_seconds < 3600:
                ago = f"{int(ago_seconds / 60)} min ago"
            else:
                ago = f"{ago_seconds / 3600:.1f}h ago"

            source = entry.get("source", "unknown")
            summary = entry.get("summary", "activity")
            duration = entry.get("duration_minutes")
            dur_str = f" ({duration} min)" if duration else ""

            lines.append(f"  - {ago} via {source}: {summary}{dur_str}")
        except (ValueError, KeyError):
            continue

    if len(lines) == 1:
        return None  # Only header, no entries

    lines.append("  (These sessions ran outside this app; the owner was talking with you there, not absent)")
    return "\n".join(lines)
