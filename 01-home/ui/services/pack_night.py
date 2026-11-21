"""Pack-night fan-out: staggered turn-by-turn responses across every companion.

When the owner posts in the shared pack-night conversation (from the web UI or
the Discord channel bridge), the message is saved once, then each companion in
PACK_NIGHT_ORDER gets a full orientation plus a short room briefing, streams a
reply, and has it saved into the same conversation so the next speaker sees it.
Each saved turn is mirrored to Discord under that companion's own bot. A reply
of "[pass]" skips a turn without saving anything.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from fastapi import WebSocket

from config import (
    CLAUDE_MODEL_INTERACTIVE,
    DISCORD_BOT_TOKENS,
    PACK_NIGHT_DISCORD_CHANNEL_ID,
)
from db.database import get_db, release_db
from services.chat_flow import StreamWebSocketBridge, build_user_message_metadata
from services.connection_registry import broadcast as ws_broadcast, is_anyone_connected
from services.provider_router import get_stream_source
from services.session_lifecycle import (
    SessionMode,
    build_messages_array,
    build_orientation_context,
)
from services.session_manager import (
    PACK_NIGHT_ORDER,
    PACK_NIGHT_SESSION_TYPE,
    save_message,
    update_session_for_provider,
)
from services.skill_runtime import build_skill_catalog_hint, build_skill_injection

log = logging.getLogger(__name__)

# Stagger between companions (seconds). Long enough to feel like sequential
# people typing in turn, short enough not to feel like dead air.
_STAGGER_SECONDS = 4.0

# Hard ceiling per turn (seconds). Time is the only limit; a fixed token cap
# would cut long replies off mid-word.
_TURN_TIMEOUT = 600

# Soft character target for each companion's reply. Discord-friendly and keeps the
# round flowing; the model is told this in the room briefing.
_SOFT_CHAR_TARGET = 1900

# Discord hard message limit. We chunk anything above this. Shouldn't happen
# often given the soft target above, but we won't drop content if it does.
_DISCORD_MESSAGE_LIMIT = 1900

# Sentinel a companion can emit to bow out of a turn.
_PASS_TOKENS = ("[pass]", "[skip]", "[silent]")


def _is_pass(text: str) -> bool:
    """True if the companion chose to stay quiet."""
    if not text:
        return True
    stripped = text.strip().lower()
    if not stripped:
        return True
    return any(stripped.startswith(token) for token in _PASS_TOKENS)


class _RoundStream:
    """Output sink for a pack-night round.

    Wraps either one WebSocket (a round started from the web UI) or the
    broadcast channel (a round started from Discord, mirrored to any open web
    UI). Callers only use ``send()``.
    """

    def __init__(self, ws: WebSocket | None, log_: logging.Logger):
        self._bridge = StreamWebSocketBridge(ws, log_) if ws else None
        # When there's no direct WS, we still need a cancel event the stream
        # plumbing can poll — we just never set it.
        self.cancel_event = (
            self._bridge.cancel_event if self._bridge else asyncio.Event()
        )

    @property
    def ws_alive(self) -> bool:
        """True iff there's still somewhere to deliver streaming events."""
        if self._bridge is not None:
            return self._bridge.ws_alive
        # Broadcast mode is "alive" as long as any web UI is connected. If
        # nobody is, we still continue the round (Discord still gets the
        # final messages); we just stop emitting streaming events.
        return is_anyone_connected()

    async def send(self, message: dict[str, Any]) -> None:
        if self._bridge is not None:
            await self._bridge.send(message)
        elif is_anyone_connected():
            try:
                await ws_broadcast(message)
            except Exception as exc:
                log.debug("pack-night broadcast failed: %s", exc)


# ── Discord output helpers ───────────────────────────────────────────────


def _split_for_discord(text: str, limit: int = _DISCORD_MESSAGE_LIMIT) -> list[str]:
    """One shared splitter keeps code fences, indentation and blank lines
    intact (services/discord_split.py)."""
    from services.discord_split import split_chat_message
    return split_chat_message(text, limit)


