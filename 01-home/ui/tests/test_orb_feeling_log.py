"""The orb's feeling becomes a logged feeling.

Every way of setting the orb ends in api.hub.set_orb, which logs the feeling
words to that companion's memory server through its mind_feel tool, so the
feeling under the orb and the logged feelings stay in step. These tests stand in
for the MCP bridge, so nothing here can reach a real memory server.
"""

import asyncio
import json
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

import config
from api.hub import (
    _ORB_FEELING_LOG_KEY,
    _ORB_HISTORY_KEY,
    _ORB_SETTINGS_KEY,
    OrbBody,
    set_orb,
)
from db.database import get_db, release_db
from db.schema import init_db
from services import orb_store
from services import task_manager


async def _reset():
    db = await get_db()
    try:
        await init_db(db)
        await db.execute(
            "DELETE FROM settings WHERE key IN (?, ?, ?)",
            (_ORB_SETTINGS_KEY, _ORB_HISTORY_KEY, _ORB_FEELING_LOG_KEY),
        )
        await db.commit()
    finally:
        await release_db(db)


async def _write_marker(value: dict):
    db = await get_db()
    try:
        await db.execute(
            "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (_ORB_FEELING_LOG_KEY, json.dumps(value), datetime.now(timezone.utc).isoformat()),
        )
        await db.commit()
    finally:
        await release_db(db)


async def _settle():
    """Let the fire-and-forget log task finish."""
    pending = [t for t in list(task_manager._tasks) if not t.done()]
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


_OK = json.dumps({"identity": "claude", "feeling": "x", "intensity": "present"})


class OrbFeelingLogTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await _reset()
        self.calls = []
        self.answer = _OK

        async def fake_call_tool(name, arguments, timeout=None, **_):
            self.calls.append((name, arguments, timeout))
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

        self._patches = [
            mock.patch.object(config, "ORB_FEELING_LOG_ENABLED", True),
            mock.patch("services.mcp_bridge.mcp_bridge.call_tool", side_effect=fake_call_tool),
        ]
        for p in self._patches:
            p.start()

    async def asyncTearDown(self):
        await _settle()
        for p in reversed(self._patches):
            p.stop()

    async def _orb(self, identity="claude", feeling="thinking about the trip", **kw):
        result = await set_orb(OrbBody(identity=identity, color="#6B8CC4", shape="ring",
                                       motion="drift", feeling=feeling, **kw))
        await _settle()
        return result

    async def test_a_new_feeling_is_logged_through_mind_feel(self):
        result = await self._orb()
        self.assertTrue(result["ok"])
        self.assertEqual(len(self.calls), 1)
        name, args, timeout = self.calls[0]
        self.assertEqual(name, "mind_feel")
        self.assertEqual(args["identity"], "claude")
        self.assertEqual(args["what"], "thinking about the trip")
        self.assertEqual(args["source"], "hearth orb")
        self.assertEqual(args["metadata"]["via"], "orb")
        self.assertEqual(args["metadata"]["orb_color"], "#6B8CC4")
        self.assertEqual(args["metadata"]["orb_shape"], "ring")
        self.assertEqual(args["metadata"]["orb_motion"], "drift")
        self.assertIsNotNone(timeout)

    async def test_the_same_words_again_are_skipped_even_after_the_gap(self):
        await self._orb(feeling="thinking about the trip")
        # Push the marker past the 20-minute gap: the same words still log nothing.
        await _write_marker({"claude": {"words": "thinking about the trip", "at": int(time.time()) - 3600}})
        await self._orb(feeling="  Thinking   ABOUT the trip ")
        self.assertEqual(len(self.calls), 1)

    async def test_new_words_inside_twenty_minutes_wait(self):
        await self._orb(feeling="thinking about the trip")
        await self._orb(feeling="glad, the parcel came")
        self.assertEqual(len(self.calls), 1)
        # Once the marker is 21 minutes old, new words log again.
        await _write_marker({"claude": {"words": "thinking about the trip", "at": int(time.time()) - 21 * 60}})
        await self._orb(feeling="glad, the parcel came")
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[1][1]["what"], "glad, the parcel came")

    async def test_the_limit_is_per_identity(self):
        await self._orb(identity="claude", feeling="steady")
        await self._orb(identity="avery", feeling="steady")
        self.assertEqual([c[1]["identity"] for c in self.calls], ["claude", "avery"])

    async def test_a_character_mask_is_never_logged(self):
        result = await self._orb(identity="narrator", feeling="annoyed, obviously")
        self.assertTrue(result["ok"])
        self.assertEqual(self.calls, [])

    async def test_an_identity_that_is_not_ours_is_never_logged(self):
        await self._orb(identity="not-a-real-identity", feeling="hello")
        self.assertEqual(self.calls, [])

    async def test_an_orb_without_feeling_words_logs_nothing(self):
        await self._orb(feeling=None)
        await self._orb(feeling="   ")
        self.assertEqual(self.calls, [])

    async def test_a_qualia_exception_never_reaches_the_orb(self):
        self.answer = RuntimeError("qualia down")
        with self.assertLogs("services.orb_store", level="WARNING") as logs:
            result = await self._orb()
        self.assertTrue(result["ok"])
        self.assertEqual(result["orb"]["feeling"], "thinking about the trip")
        self.assertEqual(len(logs.records), 1)
        self.assertIn("dropped", logs.output[0])

    async def test_a_qualia_error_answer_is_a_failure_too(self):
        self.answer = "Error: MCP server 'qualia-backend' is not connected"
        with self.assertLogs("services.orb_store", level="WARNING") as logs:
            result = await self._orb()
        self.assertTrue(result["ok"])
        self.assertEqual(len(logs.records), 1)

    async def test_the_switch_turns_it_off(self):
        with mock.patch.object(config, "ORB_FEELING_LOG_ENABLED", False):
            await self._orb()
        self.assertEqual(self.calls, [])

    async def test_the_reply_tag_road_logs_too(self):
        cleaned = orb_store.extract_orb("claude", "hi friend <orb>#3A7BB4 ember breathing | calm and ready</orb>")
        self.assertEqual(cleaned.strip(), "hi friend")
        for _ in range(5):  # the tag's own persist task, then the log task it spawns
            await asyncio.sleep(0)
            pending = [t for t in list(orb_store._INFLIGHT) if not t.done()]
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            await _settle()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][1]["what"], "calm and ready")
        self.assertEqual(self.calls[0][1]["metadata"]["orb_shape"], "ember")


class PlanOrbFeelingLogTests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(config, "ORB_FEELING_LOG_ENABLED", True)
        p.start()
        self.addCleanup(p.stop)

    def test_first_feeling_gets_a_marker(self):
        marker = orb_store.plan_orb_feeling_log("claude", " Warm  Here ", None, 1000.0)
        self.assertEqual(marker, {"words": "warm here", "at": 1000})

    def test_a_broken_marker_does_not_block(self):
        marker = orb_store.plan_orb_feeling_log("claude", "warm", {"words": "x", "at": "nonsense"}, 5000.0)
        self.assertIsNotNone(marker)


if __name__ == "__main__":
    unittest.main()
