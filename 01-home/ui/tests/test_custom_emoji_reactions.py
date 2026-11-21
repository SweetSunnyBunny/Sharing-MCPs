"""The owner's custom emoji stick as reactions (api/messages.py toggle_reaction).

The endpoint used to know only the unicode VALID_REACTIONS list, so every
`:name:` tap came back 400 and the picker dropped it silently. Companion
reactions (<react>:name:</react>) go through chat_turn_finalize, which already
accepts the shortcode shape, so the two paths must agree.

Holds: a custom :name: is accepted, stored, and toggles off again; it is
normalised the same way the companions' path is (lowercase, _ -> -); junk is still
refused; the plain emoji keep working.
"""

import asyncio
import json
import unittest
import unittest.mock

import aiosqlite
from fastapi import FastAPI
from fastapi.testclient import TestClient

from db.schema import init_db


class CustomEmojiReactionTests(unittest.TestCase):
    def setUp(self):
        from api import messages as messages_api
        from services.rate_limit import limiter

        self.loop = asyncio.new_event_loop()
        self.db = self.loop.run_until_complete(aiosqlite.connect(":memory:"))
        self.loop.run_until_complete(init_db(self.db))
        self.loop.run_until_complete(self.db.execute(
            "INSERT INTO conversations (id, identity, title, created_at, created_at_epoch, "
            "updated_at, updated_at_epoch, session_type) "
            "VALUES ('conv', 'Avery', 't', '2026-10-26', 1, '2026-10-26', 1, 'chat')"
        ))
        self.loop.run_until_complete(self.db.execute(
            "INSERT INTO messages (id, conversation_id, role, identity, content, created_at, created_at_epoch) "
            "VALUES ('msg', 'conv', 'assistant', 'Avery', 'Morning, friend.', '2026-10-26', 1)"
        ))
        self.loop.run_until_complete(self.db.commit())

        db = self.db

        async def fake_get_db():
            return db

        async def fake_release(_db):
            return None

        self.patches = [
            unittest.mock.patch.object(messages_api, "get_db", fake_get_db),
            unittest.mock.patch.object(messages_api, "release_db", fake_release),
            unittest.mock.patch("services.reaction_notices.queue_reaction_notice"),
        ]
        for p in self.patches:
            p.start()
        app = FastAPI()
        app.state.limiter = limiter
        app.include_router(messages_api.router)
        self.client = TestClient(app)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.loop.run_until_complete(self.db.close())
        self.loop.close()

    def _react(self, reaction):
        return self.client.post("/api/messages/msg/react", json={"reaction": reaction, "reactor": "Owner"})

    def _stored(self):
        rows = self.loop.run_until_complete(
            self.db.execute_fetchall("SELECT metadata FROM messages WHERE id = 'msg'"))
        return json.loads(rows[0][0] or "{}").get("reactions", {})

    def test_a_custom_emoji_sticks_and_toggles_off(self):
        r = self._react(":happy-dance:")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["reactions"][":happy-dance:"], ["Owner"])
        self.assertEqual(self._stored()[":happy-dance:"], ["Owner"])

        r = self._react(":happy-dance:")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._stored()[":happy-dance:"], [])

    def test_shortcode_is_normalised_like_the_companion_path(self):
        r = self._react(":Big_Wave_Hello:")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn(":big-wave-hello:", self._stored())

    def test_plain_emoji_still_work(self):
        r = self._react("\U0001f917")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._stored()["\U0001f917"], ["Owner"])

    def test_junk_is_still_refused(self):
        for junk in ["<img src=x>", "happy-dance", ":has space:", "::", ":" + "a" * 80 + ":"]:
            r = self._react(junk)
            self.assertEqual(r.status_code, 400, junk)
        self.assertEqual(self._stored(), {})


if __name__ == "__main__":
    unittest.main()
