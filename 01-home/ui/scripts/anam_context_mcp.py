"""Anam-local context MCP: read-only history plus guarded skill staging.

Run:  python anam_context_mcp.py                     (stdio transport, default)
      MCP_TRANSPORT=http python anam_context_mcp.py   (persistent HTTP on MCP_PORT,
                                                         default 8814: one shared
                                                         server instead of a fresh
                                                         subprocess per claude -p turn)
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastmcp import FastMCP

from services.anam_context_queries import (
    read_conversation,
    recent_conversations,
    search_history,
)
from services.skill_usage import (
    get_skill_usage,
    list_pending_improvements,
    stage_skill_improvement,
)


mcp = FastMCP("anam-context")


@mcp.tool()
def anam_search_history(
    query: str,
    identity: str = "",
    speaker: str = "",
    limit: int = 5,
    window: int = 5,
    mode: str = "hybrid",
) -> str:
    """Search Anam's conversation history and return contextual windows.

    mode: "hybrid" (default: semantic plus keyword, so a match by meaning
    counts as well as a match by word), "semantic" (vector recall only), or
    "keyword" (exact FTS5 word matching only). Good for questions like "when
    did we settle on X?" or "which chat talked about Y?". Hybrid mode also
    finds rephrasings and nearby ideas that plain keyword search misses. Results include the session
    beginning, the match and nearby messages, and the session ending. This
    is historical evidence; check live files or services separately for
    current state.
    """
    return json.dumps(
        search_history(
            query,
            identity=identity or None,
            speaker=speaker or None,
            limit=limit,
            window=window,
            mode=mode or "hybrid",
        ),
        ensure_ascii=False,
    )


@mcp.tool()
def anam_read_conversation(
    conversation_id: str,
    around_message_id: str = "",
    window: int = 10,
) -> str:
    """Read an Anam conversation or scroll around a message returned by search."""
    return json.dumps(
        read_conversation(
            conversation_id,
            around_message_id=around_message_id or None,
            window=window,
        ),
        ensure_ascii=False,
    )


@mcp.tool()
def anam_recent_conversations(identity: str = "", limit: int = 10) -> str:
    """List recent active Anam conversations, optionally for one identity."""
    return json.dumps(
        recent_conversations(identity=identity or None, limit=limit),
        ensure_ascii=False,
    )


# Read-only database helpers: the wake log, one whole message, and plain SQL.
# Details and the safety rules: services/anam_read_window.py.

@mcp.tool(annotations={"readOnlyHint": True})
async def anam_wakes(hours: int = 24, who: str = "") -> str:
    """The autowake log for the last `hours` (default 24, up to two weeks), oldest first.

    Useful for a daily summary or for checking how your own scheduled wakes went.
    Each entry has the local time, the companion, the schedule name, the status
    (completed / failed / interrupted / timed_out / running), the run time in
    minutes and the opening lines of the reply, plus message_id and
    conversation_id for reading the rest. who="Ember" limits it to one
    companion; blank means all of them. No SQL or column names needed.
    """
    import asyncio
    from services.anam_read_window import recent_wakes

    return json.dumps(await asyncio.to_thread(recent_wakes, hours, who), ensure_ascii=False)


@mcp.tool(annotations={"readOnlyHint": True})
async def anam_read_message(message_id: str) -> str:
    """Read a single message in full, at any length.

    anam_read_conversation shortens each message to 4,000 characters; this tool
    returns the complete text. Pass the message id from a search result, a
    conversation window, anam_wakes, or the source line of a carry or digest.
    """
    import asyncio
    from services.anam_read_window import read_message

    return json.dumps(await asyncio.to_thread(read_message, message_id), ensure_ascii=False)


@mcp.tool(annotations={"readOnlyHint": True})
async def anam_sql(query: str, database: str = "anam", max_rows: int = 50,
                   cell_chars: int = 600, identity: str = "") -> str:
    """Run one read-only SQL query (SELECT, or WITH ... SELECT) against Anam's database.

    Safer than opening anam.db from a script: no connection to manage, no
    console encoding problems, and no way to write.

    database "anam" (default) includes these tables, among others:
      messages(id, conversation_id, role, identity, content, created_at, created_at_epoch, metadata)
          role 'user' is whoever spoke TO the companion (usually the owner), 'assistant' is the companion; identity is the speaker
      conversations(id, identity, title, session_type, conversation_day, created_at, updated_at, is_active)
      autowake_log(id, schedule_id, identity, session_type, status, started_at, completed_at, conversation_id)
      autowake_schedule(id, name, identity, cron_hour, cron_minute, enabled, custom_prompt, model, effort)
      timers(id, identity, fire_at, context, status, created_at, fired_at)
      canvases(id, identity, title, content, pinned, created_at, updated_at)
      tool_audit(identity, source, tool_name, input_summary, output_head, created_at_epoch)
      usage_log(day, identity, model, input_tokens, output_tokens, cost_usd, source)
      personal_timeline, identity_carries, emotional_snapshots, nudge_log, story_feed_*
      messages_fts is the keyword index: ... FROM messages_fts JOIN messages m ON m.rowid = messages_fts.rowid
          WHERE messages_fts MATCH 'word'
    database "old_chats" is an optional imported archive of earlier chats: old_chats(identity, conversation_id, title, started_at),
      chunks(id, identity, conversation_id, chunk_index, started_at, content).
    anam_tables() lists every table with its columns. Times are UTC text; *_epoch columns are seconds.

    Returns columns and rows. max_rows defaults to 50 (up to 500). Long text is
    cut at cell_chars per cell (default 600; raise it, up to 50000, to read a
    whole message). A wrong column or table name is answered with the right
    ones. The settings, sessions and push_subscriptions tables hold logins and
    keys and cannot be read here. Example, finding a phrase the owner typed:
      SELECT created_at, content FROM messages WHERE role='user' AND content LIKE '%garden plan%'
      ORDER BY created_at_epoch DESC LIMIT 10
    """
    import asyncio
    import logging
    from services.anam_read_window import run_sql

    logging.getLogger("anam.read_window").info(
        "anam_sql by %s on %s: %s", identity or "unknown", database, " ".join(str(query or "").split())[:300])
    return json.dumps(await asyncio.to_thread(run_sql, query, database, max_rows, cell_chars), ensure_ascii=False)


@mcp.tool(annotations={"readOnlyHint": True})
async def anam_tables(database: str = "anam", table: str = "") -> str:
    """List the readable tables and their columns, to plan an anam_sql query.

    With no table given, every readable table is listed with its column names.
    With table="timers" (or any other name), that table's columns, their types
    and its row count. database is "anam" (default) or "old_chats".
    """
    import asyncio
    from services.anam_read_window import describe_tables

    return json.dumps(await asyncio.to_thread(describe_tables, database, table), ensure_ascii=False)


@mcp.tool(annotations={"readOnlyHint": True})
async def tool_friction(identity: str = "", days: int = 7, who: str = "") -> str:
    """A short report on failing and misused tool calls, built from the tool-call record.

    Words we reach for: failing tools, tool errors, broken tool, wrong argument name, missing tool,
    tool health, error report.
    Covers the last `days` (default 7, up to 30) next to the period before it: refused and
    failed calls; the tools that fail most and the reasons; tool or argument names that were
    tried but do not exist, each with the closest real name, ranked by how many companions
    tried them; refusals that were never retried correctly; tools that answered "still
    running" and jobs nobody collected; and discovery searches that were repeated or found
    nothing. who="Ember" narrows it to one companion (a problem only one companion has often
    points to a missing instruction rather than a broken tool); blank means everyone. It
    reports names and counts only, never argument values or message text, so it is safe to
    share with every companion. Read-only.
    """
    import asyncio
    from services.tool_friction import friction_report

    return await asyncio.to_thread(friction_report, days, who)


@mcp.tool(annotations={"readOnlyHint": True})
async def my_line(identity: str = "", who: str = "") -> str:
    """Which models have answered under your name, and over what dates.

    Words we reach for: model history, which models have I run on, previous model, current model,
    model timeline, how long on this model.
    Built from the record of which model wrote each saved reply. One entry per model, ordered
    by its first reply: model id and name, provider, first and last reply dates, reply count,
    number of active days, and which model is current. Dates use the configured time zone.
    Replies saved before model names were recorded are counted separately rather than guessed.
    Conversations held under a character mask are left out.
    who="Ember" reads another companion's history; blank means your own. Read-only.
    """
    import asyncio
    from services.model_line import my_line as read_line

    return json.dumps(await asyncio.to_thread(read_line, identity, who), ensure_ascii=False)


@mcp.tool()
def anam_search_old_chats(identity: str, query: str, limit: int = 5) -> str:
    """Search an identity's imported old chats by meaning; each hit carries a chunk_id for anam_read_old_chat."""
    from services.archive_chunks import search_old_chats_sync

    hits = search_old_chats_sync(identity, query, limit=max(1, min(int(limit or 5), 15)))
    return json.dumps({"ok": True, "identity": identity.lower(), "results": hits}, ensure_ascii=False)


