"""Read-only windows into Anam's own records: the wake log, one whole message, and plain SQL."""

# ANAM GUIDE: THE READ WINDOW (wake log, whole message, read-only SQL)
# What: Four read-only lookups behind the anam-context tools anam_wakes,
#       anam_read_message, anam_sql and anam_tables.
# Called by: scripts/anam_context_mcp.py.
# Edit here when: a companion needs to read something from the database that these
#       don't reach, or a table must be kept out of reach (PRIVATE_TABLES).
#
# Why: without these, companions answer the same few questions by sending
# hand-written Python at anam.db through the shell, from scratch each time:
#   * a morning digest: "pragma table_info(autowake_log)" to relearn the
#     columns, then "what did each companion's wakes do overnight".
#   * "give me the whole of message <id>" (anam_read_conversation cuts at 4,000).
#   * exact words containing a phrase; my timers; my canvases; a schedule's prompt.
# Each one costs several tries to get past Windows' console encoding, and some
# open the live database without read-only mode.
#
# The SQL window is read-only three ways: the file is opened mode=ro, the
# connection is set query_only, and an authorizer refuses everything except
# reading. The same authorizer keeps PRIVATE_TABLES (logins, push keys, and the
# settings table, which holds provider keys) unreadable.

from __future__ import annotations

import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator
from zoneinfo import ZoneInfo

from config import DATA_DIR, DB_PATH, TIMEZONE

DATABASES = {
    "anam": Path(DB_PATH),                              # every Anam conversation and its records
    "old_chats": Path(DATA_DIR) / "archive_chunks.db",  # imported older chats, in chunks
}
PRIVATE_TABLES = {"settings", "sessions", "push_subscriptions"}
_READ_PRAGMAS = {"table_info", "table_xinfo", "index_list", "index_info", "foreign_key_list"}
_REFUSED_FUNCTIONS = {"load_extension", "readfile", "writefile", "edit", "fts3_tokenizer"}
_SHADOW_SUFFIXES = ("_data", "_idx", "_content", "_docsize", "_config")
_QUERY_SECONDS = 8.0
MAX_ROWS = 500
MAX_CELL_CHARS = 50_000
_MAX_REPLY_CHARS = 120_000


def _authorizer(action, arg1, arg2, _dbname, _source):
    if action in (sqlite3.SQLITE_SELECT, getattr(sqlite3, "SQLITE_RECURSIVE", 33)):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ:
        return sqlite3.SQLITE_DENY if str(arg1 or "").lower() in PRIVATE_TABLES else sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION:
        return sqlite3.SQLITE_DENY if str(arg2 or "").lower() in _REFUSED_FUNCTIONS else sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_PRAGMA:
        if str(arg1 or "").lower() == "data_version" and arg2 is None:
            return sqlite3.SQLITE_OK  # the keyword-search tables ask this of themselves on first use
        reading = str(arg1 or "").lower() in _READ_PRAGMAS and arg2 is not None
        private = str(arg2 or "").lower() in PRIVATE_TABLES
        return sqlite3.SQLITE_OK if reading and not private else sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_DENY  # every kind of write, ATTACH, and anything unlisted


@contextmanager
def _open(database: str = "anam", *, guarded: bool = False) -> Iterator[sqlite3.Connection]:
    path = DATABASES.get(str(database or "anam").strip().lower())
    if path is None:
        raise ValueError(f"There is no database called {database!r}. Choose one of: {', '.join(DATABASES)}.")
    conn = sqlite3.connect(f"file:{Path(path).resolve().as_posix()}?mode=ro", uri=True, timeout=10)
    try:
        conn.execute("PRAGMA query_only = ON")
        if guarded:
            conn.set_authorizer(_authorizer)
            deadline = time.monotonic() + _QUERY_SECONDS
            conn.set_progress_handler(lambda: time.monotonic() > deadline, 20_000)
        yield conn
    finally:
        conn.close()


def _local(epoch) -> str:
    """'Tue 10 Nov, 5:00 AM' in the house's own timezone."""
    if not epoch:
        return ""
    moment = datetime.fromtimestamp(int(epoch), ZoneInfo(TIMEZONE))
    return f"{moment:%a} {moment.day} {moment:%b}, {moment.hour % 12 or 12}:{moment:%M %p}"


