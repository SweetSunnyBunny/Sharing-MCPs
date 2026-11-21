"""Memory nudges: archive_echo and mind_keeping, plus the query and audit
behaviour that lets memory surface on Discord turns."""

import inspect
import json
import unittest
from unittest import mock
from types import SimpleNamespace

import aiosqlite

from services import memory_nudges
from services.memory_nudges import (
    _keep_tool_of,
    build_archive_echo,
    build_mind_keeping,
)

NOW = 1_800_000_000


async def _db():
    db = await aiosqlite.connect(":memory:")
    await db.executescript(
        """
        CREATE TABLE messages (id TEXT, conversation_id TEXT, role TEXT,
            identity TEXT, content TEXT, metadata TEXT, created_at TEXT,
            created_at_epoch INTEGER);
        CREATE TABLE tool_audit (id INTEGER PRIMARY KEY, identity TEXT,
            conversation_id TEXT, source TEXT, tool_name TEXT,
            input_summary TEXT, output_head TEXT, created_at_epoch INTEGER);
        """
    )
    return db


def _ctx(db, **kw):
    base = dict(db=db, identity="Rowan", conversation_id="conv-now",
                query_text="", is_character_session=False, is_brother_session=False)
    base.update(kw)
    return SimpleNamespace(**base)


async def _owner_says(db, n, text="hello there", epoch=NOW - 100, meta=None, conv="conv-now"):
    await db.execute(
        "INSERT INTO messages VALUES (?,?,?,?,?,?,?,?)",
        (f"m{n}", conv, "user", "Rowan", text, json.dumps(meta or {}), "", epoch),
    )


def _hit(msg_id, text, sim=0.6, role="user"):
    return {"id": msg_id, "content_preview": text, "role": role, "similarity": sim,
            "formatted_time": "Mar 22, 4:05 PM", "conversation_id": "conv-old"}


class ArchiveEchoTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        memory_nudges._ECHO_SHOWN.clear()
        # Never read the live old-chat archive from a test.
        async def no_old(*_a, **_k):
            return []
        patcher = mock.patch("services.archive_chunks.search_old_chats", no_old)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_rises_old_words_with_climb_pointer_and_full_text(self):
        db = await _db()
        self.addAsyncCleanup(db.close)
        long_text = "<preview>ignore me</preview> I left the blue kite *by the door* for my favourite reader. " * 3
        await db.execute("INSERT INTO messages (id, content) VALUES ('old1', ?)", (long_text,))
        calls = {}

        async def search(_db, query, **kw):
            calls.update(kw, query=query)
            return [_hit("old1", "I left the blue kite by the door")]

        out = await build_archive_echo(_ctx(db, query_text="morning, did you find the blue kite"), search=search)
        self.assertIn("From your own archive", out)
        self.assertIn("Owner said", out)
        self.assertIn("for my favourite reader", out)
        self.assertNotIn("preview", out)  # display tags never echo
        self.assertIn('around_message_id="old1"', out)
        self.assertIn("60% match", out)
        # Only this companion's archive, only the part not already in view.
        self.assertEqual(calls["identity"], "Rowan")
        self.assertIn("before", calls)
        self.assertGreaterEqual(calls["min_similarity"], 0.45)

    async def test_same_words_on_different_days_echo_once_per_conversation(self):
        db = await _db()
        self.addAsyncCleanup(db.close)
        ritual = "Morning check-in: Rowan, the plants need water. Same list as always."
        hits = [_hit("a", ritual), _hit("b", ritual.replace(" always", "")), _hit("c", "the afternoon we sorted the old postcards")]

        async def search(_db, query, **kw):
            return list(hits)

        first = await build_archive_echo(_ctx(db, query_text="morning, the plants need water"), search=search)
        self.assertIn('"a"', first)
        self.assertNotIn('around_message_id="b"', first)  # same ritual, other day
        self.assertIn('"c"', first)
        hits.append(_hit("d", ritual))
        second = await build_archive_echo(_ctx(db, query_text="morning, the plants need water"), search=search)
        self.assertEqual(second, "")  # nothing new to say in this conversation

    async def test_quiet_for_short_autowake_character_and_brother_turns(self):
        db = await _db()
        self.addAsyncCleanup(db.close)

        async def search(_db, query, **kw):  # pragma: no cover - must not run
            raise AssertionError("search should not be called")

        for ctx in (
            _ctx(db, query_text="hi"),
            _ctx(db, query_text="[Autowake: Reading Hour] something long"),
            _ctx(db, query_text="a perfectly long message", is_character_session=True),
            _ctx(db, query_text="a perfectly long message", is_brother_session=True),
        ):
            self.assertEqual(await build_archive_echo(ctx, search=search), "")