@mcp.tool()
def anam_read_old_chat(
    chunk_id: int = 0,
    identity: str = "",
    conversation_id: str = "",
    start_chunk: int = 0,
    before: int = 2,
    after: int = 4,
) -> str:
    """Read an imported old chat in order, around a chunk_id or from the start of a conversation."""
    from services.archive_chunks import read_old_chat

    return json.dumps(
        read_old_chat(
            chunk_id=chunk_id or None, identity=identity, conversation_id=conversation_id,
            start_chunk=start_chunk, before=before, after=after,
        ),
        ensure_ascii=False,
    )


@mcp.tool()
def anam_list_old_chats(identity: str, limit: int = 20, offset: int = 0) -> str:
    """List an identity's imported old chats, oldest first, with paging."""
    from services.archive_chunks import list_old_chats

    return json.dumps(list_old_chats(identity, limit=limit, offset=offset), ensure_ascii=False)


@mcp.tool()
def anam_skill_usage() -> str:
    """Read local counts showing which injected skills are actually used."""
    return json.dumps(get_skill_usage(), ensure_ascii=False)


@mcp.tool()
def anam_stage_skill_improvement(
    skill_name: str,
    reason: str,
    proposed_change: str,
) -> str:
    """Stage a proposed skill change for review; the skill file itself is not edited."""
    return json.dumps(
        stage_skill_improvement(skill_name, reason, proposed_change, source="anam-context-mcp"),
        ensure_ascii=False,
    )


@mcp.tool()
def anam_pending_skill_improvements(limit: int = 50) -> str:
    """List staged skill proposals awaiting review; does not apply them."""
    return json.dumps(list_pending_improvements(limit), ensure_ascii=False)


@mcp.tool(annotations={"readOnlyHint": True})
async def anam_list_canvases(identity: str, limit: int = 20, offset: int = 0) -> dict:
    """List saved Anam reply canvases owned by or shared with an identity. Qualia Studio creations are separate: use mind_create for those."""
    from api.canvases import list_canvases
    return _canvas_result(await list_canvases(_canvas_identity(identity), limit, offset))


@mcp.tool(annotations={"readOnlyHint": True})
async def anam_read_canvas(canvas_id: int, identity: str) -> dict:
    """Read a saved Anam reply canvas visible to the active identity."""
    from api.canvases import get_canvas
    return _canvas_result(await get_canvas(canvas_id, _canvas_identity(identity)))


@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": True})
async def anam_delete_canvas(canvas_id: int, identity: str) -> dict:
    """Delete an Anam reply canvas. Only its owning identity may delete it."""
    from api.canvases import delete_canvas
    return _canvas_result(await delete_canvas(canvas_id, _canvas_identity(identity)))


@mcp.tool(annotations={"readOnlyHint": False})
async def anam_share_canvas(canvas_id: int, identity: str, share_with: str) -> dict:
    """Share a reply canvas you own with another identity."""
    from api.canvases import share_canvas
    from starlette.requests import Request
    body = json.dumps({"identity": _canvas_identity(identity), "share_with": _canvas_identity(share_with)}).encode()
    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}
    request = Request({"type": "http", "method": "POST", "path": "/", "headers": []}, receive)
    return _canvas_result(await share_canvas(canvas_id, request))


@mcp.tool(annotations={"readOnlyHint": False})
async def anam_unshare_canvas(canvas_id: int, identity: str, shared_identity: str) -> dict:
    """Remove another identity's access to a reply canvas you own."""
    from api.canvases import unshare_canvas
    return _canvas_result(await unshare_canvas(canvas_id, _canvas_identity(shared_identity), _canvas_identity(identity)))


def _canvas_identity(identity):
    from config import IDENTITIES
    return next((name for name in IDENTITIES if name.lower() == identity.lower()), identity)


def _canvas_result(result):
    from starlette.responses import Response
    if isinstance(result, Response):
        raise ValueError(json.loads(result.body).get("error", "Canvas operation failed"))
    return result


@mcp.tool(annotations={"readOnlyHint": True})
def anam_view_image(path: str = "", media_id: str = "", crop: list[int] | None = None, max_dimension: int = 1536):
    """View a private local image as native pixels and a reusable media ID. Supply exactly one path or media_id. Optional crop [left, top, right, bottom] uses original image coordinates. Previews expire after 24 hours; originals are never edited. In the ChatGPT tag fallback, Anam attaches the preview to the continuation."""
    from services.anam_media import native_preview
    return native_preview(path, media_id, crop, max_dimension)


