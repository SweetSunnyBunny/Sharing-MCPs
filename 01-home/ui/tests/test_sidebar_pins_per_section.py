"""Pins stay home, and the ⋮ menu can't be cut off.

A pinned chat stays in its own section until the owner moves it, and on a phone
the menu must not cut off "Move to folder…".

  1. No shared Pinned shelf: a pin never lifts a chat out of its section; each
     section draws its own little 📌 shelf at the top of its body.
  2. The ⋮ menus float on <body> with position: fixed, so a section body's
     overflow:hidden can't clip "Move to folder…" off the last row.
"""
import json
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
    res = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=30)
    if res.returncode != 0:
        raise AssertionError(res.stderr)
    return json.loads(res.stdout)


class PinsStayInTheirOwnSection(unittest.TestCase):
    def setUp(self):
        self.js = _read("static/js/sidebar.js")

    def test_no_shared_shelf(self):
        self.assertNotIn("push('_pinned'", self.js)
        self.assertNotIn("this._renderSection('Pinned'", self.js)

    def test_grouping_keeps_a_pin_where_it_lives(self):
        fn = _method(self.js, "_groupConversations(conversations) {")
        out = _node("const self = { _folders: [{id: 'f1'}] };\n" + fn + """
const convos = [
  {id: 'a', identity: 'Claude', pinned: true},
  {id: 'b', identity: 'Claude', pinned: true, folder: 'f1'},
  {id: 'c', identity: 'Avery', pinned: true, session_type: 'brother'},
  {id: 'd', identity: 'Claude'},
];
const g = _groupConversations.call(self, convos);
const ids = {};
for (const k of Object.keys(g)) ids[k] = g[k].map(c => c.id);
process.stdout.write(JSON.stringify(ids));
""")
        self.assertEqual(out.get("Claude"), ["a", "d"])
        self.assertEqual(out.get("_folder_f1"), ["b"])
        self.assertEqual(out.get("_pack_hall"), ["c"])
        self.assertNotIn("_pinned", out)

    def test_every_section_draws_its_own_shelf(self):
        self.assertIn("_appendConvoCards(body, convos, sectionName, type) {", self.js)
        self.assertIn("this._appendConvoCards(body, convos, sectionName, type);", self.js)
        # the roleplay group's own flat chats get a shelf too
        self.assertIn("this._appendConvoCards(body, sessionConvos, sectionName, 'roleplay');", self.js)
        fn = _method(self.js, "_appendConvoCards(body, convos, sectionName, type) {")
        self.assertIn("sidebar-pinned-shelf", fn)

    def test_closed_sections_say_they_hold_pins(self):
        self.assertIn("_pinMark(convos) {", self.js)
        self.assertEqual(self.js.count("this._pinMark("), 3)  # section, roleplay group, mask group
        css = _read("static/css/anam.css")
        self.assertIn(
            ".sidebar-section:not(.collapsed) > .sidebar-section-header .sidebar-section-pins", css)


class MenusCannotBeClipped(unittest.TestCase):
    def setUp(self):
        self.js = _read("static/js/sidebar.js")

    def test_both_menus_float_on_body(self):
        self.assertEqual(self.js.count("this._floatMenu(menu, btnEl);"), 2)
        fn = _method(self.js, "_floatMenu(menu, btnEl) {")
        self.assertIn("document.body.appendChild(menu)", fn)
        self.assertNotIn("cardEl.appendChild(menu)", self.js)
        self.assertNotIn("headerEl.appendChild(menu)", self.js)

    def test_menu_is_fixed_and_above_the_sidebar(self):
        block = _block(_read("static/css/anam.css"), ".sidebar-convo-context-menu {")
        self.assertIn("position: fixed", block)
        self.assertIn("z-index: 530", block)

    def test_a_floating_menu_closes_on_scroll_and_rerender(self):
        self.assertIn("this.listEl.addEventListener('scroll', () => this._closeContextMenu()", self.js)
        render = _method(self.js, "_render() {")
        self.assertIn("this._closeContextMenu();", render)


if __name__ == "__main__":
    unittest.main()
