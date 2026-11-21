"""#tweet-feed lines: unbroken links, and the tweet's own words.

A feed line should say WHAT was tweeted, with a working link, not only THAT
something was tweeted.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from services import context_hooks as ch


FEED_POST = {
    "content": "Hey @everyone, **ExampleUser123** just posted a new Tweet! "
    "<https://twitter.com/ExampleUser123/status/1000000000000000001>",
    "embeds": [],
}


def test_angle_bracket_link_is_not_broken():
    title, url = ch._autofeed_item_from_message(FEED_POST)
    assert url == "https://twitter.com/ExampleUser123/status/1000000000000000001"
    assert "<" not in title and ">" not in title
    assert "ExampleUser123" in title


def test_plain_link_still_works():
    title, url = ch._autofeed_item_from_message(
        {"content": "look https://example.com/a?b=1 neat"}
    )
    assert url == "https://example.com/a?b=1"


def test_tweet_url_pattern():
    assert ch._TWEET_URL_RE.match("https://twitter.com/ExampleUser123/status/1")
    assert ch._TWEET_URL_RE.match("https://x.com/AnotherUser_/status/22")
    assert not ch._TWEET_URL_RE.match("https://example.com/status/1")


def test_non_tweet_url_fetches_nothing():
    assert asyncio.run(ch._autofeed_tweet_text("https://example.com/x")) == ""


# What discord_read_messages really returns: TEXT. The first two blocks are
# shaped like #tweet-feed and #video-feed posts; the tests fill in
# a recent timestamp.
LIVE_TWEET = "\n".join([
    "[{ts}] FeedBot [bot] (message_id: 2000000000000000001, channel_id: 900000000000000007): "
    "Hey @everyone, **ExampleUser123** just posted a new Tweet!",
    "<https://twitter.com/ExampleUser123/status/1000000000000000002>",
    "  Embed: Look at this neat little trick! https://t.co/Example123",
    "    Image: https://pbs.twimg.com/profile_images/1000000000000000003/example_400x400.jpg",
    "",
])
LIVE_VIDEO = "\n".join([
    "[{ts}] VideoBot [bot] (message_id: 2000000000000000002, channel_id: 900000000000000010): "
    "New video from **Anthropic** 🎬",
    "**Introducing Claude Fable 5**",
    "https://www.youtube.com/watch?v=abcdEFGH123",
    "  Embed: Introducing Claude Fable 5 — Claude Fable 5 is our most capable model yet",
    "    Image: https://i.ytimg.com/vi/abcdEFGH123/maxresdefault.jpg",
    "",
])
BARE_TWEET = (
    "[{ts}] FeedBot [bot] (message_id: 1, channel_id: 900000000000000007): "
    "Hey @everyone, **ExampleUser123** just posted a new Tweet! "
    "<https://twitter.com/ExampleUser123/status/1000000000000000001>\n"
)


def _run_hook(by_channel, tweet_text="Happy Monday, everyone"):
    """Run the hook against {channel_id: [(block, hours_old), ...]}."""
    now = datetime.now(timezone.utc)
    fetched = []

    async def fake_call_tool(name, args, timeout=None):
        assert "response_format" not in args  # the worker has no JSON mode
        blocks = by_channel.get(args["channel_id"], [])
        return "\n".join(
            block.format(ts=(now - timedelta(hours=age)).isoformat()) for block, age in blocks
        )

    async def fake_text(url):
        fetched.append(url)
        return tweet_text

    class Ctx:
        identity = "Claude"

    with patch("services.mcp_bridge.mcp_bridge.call_tool", side_effect=fake_call_tool), \
         patch.object(ch, "_autofeed_tweet_text", side_effect=fake_text), \
         patch.object(ch, "_AUTOFEED_CHANNELS", [("tweet-feed", "900000000000000007"),
                                                 ("video-feed", "900000000000000010")]):
        return asyncio.run(ch._hook_autofeed(Ctx())), fetched


def test_hook_reads_the_text_the_worker_really_sends():
    # The worker answers in TEXT, not JSON; a hook that json.loads it shows nothing,
    # so this test feeds it the real text shape.
    out, fetched = _run_hook({
        "900000000000000007": [(LIVE_TWEET, 2)],
        "900000000000000010": [(LIVE_VIDEO, 3)],
    })
    assert "#tweet-feed" in out and "#video-feed" in out
    assert "https://twitter.com/ExampleUser123/status/1000000000000000002" in out
    assert "1000000000000000002>" not in out
    # the tweet's own words came from the feed message itself: no outside fetch
    assert "“Look at this neat little trick! https://t.co/Example123”" in out
    assert fetched == []
    # a video line is its title and link, without the embed blurb or thumbnail
    assert "**Introducing Claude Fable 5** — https://www.youtube.com/watch?v=abcdEFGH123" in out
    assert "ytimg" not in out and "pbs.twimg" not in out and "most capable model" not in out


def test_bare_tweet_link_still_fetches_its_words():
    out, fetched = _run_hook({"900000000000000007": [(BARE_TWEET, 1)]})
    assert fetched == ["https://twitter.com/ExampleUser123/status/1000000000000000001"]
    assert "“Happy Monday, everyone”" in out


def test_old_posts_are_left_out():
    out, _ = _run_hook({"900000000000000007": [(LIVE_TWEET, 72)]})
    assert out == ""
