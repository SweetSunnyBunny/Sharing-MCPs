# ANAM GUIDE: SLIP INTO A COMPANION'S OWN HOUR
# What: lets the owner's web message join a companion's running autowake turn
#   (the companion's own hour, such as Free Time) instead of interrupting it.
#
# Why: when a web message arrives while an autowake turn is running on the
# same warm session, starting a second turn makes the priority gate
# soft-interrupt the autowake turn. The CLI answers the interrupt with
# "[ede_diagnostic] result_type=user ...", and the wake would save that in
# the chat as a "Free Time ran, but no assistant message came through"
# error. Joining the running turn avoids that error and lets the companion
# answer the new message without losing its place.
#
# How: before a web message starts a turn of its own, the chat pipeline
# asks this module whether the companion is in its own hour (an autowake
# turn) right here in this conversation. If so, the message goes down the
# open stdin of that turn, the same as a web slip-in
# (chat_pipeline._inject_live_message). The companion reads it after the
# current step and answers inside the hour. The reply reaches the owner
# through the wake's own live path (autowake_delta, then autowake_message),
# and autowake.py saves it into this same conversation.
#
# If anything can't be taken (no autowake turn, another backend, the turn
# just ended), this returns False and the message runs as an ordinary turn.
# If THAT ends up interrupting the hour, the wake records "gave_way" rather
# than an error (claude_subprocess `preempted`).

from __future__ import annotations

import asyncio
import logging
import uuid as _uuid

log = logging.getLogger(__name__)

OWN_HOUR_BANNER = (
    "[New message from the owner, sent while this scheduled autowake turn was "
    "already running. Reply to it in this turn. Afterwards you may carry on "
    "with what you were doing, include the owner in it, or stop there.]\n"
)


async def slip_into_own_hour(
    *,
    msg: dict,
    identity: str,
    conversation_id: str | None,
    send,
) -> bool:
    """Try to hand the owner's web message to the companion's running autowake turn.

    ``send`` pushes one event to the owner's socket (the turn's stream bridge).
    Returns True when the message went in; the caller then ends its own
    turn without calling a model. Never raises: on any surprise it returns
    False so the ordinary turn runs.
    """
    try:
        return await _slip(msg=msg, identity=identity,
                           conversation_id=conversation_id, send=send)
    except Exception as exc:  # a courtesy road must never cost the reply
        log.warning("Own-hour slip-in skipped for %s (%s)", identity, exc)
        return False


async def _slip(*, msg: dict, identity: str, conversation_id: str | None, send) -> bool:
    from services.claude_subprocess import (
        autonomous_turn_in_flight, inject_into_autonomous_turn,
    )

    if not conversation_id or not autonomous_turn_in_flight(identity, conversation_id):
        return False
    if msg.get("approval_retry") or msg.get("regenerate_nudge"):
        return False

    from services.chat_flow import build_user_message_metadata, normalize_incoming_message
    from services.chat_turn_prep import build_cli_image_notes, compose_attachment_prompt

    text, images, docs, audio = normalize_incoming_message(msg)
    if not text and not images and not docs and not audio:
        return False
    reply = msg.get("reply_to")
    if reply and reply.get("id"):
        text = '[Replying to: "' + (reply.get("preview") or "")[:150] + '"]\n' + text
    prompt = await asyncio.to_thread(
        compose_attachment_prompt, text, build_cli_image_notes(images), docs, audio,
    )
    if not prompt.strip():
        return False

    # The CLI can echo the uuid back (= it was read) before the DB save below
    # returns, so the callback and the save meet in this little state.
    state: dict = {"msg_id": None, "absorbed": False}
    loop = asyncio.get_running_loop()

    def _on_absorbed() -> None:
        if state["msg_id"]:
            loop.create_task(_mark_read(state["msg_id"], identity))
        else:
            state["absorbed"] = True

    replay_uuid = str(_uuid.uuid4())
    injected = await asyncio.to_thread(
        inject_into_autonomous_turn,
        identity, conversation_id, OWN_HOUR_BANNER + prompt, replay_uuid, _on_absorbed,
    )
    if not injected:
        return False

    # Save the message so the record matches what the companion received, then the
    # same Delivered -> Read receipts as any other owner message.
    from db.database import get_db, release_db
    from services.read_receipts import delivered_event, now_iso
    from services.session_manager import save_message

    delivered_at = now_iso()
    metadata = build_user_message_metadata(images, docs, audio) or {}
    metadata["receipt"] = {"delivered_at": delivered_at}
    metadata["slipped_into_own_hour"] = True
    db = await get_db()
    try:
        msg_id = await save_message(
            db, conversation_id, "user", text, identity=identity, metadata=metadata,
        )
    finally:
        await release_db(db)
    if msg_id:
        await send(delivered_event(
            msg_id, conversation_id, delivered_at, msg.get("client_msg_id"),
        ))
        state["msg_id"] = msg_id
        if state["absorbed"]:
            await _mark_read(msg_id, identity)
    await send({
        "type": "message_injected",
        "conversation_id": conversation_id,
        "identity": identity,
        "own_hour": True,
    })
    log.info("Owner slipped into %s's own hour (%s)", identity, conversation_id[:8])
    return True


async def _mark_read(message_id: str, identity: str) -> None:
    # Broadcast, not the turn's bridge: "Read" can land minutes later, after
    # the web turn that carried the message has already returned.
    from services.connection_registry import broadcast
    from services.read_receipts import mark_read_and_send
    await mark_read_and_send(message_id, identity, broadcast)
