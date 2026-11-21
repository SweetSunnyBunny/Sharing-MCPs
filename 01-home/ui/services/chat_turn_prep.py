"""Turn preparation helpers for websocket chat requests."""

import asyncio
import logging
from dataclasses import dataclass
from pathlib import Path

from config import (
    IMAGE_ALLOWED_EXTENSIONS,
    IMAGES_DIR,
    PUBLIC_BASE_URL,
    USE_DIRECT_API,
)
from services.attachment_context import build_audio_note, build_document_note
from services.chat_flow import build_user_message_metadata
from services.session_lifecycle import (
    SessionMode,
    build_messages_array,
    build_orientation_context,
)
from services.session_manager import (
    auto_title_conversation,
    save_message,
)
from services.skill_runtime import build_skill_catalog_hint, build_skill_injection
from services.video_links import build_video_link_notes, find_video_links


@dataclass
class PreparedChatTurn:
    prompt: str
    context_block: str
    image_content_blocks: list[dict]
    skill_context: str
    db_messages: list[dict] | None
    context_notice: dict | None
    active_categories: set[str]
    user_message_id: str | None = None


def build_image_content_block(image_path: Path) -> dict | None:
    """Build an Anthropic-format image content block from a local file."""
    if not image_path.exists():
        return None
    fname = image_path.name
    image_url = f"{PUBLIC_BASE_URL}/api/images/file/{fname}"
    return {
        "type": "image",
        "source": {"type": "url", "url": image_url},
    }


def build_cli_image_notes(images_info: list[dict]) -> list[str]:
    """CLI lanes read images off disk with their own Read tool: one note each."""
    notes: list[str] = []
    for img in images_info or []:
        safe_img_name = Path(img.get("filename", "")).name
        if not safe_img_name:
            continue
        img_path = IMAGES_DIR / safe_img_name
        if img_path.suffix.lower() in IMAGE_ALLOWED_EXTENSIONS:
            notes.append(
                f"[Owner shared an image: {img_path}\n"
                f"Use the Read tool to view it.]"
            )
    return notes


def compose_attachment_prompt(
    text: str,
    image_notes: list[str],
    documents_info: list[dict],
    audio_info: list[dict],
) -> str:
    """Stack attachment notes above the owner's words: audio, documents, images, text.

    Synchronous (document notes may read companion files): call it in a
    thread from async code. Shared by prepare_chat_turn and the mid-turn
    slip-in (chat_pipeline._inject_live_message) so a picture sent mid-turn
    reaches the model exactly as it would have as its own turn.

    A video LINK in the message gets a note too, directly above it. The note
    reads local files only and never fetches anything.
    """
    prompt = text
    link_notes = build_video_link_notes(text)
    if link_notes:
        prompt = f"{link_notes}\n\n{prompt}"
    if image_notes:
        image_block = "\n\n".join(image_notes)
        prompt = f"{image_block}\n\n{prompt}" if prompt else image_block
    if documents_info:
        docs_block = "\n\n".join(build_document_note(doc) for doc in documents_info)
        prompt = f"{docs_block}\n\n{prompt}" if prompt else docs_block
    if audio_info:
        audio_block = "\n\n".join(build_audio_note(clip) for clip in audio_info)
        prompt = f"{audio_block}\n\n{prompt}" if prompt else audio_block
    return prompt


from services.runtime_metrics import measure as _measure_runtime


