"""Calling a tool by its name, plain-word errors, and the "in your hands" card.

A companion who knows a tool's name should be able to call it straight away,
without a discover step first. The gateway finds the server from the tool name,
accepts `arguments` as an object or JSON text, and answers a wrong call in plain
words that name the argument to change, instead of errors like
"Invalid arguments at <root>: required".
"""

import asyncio
import json
import time
from contextlib import asynccontextmanager
from functools import wraps
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiosqlite
import pytest
from mcp.types import CallToolResult, TextContent

from services import anam_tool_gateway as gateway
from services import tool_hands

SEND_DM = {
    "type": "object",
    "properties": {"identity": {"type": "string"}, "user_id": {"type": "string"},
                   "content": {"type": "string"}, "weight": {"enum": ["light", "medium", "heavy"]}},
    "required": ["identity", "user_id", "content"], "additionalProperties": False,
}


def async_test(fn):
    @wraps(fn)
    def run(*args, **kwargs):
        return asyncio.run(fn(*args, **kwargs))
    return run


def _client_for(tools_by_server, calls):
    @asynccontextmanager
    async def context(server):
        async def call_tool(name, args, **_kw):
            calls.append((server, name, args))
            return CallToolResult(content=[TextContent(type="text", text="ok")])
        yield SimpleNamespace(
            list_tools=AsyncMock(return_value=[
                SimpleNamespace(name=name, inputSchema=schema, description="")
                for name, schema in tools_by_server[server].items()
            ]),
            call_tool=call_tool,
        )
    return context


@pytest.fixture
def house(tmp_path):
    """Two servers, as the bridge would know them."""
    tools = {
        "discord-backend": {"discord_send_dm": SEND_DM},
        "qualia-backend": {"mind_store": {"type": "object", "properties": {
            "identity": {"type": "string"}, "content": {"type": "string"}}, "required": ["identity", "content"]}},
    }
    calls = []
    owner = {name: server for server, names in tools.items() for name in names}
    with patch.object(gateway.tool_result_store, "DB_PATH", tmp_path / "jobs.db"), \
            patch.object(gateway, "_JOBS", {}), patch.object(gateway, "_STALE_CLIENTS", {}), \
            patch.object(gateway, "_WAIT_SECONDS", .5), \
            patch.object(gateway, "_configured", return_value={name: {"url": "https://x.invalid"} for name in tools}), \
            patch.object(gateway.mcp_bridge, "_is_tool_disabled", return_value=False), \
            patch.object(gateway.mcp_bridge, "_tool_server_map", owner), \
            patch.object(gateway, "_local_tools", AsyncMock(return_value={})), \
            patch.object(gateway, "_client", _client_for(tools, calls)):
        yield calls


@async_test
async def test_a_tool_is_called_by_its_name_alone(house):
    result = await gateway.invoke("", "mind_store", {"content": "kept"}, "claude")
    assert not result["isError"]
    assert house == [("qualia-backend", "mind_store", {"content": "kept", "identity": "Claude"})]


@async_test
async def test_a_short_server_name_is_enough(house):
    await gateway.invoke("qualia", "mind_store", {"content": "kept"}, "claude")
    await gateway.invoke("discord", "discord_send_dm", {"user_id": "1", "content": "hi"}, "claude")
    assert [call[0] for call in house] == ["qualia-backend", "discord-backend"]
    listing = await gateway.discover(server="qualia", identity="claude")
    assert [tool["name"] for tool in listing["tools"]] == ["mind_store"]


@async_test
async def test_a_wrong_tool_name_is_answered_with_the_real_ones(house):
    with pytest.raises(ValueError) as caught:
        await gateway.invoke("", "mind_stor", {"content": "x"}, "claude")
    assert "mind_store (qualia-backend)" in str(caught.value)
    assert "Nothing was run" in str(caught.value)
    with pytest.raises(ValueError) as caught:
        await gateway.invoke("pigeon-post", "mind_store", {}, "claude")
    assert "qualia-backend" in str(caught.value) and "pigeon-post" in str(caught.value)
    # the server was named, the tool does not live there: its real drawer is listed
    result = await gateway.invoke("discord-backend", "send_letter", {}, "claude")
    assert result["isError"] and "discord_send_dm" in result["content"][0]["text"]
    assert house == []


