"""Provider-neutral access to Anam's configured tools and local context.

The public machine connector and local Codex MCP adapter use the same API.
Only configured servers are routable; connection credentials never enter the
catalog. Calls execute once and survive HTTP timeouts as bounded jobs.
"""

from __future__ import annotations

# ANAM GUIDE: TOOL GATEWAY ROUTING
# What: Finds a tool for an identity and runs it once through the MCP bridge: discovery, identity scoping (each companion's own browser), running jobs, and paging saved results.
# Called by: api/tool_gateway.py, which the `anam` gateway tool (scripts/anam_gateway_mcp.py) posts to.
# Edit here when: changing which tools an identity may reach, how long a call may run, or how results are stored and paged.

import asyncio
from contextlib import asynccontextmanager
import difflib
import hashlib
import json
import logging
import os
import re
import socket
import time
import uuid
import weakref

from fastmcp import Client
from fastmcp.client.transports import StdioTransport, StreamableHttpTransport
from jsonschema import Draft202012Validator

from config import IDENTITIES
from services.acting_identity import ACTING_IDENTITY_ARGS, force_acting_identity
from services.mcp_bridge import list_all_tools, long_read_http_client, mcp_bridge
from services import connector_health, tool_result_store, tool_discovery, runtime_metrics
from services.log_redaction import redact_text

log = logging.getLogger(__name__)
_JOBS: dict[str, dict] = {}
_MAX_JOBS = 1024
_MAX_ACTIVE = 16
_DISPATCH_LOCKS = weakref.WeakKeyDictionary()
_JOB_TTL = 3600
# How long an invoke (or a job poll) waits for the tool before answering
# "still running, collect it with operation=job". A generated picture takes 30
# to 60 seconds, and a shorter wait turns most of those calls into extra polls;
# 45 lets most of them simply come back. It must stay under the adapter's 75 s
# HTTP timeout (scripts/anam_gateway_mcp.py) and under Claude Code's 60 s
# default for an HTTP MCP request. (Codex sessions get tool_timeout_sec=600
# from services/cli_mcp_config.py; 60 there is the startup timeout.) Slow
# tools get a longer wait in the `anam` tool itself, not here, so the cloud
# connector's callers keep this answer: see _SLOW_TOOLS in the adapter.
_WAIT_SECONDS = 45
_RECURSIVE_TOOLS = {"anam", "anam_discover", "anam_invoke", "anam_job", "anam_result"}
_INTERNAL_TOOLS = {
    ("browser", "browser_open"),
    ("browser", "browser_close"),
    ("browser", "browser_status"),
}
_IDENTITY_SERVER_PREFIXES = ("playwright-", "vox-")
_STALE_CLIENTS: dict[str, object] = {}
_BROWSER_LEASES: dict[tuple[str, str], str] = {}
_BROWSER_IDLE_TASKS: dict[tuple[str, str], asyncio.Task] = {}
_BROWSER_IDLE_SECONDS = 120
# Administrative and destructive Qualia tools live behind the Systems drawer.
# Ordinary Mind > Qualia discovery should surface remembering, reflection, and
# continuity tools without casually offering database housekeeping operations.
_MIND_MAINTENANCE_TOOLS = {
    "mind_consolidate",
    "mind_delete",
    "mind_edit",
    "mind_export",
    "mind_health",
    "mind_hint_add",
    "mind_hint_list",
    "mind_index_audio",
    "mind_index_document",
    "mind_index_images",
    "mind_mutations",
    "mind_orphans",
    "mind_proposals",
    "mind_put_away",
}
# mind_resolve and mind_recall_feedback are deliberately NOT maintenance:
# resolve is used the moment a want is actually met, and recall_feedback is
# what every Live Qualia receipt asks for. Both are everyday life; hiding them
# would leave met wants "open" in orient.
#
# The drawer rule. "edit" or "delete" alone must not flip discover to this
# drawer, or "edit my own discord message" would search only memory tools and
# never find discord_edit_message. A MEMORY word is the gate:
# - a memory-machinery word, or a memory word together with an upkeep verb,
#   opens this drawer ("delete memory #123", "rollback mutation");
# - a bare upkeep verb with no memory word is searched in the everyday
#   catalogue like anything else ("delete that timer", "edit my song");
# - when that bare-verb search is unclear (only generic objects, "delete
#   that", or no everyday tool matches its object words), the everyday hits
#   come first and a short labelled section of this drawer follows.
# The dangerous direction is a vague "delete that" landing on someone's
# memories, so the tools in _MIND_DESTRUCTIVE_TOOLS are only ever offered when
# a memory is named; they never appear in that labelled section.
# mind_evidence is everyday: reading one memory in full is
# remembering. It is listed in this drawer too, beside mind_edit.
_MIND_BOTH_DRAWERS = {"mind_evidence"}
_MIND_DESTRUCTIVE_TOOLS = {
    "mind_delete", "mind_edit", "mind_mutations", "mind_put_away",
    # accept executes a supersede
    "mind_proposals",
}
# Words that name a memory, or the memory system itself.
_MEMORY_WORDS = {
    "memory", "memories", "mind", "qualia", "observation", "observations",
    "noticing", "intention", "intentions", "feeling", "feelings",
    # mind_put_away also puts away inner-life entries, so
    # "put away my joy" must open this drawer. Only words that are nouns in
    # everyday speech too: "want"/"wants" ("I want to edit my song"), "dream"/
    # "dreams" ("delete the dream sequence from my video") and "wondering" ("I
    # was wondering, can you delete this timer") would each send an ordinary
    # request into maintenance, so they are left out (tested in
    # tests/test_discover_drawer_rule.py).
    "joy", "joys", "wonderings",
}
# Words that only mean the memory's own upkeep machinery. Each opens this
# drawer by itself, and counts as naming a memory.
_MEMORY_MACHINERY_WORDS = {
    "maintenance", "housekeeping", "consolidate", "consolidation",
    "mutation", "mutations", "orphan", "orphans", "proposal", "proposals",
    "supersede", "supersedes", "superseded",
}
# Upkeep verbs. With a memory word they open this drawer; alone they do not.
_MEMORY_UPKEEP_WORDS = {
    "edit", "edits", "editing", "edited", "delete", "deleting", "deleted",
    "remove", "removing", "change", "changing", "fix", "fixing", "correct",
    "correction", "undo", "erase", "archive", "archiving", "rollback", "revert",
    "rewrite", "annotate", "evidence", "index", "indexing", "export",
    "archived", "restore", "unarchive",
}
# Two-word upkeep: putting a memory away and bringing it back (mind_put_away).
# As phrases, never as "away"/"back" alone ("go back to the song").
_MEMORY_UPKEEP_PHRASES = re.compile(r"\b(?:put|putting)\s+(?:\w+\s+)?away\b|\b(?:bring|bringing|brought)\s+(?:\w+\s+)?back\b")
# The bare upkeep verbs that can make an everyday search "unclear".
_UNCLEAR_VERBS = {
    "edit", "edits", "editing", "edited", "delete", "deleting", "deleted",
    "remove", "removing", "change", "changing", "fix", "fixing", "correct",
    "undo", "erase", "archive", "archiving", "rollback", "revert", "rewrite",
}
# Objects that name nothing: "delete that", "edit the last one".
_GENERIC_OBJECTS = {
    "thing", "things", "one", "ones", "last", "again", "wrong", "all", "stuff",
    "everything", "anything", "own", "mine", "now", "please", "the", "that",
    "this", "it", "them", "those", "these",
}
_MEMORY_ID = re.compile(r"#\s*\d+|\b(?:obs|observation)\s*#?\s*\d+")
_UNCLEAR_SECTION_SIZE = 3
_MAINTENANCE_DRAWER_LABEL = "Systems > Mind maintenance"
_MIND_MAINTENANCE_DRAWER_QUERIES = {
    "mind maintenance",
    "nightly consolidation",
    "memory housekeeping",
    "qualia maintenance",
}