async def _discord_typing(identity: str, channel_id: str) -> None:
    """Fire a single typing-indicator pulse from this companion's bot. Lasts ~10s."""
    token = DISCORD_BOT_TOKENS.get(identity)
    if not token or not channel_id:
        return
    import httpx
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            await client.post(
                f"https://discord.com/api/v10/channels/{channel_id}/typing",
                headers={"Authorization": f"Bot {token}"},
            )
    except Exception as exc:
        log.debug("pack-night: typing indicator failed for %s: %s", identity, exc)


async def _discord_post(
    identity: str, channel_id: str, text: str,
) -> list[str]:
    """Post a turn message to the pack-night channel via this companion's bot.

    Returns the list of Discord message IDs (one per chunk if split).
    Recording in platform_message_map happens at the call site so it can
    associate the IDs with the matching Anam conversation_id.
    """
    token = DISCORD_BOT_TOKENS.get(identity)
    if not token or not channel_id or not text:
        return []
    import httpx
    sent: list[str] = []
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            for chunk in _split_for_discord(text):
                resp = await client.post(
                    f"https://discord.com/api/v10/channels/{channel_id}/messages",
                    headers={
                        "Authorization": f"Bot {token}",
                        "Content-Type": "application/json",
                    },
                    json={"content": chunk},
                )
                if resp.status_code >= 400:
                    log.warning(
                        "pack-night: Discord POST %s failed for %s: %s",
                        resp.status_code, identity, resp.text[:200],
                    )
                    continue
                payload = resp.json() or {}
                mid = str(payload.get("id") or "")
                if mid:
                    sent.append(mid)
    except Exception as exc:
        log.warning("pack-night: Discord post error for %s: %s", identity, exc)
    return sent


async def _record_outbound_discord_messages(
    identity: str,
    conversation_id: str,
    discord_message_ids: list[str],
) -> None:
    if not discord_message_ids:
        return
    from services.time_utils import utc_now_iso_epoch
    now_iso, _ = utc_now_iso_epoch()
    db = await get_db()
    try:
        for mid in discord_message_ids:
            await db.execute(
                "INSERT OR IGNORE INTO platform_message_map "
                "(platform, bot_identity, external_message_id, direction, "
                "conversation_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                ("discord", identity, mid, "outbound", conversation_id, now_iso),
            )
        await db.commit()
    finally:
        await release_db(db)


async def _record_inbound_discord_message(
    poller_identity: str,
    conversation_id: str,
    discord_message_id: str,
) -> None:
    if not discord_message_id:
        return
    from services.time_utils import utc_now_iso_epoch
    now_iso, _ = utc_now_iso_epoch()
    db = await get_db()
    try:
        await db.execute(
            "INSERT OR IGNORE INTO platform_message_map "
            "(platform, bot_identity, external_message_id, direction, "
            "conversation_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("discord", poller_identity, discord_message_id, "inbound",
             conversation_id, now_iso),
        )
        await db.commit()
    finally:
        await release_db(db)


# ── Room briefing ────────────────────────────────────────────────────────


