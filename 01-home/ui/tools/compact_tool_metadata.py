"""Report on (and, only when told, shrink) raw tool results saved inside old messages.

Older versions stored any tool result that came back as a list of blocks in full
inside messages.metadata -> tools[].content. Pictures come back that way, so each
image a companion viewed was kept in anam.db as base64, which can be most of the
file. Current versions store a short preview instead (services/chat_flow.py,
tool_result_preview); this helper applies the same function to older rows.
Run it by hand; nothing schedules it. The preview rule itself lives in chat_flow.
#
Only tools[].content inside message metadata changes. Message text, thinking,
image and document lists, receipts and all other metadata keys are left exactly
as they were. The pictures themselves are files on disk; the base64 was a copy.

Usage (from the app folder):
  python tools/compact_tool_metadata.py                 report only, opens the DB read-only
  python tools/compact_tool_metadata.py --write --archive "<folder>"
      1. backs up the whole database into <folder> with SQLite's online backup
         and checks the copy, so nothing is lost
      2. rewrites the affected rows, fifty at a time
  python tools/compact_tool_metadata.py --vacuum        return the freed space to the disk

--write is safe while the server runs (many short transactions). --vacuum
rebuilds the file under one write lock for a few seconds, while the server's
writers wait (they allow 30 s). It needs free disk space about the size of the
database, and afterwards checks that no row numbers moved and that keyword
search still matches. This rewrites stored conversation records, so only pass
--write when the owner has agreed to it.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from services.chat_flow import tool_result_preview  # noqa: E402

ARCHIVE_NAME = "anam-before-tool-compaction.db"
_BATCH = 50


def compact_metadata(raw: str) -> str | None:
    """The metadata JSON with tool results previewed, or None if nothing changes."""
    try:
        meta = json.loads(raw)
    except (TypeError, ValueError):
        return None
    tools = meta.get("tools") if isinstance(meta, dict) else None
    if not isinstance(tools, list):
        return None
    changed = False
    for tool in tools:
        if not isinstance(tool, dict) or "content" not in tool:
            continue
        preview = tool_result_preview(tool["content"])
        if preview != tool["content"]:
            tool["content"] = preview
            changed = True
    return json.dumps(meta, ensure_ascii=False) if changed else None


def scan(db: sqlite3.Connection):
    """Yield (message_id, old_metadata, new_metadata) for every row that would shrink."""
    rows = db.execute(
        "SELECT id, metadata FROM messages WHERE metadata LIKE '%\"tools\"%'"
    )
    for message_id, raw in rows:
        new = compact_metadata(raw)
        if new is not None and len(new) < len(raw):
            yield message_id, raw, new


def archive_database(source: Path, folder: Path) -> Path:
    """A checked full copy of the database, made before anything is rewritten."""
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / ARCHIVE_NAME
    if dest.exists():
        raise SystemExit(f"{dest} already exists; move it or choose another folder.")
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src:
        with closing(sqlite3.connect(str(dest))) as dst:
            src.backup(dst)
            if dst.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise SystemExit("The archive copy failed its integrity check; nothing was changed.")
            kept = dst.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        live = src.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    if kept < live - 50:  # a few may land while the copy runs; a big gap is a bad copy
        raise SystemExit(f"Archive holds {kept} messages but the live file has {live}; nothing was changed.")
    return dest


# Tables whose ROW NUMBERS something depends on. messages has a text primary
# key, so SQLite is allowed to renumber its rows during VACUUM, and three things
# lean on those numbers: the keyword-search index (messages_fts is keyed on
# messages.rowid), the old-chat window reader (services/anam_context_queries.py)
# and World Feed read markers (story_feed_dm_participants.last_read_message_rowid).
# SQLite usually keeps these numbers through VACUUM, but that is not
# guaranteed, so vacuum() checks.
_ROWID_TABLES = ("messages", "message_embeddings", "story_feed_dm_messages")


def _row_numbers(db: sqlite3.Connection) -> dict[str, list[int]]:
    have = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return {
        table: [row[0] for row in db.execute(f"SELECT rowid FROM [{table}] ORDER BY rowid")]
        for table in _ROWID_TABLES if table in have
    }


def vacuum(path: Path) -> int:
    """Rebuild the file so freed space returns to the disk, then prove nothing moved."""
    before_size = path.stat().st_size
    with closing(sqlite3.connect(str(path), timeout=30)) as db:
        before = _row_numbers(db)
        db.execute("VACUUM")
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        moved = [table for table, numbers in _row_numbers(db).items() if numbers != before[table]]
        has_fts = db.execute("SELECT 1 FROM sqlite_master WHERE name='messages_fts'").fetchone()
        search_ok = True
        if has_fts:
            try:
                db.execute("INSERT INTO messages_fts(messages_fts, rank) VALUES('integrity-check', 1)")
            except sqlite3.DatabaseError:
                search_ok = False
            if moved or not search_ok:
                with db:  # the index is rebuilt from the messages themselves
                    db.execute("INSERT INTO messages_fts(messages_fts) VALUES('rebuild')")
        healthy = db.execute("PRAGMA quick_check").fetchall() == [("ok",)]
    print(f"Vacuumed: {before_size / 1e6:.1f} MB -> {path.stat().st_size / 1e6:.1f} MB")
    print("Integrity check: " + ("ok" if healthy else "FAILED - restore from the archive copy"))
    if moved:
        print(f"ROW NUMBERS CHANGED in: {', '.join(moved)}. The search index was rebuilt. "
              "World Feed read markers (last_read_message_rowid) may now point at the wrong message.")
    else:
        print("Row numbers unchanged; keyword search index " + ("checked ok." if search_ok else "was rebuilt."))
    return 0 if healthy else 1


def main(argv: list[str] | None = None) -> int:
    from config import DB_PATH

    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--db", type=Path, default=Path(DB_PATH))
    parser.add_argument("--write", action="store_true", help="rewrite the rows (needs --archive)")
    parser.add_argument("--archive", type=Path, help="folder for the full copy made before --write")
    parser.add_argument("--vacuum", action="store_true", help="return freed space to the disk (stop Anam first)")
    args = parser.parse_args(argv)

    if args.write and not args.archive:
        parser.error("--write needs --archive <folder>: the old bytes are kept, not thrown away")

    if args.vacuum and not args.write:
        return vacuum(args.db)

    if not args.write:
        with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            count = saved = 0
            for _id, old, new in scan(db):
                count += 1
                saved += len(old.encode("utf-8")) - len(new.encode("utf-8"))
        print(f"{count} messages hold raw tool results; previewing them would free about {saved / 1e6:.1f} MB.")
        print(f"The file is {args.db.stat().st_size / 1e6:.1f} MB now. Report only: nothing was changed.")
        return 0

    dest = archive_database(args.db, args.archive)
    print(f"Archive copy made and checked: {dest}")
    rewritten = saved = 0
    with closing(sqlite3.connect(str(args.db), timeout=30)) as db:
        ids = [row[0] for row in db.execute("SELECT id FROM messages WHERE metadata LIKE '%\"tools\"%'")]
        # Small batches, each its own short transaction: the running server's
        # writers never wait long, and memory stays bounded (single rows reach
        # 8 MB). A row someone changed between our read and our write is left
        # alone by the "AND metadata = ?" guard.
        for start in range(0, len(ids), _BATCH):
            batch = ids[start:start + _BATCH]
            marks = ",".join("?" * len(batch))
            changes = []
            for message_id, old in db.execute(f"SELECT id, metadata FROM messages WHERE id IN ({marks})", batch):
                new = compact_metadata(old)
                if new is not None and len(new) < len(old):
                    changes.append((new, message_id, old))
            if not changes:
                continue
            with db:
                done = db.executemany(
                    "UPDATE messages SET metadata = ? WHERE id = ? AND metadata = ?", changes
                ).rowcount
            rewritten += done
            if done == len(changes):
                saved += sum(len(old.encode("utf-8")) - len(new.encode("utf-8")) for new, _id, old in changes)
    print(f"Rewrote {rewritten} messages" + (f", about {saved / 1e6:.1f} MB of raw tool results." if saved else "."))
    print("The file itself shrinks after:  python tools/compact_tool_metadata.py --vacuum  (with Anam stopped)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
