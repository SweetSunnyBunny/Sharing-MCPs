"""Switching identities while one is still replying.

These tests drive the real /ws/chat handler with a fake socket and a fake reply that never ends on its
own. They check that a switch is answered, and the next identity starts replying, while the first reply
is still running, and that a message naming its identity and chat reaches that identity.
"""

import asyncio
import json
import unittest
from unittest import mock

import api.chat as chat_api


class _FakeWs:
    def __init__(self):
        self.incoming: asyncio.Queue = asyncio.Queue()
        self.sent: list[dict] = []
        self.cookies = {}
        self.headers = {}
        self.client = None

    async def accept(self):
        pass

    async def close(self, code=1000, reason=""):
        pass

    async def receive_text(self):
        item = await self.incoming.get()
        if isinstance(item, BaseException):
            raise item
        return item

    async def send_json(self, data):
        self.sent.append(data)

    def push(self, frame: dict):
        self.incoming.put_nowait(json.dumps(frame))


class _Bridge:
    def __init__(self):
        self.cancel_event = asyncio.Event()
        self.inject_hook = None
        self.stamp = None
        self.ws_alive = True


class OneReaderTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.ws = _FakeWs()
        self.turns: list[dict] = []          # every reply started, in order
        self.release: dict[str, asyncio.Event] = {}
        self.injected: list[dict] = []
        self.accept_injection = True

        async def fake_turn(*, ws, msg, current_identity, current_conversation,
                            current_session_type, active_categories, pending_messages,
                            _register_content_images, _register_content_documents,
                            attach_bridge=None):
            bridge = _Bridge()
            conv = current_conversation or f"conv-{current_identity.lower()}"
            bridge.stamp = {"identity": current_identity, "conversation_id": conv}

            async def hook(incoming):
                if not self.accept_injection:
                    return False
                self.injected.append({"to": current_identity, **incoming})
                return True

            bridge.inject_hook = hook
            attach_bridge(bridge)
            record = {"identity": current_identity, "conversation": current_conversation,
                      "text": msg.get("content"), "bridge": bridge, "done": False}
            self.turns.append(record)
            gate = self.release.setdefault(current_identity, asyncio.Event())
            stop = asyncio.create_task(bridge.cancel_event.wait())
            go = asyncio.create_task(gate.wait())
            await asyncio.wait({stop, go}, return_when=asyncio.FIRST_COMPLETED)
            stop.cancel(); go.cancel()
            gate.clear()
            record["done"] = True
            record["stopped"] = bridge.cancel_event.is_set()
            return current_identity, conv, None

        async def fake_switch(identity):
            return f"conv-{identity.lower()}"

        async def noop(*a, **k):
            return None

        # Chats each identity really owns (for the "message names its identity" tests).
        self.owned = {"conv-claude-extra": "Claude"}

        async def fake_resolve(identity, conversation_id):
            if conversation_id and self.owned.get(conversation_id, "").lower() == identity.lower():
                return conversation_id, "chat"
            return f"conv-{identity.lower()}", "chat"

        self.patches = [
            mock.patch("config.AUTH_ENABLED", False),
            mock.patch.object(chat_api, "process_chat_message", fake_turn),
            mock.patch.object(chat_api, "switch_identity_conversation", fake_switch),
            mock.patch.object(chat_api, "resolve_named_target", fake_resolve),
            mock.patch.object(chat_api, "register", noop),
            mock.patch.object(chat_api, "unregister", noop),
            mock.patch.object(chat_api, "set_active_identity", noop),
            mock.patch.object(chat_api, "set_active_conversation", lambda *a, **k: None),
            mock.patch.object(chat_api, "_fire_prewarm", lambda *a, **k: None),
            mock.patch.object(chat_api, "_ws_rate_limited", lambda ip: False),
        ]
        for p in self.patches:
            p.start()
        self.server = asyncio.create_task(chat_api.chat_ws(self.ws))

    async def asyncTearDown(self):
        for gate in self.release.values():
            gate.set()
        self.ws.incoming.put_nowait(chat_api.WebSocketDisconnect())
        try:
            await asyncio.wait_for(self.server, 2)
        finally:
            for p in self.patches:
                p.stop()
        await asyncio.sleep(0.05)

    async def _until(self, predicate, timeout=1.0):
        deadline = asyncio.get_running_loop().time() + timeout
        while not predicate():
            if asyncio.get_running_loop().time() > deadline:
                self.fail("condition never became true")
            await asyncio.sleep(0.01)

    def _sent(self, kind):
        return [m for m in self.ws.sent if m.get("type") == kind]

    async def test_switch_is_answered_while_first_identity_is_still_replying(self):
        self.ws.push({"type": "switch_identity", "identity": "Rowan"})
        await self._until(lambda: len(self._sent("identity_switched")) == 1)
        self.ws.push({"type": "message", "content": "good morning"})
        await self._until(lambda: len(self.turns) == 1)
        self.assertFalse(self.turns[0]["done"])

        self.ws.push({"type": "switch_identity", "identity": "Sage"})
        await self._until(lambda: len(self._sent("identity_switched")) == 2)
        self.assertEqual(self._sent("identity_switched")[-1]["identity"], "Sage")
        self.assertFalse(self.turns[0]["done"], "Rowan's reply keeps running")

        with mock.patch.object(chat_api, "load_history_payload",
                               mock.AsyncMock(return_value=({"type": "history", "identity": "Sage"},
                                                            "conv-sage", "chat"))):
            self.ws.push({"type": "load_history", "identity": "Sage", "conversation_id": "conv-sage"})
            await self._until(lambda: len(self._sent("history")) == 1)

    async def test_next_identity_starts_replying_without_waiting(self):
        self.ws.push({"type": "switch_identity", "identity": "Rowan"})
        self.ws.push({"type": "message", "content": "good morning"})
        await self._until(lambda: len(self.turns) == 1)
        self.ws.push({"type": "switch_identity", "identity": "Sage"})
        self.ws.push({"type": "message", "content": "hello again"})
        await self._until(lambda: len(self.turns) == 2)
        self.assertEqual([t["identity"] for t in self.turns], ["Rowan", "Sage"])
        self.assertEqual(self.turns[1]["conversation"], "conv-sage")
        self.assertFalse(self.turns[0]["done"])

    async def test_same_identity_mid_reply_gets_it_slipped_in(self):
        self.ws.push({"type": "switch_identity", "identity": "Claude"})
        self.ws.push({"type": "message", "content": "quick question"})
        await self._until(lambda: len(self.turns) == 1)
        self.ws.push({"type": "message", "content": "one more thing"})
        await self._until(lambda: len(self.injected) == 1)
        self.assertEqual(self.injected[0]["to"], "Claude")
        self.assertEqual(len(self.turns), 1, "slipped in, not a second turn")

    async def test_message_that_cannot_slip_in_waits_and_keeps_its_identity(self):
        self.accept_injection = False
        self.ws.push({"type": "switch_identity", "identity": "Claude"})
        self.ws.push({"type": "message", "content": "quick question"})
        await self._until(lambda: len(self.turns) == 1)
        self.ws.push({"type": "message", "content": "for claude"})
        self.ws.push({"type": "switch_identity", "identity": "Juniper"})
        await self._until(lambda: len(self._sent("identity_switched")) == 2)
        await asyncio.sleep(0.05)
        self.assertEqual(len(self.turns), 1, "it waits for Claude's reply")
        self.release["Claude"].set()
        await self._until(lambda: len(self.turns) == 2)
        self.assertEqual(self.turns[1]["identity"], "Claude", "still addressed to Claude")
        self.assertEqual(self.turns[1]["text"], "for claude")

    async def test_stop_stops_the_identity_on_screen(self):
        self.ws.push({"type": "switch_identity", "identity": "Rowan"})
        self.ws.push({"type": "message", "content": "one"})
        await self._until(lambda: len(self.turns) == 1)
        self.ws.push({"type": "switch_identity", "identity": "Sage"})
        self.ws.push({"type": "message", "content": "two"})
        await self._until(lambda: len(self.turns) == 2)
        self.ws.push({"type": "stop_streaming"})
        await self._until(lambda: self.turns[1]["done"])
        self.assertTrue(self.turns[1]["stopped"])
        self.assertFalse(self.turns[0]["done"], "Rowan was not the one that was stopped")

    async def test_ping_is_answered_mid_reply(self):
        self.ws.push({"type": "message", "content": "hello"})
        await self._until(lambda: len(self.turns) == 1)
        self.ws.push({"type": "ping"})
        await self._until(lambda: len(self._sent("pong")) == 1)

    async def test_disconnect_marks_running_reply_offline(self):
        self.ws.push({"type": "message", "content": "hello"})
        await self._until(lambda: len(self.turns) == 1)
        bridge = self.turns[0]["bridge"]
        self.ws.incoming.put_nowait(chat_api.WebSocketDisconnect())
        await asyncio.wait_for(self.server, 2)
        self.assertFalse(bridge.ws_alive)
        self.assertFalse(self.turns[0]["done"], "the reply finishes on its own and saves")


