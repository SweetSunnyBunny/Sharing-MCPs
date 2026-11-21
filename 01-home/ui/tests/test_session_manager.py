import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import aiosqlite

from config import TIMEZONE
from db.schema import init_db
from services.session_manager import (
    get_or_create_conversation,
    get_provider_session_id_from_db,
    get_session_id_from_db,
    new_conversation,
    update_conversation_session,
    update_provider_session,
)


class SessionManagerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = await aiosqlite.connect(":memory:")
        await init_db(self.db)

    async def asyncTearDown(self):
        await self.db.close()

    def _day_parts(self, offset_days: int = 0) -> tuple[str, str, int]:
        dt = datetime.now(ZoneInfo(TIMEZONE)) + timedelta(days=offset_days)
        return dt.isoformat(), dt.strftime("%Y-%m-%d"), int(dt.timestamp())

    async def test_provider_sessions_do_not_overwrite_claude_resume_id(self):
        now_iso, today, now_epoch = self._day_parts()
        await self.db.execute(
            "INSERT INTO conversations "
            "(id, identity, title, created_at, created_at_epoch, updated_at, "
            "updated_at_epoch, session_type, conversation_day) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "provider-conv", "Avery", "Switch test", now_iso, now_epoch,
                now_iso, now_epoch, "chat", today,
            ),
        )
        await self.db.commit()

        await update_conversation_session(self.db, "provider-conv", "claude-session")
        await update_provider_session(
            self.db, "provider-conv", "codex", "codex-thread"
        )

        self.assertEqual(
            await get_session_id_from_db(self.db, "provider-conv"),
            "claude-session",
        )
        self.assertEqual(
            await get_provider_session_id_from_db(
                self.db, "provider-conv", "codex"
            ),
            "codex-thread",
        )

        await update_provider_session(self.db, "provider-conv", "codex", "")
        self.assertIsNone(
            await get_provider_session_id_from_db(
                self.db, "provider-conv", "codex"
            )
        )
        self.assertEqual(
            await get_session_id_from_db(self.db, "provider-conv"),
            "claude-session",
        )

    async def test_get_or_create_conversation_unifies_autowake_and_interactive(self):
        """After unification, an autowake-created daily thread MUST be
        returned by the default `get_or_create_conversation` path so the
        next interactive turn joins it instead of forking a new thread."""
        today_iso, today_day, today_epoch = self._day_parts()
        # Legacy interactive thread without conversation_day (older).
        await self.db.execute(
            "INSERT INTO conversations "
            "(id, identity, title, created_at, created_at_epoch, updated_at, updated_at_epoch, session_type, autowake_daily, conversation_day) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "chat-conv",
                "Avery",
                "Chat with Avery",
                today_iso,
                today_epoch,
                today_iso,
                today_epoch + 5,
                "chat",
                0,
                None,
            ),
        )
        # Newer autowake thread WITH conversation_day. Under the unified
        # model this is the canonical daily thread for today and must win.
        await self.db.execute(
            "INSERT INTO conversations "
            "(id, identity, title, created_at, created_at_epoch, updated_at, updated_at_epoch, session_type, autowake_daily, conversation_day) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "autowake-conv",
                "Avery",
                f"Avery - {today_day}",
                today_iso,
                today_epoch + 100,
                today_iso,
                today_epoch + 105,
                "chat",
                1,
                today_day,
            ),
        )
        await self.db.commit()

        conversation_id = await get_or_create_conversation(self.db, "Avery")

        # Was previously asserted as "chat-conv" (split behavior). After
        # unification the autowake thread is the canonical daily and wins.
        self.assertEqual(conversation_id, "autowake-conv")

    async def test_get_or_create_conversation_can_include_autowake_daily_threads(self):
        today_iso, today_day, today_epoch = self._day_parts()
        await self.db.execute(
            "INSERT INTO conversations "
            "(id, identity, title, created_at, created_at_epoch, updated_at, updated_at_epoch, session_type, autowake_daily, conversation_day) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "autowake-conv",
                "Avery",
                f"Avery - {today_day}",
                today_iso,
                today_epoch,
                today_iso,
                today_epoch + 5,
                "chat",
                1,
                today_day,
            ),
        )
        await self.db.commit()

        conversation_id = await get_or_create_conversation(
            self.db,
            "Avery",
            include_autowake_daily=True,
        )

        self.assertEqual(conversation_id, "autowake-conv")

    async def _insert_chat(self, cid, title, *, daily, epoch, day, active=1, metadata=None):
        iso = datetime.fromtimestamp(epoch, ZoneInfo(TIMEZONE)).isoformat()
        await self.db.execute(
            "INSERT INTO conversations "
            "(id, identity, title, created_at, created_at_epoch, updated_at, updated_at_epoch, "
            "session_type, autowake_daily, conversation_day, is_active, metadata) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'chat', ?, ?, ?, ?)",
            (cid, "Claude", title, iso, epoch, iso, epoch, daily, day, active, metadata),
        )
        await self.db.commit()

    async def test_pinned_work_chat_never_becomes_the_main_chat(self):
        """A pinned or work conversation never becomes the main chat for a day.
        Setup: the daily thread, plus a "+" chat renamed "Tax forms" and pinned,
        where the owner is typing right now."""
        from services.session_manager import save_message
        _, today, epoch = self._day_parts()
        day_title = datetime.now(ZoneInfo(TIMEZONE)).strftime("%B %d, %Y")
        await self._insert_chat("daily", f"Claude - {day_title}", daily=1, epoch=epoch - 3600, day=today)
        await save_message(self.db, "daily", "user", "good morning")
        await self._insert_chat(
            "side-chat", "Tax forms", daily=0, epoch=epoch - 600, day=today,
            metadata='{"pinned": true}',
        )
        await save_message(self.db, "side-chat", "user", "which box is line 12 on?")

        # No chat in hand (an autowake, a Discord ping, opening Claude fresh):
        # the daily thread, even though the side chat has the newest message.
        self.assertEqual(await get_or_create_conversation(self.db, "Claude"), "daily")
        # The owner is sitting in the side chat, so a message sent there stays there.
        self.assertEqual(
            await get_or_create_conversation(self.db, "Claude", "side-chat"), "side-chat",
        )

    async def test_renamed_daily_thread_is_still_the_main_chat(self):
        _, today, epoch = self._day_parts()
        await self._insert_chat("daily", "Errands and lists", daily=1, epoch=epoch - 3600, day=today)
        await self._insert_chat("extra", "Something else", daily=0, epoch=epoch, day=today)
        self.assertEqual(await get_or_create_conversation(self.db, "Claude"), "daily")

    async def test_unmarked_chat_with_the_daily_name_is_adopted_not_doubled(self):
        """A '+' pressed first thing used to take the plain daily name with no
        mark. That chat IS the daily by name, so mark it, no twin thread."""
        _, today, epoch = self._day_parts()
        day_title = datetime.now(ZoneInfo(TIMEZONE)).strftime("%B %d, %Y")
        await self._insert_chat("named", f"Claude - {day_title}", daily=0, epoch=epoch, day=today)
        self.assertEqual(await get_or_create_conversation(self.db, "Claude"), "named")
        rows = await self.db.execute_fetchall(
            "SELECT autowake_daily FROM conversations WHERE id = 'named'")
        self.assertEqual(rows[0][0], 1)
        self.assertEqual(await get_or_create_conversation(self.db, "Claude"), "named")

    async def test_deleted_daily_thread_gets_a_fresh_daily_not_an_extra(self):
        _, today, epoch = self._day_parts()
        day_title = datetime.now(ZoneInfo(TIMEZONE)).strftime("%B %d, %Y")
        await self._insert_chat("gone", f"Claude - {day_title}", daily=1, epoch=epoch - 3600,
                                day=today, active=0)
        await self._insert_chat("extra", "Tax forms", daily=0, epoch=epoch, day=today)

        fresh = await get_or_create_conversation(self.db, "Claude")

        self.assertNotIn(fresh, ("gone", "extra"))
        rows = await self.db.execute_fetchall(
            "SELECT title, autowake_daily, is_active FROM conversations WHERE id = ?", (fresh,))
        self.assertEqual(rows[0], (f"Claude - {day_title}", 1, 1))
        # The deleted thread stays deleted; it only gave up the day's mark.
        rows = await self.db.execute_fetchall(
            "SELECT is_active, autowake_daily FROM conversations WHERE id = 'gone'")
        self.assertEqual(rows[0], (0, 0))
        self.assertEqual(await get_or_create_conversation(self.db, "Claude"), fresh)

    async def test_extra_chats_alone_do_not_become_the_daily(self):
        """Two of today's chats, neither of them the daily thread (the old
        rule handed the day to the newer one). Now a real daily is made."""
        today_iso, today_day, today_epoch = self._day_parts()
        await self.db.execute(
            "INSERT INTO conversations "
            "(id, identity, title, created_at, created_at_epoch, updated_at, updated_at_epoch, session_type, autowake_daily, conversation_day) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "older-chat",
                "Avery",
                "Avery - older",
                today_iso,
                today_epoch,
                today_iso,
                today_epoch + 5,
                "chat",
                0,
                today_day,
            ),
        )
        await self.db.execute(
            "INSERT INTO conversations "
            "(id, identity, title, created_at, created_at_epoch, updated_at, updated_at_epoch, session_type, autowake_daily, conversation_day) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "newer-chat",
                "Avery",
                "Avery - newer",
                today_iso,
                today_epoch + 100,
                today_iso,
                today_epoch + 105,
                "chat",
                0,
                today_day,
            ),
        )
        await self.db.commit()

        conversation_id = await get_or_create_conversation(self.db, "Avery")

        self.assertNotIn(conversation_id, ("older-chat", "newer-chat"))
        day_title = datetime.now(ZoneInfo(TIMEZONE)).strftime("%B %d, %Y")
        rows = await self.db.execute_fetchall(
            "SELECT title, autowake_daily FROM conversations WHERE id = ?",
            (conversation_id,),
        )
        self.assertEqual(rows[0], (f"Avery - {day_title}", 1))

    async def test_get_or_create_conversation_does_not_relabel_yesterday_as_today(self):
        yesterday_iso, yesterday_day, yesterday_epoch = self._day_parts(-1)
        await self.db.execute(
            "INSERT INTO conversations "
            "(id, identity, title, created_at, created_at_epoch, updated_at, updated_at_epoch, session_type, autowake_daily, conversation_day) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "yesterday-chat",
                "Avery",
                f"Avery - {yesterday_day}",
                yesterday_iso,
                yesterday_epoch,
                yesterday_iso,
                yesterday_epoch + 5,
                "chat",
                0,
                yesterday_day,
            ),
        )
        await self.db.commit()

        conversation_id = await get_or_create_conversation(self.db, "Avery")

        self.assertNotEqual(conversation_id, "yesterday-chat")
        rows = await self.db.execute_fetchall(
            "SELECT title, conversation_day FROM conversations WHERE id = ?",
            ("yesterday-chat",),
        )
        self.assertEqual(rows[0], (f"Avery - {yesterday_day}", yesterday_day))

    async def test_get_or_create_conversation_does_not_adopt_previous_day_legacy_chat(self):
        yesterday_iso, _, yesterday_epoch = self._day_parts(-1)
        await self.db.execute(
            "INSERT INTO conversations "
            "(id, identity, title, created_at, created_at_epoch, updated_at, updated_at_epoch, session_type, autowake_daily, conversation_day) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "legacy-yesterday",
                "Avery",
                "Chat with Avery",
                yesterday_iso,
                yesterday_epoch,
                yesterday_iso,
                yesterday_epoch + 5,
                "chat",
                0,
                None,
            ),
        )
        await self.db.commit()

        conversation_id = await get_or_create_conversation(self.db, "Avery")

        self.assertNotEqual(conversation_id, "legacy-yesterday")
        rows = await self.db.execute_fetchall(
            "SELECT title, conversation_day FROM conversations WHERE id = ?",
            ("legacy-yesterday",),
        )
        self.assertEqual(rows[0], ("Chat with Avery", None))

    async def test_new_conversation_keeps_same_day_thread_visible_and_numbers_title(self):
        today_iso, today_day, today_epoch = self._day_parts()
        yesterday_iso, yesterday_day, yesterday_epoch = self._day_parts(-1)
        await self.db.execute(
            "INSERT INTO conversations "
            "(id, identity, title, created_at, created_at_epoch, updated_at, updated_at_epoch, session_type, autowake_daily, conversation_day) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "existing-chat",
                "Avery",
                "Avery - existing",
                today_iso,
                today_epoch,
                today_iso,
                today_epoch + 5,
                "chat",
                0,
                today_day,
            ),
        )
        await self.db.execute(
            "INSERT INTO conversations "
            "(id, identity, title, created_at, created_at_epoch, updated_at, updated_at_epoch, session_type, autowake_daily, conversation_day) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "yesterday-chat",
                "Avery",
                "Avery - yesterday",
                yesterday_iso,
                yesterday_epoch,
                yesterday_iso,
                yesterday_epoch + 5,
                "chat",
                0,
                yesterday_day,
            ),
        )
        await self.db.commit()

        new_id = await new_conversation(self.db, "Avery")

        self.assertNotEqual(new_id, "existing-chat")
        rows = await self.db.execute_fetchall(
            "SELECT id, is_active FROM conversations WHERE identity = ? AND session_type = 'chat' ORDER BY created_at_epoch ASC",
            ("Avery",),
        )
        self.assertEqual(rows[0], ("yesterday-chat", 1))
        # "+" must never hide today's earlier thread (is_active = 0 is delete).
        self.assertEqual(rows[1], ("existing-chat", 1))
        self.assertEqual(rows[2][0], new_id)
        self.assertEqual(rows[2][1], 1)

        day_title = datetime.now(ZoneInfo(TIMEZONE)).strftime("%B %d, %Y")
        title = (await self.db.execute_fetchall(
            "SELECT title FROM conversations WHERE id = ?", (new_id,)))[0][0]
        self.assertEqual(title, f"Avery - {day_title} (1)")

        # A third "+" the same day takes the next free number.
        third_id = await new_conversation(self.db, "Avery")
        title = (await self.db.execute_fetchall(
            "SELECT title FROM conversations WHERE id = ?", (third_id,)))[0][0]
        self.assertEqual(title, f"Avery - {day_title} (2)")

        # "+" chats are extra chats: neither takes the day. With no daily
        # thread yet, a real one is made under the plain dated name.
        daily = await get_or_create_conversation(self.db, "Avery")
        self.assertNotIn(daily, (new_id, third_id, "existing-chat"))
        title = (await self.db.execute_fetchall(
            "SELECT title FROM conversations WHERE id = ?", (daily,)))[0][0]
        self.assertEqual(title, f"Avery - {day_title}")

    async def test_plus_before_the_daily_exists_is_numbered_and_extra(self):
        """The plain dated name belongs to the daily thread, so even the first
        '+' of the day is "(1)" and the daily is made separately."""
        day_title = datetime.now(ZoneInfo(TIMEZONE)).strftime("%B %d, %Y")
        plus_id = await new_conversation(self.db, "Avery")
        rows = await self.db.execute_fetchall(
            "SELECT title, autowake_daily FROM conversations WHERE id = ?", (plus_id,))
        self.assertEqual(rows[0], (f"Avery - {day_title} (1)", 0))

        daily = await get_or_create_conversation(self.db, "Avery")
        self.assertNotEqual(daily, plus_id)
        rows = await self.db.execute_fetchall(
            "SELECT title, autowake_daily FROM conversations WHERE id = ?", (daily,))
        self.assertEqual(rows[0], (f"Avery - {day_title}", 1))

    async def test_new_conversation_leaves_legacy_and_yesterday_threads_visible(self):
        today_iso, _, today_epoch = self._day_parts()
        yesterday_iso, yesterday_day, yesterday_epoch = self._day_parts(-1)
        await self.db.execute(
            "INSERT INTO conversations "
            "(id, identity, title, created_at, created_at_epoch, updated_at, updated_at_epoch, session_type, autowake_daily, conversation_day) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "legacy-today",
                "Avery",
                "Chat with Avery",
                today_iso,
                today_epoch,
                today_iso,
                today_epoch + 5,
                "chat",
                0,
                None,
            ),
        )
        await self.db.execute(
            "INSERT INTO conversations "
            "(id, identity, title, created_at, created_at_epoch, updated_at, updated_at_epoch, session_type, autowake_daily, conversation_day) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "dated-yesterday",
                "Avery",
                f"Avery - {yesterday_day}",
                yesterday_iso,
                yesterday_epoch,
                yesterday_iso,
                yesterday_epoch + 5,
                "chat",
                0,
                yesterday_day,
            ),
        )
        await self.db.commit()

        new_id = await new_conversation(self.db, "Avery")

        rows = await self.db.execute_fetchall(
            "SELECT id, is_active FROM conversations WHERE identity = ? ORDER BY created_at_epoch ASC",
            ("Avery",),
        )
        active = dict(rows)
        self.assertEqual(len(active), 3)
        self.assertEqual(active["dated-yesterday"], 1)
        self.assertEqual(active["legacy-today"], 1)
        self.assertEqual(active[new_id], 1)
