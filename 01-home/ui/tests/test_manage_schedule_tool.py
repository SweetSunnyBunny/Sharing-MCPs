"""manage_schedule on the direct-API road (services/claude_api._execute_local_tool).

Other branches of _execute_local_tool import get_db and release_db locally, which makes
those names local to the whole function. The manage_schedule branch needs its own import,
or every call raises UnboundLocalError before it reaches the database.
"""
import asyncio

import db.database as database
from services import claude_api


class _FakeDb:
    pass


def test_manage_schedule_reaches_the_database_and_releases_it(monkeypatch):
    seen = {"got": 0, "released": 0}

    async def fake_get_db():
        seen["got"] += 1
        return _FakeDb()

    async def fake_release_db(db):
        seen["released"] += 1

    monkeypatch.setattr(database, "get_db", fake_get_db)
    monkeypatch.setattr(database, "release_db", fake_release_db)
    out = asyncio.run(claude_api._execute_local_tool("manage_schedule", {"action": "not_a_real_action"},
                                                     identity="avery"))
    assert "unknown action" in out
    assert seen == {"got": 1, "released": 1}


def test_manage_schedule_still_asks_for_an_action():
    out = asyncio.run(claude_api._execute_local_tool("manage_schedule", {}, identity="avery"))
    assert out == "Error: action is required"
