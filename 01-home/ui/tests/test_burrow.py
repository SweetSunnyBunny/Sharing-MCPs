"""Burrow: a companion curls up (compacts its context) when it chooses.

Companions choose when their own context is compacted. In Anam's headless
sessions the engine only compacts through a `/compact` prompt, so the app sends
one after the turn where the companion called the burrow tool. These tests hold
that path.
"""

import asyncio
import json
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from services import burrow
from services import claude_subprocess as cs


def _assistant_tool_call(name, tool_input):
    return {
        "type": "assistant",
        "message": {"id": "m1", "content": [{"type": "tool_use", "name": name, "input": tool_input}]},
    }


class BurrowHelperTests(unittest.TestCase):
    def test_spots_the_burrow_call_and_its_keep(self):
        ev = _assistant_tool_call("mcp__burrow__burrow", {"keep": "  the garden planner thread  "})
        self.assertEqual(burrow.burrow_request_from_event(ev), "the garden planner thread")

    def test_burrow_with_no_keep_is_still_a_request(self):
        ev = _assistant_tool_call("mcp__burrow__burrow", {})
        self.assertEqual(burrow.burrow_request_from_event(ev), "")

    def test_other_tools_and_events_are_not_requests(self):
        self.assertIsNone(burrow.burrow_request_from_event(_assistant_tool_call("mcp__burrow__peek", {})))
        self.assertIsNone(burrow.burrow_request_from_event({"type": "result"}))
        self.assertIsNone(burrow.burrow_request_from_event({"type": "assistant", "message": {"content": "text"}}))
        self.assertIsNone(burrow.burrow_request_from_event(None))

    def test_compact_command_is_one_clean_line(self):
        self.assertEqual(burrow.build_compact_command(""), "/compact")
        self.assertEqual(burrow.build_compact_command("keep\n the  plan\n"), "/compact keep the plan")
        long = "x" * 5000
        self.assertEqual(len(burrow.build_compact_command(long)), len("/compact ") + burrow.KEEP_MAX_CHARS)

    def test_record_never_raises_and_writes_one_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sub" / "burrow_log.jsonl"
            burrow.record_curl_up("avery", "conv", "keep", {"ok": True}, path=path)
            rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(rows[0]["identity"], "avery")
            self.assertTrue(rows[0]["ok"])


class _FakeProc:
    def poll(self):
        return None


class _FakeSession:
    """Just the parts of ClaudeSession the curl-up touches. Writing a line
    makes the 'CLI' answer with the scripted events."""

    def __init__(self, scripted_events):
        self.identity = "avery"
        self.conversation_id = "conv-burrow-test"
        self.turn_lock = asyncio.Lock()
        self.line_queue = asyncio.Queue()
        self.active_turn_source = None
        self.dead = False
        self.proc = _FakeProc()
        self.pool_key = ("avery", "conv-burrow-test", "opus")
        self.burrow_keep = None
        self.last_activity = 0.0
        self.written = []
        self._scripted = scripted_events

    def write_user_message(self, content, msg_uuid=None):
        self.written.append(content)
        for ev in self._scripted:
            self.line_queue.put_nowait(json.dumps(ev).encode("utf-8"))


class CurlUpRunnerTests(unittest.IsolatedAsyncioTestCase):
    async def _run(self, session, **kw):
        with unittest.mock.patch.object(cs, "record_curl_up") as rec, \
             unittest.mock.patch.object(cs, "_retire_session") as retire:
            outcome = await cs._curl_up_after_turn(session, "avery", "keep the plan", **kw)
        return outcome, rec, retire

    async def test_a_chosen_curl_up_compacts_and_reports_the_fold(self):
        session = _FakeSession([
            {"type": "system", "subtype": "status", "status": "compacting"},
            {"type": "system", "subtype": "compact_boundary",
             "compact_metadata": {"trigger": "manual", "pre_tokens": 61204, "post_tokens": 4113}},
            {"type": "result", "result": ""},
        ])
        outcome, rec, retire = await self._run(session)
        self.assertEqual(session.written, ["/compact keep the plan"])
        self.assertTrue(outcome["ok"])
        self.assertEqual((outcome["pre_tokens"], outcome["post_tokens"]), (61204, 4113))
        self.assertIsNone(session.active_turn_source)
        self.assertFalse(session.turn_lock.locked())
        retire.assert_not_called()
        rec.assert_called_once()

    async def test_stale_lines_are_drained_before_the_compact(self):
        session = _FakeSession([
            {"type": "system", "subtype": "compact_boundary", "compact_metadata": {}},
            {"type": "result"},
        ])
        session.line_queue.put_nowait(json.dumps({"type": "result", "result": "stale"}).encode())
        outcome, _rec, _retire = await self._run(session)
        self.assertTrue(outcome["ok"])

    async def test_no_result_retires_the_session_so_nothing_leaks(self):
        session = _FakeSession([{"type": "system", "subtype": "status", "status": "compacting"}])
        outcome, _rec, retire = await self._run(session, timeout_s=1.0)
        self.assertFalse(outcome["ok"])
        self.assertIn("no result", outcome["reason"])
        retire.assert_called_once()

    async def test_a_dead_session_is_left_alone(self):
        session = _FakeSession([])
        session.dead = True
        outcome, _rec, retire = await self._run(session)
        self.assertFalse(outcome["ok"])
        self.assertEqual(session.written, [])
        retire.assert_not_called()

    async def test_the_next_turn_waits_for_the_curl_up_instead_of_tangling(self):
        session = _FakeSession([
            {"type": "system", "subtype": "compact_boundary", "compact_metadata": {}},
            {"type": "result"},
        ])
        order = []

        async def owner_turn():
            await asyncio.sleep(0)  # arrives while the curl-up holds the lock
            async with session.turn_lock:
                order.append("owner turn")

        async def curl():
            with unittest.mock.patch.object(cs, "record_curl_up"), \
                 unittest.mock.patch.object(cs, "_retire_session"):
                await cs._curl_up_after_turn(session, "avery", "")
            order.append("curl-up done")

        await asyncio.gather(curl(), owner_turn())
        self.assertEqual(order, ["curl-up done", "owner turn"])

    async def test_schedule_only_fires_when_asked(self):
        session = _FakeSession([])
        with unittest.mock.patch.object(cs, "_curl_up_after_turn") as runner:
            cs._schedule_curl_up(session, "avery")
            runner.assert_not_called()

    async def test_schedule_runs_once_and_clears_the_request(self):
        session = _FakeSession([
            {"type": "system", "subtype": "compact_boundary", "compact_metadata": {}},
            {"type": "result"},
        ])
        session.burrow_keep = "the open threads"
        with unittest.mock.patch.object(cs, "record_curl_up"), \
             unittest.mock.patch.object(cs, "_retire_session"):
            cs._schedule_curl_up(session, "avery")
            self.assertIsNone(session.burrow_keep)
            await asyncio.gather(*list(cs._CURL_UP_TASKS))
        self.assertEqual(session.written, ["/compact the open threads"])

    def test_nothing_preempts_a_curl_up(self):
        self.assertLess(cs._TURN_SOURCE_PRIORITY["burrow"], cs._TURN_SOURCE_PRIORITY["web"])


if __name__ == "__main__":
    unittest.main()
