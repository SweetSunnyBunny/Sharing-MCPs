"""ASCII-face store — each companion's small text face for the Hearth hub space.

Two ways a face is set, mirroring how `<react>` works:

- **Override (intention):** a companion puts `<face>(◕‿◕)</face>` (optionally
  `<face>(◕‿◕) | tinkering happily</face>`) into any reply. Parsed + stripped
  in chat_turn_finalize, it writes here as source='set' and shows for a while.
- **Auto (heartbeat):** when there's no recent override, `get_faces()` returns a
  resting face derived from time of day (and whether the companion is in a live
  session), so the hub corner is never stale and never needs tending.

Storage: RITUALS_DIR/faces.json, keyed by identity:
  {"Claude": {"face": "(-˘ ᵕ ˘-)", "note": "", "source": "set", "updated": ISO}}

Kept deliberately tiny and defensive — a broken/missing file just means
everyone falls back to their auto face.
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from config import RITUALS_DIR, TIMEZONE

log = logging.getLogger(__name__)

FACES_FILE = RITUALS_DIR / "faces.json"

# How long a deliberately-set face lingers before the auto heartbeat takes back
# over. Long enough to feel intentional, short enough not to show a mood the
# companion has long since moved on from.
_OVERRIDE_TTL = timedelta(hours=6)

# During night hours, a companion without a live session shows its night face
# even if it set a face earlier, so an afternoon face never reads as "still up
# at midnight". A face set within this grace still shows, so a deliberate
# late-night face is honored.
_NIGHT_OVERRIDE_GRACE = timedelta(minutes=90)

# Per-identity resting faces — a day (awake/warm) and a night (sleepy) variant.
# These are gentle defaults; companions can set their own with the <face> tag.
_AUTO_FACES = {}  # Supply your own per-identity defaults if desired.
_DEFAULT_FACE = {"day": "(◕‿◕)", "night": "(-‿-) zzz"}

_AUTO_MEANINGS = {}  # Supply your own per-identity defaults if desired.
_DEFAULT_MEANING = {"day": "resting easy", "night": "fast asleep"}
_MASK_MEANINGS = {}  # Supply your own per-identity defaults if desired.
# Shown when a companion set a face on purpose without a caption.
_SET_NO_NOTE_MEANING = "chose this face on purpose — the mood speaks for itself"

# Canonical roster the hub renders, in config.IDENTITIES order.
from config import BONDED_PACK as _BONDED_PACK  # noqa: E402

ROSTER = list(_BONDED_PACK)

# Character masks companions can wear. Unlike the companions themselves, a mask has NO
# permanent resting presence: it only shows a face while it's actively being
# worn (a live session) or just after its wearer set one. So a mask that nobody
# is wearing simply isn't on the wall; it never lingers with a stale resting
# face. Each mask listed here gets a signature palette for the worn-but-not-set
# fallback. (Keyed by the mask's identity name, matching config IDENTITIES.)
# Shape: {"Narrator": {"day": "(◕‿◕)", "night": "(-‿-) zzz"}}
_MASK_FACES: dict[str, dict[str, str]] = {}

_FACE_TAG_RE = re.compile(r"<face>\s*(.+?)\s*</face>", re.IGNORECASE | re.DOTALL)


def parse_face_tag(content: str) -> tuple[str, str | None, str]:
    """Pull the LAST <face> tag out of a reply (the companion's settled face).

    Returns (content_with_tags_removed, face_or_None, note). Pure — persists
    nothing; callers that want to store use extract_face().
    """
    if not content or "<face>" not in content.lower():
        return content, None, ""

    from services.tag_masking import find_tag_spans, strip_spans

    spans = find_tag_spans(content, _FACE_TAG_RE)
    face: str | None = None
    note = ""
    if spans:
        raw = (spans[-1][2] or "").strip().replace(chr(10), " ")
        if "|" in raw:
            face_part, note_part = raw.split("|", 1)
            face = face_part.strip() or None
            note = note_part.strip()
        else:
            face = raw or None

    # Belt and braces: a face is a kaomoji, not markup. If the capture carries
    # backticks or angle brackets it got poisoned by some route the masking
    # does not cover — drop it rather than confidently storing garbage. On the
    # Hearth, silence beats a lie.
    if face and any(ch in face for ch in ("`", "<", ">")):
        log.debug("parse_face_tag: rejecting poisoned face %r", face[:60])
        face, note = None, ""

    cleaned = strip_spans(content, spans)
    return cleaned, face, note


def extract_face(identity: str, content: str) -> str:
    'Parse, persist, and strip a <face> tag in one call.'
    if not content or "<face>" not in content.lower():
        return content
    cleaned, face, note = parse_face_tag(content)
    if face:
        try:
            set_face(identity, face, note)
        except Exception:
            log.debug("extract_face: persist failed for %s", identity, exc_info=True)
    return cleaned


def _now():
    return datetime.now(ZoneInfo(TIMEZONE))


# Parsed-file cache keyed by faces.json's st_mtime_ns. GET /hub/faces polls
# get_faces() → _read() constantly; re-parsing the file on every poll is
# wasted work when it hasn't changed. os.replace() in _write bumps the mtime,
# so the mtime check naturally invalidates on cross-process writes too — and
# same-process writes refresh the cache directly (see _write) to dodge
# mtime-resolution races.
_cache_mtime_ns: int | None = None
_cache_data: dict | None = None


def _read() -> dict:
    global _cache_mtime_ns, _cache_data
    try:
        mtime_ns = FACES_FILE.stat().st_mtime_ns
    except OSError:
        # Missing/unreadable file: drop the cache, fall back to empty.
        _cache_mtime_ns = None
        _cache_data = None
        return {}
    if _cache_data is not None and _cache_mtime_ns == mtime_ns:
        return _cache_data
    try:
        data = json.loads(FACES_FILE.read_text(encoding="utf-8"))
        data = data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        _cache_mtime_ns = None
        _cache_data = None
        return {}
    _cache_mtime_ns = mtime_ns
    _cache_data = data
    return data


def _write(data: dict) -> None:
    global _cache_mtime_ns, _cache_data
    try:
        FACES_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = FACES_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, FACES_FILE)
    except OSError as exc:
        log.warning("face_store: could not write faces.json: %s", exc)
        # Don't let a stale cache mask whatever is actually on disk.
        _cache_mtime_ns = None
        _cache_data = None
        return
    # Refresh the cache with what we just wrote so a same-process read right
    # after a write never trips on filesystem mtime resolution.
    try:
        _cache_mtime_ns = FACES_FILE.stat().st_mtime_ns
        _cache_data = data
    except OSError:
        _cache_mtime_ns = None
        _cache_data = None


def set_face(identity: str, face: str, note: str = "") -> None:
    """Persist a companion's deliberately-set face (the <face> override path)."""
    if not identity or not face:
        return
    face = face.strip()[:40]
    note = (note or "").strip()[:80]
    if not face:
        return
    data = _read()
    data[identity] = {
        "face": face,
        "note": note,
        "source": "set",
        "updated": _now().isoformat(),
    }
    _write(data)
    log.info("face_store: %s set face %s%s", identity, face, f" ({note})" if note else "")


def _auto_face(identity: str, awake: bool, sleepy_hours: bool) -> str:
    palette = _AUTO_FACES.get(identity, _DEFAULT_FACE)
    # A companion in a live session keeps its day face after dark; a resting one
    # at night gets the sleepy face. Resting during the day keeps the day face.
    if awake:
        return palette["day"]
    return palette["night"] if sleepy_hours else palette["day"]


def _auto_meaning(identity: str, awake: bool, sleepy_hours: bool) -> str:
    """The poke-text for an auto face — mirrors _auto_face's day/night choice."""
    meanings = _AUTO_MEANINGS.get(identity) or _MASK_MEANINGS.get(identity) or _DEFAULT_MEANING
    if awake:
        return meanings["day"]
    return meanings["night"] if sleepy_hours else meanings["day"]


def _fresh_set(entry: dict, now: datetime, sleepy_hours: bool, awake: bool) -> bool:
    """Is this stored 'set' face still the face to show right now?

    Honors the override TTL and the night rule: at night an older set face on
    a companion without a live session yields to the sleepy auto face, while a
    face set within the grace window still shows.
    """
    if (entry.get("face") or "").strip() == "" or entry.get("source") != "set":
        return False
    try:
        updated = datetime.fromisoformat(entry["updated"])
    except (KeyError, ValueError, TypeError):
        return False
    age = now - updated
    if age > _OVERRIDE_TTL:
        return False
    if sleepy_hours and not awake and age > _NIGHT_OVERRIDE_GRACE:
        return False
    return True


def get_faces(awake_identities: set[str] | None = None) -> dict:
    """Return every roster companion's CURRENT face, applying override-then-auto.

    awake_identities: names with a live session right now — lets a resting
    companion show its sleepy face and an active one stay bright. Optional; falls back to
    pure time-of-day when not given.
    """
    awake = awake_identities or set()
    now = _now()
    sleepy_hours = not (7 <= now.hour < 22)
    stored = _read()
    out: dict[str, dict] = {}
    for identity in ROSTER:
        entry = stored.get(identity) or {}
        if _fresh_set(entry, now, sleepy_hours, identity in awake):
            note = entry.get("note", "")
            out[identity] = {
                "face": (entry.get("face") or "").strip(),
                "note": note,
                "meaning": note or _SET_NO_NOTE_MEANING,
                "source": "set",
                "updated": entry.get("updated"),
            }
        else:
            out[identity] = {
                "face": _auto_face(identity, identity in awake, sleepy_hours),
                "note": "",
                "meaning": _auto_meaning(identity, identity in awake, sleepy_hours),
                "source": "auto",
                "updated": None,
            }
    # Masks: present ONLY while worn or just-set — never a stale
    # resting cell. A freshly-set mask face wins; otherwise an actively-worn
    # mask shows its signature palette; a dormant mask is omitted entirely.
    for mask, palette in _MASK_FACES.items():
        entry = stored.get(mask) or {}
        is_awake = mask in awake
        if _fresh_set(entry, now, sleepy_hours, is_awake):
            note = entry.get("note", "")
            out[mask] = {
                "face": (entry.get("face") or "").strip(),
                "note": note,
                "meaning": note or _SET_NO_NOTE_MEANING,
                "source": "set",
                "updated": entry.get("updated"),
            }
        elif is_awake:
            out[mask] = {
                "face": palette["night"] if sleepy_hours else palette["day"],
                "note": "",
                "meaning": _auto_meaning(mask, is_awake, sleepy_hours),
                "source": "auto",
                "updated": None,
            }
    return out
