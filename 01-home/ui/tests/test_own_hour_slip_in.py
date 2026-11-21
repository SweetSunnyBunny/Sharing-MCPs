"""The owner's message slips into an identity's own autonomous hour instead of cutting it off.

An autowake turn used to be soft-interrupted by the priority gate whenever an owner message
arrived, and the interrupted turn was then saved as an error note. These tests pin the two
halves of the fix:
  1. a web message goes INTO the running autowake turn (own_hour_slip_in
     + claude_subprocess.inject_into_autonomous_turn), and
  2. if an autowake turn is interrupted anyway, it reports `preempted`, not
     an error, so the wake never writes an error note about the owner arriving.
"""

import asyncio
import json
import unittest
from unittest.mock import AsyncMock, Mock, patch

from services import claude_subprocess


def _make_session(conversation_id: str, identity: str = "Juniper", turn_source: str = "autowake"):
    async def _build():
        with patch.object(claude_subprocess.ClaudeSession, "_spawn", return_value=None):
            session, _fresh = await claude_subprocess._get_or_spawn(
                identity=identity,
                conversation_id=conversation_id,
                model="claude-opus-5-5",
                permission_mode="auto",
                effort="medium",
                turn_source=turn_source,
            )
        session.proc = Mock()
        session.proc.stdin = Mock()
        session.proc.poll.return_value = None
        session.dead = False
        return session
    return _build()


def _line(obj: dict) -> bytes:
    return (json.dumps(obj) + "\n").encode("utf-8")


def _written(session) -> list[dict]:
    return [json.loads(c[0][0].decode("utf-8")) for c in session.proc.stdin.write.call_args_list]


# The error result the CLI gives when an autowake turn is interrupted this way.
_EDE_RESULT = _line({
    "type": "result",
    "is_error": True,
    "subtype": "error_during_execution",
    "errors": ["[ede_diagnostic] result_type=user last_content_type=n/a stop_reason=null"],
})


async def _run(session, lines, *, turn_ceiling=None):
    async def _feed():
        for raw in lines:
            await asyncio.sleep(0.01)
            session.line_queue.put_nowait(raw)
    feeder = asyncio.create_task(_feed())
    events = []
    async for evt in claude_subprocess._run_one_turn(
        session=session,
        composed_message="[Autowake: Juniper Free Time]",
        identity=session.identity,
        cancel_event=None,
        effective_permission_mode="auto",
        turn_ceiling=turn_ceiling,
    ):
        events.append(evt)
    await feeder
    return events


class InjectIntoOwnHourTests(unittest.IsolatedAsyncioTestCase):
    def tearDown(self):
        claude_subprocess.kill_all_sessions()

    async def test_goes_into_a_running_autowake_turn(self):
        session = await _make_session("conv-own-hour")
        session.active_turn_source = "autowake"
        async with session.turn_lock:
            self.assertTrue(claude_subprocess.autonomous_turn_in_flight("Juniper", "conv-own-hour"))
            ok = claude_subprocess.inject_into_autonomous_turn(
                "Juniper", "conv-own-hour", "Good morning, are you there", "u-1",
            )
        self.assertTrue(ok)
        payload = _written(session)[-1]
        self.assertEqual(payload["type"], "user")
        self.assertEqual(payload["uuid"], "u-1")
        self.assertIn("are you there", payload["message"]["content"])
        # The owner is here now: no autowake ceiling, and the end-of-hour reaper
        # leaves the warm process alive.
        self.assertTrue(session.ceiling_lifted)
        self.assertFalse(session.autowake_only)
        # And no interrupt was sent.
        self.assertFalse([p for p in _written(session) if p.get("type") == "control_request"])

    async def test_never_takes_an_idle_session(self):
        await _make_session("conv-idle")
        self.assertFalse(claude_subprocess.autonomous_turn_in_flight("Juniper", "conv-idle"))
        self.assertFalse(claude_subprocess.inject_into_autonomous_turn(
            "Juniper", "conv-idle", "hi", "u-2",
        ))

    async def test_never_takes_a_web_turn(self):
        # A web turn already has its own slip-in (chat_pipeline); this road
        # is only for the identity's OWN hour.
        session = await _make_session("conv-web", turn_source="web")
        session.active_turn_source = "web"
        async with session.turn_lock:
            self.assertFalse(claude_subprocess.autonomous_turn_in_flight("Juniper", "conv-web"))
            self.assertFalse(claude_subprocess.inject_into_autonomous_turn(
                "Juniper", "conv-web", "hi", "u-3",
            ))

    async def test_other_conversation_is_untouched(self):
        session = await _make_session("conv-a")
        session.active_turn_source = "autowake"
        async with session.turn_lock:
            self.assertFalse(claude_subprocess.inject_into_autonomous_turn(
                "Juniper", "conv-b", "hi", "u-4",
            ))

    async def test_dead_pipe_falls_back(self):
        session = await _make_session("conv-dead-pipe")
        session.active_turn_source = "autowake"
        session.proc.stdin.write.side_effect = BrokenPipeError()
        cb = Mock()
        async with session.turn_lock:
            ok = claude_subprocess.inject_into_autonomous_turn(
                "Juniper", "conv-dead-pipe", "hi", "u-5", cb,
            )
        self.assertFalse(ok)
        self.assertNotIn("u-5", session.injected_uuids)
        self.assertNotIn("u-5", session.absorb_callbacks)
        self.assertFalse(session.ceiling_lifted)


