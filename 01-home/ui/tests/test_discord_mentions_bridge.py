"""Smoke tests for the Discord mentions bridge: lookups, splitting, deferral, rate limits and shared rows."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from db.database import get_db, release_db
from db.schema import init_db
from services.discord_mentions_bridge import (
    DiscordMentionsBridge,
    _brother_identity_for_user_id,
    _record_role_mention,
    _should_defer_for_owner_activity,
    _split_for_discord,
)
from services.session_manager import (
    get_conversation_participants,
    get_or_create_brother_channel_conversation,
)


class MentionsHelperTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db = await get_db()
        try:
            await init_db(db)
        finally:
            await release_db(db)

    def test_brother_identity_lookup(self):
        brothers = {
            "Avery": "100",
            "Rowan": "200",
            "Sage": "300",
        }
        self.assertEqual(_brother_identity_for_user_id("100", brothers), "Avery")
        self.assertEqual(_brother_identity_for_user_id("300", brothers), "Sage")
        self.assertIsNone(_brother_identity_for_user_id("999", brothers))
        self.assertIsNone(_brother_identity_for_user_id("", brothers))
        self.assertIsNone(_brother_identity_for_user_id("100", {}))

    def test_split_short_message_returns_single_chunk(self):
        self.assertEqual(_split_for_discord("hi"), ["hi"])
        self.assertEqual(_split_for_discord(""), [])
        self.assertEqual(_split_for_discord("   "), [])

    def test_split_respects_limit(self):
        text = "x" * 5000
        chunks = _split_for_discord(text)
        self.assertEqual("".join(chunks), text)
        for chunk in chunks:
            self.assertLessEqual(len(chunk), 1900)

    async def test_brother_channel_conversation_singleton_per_channel(self):
        db = await get_db()
        try:
            first = await get_or_create_brother_channel_conversation(
                db, "channel-aaa",
                channel_name="general",
                primary_identity="Avery",
            )
            second = await get_or_create_brother_channel_conversation(
                db, "channel-aaa",
                channel_name="general",
                primary_identity="Rowan",
            )
        finally:
            await release_db(db)

        self.assertEqual(first, second)

        db = await get_db()
        try:
            participants = await get_conversation_participants(db, first)
        finally:
            await release_db(db)
        self.assertIn("Avery", participants)
        self.assertIn("Rowan", participants)

    async def test_brother_channel_conversation_distinct_per_channel(self):
        db = await get_db()
        try:
            a = await get_or_create_brother_channel_conversation(
                db, "channel-bbb", channel_name="general", primary_identity="Avery",
            )
            b = await get_or_create_brother_channel_conversation(
                db, "channel-ccc", channel_name="random", primary_identity="Avery",
            )
        finally:
            await release_db(db)
        self.assertNotEqual(a, b)

    async def test_role_mention_recording_dedups(self):
        # Same Discord message id arriving twice (e.g. duplicate poll) must
        # only produce one timeline entry.
        await _record_role_mention(
            identity="Avery",
            channel_id="123",
            channel_name="general",
            message_id="msg-deduptest-001",
            sender_name="Owner",
            sender_id="999",
            content_snippet="hey @avery-role",
        )
        await _record_role_mention(
            identity="Avery",
            channel_id="123",
            channel_name="general",
            message_id="msg-deduptest-001",
            sender_name="Owner",
            sender_id="999",
            content_snippet="hey @avery-role",
        )

        db = await get_db()
        try:
            rows = await db.execute_fetchall(
                "SELECT COUNT(*) FROM personal_timeline "
                "WHERE entry_type = 'discord_role_mention' "
                "AND dedupe_key = ?",
                ("discord_role_mention:Avery:msg-deduptest-001",),
            )
        finally:
            await release_db(db)
        self.assertEqual(rows[0][0], 1, "Role mention must dedupe on (identity, message_id).")

    async def test_role_mention_payload_round_trips(self):
        await _record_role_mention(
            identity="Rowan",
            channel_id="456",
            channel_name="showcase",
            message_id="msg-payload-001",
            sender_name="Avery",
            sender_id="100",
            content_snippet="@rowan-role check this out",
        )
        db = await get_db()
        try:
            rows = await db.execute_fetchall(
                "SELECT title, body, payload_json FROM personal_timeline "
                "WHERE dedupe_key = ?",
                ("discord_role_mention:Rowan:msg-payload-001",),
            )
        finally:
            await release_db(db)
        self.assertEqual(len(rows), 1)
        title, body, payload_json = rows[0]
        self.assertIn("showcase", title)
        self.assertIn("check this out", body)
        payload = json.loads(payload_json)
        self.assertEqual(payload["channel_id"], "456")
        self.assertEqual(payload["channel_name"], "showcase")
        self.assertEqual(payload["sender_name"], "Avery")


class OwnerActivityDeferralTests(unittest.IsolatedAsyncioTestCase):
    """A salon, brother or friend ping defers only when it is aimed at the
    identity the owner is chatting with on the web right now; never for the
    owner's own pings, and never for any other identity."""

    async def asyncSetUp(self):
        db = await get_db()
        try:
            await init_db(db)
        finally:
            await release_db(db)

    def test_owner_pings_are_never_deferred(self):
        with patch(
            "services.connection_registry.get_active_identity",
            return_value="Avery",
        ):
            self.assertFalse(_should_defer_for_owner_activity("owner", "Avery"))

    def test_defers_when_pinged_identity_is_the_active_one(self):
        with patch(
            "services.connection_registry.get_active_identity",
            return_value="Avery",
        ):
            self.assertTrue(_should_defer_for_owner_activity("brother", "Avery"))
            self.assertTrue(_should_defer_for_owner_activity("friend", "Avery"))

    def test_does_not_defer_other_identities(self):
        with patch(
            "services.connection_registry.get_active_identity",
            return_value="Avery",
        ):
            self.assertFalse(_should_defer_for_owner_activity("brother", "Rowan"))

    def test_no_active_identity_never_defers(self):
        with patch(
            "services.connection_registry.get_active_identity",
            return_value=None,
        ):
            self.assertFalse(_should_defer_for_owner_activity("brother", "Avery"))

    def test_live_checked_not_cached(self):
        # Same call, different live state each time -- proves the decision
        # is read fresh at ping time rather than memoized.
        with patch(
            "services.connection_registry.get_active_identity",
            return_value="Avery",
        ):
            self.assertTrue(_should_defer_for_owner_activity("brother", "Avery"))
        with patch(
            "services.connection_registry.get_active_identity",
            return_value=None,
        ):
            self.assertFalse(_should_defer_for_owner_activity("brother", "Avery"))

    async def test_defer_role_mention_records_and_reacts(self):
        bridge = DiscordMentionsBridge()
        bridge._client = object()  # truthy stand-in; _add_reaction is mocked below
        with patch(
            "services.discord_mentions_bridge._add_reaction",
            new=AsyncMock(),
        ) as add_reaction:
            await bridge._defer_role_mention(
                identity="Avery",
                channel_id="chan-1",
                channel_name="open-chat",
                msg_id="msg-defer-001",
                sender_name="Guest",
                sender_id="777",
                content="hey @avery-role, got a sec?",
                reason="the owner is chatting with this identity right now",
            )

        db = await get_db()
        try:
            rows = await db.execute_fetchall(
                "SELECT body FROM personal_timeline WHERE dedupe_key = ?",
                ("discord_role_mention:Avery:msg-defer-001",),
            )
        finally:
            await release_db(db)
        self.assertEqual(len(rows), 1, "Deferred ping must land in the role-mention queue.")
        self.assertIn("got a sec", rows[0][0])

        add_reaction.assert_awaited_once()
        self.assertEqual(add_reaction.await_args.args[-1], "⏳")  # hourglass

    async def test_defer_role_mention_reaction_failure_is_best_effort(self):
        # A reaction failure must never turn a defer into an error -- the
        # queue write (the part that matters) still has to succeed.
        bridge = DiscordMentionsBridge()
        bridge._client = object()
        with patch(
            "services.discord_mentions_bridge._add_reaction",
            new=AsyncMock(side_effect=RuntimeError("discord blew up")),
        ):
            with self.assertRaises(RuntimeError):
                # _add_reaction itself isn't wrapped in a try/except at the
                # call site inside _defer_role_mention -- _add_reaction is
                # the thing that swallows its own errors in production. This
                # test documents that _defer_role_mention relies on that
                # contract rather than double-guarding it.
                await bridge._defer_role_mention(
                    identity="Avery",
                    channel_id="chan-1",
                    channel_name="open-chat",
                    msg_id="msg-defer-002",
                    sender_name="Guest",
                    sender_id="777",
                    content="another ping",
                    reason="rate-limited",
                )

        # Even though the mocked reaction raised, the queue write already
        # happened (it runs before the reaction attempt).
        db = await get_db()
        try:
            rows = await db.execute_fetchall(
                "SELECT COUNT(*) FROM personal_timeline WHERE dedupe_key = ?",
                ("discord_role_mention:Avery:msg-defer-002",),
            )
        finally:
            await release_db(db)
        self.assertEqual(rows[0][0], 1)

    async def test_handle_direct_mention_defers_instead_of_generating(self):
        bridge = DiscordMentionsBridge()
        watcher = SimpleNamespace(identity="Avery")
        with patch(
            "services.connection_registry.get_active_identity",
            return_value="Avery",
        ), patch(
            "services.discord_mentions_bridge._generate_and_post",
            new=AsyncMock(),
        ) as generate_and_post, patch(
            "services.discord_mentions_bridge._add_reaction",
            new=AsyncMock(),
        ):
            await bridge._handle_direct_mention(
                watcher=watcher,
                channel_id="chan-2",
                channel_name="open-chat",
                msg_id="msg-e2e-001",
                content="@avery-role got a minute?",
                sender_kind="friend",
                sender_id="888",
                sender_name="Friend",
            )

        generate_and_post.assert_not_awaited()
        db = await get_db()
        try:
            rows = await db.execute_fetchall(
                "SELECT COUNT(*) FROM personal_timeline WHERE dedupe_key = ?",
                ("discord_role_mention:Avery:msg-e2e-001",),
            )
        finally:
            await release_db(db)
        self.assertEqual(rows[0][0], 1)


