"""Folders for the owner's conversations, kept on the server so they follow the owner to any device.

ANAM GUIDE: CONVERSATION FOLDERS
What: The folder list (settings key ``sidebar_folders``) and each conversation's
      membership (``metadata.folder`` = folder id). A folder groups chats
      that belong together, such as everything about one project. A chat
      opened inside a folder gets session_type ``folder`` so it never becomes
      the daily chat, and the weekly archive pass never puts a filed chat away.
Called by: api/messages.py (folder routes, move-to-folder, pin),
           services/chat_session_ops.create_conversation (new chat in a folder),
           static/js/sidebar.js through those routes.
Edit here when: folders gain a field (icon, order), or membership rules change.
History: replaces the browser-only "Projects" (localStorage names + a custom
         session_type the server never honored, so a project could never hold
         a chat). The sidebar migrates any leftover project names into real
         folders on first load.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import datetime, timezone

import aiosqlite

from services.session_manager import new_typed_conversation
from services.time_utils import utc_now_iso_epoch

log = logging.getLogger(__name__)

FOLDERS_SETTING_KEY = "sidebar_folders"
FOLDER_SESSION_TYPE = "folder"
MAX_FOLDERS = 40
MAX_NAME_LEN = 60

_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
DEFAULT_COLOR = "#F2B8C6"


def _clean_name(name: str | None) -> str:
    text = " ".join((name or "").split())
    if not text:
        raise ValueError("A folder needs a name.")
    return text[:MAX_NAME_LEN]


def _clean_color(color: str | None) -> str:
    color = (color or "").strip()
    return color if _HEX_COLOR.match(color) else DEFAULT_COLOR


async def list_folders(db: aiosqlite.Connection) -> list[dict]:
    rows = await db.execute_fetchall(
        "SELECT value FROM settings WHERE key = ?", (FOLDERS_SETTING_KEY,)
    )
    if not rows or not rows[0][0]:
        return []
    try:
        data = json.loads(rows[0][0])
    except (TypeError, ValueError):
        log.warning("sidebar_folders setting is not JSON; treating as empty")
        return []
    if not isinstance(data, list):
        return []
    folders = []
    for item in data:
        if not isinstance(item, dict) or not item.get("id") or not item.get("name"):
            continue
        folders.append({
            "id": str(item["id"]),
            "name": str(item["name"]),
            "color": _clean_color(item.get("color")),
            "created_at": item.get("created_at"),
        })
    return folders


async def _save_folders(db: aiosqlite.Connection, folders: list[dict]) -> None:
    now = datetime.now(timezone.utc).isoformat()
    value = json.dumps(folders)
    await db.execute(
        "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = ?, updated_at = ?",
        (FOLDERS_SETTING_KEY, value, now, value, now),
    )
    await db.commit()


async def get_folder(db: aiosqlite.Connection, folder_id: str) -> dict | None:
    for folder in await list_folders(db):
        if folder["id"] == folder_id:
            return folder
    return None


async def create_folder(
    db: aiosqlite.Connection, name: str, color: str | None = None
) -> dict:
    folders = await list_folders(db)
    if len(folders) >= MAX_FOLDERS:
        raise ValueError(f"That's {MAX_FOLDERS} folders already; tidy one first.")
    folder = {
        "id": uuid.uuid4().hex[:12],
        "name": _clean_name(name),
        "color": _clean_color(color),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    folders.append(folder)
    await _save_folders(db, folders)
    return folder


async def update_folder(
    db: aiosqlite.Connection,
    folder_id: str,
    name: str | None = None,
    color: str | None = None,
) -> dict | None:
    folders = await list_folders(db)
    for folder in folders:
        if folder["id"] == folder_id:
            if name is not None:
                folder["name"] = _clean_name(name)
            if color is not None:
                folder["color"] = _clean_color(color)
            await _save_folders(db, folders)
            return folder
    return None


async def delete_folder(db: aiosqlite.Connection, folder_id: str) -> bool:
    """Remove a folder. Its conversations stay, filed back under their companion.

    Membership is cleared on every conversation that pointed at the folder,
    so a vanished folder can't keep quietly protecting chats from the
    archive pass or leave dangling ids in metadata.
    """
    folders = await list_folders(db)
    remaining = [f for f in folders if f["id"] != folder_id]
    if len(remaining) == len(folders):
        return False
    rows = await db.execute_fetchall(
        "SELECT id, metadata FROM conversations WHERE metadata LIKE ?",
        (f'%"folder": "{folder_id}"%',),
    )
    now_iso, now_epoch = utc_now_iso_epoch()
    for conv_id, meta_json in rows:
        try:
            meta = json.loads(meta_json) if meta_json else {}
        except (TypeError, ValueError):
            continue
        if isinstance(meta, dict) and meta.get("folder") == folder_id:
            meta.pop("folder", None)
            await db.execute(
                "UPDATE conversations SET metadata = ?, updated_at = ?, updated_at_epoch = ? "
                "WHERE id = ?",
                (json.dumps(meta), now_iso, now_epoch, conv_id),
            )
    await _save_folders(db, remaining)
    return True


async def set_conversation_folder(
    db: aiosqlite.Connection, conversation_id: str, folder_id: str | None
) -> dict | None:
    """File a conversation into a folder (or take it out with ``None``).

    Returns the conversation's new metadata, or None when the conversation
    or the folder doesn't exist.
    """
    if folder_id is not None and await get_folder(db, folder_id) is None:
        return None
    rows = await db.execute_fetchall(
        "SELECT metadata FROM conversations WHERE id = ?", (conversation_id,)
    )
    if not rows:
        return None
    try:
        meta = json.loads(rows[0][0]) if rows[0][0] else {}
    except (TypeError, ValueError):
        meta = {}
    if not isinstance(meta, dict):
        meta = {}
    if folder_id is None:
        meta.pop("folder", None)
    else:
        meta["folder"] = folder_id
    await db.execute(
        "UPDATE conversations SET metadata = ? WHERE id = ?",
        (json.dumps(meta), conversation_id),
    )
    await db.commit()
    return meta


async def new_folder_conversation(
    db: aiosqlite.Connection, identity: str, folder_id: str
) -> str | None:
    """Open a fresh chat inside a folder. None when the folder doesn't exist."""
    folder = await get_folder(db, folder_id)
    if folder is None:
        return None
    title = f"{folder['name']} — {datetime.now().strftime('%b %d')}"
    cid = await new_typed_conversation(db, identity, FOLDER_SESSION_TYPE, title=title)
    await set_conversation_folder(db, cid, folder_id)
    return cid


def folder_id_from_metadata(metadata_json) -> str | None:
    """The folder id in a conversation's metadata column, or None."""
    if not metadata_json:
        return None
    try:
        meta = json.loads(metadata_json)
    except (TypeError, ValueError):
        return None
    if not isinstance(meta, dict):
        return None
    folder = meta.get("folder")
    return str(folder) if folder else None