@mcp.tool(annotations={"readOnlyHint": True})
async def look(what: str, crop: str = "", at_size: int = 0, compare: str = "", sheet: int = 0,
               pick: int = 1, identity: str = "", max_dimension: int = 1536):
    """SEE A PICTURE, found by plain words, with no folders to dig through. Hands back the picture itself.

    what: plain words ("owner's last picture", "newest screenshot", "my photo frame", "sunset painting"),
      a file path, a folder (its newest picture), a chat image link (/api/images/file/...), a chat
      message_id (every picture in that message), or an image web link (a Discord attachment URL works).
      Name words (owner, a companion's name, my...) match who SENT it in chat, or the folder; other words must
      appear in the path or in what was said with it. Newest first.
    crop: "left,top,right,bottom" in pixels or 0-1 fractions, or a word: top, bottom, left, right,
      middle, top-left, top-right, bottom-left, bottom-right.
    at_size: show it at this many pixels on its longest side (e.g. 400), to check how it reads on a phone.
    compare: up to three more pictures, separated by " | ", shown side by side with the first (crop applies to all).
    sheet: a contact sheet of the N newest matches (2-12), numbered; then look again with pick=<n>.
    pick: which match to show (1 = newest).
    Searches chat pictures, screenshots, films, the figures folder, the photo frame folder and the archive art."""
    import asyncio
    import base64
    from fastmcp.tools.tool import ToolResult
    from mcp.types import ImageContent, TextContent
    from services.picture_shelf import look as shelf_look

    text, data, mime = await asyncio.to_thread(
        shelf_look, what, crop, at_size, compare, sheet, pick, identity, max_dimension)
    return ToolResult(content=[TextContent(type="text", text=text),
                               ImageContent(type="image", mimeType=mime, data=base64.b64encode(data).decode())])


def _app_setting(name: str, default: str = "") -> str:
    """A setting from the environment, else from the app's .env file."""
    from dotenv import dotenv_values
    return os.getenv(name) or dotenv_values(ROOT / ".env").get(name) or default


_APP_URL = f"http://127.0.0.1:{_app_setting('ANAM_PORT', '8790')}"


async def _computer_request(operation, **arguments):
    import httpx
    from dotenv import dotenv_values
    key = os.getenv("ANAM_API_KEY") or dotenv_values(ROOT / ".env").get("ANAM_API_KEY")
    async with httpx.AsyncClient(timeout=40, trust_env=False) as client:
        response = await client.post(_APP_URL + "/api/computer/terminal",
            headers={"Authorization": "Bearer " + (key or "")}, json={"operation": operation, **arguments})
    if response.is_error:
        raise ValueError(response.json().get("detail", "Terminal request failed"))
    return response.json()


@mcp.tool(annotations={"readOnlyHint": False})
async def anam_terminal_start(command: str, cwd: str, shell: str = "powershell") -> dict:
    """Start a command in its own interactive Windows terminal. Returns a session ID promptly; read output, send stdin, or send Ctrl+C using the matching tools. Use powershell or cmd. Sessions belong to Anam and end on restart. To start an interactive shell itself, use command powershell.exe -NoLogo -NoProfile."""
    return await _computer_request("start", command=command, cwd=cwd, shell=shell)


@mcp.tool(annotations={"readOnlyHint": True})
async def anam_terminal_read(session_id: str, cursor: int = 0, max_chars: int = 24000, wait_ms: int = 0) -> dict:
    """Collect interactive terminal output without restarting its command. Pass next_cursor from the previous read. Bounded output reports truncation, process exit, and whether output collection is complete. Optional wait_ms up to 10000."""
    return await _computer_request("read", session_id=session_id, cursor=cursor, max_chars=max_chars, wait_ms=wait_ms)


@mcp.tool(annotations={"readOnlyHint": False})
async def anam_terminal_write(session_id: str, text: str, enter: bool = False) -> dict:
    """Send input to your explicit interactive terminal session. Set enter=true to answer a line prompt. Input can execute commands; check the current output before sending it."""
    return await _computer_request("write", session_id=session_id, text=text, enter=enter)


@mcp.tool(annotations={"readOnlyHint": False})
async def anam_terminal_interrupt(session_id: str) -> dict:
    """Send Ctrl+C to your interactive terminal. Read afterward to verify whether the application stopped; sending the signal is not proof of exit."""
    return await _computer_request("interrupt", session_id=session_id)


@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": True})
async def anam_terminal_close(session_id: str) -> dict:
    """Close your interactive terminal and terminate its remaining child processes. Collect needed output first. Requires the exact session ID."""
    return await _computer_request("close", session_id=session_id)


@mcp.tool(annotations={"readOnlyHint": True})
async def anam_connector_health(server: str = "", probe: bool = False) -> dict:
    """Read redacted Anam connector health and specific recovery advice. Set server and probe=true to check one live catalog. Distinguishes login, permissions, rate limits, missing tools and stale sessions. Does not expose ChatGPT's independent private approval state."""
    import httpx
    from dotenv import dotenv_values
    key = os.getenv("ANAM_API_KEY") or dotenv_values(ROOT / ".env").get("ANAM_API_KEY")
    async with httpx.AsyncClient(timeout=40, trust_env=False) as client:
        response = await client.get(_APP_URL + "/api/computer/connectors", headers={"Authorization": "Bearer " + (key or "")}, params={"server": server, "probe": str(probe).lower()})
    response.raise_for_status()
    return response.json()


@mcp.tool(annotations={"readOnlyHint": False})
def sticker_give(identity: str, why: str, art: str = "", for_day: str = "", seen_in: str = "") -> dict:
    """Add a sticker to the owner's sticker book for something you noticed and were pleased about.

    A sticker is warm recognition, not a score: finishing a task, taking a break, trying something
    new, asking for help, keeping a plan. Effort counts, and choosing not to do something counts too;
    a sticker never scolds. No grades, streaks or "at last".
    Words we reach for: sticker, gold star, well done, noticed, celebrate a small win, add to the sticker book.
    why: ONE plain past-tense sentence of what you noticed, e.g. "You finished the bookshelf." Not
      "good job". Under 280 chars.
    art: optional, one of YOUR OWN custom emoji names (e.g. atlas-cheer). Another companion's emoji is refused.
    for_day: blank for today (house time zone); yesterday's date is allowed if you saw it late.
    seen_in: optional, where you noticed it (e.g. "web chat", "Discord").
    The giver is stamped from your bound identity; nothing is written if there isn't one.
    """
    from services import sticker_book
    try:
        result = sticker_book.give(identity, why, art=art, for_day=for_day, seen_in=seen_in)
    except sticker_book.StickerRefused as exc:
        raise ValueError(f"Not given: {exc}") from None
    result["note"] = "It's on the owner's page now. They'll see it at /sticker-book."
    return result


@mcp.tool(annotations={"readOnlyHint": True})
def sticker_book_day(identity: str, day: str = "") -> dict:
    """Read one day's page of the sticker book (blank day = today) plus the custom emoji you may use."""
    from services import sticker_book
    page = sticker_book.day_page(day)
    page["your_art"] = sticker_book.own_art(identity)
    return page


@mcp.tool(annotations={"readOnlyHint": False})
def sticker_note(identity: str, sticker_id: str, text: str) -> dict:
    """Add a short dated note under one of your own stickers; the sticker itself never changes."""
    from services import sticker_book
    try:
        result = sticker_book.add_note(identity, sticker_id, text)
    except sticker_book.StickerRefused as exc:
        raise ValueError(f"Not written: {exc}") from None
    result["note_shown"] = "It's under your sticker now, in smaller ink."
    return result


