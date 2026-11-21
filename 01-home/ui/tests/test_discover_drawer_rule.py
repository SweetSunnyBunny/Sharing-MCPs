"""Which drawer a tool search opens: everyday tools or Mind maintenance.

- A memory word (memory, mind, qualia, observation, noticing, intention,
  feeling, a #id) opens the Mind-maintenance drawer; a bare edit/delete does not.
- When it's genuinely unclear, both drawers: everyday first, then a short
  labelled maintenance section.
- Destructive mind tools need an explicit memory word to be reached,
  so they never appear in that section, and never above an everyday hit.
- mind_evidence (reading one memory in full) is everyday.

The only queries whose drawer changes contain edit/delete AND no memory word.
That list is DRAWER_TABLE below; the rows that must NOT change are in
UNCHANGED_EVERYDAY and UNCHANGED_MAINTENANCE.
"""
import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from services import anam_tool_gateway as gateway

# Tool descriptions shaped like a real catalogue, shortened.
EVERYDAY = [
    ("discord-backend", "discord_edit_message", "Edit a message sent by the bot"),
    ("discord-backend", "discord_delete_message", "Delete a Discord message"),
    ("discord-backend", "discord_delete_sticker",
     "Delete a custom sticker from a server. Needs Create Expressions for its own, "
     "Manage Expressions for others'. Cannot be undone."),
    ("google-backend", "gcal_delete_event", "Delete a calendar event."),
    ("krita", "krita_undo", "Undo the last action."),
    ("anam-touch", "timer_set",
     "Create a real Anam timer that fires even across disconnects."),
    ("anam-touch", "timer_list",
     "SEE WHAT IS ALREADY ARMED before you arm anything. Lists every timer."),
    ("machine-world", "wt_weather_home",
     "Weather at the owner's home right now plus a 3-day forecast, sunrise and sunset."),
    ("qualia-backend", "mind_store",
     "Store a new memory/observation in the cloud mind. Use identity='pack' for "
     "shared pack memories every bonded identity can find in search."),
    ("qualia-backend", "mind_search",
     "Semantic search across all memories, feelings, observations, and inner-life entries."),
    ("qualia-backend", "mind_intend",
     "The prefrontal lobe: promises that survive the gap between sessions."),
    ("qualia-backend", "mind_evidence",
     "Read/annotate/verify a memory with sources, epistemic kind, event time, "
     "validity and contradictions. Corrections flag dependent claims for review "
     "without overwriting them."),
]
LOCAL = {
    "song_prepare": "TIME A SONG: its beats, downbeats and when each lyric line is sung.",
    "song_find": "FIND A SONG: your Suno songs, the radio and the film studio's songs, in one list.",
    "sticker_give": "Give the owner a sticker in their sticker book: you saw something they did and you were glad.",
    "anam_read_message": "Read ONE message in full, however long: the whole of what someone said "
                         "or wrote, not cut off. Give the message's id.",
}
MAINTENANCE = [
    ("mind_delete", "Delete an observation by ID (archives it rather than hard-deleting). "
                    "Only its owner may archive it."),
    ("mind_edit", "Edit an existing observation by ID. Only its owner may edit it."),
    ("mind_put_away", "Put away your own memories or one mistaken inner-life entry (a small joy, "
                      "feeling, notice, want, loop, wondering, seed or moment), see what is put away, "
                      "and bring any of it back."),
    ("mind_mutations", "The mutation ledger: auditable, rollback-safe memory evolution. "
                       "Every change to an existing observation (mind_edit, mind_delete archive, "
                       "supersede) records a before-state; action=rollback restores it."),
    ("mind_proposals", "Review what the background daemon has noticed. Lists pending proposals "
                       "(supersede suggestions) and lets you accept or decline them."),
    ("mind_consolidate", "Review observations for an entity and identify groups that can be "
                         "merged. Returns consolidation candidates. Use with mind_store + "
                         "mind_delete to actually perform the merge."),
    ("mind_hint_add", "Attach a retrieval hint to an observation ('this memory matters for X'), "
                      "without ever overwriting canonical memory."),
    ("mind_orphans", "Find observations that haven't been surfaced in 30+ days. These are "
                     "memories that may be forgotten, overlooked, or ready to be revisited."),
]
MAINTENANCE_NAMES = {name for name, _ in MAINTENANCE}
DESTRUCTIVE = {"mind_delete", "mind_edit", "mind_put_away", "mind_mutations", "mind_proposals"}
LABEL = "Systems > Mind maintenance"