class MessageNamesItsIdentityTests(OneReaderTests):
    """A message names the identity and chat shown on the sender's screen.

    Every new socket starts on a default identity, and the app's re-sync
    (load_history, after the lost-stream backoff) can arrive a few seconds
    after a reconnect. A message sent in that gap used to go to the default
    identity. Now the identity and chat named in the message win.
    Inherits the one-reader tests so the old behaviour is re-proved here too.
    """

    async def test_gap_message_goes_to_the_named_identity(self):
        # Fresh socket, nothing synced yet: the gap after a reconnect.
        self.ws.push({"type": "message", "content": "Claude, look at this!",
                      "identity": "Claude", "conversation_id": "conv-claude"})
        await self._until(lambda: len(self.turns) == 1)
        self.assertEqual(self.turns[0]["identity"], "Claude")
        self.assertEqual(self.turns[0]["conversation"], "conv-claude")

    async def test_unnamed_message_still_uses_the_socket_identity(self):
        # Old clients (a cached page) keep today's behaviour.
        self.ws.push({"type": "switch_identity", "identity": "Sage"})
        self.ws.push({"type": "message", "content": "hello again"})
        await self._until(lambda: len(self.turns) == 1)
        self.assertEqual(self.turns[0]["identity"], "Sage")

    async def test_named_chat_is_used_only_if_that_identity_owns_it(self):
        self.ws.push({"type": "message", "content": "in my extra chat",
                      "identity": "Claude", "conversation_id": "conv-claude-extra"})
        await self._until(lambda: len(self.turns) == 1)
        self.assertEqual(self.turns[0]["conversation"], "conv-claude-extra")
        self.release["Claude"].set()
        await self._until(lambda: self.turns[0]["done"])
        # A stale screen names Avery's chat for Juniper: Juniper gets its own daily chat.
        self.owned["conv-avery-daily"] = "Avery"
        self.ws.push({"type": "message", "content": "for juniper",
                      "identity": "Juniper", "conversation_id": "conv-avery-daily"})
        await self._until(lambda: len(self.turns) == 2)
        self.assertEqual(self.turns[1]["identity"], "Juniper")
        self.assertEqual(self.turns[1]["conversation"], "conv-juniper")

    async def test_named_message_moves_the_socket_for_what_follows(self):
        self.ws.push({"type": "message", "content": "hi there",
                      "identity": "Claude", "conversation_id": "conv-claude"})
        await self._until(lambda: len(self.turns) == 1)
        self.assertEqual(self.turns[0]["identity"], "Claude")
        # An unnamed frame after it (an old cached page) follows it too.
        self.ws.push({"type": "message", "content": "one more thing"})
        await self._until(lambda: len(self.injected) == 1)
        self.assertEqual(self.injected[0]["to"], "Claude")


