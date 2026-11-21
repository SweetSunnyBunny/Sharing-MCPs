"""Sticky hover on touch screens.

On a touch screen a tap fires :hover and it stays until the next tap somewhere else, so a tapped pill or
button kept its hover look. Every :hover in anam.css now lives inside
@media (hover: hover) and (pointer: fine), so only a real mouse sees it. Rules that already sit in an
@media (hover: none) block are the older hand-made touch overrides and are allowed.
"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _blocks(css):
    """(prelude, enclosing preludes) for every block, skipping comments and strings."""
    i, n, start, ctx, out = 0, len(css), 0, [], []
    while i < n:
        if css.startswith('/*', i):
            i = css.find('*/', i + 2) + 2
            continue
        c = css[i]
        if c in '"\'':
            j = i + 1
            while css[j] != c:
                j += 2 if css[j] == '\\' else 1
            i = j + 1
            continue
        if c == '{':
            ctx.append(re.sub(r'/\*.*?\*/', '', css[start:i], flags=re.S).strip())
            start = i + 1
        elif c == '}':
            pre = ctx.pop()
            out.append((pre, list(ctx)))
            start = i + 1
        i += 1
    return out


class HoverIsGatedForTouch(unittest.TestCase):
    def test_every_hover_in_anam_css_is_mouse_only(self):
        with open(os.path.join(ROOT, 'static', 'css', 'anam.css'), encoding='utf-8') as f:
            css = f.read()
        loose = []
        for pre, ctx in _blocks(css):
            if ':hover' not in pre or pre.startswith('@'):
                continue
            if any(p.startswith('@media') and 'hover' in p for p in ctx):
                continue
            loose.append(' '.join(pre.split()))
        self.assertEqual(loose, [], 'wrap these in @media (hover: hover) and (pointer: fine)')

    def test_braces_balance(self):
        with open(os.path.join(ROOT, 'static', 'css', 'anam.css'), encoding='utf-8') as f:
            css = re.sub(r'/\*.*?\*/', '', f.read(), flags=re.S)
        self.assertEqual(css.count('{'), css.count('}'))


if __name__ == '__main__':
    unittest.main()
