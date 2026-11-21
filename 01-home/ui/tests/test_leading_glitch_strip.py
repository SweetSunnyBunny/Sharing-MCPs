"""Regression tests for the leading glitch-token stripper."""

from services.chat_flow import strip_leading_glitch_token as strip


def test_strips_glitch_word_butted_to_markup():
    assert strip("market[smiles, a little tired] That makes sense.") == (
        "[smiles, a little tired] That makes sense."
    )


def test_strips_glitch_word_butted_to_capital():
    assert strip("marketSure, I will look at the settings") == "Sure, I will look at the settings"


def test_strips_glitch_word_before_space_capital():
    # The junk word goes; the separate narration after it stays.
    # Only the high-confidence glitch token is stripped, never sentence content.
    assert strip("window Checking the new message now.Right, one moment").startswith(
        "Checking the new message now."
    )


def test_leaves_action_opener_untouched():
    s = "*stretches and taps the desk twice*"
    assert strip(s) == s


def test_leaves_tone_tag_opener_untouched():
    s = "[calm, even] Half past nine, and the kettle is on."
    assert strip(s) == s


def test_leaves_capitalized_opener_untouched():
    s = "Sure thing. Good afternoon."
    assert strip(s) == s


def test_leaves_lowercase_word_with_punctuation_untouched():
    # "well," is a lowercase word followed by a comma, not a capital or markup: real.
    s = "well, the delivery came early and I missed it."
    assert strip(s) == s


def test_leaves_lowercase_sentence_untouched():
    # Two lowercase words in a row, no capital follows the first: real text.
    s = "right so this is the plan for today"
    assert strip(s) == s


def test_empty_and_none_safe():
    assert strip("") == ""
    assert strip(None) is None