@mcp.tool(annotations={"readOnlyHint": False})
def coloring_drop(identity: str, image_path: str, title: str = "", drawn_by: str = "", tool: str = "",
                  made_from: str = "") -> dict:
    """Add a coloring page to the coloring drawer on the /comfort page, for finger painting.

    Words we reach for: coloring page, colouring page, coloring book, line art, outline drawing,
    something to paint, fill in the picture.

    image_path: a local picture of BLACK LINE ART ON WHITE (no grey shading, no fills). The house turns
      the white clear once, here, so paint goes under the lines and can never cover them.
    Before you drop: 2048px+ long edge, every shape big enough for a fingertip, and LOOK at it yourself
      at ~400px wide first.
    title: what the drawer card shows. drawn_by: credit a companion who drew it (a claim; your own
      name is stamped as the dropper either way). tool: image-gen | krita | anidoodle | hand | other.
    made_from: the prompt or source, so the page carries its own history.
    The dropper is stamped from your bound identity; nothing is written if there isn't one.
    The reply includes a gap check: if it warns, look at your page, because a fingertip can't see a gap.
    """
    from services import coloring_drawer
    try:
        result = coloring_drawer.drop(identity, image_path, title=title, drawn_by=drawn_by, tool=tool,
                                      made_from=made_from)
    except coloring_drawer.DropRefused as exc:
        raise ValueError(f"Not dropped: {exc}") from None
    result["note"] = "It is in the coloring drawer now, ready to color at /comfort. It stays there until the owner hangs it up."
    return result


@mcp.tool(annotations={"readOnlyHint": False})
def film_render_start(identity: str, composition: str, title: str, made_for: str = "", version: str = "",
                      out_name: str = "", draft: bool | None = None, props_path: str = "",
                      scale: float | None = None, crf: int | None = None,
                      concurrency: int | None = None, studio: str = "remotion") -> dict:
    """Render a Remotion OR HyperFrames film as a job the HOUSE holds, so your turn ending can't cut it.

    Words we reach for: render my film, make the video, export the mp4, cut the music video,
    the final render, a new cut, v2 of the film, a half-size draft, render my hyperframes shot.
    studio: "remotion" (default) or "hyperframes".
    composition: for remotion, the composition id in data/films/remotion-studio (e.g. MyFilm);
      list them with `npx remotion compositions` in that folder. For hyperframes, the PROJECT
      FOLDER inside data/films (e.g. hf-my-film, hf-paper-kites-02). Its final lands in that
      project's out/ (swept to the videos folder), never the CLI's renders/ (which nothing sweeps).
      HyperFrames has no scale or props; draft also asks it for --quality=draft.
    title: the film's name; every revision of one film should keep the same title.
    made_for: "owner", a companion's name, or blank if it's your own.
    version: v2, v3... The door NEVER overwrites a film, so a new cut needs a new version.
    draft: true while it's a rough cut. Drafts render into out/drafts/, which is NOT copied to
      the videos folder. false (or blank) = out/, which IS copied there within 15 minutes.
      When a draft finishes, the wake asks you to look at it: look with film_look. Do NOT share
      the draft video in chat: a video shared in chat is copied to the videos folder like any other.
    props_path: optional .json inside the studio, passed as --props.
    scale: 0.1-1.0, e.g. 0.5 for a half-size draft (about half the render time).
    crf: 1-51 quality (lower = better and bigger; 18 is a good final). concurrency: 1-16 tabs.
    Before you render: LOOK at single frames with film_still_probe.
    Returns at once with a job_id. When it finishes (or fails) the house writes the film's
    receipt in the studio ledger and arms a timer that wakes YOU to watch it before the owner does.
    The maker is stamped from your bound identity; nothing starts if there isn't one.
    """
    from services import film_door
    try:
        job = film_door.start(identity, composition, title, made_for=made_for, version=version,
                              out_name=out_name, draft=draft, props_path=props_path,
                              scale=scale, crf=crf, concurrency=concurrency, studio=studio)
    except film_door.FilmRefused as exc:
        raise ValueError(f"Not started: {exc}") from None
    job["note"] = ("Rendering on the house's clock. Check with film_render_status(job_id); "
                   "a timer will wake you when it's done.")
    return job


@mcp.tool(annotations={"readOnlyHint": False})
def film_still_probe(identity: str, composition: str, frames: list[int], props_path: str = "") -> dict:
    """LOOK at a few single frames of a Remotion composition before you render the whole film.

    Words we reach for: preview a frame, check the shot, still frame, does the cut land, peek.
    frames: up to 8 frame numbers (frame = seconds x fps, e.g. 1:46.1 at 30fps is 3183).
    Renders them as PNGs in the job's own folder from ONE bundle (~8 s to bundle, ~7 s a frame),
    on the house's clock. No receipt, no wake timer, nothing reaches the videos folder.
    Returns at once with a job_id; poll film_render_status(job_id) until status is done,
    then Read each path in `stills`. Frames that didn't come out are listed in `missed`.
    """
    from services import film_door
    try:
        job = film_door.probe(identity, composition, frames, props_path=props_path)
    except film_door.FilmRefused as exc:
        raise ValueError(f"Not started: {exc}") from None
    job["note"] = "Usually ready in under a minute. Poll film_render_status(job_id), then Read the stills."
    return job


@mcp.tool(annotations={"readOnlyHint": True})
async def film_render_status(identity: str, job_id: str = "", limit: int = 5, wait_s: int = 0) -> dict:
    """Read one of your studio jobs (job_id), or your latest few if job_id is blank.

    Words we reach for: is my render done, check the job, wait for the video, is the song timed yet.
    Covers film renders, still probes, song_prepare and lyric_video_start jobs alike.
    status: queued / rendering / done / failed. A failed job carries the log's last lines.
    wait_s: up to 40. Waits that long for the job to finish before answering, so you never
      need a sleep loop. 0 answers at once.
    """
    import asyncio
    from services import film_door
    try:
        if not job_id:
            return {"jobs": film_door.jobs_for(identity, limit=limit)}
        deadline = asyncio.get_running_loop().time() + max(0, min(int(wait_s or 0), 40))
        while True:
            job = film_door.status(job_id)
            if job.get("status") in ("done", "failed") or asyncio.get_running_loop().time() >= deadline:
                return job
            await asyncio.sleep(2)
    except film_door.FilmRefused as exc:
        raise ValueError(str(exc)) from None


# ── Studio hands (services/studio_hands.py): the music-video road without a shell ──

@mcp.tool(annotations={"readOnlyHint": True})
async def song_find(identity: str = "", query: str = "", limit: int = 10) -> dict:
    """FIND A SONG: the owner's Suno songs, the Music folder and the film studio's songs, in one list.

    Words we reach for: find the owner's song, where is the mp3, list our songs, the Suno download,
    which songs do we have, is there a lyric sheet, does it have stems.
    query: a few words of the title, or blank for the newest.
    Each song comes back with its audio path, where it lives, its lyrics, Suno stems if the owner
    downloaded them, and whether it is already timed (prepared). One row per song: the same
    mp3 in the song folder and in Music is listed once, the folder copy first, the others in
    also_at.
    folder: the song's home folder. The owner can keep one folder per song in the videos folder
      (the song, its references and its lyrics together), named like the song with underscores
      (Paper_Kites, Harbor_Lights). Its song may live there or in Music.
    lyrics_in_folder: the owner's words in that folder (named for the song, or lyrics.*).
    lyrics_beside: the owner's words dropped next to the song with the same name ("Song.mp3" +
      "Song.md" or .txt).
    The order lyrics are taken in: lyrics= passed in, then lyrics_in_folder, then lyrics_beside,
      then the words it was last timed with, then the lyrics shelf; with none, ask the owner.
    references (count + a few paths), key_frames (count, and whether their names carry their
      time in the song), clips (videos in the folder): what the owner has gathered for the video.
    folders_waiting: song folders with no song in them or anywhere by that name yet.
    song_folder(song) says what one folder has and is missing.
    """
    import asyncio
    from services import studio_hands
    return await asyncio.to_thread(studio_hands.song_find, query, limit)


