"""Stable MCP adapter: the one `anam` tool every CLI session sees.

Run over stdio (one process per session, the default), or served over HTTP by
an optional shared tools host that runs it once for every session.
"""

# ANAM GUIDE: THE ANAM GATEWAY TOOL
# What: The one `anam` tool a companion's CLI session sees (discover / invoke /
#       job / result). It forwards each call to the Anam server
#       (POST /api/tool-gateway with ANAM_API_KEY), which owns the real tool
#       servers listed in mcp-servers.json and ~/.claude.json.
# Called by: services/cli_mcp_config.py writes it into every Claude Code and
#       Codex session's MCP config; terminal/claude-lean.cmd uses it for a
#       plain terminal session.
# Edit here when: changing what the gateway tool accepts or how the caller's
#       identity is bound (_bound). Tool routing itself lives in
#       services/anam_tool_gateway.py; search ranking in services/tool_discovery.py.

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

import httpx
from dotenv import dotenv_values
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_http_headers
from fastmcp.server.middleware import Middleware
from fastmcp.tools.tool import ToolResult
from mcp.types import CallToolResult

ROOT = Path(__file__).resolve().parents[1]
BOUND_IDENTITY = os.getenv("ANAM_IDENTITY", "").strip()
BOUND_CONVERSATION_ID = os.getenv("ANAM_CONVERSATION_ID", "").strip()
mcp = FastMCP(
    "Anam",
    instructions=(
        "The single anam tool is your identity-bound toolbox. When you know a "
        "tool's name, call it straight away: operation=invoke, tool=<name>, "
        "arguments={...}. The server is found from the name and who you are is "
        "filled in. Use operation=discover with plain words only when you don't "
        "know the name. Use operation=job to collect running work and "
        "operation=result to page or search saved output. Never resubmit a running action."
    ),
)


def _bound() -> tuple[str, str]:
    """The identity and conversation this caller is bound to.

    Over stdio there is one process per session, bound by its environment at
    spawn. Over HTTP one process serves every session, so the binding rides on
    each request as headers that Anam writes into that session's MCP config.
    Either way the model cannot choose it.
    """
    headers = get_http_headers()
    return (
        headers.get("x-anam-identity", "").strip() or BOUND_IDENTITY,
        headers.get("x-anam-conversation-id", "").strip() or BOUND_CONVERSATION_ID,
    )


def _setting(name: str, default: str = "") -> str:
    """An env setting, else the app's own .env file, else the default."""
    value = os.getenv(name, "").strip() or (dotenv_values(ROOT / ".env").get(name) or "").strip()
    return value or default


def _gateway_url() -> str:
    """The app's tool gateway on this machine, on the ANAM_PORT the server uses."""
    port = _setting("ANAM_PORT", "8790")
    if not port.isdigit():
        port = "8790"
    return f"http://127.0.0.1:{port}/api/tool-gateway"


async def _request(payload):
    key = _setting("ANAM_API_KEY")
    if not key:
        raise RuntimeError(
            "ANAM_API_KEY is not set. Put the same ANAM_API_KEY in the app's .env "
            "that the Anam server uses, then start the session again."
        )
    async with httpx.AsyncClient(timeout=75, trust_env=False) as client:
        response = await client.post(_gateway_url(),
                                     headers={"Authorization": f"Bearer {key}"}, json=payload)
    if response.is_error:
        detail = response.json().get("detail", "Anam gateway failed")
        raise RuntimeError(f"Anam gateway HTTP {response.status_code}: {detail}")
    return response.json()


async def anam_discover(query: str = "", server: str = "", offset: int = 0, limit: int = 15, include_schema: bool = True):
    """Find live Anam tools and their exact input schemas. Empty query lists tools and all server names; select server to see its fresh catalog, including identity browser profiles."""
    bound_identity, bound_conversation_id = _bound()
    return await _request({"operation": "discover", "query": query, "server": server, "offset": offset, "limit": limit, "include_schema": include_schema, "identity": bound_identity, "conversation_id": bound_conversation_id})


