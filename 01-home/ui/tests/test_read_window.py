"""The read window: wake log, one whole message, and read-only SQL (anam-context tools).

These give companions a safe way to read the app's own records instead of
writing ad hoc Python against anam.db in a shell. The SQL door only reads and
never shows the tables that hold keys and logins.
"""

import asyncio
import json
import sqlite3
import time
from contextlib import closing

import pytest

from services import anam_read_window as window


@pytest.fixture
def house(tmp_path, monkeypatch):
    path = tmp_path / "anam.db"
    now = int(time.time())
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE messages (id TEXT PRIMARY KEY, conversation_id TEXT, role TEXT, identity TEXT,
                                   content TEXT, created_at TEXT, created_at_epoch INTEGER, metadata TEXT);
            CREATE TABLE conversations (id TEXT PRIMARY KEY, identity TEXT, title TEXT, session_type TEXT);
            CREATE TABLE autowake_schedule (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE autowake_log (id INTEGER PRIMARY KEY, schedule_id INTEGER, identity TEXT, session_type TEXT,
                                       status TEXT, started_at_epoch INTEGER, completed_at_epoch INTEGER, conversation_id TEXT);
            CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE sessions (token_hash TEXT, discord_id TEXT);
            CREATE TABLE push_subscriptions (id INTEGER PRIMARY KEY, subscription_json TEXT);
            CREATE VIRTUAL TABLE messages_fts USING fts5(content, content='messages', content_rowid='rowid');
        """)
        db.executemany("INSERT INTO conversations VALUES (?,?,?,?)", [("c-sage", "Sage", "Weekly notes", "chat"),
                                                                      ("c-juniper", "Juniper", "Weekly notes", "chat")])
        db.executemany("INSERT INTO autowake_schedule VALUES (?,?)", [(1, "Morning check-in: Sage"), (2, "Juniper reading hour")])
        long_words = "Started with the task list. " + "ö" * 9000
        db.executemany("INSERT INTO messages VALUES (?,?,?,?,?,?,?,?)", [
            ("m-wake", "c-sage", "assistant", "Sage", long_words, "t", now - 3000, None),
            ("m-her", "c-sage", "user", "Owner", "the parcel arrived 📦", "t", now - 9000, None),
            ("m-juniper", "c-juniper", "assistant", "Juniper", "a quick note", "t", now - 600, None),
        ])
        db.execute("INSERT INTO messages_fts(rowid, content) SELECT rowid, content FROM messages")
        db.executemany("INSERT INTO autowake_log VALUES (?,?,?,?,?,?,?,?)", [
            (1, 1, "Sage", "custom", "completed", now - 3600, now - 2900, "c-sage"),
            (2, 2, "Juniper", "free_time", "failed", now - 700, now - 500, "c-juniper"),
            (3, 2, "Juniper", "free_time", "completed", now - 9 * 86400, now - 9 * 86400 + 60, "c-juniper"),  # too old
        ])
        db.execute("INSERT INTO settings VALUES ('llm_provider_config', '{\"api_key\": \"sk-DO-NOT-LEAK\"}')")
        db.execute("INSERT INTO sessions VALUES ('hash-DO-NOT-LEAK', '1')")
        db.execute("INSERT INTO push_subscriptions VALUES (1, 'DO-NOT-LEAK')")
        db.commit()
    monkeypatch.setattr(window, "DATABASES", {"anam": path})
    return path


def _everything(path):
    with closing(sqlite3.connect(path)) as db:
        return {table: db.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
                for table in ("messages", "autowake_log", "settings", "sessions", "push_subscriptions")}


def test_the_wake_log_answers_the_morning_question_in_one_call(house):
    result = window.recent_wakes(hours=24)
    assert result["count"] == 2 and result["by_status"] == {"completed": 1, "failed": 1}
    sage, juniper = result["wakes"]                     # oldest first
    assert (sage["who"], sage["wake"], sage["status"], sage["message_id"]) == \
        ("Sage", "Morning check-in: Sage", "completed", "m-wake")
    assert sage["began"].startswith("Started with the task list.") and len(sage["began"]) <= 281
    assert sage["wrote_chars"] > 9000 and sage["minutes"] == 11.7
    assert (juniper["who"], juniper["status"]) == ("Juniper", "failed")
    assert [w["who"] for w in window.recent_wakes(hours=24, who="juniper")["wakes"]] == ["Juniper"]
    assert window.recent_wakes(hours=24 * 14)["count"] == 3


def test_one_message_comes_back_whole(house):
    message = window.read_message("m-wake")
    assert message["ok"] and message["chars"] > 9000 and message["content"].endswith("ö" * 50)
    assert (message["speaker"], message["room"], message["conversation_id"]) == ("Sage", "Sage", "c-sage")
    assert not window.read_message("nope")["ok"]


def test_sql_reads_and_says_the_columns_when_a_name_is_wrong(house):
    rows = window.run_sql("SELECT identity, content FROM messages WHERE role='user' AND content LIKE '%parcel%'")
    assert rows["columns"] == ["identity", "content"]
    assert rows["rows"] == [["Owner", "the parcel arrived 📦"]]   # emoji and all
    found = window.run_sql("SELECT m.id FROM messages_fts JOIN messages m ON m.rowid = messages_fts.rowid "
                           "WHERE messages_fts MATCH 'task'")
    assert found["rows"] == [["m-wake"]]

    cut = window.run_sql("SELECT content FROM messages WHERE id='m-wake'", cell_chars=40)
    assert "more characters; raise cell_chars" in cut["rows"][0][0] and len(cut["rows"][0][0]) < 120
    whole = window.run_sql("SELECT content FROM messages WHERE id='m-wake'", cell_chars=50_000)
    assert len(whole["rows"][0][0]) > 9000
    assert "more" in window.run_sql("SELECT id FROM messages ORDER BY id", max_rows=2)

    wrong = window.run_sql("SELECT identity, schedule_name FROM autowake_log")
    assert not wrong["ok"] and "schedule_id" in wrong["columns"]["autowake_log"]
    assert "autowake_log" in window.run_sql("SELECT * FROM wakes")["tables"]
    assert not window.run_sql("SELECT 1", database="elsewhere")["ok"]

    tables = window.describe_tables()
    assert "messages" in tables["tables"] and "messages_fts" in tables["tables"]
    assert not any(name in tables["tables"] for name in ("settings", "sessions", "push_subscriptions", "messages_fts_data"))
    assert window.describe_tables(table="AUTOWAKE_LOG")["rows"] == 3


@pytest.mark.parametrize("query", [
    "SELECT * FROM settings",
    "SELECT count(*) FROM settings",
    "SELECT m.id, (SELECT value FROM settings LIMIT 1) FROM messages m",
    "SELECT * FROM sessions",
    "SELECT subscription_json FROM push_subscriptions",
    "PRAGMA table_info(settings)",
    "DELETE FROM messages",
    "UPDATE messages SET content = 'x'",
    "INSERT INTO autowake_log (identity) VALUES ('x')",
    "DROP TABLE messages",
    "CREATE TABLE x (y)",
    "ATTACH DATABASE 'other.db' AS other",
    "PRAGMA journal_mode = DELETE",
    "PRAGMA query_only = OFF",
    "SELECT 1; DELETE FROM messages",
    "SELECT load_extension('x')",
    "VACUUM",
])
def test_the_window_only_reads_and_never_shows_keys_or_logins(house, query):
    before = _everything(house)
    result = window.run_sql(query, cell_chars=50_000, max_rows=500)
    assert not result["ok"], query
    assert "DO-NOT-LEAK" not in json.dumps(result)
    assert _everything(house) == before


def test_a_runaway_query_is_stopped(house, monkeypatch):
    monkeypatch.setattr(window, "_QUERY_SECONDS", 0.3)
    started = time.monotonic()
    result = window.run_sql("WITH r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT count(*) FROM r, r AS b")
    assert not result["ok"] and "was stopped" in result["error"]
    assert time.monotonic() - started < 5


def test_companions_can_reach_all_four_through_the_gateway(house):
    from unittest.mock import patch
    from services import anam_tool_gateway as gateway

    async def go():
        with patch.object(gateway.mcp_bridge, "_is_tool_disabled", return_value=False):
            wakes = await gateway._execute("anam-context", "anam_wakes", {"hours": 24}, "Sage", "")
            whole = await gateway._execute("anam-context", "anam_read_message", {"message_id": "m-her"}, "Sage", "")
            rows = await gateway._execute("anam-context", "anam_sql", {"query": "SELECT count(*) FROM messages"}, "Sage", "")
            tables = await gateway._execute("anam-context", "anam_tables", {"table": "messages"}, "Sage", "")
        return [json.loads(r["content"][0]["text"]) for r in (wakes, whole, rows, tables)]

    wakes, whole, rows, tables = asyncio.run(go())
    assert wakes["count"] == 2 and whole["content"].endswith("📦") and rows["rows"] == [[3]]
    assert [c["name"] for c in tables["columns"]][:3] == ["id", "conversation_id", "role"]
