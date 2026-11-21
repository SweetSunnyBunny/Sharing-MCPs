"""A settings change must never cut a reply in half.

Changing effort or model in the Settings Hub retires every live `claude`
process so the next turn picks up the new flag. Killing them on the spot
would end a reply that is still being written: claude_pty's orphan reaper
only knows about PTY sessions, so it would treat a live -p process as an
orphan and tree-kill it, and claude_subprocess.kill_all_sessions() would
follow.

These tests pin the gentle retire:
  * idle sessions still die at once;
  * a session that is mid-turn leaves the pool at once (so the next turn
    cold-spawns with the new setting) but is only killed when its turn ends;
  * the old turn's own error path can't kill the NEW session that took its
    pool slot;
  * the PTY reaper is told about every live -p pid, draining ones included;
  * shutdown still kills everything, drained or not.
"""

import asyncio
import unittest
from unittest.mock import Mock, patch

from services import claude_subprocess


async def _make_session(identity="Claude", conversation_id="conv-drain"):
    with patch.object(claude_subprocess.ClaudeSession, "_spawn", return_value=None):
        session, _fresh = await claude_subprocess._get_or_spawn(
            identity=identity,
            conversation_id=conversation_id,
            model="claude-opus-5-5",
            permission_mode="auto",
            effort="high",
        )
    session.proc = Mock()
    session.proc.pid = 40000 + len(claude_subprocess._sessions)
    session.proc.poll.return_value = None
    session.dead = False

    def _fake_kill(s=session):
        s.dead = True

    session.kill = Mock(side_effect=_fake_kill)
    return session


class GentleRetireTests(unittest.IsolatedAsyncioTestCase):
    def tearDown(self):
        claude_subprocess.kill_all_sessions()

    async def test_idle_session_is_retired_immediately(self):
        session = await _make_session()
        outcome = claude_subprocess.retire_all_sessions_after_turn("effort-change")
        self.assertEqual(outcome, {"retired_now": 1, "draining": 0})
        session.kill.assert_called_once()
        self.assertEqual(claude_subprocess._sessions, {})

    async def test_mid_reply_session_finishes_its_turn_before_dying(self):
        session = await _make_session()
        await session.turn_lock.acquire()  # a reply is being written
        try:
            outcome = claude_subprocess.retire_all_sessions_after_turn("effort-change")
            self.assertEqual(outcome, {"retired_now": 0, "draining": 1})
            # Out of the pool at once, so the NEXT turn gets the new effort...
            self.assertEqual(claude_subprocess._sessions, {})
            # ...but the reply in progress is untouched.
            await asyncio.sleep(0)
            session.kill.assert_not_called()
            self.assertFalse(session.dead)
            self.assertIn(session.proc.pid, claude_subprocess.live_process_pids())
        finally:
            session.turn_lock.release()

        for _ in range(5):
            await asyncio.sleep(0)
        session.kill.assert_called_once()
        self.assertNotIn(session, claude_subprocess._draining)
        self.assertNotIn(session.proc.pid, claude_subprocess.live_process_pids())

    async def test_next_turn_spawns_fresh_while_the_old_one_drains(self):
        old = await _make_session()
        await old.turn_lock.acquire()
        try:
            claude_subprocess.retire_all_sessions_after_turn("effort-change")
            new = await _make_session()
            self.assertIsNot(new, old)
            self.assertIs(claude_subprocess._sessions[new.pool_key], new)
            pids = claude_subprocess.live_process_pids()
            self.assertIn(old.proc.pid, pids)
            self.assertIn(new.proc.pid, pids)
        finally:
            old.turn_lock.release()
        for _ in range(5):
            await asyncio.sleep(0)
        old.kill.assert_called_once()
        new.kill.assert_not_called()

    async def test_old_turns_error_path_cannot_kill_the_new_session(self):
        old = await _make_session()
        await old.turn_lock.acquire()
        try:
            claude_subprocess.retire_all_sessions_after_turn("model-change")
            new = await _make_session()
            # The old turn hits its own dead-process branch and retires
            # "its" pool slot, which now belongs to the new session.
            claude_subprocess._retire_session(old.pool_key, only=old)
            old.kill.assert_called()
            new.kill.assert_not_called()
            self.assertIs(claude_subprocess._sessions.get(new.pool_key), new)
        finally:
            old.turn_lock.release()

    async def test_shutdown_still_kills_draining_sessions(self):
        session = await _make_session()
        await session.turn_lock.acquire()
        try:
            claude_subprocess.retire_all_sessions_after_turn("effort-change")
            claude_subprocess.kill_all_sessions()
            session.kill.assert_called()
            self.assertEqual(claude_subprocess._draining, set())
        finally:
            session.turn_lock.release()


class SettingsRouteUsesGentleRetireTests(unittest.IsolatedAsyncioTestCase):
    def tearDown(self):
        claude_subprocess.kill_all_sessions()

    async def test_effort_change_does_not_kill_a_reply_in_progress(self):
        from api import settings as settings_api
        from services import claude_pty

        session = await _make_session()
        await session.turn_lock.acquire()
        try:
            seen_keep: list[set[int]] = []

            def fake_reap(reason="maintenance"):
                seen_keep.append(claude_subprocess.live_process_pids())
                return 0

            with patch.object(claude_pty, "reap_orphaned_anam_processes", new=fake_reap):
                settings_api._retire_claude_code_sessions("effort-change")

            session.kill.assert_not_called()
            # The PTY reaper ran AFTER the -p side registered its draining
            # process, so it was told to spare it.
            self.assertEqual(len(seen_keep), 1)
            self.assertIn(session.proc.pid, seen_keep[0])
        finally:
            session.turn_lock.release()
        for _ in range(5):
            await asyncio.sleep(0)
        session.kill.assert_called_once()


if __name__ == "__main__":
    unittest.main()