async def anam_invoke(server: str, tool: str, arguments_json: str, identity: str,
                      conversation_id: str = "", request_id: str = ""):
    """Execute an Anam tool once (may read, write, or control the computer). server may be left blank (found from the tool's name) or given short. arguments_json must match its inputSchema; a mismatch is answered with the names it takes. Use your active identity and a unique request_id; reuse that ID only for a transport retry. Poll running jobs with anam_job instead of resubmitting."""
    try:
        arguments = json.loads(arguments_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"The arguments are not valid JSON ({exc.msg} at character {exc.pos}). Nothing was run.") from None
    if not isinstance(arguments, dict):
        raise ValueError("The arguments must be an object, like {\"content\": \"...\"}. Nothing was run.")
    bound_identity, bound_conversation_id = _bound()
    effective_identity = bound_identity or identity
    effective_conversation_id = bound_conversation_id or conversation_id
    return await _request({"operation": "invoke", "server": server, "tool": tool, "arguments": arguments,
                           "identity": effective_identity, "conversation_id": effective_conversation_id, "request_id": request_id})


async def anam_job(job_id: str):
    """Collect a running Anam tool's result without repeating the action. Completed results retain native image/audio content. Jobs survive a caller disconnect. Completed results survive restarts for up to seven days, subject to storage limits. Interrupted work is uncertain, never replayed. Large text results have an anam_result reference."""
    bound_identity, bound_conversation_id = _bound()
    return await _request({"operation": "job", "job_id": job_id, "identity": bound_identity, "conversation_id": bound_conversation_id})


async def anam_result(job_id: str, offset: int = 0, limit: int = 8000, query: str = ""):
    """Read or search a saved result without re-executing its tool. Offsets are characters; limit is at most 16000. Use next_offset to continue. query finds a matching excerpt."""
    bound_identity, bound_conversation_id = _bound()
    return await _request({"operation":"result", "job_id":job_id, "offset":offset, "result_limit":limit, "query":query, "identity":bound_identity, "conversation_id":bound_conversation_id})


# Tools that usually outlast one wait (Anam answers "still running" after 45 s).
# Picture generation, crosstalk and video renders usually come back "still
# running". For these the toolbox collects the same job once more itself, so
# a result usually comes back in one call (up to about 90 s). That is
# collecting the running job, never repeating the action. Only the one `anam`
# tool does this: the cloud connector path (anam_invoke / anam_job called
# directly) keeps its 45 s answer, because its callers' timeouts are unknown.
_SLOW_TOOLS = {"photo_generate", "reach_brother", "film_look", "video_dress", "picture_grade"}
_SLOW_JOBS: dict[str, str] = {}  # job_id -> tool, for a later operation=job
_SLOW_JOBS_KEEP = 256


def _may_wait_longer() -> bool:
    """Whether this caller's own timeout allows about 90 s for one call.

    Over stdio (Codex: 600 s per tool; Claude's fallback: no request timeout)
    it does. Over HTTP, Claude Code aborts a request after 60 s unless the
    session's MCP config gave the server a longer `timeout`; the config that
    does that (services/cli_mcp_config.py) also sends X-Anam-Long-Wait, so a
    session spawned before that config existed keeps the 45 s answer.
    """
    headers = get_http_headers()
    if not headers.get("x-anam-identity"):
        return True
    return headers.get("x-anam-long-wait", "").strip() == "1"


async def _collect_slow(result, job_id: str = ""):
    """Collect a slow tool's running job once more instead of answering 'running'."""
    job_id = job_id or (result.get("job_id") if isinstance(result, dict) else "") or ""
    if not job_id or not isinstance(result, dict) or result.get("status") != "running":
        _SLOW_JOBS.pop(job_id, None)
        return result
    if not _may_wait_longer():
        return result
    result = await anam_job(job_id)
    if not isinstance(result, dict) or result.get("status") != "running":
        _SLOW_JOBS.pop(job_id, None)
    return result


def _remember_slow(job_id: str, tool: str) -> None:
    if not job_id:
        return
    _SLOW_JOBS[job_id] = tool
    while len(_SLOW_JOBS) > _SLOW_JOBS_KEEP:
        _SLOW_JOBS.pop(next(iter(_SLOW_JOBS)))


def _native(result):
    if result.get("status") != "completed":
        return result
    native = CallToolResult.model_validate({k: result[k] for k in ("content", "isError", "structuredContent") if k in result})
    if native.isError:
        raise ToolError("\n".join(b.text for b in native.content if hasattr(b, "text")) or "Anam tool failed")
    return ToolResult(content=native.content, structured_content=native.structuredContent)


def _arguments_text(arguments, arguments_json: str) -> str:
    """The call's arguments as JSON text, however they were handed over.

    `arguments` may be an object or a JSON string; `arguments_json` is the
    older string-only spelling and still works; `arguments` is the word
    models reach for naturally.
    """
    if arguments in (None, "", {}):
        return arguments_json or "{}"
    return arguments if isinstance(arguments, str) else json.dumps(arguments)


