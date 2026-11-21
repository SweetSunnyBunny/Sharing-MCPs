"""A pinned conversation stays in the sidebar until the owner unpins it.

The weekly-quiet archive pass in services/autowake.py must skip a pinned
conversation, roleplay included. These tests hold it to that.
"""

import asyncio
import json
import time
import unittest
import unittest.mock

import aiosqlite

from db.schema import init_db
from services import autowake


EIGHT_DAYS = 8 * 24 * 3600


class PinnedNeverArchivedTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = await aiosqlite.connect(":memory:")
        await asyncio.wait_for(init_db(self.db), timeout=5)
        old = int(time.time()) - EIGHT_DAYS
        rows = [
            ("pinned-rp", "Narrator", "roleplay", json.dumps({"pinned": True})),
            ("plain-chat", "Claude", "chat", None),
            ("unpinned-rp", "Avery", "roleplay", json.dumps({"pinned": False})),
            ("broken-meta", "Rowan", "chat", "{not json"),
        ]
        for conv_id, identity, session_type, meta in rows:
            await self.db.execute(
                "INSERT INTO conversations (id, identity, title, created_at, "
                "created_at_epoch, updated_at, updated_at_epoch, is_active, "
                "session_type, metadata) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
                (conv_id, identity, conv_id, "2026-10-01T00:00:00+00:00", old,
                 "2026-10-01T00:00:00+00:00", old, session_type, meta),
            )
        await self.db.commit()

    async def asyncTearDown(self):
        await self.db.close()

    async def _run_archive(self):
        async def fake_get_db():
            return self.db

        async def fake_release(_db):
            return None

        async def fake_export(*_args, **_kwargs):
            return None

        with unittest.mock.patch.object(autowake, "get_db", fake_get_db), \
             unittest.mock.patch.object(autowake, "release_db", fake_release), \
             unittest.mock.patch.object(autowake, "_export_conversation_to_vault", fake_export):
            await autowake.archive_stale_conversations(stale_days=7)

    async def _active(self, conv_id):
        rows = await self.db.execute_fetchall(
            "SELECT is_active FROM conversations WHERE id = ?", (conv_id,)
        )
        return rows[0][0]

    async def test_pinned_conversation_is_kept(self):
        await self._run_archive()
        self.assertEqual(await self._active("pinned-rp"), 1)

    async def test_unpinned_stale_conversations_still_archive(self):
        await self._run_archive()
        self.assertEqual(await self._active("plain-chat"), 0)
        self.assertEqual(await self._active("unpinned-rp"), 0)

    async def test_malformed_metadata_does_not_stop_the_pass(self):
        await self._run_archive()
        self.assertEqual(await self._active("broken-meta"), 0)
        self.assertEqual(await self._active("pinned-rp"), 1)

    def test_is_pinned_reads_only_a_real_true(self):
        self.assertTrue(autowake._is_pinned('{"pinned": true}'))
        self.assertFalse(autowake._is_pinned('{"pinned": false}'))
        self.assertFalse(autowake._is_pinned('{"pinned": "yes"}'))
        self.assertFalse(autowake._is_pinned(None))
        self.assertFalse(autowake._is_pinned("[1, 2]"))
        self.assertFalse(autowake._is_pinned("{oops"))


if __name__ == "__main__":
    unittest.main()
