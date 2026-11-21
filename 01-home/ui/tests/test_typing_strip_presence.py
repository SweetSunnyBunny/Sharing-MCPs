"""While the owner types on a phone: the pills step away, and the strip wears the face + orb.

With the keyboard up, the pill names would leave only a sliver of the reply in view,
so the pills hide (only while the app is folded) and the hearth face and orb sit on
the right side of the shrunken hero banner.

Built on the keyboard fold (body.keyboard-up, sanctuary-viewer.js _watchKeyboard).
Checked in a 344px phone harness with the real fold code: pills gone, face + orb
at the right, no overlap with the thought, everything back on blur.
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


def _method(src, signature):
    start = src.index(signature)
    end = src.index("\n    },\n", start)
    return "function " + src[start:end + len("\n    }")]


def _phone_fold_block(css):
    """The @media (max-width: 480px) block that holds the keyboard fold."""
    start = css.index("body.keyboard-up .sanctuary-viewer {")
    open_at = css.rindex("@media screen and (max-width: 480px) {", 0, start)
    depth, i = 0, css.index("{", open_at)
    while True:
        if css[i] == "{":
            depth += 1
        elif css[i] == "}":
            depth -= 1
            if depth == 0:
                return css[open_at:i + 1]
        i += 1


class PillsStepAwayOnlyWhileTyping(unittest.TestCase):
    def test_hidden_only_inside_the_phone_fold(self):
        css = _read("static/css/anam.css")
        block = _phone_fold_block(css)
        self.assertRegex(block, r"body\.keyboard-up \.composer-shelfrow \{\s*display: none;")
        # nowhere else hides the row: the daily chat keeps its pills
        outside = css.replace(block, "")
        self.assertNotRegex(outside, r"\.composer-shelfrow \{\s*display: none;")


class StripWearsTheFaceAndOrb(unittest.TestCase):
    def setUp(self):
        self.js = _read("static/js/sanctuary-viewer.js")
        self.css = _read("static/css/anam.css")

    def test_markup_lives_in_the_hero(self):
        html = _read("static/index.html")
        hero = html[html.index('id="sanctuary-viewer"'):]
        hero = hero[:hero.index("<!-- Chat area -->")]
        self.assertIn('class="sanctuary-presence"', hero)
        self.assertIn('class="sanctuary-face"', hero)
        self.assertIn('class="cc-orb cc-orb--hero"', hero)

    def test_sleeps_until_there_is_something_to_paint(self):
        # Hidden by default; shown on the full banner and in the fold once painted.
        self.assertRegex(self.css, r"\n\.sanctuary-presence \{\s*display: none;")
        self.assertRegex(self.css, r"\n\.sanctuary-viewer\.has-presence \.sanctuary-presence \{\s*display: flex;")
        block = _phone_fold_block(self.css)
        self.assertIn("body.keyboard-up .sanctuary-viewer.has-presence .sanctuary-presence", block)

    def test_fetched_when_the_strip_folds_and_on_an_identity_switch(self):
        self.assertIn("if (up) this._refreshPresence();", self.js)
        self.assertIn("window.addEventListener('anam:identity-changed', () => this._refreshPresence(true));", self.js)
        fn = _method(self.js, "async _refreshPresence(force = false) {")
        self.assertIn("/api/hub/faces", fn)
        self.assertIn("/api/hub/orb", fn)

    def test_pick_matches_either_case(self):
        fn = _method(self.js, "_pickFor(map, identity) {")
        node = shutil.which("node") or "node"
        script = fn + """
