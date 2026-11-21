"""Conversation drawer under worst-case data.

1. A chat whose identity the drawer does not know (a retired mask, a name
   that arrives before its identity loads, or no identity at all) must still
   be shown. _groupConversations files it under that name, and _render draws
   a plain shelf for every leftover group under its own name ("Unsorted" for
   none), with no + button because there is no identity to start a chat with.
2. At large phone text, the "Conversations" title must give way so the close
   button keeps its square.
"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding='utf-8') as f:
        return f.read()


def _rule(css, selector):
    css = re.sub(r'/\*.*?\*/', '', css, flags=re.S)
    bodies = re.findall(r'(?m)^' + re.escape(selector) + r'\s*\{([^}]*)\}', css)
    return bodies[-1] if bodies else ''


class DrawerNeverHidesAChat(unittest.TestCase):
    def setUp(self):
        self.js = _read('static', 'js', 'sidebar.js')

    def test_leftover_groups_get_a_shelf(self):
        render = self.js[self.js.index('    _render() {'):self.js.index('    _groupConversations(')]
        self.assertIn("!key.startsWith('_') && !identityNames.includes(key)", render)
        self.assertIn("'other:' + key", render)
        self.assertIn("key === 'Unknown' ? 'Unsorted' : key", render)

    def test_other_shelf_has_no_new_chat_button(self):
        self.assertIn("type !== 'pack-hall' && type !== 'pack-night' && type !== 'other'", self.js)


class DrawerTitleKeepsTheClose(unittest.TestCase):
    def test_title_yields_and_close_keeps_its_square(self):
        css = _read('static', 'css', 'anam.css')
        title = _rule(css, '.sidebar-title')
        for decl in ('min-width: 0', 'overflow: hidden', 'text-overflow: ellipsis', 'white-space: nowrap'):
            self.assertIn(decl, title)
        self.assertIn('flex-shrink: 0', _rule(css, '.sidebar-close-btn'))


if __name__ == '__main__':
    unittest.main()