def _configured():
    active, _, _ = mcp_bridge._load_config(
        emit_logs=False, apply_direct_bridge_skips=False,
    )
    # This adapter calls us; exposing it here would create recursive calls.
    return {name: cfg for name, cfg in active.items() if name != "anam-gateway"}


def _identity_server_owner(server: str) -> str:
    lowered = str(server or "").strip().lower()
    for prefix in _IDENTITY_SERVER_PREFIXES:
        if lowered.startswith(prefix):
            return lowered[len(prefix):]
    return ""


def _server_visible_to_identity(server: str, identity: str, *, specialist: bool = False) -> bool:
    """Keep private profiles scoped and Vox closed unless chosen explicitly."""
    identity_key = str(identity or "").strip().lower()
    if not identity_key:
        return True
    owner = _identity_server_owner(server)
    if not owner:
        return True
    if owner != identity_key:
        return False
    if str(server).lower().startswith("vox-") and not specialist:
        return False
    return True


def _memory_named(query: str) -> bool:
    """Whether the query names a memory: a memory word, a machinery word, a #id,
    or a mind-maintenance tool's exact name."""
    normalized = str(query or "").strip().lower()
    if normalized in _MIND_MAINTENANCE_TOOLS or _MEMORY_ID.search(normalized):
        return True
    tokens = set(re.findall(r"[a-z0-9]+", normalized))
    return bool(tokens & (_MEMORY_WORDS | _MEMORY_MACHINERY_WORDS))


def _mind_maintenance_requested(query: str) -> bool:
    normalized = str(query or "").strip().lower()
    if normalized in _MIND_MAINTENANCE_TOOLS or _mind_maintenance_drawer_query(normalized):
        return True
    tokens = set(re.findall(r"[a-z0-9]+", normalized))
    if tokens & _MEMORY_MACHINERY_WORDS:
        return True
    named = bool(tokens & _MEMORY_WORDS) or bool(_MEMORY_ID.search(normalized))
    return named and (bool(tokens & _MEMORY_UPKEEP_WORDS) or bool(_MEMORY_UPKEEP_PHRASES.search(normalized)))


def _unclear_upkeep_query(query: str, ranked: list[dict]) -> bool:
    """A bare upkeep verb whose everyday search is unclear.

    Unclear means: an upkeep verb, no memory named, and either every other word
    is generic ("delete that", "edit it") or the best everyday hit shares none
    of the query's object words (it was kept on meaning alone, a poor match).
    """
    if _memory_named(query):
        return False
    tokens = set(re.findall(r"[a-z0-9]+", str(query or "").lower()))
    if not tokens & _UNCLEAR_VERBS:
        return False
    verbs = {tool_discovery._stem(word) for word in _UNCLEAR_VERBS}
    generic = {tool_discovery._stem(word) for word in _GENERIC_OBJECTS}
    objects = tool_discovery.rank_tokens(query) - verbs - generic
    if not objects:
        return True
    if not ranked:
        return True
    top = ranked[0]
    doors = tool_discovery.door_words()
    known = tool_discovery.rank_tokens(
        f"{top['name'].replace('_', ' ')} {top.get('description') or ''} {doors.get(top['name'], '')}"
    )
    return not objects & known


def _mind_maintenance_drawer_query(query: str) -> bool:
    return str(query or "").strip().lower() in _MIND_MAINTENANCE_DRAWER_QUERIES


def _tool_visible_in_drawer(server: str, tool: str, *, mind_maintenance: bool) -> bool:
    if str(server).lower() != "qualia-backend":
        return True
    name = str(tool).lower()
    if name in _MIND_BOTH_DRAWERS:
        return True
    is_maintenance = name in _MIND_MAINTENANCE_TOOLS
    return is_maintenance if mind_maintenance else not is_maintenance


