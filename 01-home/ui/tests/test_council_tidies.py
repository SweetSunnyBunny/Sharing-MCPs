"""Five small interface tidies, pinned so they stay fixed:

  1. the hero banner's second inner outline (it cut across the portrait's arm)
     is gone; a soft dark fade sits behind the words instead;
  2. the hero thought ends at a sentence or a whole word, never mid-word;
  3. the dashed "+ New Chat" / "+" / "+ New Folder" boxes are soft solid fills;
  4. rows inside an identity's own group show the date, not the name again;
  5. the Hub's smart home sentence is written for the owner, not for developers.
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


def _block(css, selector):
    start = css.index(selector)
    return css[start:css.index("}", start)]


def _method(src, signature):
    start = src.index(signature)
    end = src.index("\n    },\n", start)
    return "function " + src[start:end + len("\n    }")]


def _node(script):
    node = shutil.which("node") or "node"
    # utf-8 on purpose: the ellipsis comes back from node as three bytes, and the
    # Windows console codepage would turn it into mojibake before the assert.
    res = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=30)
    if res.returncode != 0:
        raise AssertionError(res.stderr)
    return json.loads(res.stdout)


class HeroBanner(unittest.TestCase):
    def setUp(self):
        self.css = _read("static/css/anam.css")

    def test_inner_outline_is_gone_and_a_fade_sits_behind_the_words(self):
        after = _block(self.css, ".sanctuary-viewer::after {")
        self.assertNotIn("1px solid", after)
        self.assertNotIn("inset: 10px", after)
        self.assertIn("border: 0", after)
        self.assertIn("linear-gradient(to top", after)
        # behind the portrait (z 2) and the words (z 3)
        self.assertRegex(after, r"z-index:\s*1;")

    def test_thought_is_trimmed_before_it_is_shown(self):
        # render() shows the thought through _fitThought, which trims with
        # _trimThought first (the folded strip only cuts further).
        js = _read("static/js/sanctuary-viewer.js")
        fit = _method(js, "_fitThought() {")
        self.assertIn("el.textContent = this._trimThought(thought, base);", fit)
        render = _method(js, "render() {")
        self.assertIn("this._fitThought();", render)

    def test_folded_strip_thought_ends_on_a_sentence(self):
        # Folded, the strip is ONE line, and the clamp alone would cut mid-sentence.
        # Fake a 30-char line lane and check the fit lands on the whole sentence.
        js = _read("static/js/sanctuary-viewer.js")
        trim = _method(js, "_trimThought(text, limit) {")
        fit = _method(js, "_fitThought() {")
        self.assertIn("this._fitThought();", _method(js, "_watchKeyboard() {"))
        thought = ("Fixed the kitchen tap. Then I sorted the spice rack by colour, wrote new "
                   "labels in pencil, and swept the kitchen floor twice before lunch.")
        cases = {}
        for up in ("true", "false"):
            cases[up] = _node(trim + "\n" + fit + """
const el = { textContent: '', get scrollHeight() { return 15 * Math.ceil(this.textContent.length / 30); } };
const document = { body: { classList: { contains: () => %s } } };
const window = { innerWidth: 393 };
const getComputedStyle = () => ({ lineHeight: '15px' });
const App = { currentIdentity: 'Avery' };
const self = { viewer: { querySelector: () => el }, state: { identities: { Avery: { thought: %s } } }, _trimThought };
_fitThought.call(self);
process.stdout.write(JSON.stringify(el.textContent));
""" % (up, json.dumps(thought)))
        self.assertEqual(cases["true"], "Fixed the kitchen tap.")
        # Unfolded keeps the banner's old 120-char trim.
        self.assertTrue(cases["false"].startswith("Fixed the kitchen tap. Then I sorted"))

    def test_trim_ends_on_a_sentence_or_a_whole_word(self):
        js = _read("static/js/sanctuary-viewer.js")
        fn = _method(js, "_trimThought(text, limit) {")
        long_sent = ("The bus was late again this morning, so we walked the long way past the old "
                     "mill pond. Ducks, a swan, two boats, a man painting the bridge. "
                     "By the time we reached the market, the bakery had sold out of rye bread.")
        no_punct = " ".join(["word%d" % i for i in range(60)])
        out = _node(fn + """