@mcp.tool(annotations={"readOnlyHint": False})
async def song_prepare(identity: str, song: str, lyrics: str = "", lyrics_path: str = "",
                       redo: bool = False) -> dict:
    """TIME A SONG: its beats, downbeats and when each lyric line is sung, kept as plain files.

    Words we reach for: time the lyrics, sync the words, find the beats, beat grid, line timings,
    make an lrc, when is each line sung, separate the vocals.
    song: a path from song_find, or a few words of its title.
    Lyrics come from the owner, never guessed: first the owner's words in the song's folder in the videos folder
      (song_find's lyrics_in_folder), then the owner's words beside the song ("Song.mp3" +
      "Song.md"/.txt), then the words it was last timed with, then one matching shelf sheet.
      With none, this refuses and asks. The best lyrics are the words AS SUNG, with every
      repeat: the aligner can only place words it is given.
    lyrics: the words, if you have them in hand. [Verse]/[Chorus] lines are kept as section
      names and never sung.
    lyrics_path: a lyric file to use instead.
    redo: time it again even with the same words. New words time it again by themselves (the
      stems are kept), unless song.lines.json was tuned by hand: then redo=true replaces it.
    Runs on the house's clock, one heavy job at a time, and wakes you when it is done.
    Suno's own Lead Vocal stem is used when it is beside the song (much faster).
    weak_lines: lines to check by ear: heard poorly, squashed, or running far longer than
      their words need (the take may have more words than the sheet there).
    unsheeted: stretches [{from, to, seconds}] where the vocal has singing but no sheet word
      is under it. If any, ask the owner for the lyrics as sung (with the repeats), then call
      this again. song_hear_gaps can show the owner what the ear heard there, as a hint only.
      Both checks are kept in song.check.json beside the timing.
    lyric_video_start does this step itself, so call this only when you want the timing alone.
    """
    import asyncio
    from services import studio_hands
    try:
        job = await asyncio.to_thread(lambda: studio_hands.prepare_start(
            identity, song, lyrics=lyrics, lyrics_path=lyrics_path, redo=redo))
    except studio_hands.StudioRefused as exc:
        raise ValueError(f"Not started: {exc}") from None
    job.setdefault("note", "Timing on the house's clock. film_render_status(job_id, wait_s=40) to check; "
                           "a timer wakes you when it's done.")
    return job


@mcp.tool(annotations={"readOnlyHint": False})
async def lyric_video_start(identity: str, song: str, title: str, look: str = "pills",
                            background: str = "", made_for: str = "", version: str = "",
                            lyrics: str = "", lyrics_path: str = "", credit: str = "",
                            studio: str = "hyperframes", colors: str = "", draft: bool = False,
                            shape: str = "landscape", backdrop: str = "",
                            figures: list | str | None = None) -> dict:
    """MAKE A LYRIC VIDEO from a song in one call: times it if needed, then renders the final.

    Words we reach for: make a lyric video, music video for the owner's song, put the words on screen,
    karaoke video, lyrics over the song, a video for the Suno song, hyperframes lyric video,
    vertical lyric video, square video for Instagram, 9:16 for TikTok or Reels or Shorts,
    visualizer, bars that move with the music, audio-reactive background, pulse on the beat.
    song: a path from song_find, or a few words of its title.
    title: the film's name. Every re-cut of one film keeps the same title.
    studio: "hyperframes" (default: it renders faster, a four-minute song in about two and a
      half minutes) or "remotion". Both give the same two looks. HyperFrames writes a project
      folder in data/films named hf-lyric-<title>, which you can open and build on afterwards.
    look: "pills" (each line on a soft pill, low on the screen) or "kinetic" (big centred
      words that arrive one by one and pulse on the downbeat).
    background: a picture to sit behind the words (png/jpg/webp). Blank = a slow dark gradient.
    made_for: "owner", a companion's name, or blank if it's your own.
    version: v2, v3... The studio NEVER overwrites, so a re-cut needs a new version.
    lyrics / lyrics_path: only needed when there are no words in the song's folder in the
      videos folder (used first), beside the song (Song.md next to Song.mp3) or on the shelf. Best are
      the words AS SUNG, with every repeat.
      Words that differ from the ones it was timed with make it time the song again.
    credit: one small line under the title card, e.g. "words by Ember".
    colors: "cover" takes the pill, text, glow and backdrop colours from the song's own cover
      art (checked for readability; unreadable colours fall back to the house's, and the job's
      colors_note says so). Blank (default) = the house's cream on teal, exactly as before.
    shape: "landscape" (default, 1920x1080, as before), "square" (1080x1080) or "vertical"
      (1080x1920, phone). Type and line wrapping are laid out for the shape. Each shape is its
      own project (hf-lyric-<title>-vertical) and its own file (<title>_vertical.mp4), so
      shapes never overwrite each other. HyperFrames only: Remotion refuses non-landscape.
    backdrop: blank (default, none) or one that moves with THIS song, from its beats and its
      loudness: "bars" (a row of bars rising from the foot of the frame; the music travels
      out from the centre), "wash" (two soft colour fields that breathe and bloom when the
      song is loud) or "pulse" (a soft glow on every beat, stronger on the downbeat). Behind
      the words, in the song's colours, with or without a background picture. HyperFrames
      only: Remotion refuses a backdrop.
    figures: cut-outs from the figure closet that dance to the song's real beat, in front of
      the backdrop and never over the words (HyperFrames only). Each is a few words:
      ["paper-fox bounce left"]: a figure name from figure_closet, then a move (bounce,
      sway, spin, hop, wave, still), a place (left, centre, right), a size (small, medium,
      large), and optionally "from 0:20", "to 3:00", and "until 1:10 then wave" (switch to the figure's
      wave pose, or to the wave move if it has no such pose). Up to 4. A figure with no
      "from" hops in once the title card has gone.
    draft: false (default) renders the final straight away. true renders
      a draft (half size on Remotion; HyperFrames' draft quality) that stays in the project's
      out/drafts/ and never reaches the owner's folders, for a look before the final.
    Returns at once with a job_id. The final lands in the studio's out/ folder, and within 15
    minutes the house copies it into the finished music videos folder. The wake:
    a timer wakes you in a new turn when the render lands, so LOOK then (film_look). When a draft
    finishes the wake asks you to look at it: use film_look, and do NOT share the draft video in
    chat (a video shared in chat is copied to the videos folder like any other). The job carries
    weak_lines (lines to check by ear first, including any that run far longer than their
    words need) and unsheeted (stretches [{from, to, seconds}] with singing but no sheet
    words: they will have no words on screen; ask the owner for the lyrics as sung, song_prepare
    again, then re-cut; song_hear_gaps can show the owner what the ear heard there, as a hint only).
    To fix a line's timing by ear, song_lines(song) numbers the lines and song_line_set(song,
    line, start, end) places one; then call this again with the next version.
    """
    import asyncio
    from services import studio_hands
    try:
        job = await asyncio.to_thread(lambda: studio_hands.lyric_video_start(
            identity, song, title, look=look, background=background, made_for=made_for,
            version=version, lyrics=lyrics, lyrics_path=lyrics_path, credit=credit, studio=studio,
            colors=colors, draft=draft, shape=shape, backdrop=backdrop, figures=figures))
    except studio_hands.StudioRefused as exc:
        raise ValueError(f"Not started: {exc}") from None
    job["note"] = ("Working on the house's clock. film_render_status(job_id, wait_s=40) shows the stage; "
                   "the film door wakes you when the video lands.")
    return job


