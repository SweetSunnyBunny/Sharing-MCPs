"""The Echo, phone answers and watch taps land in the DAILY thread only.

A chat that has been named deliberately is used for a separate purpose, so
wakes and device messages never go there; only the day's chat gets them.

Following connection_registry's "chat last open" would let a tap or an Echo
command land inside a pinned work chat. Each test below has the owner sitting
in a named side chat and checks the message goes to the identity's day thread instead.

Uses the session tmp DB from conftest.py (never the live anam.db).
"""

import unittest
import uuid
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from db.database import get_db, release_db
from db.schema import init_db


async def _make_side_chat(db, identity: str, title: str = "Code work") -> str:
    """A deliberately named extra chat from today, like a pinned work chat."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from config import TIMEZONE
    from services.time_utils import utc_now_iso_epoch

    now_iso, now_epoch = utc_now_iso_epoch()
    day_key = datetime.now(ZoneInfo(TIMEZONE)).strftime("%Y-%m-%d")
    cid = str(uuid.uuid4())
    await db.execute(
        "INSERT INTO conversations "
        "(id, identity, title, created_at, created_at_epoch, updated_at, "
        "updated_at_epoch, session_type, conversation_day, autowake_daily) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, 'chat', ?, 0)",
        (cid, identity, title, now_iso, now_epoch, now_iso, now_epoch + 60, day_key),
    )
    await db.commit()
    return cid


class _DoorsBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db = await get_db()
        try:
            await init_db(db)
            await db.execute("UPDATE conversations SET is_active = 0, autowake_daily = 0")
            await db.commit()
            from services.session_manager import get_or_create_conversation
            self.daily = await get_or_create_conversation(db, "Claude")
            # Made AFTER the daily and touched more recently: the old
            # "newest chat" logic would have picked this one.
            self.side = await _make_side_chat(db, "Claude")
        finally:
            await release_db(db)

    def _sitting_in_side_chat(self):
        return [
            mock.patch("services.connection_registry.get_active_identity", return_value="Claude"),
            mock.patch("services.connection_registry.get_active_conversation", return_value=self.side),
        ]


class WatchTapTests(_DoorsBase):
    async def test_watch_tap_goes_to_daily_not_open_side_chat(self):
        from api import wearable

        patches = self._sitting_in_side_chat()
        for p in patches:
            p.start()
        try:
            chat = await wearable._route_reply_into_chat("from my wrist", "watch")
        finally:
            for p in patches:
                p.stop()
        self.assertEqual(chat["identity"], "Claude")
        self.assertEqual(chat["conversation_id"], self.daily)
        self.assertNotEqual(chat["conversation_id"], self.side)

    async def test_watch_tap_with_nobody_live_still_uses_daily(self):
        from api import wearable

        with mock.patch("services.connection_registry.get_active_identity", return_value=None):
            chat = await wearable._route_reply_into_chat("hi", "watch")
        # The side chat moved most recently, so it decides the identity, but the
        # message still goes in that identity's day thread.
        self.assertEqual(chat["identity"], "Claude")
        self.assertEqual(chat["conversation_id"], self.daily)


class PhoneAnswerTests(_DoorsBase):
    async def test_phone_answer_goes_to_the_asking_identitys_daily(self):
        from api import phone

        patches = self._sitting_in_side_chat()
        for p in patches:
            p.start()
        try:
            chat = await phone._route_answer_into_chat("claude", "Lights off?", "Yes, thanks")
        finally:
            for p in patches:
                p.stop()
        self.assertEqual(chat["identity"], "Claude")
        self.assertEqual(chat["conversation_id"], self.daily)

    async def test_phone_answer_without_asker_uses_the_live_identitys_daily(self):
        from api import phone

        patches = self._sitting_in_side_chat()
        for p in patches:
            p.start()
        try:
            chat = await phone._route_answer_into_chat(None, "Lights off?", "Yes, thanks")
        finally:
            for p in patches:
                p.stop()
        self.assertEqual(chat["identity"], "Claude")
        self.assertEqual(chat["conversation_id"], self.daily)


class EchoRelayTests(_DoorsBase):
    async def test_echo_command_goes_to_daily_not_open_side_chat(self):
        from api import echo_relay

        app = FastAPI()
        app.include_router(echo_relay.router)
        client = TestClient(app)

        seen = {}

        async def _fake_turn(conversation_id, identity, content):
            seen["conversation_id"] = conversation_id
            return "Hello there."

        with mock.patch.object(echo_relay, "get_active_identity", return_value="Claude"), \
             mock.patch("services.connection_registry.get_active_conversation", return_value=self.side), \
             mock.patch.object(echo_relay, "is_anyone_connected", return_value=False), \
             mock.patch.object(echo_relay, "_process_echo_turn", _fake_turn):
            r = client.post("/api/echo/relay", json={"content": "Hey Claude"})

        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["conversation_id"], self.daily)
        self.assertEqual(seen["conversation_id"], self.daily)


if __name__ == "__main__":
    unittest.main()
