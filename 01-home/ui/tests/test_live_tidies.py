"""Five small tidies found by photographing the app at phone size:

  A. the sidebar preview showed control tags such as <preview> leaking into
     the conversation list;
  B. the model pill read "fable 5 1": claude-fable-5-1 wasn't in the catalog
     and the fallback just swapped dashes for spaces;
  C. the pill row hard-cut under the fold button;
  D. every sidebar row was about 90px tall (time stacked over the dots);
  E. the chosen mood button on the Hub got a hard square ring.
"""
import asyncio
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

import aiosqlite

import config
from db.schema import init_db
from services.session_manager import get_conversations, new_conversation, save_message

ROOT = Path(__file__).resolve().parents[1]


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class SidebarPreviewSaysWhatWasSaid(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = await aiosqlite.connect(":memory:")
        await asyncio.wait_for(init_db(self.db), timeout=5)

    async def asyncTearDown(self):
        await self.db.close()

    async def test_control_tags_are_dropped_from_the_preview(self):
        cid = await new_conversation(self.db, "Claude")
        await save_message(
            self.db, cid, "assistant",
            "<preview>a short preview line</preview>\n"
            "<face>(^_^) | glad</face><orb>#7AA6C2 blue | calm</orb>"
            "<react>:smile:</react>\n"
            "Good catch, and the second list was the one I meant.",
            identity="Claude",
        )
        listed = {c["id"]: c for c in await get_conversations(self.db)}
        preview = listed[cid]["last_message"]
        self.assertTrue(preview.startswith("Good catch, and"), preview)
        self.assertNotIn("<", preview)

    async def test_an_opening_action_is_skipped_so_the_words_show(self):
        # Rows that open with an action in asterisks.
        cid = await new_conversation(self.db, "Claude")
        await save_message(
            self.db, cid, "assistant",
            "*I scroll back up the page and tap the second heading, then "
            "point at the date beside it.*  The meeting moved to Friday.",
            identity="Claude",
        )
        listed = {c["id"]: c for c in await get_conversations(self.db)}
        self.assertEqual(listed[cid]["last_message"], "The meeting moved to Friday.")

    async def test_an_action_alone_shows_without_its_stars(self):
        cid = await new_conversation(self.db, "Claude")
        await save_message(self.db, cid, "assistant", "*I check the list one more time.*", identity="Claude")
        listed = {c["id"]: c for c in await get_conversations(self.db)}
        self.assertEqual(listed[cid]["last_message"], "I check the list one more time.")

    async def test_voice_is_unwrapped_and_canvas_keeps_its_title(self):
        cid = await new_conversation(self.db, "Claude")
        await save_message(
            self.db, cid, "assistant",
            "<voice>[brightly] All done.</voice> "
            "<canvas title=\"Shopping List\">a whole list goes here</canvas>",
            identity="Claude",
        )
        listed = {c["id"]: c for c in await get_conversations(self.db)}
        preview = listed[cid]["last_message"]
        self.assertIn("All done.", preview)
        self.assertIn("[canvas: Shopping List]", preview)
        self.assertNotIn("whole list", preview)

    async def test_truncation_happens_after_stripping(self):
        cid = await new_conversation(self.db, "Claude")
        await save_message(
            self.db, cid, "assistant",
            "<preview>" + ("x" * 200) + "</preview>short real words",
            identity="Claude",
        )
        listed = {c["id"]: c for c in await get_conversations(self.db)}
        self.assertEqual(listed[cid]["last_message"], "short real words")


class ModelNamesReadLikeNames(unittest.TestCase):
    def test_fable_5_1_is_in_the_catalog_and_the_everyday_few(self):
        ids = [m["id"] for m in config.CLAUDE_MODEL_CATALOG]
        self.assertIn("claude-fable-5-1", ids)
        self.assertLess(ids.index("claude-fable-5-1"), ids.index("claude-fable-5"))
        self.assertTrue(config.is_fable_model("claude-fable-5-1"))
        chat = _read("static/js/chat.js")
        self.assertIn("['claude-fable-5-1', 'the storyteller", chat)

    def test_pretty_model_id_in_node(self):
        chat = _read("static/js/chat.js")
        start = chat.index("_prettyModelId(id) {")
        end = chat.index("\n    },\n", start)
        src = "function " + chat[start:end + len("\n    }")]
        cases = ["claude-fable-5-1", "claude-opus-5-5", "opus", "claude-sonnet-4-6", "", "claude-opus-4-1-20250805"]
        node = shutil.which("node") or "node"
        script = src + "\nprocess.stdout.write(JSON.stringify(%s.map(_prettyModelId)));" % json.dumps(cases)
        res = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout), ["Fable 5.1", "Opus 5.5", "Opus", "Sonnet 4.6", "…", "Opus 4.1.20250805"])

    def test_fallback_label_uses_the_pretty_name(self):
        chat = _read("static/js/chat.js")
        start = chat.index("const labelFor = (id) => {")
        block = chat[start:chat.index("};", start)]
        self.assertIn("Chat._prettyModelId(id)", block)
        self.assertNotIn("replace(/-/g, ' ')", block)


class PillRowFadesAtTheCut(unittest.TestCase):
    def test_edges_are_classes_set_by_chat_js(self):
        chat = _read("static/js/chat.js")
        start = chat.index("_initComposerShelf() {")
        body = chat[start:chat.index("_initComposerMind() {", start)]
        for cls in ("'scrolls'", "'at-start'", "'at-end'"):
            self.assertIn(cls, body)
        self.assertIn("addEventListener('scroll', updateEdges", body)
        self.assertNotIn(".scrollIntoView(", body)

    def test_css_masks_only_the_cut_side(self):
        css = _read("static/css/anam.css")
        self.assertIn(".composer-pills.scrolls {", css)
        self.assertIn(".composer-pills.scrolls.at-start {", css)
        self.assertIn(".composer-pills.scrolls.at-end {", css)
        both = css[css.index(".composer-pills.scrolls.at-start.at-end {"):]
        self.assertIn("mask-image: none", both[:both.index("}")])


class SidebarRowsAreShorter(unittest.TestCase):
    def test_time_and_dots_sit_side_by_side(self):
        css = _read("static/css/anam.css")
        start = css.index(".sidebar-convo-right {")
        block = css[start:css.index("}", start)]
        self.assertIn("flex-direction: row", block)
        self.assertIn("align-items: center", block)

    def test_folder_header_buttons_leave_room_for_the_name(self):
        css = _read("static/css/anam.css")
        touch = css[css.index("@media (hover: none) and (pointer: coarse)"):]
        add = touch[touch.index(".sidebar-section-add-btn {"):]
        self.assertIn("min-width: 38px", add[:add.index("}")])


class MoodButtonGlowIsRound(unittest.TestCase):
    def test_active_mood_button_has_a_radius_and_a_soft_glow(self):
        css = _read("static/css/hub.css")
        base = css[css.index(".moodface-btn {"):]
        self.assertIn("border-radius", base[:base.index("}")])
        # The button rectangle draws no ring at all; the glow sits on the ROUND face.
        active = css[css.index(".moodface-btn.active {"):]
        block = active[:active.index("}")]
        self.assertIn("box-shadow: none", block)
        face = css[css.index(".moodface-btn.active .moodface {"):]
        face_block = face[:face.index("}")]
        self.assertIn("color-mix", face_block)
        self.assertIn("box-shadow", face_block)
        self.assertNotRegex(css, r"0 0 0 2px var\(--house-accent, #d48ea6\);")


if __name__ == "__main__":
    unittest.main()