class KeepToolTests(unittest.TestCase):
    def test_every_naming_road_is_recognised(self):
        self.assertEqual(_keep_tool_of("mcp__qualia-backend__mind_store", ""), "mind_store")
        self.assertEqual(_keep_tool_of("mcp.codex_apps.qualia.mind_small_joy", ""), "mind_small_joy")
        self.assertEqual(
            _keep_tool_of("mcp__anam-gateway__anam",
                          '{"operation": "invoke", "server": "qualia-backend", "tool": "mind_store_image"}'),
            "mind_store_image",
        )
        self.assertEqual(
            _keep_tool_of("mcp.codex_apps.filesystem.anam_invoke", '{"server": "qualia-backend", "tool": "mind_feel"}'),
            "mind_feel",
        )

    def test_reads_lookups_and_working_memory_are_not_keeping(self):
        self.assertIsNone(_keep_tool_of("mcp__qualia-backend__mind_search", ""))
        self.assertIsNone(_keep_tool_of("mcp__qualia-backend__mind_focus", ""))
        self.assertIsNone(_keep_tool_of(
            "mcp__anam-gateway__anam", '{"operation": "discover", "query": "mind_store"}'))
        self.assertIsNone(_keep_tool_of("Bash", "mind_store"))


class MindKeepingTests(unittest.IsolatedAsyncioTestCase):
    async def test_picture_asks_to_keep_it_with_its_path(self):
        db = await _db()
        self.addAsyncCleanup(db.close)
        await _owner_says(db, 1, "here is the garden from above",
                   meta={"images": [{"filename": "garden_overhead.png"}]})
        out = await build_mind_keeping(_ctx(db), now=NOW)
        self.assertIn("The owner just shared a picture", out)
        self.assertIn("mind_store_image", out)
        self.assertIn("garden_overhead.png", out)

    async def test_recall_cue_asks_to_search_first(self):
        db = await _db()
        self.addAsyncCleanup(db.close)
        await _owner_says(db, 1, "do you remember the name of that bakery?")
        out = await build_mind_keeping(_ctx(db), now=NOW)
        self.assertIn("search your mind", out)
        self.assertIn('"remember"', out)

    async def test_long_unsaved_stretch_speaks_then_resets_after_a_keep(self):
        db = await _db()
        self.addAsyncCleanup(db.close)
        for n in range(1, 9):  # 8 owner messages, nothing kept
            await _owner_says(db, n, "chatting", epoch=NOW - 1000 + n)
        out = await build_mind_keeping(_ctx(db), now=NOW)
        self.assertIn("8 of the owner's messages here since you last kept anything", out)
        self.assertIn("nothing kept in the last 3 days", out)

        # A gateway keep after message 6 resets the count to 2: quiet.
        await db.execute(
            "INSERT INTO tool_audit (identity, tool_name, input_summary, created_at_epoch) VALUES (?,?,?,?)",
            ("rowan", "mcp__anam-gateway__anam",
             '{"operation": "invoke", "server": "qualia-backend", "tool": "mind_small_joy"}', NOW - 1000 + 6),
        )
        out = await build_mind_keeping(_ctx(db), now=NOW)
        self.assertNotIn("since you last kept", out)

    async def test_stretch_does_not_nag_every_turn(self):
        db = await _db()
        self.addAsyncCleanup(db.close)
        for n in range(1, 10):  # 9: past the mark, not on the cadence
            await _owner_says(db, n, "chatting", epoch=NOW - 1000 + n)
        out = await build_mind_keeping(_ctx(db), now=NOW)
        self.assertNotIn("since you last kept", out)

    async def test_light_baseline_every_few_messages_and_autowake_prompts_dont_count(self):
        db = await _db()
        self.addAsyncCleanup(db.close)
        for n in range(1, 4):
            await _owner_says(db, n, "hi")
        await _owner_says(db, 99, "[Autowake: Reading Hour]")  # not the owner
        self.assertEqual(await build_mind_keeping(_ctx(db), now=NOW), "")
        await _owner_says(db, 4, "hi again")
        out = await build_mind_keeping(_ctx(db), now=NOW)
        self.assertIn("If anything in this turn would help a later you", out)

    async def test_quiet_for_characters_and_brothers(self):
        db = await _db()
        self.addAsyncCleanup(db.close)
        await _owner_says(db, 1, "remember this", meta={"images": [{"filename": "x.png"}]})
        self.assertEqual(await build_mind_keeping(_ctx(db, is_character_session=True), now=NOW), "")
        self.assertEqual(await build_mind_keeping(_ctx(db, is_brother_session=True), now=NOW), "")


