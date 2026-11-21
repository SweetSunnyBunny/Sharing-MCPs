"""The empty-chat greeting: a small sentence that names the time of day and the
identity until a chat starts.

These run the REAL _emptyGreeting from chat.js in node, at fixed hours, so the
sentence on screen is the one under test, and pin the wiring that would break
quietly (the boot flash, the pill switch not updating the name). The public copy
names no owner; if an owner's name is added to chat.js after the identity
(", Name"), these tests read it from the first sentence and expect it everywhere.
"""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def _greeting_source():
    chat = _read("static/js/chat.js")
    start = chat.index("_emptyGreeting(now, who) {")
    end = chat.index("\n    },\n", start)
    body = chat[start:end + len("\n    }")]
    # method shorthand -> plain function, App stubbed
    return "const App = { currentIdentity: 'Claude' };\nfunction " + body


def _run(hours_and_who):
    node = shutil.which("node") or "node"
    script = _greeting_source() + """
const cases = %s;
const out = cases.map(([iso, who]) => _emptyGreeting(new Date(iso), who));
process.stdout.write(JSON.stringify(out));
""" % json.dumps(hours_and_who)
    res = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30)
    if res.returncode != 0:
        raise AssertionError(res.stderr)
    return json.loads(res.stdout)


def _owner_name():
    """What follows the identity in one known sentence: ", Name" or nothing."""
    sentence = _run([["2026-04-18T15:00:00", "Claude"]])[0]
    prefix = "Afternoon with Claude"
    assert sentence.startswith(prefix) and sentence.endswith("?"), sentence
    tail = sentence[len(prefix):-1]
    assert tail == "" or (tail.startswith(", ") and len(tail) > 2), sentence
    return tail


class GreetingWordsTests(unittest.TestCase):
    def test_each_time_of_day_gets_its_phrase(self):
        # The 18th is an even day of the month -> the first phrase of each pair,
        # all day long (the pick uses the local calendar day, not UTC's).
        # Local times (no Z), so the hour under test is the hour on the local clock.
        out = _run([
            ["2026-04-18T06:30:00", "Claude"],
            ["2026-04-18T22:30:00", "Claude"],
            ["2026-04-18T13:05:00", "Avery"],
            ["2026-04-18T02:00:00", "Sage"],
        ])
        owner = _owner_name()
        self.assertEqual(out[0], f"Early morning with Claude{owner}?")
        self.assertEqual(out[1], f"Late night with Claude{owner}?")
        self.assertEqual(out[2], f"Midday with Avery{owner}?")
        self.assertEqual(out[3], f"Small hours with Sage{owner}?")

    def test_every_hour_has_a_sentence_with_the_identity(self):
        cases = [[f"2026-04-18T{h:02d}:10:00", "Juniper"] for h in range(24)]
        cases += [[f"2026-04-19T{h:02d}:10:00", "Juniper"] for h in range(24)]  # odd day: second phrases
        owner = _owner_name()
        for sentence in _run(cases):
            self.assertIn("Juniper", sentence)
            self.assertIn(owner.lstrip(", "), sentence)
            self.assertTrue(sentence.endswith("?") or sentence.endswith("."), sentence)

    def test_masks_and_the_pack_read_naturally(self):
        out = _run([
            ["2026-04-18T15:00:00", "Pack"],
            ["2026-04-18T15:00:00", "TownCrier"],
            ["2026-04-18T15:00:00", None],  # falls back to App.currentIdentity
        ])
        owner = _owner_name()
        self.assertEqual(out[0], f"Afternoon with the pack{owner}?")
        self.assertEqual(out[1], f"Afternoon with Town Crier{owner}?")
        self.assertEqual(out[2], f"Afternoon with Claude{owner}?")


class GreetingWiringTests(unittest.TestCase):
    def setUp(self):
        self.chat = _read("static/js/chat.js")
        self.app = _read("static/js/app.js")
        self.html = _read("static/index.html")

    def test_empty_state_writes_the_greeting_as_text_not_html(self):
        start = self.chat.index("showEmptyState() {")
        body = self.chat[start:start + 700]
        self.assertIn("this._emptyGreeting(new Date())", body)
        self.assertIn(".textContent = greeting", body)
        self.assertNotIn("Start a conversation", self.chat)

    def test_static_markup_is_blank_so_no_old_sentence_flashes_first(self):
        block = self.html[self.html.index('class="empty-chat empty-chat-welcome"'):]
        block = block[:block.index("</div>")]
        self.assertIn('<h2 class="welcome-greeting"></h2>', block)
        self.assertNotIn("Start a conversation", self.html)

    def test_boot_says_the_greeting_before_any_conversation_loads(self):
        start = self.chat.index("    init() {")
        body = self.chat[start:start + 500]
        self.assertIn("querySelector('.empty-chat')) this.showEmptyState();", body)

    def test_poking_a_pill_renames_the_greeting(self):
        start = self.app.index("applyIdentityTheme(name) {")
        body = self.app[start:start + 900]
        self.assertIn("Chat._refreshEmptyGreeting(name)", body)
        self.assertIn("_refreshEmptyGreeting(who) {", self.chat)
        # only while the chat is actually empty
        self.assertRegex(self.chat, r"_refreshEmptyGreeting\(who\) \{\s+const h2 = .*\.welcome-greeting'\);\s+if \(!h2\) return;")

    def test_greeting_style_wraps_as_a_sentence(self):
        css = _read("static/css/anam.css")
        rule = css[css.index(".empty-chat-welcome .welcome-greeting {"):]
        rule = rule[:rule.index("}")]
        self.assertIn("max-width", rule)
        self.assertNotRegex(re.sub(r"/\*.*?\*/", "", rule, flags=re.S), r"#[0-9a-fA-F]{3,6}\b", "tokens only, no hexes")


if __name__ == "__main__":
    unittest.main()