@async_test
async def test_browser_tools_called_by_name_go_to_the_callers_own_browser(house):
    # browser_close by name alone must not land on another server that shares the name.
    shared = {"browser_close": "MCP_DOCKER", "browser_navigate": "MCP_DOCKER"}
    with patch.object(gateway, "_configured", return_value={"playwright-claude": {}, "MCP_DOCKER": {}}), \
            patch.object(gateway.mcp_bridge, "_tool_server_map", shared):
        assert await gateway._find_server("", "browser_close", "Claude") == "playwright-claude"
        assert await gateway._find_server("", "browser_navigate", "Claude") == "playwright-claude"


@async_test
async def test_wrong_arguments_say_what_to_change_and_never_echo_a_value(house):
    # a common miss: `message` where the tool wants `content`
    result = await gateway.invoke("", "discord_send_dm", {"user_id": "1", "message": "TOP-SECRET"}, "claude")
    text = result["content"][0]["text"]
    assert result["isError"] and house == []
    assert "missing content" in text
    assert "no argument called message (did you mean content?)" in text
    assert "It takes: user_id*, content*, weight" in text
    assert "identity" not in text          # the caller never has to send its own identity
    assert "TOP-SECRET" not in text

    result = await gateway.invoke("", "discord_send_dm", {"user_id": "1", "content": "hi", "weight": "TOP-SECRET"}, "claude")
    text = result["content"][0]["text"]
    assert "weight must be one of: light, medium, heavy" in text and "TOP-SECRET" not in text


@async_test
async def test_the_toolbox_takes_arguments_as_an_object_or_as_json_text():
    from fastmcp import Client
    from scripts import anam_gateway_mcp as adapter
    sent = []

    async def request(payload):
        sent.append(payload)
        return {"status": "running", "job_id": "j"}

    with patch.object(adapter, "_request", request), patch.object(adapter, "BOUND_IDENTITY", "Claude"):
        async with Client(adapter.mcp) as client:
            await client.call_tool("anam", {"operation": "invoke", "tool": "mind_store", "arguments": {"content": "a"}})
            await client.call_tool("anam", {"operation": "invoke", "tool": "mind_store", "arguments": '{"content": "b"}'})
            await client.call_tool("anam", {"operation": "invoke", "tool": "mind_store", "arguments_json": '{"content": "c"}'})
            bad = await client.call_tool(
                "anam", {"operation": "invoke", "tool": "mind_store", "arguments": '{"content": '}, raise_on_error=False)
            described = (await client.list_tools())[0].description
    assert [call["arguments"] for call in sent] == [{"content": "a"}, {"content": "b"}, {"content": "c"}]
    assert all(call["server"] == "" and call["identity"] == "Claude" for call in sent)
    assert bad.is_error and "not valid JSON" in bad.content[0].text
    assert "Just call it" in described and "Discover before invoking" not in described


def _audit_row(identity, tool, arguments, age_days=1):
    summary = json.dumps({"operation": "invoke", "server": "s", "tool": tool, "arguments_json": json.dumps(arguments)})
    return (identity, "conv", "chat", "mcp__anam-gateway__anam", summary[:200], "", int(time.time()) - age_days * 86400)


