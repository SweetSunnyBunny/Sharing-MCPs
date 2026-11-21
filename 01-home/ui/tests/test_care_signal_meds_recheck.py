"""A meds care signal has to look at the box before it rings.

The PM check queues a timer with a ten-minute delay. If the owner ticks the
box inside that delay, the timer must not wake a companion to remind them
anyway, so the box is re-read at fire time. The queueing check also has to read
meds.json, because a hand-tick is written there and not to personal_timeline.
"""

import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import aiosqlite

import services.autowake as autowake
from config import TIMEZONE
from db.schema import init_db


def _local_day(moment: datetime) -> str:
    return moment.astimezone(ZoneInfo(TIMEZONE)).strftime("%Y-%m-%d")


class MedBoxTickedTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        patcher = patch.object(autowake, "RITUALS_DIR", self.dir)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _write(self, data):
        (self.dir / "meds.json").write_text(json.dumps(data), encoding="utf-8")

    def test_ticked_dose_reads_true(self):
        self._write({"2026-02-17": {"pm": {"taken": True, "time": "9:35p"}}})
        self.assertTrue(autowake._med_box_ticked("pm", "2026-02-17"))

    def test_other_dose_and_other_day_read_false(self):
        self._write({"2026-02-17": {"am": {"taken": True, "time": "7:40a"}}})
        self.assertFalse(autowake._med_box_ticked("pm", "2026-02-17"))
        self.assertFalse(autowake._med_box_ticked("am", "2026-02-16"))

    def test_untaken_entry_reads_false(self):
        self._write({"2026-02-17": {"pm": {"taken": False}}})
        self.assertFalse(autowake._med_box_ticked("pm", "2026-02-17"))

    def test_missing_or_corrupt_file_reads_false_so_the_nudge_still_rings(self):
        self.assertFalse(autowake._med_box_ticked("pm", "2026-02-17"))
        (self.dir / "meds.json").write_text("{not json", encoding="utf-8")
        self.assertFalse(autowake._med_box_ticked("pm", "2026-02-17"))


class AnsweredSignalTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        patcher = patch.object(autowake, "RITUALS_DIR", self.dir)
        patcher.start()
        self.addCleanup(patcher.stop)
        (self.dir / "meds.json").write_text(
            json.dumps({"2026-02-17": {"pm": {"taken": True, "time": "9:35p"}}}),
            encoding="utf-8",
        )

    def test_pm_signal_is_answered_on_the_day_it_was_due(self):
        # A late evening fire on the 17th is already the 18th in UTC.
        self.assertTrue(
            autowake._meds_signal_already_answered(
                autowake._PM_MEDS_CARE_CONTEXT, "2026-02-18T03:45:12.413207+00:00"
            )
        )

    def test_am_signal_is_not_answered_by_the_pm_tick(self):
        self.assertFalse(
            autowake._meds_signal_already_answered(
                autowake._AM_MEDS_CARE_CONTEXT, "2026-02-17T15:30:00+00:00"
            )
        )

    def test_other_timers_are_never_answered(self):
        self.assertFalse(
            autowake._meds_signal_already_answered(
                "[Care signal: low energy] whatever", "2026-02-18T03:45:12+00:00"
            )
        )
        self.assertFalse(
            autowake._meds_signal_already_answered(
                "Water the plants, my own reminder", "2026-02-18T03:45:12+00:00"
            )
        )

    def test_unreadable_fire_at_rings_rather_than_goes_quiet(self):
        self.assertFalse(
            autowake._meds_signal_already_answered(autowake._PM_MEDS_CARE_CONTEXT, "garbage")
        )


class FireTimeRecheckTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = await aiosqlite.connect(":memory:")
        await asyncio.wait_for(init_db(self.db), timeout=5)
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.now = datetime.now(timezone.utc)
        self.fire_at = (self.now - timedelta(minutes=1)).isoformat()

    async def asyncTearDown(self):
        await self.db.close()
        self._tmp.cleanup()

    async def _insert_running(self, context):
        cur = await self.db.execute(
            "INSERT INTO timers (identity, fire_at, fire_at_epoch, context, wake_session, "
            "status, created_at, created_at_epoch, retry_count) "
            "VALUES ('Avery', ?, ?, ?, 1, 'running', ?, ?, 0)",
            (
                self.fire_at,
                int(self.now.timestamp()) - 60,
                context,
                self.now.isoformat(),
                int(self.now.timestamp()),
            ),
        )
        await self.db.commit()
        return cur.lastrowid

    async def _fire(self, timer_id, context):
        row = (timer_id, "Avery", self.fire_at, context, 1, 0, 0)
        # acquire says "busy", so a timer that gets past the recheck stops there
        # without needing a whole wake session behind it.
        acquire = AsyncMock(return_value=False)
        with (
            patch.object(autowake, "RITUALS_DIR", self.dir),
            patch.object(autowake, "get_db", AsyncMock(return_value=self.db)),
            patch.object(autowake, "release_db", AsyncMock()),
            patch.object(autowake, "acquire_identity", acquire),
            patch.object(autowake, "_post_timer_busy_marker", AsyncMock(return_value=False)),
        ):
            await autowake.fire_due_timers([row])
        return acquire

    async def _status(self, timer_id):
        rows = await self.db.execute_fetchall(
            "SELECT status, fired_at FROM timers WHERE id = ?", (timer_id,)
        )
        return rows[0]

    async def test_ticked_box_cancels_the_timer_without_waking_anyone(self):
        (self.dir / "meds.json").write_text(
            json.dumps({_local_day(self.now - timedelta(minutes=1)): {"pm": {"taken": True}}}),
            encoding="utf-8",
        )
        context = autowake._PM_MEDS_CARE_CONTEXT
        timer_id = await self._insert_running(context)

        acquire = await self._fire(timer_id, context)

        acquire.assert_not_awaited()
        status, fired_at = await self._status(timer_id)
        self.assertEqual(status, "cancelled")
        self.assertTrue(fired_at)

    async def test_empty_box_still_goes_on_to_wake(self):
        (self.dir / "meds.json").write_text("{}", encoding="utf-8")
        context = autowake._PM_MEDS_CARE_CONTEXT
        timer_id = await self._insert_running(context)

        acquire = await self._fire(timer_id, context)

        acquire.assert_awaited_once()
        status, _ = await self._status(timer_id)
        self.assertEqual(status, "pending")


if __name__ == "__main__":
    unittest.main()
