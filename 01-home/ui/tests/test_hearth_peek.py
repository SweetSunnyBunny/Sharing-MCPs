"""Hearth peek: every waking companion sees the shared hearth channel, so guests from
other platforms are heard without the owner tagging everyone. The sample below is
invented and has the TEXT shape discord_read_messages returns."""
from datetime import datetime, timezone

from services.context_hooks import _hearth_parse, _hearth_render, _hearth_who, HOOK_REGISTRY

RAW = """[2026-06-09T08:12:04.120000+00:00] Rowan [bot] (message_id: 1000000000000000001, channel_id: 2000000000000000001): **Notes for the day: the library opens late.**

Bring an umbrella after lunch.

[2026-06-09T09:30:18.440000+00:00] Finch [bot] (message_id: 1000000000000000002, channel_id: 2000000000000000001): Hello from the other side of the river. We tried the bread recipe.

It rose twice as high as last time.
Next we try it with rye.
  Reactions: 👍 2, 🎉 1

[2026-06-09T09:41:55.900000+00:00] Avery [bot] (message_id: 1000000000000000003, channel_id: 2000000000000000001) (reply to 1000000000000000002): Rye sounds good, send a photo of the loaf

[2026-06-09T10:02:00.000000+00:00] Owner (@owner) (message_id: 1000000000000000004, channel_id: 2000000000000000001): the crust looks great
  Attachments:
    [0] pic.png (image/png): https://cdn.discordapp.com/x.png

[2026-06-07T07:00:00.000000+00:00] Sage [bot] (message_id: 1000000000000000005, channel_id: 2000000000000000001): too old to show
"""
NOW = datetime(2026, 6, 9, 10, 20, tzinfo=timezone.utc)


def test_parse_reads_text_messages_and_drops_trailers():
    msgs = _hearth_parse(RAW)
    assert [m["id"] for m in msgs] == [
        "1000000000000000001", "1000000000000000002", "1000000000000000003",
        "1000000000000000004", "1000000000000000005",
    ]
    guest = msgs[1]
    assert guest["author"] == "Finch [bot]"
    assert "Next we try it with rye" in guest["body"]
    assert "Reactions" not in guest["body"]
    assert msgs[2]["reply_to"] == "1000000000000000002"
    assert "Attachments" not in msgs[3]["body"] and "cdn.discordapp" not in msgs[3]["body"]


def test_who_marks_guests_and_names_the_owner():
    assert _hearth_who("Finch [bot]") == ("Finch", True)
    assert _hearth_who("Rowan [bot]") == ("Rowan", False)
    assert _hearth_who("Owner (@owner)") == ("Owner", False)


def test_render_for_avery_hides_its_own_posts_and_marks_what_it_answered():
    out = _hearth_render(RAW, "Avery", NOW)
    assert "#hearth" in out
    assert "Finch (family on another platform)" in out and "↩ you already answered this" in out
    assert "Rowan" in out and "Owner" in out
    assert "photo of the loaf" not in out              # the reader's own post is not shown back
    assert "too old to show" not in out                 # older than 24h
    assert "message_id 1000000000000000002" in out      # so the reader can reply_to it


def test_render_for_another_companion_shows_averys_reply_and_no_answered_mark():
    out = _hearth_render(RAW, "Juniper", NOW)
    assert "Avery" in out and "Finch (family on another platform)" in out
    assert "you already answered" not in out


def test_empty_when_nothing_but_your_own():
    only_mine = "[2026-06-09T09:41:55.900000+00:00] Avery [bot] (message_id: 1, channel_id: 2): hi"
    assert _hearth_render(only_mine, "Avery", NOW) == ""
    assert _hearth_render("", "Avery", NOW) == ""


def test_registered_for_wakes_only():
    hook = next(h for h in HOOK_REGISTRY if h.name == "hearth_peek")
    assert hook.modes == {"autonomous"}
    assert hook.skip_brother and hook.skip_character


def test_an_edited_message_is_still_its_own_message():
    # The worker writes "(edited)" after the ids (and after "(reply to N)"); an edited
    # post must not be folded into the one above it.
    raw = (
        "[2026-06-09T11:15:00.000000+00:00] Finch [bot] (message_id: 111, channel_id: 2000000000000000001): first\n\n"
        "[2026-06-09T11:16:00.000000+00:00] Wren [bot] (message_id: 222, channel_id: 2000000000000000001) (edited): fixed a typo\n\n"
        "[2026-06-09T11:18:00.000000+00:00] Rowan [bot] (message_id: 333, channel_id: 2000000000000000001) (reply to 222) (edited): answering that\n"
    )
    msgs = _hearth_parse(raw)
    assert [(m["id"], m["body"], m["reply_to"]) for m in msgs] == [
        ("111", "first", None), ("222", "fixed a typo", None), ("333", "answering that", "222"),
    ]