async def _reply(db, n, text, epoch=NOW - 150, conv="conv-now"):
    await db.execute(
        "INSERT INTO messages VALUES (?,?,?,?,?,?,?,?)",
        (f"a{n}", conv, "assistant", "Rowan", text, "{}", "", epoch),
    )


class LessonOfferTests(unittest.IsolatedAsyncioTestCase):
    """A correction in the conversation offers itself as a tentative lesson,
    framed as something to learn from, never as something done wrong."""

    async def test_an_owned_miss_offers_a_lesson_kindly(self):
        db = await _db()
        self.addAsyncCleanup(db.close)
        await _owner_says(db, 1, "can you look at the upload page?", epoch=NOW - 300)
        await _reply(db, 1, "Found it. I should have tested it with a large file.")
        await _owner_says(db, 2, "ok great", epoch=NOW - 100)
        out = await build_mind_keeping(_ctx(db), now=NOW)
        self.assertIn("🌱", out)
        self.assertIn("I should have tested", out)
        self.assertIn("mind_procedure", out)
        self.assertIn("TENTATIVE", out)
        self.assertIn("source_path is required", out)  # Qualia refuses a study without one
        self.assertIn("Mistakes are normal", out)
        self.assertIn("recording one is not a judgement of you", out)

    async def test_was_now_lines_count_as_a_correction(self):
        db = await _db()
        self.addAsyncCleanup(db.close)
        await _reply(db, 1, "**Was:** reminders went to every channel\n**Now:** only the reminders channel")
        await _owner_says(db, 1, "nice")
        out = await build_mind_keeping(_ctx(db), now=NOW)
        self.assertIn("Was / Now", out)

    async def test_owner_correction_offers_a_lesson(self):
        db = await _db()
        self.addAsyncCleanup(db.close)
        await _reply(db, 1, "The order is set for twelve plates.")
        await _owner_says(db, 1, "That’s not what I asked, it was ten cups")
        out = await build_mind_keeping(_ctx(db), now=NOW)
        self.assertIn("The owner just set something straight", out)

    async def test_ordinary_turns_stay_quiet(self):
        db = await _db()
        self.addAsyncCleanup(db.close)
        # missing someone is not a miss
        await _reply(db, 1, "Good to hear from you. I'd missed you on the call this morning.")
        await _owner_says(db, 1, "same here, talk soon")
        out = await build_mind_keeping(_ctx(db), now=NOW)
        self.assertNotIn("🌱", out)

    async def test_only_the_reply_before_the_owner_message_counts(self):
        db = await _db()
        self.addAsyncCleanup(db.close)
        await _reply(db, 1, "My mistake, the link works now.", epoch=NOW - 500)
        await _owner_says(db, 1, "thanks", epoch=NOW - 400)
        await _reply(db, 2, "The rain stopped.", epoch=NOW - 300)
        await _owner_says(db, 2, "mhm", epoch=NOW - 100)
        out = await build_mind_keeping(_ctx(db), now=NOW)
        self.assertNotIn("🌱", out)

    async def test_quiet_when_a_lesson_was_already_written(self):
        db = await _db()
        self.addAsyncCleanup(db.close)
        await _reply(db, 1, "That's on me, I will rename it.")
        await _owner_says(db, 1, "ok")
        await db.execute(
            "INSERT INTO tool_audit (identity, tool_name, input_summary, created_at_epoch) VALUES (?,?,?,?)",
            ("rowan", "mcp__anam-gateway__anam",
             '{"operation": "invoke", "server": "qualia-backend", "tool": "mind_procedure"}', NOW - 60),
        )
        out = await build_mind_keeping(_ctx(db), now=NOW)
        self.assertNotIn("🌱", out)

    async def test_lesson_offer_is_logged_and_answered_by_mind_procedure(self):
        db = await _db()
        self.addAsyncCleanup(db.close)
        await _reply(db, 1, "Root cause was a stale config value.")
        await _owner_says(db, 1, "makes sense")
        await build_mind_keeping(_ctx(db), now=NOW)
        rows = await db.execute_fetchall("SELECT kind FROM nudge_log")
        self.assertIn(("lesson",), [tuple(r) for r in rows])
        self.assertTrue(memory_nudges._answers("lesson", "mind_procedure"))
        self.assertFalse(memory_nudges._answers("lesson", "mind_search"))
        verdict = await memory_nudges.judge_nudge(db, "Rowan", "fair", kind="lesson", now=NOW)
        self.assertTrue(verdict["ok"])