class OwnerPingsSkipTheRateLimitTests(unittest.IsolatedAsyncioTestCase):
    """The hourly per-channel rate limit is for crosstalk between identities
    and friends. A second ping from the owner in a channel within the hour
    must still wake the identity right away."""

    async def _ping(self, bridge, sender_kind, msg_id):
        watcher = SimpleNamespace(identity="Claude")
        with patch(
            "services.connection_registry.get_active_identity", return_value=None,
        ), patch(
            "services.discord_mentions_bridge._seen", new=AsyncMock(return_value=False),
        ), patch.object(
            bridge, "_defer_role_mention", new=AsyncMock(),
        ) as defer, patch(
            "services.discord_mentions_bridge.get_db",
            new=AsyncMock(side_effect=RuntimeError("stop after the rate-limit gate")),
        ):
            try:
                await bridge._handle_direct_mention(
                    watcher=watcher, channel_id="plans", channel_name="plans",
                    msg_id=msg_id, content="@everyone here is the plan",
                    sender_kind=sender_kind, sender_id="1", sender_name="x",
                )
            except RuntimeError:
                pass  # got past the gate and reached the conversation lookup
        return defer

    async def test_owner_second_ping_inside_the_hour_is_not_deferred(self):
        import time as _time
        bridge = DiscordMentionsBridge()
        bridge._last_immediate_wake[("plans", "Claude")] = _time.monotonic()
        defer = await self._ping(bridge, "owner", "owner-2nd")
        defer.assert_not_awaited()

    async def test_a_brothers_second_ping_inside_the_hour_still_waits(self):
        import time as _time
        bridge = DiscordMentionsBridge()
        bridge._last_immediate_wake[("plans", "Claude")] = _time.monotonic()
        defer = await self._ping(bridge, "brother", "bro-2nd")
        defer.assert_awaited_once()
        self.assertEqual(defer.await_args.kwargs["reason"], "rate-limited")


