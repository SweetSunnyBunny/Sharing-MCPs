"""Readers must name who actually wrote a row.

Shared-room rows from other companions, friends and guests are saved with role='user', and any reader that looked
only at the role printed them as the owner's. The echo tells a companion these are real words from its history, so a
wrong name could become a stored memory of the owner saying something they never said. Everything here runs on
throwaway in-memory databases.
"""
import json
import sqlite3
import unittest
import unittest.mock

import aiosqlite
import numpy as np

from services import room_crossfeed
from services.cli_text_utils import _format_history
from services.embedding_service import _build_corpus_dict, _format_results, _pack_vector
from services.memory_nudges import _echo_who
from services.room_crossfeed import speaker_filter_sql
from services.session_lifecycle import get_last_message_preview, get_previous_conversation_memory

FRIEND = json.dumps({"sender_kind": "friend", "sender_name": "Friend"})
SAGE = json.dumps({"sender_kind": "brother", "sender_name": "Sage"})
CLAUDE_BOT = json.dumps({"sender_kind": "brother", "sender_name": "examplebot"})
AUTOWAKE = json.dumps({"autowake": True})

# A bot account whose display name differs from the companion it speaks for.
_ALIASES = unittest.mock.patch.dict(room_crossfeed._BOT_NAME_ALIASES, {"examplebot": "Claude"}, clear=True)


def setUpModule():
    _ALIASES.start()


def tearDownModule():
    _ALIASES.stop()


ROWS = [
    ("own1", "user", None, "the parcel came today", None),
    ("own2", "user", None, "this row carries metadata", json.dumps({"sender_kind": "owner"})),
    ("friend", "user", None, "Hello Juniper, is this the right room?", FRIEND),
    ("sage_note", "user", None, "left you the map notes", SAGE),
    ("claude_note", "user", None, "checked your numbers", CLAUDE_BOT),
    ("wake", "user", None, "[Autowake: morning check]", AUTOWAKE),
    ("timer", "user", "system", "[Timer: reminder]", json.dumps({"timer": True, "timer_id": 2})),
    ("failsafe", "user", "system", "[Failsafe: gentle]", json.dumps({"failsafe": True, "failsafe_level": "gentle"})),
    ("pulse", "user", "system", "[Pulse: x]", json.dumps({"pulse": True, "pulse_name": "x"})),
    ("juniper", "assistant", "Juniper", "yes, come in", None),
    ("sage_reply", "assistant", "Sage", "noted", None),
]


def _plain_db():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE messages (id TEXT, role TEXT, identity TEXT, content TEXT, metadata TEXT)")
    db.executemany("INSERT INTO messages VALUES (?,?,?,?,?)", ROWS)
    return db


class SpeakerFilterTests(unittest.TestCase):
    def _ids(self, speaker):
        clause, params = speaker_filter_sql(speaker)
        rows = _plain_db().execute(f"SELECT id FROM messages m WHERE {clause} ORDER BY id", params).fetchall()
        return [r[0] for r in rows]

    def test_the_owners_words_are_only_the_owners(self):
        self.assertEqual(self._ids("owner"), ["own1", "own2"])
        self.assertEqual(self._ids("user"), ["own1", "own2"])

    def test_a_companion_includes_what_it_said_in_a_user_row(self):
        self.assertEqual(self._ids("Sage"), ["sage_note", "sage_reply"])

    def test_a_bot_name_finds_the_person(self):
        self.assertEqual(self._ids("claude"), ["claude_note"])

    def test_a_friend_can_be_asked_for(self):
        self.assertEqual(self._ids("friend"), ["friend"])

    def test_empty_metadata_cell_does_not_break_the_query(self):
        db = _plain_db()
        db.execute("INSERT INTO messages VALUES ('blank', 'user', NULL, 'x', '')")
        clause, params = speaker_filter_sql("owner")
        ids = [r[0] for r in db.execute(f"SELECT id FROM messages m WHERE {clause}", params)]
        self.assertIn("blank", ids)


