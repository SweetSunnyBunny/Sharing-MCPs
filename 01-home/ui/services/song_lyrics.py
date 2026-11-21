"""The lyrics shelf: every song's words kept whole, every version its own file.

Lyrics that only exist inside a chat are easy to lose: tool inputs may be
stored as short previews, and once a song is generated its words may be hard
to recover from the audio alone.

So whenever a companion shares a song on a <canvas> (the format used for
lyrics meant for a music generator), the words are also saved here as plain
markdown as soon as the canvas is stored, before anything shortens them.

Rules this module keeps:
- Every version is its own file. A file is never written over: the canvas id
  is in the name, and the write uses exclusive-create, so a second write of the
  same canvas is a no-op instead of an overwrite.
- The shelf lives in the private Vault, not beside the audio files. A music
  folder may be published on a website, and lyrics are not always meant to be.
- Missing a song is worse than saving a document that is not one, so detection
  is generous: two or more section labels (verse, chorus, bridge, ...) on lines of
  their own, or a title that says lyrics / Suno.
- Best-effort, like the Vault mirror: a full disk must never break a chat turn.
"""

# ANAM GUIDE: SONG LYRICS SHELF
# What: Writes the words of every song a companion hands over on a <canvas> into one plain-markdown shelf in the Vault (PACK_LYRICS_DIR, default <vault>/Song Lyrics/<Identity>/), one file per version, never overwritten.
# Called by: services/canvas_store.py persist_canvas_blocks (right after the Vault mirror).
# Edit here when: A song isn't being recognised (looks_like_song), or the shelf's path / file shape should change. Tests: tests/test_song_lyrics.py. conftest points ANAM_PACK_LYRICS_DIR at a temp dir.

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger(__name__)

# A section label on a line of its own, in any of these common shapes:
#   [Verse 1]   (verse 1)   *Chorus*   **Bridge**   ## Pre-Chorus   Verse 2:
#   **Verse 1: Paper Boats** (Ember)    <- a label with a name after it
# The label word must come first (after the wrapper), so a sentence that merely
# mentions "the chorus" doesn't count.
_SECTION_WORDS = (
    r"pre[- ]?chorus|post[- ]?chorus|chorus|verse|bridge|hook|refrain|outro|intro|"
    r"final chorus|tag|coda|breakdown|interlude"
)
_SECTION_LINE_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?[\[\(\*_]{0,3}\s*(?:\d+\.\s*)?"
    rf"(?P<word>{_SECTION_WORDS})\b[^\n]{{0,60}}$",
    re.IGNORECASE | re.MULTILINE,
)
_TITLE_HINT_RE = re.compile(r"\blyric|\bsuno\b", re.IGNORECASE)


def _section_kind(word: str) -> str:
    word = word.lower().replace("-", "").replace(" ", "")
    return word


def looks_like_song(title: str, content: str) -> bool:
    """True when a canvas carries a song's words.

    Two distinct section kinds (say a verse and a chorus) on their own lines is
    the song shape. A title naming lyrics or Suno counts on its own, because
    that's a companion telling us outright.
    """
    if _TITLE_HINT_RE.search(title or ""):
        return True
    kinds = {_section_kind(m.group("word")) for m in _SECTION_LINE_RE.finditer(content or "")}
    return len(kinds) >= 2


def _slug(text: str, limit: int = 60) -> str:
    safe = "".join(c if c.isalnum() or c in " -_" else " " for c in (text or "untitled"))
    safe = "-".join(safe.split()).strip("-").lower()
    return (safe or "untitled")[:limit].rstrip("-")


def lyrics_path(identity: str, title: str, canvas_id: int, when: datetime) -> Path:
    """Where one version of one song's words lives on the shelf."""
    from config import PACK_LYRICS_DIR

    who = (identity or "unknown").strip() or "unknown"
    folder = PACK_LYRICS_DIR / (who[:1].upper() + who[1:])
    return folder / f"{when.strftime('%Y-%m-%d')}_{_slug(title)}_canvas{canvas_id}.md"


def render_lyrics_file(
    *,
    identity: str,
    title: str,
    content: str,
    canvas_id: int,
    conversation_id: str | None,
    created_at: str,
) -> str:
    """The file body: who wrote it, when, where it came from, then the words exactly."""
    lines = [
        f"# {title or 'Untitled song'}",
        "",
        f"**By:** {identity} | **Written:** {created_at} | **Canvas:** {canvas_id}"
        + (f" | **Conversation:** {conversation_id}" if conversation_id else ""),
        "",
        "These are the words exactly as they were handed over. This file is one version and is never "
        "written over; a later draft is its own file beside it.",
        "",
        "---",
        "",
        (content or "").strip(),
        "",
    ]
    return "\n".join(lines)


def _write_new(path: Path, text: str) -> bool:
    """Create the file, never overwrite. Returns False if it already existed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    except FileExistsError:
        return False
    return True


async def shelve_song_if_lyrics(
    *,
    identity: str,
    title: str,
    content: str,
    canvas_id: int,
    conversation_id: str | None,
    created_at: str | None = None,
    when: datetime | None = None,
) -> Path | None:
    """If this canvas is a song, put its words on the shelf. Never raises.

    Returns the path written, or None (not a song, already shelved, or the write
    failed, which is logged).
    """
    from config import PACK_LYRICS_ENABLED

    if not PACK_LYRICS_ENABLED or not looks_like_song(title, content):
        return None
    when = when or datetime.now(timezone.utc)
    try:
        path = lyrics_path(identity, title, canvas_id, when)
        text = render_lyrics_file(
            identity=identity,
            title=title,
            content=content,
            canvas_id=canvas_id,
            conversation_id=conversation_id,
            created_at=created_at or when.isoformat(),
        )
        wrote = await asyncio.to_thread(_write_new, path, text)
        if wrote:
            log.info("Shelved song words for canvas #%s: %s", canvas_id, path.name)
            return path
        return None
    except Exception as exc:
        log.warning(
            "Lyrics shelf write failed for canvas #%s (%s); the canvas itself is safe in the DB: %s",
            canvas_id, identity, exc,
        )
        return None