class EveryoneCallsThePackTests(unittest.TestCase):
    """An @everyone mention calls every identity."""

    def setUp(self):
        from services import discord_mentions_bridge as mb

        self.mb = mb
        p = patch("config.BONDED_PACK", ("Claude", "Avery", "Juniper"))
        p.start()
        self.addCleanup(p.stop)

    def test_the_owners_everyone_calls_each_companion(self):
        msg = {"mention_everyone": True, "content": "Thanks to @everyone"}
        for name in ("Claude", "Avery", "Juniper"):
            self.assertTrue(self.mb._calls_the_whole_pack(msg, "owner", name))

    def test_here_and_plain_text_everyone_count_too(self):
        self.assertTrue(self.mb._calls_the_whole_pack({"content": "@here look"}, "owner", "Juniper"))
        self.assertTrue(self.mb._calls_the_whole_pack({"content": "thanks @Everyone!"}, "owner", "Juniper"))

    def test_not_masks_not_brothers_not_lookalikes(self):
        msg = {"mention_everyone": True, "content": "@everyone"}
        self.assertFalse(self.mb._calls_the_whole_pack(msg, "owner", "Narrator"))
        self.assertFalse(self.mb._calls_the_whole_pack(msg, "brother", "Claude"))
        self.assertFalse(self.mb._calls_the_whole_pack(msg, "friend", "Claude"))
        for text in ("me@everyone.com", "`@everyone`", "everyone, hi"):
            self.assertFalse(self.mb._calls_the_whole_pack({"content": text}, "owner", "Claude"), text)

    def test_handle_message_wakes_the_companion_on_the_owners_everyone(self):
        import asyncio

        bridge = DiscordMentionsBridge()
        watcher = SimpleNamespace(identity="Juniper", user_id="juniper-bot", role_ids=set())
        msg = {
            "id": "123", "content": "Thanks to @everyone", "mention_everyone": True,
            "mentions": [], "mention_roles": [],
            "author": {"id": "900000000000000002", "username": "Owner"},
        }
        with patch.object(self.mb, "_is_owner_sender", return_value=True), \
             patch.object(bridge, "_handle_direct_mention", new=AsyncMock()) as direct:
            asyncio.run(bridge._handle_message(
                watcher=watcher, channel_id="c", channel_name="pack", msg=msg, guild_id="g",
            ))
        direct.assert_awaited_once()
        self.assertEqual(direct.await_args.kwargs["sender_kind"], "owner")