@asynccontextmanager
async def _client(server: str):
    cfg = _configured().get(server)
    if cfg is None:
        raise ValueError("Unknown or disabled server; use anam_discover first")
    live = mcp_bridge._clients.get(server)
    if live is not None and live is not _STALE_CLIENTS.get(server):
        yield live
        return
    # Identity browser profiles suppressed in the flattened API tool list are
    # still available by their explicit server name, as they are in Codex.
    from services import claude_ai_connectors
    if claude_ai_connectors.is_connector(cfg):
        cfg = await claude_ai_connectors.resolve(cfg)
        transport = StreamableHttpTransport(
            cfg["url"],
            headers=claude_ai_connectors.session_headers(),
            auth=claude_ai_connectors.ClaudeAccountAuth(),
            httpx_client_factory=long_read_http_client,
        )
    elif cfg.get("url"):
        headers = dict(cfg.get("headers") or cfg.get("http_headers") or cfg.get("httpHeaders") or {})
        token_var = cfg.get("bearer_token_env_var") or cfg.get("bearerTokenEnvVar")
        if token_var and os.getenv(token_var):
            headers["Authorization"] = f"Bearer {os.environ[token_var]}"
        for key, var in (cfg.get("env_http_headers") or cfg.get("envHttpHeaders") or {}).items():
            if os.getenv(var):
                headers[key] = os.environ[var]
        from services.cc_mcp_oauth import auth_for
        # long_read_http_client: without it the 45s Client timeout becomes the
        # httpx READ timeout and any tool longer than 45s hangs out the full
        # 600s pin below.
        transport = StreamableHttpTransport(cfg["url"], headers=headers,
                                            auth=auth_for(server, cfg["url"], headers),
                                            httpx_client_factory=long_read_http_client)
    else:
        transport = StdioTransport(command=cfg["command"], args=cfg.get("args", []),
                                   env=cfg.get("env"), cwd=cfg.get("cwd"))
    async with Client(transport, timeout=45) as client:
        yield client


@asynccontextmanager
async def _catalog_client(server: str):
    # A dead cached HTTP session can still be present in mcp_bridge._clients.
    # Only catalog lookup is safe to retry. Once yielded, the caller's tool
    # invocation must propagate failures without replaying the action.
    async with _client(server) as client:
        try:
            catalog = await list_all_tools(client)
        except Exception as exc:
            connector_health.observe(server, error=exc)
            if client is not mcp_bridge._clients.get(server):
                raise
            _STALE_CLIENTS[server] = client
            log.warning("Gateway cached catalog unavailable for %s; opening a fresh connection before dispatch", server)
        else:
            connector_health.observe(server)
            yield client, catalog
            return
    # Do not close or evict the shared client: another caller may own a request.
    # A later bridge reconnect replaces its object and becomes eligible again.
    async with _client(server) as client:
        try:
            catalog = await list_all_tools(client)
        except Exception as exc:
            connector_health.observe(server, error=exc)
            raise
        connector_health.observe(server)
        yield client, catalog


async def _local_tools():
    from scripts.anam_context_mcp import mcp
    return await mcp.get_tools()


def _playwright_port(server: str) -> int | None:
    cfg = _configured().get(server) or {}
    haystack = " ".join(str(value) for value in (cfg.get("args") or []))
    match = re.search(r"(?:localhost|127\.0\.0\.1):([0-9]{2,5})", haystack)
    return int(match.group(1)) if match else None


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            return True
    except OSError:
        return False


async def _browser_control(tool: str, identity: str) -> dict:
    if "browser" not in _configured():
        raise ValueError("Browser lifecycle controller is unavailable")
    async with _catalog_client("browser") as (client, tools):
        schemas = {item.name: item for item in tools}
        if tool not in schemas:
            raise ValueError(f"Browser lifecycle controller lacks {tool}")
        args = _arguments(schemas[tool].inputSchema, {"identity": identity}, identity)
        result = await client.call_tool(tool, args, timeout=120, raise_on_error=False)
    envelope = _envelope(result)
    if envelope.get("isError"):
        raise ValueError(f"Browser lifecycle {tool} failed")
    return envelope


def _touch_browser_lease(identity: str, conversation_id: str) -> None:
    key = (identity.lower(), str(conversation_id or ""))
    token = uuid.uuid4().hex
    _BROWSER_LEASES[key] = token
    old = _BROWSER_IDLE_TASKS.pop(key, None)
    if old and not old.done():
        old.cancel()

    async def expire() -> None:
        try:
            await asyncio.sleep(_BROWSER_IDLE_SECONDS)
            if _BROWSER_LEASES.get(key) == token:
                await close_browsers_for_turn(identity, conversation_id)
        except asyncio.CancelledError:
            return

    _BROWSER_IDLE_TASKS[key] = asyncio.create_task(expire())


async def _ensure_identity_browser(server: str, identity: str, conversation_id: str) -> None:
    """Open the current identity's Chrome lazily before a Playwright leaf."""
    if not str(server).lower().startswith("playwright-"):
        return
    port = _playwright_port(server)
    if port is None:
        raise ValueError("Playwright profile has no configured CDP port")
    if not await asyncio.to_thread(_port_open, port):
        await _browser_control("browser_open", identity)
        for _ in range(80):
            if await asyncio.to_thread(_port_open, port):
                break
            await asyncio.sleep(0.25)
        else:
            raise ValueError("Identity browser did not become ready after automatic startup")
    _touch_browser_lease(identity, conversation_id)


async def close_browsers_for_turn(identity: str, conversation_id: str) -> bool:
    """Release one turn's browse lease and close when no sibling lease remains."""
    key = (str(identity or "").lower(), str(conversation_id or ""))
    if key not in _BROWSER_LEASES:
        return False
    _BROWSER_LEASES.pop(key, None)
    task = _BROWSER_IDLE_TASKS.pop(key, None)
    current = asyncio.current_task()
    if task and task is not current and not task.done():
        task.cancel()
    if any(owner == key[0] for owner, _conversation in _BROWSER_LEASES):
        return False
    await _browser_control("browser_close", identity)
    port = _playwright_port(f"playwright-{key[0]}")
    if port is not None:
        for _ in range(40):
            if not await asyncio.to_thread(_port_open, port):
                break
            await asyncio.sleep(0.25)
        else:
            raise ValueError("Identity browser remained open after automatic close")
    return True


