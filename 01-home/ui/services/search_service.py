"""Semantic search over message history using SQLite FTS5.

Uses the messages_fts virtual table (created by migration 009) for
full-text search, with optional identity filtering.
"""

import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import aiosqlite

from config import TIMEZONE

log = logging.getLogger(__name__)


async def search_messages(
    db: aiosqlite.Connection,
    query: str,
    identity: str | None = None,
    limit: int = 20,
    speaker: str | None = None,
    after: str | None = None,
    before: str | None = None,
) -> list[dict]:
    'Search messages using FTS5 MATCH.'
    if not query or not query.strip():
        return []

    # Sanitize query for FTS5 — escape special chars, use prefix matching
    clean_query = _sanitize_fts_query(query.strip())
    if not clean_query:
        return []

    # FTS5 MATCH query with rank ordering
    sql = """
        SELECT m.id, m.content, m.identity, m.role, m.created_at,
               m.conversation_id, c.title, c.identity as conv_identity,
               rank, m.metadata
        FROM messages_fts fts
        JOIN messages m ON m.rowid = fts.rowid
        JOIN conversations c ON m.conversation_id = c.id
        WHERE messages_fts MATCH ?
    """
    params = [clean_query]

    if identity:
        sql += " AND c.identity = ?"
        params.append(identity)

    if speaker:
        from services.room_crossfeed import speaker_filter_sql
        clause, clause_params = speaker_filter_sql(speaker)
        sql += " AND " + clause
        params.extend(clause_params)

    if after:
        sql += " AND m.created_at >= ?"
        params.append(after)
    if before:
        sql += " AND m.created_at < ?"
        # Treat YYYY-MM-DD as exclusive end-of-day (< YYYY-MM-DD+1 logic handled by caller)
        params.append(before)

    sql += " ORDER BY rank LIMIT ?"
    params.append(limit)

    try:
        rows = await db.execute_fetchall(sql, tuple(params))
    except Exception as e:
        log.warning("FTS5 search failed for query '%s': %s", query, e)
        return []

    tz = ZoneInfo(TIMEZONE)
    now = datetime.now(tz)
    results = []

    for row in rows:
        msg_id, content, msg_identity, role, created_at, conv_id, conv_title, conv_identity, rank, metadata = row

        # Build preview
        preview = (content or "").strip().replace("\n", " ")
        if len(preview) > 200:
            preview = preview[:200].rsplit(" ", 1)[0] + "..."

        # Time ago
        try:
            msg_dt = datetime.fromisoformat(created_at).replace(tzinfo=timezone.utc).astimezone(tz)
            secs = (now - msg_dt).total_seconds()
            if secs < 3600:
                ago = f"{max(1, int(secs / 60))}m ago"
            elif secs < 86400:
                ago = f"{secs / 3600:.0f}h ago"
            else:
                ago = f"{int(secs / 86400)}d ago"
            formatted_time = msg_dt.strftime("%b %d, %I:%M %p").lstrip("0")
        except (ValueError, TypeError):
            ago = ""
            formatted_time = created_at or ""

        if role == "user":
            from services.room_crossfeed import _user_row_speaker
            speaker = _user_row_speaker(metadata)
        else:
            speaker = msg_identity or conv_identity or "Unknown"

        results.append({
            "id": msg_id,
            "content_preview": preview,
            "speaker": speaker,
            "role": role,
            "identity": conv_identity,
            "conversation_id": conv_id,
            "conversation_title": conv_title or "Untitled",
            "created_at": created_at,
            "time_ago": ago,
            "formatted_time": formatted_time,
            "rank": rank,
        })

    return results


def _sanitize_fts_query(query: str) -> str:
    """Sanitize a query string for FTS5 MATCH.

    Removes special FTS5 operators and wraps terms for prefix matching.
    """
    # Remove FTS5 special characters
    for char in ['"', "'", "*", "(", ")", ":", "^", "{", "}", "~"]:
        query = query.replace(char, " ")

    # Split into terms and wrap each for prefix matching
    terms = [t.strip() for t in query.split() if t.strip()]
    if not terms:
        return ""

    # Use simple term matching (FTS5 implicit AND)
    return " ".join(f'"{t}"' for t in terms[:10])  # Cap at 10 terms
