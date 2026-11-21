"""tools/compact_tool_metadata.py: old raw tool results become previews, and nothing else moves.

Pictures saved as base64 inside messages.metadata -> tools[].content can make
anam.db very large. These tests run on a throwaway database.
"""

import json
import sqlite3
from contextlib import closing

import pytest

from tools import compact_tool_metadata as ctm

PICTURE = [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "A" * 300_000}}]


def _meta(**extra):
    return json.dumps({
        "thinking": ["a private thought, kept"],
        "images": [{"url": "/api/images/file/kept.png"}],
        "tools": [
            {"tool_name": "Read", "tool_id": "t1", "status": "completed",
             "input": {"file_path": "C:/pictures/sketch.png"}, "content": PICTURE},
            {"tool_name": "Bash", "tool_id": "t2", "status": "completed", "content": "short words"},
        ],
        **extra,
    }, ensure_ascii=False)


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "anam.db"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE messages (id TEXT PRIMARY KEY, content TEXT, metadata TEXT)")
        db.executemany("INSERT INTO messages VALUES (?, ?, ?)", [
            ("heavy", "the message text, untouched ✨", _meta()),
            ("plain", "no tools here", json.dumps({"thinking": ["x"]})),
            ("small", "already fine", json.dumps({"tools": [{"tool_name": "Bash", "content": "ok"}]})),
            ("null", "no metadata", None),
        ])
        db.commit()
    return path


def _rows(path):
    with closing(sqlite3.connect(path)) as db:
        return dict((r[0], (r[1], r[2])) for r in db.execute("SELECT id, content, metadata FROM messages"))


def test_report_changes_nothing(db_path, capsys):
    before = _rows(db_path)
    assert ctm.main(["--db", str(db_path)]) == 0
    assert _rows(db_path) == before
    out = capsys.readouterr().out
    assert "1 messages hold raw tool results" in out
    assert "nothing was changed" in out


def test_write_refuses_without_an_archive(db_path):
    with pytest.raises(SystemExit):
        ctm.main(["--db", str(db_path), "--write"])
    assert len(_rows(db_path)["heavy"][1]) > 300_000


def test_write_archives_first_then_shrinks_only_tool_content(db_path, tmp_path):
    before = _rows(db_path)
    archive = tmp_path / "vault"
    assert ctm.main(["--db", str(db_path), "--write", "--archive", str(archive)]) == 0

    # the old bytes are kept, whole, in the archive copy
    assert _rows(archive / ctm.ARCHIVE_NAME) == before

    after = _rows(db_path)
    for untouched in ("plain", "small", "null"):
        assert after[untouched] == before[untouched]
    words, raw = after["heavy"]
    assert words == "the message text, untouched ✨"
    meta = json.loads(raw)
    old = json.loads(before["heavy"][1])
    assert meta["thinking"] == old["thinking"] and meta["images"] == old["images"]
    read, bash = meta["tools"]
    assert read["input"] == {"file_path": "C:/pictures/sketch.png"}
    assert "image seen: image/png" in read["content"] and "AAAA" not in read["content"]
    assert bash == old["tools"][1]
    assert len(raw) < 1000

    # running it again finds nothing left to do, and will not overwrite the archive
    assert list(ctm.scan(sqlite3.connect(db_path))) == []
    with pytest.raises(SystemExit):
        ctm.main(["--db", str(db_path), "--write", "--archive", str(archive)])


def test_unreadable_metadata_is_left_alone():
    assert ctm.compact_metadata("{not json") is None
    assert ctm.compact_metadata(json.dumps(["a", "list"])) is None
    assert ctm.compact_metadata(json.dumps({"tools": "not a list"})) is None


def test_vacuum_gives_the_space_back_and_keeps_search_lined_up(db_path, tmp_path, capsys):
    # The real messages table has a text key and a search index keyed on its row
    # numbers, so the vacuum step has to prove those numbers did not move.
    with closing(sqlite3.connect(db_path)) as db:
        db.execute("CREATE VIRTUAL TABLE messages_fts USING fts5(content, content='messages', content_rowid='rowid')")
        db.execute("INSERT INTO messages_fts(rowid, content) SELECT rowid, content FROM messages")
        db.execute("DELETE FROM messages_fts WHERE rowid = (SELECT rowid FROM messages WHERE id='plain')")
        db.execute("DELETE FROM messages WHERE id='plain'")  # leaves a gap in the row numbers
        db.commit()
        numbers = dict(db.execute("SELECT id, rowid FROM messages"))
    assert ctm.main(["--db", str(db_path), "--write", "--archive", str(tmp_path / "vault")]) == 0
    big = db_path.stat().st_size
    assert ctm.main(["--db", str(db_path), "--vacuum"]) == 0
    assert db_path.stat().st_size < big / 10
    out = capsys.readouterr().out
    assert "Integrity check: ok" in out and "Row numbers unchanged" in out
    with closing(sqlite3.connect(db_path)) as db:
        assert dict(db.execute("SELECT id, rowid FROM messages")) == numbers
        found = db.execute(
            "SELECT m.id FROM messages_fts JOIN messages m ON m.rowid = messages_fts.rowid "
            "WHERE messages_fts MATCH 'untouched'"
        ).fetchall()
        assert found == [("heavy",)]