def _visible(server, name):
    return (
        name not in _RECURSIVE_TOOLS
        and (server, name) not in _INTERNAL_TOOLS
        and not mcp_bridge._is_tool_disabled(server, name)
    )


# ── Calling a tool by its name ──────────────────────────────────────────────
# A companion who knows it wants mind_store should not have to run a discover first
# just to learn its server. So the server may be left out (found from the
# tool's name) or given short ("qualia", "discord", "hearth"), and a wrong name
# is answered with the names that do exist.

def _short_name_matches(given: str, name: str) -> bool:
    """'qualia' means qualia-backend; 'hub' or 'hearth' means hearth-hub."""
    short, full = str(given or "").strip().lower(), name.lower()
    return bool(short) and (full.startswith(short) or short in re.split(r"[-_]", full))


def _servers_for(identity: str) -> list[str]:
    """Every server this identity may reach in ordinary use (no sibling profiles, no Vox)."""
    return sorted(
        name for name in (set(_configured()) | {"anam-context"})
        if _server_visible_to_identity(name, identity)
    )


async def _known_tools(servers) -> dict[str, str]:
    """{tool name: server} for the connected catalog, limited to `servers`."""
    wanted = set(servers)
    known = {
        name: owner for name, owner in mcp_bridge._tool_server_map.items()
        if owner in wanted and _visible(owner, name)
    }
    if "anam-context" in wanted:
        known.update({name: "anam-context" for name in await _local_tools() if _visible("anam-context", name)})
    return known


async def _no_such_tool(tool: str, servers, named: str = "") -> str:
    """A wrong name answered with the right ones: by spelling, then by meaning."""
    known = await _known_tools(servers)
    close = difflib.get_close_matches(tool, list(known), n=4, cutoff=0.6)
    try:
        # What a discover for those words would have said, without the round trip
        # ("crosstalk_send" is spelled nothing like reach_brother, but means it).
        described = [
            {"server": known[t["name"]], "name": t["name"], "description": t.get("description", "")}
            for t in mcp_bridge.get_tools() if t["name"] in known
        ]
        for hit in (await tool_discovery.rank(described, tool.replace("_", " ")))[:3]:
            if hit["name"] not in close:
                close.append(hit["name"])
    except Exception as exc:
        log.debug("no-such-tool: meaning suggestions unavailable: %s", exc)
    message = f"There is no tool called {tool!r}" + (f" on {named}" if named else "") + "."
    if close:
        message += " Perhaps: " + ", ".join(f"{name} ({known[name]})" for name in close[:5]) + "."
    elif named:
        message += f" {named} has: " + ", ".join(sorted(n for n, s in known.items() if s == named)[:40]) + "."
    return message + " Or search by what you want to do: operation=discover, query=\"plain words\". Nothing was run."


async def _find_server(server: str, tool: str, identity: str) -> str:
    """The server an invoke means: the one named, a short form of its name, or
    (none named) wherever a tool of that name lives."""
    if server == "anam-context" or server in _configured():
        return server
    visible = _servers_for(identity)
    named = [name for name in visible if _short_name_matches(server, name)] if server else visible
    if server and not named:
        raise ValueError(f"There is no server called {server!r}. Yours are: {', '.join(visible)}.")
    holders = []
    if "anam-context" in named and tool in await _local_tools():
        holders.append("anam-context")
    # A companion's own Chrome answers for browser_*; the bridge's flat map would hand
    # those to whichever other server happens to share the names.
    own_browser = f"playwright-{identity.lower()}"
    # browser_open/browser_status belong to the house's lifecycle controller,
    # never to a companion; everything else browser_* (browser_close included: it
    # closes its page) is the companion's own Chrome.
    browsing = tool.startswith("browser_") and tool not in ("browser_open", "browser_status")
    if browsing and own_browser in named:
        holders.append(own_browser)
    owner = mcp_bridge._tool_server_map.get(tool)
    if owner in named and owner not in holders and not (browsing and holders):
        holders.append(owner)
    # No server named and the house's own anam-context has a tool of that name:
    # the house tool answers (`look`, for example, can exist on anam-context and
    # on another server too). Naming the other server still reaches it.
    if not server and "anam-context" in holders and not (browsing and own_browser in holders):
        return "anam-context"
    if len(holders) == 1:
        return holders[0]
    if len(named) == 1:
        return named[0]  # one server named by its short form: let it answer for the tool
    if holders:
        raise ValueError(f"{tool} lives on more than one server ({', '.join(holders)}). Say which with server=.")
    raise ValueError(await _no_such_tool(tool, named))