class AbsorbReceiptTests(unittest.IsolatedAsyncioTestCase):
    def tearDown(self):
        claude_subprocess.kill_all_sessions()

    async def test_callback_fires_when_the_cli_echoes_the_message(self):
        session = await _make_session("conv-absorb")
        cb = Mock()
        session.injected_uuids.add("u-read")
        session.absorb_callbacks["u-read"] = cb
        lines = [
            _line({"type": "user", "isReplay": True, "uuid": "u-read",
                   "message": {"role": "user", "content": "hi"}}),
            _line({"type": "result", "result": "Morning!", "is_error": False}),
        ]
        events = await _run(session, lines)
        cb.assert_called_once()
        self.assertTrue([e for e in events if e.get("type") == "user_message_absorbed"])
        self.assertNotIn("u-read", session.absorb_callbacks)

    async def test_leftovers_fire_at_turn_end(self):
        session = await _make_session("conv-leftover")
        cb = Mock()
        session.injected_uuids.add("u-late")
        session.absorb_callbacks["u-late"] = cb
        claude_subprocess._fire_absorb_callbacks(session)
        cb.assert_called_once()
        self.assertEqual(session.absorb_callbacks, {})
        self.assertNotIn("u-late", session.injected_uuids)

    async def test_a_broken_callback_never_breaks_the_turn(self):
        session = await _make_session("conv-bad-cb")
        session.absorb_callbacks["u-bad"] = Mock(side_effect=RuntimeError("boom"))
        claude_subprocess._fire_absorb_callbacks(session)  # must not raise


class PreemptedIsNotAnErrorTests(unittest.IsolatedAsyncioTestCase):
    def tearDown(self):
        claude_subprocess.kill_all_sessions()

    async def test_interrupted_hour_reports_preempted(self):
        session = await _make_session("conv-preempt")
        session.active_turn_source = "autowake"
        async with session.turn_lock:
            claude_subprocess._maybe_preempt_lower_priority_turn(session, "platform")
            self.assertEqual(session.preempted_by, "platform")
            events = await _run(session, [_EDE_RESULT])
        self.assertFalse([e for e in events if e.get("type") == "error"])
        pre = [e for e in events if e.get("type") == "preempted"]
        self.assertEqual(len(pre), 1)
        self.assertEqual(pre[0]["by"], "platform")
        self.assertIn("ede_diagnostic", pre[0]["message"])

    async def test_preempting_a_platform_turn_is_unchanged(self):
        # Only an autowake hour gets the gentle label; a Discord reply cut short by
        # a web message still reports its error as before.
        session = await _make_session("conv-platform", turn_source="platform")
        session.active_turn_source = "platform"
        async with session.turn_lock:
            claude_subprocess._maybe_preempt_lower_priority_turn(session, "web")
            self.assertIsNone(session.preempted_by)
            events = await _run(session, [_EDE_RESULT])
        self.assertTrue([e for e in events if e.get("type") == "error"])

    async def test_a_real_error_is_still_an_error(self):
        session = await _make_session("conv-real-error")
        events = await _run(session, [_EDE_RESULT])
        self.assertTrue([e for e in events if e.get("type") == "error"])
        self.assertFalse([e for e in events if e.get("type") == "preempted"])