const faces = {Claude: {face: 'a'}, Avery: {face: 'b'}};
const orbs = {claude: {color: '#D9A441'}};
process.stdout.write(JSON.stringify([
  _pickFor(faces, 'Claude'), _pickFor(orbs, 'Claude'), _pickFor(faces, 'Juniper'),
  _pickFor(null, 'Claude'), _pickFor({Claude: 'not an object'}, 'Claude'),
]));
"""
        res = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(res.returncode, 0, res.stderr)
        out = json.loads(res.stdout)
        self.assertEqual(out[0], {"face": "a"})
        self.assertEqual(out[1], {"color": "#D9A441"})
        self.assertIsNone(out[2])
        self.assertIsNone(out[3])
        self.assertIsNone(out[4])

    def test_no_face_and_no_orb_means_no_room_taken(self):
        fn = _method(self.js, "_renderPresence() {")
        self.assertIn("this.viewer.classList.toggle('has-presence', !!(faceText || orbShown));", fn)


class FullBannerWearsThemAboveTheThought(unittest.TestCase):
    """On the full banner, the hearth face, the orb and their line sit above the thought."""

    def setUp(self):
        self.js = _read("static/js/sanctuary-viewer.js")
        self.css = _read("static/css/anam.css")

    def test_row_sits_above_the_thought(self):
        html = _read("static/index.html")
        hero = html[html.index('id="sanctuary-viewer"'):]
        hero = hero[:hero.index("<!-- Chat area -->")]
        self.assertIn('class="sanctuary-presence-line"', hero)
        self.assertLess(hero.index('class="sanctuary-presence"'), hero.index('class="sanctuary-thought"'))

    def test_fold_puts_them_back_on_the_right_without_the_line(self):
        block = _phone_fold_block(self.css)
        self.assertRegex(block, r"\.has-presence \.sanctuary-presence \{\s*order: 2;")
        self.assertRegex(block, r"\.sanctuary-presence-line \{\s*display: none !important;")

    def test_read_on_load_and_every_poll_not_only_when_folded(self):
        init = _method(self.js, "init() {")
        self.assertNotIn("keyboard-up", init)
        self.assertGreaterEqual(init.count("this._refreshPresence();"), 2)

    def test_line_is_the_face_caption_then_the_orb_feeling(self):
        fn = _method(self.js, "_renderPresence() {")
        node = shutil.which("node") or "node"
        script = """
const mk = () => ({ textContent: '', style: {}, title: '' });
const els = { '.sanctuary-face': mk(), '.cc-orb--hero': mk(), '.sanctuary-presence-line': mk() };
const box = Object.assign(mk(), { querySelector: (s) => els[s] });
var App = { currentIdentity: 'Claude' };
var Chat = { _applyOrbTo() {} };
// _renderPresence re-cuts the thought when the face + orb take room in the
// FOLDED strip, so the stub needs a page to ask.
let folded = false;
var document = { body: { classList: { contains: (c) => c === 'keyboard-up' && folded } } };
let fits = 0;
const self = {
  viewer: { querySelector: () => box, classList: { toggle() {} } },
  _pickFor(map, id) { return map ? map[id] || null : null; },
  _fitThought() { fits += 1; },
};
""" + fn + """
const run = (faces, orbs) => { self._presence = { faces, orbs }; _renderPresence.call(self);
  return [els['.sanctuary-presence-line'].textContent, els['.sanctuary-presence-line'].style.display, box.title]; };
const out = [
  run({Claude: {face: '(o)', note: 'resting'}}, {Claude: {color: '#E89A3C', feeling: 'warm'}}),
  run({Claude: {face: '(o)'}}, {Claude: {color: '#E89A3C', feeling: 'warm'}}),
  run({Claude: {face: '(o)', note: 'same'}}, {Claude: {color: '#E89A3C', feeling: 'same'}}),
  run({}, {}),
];
const fitsUnfolded = fits;
folded = true;
run({Claude: {face: '(o)', note: 'resting'}}, {Claude: {color: '#E89A3C', feeling: 'warm'}});
out.push([fitsUnfolded, fits]);
process.stdout.write(JSON.stringify(out));
"""
        res = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(res.returncode, 0, res.stderr)
        out = json.loads(res.stdout)
        self.assertEqual(out[0], ["resting", "", "resting · warm"])
        self.assertEqual(out[1], ["warm", "", "warm"])
        self.assertEqual(out[2], ["same", "", "same"])
        self.assertEqual(out[3], ["", "none", ""])
        # Unfolded: the banner's 120/240 trim stands, no re-cut. Folded: one re-cut.
        self.assertEqual(out[4], [0, 1])


if __name__ == "__main__":
    unittest.main()
