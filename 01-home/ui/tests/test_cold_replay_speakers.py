"""A cold spawn must name who wrote each row of the history it replays.

build_messages_array keeps only role and content, so the speaker of each row has
to travel inside the content, or _format_history would label another identity's
post "Owner:" and one identity's reply with the wearer's name. Every autowake,
Discord mention, pack night and platform DM replays history this way, and the
array joins neighbouring rows into one turn, so each row needs its own label.
The direct-API array has to stay plain role/content, or the API refuses it.
Everything here runs on throwaway in-memory databases, never a real one.
"""
import json
import time
import unittest
from unittest.mock import patch

import aiosqlite

from services.brother_conversation import _get_recent_owner_history
from services.chatgpt_provider import build_preamble
from services.cli_text_utils import _format_history
from services.codex_app_server import _bootstrap_history
from services.session_lifecycle import (
    _messages_cache,
    build_messages_array,
    get_active_story_conversations,
    get_today_thread_timeline,
    get_wearer_recent_context,
)

EMBER = json.dumps({"sender_kind": "brother", "sender_name": "Ember"})
FRIEND = json.dumps({"sender_kind": "friend", "sender_name": "Friend"})
WAKE = json.dumps({"autowake": True})
TIMER = json.dumps({"timer": True, "timer_id": 2})

HALL = [
    ("user", "Rowan", "Watered the basil.", EMBER),
    ("assistant", "Rowan", "The tile sheet exports now.", None),
    ("user", "Claude", "Hello from next door!", FRIEND),
    ("user", "Claude", "back after lunch", None),
    ("user", "Claude", "[Autowake: Reading Hour]", WAKE),
    ("assistant", "Claude", "Opening the file now.", None),
]


async def _db():
    db = await aiosqlite.connect(":memory:")
    await db.execute(
        "CREATE TABLE messages (id TEXT, conversation_id TEXT, role TEXT, identity TEXT, content TEXT, "
        "created_at TEXT, created_at_epoch INTEGER, metadata TEXT)"
    )
    await db.execute(
        "CREATE TABLE conversations (id TEXT, identity TEXT, title TEXT, is_active INTEGER, updated_at TEXT, "
        "updated_at_epoch INTEGER, session_type TEXT, deleted_at TEXT)"
    )
    await db.execute(
        "CREATE TABLE conversation_participants (conversation_id TEXT, identity TEXT)"
    )
    return db


async def _seed(db, conv="hall", rows=HALL):
    for i, (role, ident, text, md) in enumerate(rows):
        await db.execute(
            "INSERT INTO messages VALUES (?,?,?,?,?,?,?,?)",
            (f"{conv}{i}", conv, role, ident, text, "2026-03-14", i + 1, md),
        )
    await db.commit()


class ColdReplayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = await _db()
        self.addAsyncCleanup(self.db.close)
        _messages_cache.clear()
        self.addCleanup(_messages_cache.clear)
        await _seed(self.db)

    async def _block(self, **kw):
        return _format_history(await build_messages_array(self.db, "hall", **kw), "Claude", per_message_chars=0)

    async def test_a_companions_post_is_not_the_owners(self):
        block = await self._block()
        self.assertIn("Ember: Watered the basil.", block)
        self.assertNotIn("Owner: Watered the", block)

    async def test_another_companions_reply_is_not_the_wearers(self):
        block = await self._block()
        self.assertIn("Rowan: The tile sheet exports now.", block)
        self.assertNotIn("Claude: The tile sheet exports now.", block)

    async def test_neighbouring_rows_keep_their_own_labels(self):
        block = await self._block()
        self.assertIn("Friend: Hello from next door!", block)
        self.assertIn("Owner: back after lunch", block)
        self.assertNotIn("Owner: Hello from", block)

    async def test_a_wake_prompt_is_not_the_owner(self):
        block = await self._block()
        self.assertIn("[autowake prompt]: [Autowake: Reading Hour]", block)
        self.assertNotIn("Owner: [Autowake", block)

    async def test_no_resume_line_is_put_in_the_owners_mouth(self):
        await _seed(self.db, "starts_with_companion", [("assistant", "Rowan", "first", None)])
        messages = await build_messages_array(self.db, "starts_with_companion")
        self.assertEqual(messages[0]["content"], "[Conversation resumed]")
        self.assertNotIn("Owner:", _format_history(messages, "Claude"))

    async def test_cached_copy_still_knows_its_speakers(self):
        first = await self._block(exclude_last_user=False)
        await build_messages_array(self.db, "hall", exclude_last_user=True)
        cached = await build_messages_array(self.db, "hall", exclude_last_user=True)
        block = _format_history(cached, "Claude", per_message_chars=0)
        self.assertIn("Ember: Watered the basil.", block)
        self.assertIn("Ember: Watered the basil.", first)

    async def test_the_api_array_stays_plain_role_and_content(self):
        for message in await build_messages_array(self.db, "hall"):
            self.assertEqual(set(message), {"role", "content"})
        roles = [m["role"] for m in await build_messages_array(self.db, "hall")]
        self.assertTrue(all(a != b for a, b in zip(roles, roles[1:])), roles)

    async def test_the_api_array_names_whose_words_those_are(self):
        messages = await build_messages_array(self.db, "hall")
        joined = "\n".join(str(m["content"]) for m in messages)
        self.assertIn("Ember: Watered the basil.", joined)
        self.assertIn("Friend: Hello from", joined)
        self.assertIn("\n\nback after lunch", joined)

    async def test_the_owners_own_rows_are_unchanged_on_the_api_array(self):
        await _seed(self.db, "owner_only", [("user", "Claude", "good morning", None)])
        self.assertEqual(await build_messages_array(self.db, "owner_only"), [{"role": "user", "content": "good morning"}])

    async def test_a_plain_list_still_formats(self):
        block = _format_history([{"role": "user", "content": "hi"}], "Claude")
        self.assertIn("Owner: hi", block)

    async def test_a_limit_counts_real_rows_and_keeps_the_newest(self):
        messages = await build_messages_array(self.db, "hall")
        block = _format_history(messages, "Claude", message_limit=2, per_message_chars=0)
        self.assertIn("Opening the file now.", block)
        self.assertIn("[Autowake: Reading Hour]", block)
        self.assertNotIn("back after lunch", block)


class OtherProviderReplayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = await _db()
        self.addAsyncCleanup(self.db.close)
        _messages_cache.clear()
        self.addCleanup(_messages_cache.clear)
        await _seed(self.db)
        self.messages = await build_messages_array(self.db, "hall")

    def test_codex_bootstrap_names_the_writer(self):
        out = _bootstrap_history(self.messages, "Claude")
        self.assertIn("Ember: Watered the basil.", out)
        self.assertIn("Rowan: The tile sheet exports now.", out)
        self.assertIn("You: Opening the file now.", out)
        self.assertIn("Owner: back after lunch", out)
        self.assertNotIn("Owner: Watered the", out)

    def test_chatgpt_note_names_the_writer(self):
        note = build_preamble("Claude", "", self.messages, identity_prompt="")
        self.assertIn("Ember: Watered the basil.", note)
        self.assertIn("Rowan: The tile sheet exports now.", note)
        self.assertNotIn("Owner: Watered the", note)


class SideReaderTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = await _db()
        self.addAsyncCleanup(self.db.close)
        now = int(time.time())
        await self.db.execute("INSERT INTO conversations VALUES ('d', 'Claude', 'Daily', 1, '2026-03-14', ?, 'chat', NULL)", (now,))
        await self.db.execute("INSERT INTO conversations VALUES ('r', 'Claude', 'Story', 1, '2026-03-14', ?, 'roleplay', NULL)", (now,))
        await self.db.execute("INSERT INTO conversation_participants VALUES ('d', 'Claude')")
        await self.db.execute("INSERT INTO conversation_participants VALUES ('r', 'Claude')")
        for conv in ("d", "r"):
            for i, (role, ident, text, md) in enumerate(HALL):
                await self.db.execute(
                    "INSERT INTO messages VALUES (?,?,?,?,?,?,?,?)",
                    (f"{conv}{i}", conv, role, ident, text, "2026-03-14", now - 60 + i, md),
                )
        await self.db.commit()

    def _names_them(self, out):
        self.assertIn("Ember", out)
        self.assertIn("Friend", out)
        self.assertNotRegex(out, r'Owner: "?Watered the')
        self.assertNotRegex(out, r'Owner: "?Hello from')

    async def test_the_brother_recent_history_names_the_writer(self):
        self._names_them(await _get_recent_owner_history(self.db, "Claude"))

    async def test_the_wearer_context_names_the_writer(self):
        with patch.dict("services.session_lifecycle.WEARER_BY_MASK", {"Narrator": "Claude"}):
            self._names_them(await get_wearer_recent_context(self.db, "Narrator", max_messages=20))

    async def test_the_day_timeline_names_the_writer(self):
        self._names_them(await get_today_thread_timeline(self.db, "Claude", None))

    async def test_active_stories_name_the_writer(self):
        out = await get_active_story_conversations(self.db, "Claude", msgs_per_story=6)
        self._names_them(out)
