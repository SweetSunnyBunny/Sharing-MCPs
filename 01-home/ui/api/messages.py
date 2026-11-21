"""REST: conversation history for display."""

import json
import logging
import re

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from db.database import get_db, release_db
from services.chat_session_ops import update_conversation_pin
from services.conversation_folders import (
    create_folder, delete_folder, list_folders, set_conversation_folder, update_folder,
)
from services.rate_limit import limiter
from services.personal_state import create_curated_memory, delete_curated_memory, list_curated_memories
from services.session_manager import (
    get_messages, get_conversations, rename_conversation, delete_conversation,
    update_message_metadata,
)

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/messages")

# The curated reaction palette. Keep it the same as the picker list in
# static/js/chat.js.
VALID_REACTIONS = {
    "\U0001f44d",    # thumbs up
    "\u2764\ufe0f",  # red heart
    "\U0001f602",    # face with tears of joy
    "\U0001f62e",    # face with open mouth
    "\U0001f622",    # crying face
    "\U0001f64f",    # folded hands
    "\U0001f389",    # party popper
    "\U0001f525",    # fire
    "\u2728",        # sparkles
    "\U0001f319",    # crescent moon
    "\u2615",        # hot beverage
    "\U0001f33b",    # sunflower
    "\U0001f440",    # eyes
    "\U0001f4af",    # hundred points
    "\U0001f917",    # hugging face
    "\U0001faf6",    # heart hands
}

# Custom emoji are reaction keys too, stored as `:name:`. The browser picker
# and the companions' <react>:name:</react> tags both use this shortcode shape,
# and chat_turn_finalize accepts the same shape with the same normalisation.
# The check is on the shape, not the local manifest, because the CDN manifest
# the picker reads can carry emoji newer than the offline copy in static/emoji/.
_CUSTOM_REACTION = re.compile(r":([a-z0-9][a-z0-9_-]{0,62}):")


def _normalize_reaction(reaction: str) -> str | None:
    """The stored key for a reaction, or None if it isn't one we accept."""
    reaction = (reaction or "").strip()
    if reaction in VALID_REACTIONS:
        return reaction
    m = _CUSTOM_REACTION.fullmatch(reaction.lower())
    if m:
        return f":{m.group(1).replace('_', '-')}:"
    return None


@router.get("/conversations")
async def list_conversations(identity: str = None):
    db = await get_db()
    try:
        convos = await get_conversations(db, identity)
        return {"conversations": convos}
    finally:
        await release_db(db)


@router.get("/conversations/{conversation_id}")
async def get_conversation_messages(
    conversation_id: str, limit: int = 100, offset: int = 0
):
    db = await get_db()
    try:
        messages = await get_messages(db, conversation_id, limit, offset)
        return {"messages": messages}
    finally:
        await release_db(db)


@router.put("/conversations/{conversation_id}/rename")
async def rename_convo(conversation_id: str, title: str = Body(..., embed=True)):
    db = await get_db()
    try:
        ok = await rename_conversation(db, conversation_id, title)
        return {"ok": ok}
    finally:
        await release_db(db)


@router.delete("/conversations/{conversation_id}")
async def delete_convo(conversation_id: str):
    db = await get_db()
    try:
        ok = await delete_conversation(db, conversation_id)
        return {"ok": ok}
    finally:
        await release_db(db)


# ── Pins and folders (services/conversation_folders.py) ──
#
# The sidebar pins over HTTP rather than the websocket so it gets an answer
# back and can show whether the tap landed.

@router.put("/conversations/{conversation_id}/pin")
async def pin_convo(conversation_id: str, pinned: bool = Body(True, embed=True)):
    db = await get_db()
    try:
        rows = await db.execute_fetchall(
            "SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)
        )
    finally:
        await release_db(db)
    if not rows:
        return JSONResponse({"ok": False, "error": "No such conversation"}, status_code=404)
    payload = await update_conversation_pin(conversation_id, bool(pinned))
    return {"ok": True, "conversation_id": conversation_id, "pinned": payload["pinned"]}


class FolderBody(BaseModel):
    name: str | None = None
    color: str | None = None


@router.get("/folders")
async def folders_list():
    db = await get_db()
    try:
        return {"folders": await list_folders(db)}
    finally:
        await release_db(db)


@router.post("/folders")
async def folders_create(body: FolderBody):
    db = await get_db()
    try:
        try:
            folder = await create_folder(db, body.name or "", body.color)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return {"ok": True, "folder": folder}
    finally:
        await release_db(db)


@router.put("/folders/{folder_id}")
async def folders_update(folder_id: str, body: FolderBody):
    db = await get_db()
    try:
        try:
            folder = await update_folder(db, folder_id, name=body.name, color=body.color)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        if folder is None:
            return JSONResponse({"ok": False, "error": "No such folder"}, status_code=404)
        return {"ok": True, "folder": folder}
    finally:
        await release_db(db)


