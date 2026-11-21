#!/usr/bin/env python3
"""Studio MCP server: songs, lyric videos, music videos and dancing figures for your companion.

Usage:
    python server.py                      # stdio (what Claude Desktop / Claude Code start)
    python server.py --transport streamable-http --host 127.0.0.1 --port 8796
    python server.py --check-config       # print the settings and what is installed, then exit
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastmcp import FastMCP  # noqa: E402

from studio import config, core_tools  # noqa: E402

INSTRUCTIONS = """Studio tools for making music videos, lyric videos and little animations with the
person you make things with. Start with studio_vocabulary() for every option word, song_find() to
find a song, and lyric_video_start(song, title) for a whole lyric video in one call. Long work
runs as a job: read it with film_render_status(job_id, wait_s=40). Lyrics always come from the
person; the studio never transcribes or guesses them. Nothing is ever overwritten."""


def build() -> FastMCP:
    mcp = FastMCP("studio", instructions=INSTRUCTIONS)
    core_tools.register(mcp)
    for name in core_tools.TOOL_MODULES:
        try:
            module = importlib.import_module(f"studio.{name}")
        except ModuleNotFoundError as exc:
            if exc.name == f"studio.{name}":
                continue          # a part that is not in this copy of the package
            raise
        register = getattr(module, "register", None)
        if register:
            register(mcp)
    return mcp


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the Studio MCP server.")
    parser.add_argument("--transport", choices=["stdio", "streamable-http"],
                        default=os.environ.get("MCP_TRANSPORT", "stdio"))
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8796)))
    parser.add_argument("--check-config", action="store_true",
                        help="Print the settings and which pieces are installed, then exit.")
    return parser.parse_args()


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args()
    config.ensure_home()
    if args.check_config:
        print(json.dumps(core_tools.readiness(), indent=2, ensure_ascii=False))
        sys.exit(0)
    mcp = build()
    # numpy and Pillow are loaded here, on the main thread, before the server starts. On Windows,
    # loading numpy for the first time inside a tool's worker thread while the stdio transport is
    # reading its input hung forever (the tool's reply never came back).
    import numpy  # noqa: F401
    import PIL.Image  # noqa: F401
    import PIL.ImageDraw  # noqa: F401
    import PIL.ImageFilter  # noqa: F401
    if args.transport == "stdio":
        print("Starting Studio MCP server over stdio", file=sys.stderr)
        mcp.run(transport="stdio")
    else:
        print(f"Starting Studio MCP server on http://{args.host}:{args.port}/mcp", file=sys.stderr)
        mcp.run(transport="streamable-http", host=args.host, port=args.port)
