"""Guard for the glyph-slot icons on the canvas library, emoji and GIF buttons.

Canvas library, tray emoji and tray GIF default to an emoji/text glyph.
The fall vibe swaps in painted PNGs via app.js GLYPH_SLOTS and
_applyGlyphSlotIcons; every other vibe keeps the glyph.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = (ROOT / "static/js/app.js").read_text(encoding="utf-8")
INDEX = (ROOT / "static/index.html").read_text(encoding="utf-8")


def _fall_block():
    m = re.search(r"'fall':\s*\{(.*?)\n        \},", APP, re.S)
    assert m, "THEME_APP_ICONS.fall not found"
    return m.group(1)


def test_fall_has_painted_glyph_art_on_disk():
    block = _fall_block()
    for slot in ("canvas", "emoji", "gif"):
        m = re.search(rf"{slot}:\s*'(/static/[^']+)'", block)
        assert m, f"fall has no {slot} art"
        assert (ROOT / m.group(1).lstrip("/")).is_file(), m.group(1)


def test_glyph_slots_point_at_real_buttons():
    for btn in ("canvas-library-btn", "emoji-btn", "gif-btn"):
        assert f"'#{btn}'" in APP
        assert f'id="{btn}"' in INDEX


def test_theme_loop_applies_glyph_slots():
    body = APP[APP.index("_applyAppButtonIcons(preset) {"):]
    body = body[: body.index("\n    },")]
    assert "this._applyGlyphSlotIcons(themed)" in body


def test_other_vibes_keep_their_glyphs():
    # Only fall carries glyph art; halloween and the pink default do not.
    m = re.search(r"'halloween':\s*\{(.*?)\},", APP, re.S)
    assert m and not re.search(r"\b(canvas|emoji|gif):", m.group(1))
