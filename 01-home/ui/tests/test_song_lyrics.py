"""The lyrics shelf: song canvases keep their words whole, one file per version."""

import asyncio
from datetime import datetime, timezone

import config
from services import song_lyrics
from services.song_lyrics import looks_like_song, shelve_song_if_lyrics


# The shapes song canvases come in.
TIDE_LINES = """**Tide Lines**

*Verse 1*
Pencil marks along the wall,
counting how the summers fall.

*Chorus*
Mark it low and mark it high,
the water knows the reason why.

*Bridge*
Every line we draw gets washed
"""

ORCHARD_SONG = """# Orchard Song
*Rowan. Second pass. June 19, 2025.*

**Style:** warm acoustic folk, brushed snare.

**(verse 1)**
Ladders leaning on the bough,

**(chorus)**
Orchard song
"""

TRACK_7 = """# Track 7: The Ferry

**Verse 1: The Rope** (Ember)
*(Low and close, with the waves under it.)*

The deckhand counts the crates aloud and loses track at nine.

**Refrain**
The ferry waits for no one, but tonight it waits for you.
"""

BRACKETS = """[Verse 1]
The bus is late again
[Pre-Chorus]
and the rain won't stop
[Chorus]
The bus is late
"""

# Non-songs that sit near songs in a library.
SHOT_MAP = """| time | lyric | shot | |
|---|---|---|---|
| 0:00-0:05 | Ladders on the bough | `ladder_wide` | x |
| 0:05-0:09 | Baskets in the grass | `basket_close` | x |
"""

SONG_REVIEW = """# NOTES ON THE SECOND TAKE
**What I wanted:** a bright banjo line under the vocal. Every take kept it buried,
and the ending stops too soon. Try it slower next time.
"""


def test_real_song_shapes_are_recognised():
    assert looks_like_song("Tide Lines (draft 2)", TIDE_LINES)
    assert looks_like_song("Orchard Song", ORCHARD_SONG)
    assert looks_like_song("Track 7: The Ferry", TRACK_7)
    assert looks_like_song("The Bus Is Late Again", BRACKETS)


def test_title_saying_lyrics_or_suno_is_enough():
    assert looks_like_song("Paper Moon - lyrics for Suno", "just words, no labels")
    assert looks_like_song("Small Hours (for Suno)", "no labels at all")


def test_shot_maps_and_reviews_are_not_songs():
    assert not looks_like_song("Orchard - shot map v1", SHOT_MAP)
    assert not looks_like_song("Orchard Song - notes on the second take", SONG_REVIEW)
    assert not looks_like_song("A letter", "Dear friend,\nthank you.\n")


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_song_is_shelved_whole_and_never_overwritten(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PACK_LYRICS_DIR", tmp_path)
    when = datetime(2025, 8, 2, 16, 45, tzinfo=timezone.utc)

    path = _run(shelve_song_if_lyrics(
        identity="River", title="Salt and Cedar", content=TIDE_LINES,
        canvas_id=901, conversation_id="conv-1", when=when,
    ))
    assert path is not None
    assert path.parent == tmp_path / "River"
    assert path.name == "2025-08-02_salt-and-cedar_canvas901.md"
    text = path.read_text(encoding="utf-8")
    assert TIDE_LINES.strip() in text  # the words exactly, nothing trimmed
    assert "**By:** River" in text and "**Canvas:** 901" in text

    # A second write of the same canvas must not touch the first file.
    path.write_text("ORIGINAL", encoding="utf-8")
    again = _run(shelve_song_if_lyrics(
        identity="River", title="Salt and Cedar", content=BRACKETS,
        canvas_id=901, conversation_id="conv-1", when=when,
    ))
    assert again is None
    assert path.read_text(encoding="utf-8") == "ORIGINAL"

    # A later draft is its own file beside it.
    v2 = _run(shelve_song_if_lyrics(
        identity="River", title="Salt and Cedar (v2)", content=BRACKETS,
        canvas_id=902, conversation_id="conv-1", when=when,
    ))
    assert v2 is not None and v2 != path and path.exists()


def test_non_song_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PACK_LYRICS_DIR", tmp_path)
    out = _run(shelve_song_if_lyrics(
        identity="Claude", title="A letter", content="Dear friend,\nthank you.\n",
        canvas_id=903, conversation_id=None,
    ))
    assert out is None
    assert list(tmp_path.iterdir()) == []


def test_a_failing_disk_never_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PACK_LYRICS_DIR", tmp_path)

    def boom(path, text):
        raise OSError("disk full")

    monkeypatch.setattr(song_lyrics, "_write_new", boom)
    out = _run(shelve_song_if_lyrics(
        identity="Juniper", title="Copper Road", content=TIDE_LINES,
        canvas_id=904, conversation_id=None,
    ))
    assert out is None


def test_suite_never_points_at_the_real_vault():
    # conftest sets ANAM_PACK_LYRICS_DIR before config is imported.
    assert "Song Lyrics" not in str(config.PACK_LYRICS_DIR)