@async_test
async def test_the_hands_card_is_the_callers_own_usage_with_real_signatures(house):
    db = await aiosqlite.connect(":memory:")
    await db.execute("CREATE TABLE tool_audit (id INTEGER PRIMARY KEY, identity TEXT, conversation_id TEXT, "
                     "source TEXT, tool_name TEXT, input_summary TEXT, output_head TEXT, created_at_epoch INTEGER)")
    await db.execute("CREATE TABLE discord_search_channels (channel_id TEXT, channel_name TEXT)")
    rows = (
        [_audit_row("Claude", "mind_store", {"content": "x"})] * 9
        + [_audit_row("Claude", "discord_send_dm", {"user_id": "900000000000000002", "content": "x"})] * 5
        + [_audit_row("Claude", "retired_tool", {})] * 8          # no longer in the catalog
        + [_audit_row("Claude", "browser_navigate", {"url": "x"})] * 4
        + [_audit_row("Claude", "mind_search", {"query": "x"})] * 2  # under the bar
        + [_audit_row("Sage", "mind_store", {"content": "x"})] * 50
        + [_audit_row("Claude", "mind_store", {"content": "x"}, age_days=90)] * 50  # too old to count
    )
    await db.executemany("INSERT INTO tool_audit (identity, conversation_id, source, tool_name, input_summary, "
                         "output_head, created_at_epoch) VALUES (?,?,?,?,?,?,?)", rows)
    live = {  # what is connected right now: retired_tool is not
        "mind_store": ("qualia-backend", {"type": "object", "properties": {
            "identity": {"type": "string"}, "content": {"type": "string"}}, "required": ["identity", "content"]}),
        "discord_send_dm": ("discord-backend", SEND_DM),
        "mind_search": ("qualia-backend", {"type": "object", "properties": {"query": {"type": "string"}}}),
    }
    try:
        with patch.object(tool_hands, "_catalog", AsyncMock(return_value=live)):
            card = await tool_hands.build_hands_card(db, "Claude")
            nothing = await tool_hands.build_hands_card(db, "Atlas")
    finally:
        await db.close()
    lines = card.splitlines()
    assert lines and lines[0].startswith("[IN YOUR HANDS, Claude")
    tools = [line.strip() for line in lines if line.startswith("  ") and "(" in line and "anam(" not in line]
    assert tools == [
        "mind_store(content*)",
        "discord_send_dm(user_id*, content*, weight=light|medium|heavy)   your usual: user_id 900000000000000002",
    ]
    assert '"weight": "medium"' in card and "never a number" in card   # the example call carries a WORD
    assert "browser_navigate   your own Chrome" in card
    assert "retired_tool" not in card and "mind_search" not in card
    assert 'tool="mind_store"' in card and "no lookup first" in card
    assert "identity*" not in card   # the identity is filled in automatically
    assert nothing == ""             # an identity with no history gets no invented card


@async_test
async def test_the_hook_puts_hands_above_the_map_and_survives_a_failure():
    from services import context_hooks

    ctx = SimpleNamespace(db=object(), identity="Claude")
    with patch.object(tool_hands, "hands_card", AsyncMock(return_value="[IN YOUR HANDS, Claude: ...]")):
        text = await context_hooks._hook_tool_warning(ctx)
    assert text.startswith("[IN YOUR HANDS, Claude")
    assert text.index("[IN YOUR HANDS") < text.index("[TOOLBOX MENU")
    assert "Know a tool's name? Call it" in text

    with patch.object(tool_hands, "hands_card", AsyncMock(side_effect=RuntimeError("db gone"))):
        text = await context_hooks._hook_tool_warning(ctx)
    assert text.startswith("[TOOLBOX MENU")


def test_the_menu_names_each_drawers_tools_but_only_real_ones():
    # The menu notes name what to reach for first, in backticks. With tools
    # callable by name, the menu shows those names as handles; a word from the
    # prose that is not a connected tool never appears as one.
    from services import context_hooks

    live = {"mind_store", "mind_search", "discord_send_dm", "watch_tap", "watch_inbox", "watch_status",
            "timer_list", "timer_set", "phone_notify", "photo_to_frame", "reach_brother"}
    card = context_hooks._build_tool_index_card("codex", "Claude", live_tools=live)
    lines = card.splitlines()
    under = {}
    for index, line in enumerate(lines):
        if line.startswith("      - Claude >"):
            block = []
            for nxt in lines[index + 1:]:
                if not nxt.startswith("          · "):
                    break
                block.append(nxt.strip())
            under[line.strip()] = block
    qualia = under["- Claude > Qualia"]
    assert qualia[-1] == "· tools: mind_store, mind_search"          # mind_context etc. are not connected here
    reach = under["- Claude > Reach Owner > wrist, timer, phone, photo frame"][-1]
    assert reach == "· tools: watch_tap, watch_inbox, timer_list, timer_set, phone_notify, photo_to_frame"
    assert "· tools: reach_brother" in under["- Claude > Companions > Crosstalk"]
    assert "(mcp:" not in card and "qualia-backend" not in card      # still drawers, never a server chart
    # with nothing connected the menu is exactly what it was
    plain = context_hooks._build_tool_index_card("codex", "Claude")
    assert "· tools:" not in plain and plain == context_hooks._build_tool_index_card("codex", "Claude", live_tools=set())


