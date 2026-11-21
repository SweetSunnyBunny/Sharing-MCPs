import asyncio
import unittest

import aiosqlite

from db.schema import init_db
from services.personal_state import (
    SHARED_PROFILE_IDENTITY,
    build_continuity_context,
    build_memory_retrieval_context,
    create_curated_memory,
    create_profile_fact,
    get_continuity_snapshot,
    get_memory_retrieval_snapshot,
    get_profile_snapshot,
    list_profile_facts,
    record_timeline_entry,
)
from services.session_manager import new_conversation, save_message


class PersonalStateTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = await aiosqlite.connect(":memory:")
        await init_db(self.db)

    async def asyncTearDown(self):
        await self.db.close()

    async def test_timeline_dedupe_updates_existing_entry(self):
        first_id = await record_timeline_entry(
            db=self.db,
            entry_type="wellness",
            title="Wellness updated",
            body="energy 3 of 10",
            dedupe_key="wellness:today",
            update_existing=True,
        )
        second_id = await record_timeline_entry(
            db=self.db,
            entry_type="wellness",
            title="Wellness updated",
            body="energy 6 of 10",
            dedupe_key="wellness:today",
            update_existing=True,
        )
        self.assertEqual(first_id, second_id)
        rows = await self.db.execute_fetchall(
            "SELECT body FROM personal_timeline WHERE id = ?",
            (first_id,),
        )
        self.assertEqual(rows[0][0], "energy 6 of 10")

    async def test_curated_memory_feeds_continuity(self):
        conv_id = await new_conversation(self.db, "Avery")
        msg_id = await save_message(
            self.db,
            conv_id,
            "assistant",
            "The owner keeps spare reading glasses in the kitchen drawer.",
            identity="Avery",
        )
        await record_timeline_entry(
            db=self.db,
            entry_type="status_update",
            title="Owner status: reading on the sofa",
            body="No plans tonight",
        )
        memory = await create_curated_memory(
            self.db,
            message_id=msg_id,
            memory_type="medical",
            summary="Spare reading glasses are in the kitchen drawer",
            detail="Handy when a label is hard to read.",
        )

        snapshot = await get_continuity_snapshot(self.db, identity="Avery")
        self.assertTrue(snapshot["headline"])
        self.assertEqual(snapshot["memories"][0]["id"], memory["id"])
        self.assertTrue(snapshot["profile"]["facts"])

        context = await build_continuity_context(self.db, identity="Avery")
        self.assertIn("Since last time", context)
        self.assertIn("Spare reading glasses are in the kitchen drawer", context)

    async def test_continuity_omits_current_operational_state_owned_by_live_hooks(self):
        conv_id = await new_conversation(self.db, "Avery")
        msg_id = await save_message(
            self.db,
            conv_id,
            "assistant",
            "The owner wants a reminder before the annual eye exam.",
            identity="Avery",
        )
        await record_timeline_entry(
            db=self.db,
            entry_type="task",
            title="Task added: renew the library card",
            body="Due next month",
        )
        await record_timeline_entry(
            db=self.db,
            entry_type="wellness",
            title="Wellness updated",
            body="energy 4 of 10",
        )
        await create_curated_memory(
            self.db,
            message_id=msg_id,
            memory_type="insight",
            summary="Lists on paper get finished more often",
        )
        await create_curated_memory(
            self.db,
            message_id=msg_id,
            memory_type="medical",
            summary="The annual eye exam is booked each spring",
        )

        snapshot = await get_continuity_snapshot(self.db, identity="Avery")
        self.assertNotIn(
            "Wellness updated",
            [entry["title"] for entry in snapshot["timeline"]],
        )
        self.assertIn(
            "Task added: renew the library card",
            [entry["title"] for entry in snapshot["timeline"]],
        )
        self.assertEqual(snapshot["memories"][0]["memory_type"], "medical")

    async def test_curated_memory_auto_promotes_into_profile(self):
        conv_id = await new_conversation(self.db, "Avery")
        msg_id = await save_message(
            self.db,
            conv_id,
            "assistant",
            "The owner asked for a nudge to refill the water bottle at lunch.",
            identity="Avery",
        )

        memory = await create_curated_memory(
            self.db,
            message_id=msg_id,
            memory_type="medical",
            summary="A lunchtime nudge to refill the water bottle",
        )

        facts = await list_profile_facts(self.db, identity="Avery", limit=10)
        self.assertTrue(facts)
        self.assertEqual(facts[0]["source_memory_id"], memory["id"])
        self.assertEqual(memory["profile_fact_id"], facts[0]["id"])

    async def test_retrieval_prefers_profile_fact_matches(self):
        await create_profile_fact(
            self.db,
            identity="Avery",
            category="boundary",
            summary="Prefers a short check-in over a long one",
            detail="Especially on busy workdays.",
            confidence="certain",
            freshness="durable",
        )
        await record_timeline_entry(
            db=self.db,
            entry_type="task",
            title="Task added: return the library books",
        )

        snapshot = await get_memory_retrieval_snapshot(
            self.db,
            identity="Avery",
            query="How long should a check-in be on a busy workday?",
            limit=5,
        )
        self.assertTrue(snapshot["results"])
        self.assertEqual(snapshot["results"][0]["source"], "profile_fact")
        self.assertIn("short check-in", snapshot["results"][0]["summary"])

        context = await build_memory_retrieval_context(
            self.db,
            identity="Avery",
            query="How long should a check-in be on a busy workday?",
        )
        self.assertIn("What you know that matters here", context)

    async def test_retrieval_does_not_inject_unrelated_high_priority_state(self):
        await record_timeline_entry(
            db=self.db,
            entry_type="meds",
            title="Morning vitamins taken",
        )
        await record_timeline_entry(
            db=self.db,
            entry_type="wellness",
            title="Wellness noted after lunch",
            body="energy 5 of 10",
        )

        snapshot = await get_memory_retrieval_snapshot(
            self.db,
            identity="Avery",
            query="Check the imported contact list for duplicates",
            limit=5,
        )

        self.assertEqual(snapshot["results"], [])
        self.assertEqual(
            await build_memory_retrieval_context(
                self.db,
                identity="Avery",
                query="Check the imported contact list for duplicates",
            ),
            "",
        )

    async def test_profile_snapshot_surfaces_high_signal_categories(self):
        await create_profile_fact(
            self.db,
            identity="Avery",
            category="routine",
            summary="Prefers to start the day with a walk",
        )
        await create_profile_fact(
            self.db,
            identity="Avery",
            category="medical",
            summary="A skipped lunch can make the afternoon harder",
            confidence="certain",
        )

        snapshot = await get_profile_snapshot(self.db, identity="Avery", limit=5)
        self.assertEqual(snapshot["highlights"][0]["category"], "medical")

    async def test_profile_snapshot_includes_shared_core_and_identity_lens(self):
        await create_profile_fact(
            self.db,
            identity=SHARED_PROFILE_IDENTITY,
            category="routine",
            summary="Weekends usually start late",
        )
        await create_profile_fact(
            self.db,
            identity="Avery",
            category="relationship",
            summary="Avery keeps the reading list",
        )

        snapshot = await get_profile_snapshot(self.db, identity="Avery", limit=10)
        self.assertTrue(snapshot["shared_facts"])
        self.assertTrue(snapshot["identity_facts"])
        self.assertEqual(snapshot["shared_facts"][0]["identity"], SHARED_PROFILE_IDENTITY)
        self.assertEqual(snapshot["identity_facts"][0]["identity"], "Avery")

    async def test_retrieval_can_use_shared_core_facts(self):
        await create_profile_fact(
            self.db,
            identity=SHARED_PROFILE_IDENTITY,
            category="routine",
            summary="A morning walk works best before nine",
            confidence="certain",
        )

        snapshot = await get_memory_retrieval_snapshot(
            self.db,
            identity="Avery",
            query="When is the best time for a morning walk?",
            limit=5,
        )
        self.assertTrue(snapshot["results"])
        self.assertEqual(snapshot["results"][0]["scope"], "shared")

    async def test_retrieval_collapses_a_contained_duplicate_and_backfills(self):
        """A memory contained inside a longer one is dropped and the freed slot is backfilled."""
        long_tail = (
            "PENDING UPGRADE: the search index and the stored settings were "
            "built by different versions, so both have to be rebuilt together "
            "or the next search quietly returns nothing useful."
        )
        for summary in (
            "Two notes from the review share one cause. " + long_tail,   # the superset
            long_tail,                                              # the contained twin
            "She likes the window open while she reads.",
            "The recycling goes out on Thursday evenings.",
            "Biscuit the dog naps by the back door after lunch.",
            "The library sends a reminder two days before a book is due.",
        ):
            await create_profile_fact(
                self.db, identity="Avery", category="routine",
                summary=summary, confidence="certain",
            )

        snapshot = await get_memory_retrieval_snapshot(
            self.db, identity="Avery", limit=5,
        )
        summaries = [r["summary"] for r in snapshot["results"]]
        self.assertNotIn(long_tail, summaries,
                         "the contained twin should not get its own slot")
        self.assertEqual(len(summaries), 5,
                         "the freed slot must BACKFILL, not shrink the window")
        self.assertEqual(len(set(summaries)), 5)

    async def test_retrieval_does_not_swallow_two_memories_that_share_a_phrase(self):
        """Two different memories that share a long phrase must both survive the dedupe."""
        shared = ("she likes a short summary first and the details after, so "
                  "lead with the answer and keep the rest below it")
        a = shared + " -- noted after the quarterly planning call."
        b = shared + " -- noted again when the budget draft came back, a second time."
        for summary in (a, b, "Biscuit the dog naps by the back door."):
            await create_profile_fact(
                self.db, identity="Avery", category="routine",
                summary=summary, confidence="certain",
            )
        snapshot = await get_memory_retrieval_snapshot(
            self.db, identity="Avery", limit=5,
        )
        summaries = [r["summary"] for r in snapshot["results"]]
        self.assertIn(a, summaries)
        self.assertIn(b, summaries, "a shared phrase is not a duplicate")