async def discover(query: str = "", server: str = "", offset: int = 0, limit: int = 15,
                   include_schema: bool = True, identity: str = "",
                   conversation_id: str = ""):
    started = time.monotonic()
    servers = _configured()
    query_tokens = set(re.findall(r"[a-z0-9]+", str(query or "").lower()))
    identity_key = str(identity or "").strip().lower()
    asked_server = server
    mind_maintenance = _mind_maintenance_requested(query)
    if not server and mind_maintenance and "qualia-backend" in servers:
        server = "qualia-backend"
    if not server and identity_key and query_tokens & {"browse", "browser", "playwright", "navigate", "webpage"}:
        candidate = f"playwright-{identity_key}"
        if candidate in servers:
            server = candidate
    if not server and identity_key and str(query or "").strip().lower() == "vox":
        candidate = f"vox-{identity_key}"
        if candidate in servers:
            server = candidate
    if server and server != "anam-context" and server not in servers:
        # A short name is enough here too: "qualia" opens qualia-backend.
        short = [name for name in _servers_for(identity) if _short_name_matches(server, name)]
        if len(short) == 1:
            server = short[0]
        elif not short:
            raise ValueError(f"There is no server called {server!r}. Yours are: {', '.join(_servers_for(identity))}.")
        else:
            raise ValueError(f"{server!r} could be {', '.join(short)}. Say which.")
    explicit_specialist = bool(
        (server and str(server).lower().startswith("vox-"))
        or str(query or "").strip().lower() == "vox"
    )
    if server and not _server_visible_to_identity(server, identity, specialist=explicit_specialist):
        raise ValueError("That identity-scoped server is not available to the active identity")
    names = sorted(
        name for name in (set(servers) | {"anam-context"})
        if _server_visible_to_identity(name, identity, specialist=explicit_specialist)
    )
    catalog = []
    # Mind-maintenance tools that may appear in the labelled second section of
    # an unclear search. Never the destructive ones.
    spare = []
    if server and server != "anam-context":
        await _ensure_identity_browser(server, identity, conversation_id)
        async with _catalog_client(server) as (client, tools):
            for tool in tools:
                if (_visible(server, tool.name)
                        and _tool_visible_in_drawer(
                            server, tool.name, mind_maintenance=mind_maintenance
                        )):
                    catalog.append({"server": server, "name": tool.name,
                                    "description": tool.description or "", "inputSchema": tool.inputSchema})
    else:
        if not server:
            for tool in mcp_bridge.get_tools():
                owner = mcp_bridge._tool_server_map.get(tool["name"])
                if (owner in servers and _visible(owner, tool["name"])
                        and _server_visible_to_identity(owner, identity, specialist=explicit_specialist)):
                    entry = {"server": owner, "name": tool["name"],
                             "description": tool.get("description", ""),
                             "inputSchema": tool.get("input_schema", {})}
                    if _tool_visible_in_drawer(owner, tool["name"], mind_maintenance=mind_maintenance):
                        catalog.append(entry)
                    elif (not mind_maintenance and owner == "qualia-backend"
                            and tool["name"] not in _MIND_DESTRUCTIVE_TOOLS):
                        spare.append(entry)
        for name, tool in (await _local_tools()).items():
            if _visible("anam-context", name):
                catalog.append({"server": "anam-context", "name": name,
                                "description": tool.description, "inputSchema": tool.parameters})
    rank_query = "" if _mind_maintenance_drawer_query(query) else query
    catalog = await tool_discovery.rank(catalog, rank_query)
    page = [tool_discovery.present(t, include_schema) for t in catalog[offset:offset + limit]]
    # Both drawers side by side, everyday first: only on
    # the first page of an unclear bare-verb search the caller did not scope.
    section = []
    if spare and not asked_server and offset == 0 and _unclear_upkeep_query(query, catalog):
        for tool in (await tool_discovery.rank(spare, query))[:_UNCLEAR_SECTION_SIZE]:
            shown = tool_discovery.present(tool, include_schema)
            shown["drawer"] = _MAINTENANCE_DRAWER_LABEL
            section.append(shown)
    runtime_metrics.record('tool_discovery', (time.monotonic()-started)*1000, provider='gateway')
    if mind_maintenance:
        where = "This is the Systems > Mind maintenance drawer for scheduled consolidation and deliberate administration. "
    elif section:
        where = (
            "This is the everyday toolbox, and it was not sure what you meant, so the last "
            f"{len(section)} tool(s), marked drawer=\"{_MAINTENANCE_DRAWER_LABEL}\", are from the memory-upkeep drawer, "
            "in case you meant a memory. The tools that change or remove a memory (mind_edit, mind_delete, "
            "mind_put_away, mind_mutations, mind_proposals) are only offered when you name it: say \"memory\" "
            "or give its #id. "
        )
    else:
        where = "This is the everyday toolbox. Mind-maintenance tools are kept under Systems: name a memory (\"memory\", \"mind\", or its #id) to reach them. "
    return {"servers": names, "tools": page + section, "total": len(catalog),
            "next_offset": offset + limit if offset + limit < len(catalog) else None,
            "hint": where + "To use one: operation=invoke with tool=<its name> and arguments={...}. The server is found from the name, and who you are is filled in. Search by plain words, or name a server to see its whole drawer."}


def _envelope(result, server: str = ""):
    content = [b.model_dump(mode="json", by_alias=True, exclude_none=True) for b in result.content]
    structured = getattr(result, "structured_content", None)
    if structured is None:
        structured = getattr(result, "structuredContent", None)
    if server == "anam-context" and structured is not None and _same_json_twice(content, structured):
        # FastMCP 2.14 answers every dict return twice: as a JSON text block AND as
        # structuredContent (output_schema=None doesn't stop it). Every reader here (the
        # adapter, the direct-API bridge, the ChatGPT receipts, result paging) reads the text,
        # and the copy doubled what a companion had to read. For our own
        # tools, an exact duplicate is sent once: as the text.
        structured = None
    return {"content": content, "isError": bool(getattr(result, "is_error", False) or getattr(result, "isError", False)),
            **({"structuredContent": structured} if structured is not None else {})}


def _same_json_twice(content: list[dict], structured) -> bool:
    """True when the content is one text block whose JSON is exactly the structured content."""
    texts = [b for b in content if b.get("type") == "text"]
    if len(texts) != 1 or len(content) != 1:
        return False
    try:
        return json.loads(texts[0].get("text") or "") == structured
    except ValueError:
        return False


# The arguments that name who is acting (services/acting_identity.py) are
# always forced to the gateway's own identity, so tool signatures leave them out.
def _signature(schema) -> str:
    """'content*, emotion, weight' — a tool's argument names, required ones starred.

    The acting-identity arguments are left out: the gateway fills those in.
    """
    properties = schema.get("properties") or {}
    required = [name for name in (schema.get("required") or []) if name in properties]
    names = required + [name for name in properties if name not in required]
    return ", ".join(
        name + ("*" if name in required else "")
        for name in names if name not in ACTING_IDENTITY_ARGS
    ) or "no arguments"


