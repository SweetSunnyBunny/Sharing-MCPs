# UI scripts

Run from the parent `ui` folder unless the selected module says otherwise.
Start with [installation](../README.md) or the [code guide](../CODE_GUIDE.md).
Read the module usage before running a helper with your private configuration.

Four scripts need the separate machine-agent project, which does not ship in
this folder: `anam_machine_mcp.py`, `check_gateway_parity.py`,
`configure_machine_agent_auth.py` and `install_anam_gateway_connector.py`. By
default they look for it in a `machine-agent` folder next to this app's folder;
set ANAM_MACHINE_AGENT_ROOT to point somewhere else. Without it, skip them:
the app and the `anam` gateway work without the machine agent.

| File | Responsibility and effects |
| --- | --- |
| [anam_context_mcp.py](anam_context_mcp.py) | Runtime adapter: local context MCP and guarded skill staging. |
| [anam_doctor.py](anam_doctor.py) | Read-only installation diagnostic report. |
| [anam_gateway_mcp.py](anam_gateway_mcp.py) | Runtime adapter: the one `anam` gateway tool every CLI session and the [lean terminal](../terminal/README.md) use; forwards to the Anam server. |
| [anam_world_mcp.py](anam_world_mcp.py) | Runtime adapter: local `machine-world` MCP server (weather, time and moon, news, reading a public link). Set WT_HOME_LAT / WT_HOME_LON for home weather. |
| [anam_machine_mcp.py](anam_machine_mcp.py) | Runtime adapter: stdio proxy to the configured machine agent (needs machine-agent). |
| [anam_terminal_host.py](anam_terminal_host.py) | Runtime helper: Windows ConPTY ownership and Ctrl+C handling. |
| [bootstrap.ps1](bootstrap.ps1) | Alternate developer bootstrap: installs dependencies, copies .env.example and .env.paths.example when their local files are missing, and runs tests. Normal installation uses the README locked-uv workflow. |
| [chatgpt_image_login.py](chatgpt_image_login.py) | Two-step ChatGPT device-code login for image generation; saves tokens under data/private. |
| [check_anam_gateway.py](check_anam_gateway.py) | Live read-only tool inventory through the adapter. |
| [check_background_provider.py](check_background_provider.py) | Generates a provider test response; --research also requests research. Provider usage may be charged. |
| [check_codex_gateway.py](check_codex_gateway.py) | Live Codex app-server check using configured MCP connections. |
| [check_codex_runtime.py](check_codex_runtime.py) | Isolated diagnostic provider sessions and process cleanup. |
| [check_gateway_parity.py](check_gateway_parity.py) | Live local, machine-agent and bridge adapter agreement (needs machine-agent running locally). |
| [check_world_feed_activation.py](check_world_feed_activation.py) | Read-only World Feed API paging, accounts and threads. |
| [coloring_replay.js](coloring_replay.js) | Rebuilds a coloring page's paint from its saved strokes at chosen cut points; needs Playwright. |
| [commons_npc_worker.py](commons_npc_worker.py) | Runtime dialogue worker for a separately installed Commons server. |
| [configure_machine_agent_auth.py](configure_machine_agent_auth.py) | Writes upstream machine-proxy authentication configuration (needs machine-agent); ANAM_MACHINE_AGENT_WORKERS lists the Workers and must be set. |
| [discover_eval.py](discover_eval.py) | Read-only score of the running gateway's discover against tests/fixtures/discover_eval.json. |
| [export_shareable_ui.py](export_shareable_ui.py) | Maintainer export with explicit source, separate destination and reviewed private profile; supports --dry-run. |
| [gazette_gather.py](gazette_gather.py) | Reads configured local sources and writes a newsletter materials draft. |
| [index_archives.py](index_archives.py) | Imports explicitly configured local archives into Qualia. |
| [index_voice_archive.py](index_voice_archive.py) | Imports explicitly configured voice archives into Qualia. |
| [install_anam_gateway_connector.py](install_anam_gateway_connector.py) | Stages connector source for machine-agent by default; --apply installs the named files. |
| [mcp_duplicate_audit.py](mcp_duplicate_audit.py) | Reports duplicate MCP names; --apply changes resolution rules. |
| [merge_toolmap.py](merge_toolmap.py) | Merges your own docs/toolmap cards into the tool taxonomy; dry run unless --write. |
| [pack-browser.ps1](pack-browser.ps1) | Opens the ChatGPT bridge's browser profile on its debugging port (ANAM_CHATGPT_CDP_PORT, default 9309); see the bridge walkthrough. |
| [refresh_model_farewells.py](refresh_model_farewells.py) | Compares your own data/model_farewells.json (not shipped; create it to use this) with the providers' deprecation pages; never writes. |
| [refresh_server_map.py](refresh_server_map.py) | Reads Discord metadata and writes the local map/database/search indexes. |
| [restart_anam_when_idle.py](restart_anam_when_idle.py) | Queues a restart for an external supervisor after its idle check; supervisor not included. |
| [setup_speech_engines.py](setup_speech_engines.py) | Creates or updates ElevenLabs resources and local IDs; supports --dry-run. |
| [smoke_startup.py](smoke_startup.py) | Imports app/configuration without starting lifespan; does not prove account login. |

Scripts that talk to the running app use ANAM_PORT (default 8790) and, where
the API needs it, ANAM_API_KEY from the environment or `.env`.

Live diagnostics can make network requests and start provider processes.
Optional integrations need installer-owned credentials or content; see
[external inputs](../EXTERNAL_INPUTS.md). Keep filenames stable because runtime
configuration may refer to their exact paths.