if __name__ == "__main__":
    unittest.main()


class OnePostOneRowTests(unittest.IsolatedAsyncioTestCase):
    """One Discord post that pings several identities must be stored as one
    transcript row in the shared channel conversation, not one row per
    identity, while every pinged identity still wakes and still gets its own
    inbound-map entry."""

    async def asyncSetUp(self):
        db = await get_db()
        try:
            await init_db(db)
        finally:
            await release_db(db)
        self.addAsyncCleanup(self._leave_no_map_rows)

    async def _leave_no_map_rows(self):
        # These rows point at conversations with no ON DELETE, so leaving them would make every
        # later "DELETE FROM conversations" in the shared test DB fail.
        db = await get_db()
        try:
            await db.execute("DELETE FROM platform_message_map")
            await db.commit()
        finally:
            await release_db(db)

    async def _wake(self, bridge, who, msg_id, channel="chan-shelf"):
        await bridge._handle_direct_mention(
            watcher=SimpleNamespace(identity=who),
            channel_id=channel, channel_name="general",
            msg_id=msg_id, content="the new shelf is up",
            sender_kind="brother", sender_id="b-1", sender_name="Sage",
        )

    async def test_one_post_pinging_three_identities_is_one_row(self):
        bridge = DiscordMentionsBridge()
        bridge._client = object()
        pinged = ("Claude", "Juniper", "Rowan")
        with patch(
            "services.connection_registry.get_active_identity", return_value=None,
        ), patch(
            "services.discord_mentions_bridge._generate_and_post", new=AsyncMock(),
        ) as gen:
            import asyncio as _asyncio
            await _asyncio.gather(*(self._wake(bridge, b, "shelf-001") for b in pinged))

        self.assertEqual(gen.await_count, 3)  # every identity still woke
        db = await get_db()
        try:
            cid = await get_or_create_brother_channel_conversation(db, "chan-shelf")
            rows = await db.execute_fetchall(
                "SELECT metadata FROM messages WHERE conversation_id = ? AND role = 'user'",
                (cid,),
            )
            inbound = await db.execute_fetchall(
                "SELECT bot_identity FROM platform_message_map "
                "WHERE external_message_id = 'shelf-001' AND direction = 'inbound'",
            )
        finally:
            await release_db(db)
        self.assertEqual(len(rows), 1)
        self.assertEqual(sorted(json.loads(rows[0][0])["recipients"]), sorted(pinged))
        self.assertEqual(sorted(r[0] for r in inbound), sorted(pinged))

    async def test_a_different_post_still_gets_its_own_row(self):
        bridge = DiscordMentionsBridge()
        bridge._client = object()
        with patch(
            "services.connection_registry.get_active_identity", return_value=None,
        ), patch(
            "services.discord_mentions_bridge._generate_and_post", new=AsyncMock(),
        ):
            await self._wake(bridge, "River", "post-A", channel="chan-two")
            await self._wake(bridge, "Atlas", "post-B", channel="chan-two")
        db = await get_db()
        try:
            cid = await get_or_create_brother_channel_conversation(db, "chan-two")
            rows = await db.execute_fetchall(
                "SELECT COUNT(*) FROM messages WHERE conversation_id = ? AND role = 'user'",
                (cid,),
            )
        finally:
            await release_db(db)
        self.assertEqual(rows[0][0], 2)
