"""The quiet composer: one "+" button that opens a bloom of the old buttons,
no microphone, and a who's-thinking pill that opens a sheet for adjusting the
model and effort.

These pin the wiring that would break silently: the three old buttons must keep
their ids INSIDE the "+" bloom (chat.js wires them by id), and every init the
page calls must exist.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class QuietComposerMarkupTests(unittest.TestCase):
    def setUp(self):
        self.html = _read("static/index.html")
        start = self.html.index('id="composer-tray"')
        self.tray = self.html[start:self.html.index("</div>", start)]

    def test_one_plus_opens_the_bloom(self):
        self.assertIn('id="composer-plus"', self.html)
        self.assertIn('aria-controls="composer-tray"', self.html)

    def test_old_buttons_live_inside_the_bloom_with_their_ids(self):
        for button_id in ("emoji-btn", "gif-btn", "attach-btn"):
            self.assertIn(f'id="{button_id}"', self.tray, button_id)
            self.assertEqual(self.html.count(f'id="{button_id}"'), 1, button_id)

    def test_themed_attach_art_still_has_its_slot(self):
        # app.js THEME_APP_ICONS swaps '#attach-btn img.btn-icon' per theme
        # (Fall's acorn, Halloween's art), so the img must stay in the button.
        self.assertRegex(self.tray, r'id="attach-btn"[^>]*>\s*<img[^>]*class="btn-icon"')
        self.assertIn("'#attach-btn img.btn-icon'", _read("static/js/app.js"))

    def test_whos_thinking_pill_and_sheet(self):
        self.assertIn('id="composer-mind"', self.html)
        self.assertIn('id="composer-mind-sheet"', self.html)

    def test_no_microphone_in_the_composer_markup(self):
        start = self.html.index('class="input-wrapper"')
        composer = self.html[start:self.html.index("</main>", start)]
        self.assertNotRegex(composer, r'mic-btn|id="mic')

    def test_both_microphones_stay_retired_in_css(self):
        # The composer has no microphones: the dictation mic and the
        # voice-note mic are both retired and must stay display:none.
        css = _read("static/css/anam.css")
        for selector in (".mic-btn", ".voicenote-btn"):
            start = css.index(selector + " {")
            block = css[start:css.index("}", start)]
            self.assertIn("display: none", block, selector)

    def test_voice_orb_is_the_pretty_breathing_one(self):
        # The voice orb must wear the identity accent and breathe, not the
        # old dark glass disc.
        css = _read("static/css/anam.css")
        start = css.index(".voice-mode-btn {")
        block = css[start:css.index("}", start)]
        self.assertIn("--identity-accent-rgb", block)
        self.assertIn("voice-orb-breathe", block)
        self.assertNotIn("#0a090d", block)


class QuietComposerScriptTests(unittest.TestCase):
    def setUp(self):
        self.js = _read("static/js/chat.js")

    def test_every_called_init_exists(self):
        for name in ("_initComposerPlus", "_initComposerMind"):
            self.assertIn(f"this.{name}();", self.js, name)
            self.assertRegex(self.js, rf"\n    {name}\(\) \{{", name)

    def test_pill_uses_the_real_settings_doors(self):
        body = self.js[self.js.index("_initComposerMind() {"):self.js.index("_initEmojiPicker() {")]
        for door in ("/api/settings/model", "/api/settings/effort", "/api/settings/fable-effort"):
            self.assertIn(door, body, door)
        self.assertIn("interactive_model: id", body)  # never touches the autowake model
        self.assertNotIn("autowake_model", body)

    def test_taps_inside_the_sheet_stay_inside(self):
        body = self.js[self.js.index("_initComposerMind() {"):self.js.index("_initEmojiPicker() {")]
        self.assertIn("sheet.addEventListener('click', (e) => e.stopPropagation())", body)


class QuietComposerStyleTests(unittest.TestCase):
    def test_the_old_lace_and_dashed_border_are_switched_off(self):
        css = _read("static/css/anam.css")
        quiet = css[css.index("THE QUIET COMPOSER"):]
        self.assertRegex(quiet, r"\.input-wrapper::before,\s*\.input-wrapper::after")
        self.assertIn("content: none;", quiet)

    def test_composer_colours_are_theme_tokens(self):
        css = _read("static/css/anam.css")
        quiet = css[css.index("THE QUIET COMPOSER"):]
        # every literal colour in the new block is a shadow (black alpha), never a paint colour
        for literal in re.findall(r"rgba?\((\d+),\s*(\d+),\s*(\d+)", quiet):
            self.assertEqual(literal, ("0", "0", "0"), literal)


if __name__ == "__main__":
    unittest.main()