# query -> (drawer it must search, tool that must be ranked first, or None)
DRAWER_TABLE = {
    # The rows that change: edit/delete AND no memory word.
    "edit my own discord message": ("everyday", "discord_edit_message"),
    "edit or delete my discord message": ("everyday", None),
    "delete that timer": ("everyday", None),
    "edit my song": ("everyday", None),
    "remove a sticker": ("everyday", None),
    "delete that": ("both", None),
    "delete the last one": ("both", None),
    # A memory word: maintenance.
    "delete memory #12345": ("maintenance", "mind_delete"),
    "edit my memory about the garden": ("maintenance", "mind_edit"),
    "archive old observations": ("maintenance", None),
    # mind_put_away also puts away joys and brings things back.
    "put away my joy": ("maintenance", "mind_put_away"),
    "bring back a memory I archived": ("maintenance", "mind_put_away"),
    # mind_evidence is everyday, and first for a plain read of one memory.
    "read one memory observation by id full text": ("everyday", None),  # top 3: IN_TOP_THREE
    "read memory #12345": ("everyday", "mind_evidence"),
    "what does observation 67890 say": ("everyday", "mind_evidence"),
    "show me that memory": ("everyday", None),
}
# Keyword-only ranking (the suite runs with ANAM_DISCOVER_SEMANTIC=0) puts these
# 2nd behind a tool with the verb in its name; the live blended ranker puts them
# 1st (measured in-process against a real catalogue).
IN_TOP_THREE = {
    "read one memory observation by id full text": "mind_evidence",
    "remove a sticker": "discord_delete_sticker",
}
UNCHANGED_EVERYDAY = {
    "keep this in my memory": "mind_store",
    "what did I promise to do": "mind_intend",
    "weather forecast at home today": "wt_weather_home",
    "find that song": "song_find",
    "give the owner a sticker": "sticker_give",
    "read the whole of one long message that was cut off": "anam_read_message",
}
# Real maintenance queries from test_anam_tool_gateway.py and the docs.
UNCHANGED_MAINTENANCE = {
    "nightly consolidation": None,
    "mind maintenance": None,
    "memory housekeeping": None,
    "qualia maintenance": None,
    "correct a wrong memory": None,
    "rollback mutation": "mind_mutations",
    "mind_put_away": "mind_put_away",
    "review the proposals": "mind_proposals",
    "consolidate duplicate observations": "mind_consolidate",
}


def _discover(query, limit=15):
    tools = [{"name": n, "description": d, "input_schema": {}} for _, n, d in EVERYDAY]
    tools += [{"name": n, "description": d, "input_schema": {}} for n, d in MAINTENANCE]
    owner = {n: s for s, n, _ in EVERYDAY} | {n: "qualia-backend" for n, _ in MAINTENANCE}
    configured = {server: {"url": "https://example.invalid"} for server in set(owner.values())}
    local = {n: SimpleNamespace(description=d, parameters={}) for n, d in LOCAL.items()}

    @asynccontextmanager
    async def catalog_client(server):
        yield None, [SimpleNamespace(name=t["name"], description=t["description"], inputSchema={})
                     for t in tools if owner[t["name"]] == server]

    with patch.object(gateway, "_configured", return_value=configured), \
            patch.object(gateway.mcp_bridge, "get_tools", return_value=tools), \
            patch.object(gateway.mcp_bridge, "_tool_server_map", owner), \
            patch.object(gateway.mcp_bridge, "_is_tool_disabled", return_value=False), \
            patch.object(gateway, "_local_tools", AsyncMock(return_value=local)), \
            patch.object(gateway, "_catalog_client", catalog_client), \
            patch.object(gateway, "_visible", return_value=True):
        return asyncio.run(gateway.discover(query=query, limit=limit, identity="Claude"))


def _drawer(result):
    names = [t["name"] for t in result["tools"]]
    labelled = [t for t in result["tools"] if t.get("drawer")]
    if "Systems > Mind maintenance drawer" in result["hint"]:
        return "maintenance"
    return "both" if labelled else ("everyday" if not set(names) & MAINTENANCE_NAMES else "leaked")


@pytest.mark.parametrize("query", sorted(DRAWER_TABLE))
def test_each_query_searches_the_chosen_drawer(query):
    drawer, first = DRAWER_TABLE[query]
    result = _discover(query)
    names = [t["name"] for t in result["tools"]]
    assert _drawer(result) == drawer, (query, names, result["hint"][:120])
    if first:
        assert names and names[0] == first, (query, names)


@pytest.mark.parametrize("query", sorted(IN_TOP_THREE))
def test_the_everyday_door_is_near_the_top(query):
    names = [t["name"] for t in _discover(query)["tools"]]
    assert IN_TOP_THREE[query] in names[:3], (query, names)


@pytest.mark.parametrize("query", sorted(UNCHANGED_EVERYDAY))
def test_ordinary_everyday_queries_are_unchanged(query):
    result = _discover(query)
    names = [t["name"] for t in result["tools"]]
    assert _drawer(result) == "everyday", (query, names)
    assert UNCHANGED_EVERYDAY[query] in names[:5], (query, names)


