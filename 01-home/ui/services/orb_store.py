"""Emotion-orb tag: `<orb>` in a reply, handled like `<face>` and `<react>`.

Syntax, colour first and everything else optional:

    <orb>#3A7BB4</orb>
    <orb>#3A7BB4 ring drift | calm, reading quietly</orb>
    <orb>#3A7BB4 halo spin bright #10202E | curious | (o_o)</orb>

The first token must be a hex colour. Further bare words are matched against
the shape, motion and intensity vocabularies in any order; unknown words are
ignored. A second hex (or `dim` / `black`) becomes the outer blend. After the
first `|` comes the feeling text, after a second `|` a kaomoji. A malformed
tag is stripped and dropped without an error. Storage goes through
`api.hub.set_orb`, the same function the HTTP route uses.
"""

from __future__ import annotations

import logging
import re
from typing import Optional, Tuple

log = logging.getLogger(__name__)

# <orb> ... </orb>, case-insensitive, may span lines. Non-greedy so two tags in
# one reply don't swallow the text between them (first one wins; see below).
_ORB_TAG_RE = re.compile(r"<orb>\s*(.*?)\s*</orb>", re.IGNORECASE | re.DOTALL)

_HEX6_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_HEX3_RE = re.compile(r"^#[0-9a-fA-F]{3}$")

_MAX_FEELING = 120  # matches the POST route's clamp
_MAX_KAOMOJI = 24


def _is_hex(token: str) -> bool:
    return bool(_HEX6_RE.match(token) or _HEX3_RE.match(token))


def parse_orb_tag(content: str) -> Tuple[str, Optional[dict]]:
    """Pull the first `<orb>` tag out of a reply.

    Returns `(cleaned_content, orb_dict_or_None)`. Every orb tag is removed from
    the cleaned content; only the first is applied. Touches no storage.
    """
    if not content or "<orb>" not in content.lower():
        return content, None

    # Matched against a code-masked copy so prose that mentions the tag in
    # backticks cannot open one.
    from services.tag_masking import find_tag_spans, strip_spans

    spans = find_tag_spans(content, _ORB_TAG_RE)
    if not spans:
        # An opening tag with no close, or only code-span mentions — strip
        # nothing, apply nothing, and let the reply through untouched rather
        # than mangling the message.
        return content, None

    cleaned = strip_spans(content, spans, filler="")
    inner = (spans[0][2] or "").strip()
    if not inner:
        return cleaned, None

    # Split on '|' → [descriptors, feeling?, kaomoji?]
    segments = [s.strip() for s in inner.split("|")]
    descriptors = segments[0] if segments else ""
    feeling = segments[1] if len(segments) > 1 else ""
    kaomoji = segments[2] if len(segments) > 2 else ""

    tokens = descriptors.split()
    if not tokens or not _is_hex(tokens[0]):
        # No color = no orb. The color is the one genuinely required field.
        log.debug("parse_orb_tag: no leading hex in %r", descriptors)
        return cleaned, None

    orb = {
        "color": tokens[0],
        "shape": None,
        "motion": None,
        "intensity": None,
        "blend": None,
        "feeling": feeling[:_MAX_FEELING],
        "kaomoji": kaomoji[:_MAX_KAOMOJI],
    }

    # Vocabularies come from the route so there is one list, not two. Imported
    # lazily: api.hub imports from services/, so a module-level import here
    # would be a cycle.
    try:
        from api.hub import _ORB_SHAPES, _ORB_MOTIONS, _ORB_INTENSITIES, _ORB_BLEND_LITERALS
    except Exception:  # pragma: no cover - defensive
        log.debug("parse_orb_tag: could not load orb vocabularies", exc_info=True)
        _ORB_SHAPES = _ORB_MOTIONS = _ORB_INTENSITIES = _ORB_BLEND_LITERALS = ()

    for token in tokens[1:]:
        low = token.lower()
        if _is_hex(token) and orb["blend"] is None:
            orb["blend"] = token          # a second color = the outer light
        elif low in _ORB_BLEND_LITERALS and orb["blend"] is None:
            orb["blend"] = low            # 'dim' / 'black' = a vignette
        elif low in _ORB_SHAPES and orb["shape"] is None:
            orb["shape"] = low
        elif low in _ORB_MOTIONS and orb["motion"] is None:
            orb["motion"] = low
        elif low in _ORB_INTENSITIES and orb["intensity"] is None:
            orb["intensity"] = low
        # Anything unrecognized is ignored on purpose — never fatal.

    return cleaned, orb


async def _persist_orb(identity: str, orb: dict) -> None:
    """Write one parsed orb through the SAME function the HTTP route uses."""
    try:
        from api.hub import OrbBody, set_orb
        await set_orb(OrbBody(identity=identity, **orb))
    except Exception:
        # The tag was already stripped from the reply, so a failed write means
        # the orb silently didn't change, so leave a visible trace.
        log.warning("_persist_orb: orb not saved for %s", identity, exc_info=True)


# asyncio.create_task only holds a weak reference, so a fire-and-forget task can
# be garbage-collected mid-flight. Parking them here until they finish is the
# documented fix, not superstition.
_INFLIGHT: set = set()