class CeilingLiftTests(unittest.IsolatedAsyncioTestCase):
    def tearDown(self):
        claude_subprocess.kill_all_sessions()

    async def test_no_ceiling_once_the_owner_is_in_the_hour(self):
        session = await _make_session("conv-lift")
        session.ceiling_lifted = True
        rounds = [_line({"type": "assistant", "message": {
            "id": f"m{i}", "content": [{"type": "tool_use", "id": f"t{i}", "name": "Read", "input": {}}],
        }}) for i in range(5)]
        events = await _run(session, rounds + [
            _line({"type": "result", "result": "here", "is_error": False}),
        ], turn_ceiling=2)
        self.assertFalse([p for p in _written(session) if p.get("type") == "control_request"])
        self.assertFalse([e for e in events if e.get("type") == "error"])


class SlipIntoOwnHourPipelineTests(unittest.IsolatedAsyncioTestCase):
    def tearDown(self):
        claude_subprocess.kill_all_sessions()

    async def test_the_owners_message_rides_in_and_is_saved(self):
        from services import own_hour_slip_in

        session = await _make_session("conv-pipe")
        session.active_turn_source = "autowake"
        send = AsyncMock()
        save = AsyncMock(return_value="msg-123")
        with patch("services.session_manager.save_message", save), \
             patch("db.database.get_db", AsyncMock(return_value=object())), \
             patch("db.database.release_db", AsyncMock()):
            async with session.turn_lock:
                ok = await own_hour_slip_in.slip_into_own_hour(
                    msg={"content": "Good morning, are you there, early bird",
                         "client_msg_id": "c1"},
                    identity="Juniper",
                    conversation_id="conv-pipe",
                    send=send,
                )
        self.assertTrue(ok)
        # Saved as the owner's message, in the identity's conversation.
        args, kwargs = save.call_args
        self.assertEqual(args[1:4], ("conv-pipe", "user", "Good morning, are you there, early bird"))
        self.assertTrue(kwargs["metadata"]["slipped_into_own_hour"])
        types = [c[0][0]["type"] for c in send.call_args_list]
        self.assertEqual(types, ["message_delivered", "message_injected"])
        self.assertTrue(send.call_args_list[-1][0][0]["own_hour"])
        # The identity got the banner plus the owner's words.
        content = _written(session)[-1]["message"]["content"]
        self.assertTrue(content.startswith("[New message from the owner, sent while this scheduled autowake turn"))
        self.assertIn("early bird", content)

    async def test_no_hour_running_means_an_ordinary_turn(self):
        from services import own_hour_slip_in
        send = AsyncMock()
        ok = await own_hour_slip_in.slip_into_own_hour(
            msg={"content": "hi"}, identity="Juniper", conversation_id="conv-none", send=send,
        )
        self.assertFalse(ok)
        send.assert_not_called()

    async def test_regenerate_never_slips_in(self):
        from services import own_hour_slip_in
        session = await _make_session("conv-regen")
        session.active_turn_source = "autowake"
        async with session.turn_lock:
            ok = await own_hour_slip_in.slip_into_own_hour(
                msg={"content": "again", "regenerate_nudge": True},
                identity="Juniper", conversation_id="conv-regen", send=AsyncMock(),
            )
        self.assertFalse(ok)
        session.proc.stdin.write.assert_not_called()


class RunAutonomousTurnGaveWayTests(unittest.IsolatedAsyncioTestCase):
    async def test_turn_records_gave_way_not_error(self):
        from services import autonomous_session

        async def _fake_stream(**_kw):
            yield {"type": "preempted", "by": "platform", "message": "[ede_diagnostic] ..."}
            yield {"type": "stream_end", "full_content": ""}

        with patch.object(autonomous_session, "_stream_autonomous", _fake_stream), \
             patch.object(autonomous_session, "_retire_autowake_cli_session", AsyncMock()) as retire:
            turn = await autonomous_session.run_autonomous_turn(
                identity="Juniper", conv_id="c", user_message="m", context_block="",
                session_name="Juniper Free Time", owner_connected=True, timeout_seconds=5,
            )
        self.assertEqual(turn.gave_way_to, "platform")
        self.assertIsNone(turn.error)
        self.assertEqual(retire.call_args[0][2], "complete")


if __name__ == "__main__":
    unittest.main()
