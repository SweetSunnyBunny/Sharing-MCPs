# claude-lean: a terminal Claude with the Anam toolbox

A plain `claude` in a terminal loads every server in `~/.claude.json` itself, plus every claude.ai connector on your account. With many servers that is hundreds or thousands of tool names in every session, and each terminal starts its own copy of every stdio server.

`claude-lean` starts Claude Code the way Anam starts its companions: with ONE MCP tool, `anam` (discover / invoke / job / result). It is the same gateway Anam uses (`scripts/anam_gateway_mcp.py`), bound to one identity, so it reaches every tool the Anam server already holds without loading any of them into the session.

## Files

| File | What it is |
|---|---|
| `claude-lean.cmd` | Windows launcher. Checks that Anam answers, writes the gateway config, then runs `claude --mcp-config <file> --strict-mcp-config` from the app folder, passing your arguments through. It runs Python from the app's `.venv` when there is one, else `python` on PATH. |
| `claude-lean.sh` | The same launcher for macOS, Linux, WSL or Git Bash (`.venv/bin/python` first, then `python3`; set `PYTHON` to choose another). |
| `lean_config.py` | Writes the one-server MCP config to your temp folder and prints its path. The server is named `anam-gateway`, so the tool's full name in Claude Code is `mcp__anam-gateway__anam`. Its command is the app's `.venv` Python when that exists, because the gateway needs the app's packages. It holds no secret: the gateway reads `ANAM_API_KEY` and `ANAM_PORT` from the app's `.env` when it runs. |

## Before the first start

1. Install the app as the main README describes, so `.venv` exists.
2. Set `ANAM_API_KEY` in the app's `.env` to a long random string, and restart
   Anam so the server uses it. The gateway sends the same key with every call.
3. Start Anam and leave it running.

## How to start it

```
terminal\claude-lean.cmd
terminal\claude-lean.cmd --resume
./terminal/claude-lean.sh -c
```

Anything after the name goes straight to `claude`.

Settings, all optional:

- `ANAM_LEAN_IDENTITY`: who the session is (a name in `config.IDENTITIES`). Default: `config.DEFAULT_IDENTITY`. The gateway refuses names that are not in `config.IDENTITIES`.
- `ANAM_LEAN_CONVERSATION_ID`: default `terminal`. A fixed id keeps the terminal's saved results (`anam` job/result) separate from Anam's own conversations.
- `ANAM_PORT`: where Anam listens, default `8790`. It is the same setting the server reads, so set it once in the app's `.env` (or in the environment) and the server, the launchers and the gateway all follow.
- `TOOLS_HOST_PORT`: only if you run a shared tools host that serves the gateway over HTTP at `/anam-gateway/mcp`. When it answers, the launcher uses it; otherwise the gateway runs over stdio as the session's own process, which is the normal case.

If Anam isn't answering, the launcher says so and stops, because the gateway forwards every call there and the session would have no tools. If tool calls fail with "ANAM_API_KEY is not set" or HTTP 401, the key is missing from `.env` or differs from the one the running server loaded; fix it and restart Anam.

## Using the tool

```
anam(operation="invoke", tool="mind_store", arguments={"content": "..."})
anam(operation="discover", query="plain words for what you want to do")
anam(operation="job", job_id="...")       # collect a tool that is still running
anam(operation="result", job_id="...")    # page or search a saved result
```

If you know a tool's name, call it: the server is found from the name and the identity is filled in. A wrong argument name is answered with the nearest real one before anything runs.

## What you keep and what changes

- Built-in tools (Read, Edit, Write, Bash, Grep and the rest), skills, hooks, CLAUDE.md and plugins all still load. `--strict-mcp-config` only changes MCP servers.
- claude.ai connectors are only reachable if they are listed under `claudeAiConnectors` in `mcp-servers.json`.
- Servers listed in `skipServers` and tools in `disabledTools` (`mcp-servers.json`) are not reachable through the gateway.
- Identity scoping (`services/anam_tool_gateway.py`): a session only reaches its own browser profile and its own voice bot.
- Tool schemas are not shown up front; you call by name, or `discover` first.
- Every call goes through Anam, so if Anam restarts mid-session, tools fail until it is back.

To go back, just run plain `claude`. Nothing global was changed.

## Other ways to thin a terminal session

- Setting `ENABLE_CLAUDEAI_MCP_SERVERS=false`, or `{"disableClaudeAiConnectors": true}` in Claude Code settings, turns off claude.ai connectors for Claude Code only.
- A project `.mcp.json` only adds servers, so it cannot thin the list.