def extract_orb(identity: str, content: str) -> str:
    """Parse, persist, and strip an `<orb>` tag in one call.

    Same signature as `face_store.extract_face`, so every reply path can call
    it, including sync ones. Parsing and stripping always happen; the write is
    scheduled on the running loop (or run inline when there is none) and never
    delays the reply. Every failure path returns the cleaned text.
    """
    if not content or "<orb>" not in content.lower():
        return content

    try:
        cleaned, orb = parse_orb_tag(content)
    except Exception:
        log.debug("extract_orb: parse failed for %s", identity, exc_info=True)
        return content

    if not orb:
        return cleaned

    try:
        import asyncio
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop is not None:
            task = loop.create_task(_persist_orb(identity, orb))
            _INFLIGHT.add(task)
            task.add_done_callback(_INFLIGHT.discard)
        else:
            asyncio.run(_persist_orb(identity, orb))
    except Exception:
        log.debug("extract_orb: schedule failed for %s", identity, exc_info=True)

    return cleaned


# ── The orb's feeling becomes a logged feeling ─────────────────────────────
# Why: a companion may describe its mood in orb words several times a day, while
# its newest logged feeling in Qualia can be much older and still read as current.
# So when an orb is set with feeling words, api.hub.set_orb
# (the one place every orb road ends: this tag, the hearth-hub MCP set_orb tool,
# and POST /api/hub/orb) asks plan_orb_feeling_log whether to log them, records
# the decision beside the orb state in the same settings table, and then calls
# log_orb_feeling, which writes through Qualia's own mind_feel tool with source
# "hearth orb" so a reader can tell it from a feeling a companion sat down and wrote.
# Bonded companions only, never a character mask. Fire-and-forget: it never delays or
# breaks a reply. Switch: config.ORB_FEELING_LOG_ENABLED (ANAM_ORB_FEELING_LOG).

ORB_FEELING_SOURCE = "hearth orb"
ORB_FEELING_MIN_GAP_S = 20 * 60
_FEELING_LOG_TIMEOUT_S = 10.0


def _feeling_words_key(text: str) -> str:
    """The words as compared for "same as last time": case and whitespace ignored."""
    return " ".join((text or "").split()).casefold()


def plan_orb_feeling_log(identity: str, feeling: str, last, now_ts: float) -> Optional[dict]:
    """Should this orb's feeling be logged? Returns the new "last logged" marker, or None.

    `last` is the identity's previous marker ({"words", "at"}) or None. Pure apart
    from reading the config switch and the identity table, so it is easy to test.
    """
    import config

    if not getattr(config, "ORB_FEELING_LOG_ENABLED", True):
        return None
    words = _feeling_words_key(feeling)
    if not words or not identity:
        return None
    from services.limbic_bridge import _is_bonded

    if not _is_bonded(identity):
        return None
    if isinstance(last, dict):
        try:
            last_at = float(last.get("at") or 0)
        except (TypeError, ValueError):
            last_at = 0.0
        # The same words are skipped for a day, not for ever:
        # an orb that says "steady" every morning is steady again today, and
        # skipping it for good would let the feeling log go stale again.
        if last.get("words") == words and now_ts - last_at < 24 * 3600:
            return None
        if now_ts - last_at < ORB_FEELING_MIN_GAP_S:
            return None
    return {"words": words, "at": int(now_ts)}


def _feel_arguments(identity: str, orb: dict) -> dict:
    return {
        "identity": identity.lower(),
        "what": (orb.get("feeling") or "").strip(),
        "source": ORB_FEELING_SOURCE,
        "metadata": {
            "via": "orb",
            "orb_color": orb.get("color"),
            "orb_shape": orb.get("shape"),
            "orb_motion": orb.get("motion"),
            "orb_intensity": orb.get("intensity"),
            "orb_blend": orb.get("blend"),
            "orb_kaomoji": orb.get("kaomoji") or None,
        },
    }


def _feel_succeeded(result) -> bool:
    """mind_feel answers with a JSON object naming the feeling; anything else is a failure."""
    if not isinstance(result, str) or result.startswith("Error"):
        return False
    try:
        import json

        parsed = json.loads(result)
    except Exception:
        return False
    return isinstance(parsed, dict) and "feeling" in parsed


async def _log_orb_feeling(identity: str, orb: dict) -> None:
    try:
        from services.mcp_bridge import mcp_bridge

        result = await mcp_bridge.call_tool(
            "mind_feel", _feel_arguments(identity, orb), timeout=_FEELING_LOG_TIMEOUT_S
        )
        if _feel_succeeded(result):
            return
        reason = str(result)[:200]
    except Exception as exc:
        reason = f"{type(exc).__name__}: {str(exc)[:200]}"
    log.warning("orb feeling not logged to Qualia for %s (dropped): %s", identity, reason)


def log_orb_feeling(identity: str, orb: dict) -> None:
    """Log the orb's feeling to Qualia in the background. Never raises."""
    try:
        from services.task_manager import spawn

        spawn(_log_orb_feeling(identity, orb), name=f"orb_feeling_log_{identity}")
    except Exception as exc:
        log.warning("orb feeling not logged to Qualia for %s (dropped): %s", identity, exc)