STUDIO_TOOLS = (
    "song_find song_folder song_prepare song_hear_gaps lyric_video_start shot_map music_video_assemble "
    "film_look film_render_start film_render_status film_still_probe video_cut video_dress picture_grade "
    "picture_palette picture_finish script_make drama_mix voice_trim studio_publish media_save media_info "
    "print_make portrait_meter words_check figure_take note_write read_text studio_tidy").split()


def test_every_studio_tool_has_a_handle_in_the_create_drawer():
    # Each Create path names its own tools, so no studio tool is left named only in prose
    # because one leaf held more names than a path shows.
    from services import context_hooks

    live = set(STUDIO_TOOLS) | {"look", "video_watch", "video_look", "photo_generate"}
    card = context_hooks._build_tool_index_card("codex", "Claude", live_tools=live)
    lines = card.splitlines()
    start = lines.index(next(l for l in lines if l.startswith("  • Create:")))
    end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith("  • "))
    create = lines[start:end]
    shown = [n.strip() for l in create if l.strip().startswith("· tools: ")
             for n in l.split("tools: ", 1)[1].split(",")]
    assert sorted(set(STUDIO_TOOLS) - set(shown)) == []
    for l in create:
        if l.strip().startswith("· tools: "):
            assert len(l.split("tools: ", 1)[1].split(",")) <= context_hooks._MENU_TOOLS_PER_PATH
    watching = create.index("      - Claude > Audio and video") + 1
    assert create[watching].strip().startswith("· For WATCHING something you were sent")
    assert "film_look" in create[watching]
    # a path's own tools are still only names that are connected right now
    fewer = context_hooks._build_tool_index_card("codex", "Claude", live_tools={"song_find"})
    assert "· tools: song_find\n" in fewer + "\n" and "song_prepare" not in fewer.split("Songs", 1)[1].split("- Claude >", 1)[0]


# ── closed choices printed inline, so nobody guesses a number ──

def test_closed_choices_are_printed_inline_from_enum_or_an_exact_opening_list():
    sig = tool_hands._signature({"type": "object", "properties": {
        "identity": {"type": "string"},
        "content": {"type": "string"},
        "weight": {"type": ["string", "number"], "description": "light, medium or heavy (default medium). Send the word."},
        "mode": {"enum": ["a", "b"]},
        "edit_weight": {"type": "string", "description": "New weight: light, medium or heavy."},
        "feel": {"type": "string", "description": "One word: whisper, present, strong or overwhelming (default present). More."},
        "source": {"type": "string", "description": "derived | manual | imported (default manual)"},
    }, "required": ["identity", "content"]})
    assert sig == ("content*, weight=light|medium|heavy, mode=a|b, edit_weight=light|medium|heavy, "
                   "feel=whisper|present|strong|overwhelming, source=derived|manual|imported")


def test_prose_long_lists_and_numbers_keep_the_bare_name():
    for prop in (
        {"type": "string", "description": "Optional memory territory: self, us, craft, body, kin, philosophy, emotional, episodic"},
        {"type": "string", "description": "Optional, default relational_context_hint (the general one). One of: a, b"},
        {"type": "string", "description": "list (default), accept, or reject"},          # "(default)" inside the list
        {"type": "string", "description": "Send light, medium or heavy here."},          # not at the very start
        {"type": "number", "description": "light, medium or heavy."},                   # not a word-taking argument
        {"enum": ["one", "two", "three", "four", "five", "six"]},                       # more than five
        {"enum": ["a-very-long-choice-name", "b"]},                                     # too long to stay compact
        {"enum": [1, 2, 3]},                                                             # numbers are not words
        {"type": "string", "description": "Ranking influence 0-1 (default 0.5)"},
    ):
        assert tool_hands._choices(prop) == [], prop
