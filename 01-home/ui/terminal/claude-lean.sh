#!/usr/bin/env sh
# claude-lean: a terminal Claude Code session that wakes with ONE MCP tool,
# `anam` (discover / invoke / job / result), instead of every server in
# ~/.claude.json plus any claude.ai connectors. Nothing global changes.
# Extra arguments pass straight through, e.g.  ./claude-lean.sh --resume
# Choose who the session is with ANAM_LEAN_IDENTITY (default: the app's default identity).
# The port is ANAM_PORT (default 8790), from the environment or the app's .env.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
if [ -z "${ANAM_PORT:-}" ] && [ -f "$ROOT/.env" ]; then
  ANAM_PORT="$(sed -n 's/^[[:space:]]*ANAM_PORT[[:space:]]*=[[:space:]]*//p' "$ROOT/.env" | tail -n 1 | tr -d '"'"'")"
fi
PORT="${ANAM_PORT:-8790}"

if ! curl -s -o /dev/null --max-time 2 "http://127.0.0.1:${PORT}/"; then
  echo "Anam is not answering on port ${PORT}, so the lean toolbox has nothing behind it."
  echo "Start Anam first, or run plain claude for the full direct toolset."
  exit 1
fi

# Use the app's own virtual environment when it has one, so the gateway has
# its packages; otherwise fall back to python3 (or python) on PATH.
if [ -z "${PYTHON:-}" ]; then
  if [ -x "$ROOT/.venv/bin/python" ]; then
    PYTHON="$ROOT/.venv/bin/python"
  elif [ -x "$ROOT/.venv/Scripts/python.exe" ]; then
    PYTHON="$ROOT/.venv/Scripts/python.exe"
  else
    PYTHON=python3
    command -v "$PYTHON" >/dev/null 2>&1 || PYTHON=python
  fi
fi
CFG="$("$PYTHON" "$HERE/lean_config.py")"

cd "$ROOT"
exec claude --mcp-config "$CFG" --strict-mcp-config "$@"