@mcp.tool(
    name="anam",
    description=(
        "Your Anam toolbox, bound to who you are. "
        "KNOW THE TOOL'S NAME? Just call it: operation=invoke, tool=<name>, "
        "arguments={...}. No lookup first: the server is found from the tool's "
        "name, your identity is filled in, and if an argument is wrong the reply "
        "names it and lists what the tool takes. server is only needed when two "
        "servers share a tool name; a short form is enough (qualia, discord, hearth). "
        "DON'T KNOW THE NAME? operation=discover, query=<plain words for what you "
        "want to do> (or server=<name> to see a whole drawer). "
        "operation=job, job_id collects a tool that is still running; never repeat "
        "the action instead. operation=result, job_id/offset/limit/query pages or "
        "searches a saved result. limit means TOOLS for discover (default 5 for a "
        "search, 15 for a drawer listing, max 50; next_offset gives more) "
        "and CHARACTERS for result (default 8000, max 16000; larger asks are capped, "
        "follow next_offset for more). Leave it out to get the right default. "
        "arguments_json (a JSON string) is the older spelling of arguments and still works. "
        "Invoked tools may read, write, communicate, or control devices."
    ),
    annotations={"readOnlyHint": False, "destructiveHint": True, "openWorldHint": True},
)
async def anam(
    operation: Literal["discover", "invoke", "job", "result"],
    query: str = "",
    server: str = "",
    tool: str = "",
    arguments: dict | str | None = None,
    arguments_json: str = "{}",
    job_id: str = "",
    offset: int = 0,
    limit: int = 0,
    include_schema: bool = True,
    request_id: str = "",
):
    """Route one bounded operation through the identity-bound Anam gateway."""
    if operation == "discover":
        # A search answers with its 5 best (the eval's bar is top 5, and a
        # 15-tool reply with full schemas is about 20,000 characters); a plain
        # listing of a drawer keeps 15.
        discover_limit = min(limit, 50) if limit > 0 else (5 if query.strip() else 15)
        return _native(await anam_discover(query, server, offset, discover_limit, include_schema))
    if operation == "invoke":
        if not tool:
            raise ValueError("operation=invoke needs tool=<its name> (and arguments={...})")
        bound_identity, bound_conversation_id = _bound()
        if not bound_identity:
            raise ValueError("This Anam toolbox is not bound to an identity")
        result = await anam_invoke(
            server,
            tool,
            _arguments_text(arguments, arguments_json),
            bound_identity,
            bound_conversation_id,
            request_id,
        )
        if tool in _SLOW_TOOLS and isinstance(result, dict) and result.get("status") == "running":
            _remember_slow(result.get("job_id", ""), tool)
            result = await _collect_slow(result)
        return _native(result)
    if not job_id:
        raise ValueError(f"operation={operation} requires job_id")
    if operation == "job":
        result = await anam_job(job_id)
        if job_id in _SLOW_JOBS:
            result = await _collect_slow(result, job_id)
        return _native(result)
    result_limit = min(limit, 16000) if limit > 0 else 8000
    return _native(await anam_result(job_id, offset, result_limit, query))


# The anam tool's own fields, read from its schema so they never drift.
_ANAM_FIELDS = frozenset((anam.parameters or {}).get("properties") or {})


class _StrayFields(Middleware):
    """A tool's own argument written beside `arguments` is answered in words.

    Without this, FastMCP answers with raw validation text ("1 validation error
    for call[anam] content Unexpected keyword argument ..."), usually because a
    tool's own argument was put next to `arguments` instead of inside it. The
    reply names the stray fields and says where they go. It never moves them in
    itself: that would run a tool on a guess. Names only, never a value.
    """

    async def on_call_tool(self, context, call_next):
        message = context.message
        if message.name == "anam":
            stray = sorted(set(message.arguments or {}) - _ANAM_FIELDS)
            if stray:
                named = ", ".join(str(name)[:40] for name in stray[:6])
                raise ToolError(
                    f"The anam tool has no field called {named}. Put the tool's own "
                    "arguments inside arguments={...}, for example "
                    "operation=\"invoke\", tool=\"<its name>\", arguments={\"<name>\": ...}. "
                    f"The anam tool's own fields are: {', '.join(sorted(_ANAM_FIELDS))}. "
                    "Nothing was run."
                )
        return await call_next(context)


mcp.add_middleware(_StrayFields())


if __name__ == "__main__":
    mcp.run(transport="stdio")
