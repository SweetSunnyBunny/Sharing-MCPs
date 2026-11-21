"""Reply tags must survive a reply that talks about reply tags in backticks or code blocks."""

import re

from services.face_store import parse_face_tag
from services.orb_store import parse_orb_tag
from services.tag_masking import mask_code, find_tag_spans


# A reply that mentions the tags in prose and in a code block, then sets real ones at the end.
POISONED = (
    "Here is how the parser reads a reply: it looks for a "
    "`<face>` tag and an `<orb>` tag after any code is set aside. Both are optional.\n\n"
    "```\n<face>NOT_A_REAL_FACE</face>\n<orb>#000000 solid still | nope</orb>\n```\n\n"
    "<face>(◕‿◕) | pleased the puzzle came out</face>\n"
    "<orb>#BF4A2F slow pulse | settled and glad</orb>"
)


def test_mask_code_preserves_length_exactly():
    """Callers slice the original text by offsets found in the mask, so the mask
    must keep the same length."""
    for sample in (POISONED, "", "no code here", "`a`", "```\nx\n```", "`unclosed"):
        assert len(mask_code(sample)) == len(sample)


def test_inline_code_mention_cannot_open_a_face_tag():
    _, face, note = parse_face_tag(POISONED)
    assert face == "(◕‿◕)"
    assert note == "pleased the puzzle came out"


def test_fenced_block_decoy_is_not_applied():
    _, face, _ = parse_face_tag(POISONED)
    assert face != "NOT_A_REAL_FACE"
    _, orb = parse_orb_tag(POISONED)
    assert orb and orb["color"] == "#BF4A2F"


def test_orb_survives_the_same_poisoning():
    _, orb = parse_orb_tag(POISONED)
    assert orb is not None
    assert orb["color"] == "#BF4A2F"
    assert orb["feeling"] == "settled and glad"


def test_backticked_prose_is_left_visible():
    """The parser must not eat the words around the tags: only the real tags go."""
    cleaned, _, _ = parse_face_tag(POISONED)
    assert "`<face>` tag" in cleaned
    assert "```" in cleaned
    assert "pleased the puzzle" not in cleaned


def test_poisoned_face_is_dropped_not_stored():
    """Belt and braces: markup in a face means poisoned, so store nothing."""
    _, face, _ = parse_face_tag("<face>`code` | note</face>")
    assert face is None


def test_a_plain_tag_with_no_code_still_works():
    """The ordinary case must be untouched by all of this."""
    cleaned, face, note = parse_face_tag("hello <face>^_^ | warm</face> there")
    assert face == "^_^" and note == "warm"
    assert "^_^" not in cleaned and "hello" in cleaned and "there" in cleaned


def test_find_tag_spans_returns_original_text_not_masked():
    pat = re.compile(r"<face>\s*(.+?)\s*</face>", re.IGNORECASE | re.DOTALL)
    spans = find_tag_spans("x `<face>fake</face>` y <face>real</face>", pat)
    assert len(spans) == 1
    assert spans[0][2] == "real"


VOICE_POISONED = (
    "A `<voice>` tag in backticks is only a mention. The reply text passes "
    "through chat_turn_finalize, then discord_mentions_bridge, then "
    "platform_bridge, and each one must skip code before it looks for a pair.\n\n"
    "<voice>[softly] Supper is ready.</voice>"
)


def test_voice_tag_in_backticks_does_not_bill_the_whole_reply():
    """A prose mention must not drag the whole explanation into ElevenLabs: only the
    real tag's few words are spoken, never the file names around it."""
    from services.chat_turn_finalize import extract_voice_text

    got = extract_voice_text(VOICE_POISONED)
    assert got == "[softly] Supper is ready."
    assert "chat_turn_finalize" not in got
    assert len(got) < 40


def test_unclosed_voice_still_fails_closed():
    """An opening voice tag with no closing tag speaks nothing."""
    from services.chat_turn_finalize import extract_voice_text

    assert extract_voice_text("I meant to say <voice>[softly] see you soon") is None


def test_ordinary_voice_tag_untouched():
    from services.chat_turn_finalize import extract_voice_text

    assert extract_voice_text("hi <voice>[warmly] hey you</voice> x") == "[warmly] hey you"


def test_two_real_voice_tags_both_captured():
    from services.chat_turn_finalize import extract_voice_text

    got = extract_voice_text("<voice>one</voice> mid <voice>two</voice>")
    assert got == "one two" and "mid" not in got