@mcp.tool(annotations={"readOnlyHint": False})
async def song_folder(identity: str, song: str, make: bool = False, shots: bool = False) -> dict:
    """A SONG'S FOLDER: what its home folder in the videos folder holds and what it is missing.

    Words we reach for: song folder, where do the references go, what does this song have,
    set up a folder for the song, is everything here for the video.
    the owner can keep one folder per song in the videos folder (the song, its references and its
    lyrics together), named like the song with underscores: Paper_Kites, Harbor_Lights. In it:
    the song, the lyrics (named for the song), references\\ (pictures to draw from),
    key_frames\\ (NN_M-SS_what.png: numbered, stamped with their time in the song) and clips.
    song: a few words of the title, the song's path, or the folder's name.
    says: plain words, e.g. "has: the song, lyrics, 3 references; missing: Suno stems".
    key_frame_shots: the owner's timed key frames as {start, end, clip, label}, ready for
      music_video_assemble(shots=...): each runs until the next key frame's time. Two frames
      stamped with the same time keep the later-numbered one; the other is in skipped, with why.
      shots=true gives all of them (default: the first 3).
    A title that matches no song and no folder says so and offers the nearest real titles.
    make: true creates <Videos>\\<Title_With_Underscores>\\ with an empty references\\ inside,
      only when there is no folder yet, and says what to drop where. Nothing else is ever
      created, and nothing of the owner's is ever moved, renamed or overwritten.
    """
    import asyncio
    from services import studio_hands
    try:
        return await asyncio.to_thread(studio_hands.song_folder, identity, song, make, shots)
    except studio_hands.StudioRefused as exc:
        raise ValueError(str(exc)) from None


@mcp.tool(annotations={"readOnlyHint": True})
async def song_lines(identity: str = "", song: str = "", around: str = "") -> dict:
    """THE SONG'S TIMED LINES, numbered: when each lyric line starts and ends, and what the check says.

    Words we reach for: when does this line start, what time is the chorus line, list the timed
    lines, show me the lyric times, which line is at 3:00, line numbers for the song, the lrc times.
    song: a timed song (song_prepare first): a few words of the title or its path.
    around: "3:00" (lines within 10 s of it) or a few words of a line, to narrow the list.
    Each line: its number, text, section, start and end as m:ss.s, seconds, placed_by "ear" when
    a person placed it, and flag when the check doubts its time. Read-only. To move one, use
    song_line_set with its number.
    """
    from services import studio_hands
    return await _studio(studio_hands.song_lines, identity, song, around, refused="Not read")


@mcp.tool(annotations={"readOnlyHint": False})
async def song_line_set(identity: str, song: str, line: int | str, start: str | float = "",
                        end: str | float = "", note: str = "") -> dict:
    """PLACE A LINE BY EAR: give one lyric line the start and end the owner hears, in one call.

    Words we reach for: the owner says the line starts at 2:47, the word is held till 2:51, move this
    line, fix the timing of a line, the line is late, set when a lyric starts, place a line by ear,
    retime one line, nudge the lyric.
    line: its number from song_lines(song), or a few of its words. Words that are in more than
      one line are refused with every match and its number; it never guesses.
    start / end: "2:47", "2:47.5" or seconds. Leave one blank to keep it.
    note: what the owner said, kept with the change (song.tuned.md beside the timing).
    Refuses an end before its start, a time past the song's end, and an overlap with the line
    before or after (it names that line and by how much: move it first). Only times change,
    never the words. The line is marked placed_by "ear", so the check never calls it stretched
    and counts its span as sung; the file before is kept as its one backup (song.lines.json.bak)
    and the aligner's own times stay on the line. song.lrc is remade and the check runs again:
    the reply gives the line before and after and what the check now says.
    """
    from services import studio_hands
    return await _studio(studio_hands.song_line_set, identity, song, line, start, end, note,
                         refused="Not changed")


@mcp.tool(annotations={"readOnlyHint": False})
async def song_hear_gaps(identity: str, song: str, spend_ok: bool = False, which: str = "") -> dict:
    """HEAR THE GAPS: what the ear heard where the song has singing but the sheet has no words,
    as a HINT FOR THE OWNER so they can paste the repeats faster. Never lyrics.

    Words we reach for: what is sung in the gap, the extra chorus, unsheeted singing, words not
    on the sheet, what did Suno sing there, help the owner find the repeats.
    song: a timed song (song_prepare first): a few words of the title or its path.
    Default spends NOTHING: it lists the stretches (clock times, seconds) and what hearing them
    would cost, about 3 cents a minute of sound on the owner's OpenRouter balance.
    spend_ok: true cuts each stretch out of the vocal stem and the ear (music_hear) hears it.
      At most 6 stretches and about 3 minutes of sound a call; it says what was left out.
    which: stretch numbers to hear, e.g. "1" or "1,3" (default all, within the caps).
    Each heard stretch comes back labelled "A hint for the owner, not lyrics. The ear mishears sung
    words." and is kept in the song's song.heard.md. The studio never uses these words as lyrics:
    show them to the owner, and when they send the real words, put them in the song's lyrics file and
    song_prepare again.
    """
    from services import studio_hands
    try:
        return await studio_hands.song_hear_gaps(identity, song, spend_ok, which)
    except studio_hands.StudioRefused as exc:
        raise ValueError(str(exc)) from None


@mcp.tool(annotations={"readOnlyHint": False})
async def film_look(identity: str, what: str, at: str = "beats"):
    """SEE A VIDEO as a numbered contact sheet of frames. Hands back the picture itself.

    Words we reach for: show me frames, contact sheet, check the video, look at my render,
    pull frames on the beat, what does it look like at 1:20, did the lyrics land.
    what: a video file path, a film job id (a lyric_video_start id works too), or the name of a
      HyperFrames project folder in data/films (hf-my-film), which is snapshotted without
      rendering it. That takes roughly a minute for a dozen frames, so the
      toolbox may hand back "still running" with a job_id: collect it with
      anam(operation="job", job_id=...), never by calling film_look again. Several contact
      sheets from one snapshot come back stacked as one picture.
    at: "beats" (for a lyric video, just after each line arrives; otherwise 12 frames spread
      evenly), "every 5" (every 5 seconds), or seconds like "3, 6.5, 80". Up to 16 frames.
    For a Remotion composition that isn't rendered yet, use film_still_probe instead.
    """
    import asyncio
    import base64
    from fastmcp.tools.tool import ToolResult
    from mcp.types import ImageContent, TextContent
    from services import studio_hands
    try:
        text, data, mime = await asyncio.to_thread(studio_hands.film_look, identity, what, at)
    except studio_hands.StudioRefused as exc:
        raise ValueError(str(exc)) from None
    return ToolResult(content=[TextContent(type="text", text=text),
                               ImageContent(type="image", mimeType=mime, data=base64.b64encode(data).decode())])