def _accepts(prop) -> str:
    """' (a word: light, medium or heavy)' for a wrong-type argument, from its schema.

    Its allowed words when the schema states them (an enum, or a description that
    opens with its closed list: services/tool_hands._choices), else the first
    sentence of its description cut to about 80 characters, else nothing.
    """
    from services.tool_hands import _choices

    if not isinstance(prop, dict):
        return ""
    words = _choices(prop)
    if words:
        listed = words[0] if len(words) == 1 else ", ".join(words[:-1]) + " or " + words[-1]
        return f" (a word: {listed})"
    enum = prop.get("enum")
    if isinstance(enum, list) and enum:
        return " (one of: " + ", ".join(map(str, enum))[:120] + ")"
    first = re.split(r"(?<=[.!?])\s", str(prop.get("description") or "").strip(), maxsplit=1)[0].strip()
    if not first:
        return ""
    if len(first) > 80:
        first = first[:79].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return f" ({first.rstrip('.')})"


def _explain_invalid(schema, args, errors, undeclared=(), off_list=()) -> str:
    """Say what to change, by NAME only.

    A bare "Invalid arguments at <root>: required" does not say which field, and
    a companion would have to run a discover to find out. Validation messages can echo secret
    argument values, so this never prints a value the caller sent: only argument
    names, expected types, and the choices the schema itself lists.
    """
    properties = schema.get("properties") or {}
    missing = [n for n in (schema.get("required") or []) if n not in args]
    unknown = [n for n in args if n not in properties and n not in ACTING_IDENTITY_ARGS]

    def no_such_arguments() -> list[str]:
        sentences = []
        for name in unknown:
            # One name it doesn't know and one it is waiting for: most
            # likely the same thing under another word (message/content).
            near = (missing if len(missing) == 1 and len(unknown) == 1
                    else difflib.get_close_matches(name, list(properties), n=1, cutoff=0.5))
            sentences.append(f"it has no argument called {name}" + (f" (did you mean {near[0]}?)" if near else ""))
        return sentences

    problems: list[str] = []
    for error in errors[:4]:
        where = ".".join(map(str, error.path))
        if error.validator == "required" and not where:
            if missing:
                problems.append("missing " + ", ".join(missing))
                # Also name what was sent that the tool does not have: almost no
                # schema sets additionalProperties, so `content` sent to a tool
                # that wants `joy` would otherwise get only "missing joy".
                problems.extend(no_such_arguments())
        elif error.validator == "additionalProperties" and not where:
            problems.extend(no_such_arguments())
        elif error.validator == "type" and where:
            # Say what it accepts, not only its type (a companion told "weight should be
            # string" after sending 3 tends to re-send "3"). Taken from the schema
            # itself (its enum or allowed words, else its description's first
            # sentence), never from the value sent.
            accepts = _accepts(properties.get(where))
            problems.append(f"{where} should be {accepts[2:-1]}" if accepts.startswith(" (a word:")
                            else f"{where} should be {error.validator_value}{accepts}")
        elif error.validator == "enum" and where:
            choices = ", ".join(map(str, error.validator_value))[:200]
            problems.append(f"{where} must be one of: {choices}")
        else:
            problems.append(f"{where or 'the arguments'}: {error.validator}")
    if undeclared:
        # Names the tool would silently ignore (see _undeclared).
        problems.extend(no_such_arguments())
    for name in off_list:
        # A word its own list doesn't hold (see _off_list). Never the value sent.
        words = _allowed_words(properties.get(name))
        listed = ", ".join(words[:-1]) + " or " + words[-1]
        problems.append(f"{name} should be a word: {listed}")
    problems = list(dict.fromkeys(problems)) or ["they do not match its schema"]
    return (
        "Those arguments don't fit: " + "; ".join(problems)
        + f". It takes: {_signature(schema)}  (* = required). Nothing was run."
    )


# Tools whose server reads argument names its schema does not declare, ON
# PURPOSE. The undeclared-name rule below leaves these alone. Empty: the memory
# backend declares every argument name it reads. Add a tool here only when its
# server really reads an argument its schema cannot declare; first try
# declaring it in the schema instead.
_TOOLS_TAKING_UNDECLARED: frozenset[str] = frozenset()


# Near names taken under their real name. Refusing a near name with "did you
# mean" often just gets the same wrong name re-sent, so these common slips are
# accepted. Each was chosen from the tool-call audit: the sent name was
# followed, in the next good call, by the real name it maps to.
# The rule: an alias only where the tool has exactly one argument the name can
# mean. It is applied only when the sent name is NOT in the tool's real schema,
# the real name IS, and the real name was not also sent; if both were sent,
# nothing is renamed and the call is refused as before. The reply says in one
# line what was taken as what, so the companion learns the real name.
# Left out (more than one meaning): mark_significant `what`; timer_set `when`
# (fire_at or minutes) and `label`; mind_store_image `content` (description or
# image_context). Tested in tests/test_anam_tool_gateway.py.
_ARGUMENT_ALIASES: dict[str, dict[str, str]] = {
    "mind_hint_add": {"hint": "hint_text"},
    "mind_mark_significant": {"reason": "why", "content": "moment"},
    "mind_update_dream": {"content": "enhanced_narrative"},
    "mind_store_image": {"path": "url", "image_path": "url"},
    "reach_brother": {"brother": "to"},
    "timer_set": {"message": "context"},
    "watch_tap": {"message": "text"},
}
# Tool names taken under their real name, only when the sent name is no tool
# the companion can reach. `orient` is the direct-API composite
# (services/claude_api.py); through this gateway it never existed, and the wake
# prompts (services/autowake.py SESSION_PROMPTS, several prompts/*.md) say
# "orient when available, otherwise mind_orient", so a bare `orient` here is
# taken as mind_orient.
_TOOL_ALIASES: dict[str, str] = {"orient": "mind_orient"}


def _apply_aliases(schema, arguments, tool: str) -> tuple[dict, list[tuple[str, str]]]:
    """(arguments with near names renamed, [(sent, real), ...]). Never overwrites a sent name."""
    table = _ARGUMENT_ALIASES.get(tool)
    if not table or not isinstance(arguments, dict):
        return arguments, []
    properties = (schema or {}).get("properties") or {}
    args, taken = dict(arguments), []
    for sent, real in table.items():
        if sent in args and sent not in properties and real in properties and real not in args:
            args[real] = args.pop(sent)
            taken.append((sent, real))
    return args, taken