const cases = %s;
process.stdout.write(JSON.stringify(cases.map(([t, l]) => _trimThought(t, l))));
""" % json.dumps([[ "short and sweet.", 120], [long_sent, 120], [long_sent, 160], [no_punct, 120], ["", 120], [long_sent, 240]]))
        self.assertEqual(out[0], "short and sweet.")
        # 120: the first sentence fits, the second does not -> stop at the first
        self.assertEqual(out[1], "The bus was late again this morning, so we walked the long way past the old mill pond.")
        # 160: two sentences fit, the third does not
        self.assertTrue(out[2].endswith("the bridge."), out[2])
        self.assertLessEqual(len(out[2]), 160)
        # 240: the whole thought fits, so nothing is cut
        self.assertEqual(out[5], long_sent)
        # no sentence to stop at: whole word, then the ellipsis
        self.assertTrue(out[3].endswith("…"), out[3])
        body = out[3][:-1]
        self.assertIn(body + " ", no_punct)  # ends exactly where a word ends
        self.assertEqual(out[4], "")


class SidebarBoxes(unittest.TestCase):
    def setUp(self):
        self.css = _read("static/css/anam.css")

    def test_no_dashed_boxes_on_the_gingham(self):
        for selector in (".sidebar-new-chat-btn {", ".sidebar-section-add-btn {", ".sidebar-add-folder-btn {"):
            block = _block(self.css, selector)
            self.assertNotIn("dashed", block, selector)
            self.assertNotIn("background: none", block, selector)
            self.assertRegex(block, r"background:\s*(var\(--surface|rgba\(var\(--identity-accent-rgb)", selector)


class RowsInsideAnIdentitysGroup(unittest.TestCase):
    def setUp(self):
        self.js = _read("static/js/sidebar.js")

    def test_wiring(self):
        self.assertIn("_renderConvoCard(convo, sectionName, sectionType) {", self.js)
        self.assertEqual(self.js.count("this._renderConvoCard(convo, sectionName, type)"), 1)
        self.assertIn("this._rowTitle(convo.title, sectionName, sectionType)", self.js)

    def test_row_title_in_node(self):
        fn = _method(self.js, "_rowTitle(title, sectionName, sectionType) {")
        out = _node(fn + """
const cases = %s;
process.stdout.write(JSON.stringify(cases.map(([t, n, k]) => _rowTitle(t, n, k))));
""" % json.dumps([
            ["Avery - October 24, 2026", "Avery", "identity"],
            ["Avery - October 24, 2026 (2)", "avery", "identity"],
            ["Avery \u2014 October 24, 2026", "Avery", "identity"],
            ["Avery - October 24, 2026", "Pinned", "pinned"],
            ["Avery - October 24, 2026", "folder:3", "folder"],
            ["Garden plans list", "Avery", "identity"],
            ["", "Avery", "identity"],
        ]))
        self.assertEqual(out[0], "October 24, 2026")
        self.assertEqual(out[1], "October 24, 2026 (2)")
        self.assertEqual(out[2], "October 24, 2026")
        # on shared shelves the name stays, because there it tells whose it is
        self.assertEqual(out[3], "Avery - October 24, 2026")
        self.assertEqual(out[4], "Avery - October 24, 2026")
        self.assertEqual(out[5], "Garden plans list")
        self.assertEqual(out[6], "Untitled")


class HubWordsForTheOwner(unittest.TestCase):
    def test_smart_home_row_speaks_plainly(self):
        src = _read("api/hub.py")
        self.assertNotIn("reached via MCP, not Anam", src)
        self.assertIn('"not visible from this panel"', src)
        self.assertIn("ask a companion to check it", src)

    def test_card_headings_wear_the_second_ink(self):
        # In Fall --text-secondary is the deep warm brown (#574234) and
        # --text-primary is near-black (#332D26); the heading takes the calmer one.
        block = _block(_read("static/css/hub.css"), ".section-title {")
        self.assertIn("color: var(--text-secondary)", block)
        self.assertNotIn("var(--text-primary)", block)


if __name__ == "__main__":
    unittest.main()

class TheBootPlateSaysWhoIsInAnHour(unittest.TestCase):
    """One fact, plainly: "in their hour", never "awake"."""

    def test_the_line_says_in_their_hour(self):
        from api.hub import _awake_line
        companions = {"Avery": {"in_hour": True}, "Atlas": {"in_hour": False}}
        self.assertEqual(_awake_line(companions, {"identity": "Atlas", "time": "10:30"}),
                         "Avery is in their hour. Atlas at 10:30.")
        self.assertEqual(_awake_line({"Avery": {"in_hour": False}}, {"identity": "Ember", "time": "7:30"}),
                         "Quiet house. Ember at 7:30.")
        self.assertEqual(_awake_line({"Atlas": {"in_hour": True}}, None), "Atlas is in their hour.")
        self.assertEqual(_awake_line({"Avery": {"in_hour": True}, "Juniper": {"in_hour": True}}, None),
                         "Avery and Juniper are in their hours.")
        self.assertNotIn("awake", _awake_line(companions, None).lower())

    def test_the_lock_read_does_not_count_the_owners_presence(self):
        src = (ROOT / "services/identity_lock.py").read_text(encoding="utf-8")
        self.assertIn("def is_in_hour(identity: str) -> bool:", src)
        body = src.split("def is_in_hour(")[1].split("async def acquire_identity")[0]
        self.assertNotIn("connection_registry", body)

    def test_the_plate_caption_starts_empty(self):
        src = (ROOT / "static/js/chat.js").read_text(encoding="utf-8")
        self.assertNotIn("Loading messages...", src)
        self.assertIn("/api/hub/awake", src)

