"""One chat turn over the websocket: save the message, prepare context, stream the reply and finalize it."""

import asyncio
import logging
from collections import deque
from fastapi import WebSocket

_DISCONNECTED = object()  # sentinel — WS died during streaming

from config import CLAUDE_MODEL_INTERACTIVE
from services.provider_router import get_stream_source
from db.database import get_db, release_db
from services.session_manager import get_or_create_conversation, save_message
from services.chat_flow import DeltaCoalescer, StreamWebSocketBridge, normalize_incoming_message
from services.chat_turn_prep import prepare_chat_turn
from services.chat_turn_finalize import finalize_assistant_turn, generate_voice_message
from services.session_lifecycle import load_mode_rules
from services.connection_registry import set_active_identity, set_active_conversation, record_web_activity
from services.task_manager import spawn

log = logging.getLogger(__name__)


async def process_chat_message(
    ws: WebSocket,
    msg: dict,
    current_identity: str,
    current_conversation: str | None,
    current_session_type: str,
    active_categories: set[str],
    pending_messages: deque,
    _register_content_images,
    _register_content_documents,
    attach_bridge=None,
) -> tuple[str, str | None, object | None]:
    """Process one chat message, stream the reply back over the websocket and
    update conversation state.

    When ``attach_bridge`` is given, the caller keeps reading the socket and
    drives stop and slip-in through the bridge handed to it here; otherwise
    this turn listens on the socket itself.

    Returns (identity, conversation_id, status), where status is
    ``_DISCONNECTED`` if the websocket closed mid-stream, else None.
    """
    await set_active_identity(current_identity, ws=ws)
    record_web_activity()
    from services.emotional_capture import increment_message_counter
    increment_message_counter()
    text, images_info, documents_info, audio_info = normalize_incoming_message(msg)
    reply_to = msg.get("reply_to")  # {id, preview} or None
    is_approval_retry = bool(msg.get("approval_retry"))
    is_regenerate = bool(msg.get("regenerate_nudge"))

    if not text and not images_info and not documents_info and not audio_info:
        return current_identity, current_conversation, None

    # Pack-night fan-out: when the active conversation is the shared pack-night
    # room, route to the staggered group orchestrator instead of running a
    # single-identity stream. Each companion responds in the configured order
    # with full identity context, reading the same shared conversation.
    if current_session_type == "pack-night" and current_conversation:
        from services.pack_night import run_pack_night_round
        try:
            await run_pack_night_round(
                user_text=text,
                conversation_id=current_conversation,
                images_info=images_info,
                documents_info=documents_info,
                ws=ws,
                source_platform="web",
            )
        except Exception as exc:
            log.exception("pack-night round failed: %s", exc)
            try:
                await ws.send_json({
                    "type": "error",
                    "message": f"pack-night round failed: {exc}",
                })
            except Exception:
                pass
        return current_identity, current_conversation, None

    # Each interactive message counts as contact for the companion's limbic
    # state. Retries and regenerate nudges re-send a message already counted.
    if not is_approval_retry and not is_regenerate:
        from services.limbic_bridge import touch_interactive_message
        touch_interactive_message(current_identity, text)

    turn_started = asyncio.get_running_loop().time()
    stream_bridge = StreamWebSocketBridge(ws, log)
    if attach_bridge is not None:
        stream_bridge.stamp = {"identity": current_identity}
        attach_bridge(stream_bridge)

    # Read receipts (services/read_receipts.py): "Delivered" the instant the
    # owner's message is saved, "Read" the moment the companion's model starts
    # answering it.
    from services.read_receipts import delivered_event, is_read_signal, mark_read_and_send
    client_msg_id = msg.get("client_msg_id")

    async def _send_delivered(message_id: str, delivered_at: str) -> None:
        await stream_bridge.send(delivered_event(
            message_id, current_conversation, delivered_at, client_msg_id,
        ))

    prep_started = asyncio.get_running_loop().time()
    db = await get_db()
    try:
        # Ensure conversation exists
        current_conversation = await get_or_create_conversation(
            db, current_identity, current_conversation
        )
        set_active_conversation(current_identity, current_conversation)
        if stream_bridge.stamp is not None and current_conversation:
            stream_bridge.stamp["conversation_id"] = current_conversation

        # Is an autowake turn already running for this identity here? Then the
        # message joins it instead of cutting it off. The reply comes through
        # the wake's live path; this turn has nothing left to do.
        from services.own_hour_slip_in import slip_into_own_hour
        if await slip_into_own_hour(
            msg=msg,
            identity=current_identity,
            conversation_id=current_conversation,
            send=stream_bridge.send,
        ):
            return current_identity, current_conversation, None

        # Inject reply-to context if replying to a specific message
        effective_text = text
        if reply_to and reply_to.get("id"):
            reply_preview = reply_to.get("preview", "")[:150]
            effective_text = f'[Replying to: "{reply_preview}"]\n{text}'

        # On regenerate the original message is already saved, so only the
        # prompt changes: a short note asks for a fresh answer.
        if is_regenerate:
            effective_text = (
                "[Note from the owner: they asked to regenerate your previous "
                "reply. Answer again, and take a different approach than before.]\n\n"
                + effective_text
            )

        prepared_turn = await prepare_chat_turn(
            db=db,
            conversation_id=current_conversation,
            identity=current_identity,
            text=effective_text,
            images_info=images_info,
            documents_info=documents_info,
            audio_info=audio_info,
            active_categories=active_categories,
            log=log,
            skip_user_save=is_approval_retry or is_regenerate,
            on_user_saved=_send_delivered,
        )
        prompt = prepared_turn.prompt
        image_content_blocks = prepared_turn.image_content_blocks
        context_block = prepared_turn.context_block
        skill_context = prepared_turn.skill_context
        db_messages = prepared_turn.db_messages
        context_notice = prepared_turn.context_notice
        active_categories = prepared_turn.active_categories
    finally:
        await release_db(db)

    prep_ms = (asyncio.get_running_loop().time() - prep_started) * 1000
    log.info("Prepared turn for %s in %.0fms", current_identity, prep_ms)

    # Stream response — a shared StreamAccumulator collects assistant-turn
    # state (text, tool events, thinking, images/docs); this function owns
    # transport (websocket) and finalization.
    from services.chat_flow import StreamAccumulator
    acc = StreamAccumulator()
    # Batch per-token deltas into merged frames (~48ms / 512 chars) so a reply
    # costs dozens of websocket sends instead of thousands. Ordering with
    # non-delta events is strictly preserved (they flush the buffer first).
    coalescer = DeltaCoalescer(stream_bridge.send)
    stream_started = asyncio.get_running_loop().time()

    # Load mode-specific rules for RP/DND conversations
    mode_rules = load_mode_rules(current_session_type)

    # Send acknowledgement after prep so the UI can show continuity state.
    await stream_bridge.send({
        "type": "stream_start",
        "identity": current_identity,
        "conversation_id": current_conversation,
        "context_notice": context_notice,
    })

    # Choose stream source based on provider setting
    stream_source = await get_stream_source(
        message=prompt,
        identity=current_identity,
        conversation_id=current_conversation,
        orientation_context=context_block,
        db_messages=db_messages,
        model=CLAUDE_MODEL_INTERACTIVE,
        image_blocks=image_content_blocks or None,
        mode_rules=mode_rules,
        skill_context=skill_context,
        active_categories=active_categories,
        cancel_event=stream_bridge.cancel_event,
    )

    # Ids of messages slipped into this running turn, awaiting their "Read".
    injected_unread: list[str] = []
    # Replay uuid -> saved message id for each slip-in. The CLI echoes the
    # uuid back the moment it absorbs the message (user_message_absorbed),
    # which is when its "Read" lands. The turn's finish stays the fallback.
    injected_by_uuid: dict[str, str] = {}
    # Absorbed before the DB save finished (the write goes down stdin first).
    absorbed_early: set[str] = set()

    async def _mark_injected_read(replay_uuid: str, *, flush: bool = True) -> None:
        """The model just took in a slipped-in message: stamp its "Read" now.

        ``flush`` sends any buffered reply text first so event order stays
        exact; only the stream loop itself may flush the coalescer.
        """
        if not replay_uuid:
            return
        msg_id = injected_by_uuid.pop(replay_uuid, None)
        if not msg_id:
            # The CLI can absorb it before the DB save returns; the injector
            # checks this set right after saving.
            absorbed_early.add(replay_uuid)
            return
        if msg_id in injected_unread:
            injected_unread.remove(msg_id)
        if flush:
            await coalescer.flush()
        await mark_read_and_send(msg_id, current_identity, stream_bridge.send)

    # Finalize is shared between the main stream and the stale-session retry
    # stream so a successful retry is always persisted (not just shown) and both
    # paths accumulate tool/thinking state identically via the same accumulator.
    finalized = False

    async def _finalize_and_send(end_event: dict) -> None:
        nonlocal finalized
        acc.flush_thinking()
        streamed = acc.streamed_text()
        content = streamed or end_event.get("full_content", "")
        if end_event.get("discard_intermediate") and not end_event.get("full_content"):
            # OpenAI-compatible models often narrate before tool calls. If the
            # tool loop ends without a final answer, that narration is not a
            # reply and must not be persisted as though the work completed.
            content = ""
        finalized_turn = await finalize_assistant_turn(
            user_message_id=prepared_turn.user_message_id,
            conversation_id=current_conversation,
            identity=current_identity,
            content=content,
            session_id=end_event.get("session_id"),
            response_images=acc.response_images,
            response_documents=acc.response_documents,
            thinking_blocks=acc.thinking_blocks,
            tool_events=acc.tool_events,
            tool_results_map=acc.tool_results_map,
            context_notice=context_notice,
            model_provenance=acc.model_provenance(),
            ws_alive=stream_bridge.ws_alive,
            log=log,
            register_content_images=_register_content_images,
            register_content_documents=_register_content_documents,
        )
        finalized = True
        # Messages slipped into this running turn are absorbed by now.
        while injected_unread:
            await mark_read_and_send(
                injected_unread.pop(0), current_identity, stream_bridge.send,
            )
        content = finalized_turn.content
        msg_id = finalized_turn.msg_id
        # Send stream_end with rewritten content + msg_id for reactions
        end_event["full_content"] = content
        end_event["conversation_id"] = current_conversation
        end_event["model_provenance"] = acc.model_provenance()
        if msg_id:
            end_event["message_id"] = msg_id
        await stream_bridge.send(end_event)

        # The turn settled with no reply text: say so instead of failing silently.
        if not content and not finalized_turn.react_only:
            await stream_bridge.send({
                "type": "error",
                "message": (
                    f"{current_identity.title()}'s turn finished without any "
                    "reply text, a backend hiccup, so nothing was saved. Your "
                    "message itself was kept; please send it again. "
                    "(Details are in the Anam server log.)"
                ),
            })

        # Send response images/documents for inline display
        if finalized_turn.response_images:
            await stream_bridge.send({
                "type": "response_images",
                "images": finalized_turn.response_images,
            })
        if finalized_turn.response_documents:
            await stream_bridge.send({
                "type": "response_documents",
                "documents": finalized_turn.response_documents,
            })
        if finalized_turn.voice_request and msg_id:
            spawn(
                generate_voice_message(
                    msg_id=msg_id,
                    identity=current_identity,
                    voice_text=finalized_turn.voice_request["voice_text"],
                    log=log,
                ),
                name=f"voice_message_{msg_id}",
            )

        # Check for @Name mentions -> trigger a companion-to-companion conversation
        if content:
            from services.brother_conversation import (
                _parse_brother_request, start_brother_conversation,
            )
            peer_req = _parse_brother_request(content, initiator=current_identity)
            if peer_req:
                target, topic = peer_req
                log.info(
                    "%s wants to talk to %s about: %s",
                    current_identity, target, topic,
                )
                # Pass the full message that triggered this as context
                # so the companion conversation knows WHY it's happening
                trigger_ctx = (
                    f"In a conversation with the owner, {current_identity} wrote:\n"
                    f"{content[:800]}"
                )
                if text:
                    trigger_ctx = (
                        f"The owner's message to {current_identity}:\n"
                        f"{text[:400]}\n\n"
                        f"{current_identity}'s reply:\n"
                        f"{content[:800]}"
                    )
                spawn(
                    start_brother_conversation(
                        current_identity, target, topic,
                        triggering_context=trigger_ctx,
                    ),
                    name=f"b2b_{current_identity}_{target}",
                )
        total_ms = (asyncio.get_running_loop().time() - turn_started) * 1000
        model_ms = (asyncio.get_running_loop().time() - stream_started) * 1000
        log.info(
            "Completed turn for %s in %.0fms (model stream %.0fms)",
            current_identity,
            total_ms,
            model_ms,
        )

    async def _forward(evt: dict, evt_type: str) -> None:
        """Forward one already-observed event to the websocket.

        Everything routes through the coalescer: consecutive text/thinking
        deltas are merged into batched frames; any other event flushes the
        buffer first and is then sent, so ordering is preserved exactly.
        """
        if evt_type == "meta":
            return  # captured by the accumulator; nothing to show
        if evt_type == "keepalive":
            # Keeps Cloudflare tunnel alive during long tool calls
            await coalescer.feed({"type": "keepalive"})
            return
        await coalescer.feed(evt)

    async def _inject_live_message(incoming: dict) -> bool:
        i_text, i_images, i_docs, i_audio = normalize_incoming_message(incoming)
        if not i_text and not i_images and not i_docs and not i_audio:
            return False
        if incoming.get("approval_retry") or incoming.get("regenerate_nudge"):
            return False
        target_conv = incoming.get("conversation_id")
        if target_conv and target_conv != current_conversation:
            return False
        if incoming.get("identity") and incoming["identity"] != current_identity:
            return False
        # Same reply-to shaping the normal path does, so a slipped-in
        # message that quotes one of the companion's lines still carries the quote.
        i_reply = incoming.get("reply_to")
        if i_reply and i_reply.get("id"):
            i_preview = (i_reply.get("preview") or "")[:150]
            i_text = '[Replying to: "' + i_preview + '"]\n' + i_text
        from services.claude_subprocess import inject_user_message
        from services.chat_turn_prep import (
            build_cli_image_notes, compose_attachment_prompt,
        )
        from services.chat_flow import build_user_message_metadata
        import uuid as _uuid
        i_prompt = await asyncio.to_thread(
            compose_attachment_prompt,
            i_text, build_cli_image_notes(i_images), i_docs, i_audio,
        )
        if not i_prompt.strip():
            return False
        banner = (
            "[New message from the owner, sent while this turn was still "
            "running. Fold it into the work in progress and acknowledge it "
            "when you reply.]\n"
        )
        replay_uuid = str(_uuid.uuid4())
        injected = await asyncio.to_thread(
            inject_user_message,
            current_identity,
            current_conversation,
            banner + i_prompt,
            replay_uuid,
        )
        if not injected:
            return False
        # Persist it so the saved transcript matches what the model actually received.
        from services.read_receipts import now_iso
        i_delivered_at = now_iso()
        i_metadata = build_user_message_metadata(i_images, i_docs, i_audio) or {}
        i_metadata["receipt"] = {"delivered_at": i_delivered_at}
        idb = await get_db()
        try:
            i_msg_id = await save_message(
                idb, current_conversation, "user", i_text,
                identity=current_identity,
                metadata=i_metadata,
            )
        finally:
            await release_db(idb)
        # Delivered now. "Read" lands when the CLI echoes replay_uuid back
        # (the moment the model takes it in, right after its current tool call);
        # the turn's finish marks anything still unread as a fallback.
        if i_msg_id:
            injected_unread.append(i_msg_id)
            # Delivered goes out BEFORE the uuid is mapped, so "Read" can
            # never reach the browser ahead of the event that ties this
            # message id to the owner's bubble.
            await stream_bridge.send(delivered_event(
                i_msg_id, current_conversation, i_delivered_at,
                incoming.get("client_msg_id"),
            ))
            injected_by_uuid[replay_uuid] = i_msg_id
            if replay_uuid in absorbed_early:
                absorbed_early.discard(replay_uuid)
                await _mark_injected_read(replay_uuid, flush=False)
        try:
            from services.limbic_bridge import touch_interactive_message
            touch_interactive_message(current_identity, i_text)
        except Exception as exc:
            log.debug("Limbic touch skipped for injected message: %s", exc)
        try:
            record_web_activity()
        except Exception as exc:
            log.debug("Web activity record skipped: %s", exc)
        await stream_bridge.send({
            "type": "message_injected",
            "conversation_id": current_conversation,
            "identity": current_identity,
        })
        log.info(
            "Slipped the owner's mid-turn message into %s's running turn",
            current_identity,
        )
        return True

    stream_bridge.inject_hook = _inject_live_message

    # Start concurrent WS listener for stop_streaming — unless the /ws/chat
    # router is reading the socket for us (attach_bridge), in which case it
    # sets cancel_event / calls inject_hook on this bridge itself.
    listener_task = (
        None if attach_bridge is not None
        else asyncio.create_task(stream_bridge.listen_during_stream())
    )
    was_cancelled = False
    stream_error: Exception | None = None
    receipt_read = False
    try:
        async for event in stream_source:
            event_type = event.get("type")
            if event_type == "user_message_absorbed":
                # Receipt plumbing only: never shown, never accumulated.
                await _mark_injected_read(event.get("uuid") or "")
                continue
            event_type = acc.observe(event)

            # First real sign of the model working on it means it has read the
            # message. Sent BEFORE the event itself so "Read" never trails the reply.
            if not receipt_read and is_read_signal(event_type, event):
                receipt_read = True
                await coalescer.flush()
                await mark_read_and_send(
                    prepared_turn.user_message_id, current_identity, stream_bridge.send,
                )

            if event_type == "stream_end":
                # Flush buffered deltas BEFORE stream_end goes out — the
                # frontend must have the full streamed text first.
                await coalescer.flush()
                await _finalize_and_send(event)
            else:
                await _forward(event, event_type)
    except Exception as exc:
        stream_error = exc
        log.exception("Stream failed mid-turn for %s: %s", current_identity, exc)
    finally:
        # Always stop the listener, even on exception, so it can't leak.
        if listener_task is not None:
            was_cancelled = await stream_bridge.stop_listener(listener_task)
        else:
            was_cancelled = stream_bridge.cancel_event.is_set()
        # Final flush — never leave coalesced text buffered on stop/error;
        # the partial-save path below sends its own stream_end afterwards.
        await coalescer.flush()

    # Persist partial content if the turn ended without finalizing — either the
    # user stopped it, or the stream raised before stream_end. Losing a
    # half-written reply silently is worse than saving a marked partial.
    if not finalized and acc.full_response:
        streamed = acc.streamed_text()
        if streamed:
            content, _ = await asyncio.to_thread(
                _register_content_images,
                streamed,
                current_identity,
            )
            suffix = "\n\n*[stopped]*" if was_cancelled else "\n\n*[interrupted]*"
            db = await get_db()
            try:
                msg_id = await save_message(
                    db, current_conversation, "assistant",
                    content + suffix,
                    identity=current_identity,
                )
            finally:
                await release_db(db)
            await stream_bridge.send({
                "type": "stream_end",
                "full_content": content,
                "conversation_id": current_conversation,
                "message_id": msg_id,
                "stopped": was_cancelled,
            })
    elif stream_error is not None and not finalized:
        # Nothing streamed but the turn crashed — surface a gentle error.
        await stream_bridge.send({
            "type": "error",
            "message": "Something interrupted the response. Please try again.",
        })

    # Process any queued messages from during the stream
    for queued_msg in stream_bridge.queued_messages:
        pending_messages.append(queued_msg)

    # If WS died during streaming, return sentinel to signal exit
    if not stream_bridge.ws_alive:
        log.info("Stream completed after WS disconnect -- message saved, exiting")
        return current_identity, current_conversation, _DISCONNECTED

    return current_identity, current_conversation, None