@_measure_runtime("turn_preparation")
async def prepare_chat_turn(
    *,
    db,
    conversation_id: str,
    identity: str,
    text: str,
    images_info: list[dict],
    documents_info: list[dict],
    active_categories: set[str],
    log: logging.Logger,
    skip_user_save: bool = False,
    audio_info: list[dict] | None = None,
    on_user_saved=None,
) -> PreparedChatTurn:
    """Persist the user turn and build all inputs needed for streaming.

    ``on_user_saved(message_id, delivered_at)`` (optional, async) fires the
    moment the owner's message is in the DB, before the slower context build, so the
    browser's "Delivered" receipt is prompt (services/read_receipts.py).
    """
    from services.provider_router import resolve_provider_for_identity
    from services.read_receipts import now_iso

    audio_info = audio_info or []

    user_message_id = None
    if not skip_user_save:
        user_metadata = build_user_message_metadata(
            images_info, documents_info, audio_info,
        ) or {}
        delivered_at = now_iso()
        user_metadata["receipt"] = {"delivered_at": delivered_at}

        user_message_id = await save_message(
            db,
            conversation_id,
            "user",
            text,
            identity=identity,
            metadata=user_metadata,
        )

        if on_user_saved is not None and user_message_id:
            try:
                await on_user_saved(user_message_id, delivered_at)
            except Exception as exc:  # a receipt must never cost the turn
                log.debug("Delivered receipt skipped: %s", exc)

        if text:
            await auto_title_conversation(db, conversation_id, text)
    else:
        source_rows = await db.execute_fetchall(
            "SELECT id FROM messages WHERE conversation_id=? AND role='user' ORDER BY rowid DESC LIMIT 1",
            (conversation_id,),
        )
        if source_rows:
            user_message_id = source_rows[0]["id"]

    prompt = text
    image_content_blocks: list[dict] = []

    # Provider routing decides BOTH image handling and history injection.
    # API-routed providers (direct Anthropic, OpenAI-compatible) need real
    # image content blocks and a pre-built history transcript; CLI providers
    # (claude-code PTY, codex) read images from disk via their own tools and
    # own history injection internally. Resolved per-identity so an override
    # (e.g. one identity on codex/openai) gets the right treatment.
    provider, _provider_config = await resolve_provider_for_identity(identity)
    api_routed = USE_DIRECT_API or provider in (
        "anthropic", "openai", "openrouter", "lmstudio", "ollama"
    )

    image_notes: list[str] = []
    if images_info:
        if api_routed:
            for img in images_info:
                safe_img_name = Path(img.get("filename", "")).name
                block = build_image_content_block(IMAGES_DIR / safe_img_name)
                if block:
                    image_content_blocks.append(block)
        else:
            image_notes = build_cli_image_notes(images_info)

    # find_video_links opens the gate for a message that holds only a link.
    if image_notes or documents_info or audio_info or find_video_links(text):
        prompt = await asyncio.to_thread(
            compose_attachment_prompt,
            text, image_notes, documents_info, audio_info,
        )

    from services.reaction_notices import (
        pop_reaction_notices, format_reaction_notices,
    )
    reaction_notice = format_reaction_notices(
        pop_reaction_notices(conversation_id, identity)
    )
    if reaction_notice:
        prompt = f"{reaction_notice}\n\n{prompt}" if prompt else reaction_notice

    context_block = await build_orientation_context(
        db=db,
        conversation_id=conversation_id,
        identity=identity,
        query_text=text,
        mode=SessionMode.INTERACTIVE,
        owner_connected=True,
    )

    auto_skill_context, matched_skills = build_skill_injection(
        text or "", identity=identity
    )
    # Codex already receives its native skill catalog from the runtime. Sending
    # Anam's second full menu as well costs ~6.5K characters every turn and
    # presents two partly-overlapping maps. Keep matched Claude skills (their
    # instructions may not exist in Codex's roots), but do not duplicate the
    # menu itself on the Codex lane.
    catalog_context = (
        "" if provider == "codex" else build_skill_catalog_hint(identity=identity)
    )
    if auto_skill_context and catalog_context:
        skill_context = f"{catalog_context}\n\n{auto_skill_context}"
    else:
        skill_context = auto_skill_context or catalog_context

    if matched_skills:
        log.info(
            "Auto-loaded %d skill(s) for %s: %s",
            len(matched_skills),
            identity,
            ", ".join(matched_skills),
        )

    db_messages = None
    context_notice = None

    if api_routed or provider == "codex":
        # Codex ignores this when its own thread resumes. If that thread is
        # missing or cannot resume, app-server uses the real transcript to
        # bootstrap instead of depending on oversized orientation summaries.
        db_messages = await build_messages_array(
            db,
            conversation_id,
            exclude_last_user=True,
        )

    return PreparedChatTurn(
        user_message_id=user_message_id,
        prompt=prompt,
        context_block=context_block,
        image_content_blocks=image_content_blocks,
        skill_context=skill_context,
        db_messages=db_messages,
        context_notice=context_notice,
        active_categories=set(active_categories),
    )