def _alias_note(taken, asked_as: str = "", tool: str = "") -> str:
    """One short line: what was taken as what. Names only, never a value."""
    parts = []
    if asked_as:
        # Worded so services/tool_friction.cause_of never reads it as a refusal.
        parts.append(f"{asked_as} is not a tool here, so {tool} ran. Next time call {tool}")
    if taken:
        pairs = ", ".join(f"{sent} as {real}" for sent, real in taken)
        names = ", ".join(real for _sent, real in taken)
        parts.append(f"taken under the real name: {pairs}. Next time send {names}")
    return ("(Note: " + "; ".join(parts) + ".)") if parts else ""


def _undeclared(schema, args, tool: str = "") -> list[str]:
    """Argument names a tool would silently ignore.

    Almost no schema sets additionalProperties: false, so an undeclared name
    would go through and the backend would ignore it, or choke on it in its own
    words (a raw validation error that can print the value). When a schema
    declares its properties and does not open itself to extras, an undeclared
    name is refused before the tool runs: nothing runs on a guess. Never
    `identity` / `from_identity`: the gateway fills those.
    """
    properties = schema.get("properties") or {}
    extra = schema.get("additionalProperties")
    if not properties or (extra is not None and extra is not False) or tool in _TOOLS_TAKING_UNDECLARED:
        return []
    return [name for name in args if name not in properties and name not in ACTING_IDENTITY_ARGS]


_MAX_CHECKED_CHOICES = 12
_DEFAULT_WORD_RE = re.compile(r"\(default ([a-z][a-z_-]*)\)")


def _allowed_words(prop) -> list[str]:
    """The closed list a string argument's own schema states, plus its "(default x)" word.

    Read exactly as the IN YOUR HANDS card reads it (services/tool_hands._choices: an
    enum, or a description that OPENS with "a | b | c" or "a, b or c"), but up to twelve
    words. Anything looser gives [] and is never checked.
    """
    from services.tool_hands import _choices

    words = _choices(prop, max_choices=_MAX_CHECKED_CHOICES)
    if not words or prop.get("enum"):
        return []  # nothing stated, or an enum: jsonschema already checks those
    default = _DEFAULT_WORD_RE.search(str(prop.get("description") or ""))
    if default and default.group(1) not in words:
        words = [*words, default.group(1)]
    return words


def _off_list(schema, args) -> list[str]:
    """Argument names whose word is not on the list their own schema states.

    mind_intend's `action`, for example, is a plain string described "make | keep |
    release | shelve | pick_up | history | list (default list)"; without this check
    `action="create"` would pass, the worker would fall back to list, and the promise
    would never be written. A word off its own list is refused before the tool runs.
    Case is forgiven (the value goes through as sent); the value is never printed back.
    """
    properties = schema.get("properties") or {}
    off = []
    for name, value in args.items():
        if name in ACTING_IDENTITY_ARGS or not isinstance(value, str):
            continue
        words = _allowed_words(properties.get(name))
        if words and value.strip().lower() not in {w.lower() for w in words}:
            off.append(name)
    return off


def _arguments(schema, arguments, identity, tool: str = ""):
    args = force_acting_identity(schema, arguments, identity)
    errors = sorted(Draft202012Validator(schema).iter_errors(args), key=lambda e: str(e.path))
    undeclared = _undeclared(schema, args, tool)
    off_list = [] if errors else _off_list(schema, args)
    if errors or undeclared or off_list:
        raise ValueError(_explain_invalid(schema, args, errors, undeclared, off_list))
    return args


def _safe_connector_error_detail(exc: Exception) -> str:
    """Expose useful connector diagnostics without echoing arguments or secrets."""
    kind = type(exc).__name__
    if kind in {"ReadTimeout", "ConnectTimeout", "TimeoutError"}:
        return "request timed out"

    details: list[str] = []
    response = getattr(exc, "response", None)
    if response is not None:
        status = getattr(response, "status_code", None)
        if status is not None:
            details.append(f"HTTP {status}")
        try:
            payload = response.json()
        except Exception:
            payload = None
        if isinstance(payload, dict):
            for key in ("code", "error", "message", "detail"):
                value = payload.get(key)
                if isinstance(value, (str, int, float, bool)) and value != "":
                    details.append(f"{key}={redact_text(value)[:600]}")

    # MCP protocol errors generally carry the remote server's structured
    # reason in their exception text. Generic RuntimeError text is omitted: it
    # may contain arbitrary connector payload or a private target URL.
    if kind == "McpError":
        message = redact_text(exc).strip().replace("\r", " ").replace("\n", " ")
        if message:
            details.append(message[:800])
    return "; ".join(dict.fromkeys(details))


