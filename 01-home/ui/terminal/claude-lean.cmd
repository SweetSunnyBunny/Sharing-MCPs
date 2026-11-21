@echo off
rem claude-lean: a terminal Claude Code session that wakes with ONE MCP tool,
rem `anam` (discover / invoke / job / result), instead of every server in
rem ~/.claude.json plus any claude.ai connectors. The same toolbox Anam gives
rem its companions. Nothing global changes: plain `claude` still loads everything.
rem Extra arguments pass straight through, e.g.  claude-lean --resume
rem Choose who the session is with ANAM_LEAN_IDENTITY (default: the app's default identity).
rem The port is ANAM_PORT (default 8790), from the environment or the app's .env.
setlocal
set "HERE=%~dp0"
if "%ANAM_PORT%"=="" if exist "%HERE%..\.env" (
  for /f "usebackq tokens=1,* delims==" %%A in ("%HERE%..\.env") do if /i "%%A"=="ANAM_PORT" set "ANAM_PORT=%%B"
)
if "%ANAM_PORT%"=="" set "ANAM_PORT=8790"

rem Use the app's own virtual environment when it has one, so the gateway has
rem its packages; otherwise fall back to python on PATH.
set "PY=python"
if exist "%HERE%..\.venv\Scripts\python.exe" set "PY=%HERE%..\.venv\Scripts\python.exe"

rem The gateway forwards every call to the Anam server. Without it there would
rem be no tools at all, so say so and stop.
curl.exe -s -o nul --max-time 2 http://127.0.0.1:%ANAM_PORT%/ || (
  echo Anam is not answering on port %ANAM_PORT%, so the lean toolbox has nothing behind it.
  echo Start Anam first, or run plain `claude` for the full direct toolset.
  exit /b 1
)

for /f "usebackq delims=" %%C in (`""%PY%" "%HERE%lean_config.py""`) do set "CFG=%%C"
if not defined CFG (
  echo Could not write the gateway config. Is there a .venv in the app folder, or Python on PATH?
  exit /b 1
)

cd /d "%HERE%.."
claude --mcp-config "%CFG%" --strict-mcp-config %*