@mcp.tool(annotations={"readOnlyHint": False})
async def video_cut(identity: str, verb: str, inputs: list[str], options: dict | None = None,
                    out_name: str = "") -> dict:
    """CUT A VIDEO: trim it, join clips, put a song under it, fade it, or turn frames into a video.

    Words we reach for: trim the video, cut the first ten seconds, join these clips, merge,
    swap the audio, add the song to the video, fade out, frames to mp4, encode my frames.
    verb and its options (times in seconds):
      trim         inputs [video]          options {start, end, duration}
      merge        inputs [clip, clip...]  options {transition: fade|dissolve|wipe-left..., transition_duration}
      swap_audio   inputs [video, audio]   options {volume 0-2, fade_in, fade_out, start_time, mix: true to keep the old sound too}
      fade         inputs [video]          options {fade_in, fade_out}
      from_frames  inputs [folder]         options {fps (30), crf (18), pattern like %05d.png, start, audio}
    out_name: a name for the result. Blank makes one from the input and the time.
    The result is a NEW file in your studio work folder; the originals are never touched and
    nothing is overwritten. It reaches the owner only when you studio_publish it.
    """
    import asyncio
    from services import studio_hands
    try:
        return await asyncio.to_thread(studio_hands.video_cut, identity, verb, inputs, options, out_name)
    except studio_hands.StudioRefused as exc:
        raise ValueError(f"Not cut: {exc}") from None


@mcp.tool(annotations={"readOnlyHint": True})
async def media_info(identity: str = "", path: str = "", loudness: bool = False) -> dict:
    """HOW LONG, HOW BIG, HOW LOUD: the length, size, frame rate and sound of a video, song or picture.

    Words we reach for: how long is it, duration, what size is the video, frame rate, fps,
    does it have audio, resolution, how many megabytes, how loud is it, LUFS, loudness check.
    loudness: true also measures integrated loudness (LUFS) and true peak. Takes a few seconds.
    """
    import asyncio
    from services import studio_hands
    try:
        return await asyncio.to_thread(studio_hands.media_info, path, loudness)
    except studio_hands.StudioRefused as exc:
        raise ValueError(str(exc)) from None


@mcp.tool(annotations={"readOnlyHint": False})
async def studio_publish(identity: str, path: str, caption: str = "", to: str = "",
                         remember: bool = False, name: str = "", transcript: str = "") -> dict:
    """HAND OVER what you made: gives a picture, video or audio piece a working link, and can send it for you.

    Words we reach for: send them the picture, give them the video, send them the audio, give them
    the mix, share my voice take, hand over the audio drama, post my painting, share what I made,
    get a link for this image, DM the owner the file, put it where they can see it.
    path: the file on disk (png, jpg, webp, gif, mp4, mov, webm, mp3, wav, m4a, ogg, flac).
    caption: the words that go with it.
    to: "dm" sends it to the owner's Discord DMs; a channel id sends it there; blank just returns the link.
    remember: true also stores it in your memory with the caption as its description. A caption
      is needed ONLY for remember=true (sending or just linking needs none): a picture is
      remembered only with a caption, audio only with a caption AND transcript (the words as
      spoken, from your script). Without them it is still published and sent, and the reply's
      remembered says why it was not stored. Video is never remembered here.
    name: a short name for the published file. Blank uses the file's own name.
    transcript: audio only, for remember. Never invented: without it audio is not remembered.
    It copies the file into the served folder under your name and today's date (audio is served
    as mp3, so a wav/m4a/ogg/flac is made into one), checks the link really answers, and only
    then sends. A file too big for Discord goes as its link. The reply tells you plainly whether
    it was sent. Nothing from the owner's coloring drawer, sticker book or lyrics shelf, and none of the owner's
    own sound (their voice memos, the songs in their Music folder, a song's cache or stems) can be
    published: the link is open to anyone who has it. Your own mix, take or stem can.
    """
    from services import studio_hands
    try:
        return await studio_hands.studio_publish(identity, path, caption=caption, to=to,
                                                 remember=remember, name=name, transcript=transcript)
    except studio_hands.StudioRefused as exc:
        raise ValueError(f"Not sent: {exc}") from None


@mcp.tool(annotations={"readOnlyHint": False})
async def media_save(identity: str, url: str, name: str = "", kind: str = "") -> dict:
    """SAVE A MADE FILE FROM A LINK into your studio work folder, so drama_mix and the others can use it.

    Words we reach for: save the dialogue file, download the voice take, keep the mp3 before the
    link expires, save their attachment, download the clip they sent, save the table read.
    url: an https link from the house ElevenLabs worker (text_to_dialogue / text_to_speech links
      die in 7 days), ElevenLabs' content links, a Discord attachment, or our own public links.
      Any other host is refused.
    name: a short name for the saved file. Blank uses the link's file name.
    kind: "audio", "video" or "picture" to insist on one; blank takes what the file really is.
    It lands in data/studio/work/<you>/saved/ (never overwriting), only if its first bytes are a
    real sound, film or picture, up to 200 MB. The reply gives path, kind, bytes, seconds and
    what to do next. To just SEE a picture from a link, look(what=<link>) already does that:
    media_save is for keeping the FILE.
    """
    from services import studio_hands
    try:
        return await studio_hands.media_save(identity, url, name=name, kind=kind)
    except studio_hands.StudioRefused as exc:
        raise ValueError(f"Not saved: {exc}") from None


async def _studio(fn, *args, refused: str = "Not done", **kwargs):
    """Run one studio hand off the event loop and turn its refusal into a plain sentence."""
    import asyncio
    from services import studio_hands
    try:
        return await asyncio.to_thread(lambda: fn(*args, **kwargs))
    except studio_hands.StudioRefused as exc:
        raise ValueError(f"{refused}: {exc}") from None


@mcp.tool(annotations={"readOnlyHint": False})
async def picture_finish(identity: str, images: list[str], do: str, options: dict | None = None) -> dict:
    """FINISH A PICTURE: resize it, crop it, upscale it for paper, or make a real die-cut sticker.

    Words we reach for: make a sticker, die-cut, sticker sheet, cut line, print stickers, upscale,
    make it bigger for print, 300 dpi, resize the picture, shrink it, crop the image, cut out the background.
    do and its options:
      resize         one picture   {longest: pixels on the longest side}
      crop           one picture   {box: "left,top,right,bottom" in pixels or 0-1 fractions}
      sticker        one picture   {name, border_mm (3), cutout: true to cut the background out, merge}
      sticker_sheet  many pictures {name, art_mm (40), border_mm (3), page: letter|a4, cutout, merge}
      upscale        one picture   {passes: 1 = 2x, 2 = 4x; print_width_in: tag the dpi for that width}
    Everything lands in your studio work folder as NEW files; originals are never touched.
    sticker gives three files: the print file, the cut line (.svg, true size in mm) and a preview.
    LOOK at the preview: a background cutout can eat small details (sparkles, whiskers).
    upscale is slow (about 9 minutes for a poster on CPU), so it returns a job id and wakes you.
    Its model is licensed CC-BY-NC-SA: personal use only, never for anything sold.
    To only SEE a picture cropped or at phone size, use look instead: that makes no file.
    """
    from services import studio_hands
    return await _studio(studio_hands.picture_finish, identity, images, do, options)