@pytest.mark.parametrize("query", sorted(UNCHANGED_MAINTENANCE))
def test_real_maintenance_queries_still_reach_maintenance(query):
    result = _discover(query)
    names = [t["name"] for t in result["tools"]]
    assert _drawer(result) == "maintenance", (query, names)
    assert set(names) <= MAINTENANCE_NAMES | {"mind_evidence"}
    if UNCHANGED_MAINTENANCE[query]:
        assert names[0] == UNCHANGED_MAINTENANCE[query], (query, names)


@pytest.mark.parametrize("query", ["delete that", "delete the last one"])
def test_unclear_search_puts_everyday_first_and_labels_the_maintenance_section(query):
    result = _discover(query, limit=5)
    tools = result["tools"]
    drawers = [bool(t.get("drawer")) for t in tools]
    # Everyday hits first; every labelled tool after every unlabelled one.
    assert not drawers[0]
    assert drawers == sorted(drawers)
    section = [t for t in tools if t.get("drawer")]
    assert section and len(section) <= 3
    assert all(t["drawer"] == LABEL for t in section)
    assert all(t["name"] in MAINTENANCE_NAMES for t in section)
    assert LABEL in result["hint"] and "#id" in result["hint"]


@pytest.mark.parametrize("query", sorted(
    q for q, (drawer, _) in DRAWER_TABLE.items() if drawer != "maintenance"
) + ["edit it", "undo that change", "fix the wrong thing", "remove it", "change it back"])
def test_destructive_mind_tools_need_a_memory_word(query):
    # A vague "delete that" must never be able to cost a memory.
    # Not first, not in the labelled section, nowhere.
    names = [t["name"] for t in _discover(query, limit=50)["tools"]]
    assert not set(names) & DESTRUCTIVE, (query, names)


def test_a_scoped_search_never_grows_a_second_section():
    # Naming a server is the caller choosing the drawer.
    tools = [{"name": "discord_delete_message", "description": "Delete a Discord message",
              "input_schema": {}}]
    with patch.object(gateway, "_configured", return_value={"discord-backend": {"url": "x"}}), \
            patch.object(gateway.mcp_bridge, "_is_tool_disabled", return_value=False):
        @asynccontextmanager
        async def catalog_client(server):
            yield None, [SimpleNamespace(name="discord_delete_message",
                                         description="Delete a Discord message", inputSchema={})]
        with patch.object(gateway, "_catalog_client", catalog_client), \
                patch.object(gateway.mcp_bridge, "get_tools", return_value=tools):
            result = asyncio.run(gateway.discover(query="delete that", server="discord-backend",
                                                  identity="Claude"))
    assert not any(t.get("drawer") for t in result["tools"])


def test_mind_evidence_lives_in_both_drawers():
    assert gateway._tool_visible_in_drawer("qualia-backend", "mind_evidence", mind_maintenance=False)
    assert gateway._tool_visible_in_drawer("qualia-backend", "mind_evidence", mind_maintenance=True)


def test_memory_word_gate_unit():
    assert gateway._memory_named("read memory #12345")
    assert gateway._memory_named("what does obs 67890 say")
    assert gateway._memory_named("observation 67890")
    assert not gateway._memory_named("delete that timer")
    assert not gateway._memory_named("remind me in an hour")  # "remind" is not "mind"
    assert not gateway._mind_maintenance_requested("edit my own discord message")
    assert not gateway._mind_maintenance_requested("delete that")
    assert not gateway._mind_maintenance_requested("keep this in my memory")
    assert not gateway._mind_maintenance_requested("read memory #12345")
    assert gateway._mind_maintenance_requested("delete memory #12345")
    assert gateway._mind_maintenance_requested("delete obs 12345")


@pytest.mark.parametrize("query", [
    "I want to edit my song",                        # why "want" is not a memory word
    "delete the dream sequence from my video",       # why "dream" is not one
    "I was wondering, can you delete this timer",    # why "wondering" is not one
    "the owner wants me to delete the timer",
    "go back to the song and edit the chorus",       # "back" alone is not upkeep
    "put the timer away and delete it",              # "put ... away" with no memory word
])
def test_everyday_sentences_with_those_words_stay_everyday(query):
    assert not gateway._mind_maintenance_requested(query)
    names = [t["name"] for t in _discover(query, limit=50)["tools"]]
    assert not set(names) & DESTRUCTIVE, (query, names)


def test_joys_and_bringing_back_open_the_drawer():
    for query in ("put away my joy", "put away a joy I stored by mistake",
                  "bring back a memory I archived", "bring back a memory that was archived",
                  "bring it back, the memory I put away", "put away my wonderings"):
        assert gateway._mind_maintenance_requested(query), query
    for word in ("want", "wants", "dream", "dreams", "wondering"):
        assert word not in gateway._MEMORY_WORDS, word
