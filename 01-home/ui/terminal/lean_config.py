"""Write the MCP config for a lean terminal session and print its path.

The config holds ONE server, the `anam` gateway (scripts/anam_gateway_mcp.py),
bound to one identity. claude-lean.cmd / claude-lean.sh call this, then start
`claude --mcp-config <path> --strict-mcp-config`.

Identity: ANAM_LEAN_IDENTITY (default: config.DEFAULT_IDENTITY, else the first
name in config.BONDED_PACK).
Conversation id: ANAM_LEAN_CONVERSATION_ID (default "terminal"), which keeps
the terminal's saved results separate from Anam's own conversations.
If an optional shared tools host answers on TOOLS_HOST_PORT, its HTTP gateway
is used; otherwise the gateway runs over stdio as this session's own process.
The stdio gateway reads ANAM_API_KEY and ANAM_PORT from the app's .env at run
time, so no secret is written into the config. It runs with the app's own
virtual environment (.venv) when one exists, because the gateway needs the
app's packages (fastmcp, httpx, python-dotenv).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def _identity() -> str:
    chosen = os.environ.get("ANAM_LEAN_IDENTITY", "").strip()
    if chosen:
        return chosen
    sys.path.insert(0, str(ROOT))
    try:
        import config  # noqa: PLC0415
        pack = list(getattr(config, "BONDED_PACK", ())) or list(config.IDENTITIES)
        default = getattr(config, "DEFAULT_IDENTITY", "")
        return default if default in pack else pack[0]
    except Exception:
        return ""


def _gateway_python() -> str:
    """The interpreter the gateway runs with: the app's .venv if it has one."""
    for candidate in (ROOT / ".venv" / "Scripts" / "python.exe", ROOT / ".venv" / "bin" / "python"):
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def _tools_host_up(port: str) -> bool:
    if not port:
        return False
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as response:
            return response.status < 500
    except Exception:
        return False


def main() -> int:
    identity = _identity()
    conversation = os.environ.get("ANAM_LEAN_CONVERSATION_ID", "terminal").strip()
    port = os.environ.get("TOOLS_HOST_PORT", "").strip()
    if _tools_host_up(port):
        server = {
            "type": "http",
            "url": f"http://127.0.0.1:{port}/anam-gateway/mcp",
            "headers": {"X-Anam-Identity": identity, "X-Anam-Conversation-Id": conversation},
        }
    else:
        server = {
            "type": "stdio",
            "command": _gateway_python(),
            "args": [str(ROOT / "scripts" / "anam_gateway_mcp.py")],
            "env": {"ANAM_IDENTITY": identity, "ANAM_CONVERSATION_ID": conversation},
        }
    path = Path(tempfile.gettempdir()) / f"anam-lean-{identity.lower() or 'session'}.mcp.json"
    path.write_text(json.dumps({"mcpServers": {"anam-gateway": server}}, indent=2), encoding="utf-8")
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