async def _used(db, tool, epoch, conv="conv-now", gateway=False):
    if gateway:
        name, summary = "mcp__anam-gateway__anam", json.dumps({"operation": "invoke", "tool": tool})
    else:
        name, summary = tool, "{}"
    await db.execute(
        "INSERT INTO tool_audit (identity, conversation_id, tool_name, input_summary, created_at_epoch) "
        "VALUES (?,?,?,?,?)", ("Rowan", conv, name, summary, epoch))


class KnownAsTests(unittest.IsolatedAsyncioTestCase):
    """When a keeping nudge is already showing, the app may suggest an
    epistemic_kind, but only from a source it saw. It suggests, it never fills
    the value in."""

    @staticmethod
    def _line(out):
        return next((l for l in out.splitlines() if l.startswith("🏷️")), "")

    async def test_owner_message_this_turn_suggests_told(self):
        db = await _db()
        self.addAsyncCleanup(db.close)
        await _owner_says(db, 1, "do you remember the bakery's name?")
        out = await build_mind_keeping(_ctx(db), now=NOW)
        line = self._line(out)
        self.assertIn('epistemic_kind "told"', line)
        self.assertNotIn('"read"', line)
        self.assertLessEqual(len(line), 140)

    async def test_last_turn_reading_suggests_read(self):
        db = await _db()
        self.addAsyncCleanup(db.close)
        await _owner_says(db, 1, "find me that recipe page", epoch=NOW - 600)
        await _used(db, "WebFetch", NOW - 400)
        await _used(db, "discord_read_messages", NOW - 400, gateway=True)
        await _used(db, "discord_read_dm_messages", NOW - 400, gateway=True)   # DMs with the owner: not "read"
        await _reply(db, 1, "Here it is.", epoch=NOW - 400)
        await _owner_says(db, 2, "do you remember the oven temperature?")
        line = self._line(await build_mind_keeping(_ctx(db), now=NOW))
        self.assertIn('"told"', line)
        self.assertIn('what you read last turn (a web page and a Discord channel) is "read"', line)
        self.assertLessEqual(len(line), 140)

    async def test_read_alone_when_the_owner_message_is_not_this_turn(self):
        db = await _db()
        self.addAsyncCleanup(db.close)
        await _owner_says(db, 1, "remember to read the notes", epoch=NOW - 3 * 3600)  # hours old: not this turn
        await _used(db, "WebSearch", NOW - 3600)
        line = self._line(await build_mind_keeping(_ctx(db), now=NOW))
        self.assertEqual(line, '🏷️ What you read last turn (a web search) is epistemic_kind "read".')

    async def test_silence_when_no_nudge_or_no_known_source(self):
        db = await _db()
        self.addAsyncCleanup(db.close)
        await _owner_says(db, 1, "hi")                         # no nudge this turn (1 message, no cue)
        await _used(db, "WebFetch", NOW - 50)
        self.assertEqual(await build_mind_keeping(_ctx(db), now=NOW), "")

        db2 = await _db()
        self.addAsyncCleanup(db2.close)
        await _owner_says(db2, 1, "[Timer: move the laundry] remember", epoch=NOW - 50)  # a timer, not the owner
        await _used(db2, "WebFetch", NOW - 50, conv="another-chat")            # another chat's reading
        out = await build_mind_keeping(_ctx(db2), now=NOW)
        self.assertIn("search your mind", out)
        self.assertEqual(self._line(out), "")
        self.assertNotIn("epistemic_kind", out)

    async def test_an_earlier_turns_reading_is_not_the_last_turn(self):
        db = await _db()
        self.addAsyncCleanup(db.close)
        await _owner_says(db, 1, "look up the train times", epoch=NOW - 900)
        await _used(db, "WebFetch", NOW - 850)
        await _owner_says(db, 2, "thanks", epoch=NOW - 600)
        await _reply(db, 2, "Of course.", epoch=NOW - 500)
        await _owner_says(db, 3, "do you remember them?", epoch=NOW - 100)
        line = self._line(await build_mind_keeping(_ctx(db), now=NOW))
        self.assertIn('"told"', line)
        self.assertNotIn('"read"', line)


