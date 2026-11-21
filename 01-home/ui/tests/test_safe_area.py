"""Edge-to-edge phones and long-press.

Safe areas: the viewport is viewport-fit=cover and the app installs standalone, so on an edge-to-edge phone the page
can draw under the status bar and the gesture bar. The header, the conversation drawer and the connection
pill now add the phone's safe-area insets (through --safe-top / --safe-bottom). Every one adds 0px where no
inset exists, so desktops and plain browser tabs don't move.
Long-press: on the header or anything in the drawer presses it instead of grabbing its words. Typing
fields and message text stay selectable.

Expected in a browser with phone emulation: with no insets every value is unchanged (0 / 16 / 16 / 12px),
with 24/16 insets they become 24 / 40 / 32 / 28px; the title and a conversation card read user-select none
while the search box, a message and the textarea read text. These tests check the stylesheet text.
"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _css():
    with open(os.path.join(ROOT, 'static', 'css', 'anam.css'), encoding='utf-8') as f:
        return re.sub(r'/\*.*?\*/', '', f.read(), flags=re.S)


def _rule(css, selector):
    """Body of the LAST top-level rule for exactly this selector (the one that wins at equal specificity)."""
    bodies = re.findall(r'(?m)^' + re.escape(selector) + r'\s*\{([^}]*)\}', css)
    return bodies[-1] if bodies else ''


class SafeArea(unittest.TestCase):
    def test_inset_variables_exist_with_zero_fallback(self):
        css = _css()
        self.assertIn('--safe-top: env(safe-area-inset-top, 0px)', css)
        self.assertIn('--safe-bottom: env(safe-area-inset-bottom, 0px)', css)

    def test_header_drawer_and_pill_add_the_insets(self):
        css = _css()
        self.assertIn('padding-top: var(--safe-top)', _rule(css, '.app-container'))
        self.assertIn('calc(16px + var(--safe-top))', _rule(css, '.sidebar-header'))
        self.assertIn('calc(16px + var(--safe-bottom))', _rule(css, '.sidebar-conversations'))
        self.assertIn('calc(12px + var(--safe-bottom))', _rule(css, '.connection-status'))


class LongPress(unittest.TestCase):
    def test_header_and_drawer_dont_select_but_fields_still_do(self):
        css = _css()
        self.assertRegex(css, r'\.app-header,\s*\.sidebar\s*\{[^}]*user-select:\s*none')
        self.assertRegex(css, r'\.sidebar :is\(input, textarea, \[contenteditable="true"\]\)\s*\{[^}]*user-select:\s*text')

    def test_message_text_lock_is_untouched(self):
        self.assertRegex(_css(), r'\.message-content,\s*\.message-content \*,[^{]*\{\s*user-select:\s*text')


if __name__ == '__main__':
    unittest.main()