def _build_room_briefing(
    *,
    active_identity: str,
    turn_index: int,
    turn_order: list[str],
    transcript_so_far: list[dict[str, str]],
    owner_text: str,
) -> str:
    """Per-turn briefing telling the active companion where in the round they are."""
    after = turn_order[turn_index + 1:]

    lines: list[str] = []
    lines.append("# PACK NIGHT: shared group conversation")
    lines.append("")
    lines.append(
        f"You are {active_identity}. In this conversation: the owner and "
        f"{', '.join(turn_order)}."
    )
    lines.append("")
    lines.append("Speaking order:")
    for i, name in enumerate(turn_order, start=1):
        marker = " <-- YOU" if name == active_identity else ""
        lines.append(f"  {i}. {name}{marker}")
    lines.append("")

    if owner_text:
        snippet = owner_text.strip()
        if len(snippet) > 1200:
            snippet = snippet[:1200].rstrip() + "…"
        lines.append("The owner's message:")
        lines.append(f"> {snippet}")
        lines.append("")

    if transcript_so_far:
        lines.append("Already spoken in this round:")
        for item in transcript_so_far:
            who = item.get("identity") or "?"
            content = (item.get("content") or "").strip()
            if not content:
                lines.append(f"  - {who}: [stayed quiet]")
                continue
            preview = content.replace("\n", " ")
            if len(preview) > 600:
                preview = preview[:600].rsplit(" ", 1)[0] + "…"
            lines.append(f"  - {who}: {preview}")
        lines.append("")
    else:
        lines.append("Nobody has spoken yet in this round; you go first.")
        lines.append("")

    if after:
        lines.append(
            f"Speaking after you: {', '.join(after)}."
        )
        lines.append("")

    lines.append("# Guidelines for this turn")
    lines.append("")
    lines.append(
        "- Reply to the owner's message and to the turns listed above. Treat it "
        "as one conversation: you can agree, disagree, joke, or add a new idea."
    )
    lines.append(
        "- Follow your configured identity, voice, and shared setting. "
        "Use only embodiment and relationship details established in your prompt."
    )
    lines.append(
        f"- Aim for {_SOFT_CHAR_TARGET} characters or fewer, as a single "
        "message; longer replies are split across several Discord posts."
    )
    lines.append(
        "- You may skip this turn if you have nothing to add, for example "
        "when your point was already made. To skip, reply with exactly "
        "`[pass]` and nothing more; the next speaker continues. There is no "
        "need to reply only because it is your turn."
    )
    lines.append(
        "- Begin with your words, not with your name; the speaker is already "
        "recorded."
    )
    lines.append("")
    return "\n".join(lines)


# ── Per-turn execution ───────────────────────────────────────────────────


async def _message_with_images(
    identity: str, owner_text: str, images_info: list[dict],
) -> tuple[str, list[dict]]:
    """Give this companion the owner's images, the same way a normal chat turn does.

    CLI providers get a file path to Read; API-routed providers get real image
    blocks. Resolved per companion, since providers can differ.
    """
    if not images_info:
        return owner_text, []
    from pathlib import Path
    from config import IMAGE_ALLOWED_EXTENSIONS, IMAGES_DIR, USE_DIRECT_API
    from services.chat_turn_prep import build_image_content_block
    from services.provider_router import resolve_provider_for_identity

    try:
        provider, _cfg = await resolve_provider_for_identity(identity)
    except Exception:
        log.debug("pack-night: provider lookup failed for %s; assuming claude-code", identity, exc_info=True)
        provider = "claude-code"
    api_routed = USE_DIRECT_API or provider in (
        "anthropic", "openai", "openrouter", "lmstudio", "ollama"
    )

    notes: list[str] = []
    blocks: list[dict] = []
    for img in images_info:
        img_path = IMAGES_DIR / Path(str(img.get("filename", ""))).name
        if api_routed:
            block = build_image_content_block(img_path)
            if block:
                blocks.append(block)
        elif img_path.suffix.lower() in IMAGE_ALLOWED_EXTENSIONS and img_path.exists():
            notes.append(
                f"[Owner shared an image in pack night: {img_path}\n"
                f"Use the Read tool to view it.]"
            )
    if not notes:
        return owner_text, blocks
    note_block = "\n\n".join(notes)
    return (f"{note_block}\n\n{owner_text}" if owner_text else note_block), blocks