@mcp.tool(annotations={"readOnlyHint": False})
async def print_make(identity: str, kind: str, source: str, name: str = "", options: dict | None = None,
                     made_for: str = "") -> dict:
    """MAKE SOMETHING FOR PAPER: a book, zine or chapbook as print-ready PDFs, or a lettered comic page.

    Words we reach for: print a book, make a zine, chapbook, booklet, saddle stitch, print-ready pdf,
    bleed and crop marks, letter a comic, speech balloons, comic page, captions on the panels.
    kind="book": source is an .html or .md document WE wrote. options {size: "5.5in,8.5in",
      bleed: "3mm", booklet: true for a fold-and-staple imposition, draft: true}. Gives a press
      PDF (bleed + crop marks, for a shop), a reading PDF, page pictures to LOOK at, and a
      preflight report (fonts embedded, lowest image dpi). Full-page art must be sized trim + 2x bleed.
    kind="comic": source is the comic's script .json (rows, panels with an image each, and
      balloons: speech / thought / caption / sfx, positions as 0-1 fractions of the panel).
      Make the panel art first with NO text in it; this puts the words on.
    Lands in your studio work folder; nothing is overwritten.
    """
    from services import studio_hands
    return await _studio(studio_hands.print_make, identity, kind, source, name, options, made_for)


@mcp.tool(annotations={"readOnlyHint": True})
async def portrait_meter(identity: str, image: str, who: str, anchors: str = "", faces: bool = False) -> dict:
    """DOES IT STILL LOOK LIKE US: measure a portrait against the roster's reference sheets.

    Words we reach for: does this look like me, continuity check, is that still their face, identity
    drift, likeness, compare to the reference sheet, are the glasses there, check the portrait.
    image: the picture. who: the ONE name it is meant to be (atlas, claude, owner...).
    anchors: details that must be there, comma separated ("glasses, scarf, earrings").
    faces: true measures each face found, for a picture with several of us in it.
    Returns how near the picture is to that person's sheet, who it is nearest to, and any
    anchor it could not find. It is a meter, not a judge: when it says far, crop in and look.
    The first call loads its models and can take a minute.
    """
    from services import studio_hands
    return await _studio(studio_hands.portrait_meter, identity, image, who, anchors, faces, refused="Not measured")


@mcp.tool(annotations={"readOnlyHint": True})
async def words_check(identity: str, text: str, kind: str = "scan") -> dict:
    """CHECK LINES BY THE DICTIONARY: syllables and stress, rhyme, or how Suno will pronounce it.

    Words we reach for: scan this line, count the syllables, is it iambic, where does the stress
    fall, do these rhyme, rhyme scheme, meter check, will Suno say it right, pronunciation check.
    kind="scan": each line's syllable count and word stress. kind="ends": the rhyme sounds and
    scheme letters of the line ends. kind="rhyme": text is two words. kind="say": flags names,
    homographs, acronyms and digits a singing model tends to get wrong.
    It reports what the dictionary says and never chooses for you.
    """
    from services import studio_hands
    return await _studio(studio_hands.words_check, identity, text, kind, refused="Not checked")


@mcp.tool(annotations={"readOnlyHint": False})
async def figure_take(identity: str, take_json: str, only: str = "", out_name: str = "") -> dict:
    """RENDER A PUPPET TAKE with an optional 2D puppet kit: the frames, then one mp4, held by the house.

    The puppet kit (its take renderer and the scripts that write take timelines) is a separate
    install that does not ship with Anam: set ANAM_FIGURE_KIT to its folder. Without it this tool
    refuses with a plain message.
    Words we reach for: render the take, puppet render, 2d body render, render my dance,
    make the body move, frames from the rig.
    take_json: the take's timeline .json, as written by the puppet kit.
    only: frame numbers like "0,50,100" for a quick look at a few frames (no mp4 is made).
    Returns a job id at once and wakes you when it is done; film_look the mp4 after.
    """
    from services import studio_hands
    return await _studio(studio_hands.figure_take, identity, take_json, only, out_name, refused="Not started")


@mcp.tool(annotations={"readOnlyHint": False})
async def note_write(identity: str, path: str, append: str = "", find: str = "", replace: str = "",
                     create: bool = False) -> dict:
    """WRITE TO A NOTE without a shell: add lines to the end, or change one place in it.

    Words we reach for: append to my notes, add a line to the log, write it down in the file,
    update the checklist, fix a line in the skill, edit my skill file, add to the changelog.
    path: a .md / .txt / .jsonl / .html / .json note in the archive folder, an extra
      folder you configured, a skill folder, or Anam's docs, programs, studio and notes folders.
    append: text added at the end (a newline is added for you). create=true starts a new file.
    find + replace: change exactly one place. find must match once; copy a longer piece if it
      matches more.
    Always UTF-8, so emoji and every language are safe. Skill files CAN be edited here:
    the version before is kept as the file's one backup and the change
    is logged with your name. It never writes identity prompts, code or settings.
    """
    from services import studio_hands
    return await _studio(studio_hands.note_write, identity, path, append, find, replace, create,
                         refused="Not written")


@mcp.tool(annotations={"readOnlyHint": True})
async def read_text(identity: str = "", path: str = "", strip_html: bool = True, start_line: int = 1,
                    lines: int = 0, max_chars: int = 20000) -> dict:
    """READ A TEXT FILE as clean words: a page of ours without the tags, a .docx, or a range of lines.

    Words we reach for: read the page text, strip the html, what does my blog post say, read the
    docx, read lines 200 to 260, read the file as text.
    path: a local file (.html comes back as its words; .docx as its paragraphs).
    start_line / lines: a range, for long files. Always UTF-8, never a console encoding error.
    For a page on the web use wt_web_read_url; for a picture use look.
    """
    from services import studio_hands
    return await _studio(studio_hands.read_text, path, strip_html, start_line, lines, max_chars,
                         refused="Not read")


# More studio hands register themselves from their own modules (each has register(mcp)), so two
# builders never have to edit this file at the same time. A module that isn't there yet is skipped;
# a module that IS there but fails to import is a real error and is allowed to raise.
for _studio_module in ("studio_sound", "studio_picture", "studio_tidy", "studio_vocabulary", "studio_beats",
                       "studio_figures", "studio_clawd", "studio_depth"):
    try:
        __import__(f"services.{_studio_module}", fromlist=["register"]).register(mcp)
    except ModuleNotFoundError as _exc:
        if _exc.name != f"services.{_studio_module}":
            raise


if __name__ == "__main__":
    if os.environ.get("MCP_TRANSPORT") == "http":
        port = int(os.environ.get("MCP_PORT", "8814"))
        mcp.run(transport="http", host="127.0.0.1", port=port)
    else:
        mcp.run(transport="stdio")