class ResolveNamedTargetTests(unittest.IsolatedAsyncioTestCase):
    async def _resolve(self, rows, identity, conv):
        import services.chat_session_ops as ops

        class _Db:
            def __init__(self):
                self.calls = []

            async def execute_fetchall(self, sql, params):
                self.calls.append((sql, params))
                return rows

        db = _Db()

        async def get_db():
            return db

        async def release_db(_):
            return None

        async def daily(identity):
            return f"daily-{identity.lower()}"

        with mock.patch.object(ops, "get_db", get_db), \
             mock.patch.object(ops, "release_db", release_db), \
             mock.patch.object(ops, "switch_identity_conversation", daily):
            return await ops.resolve_named_target(identity, conv), db

    async def test_owned_active_chat_is_kept_with_its_type(self):
        (conv, st), db = await self._resolve([("c1", "roleplay")], "Claude", "c1")
        self.assertEqual((conv, st), ("c1", "roleplay"))
        sql, params = db.calls[0]
        self.assertIn("lower(identity) = lower(?)", sql)
        self.assertIn("is_active = 1", sql)
        self.assertEqual(params, ("c1", "Claude"))

    async def test_someone_elses_or_dead_chat_falls_back_to_the_daily_chat(self):
        (conv, st), _ = await self._resolve([], "Claude", "someone-elses")
        self.assertEqual((conv, st), ("daily-claude", "chat"))

    async def test_no_chat_named_goes_to_the_daily_chat_without_a_query(self):
        (conv, st), db = await self._resolve([("x", "chat")], "Claude", None)
        self.assertEqual((conv, st), ("daily-claude", "chat"))
        self.assertEqual(db.calls, [])


if __name__ == "__main__":
    unittest.main()