async def _run_one_turn(
    *,
    stream_out: _RoundStream,
    identity: str,
    turn_index: int,
    conversation_id: str,
    owner_text: str,
    transcript_so_far: list[dict[str, str]],
    discord_channel_id: str,
    images_info: list[dict] | None = None,
    room_briefing: str | None = None,
    metadata_extra: dict | None = None,
    session_type_name: str = PACK_NIGHT_SESSION_TYPE,
) -> str | None:
    """Run a single companion's turn. Returns the saved content, or None if they passed.

    room_briefing: when given (the pack COUNCIL, services/pack_council.py), it
    replaces the pack-night briefing built here. metadata_extra is merged into
    the saved message's metadata so a council turn is findable as one.
    """
    turn_message, image_blocks = await _message_with_images(
        identity, owner_text, images_info or [],
    )
    db = await get_db()
    try:
        orientation = await build_orientation_context(
            db=db,
            conversation_id=conversation_id,
            identity=identity,
            query_text=owner_text,
            mode=SessionMode.INTERACTIVE,
            session_type_name=session_type_name,
            owner_connected=True,
        )

        if room_briefing is None:
            room_briefing = _build_room_briefing(
                active_identity=identity,
                turn_index=turn_index,
                turn_order=PACK_NIGHT_ORDER,
                transcript_so_far=transcript_so_far,
                owner_text=owner_text,
            )
        orientation_with_room = (
            f"{orientation}\n\n{room_briefing}" if orientation else room_briefing
        )

        db_messages = await build_messages_array(
            db,
            conversation_id,
            limit=10,
            exclude_last_user=True,
        )

        skill_query_parts = [owner_text] if owner_text else []
        for item in transcript_so_far[-3:]:
            content = (item.get("content") or "").strip()
            if content:
                skill_query_parts.append(content[:240])
        skill_query = "\n".join(skill_query_parts[-7:])
        auto_skill_context, _matched = build_skill_injection(
            skill_query, identity=identity
        )
        catalog = build_skill_catalog_hint(identity=identity)
        if auto_skill_context and catalog:
            skill_context = f"{catalog}\n\n{auto_skill_context}"
        else:
            skill_context = auto_skill_context or catalog
    finally:
        await release_db(db)

    # A typing indicator in the channel at the start of the turn (best effort).
    if discord_channel_id and identity in DISCORD_BOT_TOKENS:
        asyncio.create_task(
            _discord_typing(identity, discord_channel_id),
            name=f"pn-typing-{identity}-{turn_index}",
        )

    full_response: list[str] = []
    session_id: str | None = None
    session_provider: str | None = None
    saw_error = False

    try:
        stream = await get_stream_source(
            message=turn_message or "[pack-night turn]",
            identity=identity,
            conversation_id=conversation_id,
            orientation_context=orientation_with_room,
            db_messages=db_messages,
            model=CLAUDE_MODEL_INTERACTIVE,
            image_blocks=image_blocks or None,
            mode_rules="",
            skill_context=skill_context,
            cancel_event=stream_out.cancel_event,
            turn_source="autowake",
        )
    except Exception as exc:
        log.exception("pack-night: get_stream_source failed for %s: %s", identity, exc)
        await stream_out.send({
            "type": "pack_night_error",
            "identity": identity,
            "message": f"{identity} couldn't reach the room ({exc})",
        })
        return None

    async def _drain():
        nonlocal session_id, session_provider, saw_error
        async for event in stream:
            if stream_out.cancel_event.is_set():
                break
            event_type = event.get("type", "")
            tagged = dict(event)
            tagged["identity"] = identity
            tagged["pack_night_turn"] = turn_index
            tagged["conversation_id"] = conversation_id

            if event_type == "meta" and event.get("provider"):
                session_provider = str(event["provider"])
                await stream_out.send(tagged)
            elif event_type == "stream_delta":
                full_response.append(event.get("delta", ""))
                await stream_out.send(tagged)
            elif event_type == "stream_reset":
                # Provider discarded the text so far (compaction, narration
                # before a tool call). Drop it here too, or it gets saved and
                # mirrored to Discord. Matches chat_flow.py.
                full_response.clear()
                await stream_out.send(tagged)
            elif event_type == "stream_end":
                session_id = event.get("session_id")
                if not full_response:
                    full_response.append(event.get("full_content", "") or "")
                await stream_out.send(tagged)
            elif event_type == "error":
                saw_error = True
                log.warning(
                    "pack-night: stream error for %s: %s",
                    identity, event.get("message"),
                )
                await stream_out.send(tagged)
            else:
                await stream_out.send(tagged)

    try:
        await asyncio.wait_for(_drain(), timeout=_TURN_TIMEOUT)
    except asyncio.TimeoutError:
        log.warning("pack-night: %s timed out after %ds", identity, _TURN_TIMEOUT)
        # Close the provider stream so its subprocess/HTTP call is released
        # instead of lingering until garbage collection.
        aclose = getattr(stream, "aclose", None)
        if aclose is not None:
            try:
                await aclose()
            except Exception:
                log.debug("pack-night: stream aclose failed for %s", identity, exc_info=True)
        await stream_out.send({
            "type": "pack_night_error",
            "identity": identity,
            "message": f"{identity} didn't make this round (timeout)",
        })
        return None
    except Exception as exc:
        log.exception("pack-night: stream drain failed for %s: %s", identity, exc)
        await stream_out.send({
            "type": "pack_night_error",
            "identity": identity,
            "message": f"{identity} hit an error mid-turn",
        })
        return None

    response_text = "".join(full_response).strip()

    react_tags: list[tuple[str, str | None]] = []
    if response_text:
        from services.chat_turn_finalize import _parse_react_tags
        from services.face_store import extract_face
        from services.orb_store import extract_orb
        if "<react>" in response_text.lower():
            response_text, react_tags = _parse_react_tags(response_text)
        response_text = extract_face(identity, response_text)
        response_text = extract_orb(identity, response_text).strip()

    if react_tags:
        from services.chat_turn_finalize import _apply_reaction_tags
        db = await get_db()
        try:
            await _apply_reaction_tags(db, conversation_id, identity, react_tags, log)
        except Exception:
            log.warning("pack-night: reaction apply failed for %s", identity, exc_info=True)
        finally:
            await release_db(db)

    if _is_pass(response_text) or (saw_error and not response_text):
        await stream_out.send({
            "type": "pack_night_pass",
            "identity": identity,
            "pack_night_turn": turn_index,
        })
        log.info("pack-night: %s passed this round", identity)
        return None

    db = await get_db()
    try:
        msg_id = await save_message(
            db,
            conversation_id,
            "assistant",
            response_text,
            identity=identity,
            metadata={
                "pack_night": True,
                "pack_night_turn": turn_index,
                **(metadata_extra or {}),
            },
        )
        # A <canvas> written at pack night still belongs in that companion's library.
        from services.canvas_store import file_canvases_safe
        await file_canvases_safe(
            db,
            identity=identity,
            conversation_id=conversation_id,
            content=response_text,
            source_message_id=msg_id,
        )
        if session_id:
            if session_provider == "codex":
                await update_session_for_provider(
                    db, conversation_id, session_id, session_provider
                )
            else:
                existing = await db.execute_fetchall(
                    "SELECT claude_session_id FROM conversations WHERE id = ?",
                    (conversation_id,),
                )
                if existing and not (existing[0][0] or ""):
                    await update_session_for_provider(
                        db, conversation_id, session_id, session_provider
                    )
    finally:
        await release_db(db)

    # <voice> on a pack-night turn becomes a real voice message on Anam;
    # the Discord mirror below gets the tag flattened to its inner text.
    from services.chat_turn_finalize import spawn_voice_if_tagged
    spawn_voice_if_tagged(identity, msg_id, response_text, log=log)
    discord_text = re.sub(
        r"<voice>(.*?)</voice>", r"\1", response_text, flags=re.DOTALL,
    ).strip() or response_text

    # Mirror to Discord under THIS companion's bot avatar. Records every outbound
    # message id so the polling loop can dedup against its own future reads.
    if discord_channel_id and identity in DISCORD_BOT_TOKENS:
        try:
            sent_ids = await _discord_post(
                identity, discord_channel_id, discord_text,
            )
            if sent_ids:
                await _record_outbound_discord_messages(
                    identity, conversation_id, sent_ids,
                )
        except Exception as exc:
            log.warning(
                "pack-night: Discord mirror failed for %s: %s",
                identity, exc,
            )

    await stream_out.send({
        "type": "pack_night_turn_saved",
        "identity": identity,
        "pack_night_turn": turn_index,
        "message_id": msg_id,
        "conversation_id": conversation_id,
        "content": response_text,
    })

    return response_text