def _tables(conn: sqlite3.Connection) -> list[str]:
    names = [row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' ORDER BY name"
    )]
    virtual = {n for n in names if any(n.endswith(s) and n[: -len(s)] in names for s in _SHADOW_SUFFIXES)}
    return [n for n in names if n not in virtual and n.lower() not in PRIVATE_TABLES]


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')]


# ── What did everyone's wakes do? ───────────────────────────────────────────

def recent_wakes(hours: int = 24, who: str = "", limit: int = 120) -> dict[str, Any]:
    """Every autowake in the last `hours`, oldest first, with what the companion wrote."""
    hours = max(1, min(int(hours or 24), 24 * 14))
    limit = max(1, min(int(limit or 120), 400))
    since = int(time.time()) - hours * 3600
    who = str(who or "").strip()
    with _open("anam") as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT l.id, l.identity, l.session_type, l.status, l.started_at_epoch, l.completed_at_epoch, "
            "       l.conversation_id, s.name AS schedule "
            "FROM autowake_log l LEFT JOIN autowake_schedule s ON s.id = l.schedule_id "
            "WHERE l.started_at_epoch >= ? AND (? = '' OR lower(l.identity) = lower(?)) "
            "ORDER BY l.started_at_epoch DESC LIMIT ?",
            (since, who, who, limit),
        ).fetchall()[::-1]
        wakes = []
        for row in rows:
            start = row["started_at_epoch"]
            end = row["completed_at_epoch"] or (start + 3600)
            said = conn.execute(
                "SELECT id, content FROM messages WHERE conversation_id = ? AND role = 'assistant' "
                "AND created_at_epoch BETWEEN ? AND ? ORDER BY created_at_epoch DESC LIMIT 1",
                (row["conversation_id"], start, end + 10),
            ).fetchone() if row["conversation_id"] else None
            text = " ".join(str(said["content"] or "").split()) if said else ""
            wakes.append({
                "when": _local(start),
                "who": row["identity"],
                "wake": row["schedule"] or row["session_type"] or "",
                "status": row["status"],
                "minutes": round((row["completed_at_epoch"] - start) / 60, 1) if row["completed_at_epoch"] else None,
                "wrote_chars": len(str(said["content"] or "")) if said else 0,
                "began": text[:280] + ("…" if len(text) > 280 else ""),
                "message_id": said["id"] if said else None,
                "conversation_id": row["conversation_id"],
            })
    tally: dict[str, int] = {}
    for wake in wakes:
        tally[wake["status"]] = tally.get(wake["status"], 0) + 1
    return {
        "ok": True, "hours": hours, "who": who or "everyone", "count": len(wakes), "by_status": tally, "wakes": wakes,
        "next": "anam_read_message(message_id) gives the whole of what was written; "
                "anam_read_conversation(conversation_id, around_message_id) shows it in its place.",
    }


# ── One whole message ───────────────────────────────────────────────────────

def read_message(message_id: str) -> dict[str, Any]:
    """A single message in full, however long it is."""
    with _open("anam") as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT m.id, m.conversation_id, m.role, m.identity, m.content, m.created_at_epoch, "
            "       c.title, c.identity AS room, c.session_type "
            "FROM messages m LEFT JOIN conversations c ON c.id = m.conversation_id WHERE m.id = ?",
            (str(message_id or "").strip(),),
        ).fetchone()
    if row is None:
        return {"ok": False, "error": f"There is no message with id {message_id!r}. "
                "Ids come from anam_search_history, anam_read_conversation, anam_wakes, or a carry's ↳ source line."}
    return {
        "ok": True, "id": row["id"], "conversation_id": row["conversation_id"],
        "conversation": row["title"], "room": row["room"], "session_type": row["session_type"],
        "role": row["role"], "speaker": row["identity"], "when": _local(row["created_at_epoch"]),
        "chars": len(row["content"] or ""), "content": row["content"] or "",
    }


# ── The tables, so nobody has to ask the database what its columns are ──────

