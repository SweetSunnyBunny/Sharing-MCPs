"""Sidebar previews skip an opening *action* (services/session_manager.py, where
get_conversations cuts the preview), so the sidebar shows the first spoken words."""
from services.session_manager import _skip_opening_action as skip


def test_action_then_words_shows_the_words():
    t = "*I slide the map across the table.* Here's the route we talked about."
    assert skip(t) == "Here's the route we talked about."


def test_whole_message_is_action_loses_only_its_stars():
    assert skip("*I open the window a little.*") == "I open the window a little."


def test_underscore_action_too():
    assert skip("_waves from the doorway_ Back already?") == "Back already?"


def test_single_word_emphasis_is_kept():
    assert skip("*Really* good news today.") == "*Really* good news today."


def test_plain_text_untouched():
    assert skip("No stars here.") == "No stars here."
    assert skip("") == ""