@router.delete("/folders/{folder_id}")
async def folders_delete(folder_id: str):
    db = await get_db()
    try:
        ok = await delete_folder(db, folder_id)
        if not ok:
            return JSONResponse({"ok": False, "error": "No such folder"}, status_code=404)
        return {"ok": True}
    finally:
        await release_db(db)


@router.put("/conversations/{conversation_id}/folder")
async def convo_set_folder(conversation_id: str, folder_id: str | None = Body(None, embed=True)):
    db = await get_db()
    try:
        meta = await set_conversation_folder(db, conversation_id, folder_id or None)
        if meta is None:
            return JSONResponse(
                {"ok": False, "error": "No such conversation or folder"}, status_code=404
            )
        return {"ok": True, "conversation_id": conversation_id, "folder": meta.get("folder")}
    finally:
        await release_db(db)


# ── Reactions ──

class ReactionBody(BaseModel):
    reaction: str
    reactor: str = "Owner"


@router.post("/{message_id}/react")
@limiter.limit("30/minute")
async def toggle_reaction(request: Request, message_id: str, body: ReactionBody):
    """Add or remove one reactor's reaction on a message (the owner or any identity)."""
    db = await get_db()
    try:
        rows = await db.execute_fetchall(
            "SELECT metadata, conversation_id, role, identity, content "
            "FROM messages WHERE id = ?", (message_id,)
        )
        if not rows:
            return JSONResponse(status_code=404, content={"error": "Message not found"})

        meta = json.loads(rows[0][0]) if rows[0][0] else {}
        conversation_id = rows[0][1]
        msg_role = rows[0][2]
        msg_identity = rows[0][3]
        msg_content = rows[0][4] or ""
        reactions = meta.get("reactions", {})

        # Validate: allow any curated reaction or custom :shortcode:, OR any
        # emoji already present on this message (so the owner can add to a
        # reaction a companion made with an emoji outside the curated palette).
        reaction = body.reaction if body.reaction in reactions else _normalize_reaction(body.reaction)
        if reaction is None:
            return JSONResponse(status_code=400, content={"error": f"Invalid reaction. Use one of: {', '.join(sorted(VALID_REACTIONS))}, or a custom :emoji-name:"})

        # Each reaction is a list of reactor names
        reactors = reactions.get(reaction, [])
        if body.reactor in reactors:
            reactors.remove(body.reactor)
            added = False
        else:
            reactors.append(body.reactor)
            added = True
        reactions[reaction] = reactors
        meta["reactions"] = reactions

        await db.execute(
            "UPDATE messages SET metadata = ? WHERE id = ?",
            (json.dumps(meta), message_id),
        )
        await db.commit()

        # When the owner adds a reaction to a companion's message, queue a short
        # notice the companion sees at the start of its next turn. Adds only.
        if added and body.reactor == "Owner" and msg_role == "assistant" and msg_identity:
            preview = msg_content.strip().replace("\n", " ")
            if len(preview) > 60:
                preview = preview[:60].rsplit(" ", 1)[0] + "…"
            try:
                from services.reaction_notices import queue_reaction_notice
                queue_reaction_notice(conversation_id, msg_identity, reaction, preview)
            except Exception:
                log.debug("reaction notice not queued for %s", conversation_id, exc_info=True)

        # Bust this conversation's context-hook cache so the identity sees the
        # reaction in its next turn instead of a stale (<=120s) cached copy.
        if conversation_id:
            try:
                from services.context_hooks import invalidate_hook_cache_for_conversation
                invalidate_hook_cache_for_conversation(conversation_id)
            except Exception:
                log.debug("hook cache not invalidated for %s", conversation_id, exc_info=True)

        return {"ok": True, "reactions": reactions}
    finally:
        await release_db(db)


# ── Bookmark ──

@router.post("/{message_id}/bookmark")
async def toggle_bookmark(message_id: str):
    """Toggle bookmark on a message."""
    db = await get_db()
    try:
        rows = await db.execute_fetchall(
            "SELECT metadata FROM messages WHERE id = ?", (message_id,)
        )
        if not rows:
            return JSONResponse(status_code=404, content={"error": "Message not found"})

        meta = json.loads(rows[0][0]) if rows[0][0] else {}
        meta["bookmarked"] = not meta.get("bookmarked", False)

        await db.execute(
            "UPDATE messages SET metadata = ? WHERE id = ?",
            (json.dumps(meta), message_id),
        )
        await db.commit()
        return {"ok": True, "bookmarked": meta["bookmarked"]}
    finally:
        await release_db(db)


