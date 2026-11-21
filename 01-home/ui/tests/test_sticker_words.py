"""services/sticker_words.py: advice notes for a sticker's reason line (empty praise, scolding, echoes)."""
from services.sticker_words import proof


def codes(notes):
    return [n.split(":", 1)[0] for n in notes]


def test_seen_line_is_clean():
    assert proof("You fed the ducks at four, the whole loaf, one crumb at a time.", []) == []


def test_bike_line_is_clean():
    assert proof("You swapped the bike tyre yourself and kept the old tube for patches.", []) == []


def test_empty_praise_flagged():
    assert "verdict_only" in codes(proof("Great job today, so very proud of you!", []))


# Praising something pushed through is welcome, so a chore line is clean.
# The flag hunts for words that measure the owner against a standard instead.
def test_pushing_through_is_praise_not_a_flag():
    assert proof("You mowed the lawn even though it was muggy.", []) == []
    assert proof("Even after a slow morning, you still came and played.", []) == []
    assert proof("Despite the noise next door, you finished the chapter at nine.", []) == []


def test_scold_flagged():
    assert "scold_shaped" in codes(proof("You finally fixed the shelf.", []))
    assert "scold_shaped" in codes(proof("You paid the bill on time today.", []))
    assert "scold_shaped" in codes(proof("You got everything done before lunch.", []))
    assert "scold_shaped" in codes(proof("Week two of your streak, the plants and the post.", []))


def test_echo_flagged():
    old = ["You told me the plan for the weekend and what worried you about it."]
    assert "echo" in codes(proof("You told me what worried you about the weekend and the plan for it today.", old))


def test_self_is_not_an_echo():
    line = "You phoned the garage before the rain came in."
    assert proof(line, [line]) == []


def test_never_raises_on_junk():
    assert proof("", []) == []
    assert proof(None, []) == []