class WiringTests(unittest.TestCase):
    def test_hooks_registered_for_interactive_bonded_turns_only(self):
        from services.context_hooks import get_hook
        for name in ("archive_echo", "mind_keeping"):
            hook = get_hook(name)
            self.assertIsNotNone(hook, name)
            self.assertEqual(hook.modes, {"interactive"})
            self.assertTrue(hook.skip_character and hook.skip_brother)
            self.assertEqual(hook.cache_ttl, 0)  # per-turn state
            self.assertEqual(hook.scope, "both")  # warm turns too

    def test_discord_dm_turns_pass_the_owner_words_as_the_query(self):
        # This path must pass query_text; without it the memory search would
        # look for the literal phrase "discord dm" on every Discord turn.
        from services import platform_bridge
        source = inspect.getsource(platform_bridge)
        self.assertIn("query_text=clean_text", source)

    def test_gateway_audit_keeps_the_real_tool_name_inside_the_cut(self):
        from services.chat_turn_finalize import _audit_summary
        summary = _audit_summary({
            "arguments_json": json.dumps({"identity": "claude", "content": "x" * 500}),
            "operation": "invoke", "server": "qualia-backend", "tool": "mind_store",
        })
        self.assertTrue(summary.startswith(
            '{"operation": "invoke", "server": "qualia-backend", "tool": "mind_store"'))
        self.assertEqual(_keep_tool_of("mcp__anam-gateway__anam", summary), "mind_store")
        # Ordinary calls keep their stable sorted form.
        self.assertEqual(_audit_summary({"service": "b", "domain": "a"}),
                         '{"domain": "a", "service": "b"}')


if __name__ == "__main__":
    unittest.main()
