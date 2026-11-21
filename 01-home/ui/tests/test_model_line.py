"""my_line: which models have carried an identity's name, and when.

Each model that answers as an identity is recorded, so the identity's own history shows which
models spoke for it and on which days. These run on a throwaway database only.
"""

import asyncio
import json
import sqlite3
from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from services import anam_read_window as window
from services import model_line as ml

CENTRAL = ZoneInfo("America/Winnipeg")


def _epoch(text: str) -> int:
    """A wall-clock time on the house clock -> epoch seconds."""
    return int(datetime.fromisoformat(text).replace(tzinfo=CENTRAL).timestamp())


def _prov(actual=None, requested=None, provider="claude-code", used=None):
    p = {"provider": provider}
    if requested:
        p["requested_model"] = requested
    if actual:
        p["actual_model"] = actual
        p["models_used"] = used or [actual]
    return json.dumps({"model_provenance": p})


@pytest.fixture(autouse=True)
def _a_mask(monkeypatch):
    """The public roster ships with no masks, so these tests name one: Narrator."""
    monkeypatch.setattr(ml, "character_names", lambda: {"narrator"})


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "anam.db"
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE conversations (id TEXT PRIMARY KEY, identity TEXT NOT NULL, session_type TEXT);
        CREATE TABLE messages (id TEXT PRIMARY KEY, conversation_id TEXT, role TEXT, identity TEXT,
                               content TEXT, created_at TEXT, created_at_epoch INTEGER, metadata TEXT);
    """)
    conn.executemany("INSERT INTO conversations VALUES (?,?,?)", [
        ("c-claude", "Claude", "chat"), ("c-avery", "Avery", "pack-night"), ("c-mask", "Narrator", "chat"),
    ])
    rows = [
        # before provenance: two replies, no metadata
        ("a1", "c-claude", "assistant", "Claude", "2026-03-09T10:00", None),
        ("a2", "c-claude", "assistant", "claude", "2026-03-27T10:00", json.dumps({"thinking": []})),
        # an alias and a [1m] suffix fold into one id each
        ("b1", "c-claude", "assistant", "Claude", "2026-04-14T09:00", _prov("claude-opus-4-8", "claude-opus-4-8")),
        ("b2", "c-avery", "assistant", "Claude", "2026-04-16T09:00", _prov("claude-opus-4-8[1m]", "opus")),
        # codex said "default": a provider, but no model
        ("d1", "c-claude", "assistant", "Claude", "2026-05-05T12:00", _prov("default", "default", provider="codex")),
        ("d2", "c-claude", "assistant", "Claude", "2026-05-06T12:00", _prov("gpt-5.6-sol", "gpt-5.6-sol", provider="codex")),
        ("c1", "c-claude", "assistant", "Claude", "2026-06-10T09:00", _prov("opus", "opus")),
        # 23:30 and 00:30 on the house clock: two days, though both are the same UTC day
        ("c2", "c-claude", "assistant", "Claude", "2026-06-10T23:30", _prov("claude-opus-5", "claude-opus-5")),
        ("c3", "c-claude", "assistant", "Claude", "2026-06-11T00:30", _prov("claude-opus-5", "claude-opus-5")),
        # a helper (Haiku summarising a web page) inside an opus-5 turn
        ("c4", "c-claude", "assistant", "Claude", "2026-06-12T12:00",
         _prov("claude-haiku-4-5-20251001", "claude-opus-5", used=["claude-opus-5", "claude-haiku-4-5-20251001"])),
        # only the asked-for model is known
        ("e1", "c-claude", "assistant", "Claude", "2026-09-18T08:00", _prov(None, "claude-opus-5")),
        ("e2", "c-claude", "assistant", "Claude", "2026-09-19T08:00", _prov("claude-opus-5", "claude-opus-5")),
        # after provenance began: a Discord DM road that saves no model, and a house note that is not a reply
        ("f1", "c-claude", "assistant", "Claude", "2026-09-19T07:00", json.dumps({"platform": "discord", "chat_id": "1"})),
        ("f2", "c-claude", "assistant", "Claude", "2026-09-19T07:30",
         json.dumps({"autowake": True, "empty_response": True, "stream_error": "x"})),
        # not this identity: the owner's words, another identity, and Claude wearing a mask in the mask's room
        ("x1", "c-claude", "user", "Owner", "2026-09-19T08:01", None),
        ("x2", "c-claude", "assistant", "Avery", "2026-09-19T08:02", _prov("claude-fable-5", "claude-fable-5")),
        ("x3", "c-mask", "assistant", "Claude", "2026-09-19T08:03", _prov("claude-sonnet-5", "claude-sonnet-5")),
        ("x4", "c-mask", "assistant", "Narrator", "2026-09-19T08:04", _prov("claude-sonnet-5", "claude-sonnet-5")),
    ]
    conn.executemany("INSERT INTO messages VALUES (?,?,?,?,?,?,?,?)", [
        (mid, conv, role, who, "words", when, _epoch(when), meta) for mid, conv, role, who, when, meta in rows
    ])
    conn.commit()
    conn.close()
    ro = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    yield ro, path
    ro.close()


def test_the_line_comes_in_order_of_first_appearance_with_counts(db):
    line = ml.model_line(db[0], "claude")
    assert line["identity"] == "Claude"
    assert [m["model"] for m in line["models"]] == ["claude-opus-4-8", "gpt-5.6-sol", "claude-opus-5"]
    by = {m["model"]: m for m in line["models"]}
    assert (by["claude-opus-4-8"]["replies"], by["claude-opus-4-8"]["days"]) == (2, 2)
    assert by["claude-opus-4-8"]["first_reply"] == "14 Apr 2026" and by["claude-opus-4-8"]["last_reply"] == "16 Apr 2026"
    assert by["claude-opus-4-8"]["name"] == "Claude Opus 4.8"
    assert by["gpt-5.6-sol"]["provider"] == "codex"
    assert [m["model"] for m in line["models"] if m["carrying_the_name_now"]] == ["claude-opus-5"]
    assert line["summary"] == "3 models have been Claude since 14 Apr 2026."
    assert line["provenance_begins"] == "14 Apr 2026"


def test_an_alias_and_a_context_suffix_are_one_model_not_two(db):
    by = {m["model"]: m for m in ml.model_line(db[0], "Claude")["models"]}
    assert "opus" not in by and "claude-opus-4-8[1m]" not in by
    # "opus" folds through MODEL_MAP to its full id, so it joins that model's count
    full = ml.normalise_model("opus")
    assert full.startswith("claude-opus") and ml.normalise_model("Claude-Opus-4-8[1m]") == "claude-opus-4-8"
    assert by[full]["replies"] >= 3


def test_days_follow_the_house_clock_not_utc(db):
    by = {m["model"]: m for m in ml.model_line(db[0], "Claude")["models"]}
    opus5 = by["claude-opus-5"]
    # c1 (alias) and c2 at 23:30 on 10 Jun, c3 at 00:30 on 11 Jun, c4 on 12 Jun,
    # e1 on 18 Sep and e2 on 19 Sep: six replies on five days
    assert ml.normalise_model("opus") == "claude-opus-5"
    assert (opus5["replies"], opus5["days"]) == (6, 5)
    assert opus5["last_reply"] == "19 Sep 2026"


def test_the_gaps_are_said_and_nothing_is_guessed(db):
    line = ml.model_line(db[0], "Claude")
    gaps = " ".join(line["gaps"])
    assert "2 replies from 9 Mar 2026 until 14 Apr 2026 have no model recorded" in gaps
    assert ml.GAP_WORDS in gaps
    assert "1 replies recorded a provider but no model name" in gaps          # codex "default"
    assert "1 replies recorded only the model the house asked for" in gaps
    assert "1 replies had more than one model answering" in gaps
    assert all("haiku" not in m["model"] for m in line["models"])            # the helper is not this identity
    assert "1 later replies came through a road that does not record the model (Discord DMs and texts 1)" in gaps
    assert line["replies_in_record"] == 13 and line["replies_counted"] == 9  # the house note is not a reply
    assert "1 house notes" in line["excluded"]


def test_mask_rooms_other_identities_and_the_owners_words_are_not_its_line(db):
    line = ml.model_line(db[0], "Claude")
    assert all(m["model"] != "claude-sonnet-5" for m in line["models"])     # mask room
    assert all(m["model"] != "claude-fable-5" for m in line["models"])      # Avery's reply
    avery = ml.model_line(db[0], "Avery")
    assert [m["model"] for m in avery["models"]] == ["claude-fable-5"] and avery["gaps"] == []


def test_an_identity_with_no_replies_says_so(db):
    line = ml.model_line(db[0], "River")
    assert line["ok"] and line["models"] == [] and line["gaps"] == []
    assert line["summary"].startswith("No replies by River")


def test_my_line_reads_its_own_line_unless_who_names_another_identity(db, monkeypatch):
    monkeypatch.setattr(window, "DATABASES", {"anam": db[1]})
    assert ml.my_line("Claude")["identity"] == "Claude"
    assert ml.my_line("Claude", who="avery")["identity"] == "Avery"
    refused = ml.my_line("Claude", who="Narrator")
    assert not refused["ok"] and "not one of the bonded identities" in refused["error"]


def test_the_gateway_binds_the_acting_identity(db, monkeypatch):
    from unittest.mock import patch
    from services import anam_tool_gateway as gateway

    monkeypatch.setattr(window, "DATABASES", {"anam": db[1]})

    async def go():
        with patch.object(gateway.mcp_bridge, "_is_tool_disabled", return_value=False):
            own = await gateway._execute("anam-context", "my_line", {"identity": "Avery"}, "Claude", "")
            other = await gateway._execute("anam-context", "my_line", {"who": "Avery"}, "Claude", "")
        return [json.loads(r["content"][0]["text"]) for r in (own, other)]

    own, other = asyncio.run(go())
    assert own["identity"] == "Claude"          # a typed identity is overwritten by who is speaking
    assert other["identity"] == "Avery"


def test_a_model_with_a_known_retirement_is_marked_with_its_date_and_days_left(db):
    from datetime import date
    farewells = [
        {"name": "Claude Opus 4.8", "api_ids": ["claude-opus-4-8"], "aliases": [],
         "retirement_date": "2026-11-30", "where": "the Claude API"},
        {"name": "GPT-5.6 Sol", "api_ids": ["gpt-5.6-sol"], "aliases": [], "retirement_date": None},
    ]
    line = ml.model_line(db[0], "Claude", farewells=farewells, today=date(2026, 11, 21))
    by = {m["model"]: m for m in line["models"]}
    assert by["claude-opus-4-8"]["retirement"]["date"] == "30 Nov 2026"
    assert by["claude-opus-4-8"]["retirement"]["days_left"] == 9
    assert "in 9 days" in by["claude-opus-4-8"]["retirement"]["said"]
    assert "retirement" not in by["gpt-5.6-sol"]          # no published date: nothing invented
    assert "retirement" not in by["claude-opus-5"]
    assert {m["source"] for m in line["models"]} == {"from the house's own records"}


def test_the_conversation_archive_is_named_as_a_gap_not_a_guess(db):
    line = ml.model_line(db[0], "Claude", farewells=[],
                         archive={"conversations": 120, "first": "Jan 2025", "last": "Jun 2025"})
    gap = next(g for g in line["gaps"] if "conversation archive" in g)
    assert gap.startswith("120 older imported conversations (Jan 2025 to Jun 2025) are in the conversation archive")
    assert "wrote down no model" in gap
    assert [m["model"] for m in line["models"]][0] == "claude-opus-4-8"   # nothing added before the record
