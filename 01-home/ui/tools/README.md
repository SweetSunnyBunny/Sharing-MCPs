# UI tools

Run from the parent `ui` folder unless the selected module says otherwise.
Start with [installation](../README.md) or the [code guide](../CODE_GUIDE.md).
Read the module usage before running a helper with your private configuration.

| File | Responsibility and effects |
| --- | --- |
| [anam.py](anam.py) | Small command line for companions to reach the running app: `orb` sets an identity's Hearth emotion orb, `face` sets its little face (writes the local face store), `reach` sends another companion a message and prints the reply (POST /api/crosstalk/reach), and `council` opens a council where every companion takes turns over 1 to 5 rounds (POST /api/council/open), optionally mirrored to a Discord channel. Talks to ANAM_BASE_URL, default `http://localhost:<ANAM_PORT>` (8790), with ANAM_API_KEY from the environment or `.env`. |
| [clawd_alive_render.mjs](clawd_alive_render.mjs) | Renders an animated Clawd clip from a job file written by the studio; needs Node and Playwright. |
| [canvas_vault_backfill.py](canvas_vault_backfill.py) | Optional canvas/archive maintenance; inspect configured paths before running. |
| [carry_check.py](carry_check.py) | Read-only size and day-section report for your own `programs/*.md` files; none ship. |
| [comic_letter.py](comic_letter.py) | Letters comic panels and lays out a page from a JSON script; `--demo` makes a sample. |
| [compact_tool_metadata.py](compact_tool_metadata.py) | Reports raw tool results saved in old messages; `--write --archive <folder>` backs up the database first, then shrinks them. |
| [depth_shot.py](depth_shot.py) | One depth camera shot from a still; started by the studio inside a DepthFlow venv. |
| [demojibake.py](demojibake.py) | Repairs double-decoded export text; review input/output arguments before writing. |
| [lyric_pipeline_probe.py](lyric_pipeline_probe.py) | Checks the media stack on one short clip: stems, beats and word timing. |
| [media_stack_check.py](media_stack_check.py) | Verifies the isolated media environment's pinned versions without downloading models. |
| [print_book.py](print_book.py) | HTML or Markdown to print-shop and screen PDFs, optional booklet imposition. |
| [qcall.py](qcall.py) | Calls one tool on your Qualia MCP endpoint (QUALIA_MCP_URL, or the `qualia-backend` entry in ANAM_CLAUDE_CONFIG); the tool may write remote data. |
| [requirements-media.txt](requirements-media.txt) | Pinned packages for the separate media venv used by the studio tools. |
| [song_prepare_worker.py](song_prepare_worker.py) | Times a whole song for a lyric video (beats and word times); started by the studio in the media venv. |
| [sticker_cut.py](sticker_cut.py) | One die-cut sticker with a cut line from a picture. |
| [sticker_sheet.py](sticker_sheet.py) | Many die-cut stickers laid out on sticker-paper pages. |
| [timer_check.py](timer_check.py) | Read-only armed-timer health report. |
| [tool_loop_guard.py](tool_loop_guard.py) | Optional repeated-call hook; stores temporary session state and needs explicit hook configuration. |
| [upscale.py](upscale.py) | Upscales a picture 2x or 4x for print with a pinned local model (non-commercial licence). |
| [wrist_check.py](wrist_check.py) | Optional wearable: read-only check before a companion sends a tap (quiet hours, other armed taps, band worn). |
| [wrist_gate.py](wrist_gate.py) | Optional wearable: wraps wrist_check so every sender gets a verdict, with a clock-only fallback. |
| [wrist_heard.py](wrist_heard.py) | Optional wearable: read-only count of the taps the owner sent from the band. |

The media tools look for venvs and models under ANAM_MEDIA_TOOLS_DIR (default
`~/anam-tools`); the studio finds the media python through ANAM_MEDIA_PY.

Live diagnostics can make network requests and start provider processes.
Optional integrations need installer-owned credentials or content; see
[external inputs](../EXTERNAL_INPUTS.md). Keep filenames stable because runtime
configuration may refer to their exact paths.