class EchoLabelTests(unittest.TestCase):
    def test_a_friends_words_reach_juniper_as_the_friends(self):
        self.assertEqual(_echo_who({"role": "user", "speaker": "Friend"}, "Juniper"), "Friend said")

    def test_the_owners_stay_the_owners(self):
        self.assertEqual(_echo_who({"role": "user", "speaker": "Owner"}, "Juniper"), "Owner said")
        self.assertEqual(_echo_who({"role": "user"}, "Juniper"), "Owner said")

    def test_a_companions_reply_in_my_thread_is_not_you(self):
        self.assertEqual(_echo_who({"role": "assistant", "speaker": "Sage"}, "Juniper"), "Sage said")

    def test_my_own_reply_is_you(self):
        self.assertEqual(_echo_who({"role": "assistant", "speaker": "juniper"}, "Juniper"), "you said")


class SemanticLabelTests(unittest.TestCase):
    def test_format_results_names_the_writer(self):
        row = (0.9, "m1", "Hello Juniper!", None, "user", "2026-02-09T00:00:00", "c1", "Reading Room", "Juniper", FRIEND)
        self.assertEqual(_format_results([row])[0]["speaker"], "Friend")

    def test_corpus_sender_matches_the_label(self):
        vec = _pack_vector(np.ones(4, dtype=np.float32))
        rows = [
            (i + 1, r[0], vec, "Juniper", r[1], r[2], "2026-02-09T00:00:00", r[4] if r[1] == "user" else None)
            for i, r in enumerate(ROWS)
        ]
        sender = dict(zip(_build_corpus_dict(rows)["ids"], _build_corpus_dict(rows)["sender"]))
        self.assertEqual(sender["own1"], "owner")
        self.assertEqual(sender["friend"], "friend")
        self.assertEqual(sender["sage_note"], "sage")
        self.assertEqual(sender["claude_note"], "claude")
        self.assertEqual(sender["juniper"], "juniper")
        self.assertNotEqual(sender["wake"], "owner")


class HistoryLabelTests(unittest.TestCase):
    def test_replay_names_the_writer(self):
        out = _format_history(
            [
                {"role": "user", "content": "hi Juniper", "metadata": json.loads(FRIEND)},
                {"role": "user", "content": "back now", "metadata": None},
                {"role": "user", "content": "[Autowake: morning check]", "metadata": json.loads(AUTOWAKE)},
            ],
            "Juniper",
        )
        self.assertIn("Friend: hi Juniper", out)
        self.assertIn("Owner: back now", out)
        self.assertNotIn("Owner: [Autowake", out)


class ConversationReaderTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = await aiosqlite.connect(":memory:")
        self.addAsyncCleanup(self.db.close)
        await self.db.execute(
            "CREATE TABLE messages (id TEXT, conversation_id TEXT, role TEXT, identity TEXT, content TEXT, "
            "created_at TEXT, created_at_epoch INTEGER, metadata TEXT)"
        )
        await self.db.execute(
            "CREATE TABLE conversations (id TEXT, identity TEXT, is_active INTEGER, updated_at TEXT, session_type TEXT)"
        )
        await self.db.execute("INSERT INTO conversations VALUES ('lounge', 'Juniper', 1, '2026-02-09', 'brother')")
        await self.db.execute(
            "INSERT INTO messages VALUES ('m', 'lounge', 'user', NULL, 'Hello Juniper!', '2026-02-09', 1, ?)", (FRIEND,)
        )
        await self.db.commit()

    async def test_previous_conversation_names_friend(self):
        out = await get_previous_conversation_memory(self.db, "Juniper", None)
        self.assertIn('Friend: "Hello Juniper!"', out)
        self.assertNotIn("Owner", out)

    async def test_preview_carries_metadata_for_the_resume_line(self):
        preview = await get_last_message_preview(self.db, "lounge")
        self.assertEqual(json.loads(preview["metadata"])["sender_name"], "Friend")
