"""No grey tap flash on phones.

Chrome on Android paints a grey/blue box over anything tapped. anam.css turns that off on html and,
on touch screens only, gives every tappable that had no :active of its own a small press instead.
The press rules sit entirely inside :where(), so they have zero specificity: an element's own
transform (e.g. a translate that positions it) or its own :active rule always wins.

Expected in a browser with phone emulation: the highlight is transparent, a pill scales to 0.94, a
disabled button doesn't, a button with its own transform keeps it, a row dims to 0.72, and a desktop
mouse sees no press at all. These tests check the stylesheet text that produces that.
"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _css():
    with open(os.path.join(ROOT, 'static', 'css', 'anam.css'), encoding='utf-8') as f:
        return re.sub(r'/\*.*?\*/', '', f.read(), flags=re.S)


class TapPress(unittest.TestCase):
    def test_html_turns_off_the_tap_highlight(self):
        self.assertRegex(_css(), r'(?m)^html\s*\{\s*-webkit-tap-highlight-color:\s*transparent;')

    def test_press_is_touch_only_and_zero_specificity(self):
        css = _css()
        m = re.search(r'@media \(hover: none\), \(pointer: coarse\) \{(.*?)\n\}', css, flags=re.S)
        self.assertIsNotNone(m, 'touch-only press block is missing')
        block = m.group(1)
        self.assertIn(':where(:not(:disabled):active)', block)
        self.assertIn(':where(:active)', block)
        # :active must never sit outside :where(), or it would outrank an element's own transform.
        stripped = re.sub(r':where\((?:[^()]|\([^()]*\))*\)', '', block)
        self.assertNotIn(':active', stripped)

    def test_braces_balance(self):
        css = _css()
        self.assertEqual(css.count('{'), css.count('}'))


if __name__ == '__main__':
    unittest.main()