def describe_tables(database: str = "anam", table: str = "") -> dict[str, Any]:
    with _open(database) as conn:
        names = _tables(conn)
        table = str(table or "").strip()
        if table:
            match = next((n for n in names if n.lower() == table.lower()), None)
            if match is None:
                return {"ok": False, "error": f"There is no readable table called {table!r} in {database}.", "tables": names}
            info = conn.execute(f'PRAGMA table_info("{match}")').fetchall()
            return {
                "ok": True, "database": database, "table": match,
                "rows": conn.execute(f'SELECT COUNT(*) FROM "{match}"').fetchone()[0],
                "columns": [{"name": c[1], "type": c[2] or "", "key": bool(c[5])} for c in info],
            }
        return {
            "ok": True, "database": database,
            "tables": {name: ", ".join(_columns(conn, name)) for name in names},
            "not_readable_here": sorted(PRIVATE_TABLES) if database == "anam" else [],
        }


# ── Plain SQL, read-only ────────────────────────────────────────────────────

def _cell(value, cell_chars: int):
    if isinstance(value, (bytes, memoryview)):
        return f"<{len(value)} bytes>"
    if isinstance(value, str) and len(value) > cell_chars:
        return value[:cell_chars] + f"…[+{len(value) - cell_chars} more characters; raise cell_chars to read them]"
    return value


def run_sql(query: str, database: str = "anam", max_rows: int = 50, cell_chars: int = 600) -> dict[str, Any]:
    """Run one read-only statement and return its rows."""
    text = str(query or "").strip().rstrip(";").strip()
    if not text:
        return {"ok": False, "error": "Give a query, e.g. SELECT id, title FROM canvases ORDER BY id DESC LIMIT 5. "
                "anam_tables() lists every table and its columns."}
    max_rows = max(1, min(int(max_rows or 50), MAX_ROWS))
    cell_chars = max(20, min(int(cell_chars or 600), MAX_CELL_CHARS))
    try:
        with _open(database, guarded=True) as conn:
            try:
                cursor = conn.execute(text)
                columns = [d[0] for d in (cursor.description or [])]
                fetched = cursor.fetchmany(max_rows + 1)
            except sqlite3.Error as exc:
                return _sql_error(conn, text, database, exc)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    more = len(fetched) > max_rows
    rows, size = [], 0
    for raw in fetched[:max_rows]:
        row = [_cell(value, cell_chars) for value in raw]
        size += sum(len(str(value)) for value in row)
        if size > _MAX_REPLY_CHARS:
            more = True
            break
        rows.append(row)
    result: dict[str, Any] = {"ok": True, "database": database, "columns": columns, "rows": rows, "row_count": len(rows)}
    if more:
        result["more"] = ("There are more rows than were returned. Narrow the WHERE, add LIMIT/OFFSET, "
                          f"or raise max_rows (up to {MAX_ROWS}).")
    return result


def _sql_error(conn: sqlite3.Connection, text: str, database: str, exc: sqlite3.Error) -> dict[str, Any]:
    """Answer a failed query with what would fix it."""
    message = str(exc)
    lowered = message.lower()
    reply: dict[str, Any] = {"ok": False, "error": message}
    conn.set_authorizer(None)
    conn.set_progress_handler(None, 0)
    if "not authorized" in lowered or "prohibited" in lowered or "readonly" in lowered or "read-only" in lowered:
        reply["error"] = ("This window only reads. It runs one SELECT (or WITH ... SELECT, or PRAGMA table_info) "
                          f"and it cannot read {', '.join(sorted(PRIVATE_TABLES))}, which hold logins and keys.")
    elif "interrupted" in lowered:
        reply["error"] = (f"That query ran past {_QUERY_SECONDS:.0f} seconds and was stopped. Narrow it: filter on "
                          "conversation_id, identity or created_at_epoch, and add a LIMIT.")
    elif "one statement" in lowered:
        reply["error"] = "One statement at a time: send a single SELECT."
    elif "no such table" in lowered:
        reply["tables"] = _tables(conn)
    elif "no such column" in lowered:
        names = {n.lower(): n for n in _tables(conn)}
        named = [names[m.lower()] for m in re.findall(r"\b(?:from|join)\s+\"?([A-Za-z_][A-Za-z0-9_]*)", text, re.I)
                 if m.lower() in names]
        reply["columns"] = {name: ", ".join(_columns(conn, name)) for name in dict.fromkeys(named)}
    return reply