# ── Curated memories ──

class RememberBody(BaseModel):
    memory_type: str = "insight"
    summary: str
    detail: str = ""
    identity: str | None = None


@router.post("/{message_id}/remember")
async def remember_message(message_id: str, body: RememberBody):
    db = await get_db()
    try:
        memory = await create_curated_memory(
            db,
            message_id=message_id,
            memory_type=body.memory_type,
            summary=body.summary,
            detail=body.detail,
            identity=body.identity,
        )
        await update_message_metadata(db, message_id, {"remembered": True})
        return {"ok": True, "memory": memory}
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    finally:
        await release_db(db)


@router.delete("/memories/{memory_id}")
async def remove_memory(memory_id: str):
    """Delete a curated memory (archives it and any auto-promoted profile fact)."""
    db = await get_db()
    try:
        ok = await delete_curated_memory(db, memory_id=memory_id)
        if not ok:
            return JSONResponse(status_code=404, content={"error": "Memory not found"})
        return {"ok": True}
    finally:
        await release_db(db)


@router.get("/memories")
async def list_memories(identity: str | None = None, limit: int = 20):
    db = await get_db()
    try:
        memories = await list_curated_memories(
            db,
            identity=identity,
            limit=max(1, min(limit, 50)),
        )
        return {"memories": memories}
    finally:
        await release_db(db)


# ── Search ──

@router.get("/search")
async def search_messages(q: str = "", identity: str = None, limit: int = 20):
    """Search messages using FTS5 full-text search with LIKE fallback."""
    if not q or len(q.strip()) < 2:
        return {"results": []}

    db = await get_db()
    try:
        # Try FTS5 first (faster, better ranking)
        results = await _fts5_search(db, q.strip(), identity, limit)
        if results is not None:
            return {"results": results}

        # Fallback to LIKE if FTS table doesn't exist yet
        return {"results": await _like_search(db, q.strip(), identity, limit)}
    finally:
        await release_db(db)


async def _fts5_search(db, query: str, identity: str | None, limit: int):
    """FTS5 full-text search with snippets and ranking."""
    try:
        # Sanitize: wrap each word in quotes for FTS5 safety
        words = query.split()
        fts_query = " ".join(f'"{w}"' for w in words)

        identity_clause = ""
        params: list = [fts_query]
        if identity:
            identity_clause = "AND m.identity = ? "
            params.append(identity)
        params.append(limit)

        rows = await db.execute_fetchall(
            f"""
            SELECT
                m.id, m.conversation_id, c.title, m.identity, m.role,
                snippet(messages_fts, 0, '<mark>', '</mark>', '...', 40),
                m.created_at
            FROM messages_fts
            JOIN messages m ON m.rowid = messages_fts.rowid
            JOIN conversations c ON c.id = m.conversation_id
            WHERE messages_fts MATCH ?
            {identity_clause}
            ORDER BY rank
            LIMIT ?
            """,
            tuple(params),
        )

        results = []
        for row in rows:
            results.append({
                "conversation_id": row[1],
                "conversation_title": row[2] or "",
                "identity": row[3],
                "message_id": row[0],
                "role": row[4],
                "snippet": row[5],
                "created_at": row[6],
            })
        return results
    except Exception:
        return None  # FTS table may not exist — fall back to LIKE


async def _like_search(db, query: str, identity: str | None, limit: int):
    """Fallback LIKE-based search."""
    keyword = f"%{query}%"
    sql = (
        "SELECT m.id, m.conversation_id, c.title, m.identity, m.role, "
        "m.content, m.created_at "
        "FROM messages m "
        "JOIN conversations c ON m.conversation_id = c.id "
        "WHERE (m.content LIKE ? OR c.title LIKE ?) "
    )
    params: list = [keyword, keyword]
    if identity:
        sql += "AND m.identity = ? "
        params.append(identity)
    sql += "ORDER BY m.created_at_epoch DESC LIMIT ?"
    params.append(limit)

    rows = await db.execute_fetchall(sql, tuple(params))
    results = []
    needle = query.lower()
    for row in rows:
        mid, conv_id, title, ident, role, content, created_at = row
        snippet = ""
        if content:
            lower = content.lower()
            idx = lower.find(needle)
            if idx >= 0:
                start = max(0, idx - 50)
                end = min(len(content), idx + len(needle) + 50)
                snippet = ("..." if start > 0 else "") + content[start:end] + ("..." if end < len(content) else "")
            else:
                snippet = content[:100] + ("..." if len(content) > 100 else "")
        results.append({
            "conversation_id": conv_id,
            "conversation_title": title or "",
            "identity": ident,
            "message_id": mid,
            "role": role,
            "snippet": snippet,
            "created_at": created_at,
        })
    return results