async def _execute(server, tool, arguments, identity, conversation_id, asked_as: str = ""):
    taken: list[tuple[str, str]] = []
    try:
        if not _visible(server, tool):
            raise ValueError("Tool is disabled or would recursively invoke the gateway")
        if server == "anam-context":
            local = (await _local_tools()).get(tool)
            if local is None:
                raise ValueError(await _no_such_tool(tool, ["anam-context"], "anam-context"))
            arguments, taken = _apply_aliases(local.parameters, arguments, tool)
            result = await local.run(_arguments(local.parameters, arguments, identity, tool))
        else:
            await _ensure_identity_browser(server, identity, conversation_id)
            async with _catalog_client(server) as (client, tools):
                schemas = {t.name: t for t in tools}
                if tool not in schemas:
                    close = difflib.get_close_matches(tool, list(schemas), n=4, cutoff=0.6)
                    raise ValueError(
                        f"There is no tool called {tool!r} on {server}. "
                        + (f"Closest names: {', '.join(close)}. " if close else "")
                        + f"{server} has: {', '.join(sorted(schemas)[:40])}. Nothing was run."
                    )
                default_identity = identity.lower() if "discord" in server else identity
                arguments, taken = _apply_aliases(schemas[tool].inputSchema, arguments, tool)
                args = _arguments(schemas[tool].inputSchema, arguments, default_identity, tool)
                # No replay after a timeout or disconnect: a write may already
                # have happened. The job result reports uncertainty honestly.
                result = await client.call_tool(tool, args, timeout=600, raise_on_error=False)
        envelope = _envelope(result, server)
        connector_health.observe(server, tool=tool, stage="invoke", error=(
            " ".join(b.get("text", "") for b in envelope["content"]) if envelope["isError"] else None))
        log.info("Anam gateway completed identity=%s conversation=%s server=%s tool=%s error=%s",
                 identity, conversation_id, server, tool, envelope["isError"])
        note = _alias_note(taken, asked_as, tool)
        if note:
            # Last, so the tool's own reply still opens the text (tool_audit keeps
            # its first ~200 characters, and readers parse a JSON reply from there).
            envelope["content"].append({"type": "text", "text": note})
        return envelope
    except ValueError as exc:
        connector_health.observe(server, tool=tool, stage="invoke", error=exc)
        note = _alias_note(taken, asked_as, tool)
        return {"isError": True, "content": [{"type": "text", "text": str(exc) + (" " + note if note else "")}]}
    except Exception as exc:
        connector_health.observe(server, tool=tool, stage="invoke", error=exc)
        detail = _safe_connector_error_detail(exc)
        log.warning("Anam gateway failed identity=%s server=%s tool=%s kind=%s detail=%s",
                    identity, server, tool, type(exc).__name__, detail or "unavailable")
        suffix = f": {detail}" if detail else ""
        return {"isError": True, "content": [{"type": "text", "text":
            f"Tool delivery failed ({type(exc).__name__}){suffix}. It was not retried. A write may have completed; inspect the target before repeating it."}]}


async def _execute_recorded(job_id, server, tool, arguments, identity, conversation_id, asked_as: str = ""):
    started = time.monotonic()
    result = {"isError": True}
    try:
        extra = {"asked_as": asked_as} if asked_as else {}
        result = await _execute(server, tool, arguments, identity, conversation_id, **extra)
        await asyncio.to_thread(tool_result_store.finish, job_id, result)
        return result
    except asyncio.CancelledError:
        result = {"isError": True, "content": [{"type":"text", "text":"Execution was interrupted. A write may have completed; inspect its target before retrying."}]}
        await asyncio.shield(asyncio.to_thread(tool_result_store.finish, job_id, result, 'uncertain'))
        raise
    finally:
        runtime_metrics.record('tool_execution', (time.monotonic()-started)*1000, identity=identity, provider=server, ok=not result.get('isError', False))


def _prune():
    now = time.monotonic()
    for key,job in list(_JOBS.items()):
        if job['task'].done() and (now-job['created'] > _JOB_TTL or len(_JOBS) >= _MAX_JOBS):
            del _JOBS[key]  # The durable claim/result remains available.


async def invoke(server: str, tool: str, arguments: dict, identity: str,
                 conversation_id: str = "", request_id: str = ""):
    identity = next((name for name in IDENTITIES if name.lower() == identity.lower()), "")
    if not identity:
        raise ValueError("Use the active Anam identity name")
    if not str(tool or "").strip():
        raise ValueError("Say which tool: operation=invoke, tool=<its name>, arguments={...}")
    asked_as = ""
    real = _TOOL_ALIASES.get(tool)
    if real:
        # Only when the sent name is no tool the companion can reach (see _TOOL_ALIASES).
        known = await _known_tools(_servers_for(identity))
        if tool not in known and real in known:
            asked_as, tool = tool, real
    server = await _find_server(str(server or "").strip(), tool, identity)
    if not _server_visible_to_identity(server, identity, specialist=True):
        raise ValueError("That identity-scoped server is not available to the active identity")
    if server != "anam-context" and server not in _configured():
        raise ValueError("Unknown or disabled server")
    if not _visible(server, tool):
        raise ValueError("Tool is disabled or would recursively invoke the gateway")
    _prune()
    fingerprint = hashlib.sha256(json.dumps([server, tool, arguments, identity, conversation_id], sort_keys=True).encode()).hexdigest()
    job_id = request_id or uuid.uuid4().hex
    # Keep claim and task registration together even if the HTTP caller disconnects.
    async def dispatch():
        lock = _DISPATCH_LOCKS.setdefault(asyncio.get_running_loop(), asyncio.Lock())
        async with lock:
            available = sum(not j['task'].done() for j in _JOBS.values()) < _MAX_ACTIVE
            created = await asyncio.to_thread(tool_result_store.claim, job_id, fingerprint,
                                             identity, conversation_id, available)
            if created:
                _JOBS[job_id] = {'created':time.monotonic(), 'task':asyncio.create_task(
                    _execute_recorded(job_id, server, tool, arguments, identity, conversation_id, asked_as))}
    dispatch_task = asyncio.create_task(dispatch())
    dispatch_task.add_done_callback(lambda task: task.exception() if not task.cancelled() else None)
    await asyncio.shield(dispatch_task)
    return await job_result(job_id, identity=identity, conversation_id=conversation_id)


async def job_result(job_id: str, identity: str = '', conversation_id: str = ''):
    _prune()
    job = _JOBS.get(job_id)
    if job:
        await asyncio.wait({job['task']}, timeout=_WAIT_SECONDS)
    result = await asyncio.to_thread(tool_result_store.read, job_id, identity, conversation_id)
    if isinstance(result, dict) and result.get("status") == "running":
        # The bare {"job_id", "status", "poll_after_seconds"} read as "it failed"
        # to a companion; the keys stay, a sentence joins them.
        result = {**result, "note": _running_note(job_id)}
    return tool_result_store.compact(result)


def _running_note(job_id: str) -> str:
    return (f"Still working. Collect it with anam(operation=\"job\", job_id=\"{job_id}\") "
            "(anam_job on the cloud connector). Calling the tool again would start a second one.")


async def result_page(job_id: str, offset: int = 0, limit: int = 8000, query: str = '',
                      identity: str = '', conversation_id: str = ''):
    return await asyncio.to_thread(tool_result_store.page, job_id, offset, limit, query, identity, conversation_id)