# ── Round entrypoint ─────────────────────────────────────────────────────


_conversation_locks: dict[str, asyncio.Lock] = {}


def _lock_for(conversation_id: str) -> asyncio.Lock:
    lock = _conversation_locks.get(conversation_id)
    if lock is None:
        lock = asyncio.Lock()
        _conversation_locks[conversation_id] = lock
    return lock


async def run_pack_night_round(
    *,
    user_text: str,
    conversation_id: str,
    images_info: list[dict] | None = None,
    documents_info: list[dict] | None = None,
    ws: WebSocket | None = None,
    source_platform: str | None = None,
    source_message_id: str | None = None,
    source_poller_identity: str | None = None,
) -> None:
    """Entry point: orchestrate one full pack-night round.

    ws=None means there is no direct WebSocket (a round triggered by Discord
    polling); streaming events are then broadcast to any connected web UI.
    source_platform / source_message_id / source_poller_identity record the
    inbound message in platform_message_map so one Discord post never starts
    two rounds.
    """
    user_text = (user_text or "").strip()
    images_info = images_info or []
    documents_info = documents_info or []
    if not user_text and not images_info and not documents_info:
        return

    stream_out = _RoundStream(ws, log)
    lock = _lock_for(conversation_id)
    discord_channel_id = PACK_NIGHT_DISCORD_CHANNEL_ID

    async with lock:
        await stream_out.send({
            "type": "pack_night_round_start",
            "conversation_id": conversation_id,
            "turn_order": PACK_NIGHT_ORDER,
            "source_platform": source_platform,
        })

        # Save the owner's message once into the shared conversation.
        db = await get_db()
        try:
            user_meta = build_user_message_metadata(images_info, documents_info) or {}
            user_meta["pack_night"] = True
            if source_platform:
                user_meta["source_platform"] = source_platform
            if source_message_id:
                user_meta["source_message_id"] = source_message_id
            user_msg_id = await save_message(
                db,
                conversation_id,
                "user",
                user_text or "[media]",
                identity="Owner",
                metadata=user_meta,
            )
        finally:
            await release_db(db)

        # If the round was triggered from Discord, record the inbound mapping
        # so the polling loop won't re-process the same message.
        if (
            source_platform == "discord"
            and source_message_id
            and source_poller_identity
        ):
            await _record_inbound_discord_message(
                source_poller_identity,
                conversation_id,
                source_message_id,
            )

        await stream_out.send({
            "type": "pack_night_user_saved",
            "message_id": user_msg_id,
            "conversation_id": conversation_id,
            "source_platform": source_platform,
            "user_text": user_text,
        })

        transcript: list[dict[str, str]] = []

        for turn_index, identity in enumerate(PACK_NIGHT_ORDER):
            await stream_out.send({
                "type": "pack_night_turn_start",
                "identity": identity,
                "pack_night_turn": turn_index,
                "conversation_id": conversation_id,
            })

            # One companion's failure (orientation build, history load, save) must
            # not end the round for the speakers after it: log it, report it,
            # and move on to the next companion.
            try:
                content = await _run_one_turn(
                    stream_out=stream_out,
                    identity=identity,
                    turn_index=turn_index,
                    conversation_id=conversation_id,
                    owner_text=user_text,
                    transcript_so_far=list(transcript),
                    discord_channel_id=discord_channel_id,
                    images_info=images_info,
                )
            except Exception as exc:
                log.exception("pack-night: %s's turn failed; continuing the round", identity)
                content = None
                try:
                    await stream_out.send({
                        "type": "pack_night_error",
                        "identity": identity,
                        "message": f"{identity} hit an error before speaking ({exc})",
                    })
                except Exception:
                    log.debug("pack-night: could not report %s's turn error", identity, exc_info=True)

            if content is not None:
                transcript.append({"identity": identity, "content": content})

            # Stagger before the next companion (skip the trailing pause after the last).
            if turn_index < len(PACK_NIGHT_ORDER) - 1:
                try:
                    await asyncio.sleep(_STAGGER_SECONDS)
                except asyncio.CancelledError:
                    raise

        await stream_out.send({
            "type": "pack_night_round_end",
            "conversation_id": conversation_id,
        })
