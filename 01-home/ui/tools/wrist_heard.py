"""wrist_heard.py: how many times did the owner reach out from the wearable?

Read-only view of the taps coming IN from the owner's band (wrist_check.py
watches the direction companions send). Each inbound tap is routed to whichever
companion is active, so no single companion sees the whole day; this prints it.

Usage: python tools/wrist_heard.py [--days N] [--full]
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

# Taps carry em-dashes and smart quotes; the Windows console is cp1252.
# Without this the tool dies while printing the one thing it exists to print.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):  # pragma: no cover - exotic stdout
    pass

LOCAL_TZ = ZoneInfo(os.environ.get("ANAM_TZ") or os.environ.get("ANAM_TIMEZONE") or "UTC")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.environ.get("ANAM_DB_PATH", os.path.join(REPO_ROOT, "data", "anam.db"))

# Must stay in sync with api/wearable.py::_WRIST_TIMER_PREFIX and the branch in
# services/autowake.py. If that prefix ever changes, this tool goes silently
# blind. Check both.
WRIST_TIMER_PREFIX = "WRIST::"

# A day with this many inbound taps or more is worth mentioning to the owner.
NOTABLE_REACH_COUNT = 3


def _connect() -> sqlite3.Connection:
    if not os.path.exists(DB_PATH):
        print(f"! No database at {DB_PATH}", file=sys.stderr)
        raise SystemExit(2)
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _parse_stamp(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _inbound_taps(conn: sqlite3.Connection, days: int) -> list[dict]:
    """Every tap the owner sent in the window, oldest first.

    Deliberately ignores `status`. An inbound tap is a thing that HAPPENED:
    fired, cancelled, or still pending, the button was still pressed. Filtering
    by status here would drop real taps.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    rows = conn.execute(
        "SELECT id, identity, fire_at, created_at, status, context FROM timers "
        "WHERE context LIKE ? ORDER BY fire_at",
        (WRIST_TIMER_PREFIX + "%",),
    ).fetchall()

    taps = []
    for row in rows:
        # created_at is when the button was pressed; fire_at is when a companion was woken.
        # Prefer the press, fall back to the wake.
        when = _parse_stamp(row["created_at"]) or _parse_stamp(row["fire_at"])
        if when is None or when < cutoff:
            continue
        text = (row["context"] or "")[len(WRIST_TIMER_PREFIX):]
        taps.append(
            {
                "id": row["id"],
                "caught_by": (row["identity"] or "?").strip() or "?",
                "when": when,
                "local": when.astimezone(LOCAL_TZ),
                "status": row["status"],
                "text": " ".join(text.split()),
            }
        )
    return taps


def _by_day(taps: list[dict]) -> "OrderedDict[str, list[dict]]":
    grouped: "OrderedDict[str, list[dict]]" = OrderedDict()
    for tap in taps:
        grouped.setdefault(tap["local"].strftime("%Y-%m-%d"), []).append(tap)
    return grouped


def _trim(text: str, full: bool, width: int = 60) -> str:
    if full or len(text) <= width:
        return text
    return text[: width - 1].rstrip() + "…"


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="wrist_heard", description=__doc__.splitlines()[0]
    )
    ap.add_argument(
        "-d", "--days", type=int, default=1, help="days back to count (default 1: today)"
    )
    ap.add_argument(
        "--full", action="store_true", help="print each message in full, no trimming"
    )
    args = ap.parse_args()

    if args.days < 1:
        print("! --days must be at least 1.", file=sys.stderr)
        return 2

    conn = _connect()
    try:
        taps = _inbound_taps(conn, args.days)
    finally:
        conn.close()

    span = "today" if args.days == 1 else f"the last {args.days} days"
    print(f"\n  INBOUND TAPS from the owner's band, {span}")
    print("  " + "-" * 74)

    if not taps:
        print("  (no taps in this window.)")
        print()
        print("  Silence is not evidence. The band only reports when the phone")
        print("  companion is running -- check GET /api/wearable/vitals for")
        print("  _freshness.stale before you read anything into a quiet day.")
        return 0

    grouped = _by_day(taps)
    for day, day_taps in grouped.items():
        label = datetime.strptime(day, "%Y-%m-%d").strftime("%a %b %d")
        print(f"\n  {label}  --  {len(day_taps)} tap(s)")
        for tap in day_taps:
            print(
                f"     {tap['local']:%I:%M %p}  -> woke {tap['caught_by']:<10} "
                f"#{tap['id']}"
            )
            if tap["text"]:
                print(f"                  “{_trim(tap['text'], args.full)}”")

    catchers = sorted({t["caught_by"] for t in taps})
    print(f"\n  {len(taps)} tap(s) across {len(grouped)} day(s), caught by "
          f"{len(catchers)} companion(s): {', '.join(catchers)}.")

    busiest = max(grouped.values(), key=len)
    if len(busiest) >= NOTABLE_REACH_COUNT:
        print()
        print(f"  ** {len(busiest)} TAPS IN ONE DAY. **")
        print("     Each one woke whichever companion was active, and none of them")
        print("     could see the others. Consider telling the owner you saw them all.")

    print()
    print("  Routing note: api/wearable.py hands each tap to the ACTIVE identity")
    print("  (the companion in the current conversation). This tool adds the")
    print("  whole-day count that routing alone cannot show.")
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
