"""The identity pills + Pack/Roleplay shelves above the composer, so switching
between identities is one tap.

These pin the wiring that would break silently, and the design rules
(static/DESIGN.md): each pill glows in its OWN identity's colour, no hexes,
reduced motion honoured.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def _shelf_css():
    css = _read("static/css/anam.css")
    start = css.rindex("/*", 0, css.index("PILLS + SHELVES"))
    # Rules only: a number in the header comment is not a colour.
    return re.sub(r"/\*.*?\*/", "", css[start:], flags=re.S)


class ComposerShelfWiringTests(unittest.TestCase):
    def setUp(self):
        self.chat = _read("static/js/chat.js")
        self.app = _read("static/js/app.js")

    def test_init_calls_the_shelf_and_it_exists(self):
        self.assertIn("this._initComposerShelf();", self.chat)
        self.assertIn("_initComposerShelf() {", self.chat)

    def test_row_is_built_above_the_composer_card(self):
        # Built in JS (not index.html) so it can never appear before its styles.
        self.assertIn("document.querySelector('.input-area .input-wrapper')", self.chat)
        self.assertIn("wrapper.parentNode.insertBefore(row, wrapper)", self.chat)

    def test_every_switch_keeps_the_row_in_step(self):
        start = self.app.index("applyIdentityTheme(name) {")
        body = self.app[start:start + 600]
        self.assertIn("Chat._syncComposerShelf(name)", body)
        self.assertIn("_syncComposerShelf = (name)", self.chat)

    def test_tapping_a_pill_uses_the_real_switch(self):
        start = self.chat.index("_initComposerShelf() {")
        body = self.chat[start:self.chat.index("_initComposerMind() {", start)]
        self.assertIn("App.switchIdentity(name)", body)
        # the active identity's own pill opens its conversations instead of re-switching
        self.assertIn("Sidebar.open()", body)

    def test_masks_come_from_the_same_list_as_the_sidebar(self):
        self.assertIn("typeof ROLEPLAY_IDENTITIES !== 'undefined'", self.chat)
        self.assertRegex(_read("static/js/sidebar.js"), r"const ROLEPLAY_IDENTITIES = \[")

    def test_each_pill_carries_its_own_identity_colour(self):
        self.assertIn("pill.style.setProperty('--pill-rgb', info.accent_rgb)", self.chat)

    def test_names_are_set_as_text_not_html(self):
        start = self.chat.index("_initComposerShelf() {")
        body = self.chat[start:self.chat.index("_initComposerMind() {", start)]
        self.assertIn("text.textContent = label(name)", body)


class ComposerShelfLooksTests(unittest.TestCase):
    def setUp(self):
        self.css = _shelf_css()

    def test_glow_is_per_identity_not_one_shared_glow(self):
        start = self.css.index(".composer-pill.on {")
        block = self.css[start:self.css.index("}", start)]
        self.assertIn("var(--pill-rgb", block)
        self.assertIn("box-shadow", block)

    def test_no_hardcoded_colours(self):
        # DESIGN.md section 2: colours come from tokens (or the identity's accent).
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b", self.css))
        self.assertNotRegex(self.css, r"rgba?\(\s*\d")

    def test_folding_keeps_only_the_active_pill(self):
        self.assertIn(".composer-shelfrow.folded .composer-pill:not(.on)", self.css)

    def test_thumb_sized_targets(self):
        for selector in (".composer-pill {", ".composer-shelf,", ".composer-shelfmenu button {"):
            start = self.css.index(selector)
            block = self.css[start:self.css.index("}", start)]
            height = re.search(r"min-height:\s*(\d+)px", block)
            self.assertIsNotNone(height, selector)
            self.assertGreaterEqual(int(height.group(1)), 38, selector)

    def test_reduced_motion_honoured(self):
        self.assertIn("prefers-reduced-motion: reduce", self.css)

    def test_no_dashed_borders(self):
        # The quiet composer dropped the dashed lace; the shelf mustn't bring it back.
        self.assertNotIn("dashed", self.css)


if __name__ == "__main__":
    unittest.main()
