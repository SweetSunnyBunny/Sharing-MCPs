"""The live Discord map: every server, category and channel each bot can see, as markdown."""

from services.discord_server_map import render_live_map


def _sample():
    return {
        "_refreshed_at": "2026-03-02T09:15:00Z",
        "Claude": {"servers": [{
            "name": "Example Server", "id": "111",
            "categories": [
                {"category": "Text Channels", "channels": [
                    {"id": "222", "name": "general", "type": "text",
                     "topic": "The main room"},
                    {"id": "333", "name": "Voice Room", "type": "voice"},
                ]},
                {"category": "Empty", "channels": []},
            ],
        }]},
        "Atlas": {"servers": []},
    }


def test_lists_every_channel_with_its_id():
    md = render_live_map(_sample())
    assert "## Claude" in md
    assert "### Example Server (guild 111)" in md
    assert "general: `222` — The main room" in md
    assert "Voice Room [voice]: `333`" in md


def test_skips_empty_categories_and_metadata_keys():
    md = render_live_map(_sample())
    assert "Empty" not in md
    assert "## _refreshed_at" not in md
    assert "Refreshed: 2026-03-02T09:15:00Z" in md


def test_bot_with_no_servers_says_so():
    md = render_live_map(_sample())
    assert "## Atlas\n_No servers visible to this bot._" in md
