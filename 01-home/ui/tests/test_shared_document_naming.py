"""A shared piece is named by its title, and a re-share is not a new piece.

Sharing the same draft several times while revising it used to make a new, randomly named
file each time.
"""

import json
from datetime import datetime
from unittest.mock import patch

import pytest

from api import documents
from services import studio_ledger as ledger

WHEN = datetime(2025, 4, 11, 14, 20)


@pytest.fixture
def house(tmp_path):
    docs = tmp_path / "documents"
    (tmp_path / "room").mkdir()
    with patch.object(documents, "DOCUMENTS_DIR", docs), \
         patch.object(documents, "_own_making", lambda who: [tmp_path / "room" / "creations"]), \
         patch.object(ledger, "LEDGER", tmp_path / "studio" / "ledger.jsonl"):
        yield tmp_path


def _rows(tmp_path):
    p = tmp_path / "studio" / "ledger.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def _piece(tmp_path, name, body, where="room/creations"):
    """A file in the sharer's own creations folder by default; where="" puts it outside."""
    folder = tmp_path / where if where else tmp_path / "elsewhere"
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / name
    p.write_text(body, encoding="utf-8")
    return p


def test_named_by_its_first_heading(house):
    src = _piece(house, "draft.md", "# Lantern\n*a short piece*\n\nA few lines of prose.\n")
    dest, copied = documents.place_shared_document(src, "River", now=WHEN)
    assert copied is True
    assert dest.name == "river_20250411_lantern.md"
    assert dest.read_text(encoding="utf-8") == src.read_text(encoding="utf-8")


def test_same_bytes_shared_again_is_not_a_new_file(house):
    src = _piece(house, "draft.md", "# Lantern\nline\n")
    first, _ = documents.place_shared_document(src, "River", now=WHEN)
    for _ in range(4):
        again, copied = documents.place_shared_document(src, "River", now=WHEN)
        assert copied is False and again == first
    assert sorted(p.name for p in (house / "documents").iterdir()) == ["river_20250411_lantern.md"]
    assert len(_rows(house)) == 1


def test_a_revision_is_a_version_with_the_same_title(house):
    src = _piece(house, "draft.md", "# Lantern\nfirst\n")
    v1, _ = documents.place_shared_document(src, "River", now=WHEN)
    src.write_text("# Lantern\nsecond, shorter\n", encoding="utf-8")
    v2, copied = documents.place_shared_document(src, "River", now=WHEN)
    assert copied is True and v2.name == "river_20250411_lantern_v2.md"
    assert v1.read_text(encoding="utf-8") == "# Lantern\nfirst\n"  # never overwritten
    rows = _rows(house)
    assert [r["title"] for r in rows] == ["Lantern", "Lantern"]
    assert {r["made_by"] for r in rows} == {"River"}
    assert rows[1]["file"].endswith("river_20250411_lantern_v2.md")


def test_front_matter_and_blank_lines_above_the_title_are_skipped(house):
    src = _piece(house, "x.md", "\n---\n\n# A Room With Two Windows\nbody\n")
    dest, _ = documents.place_shared_document(src, "River", now=WHEN)
    assert dest.name == "river_20250411_a-room-with-two-windows.md"


def test_slug_is_safe_for_the_serve_route(house):
    src = _piece(house, "x.md", "# Odds & Ends: “as said” / café -- v2!\nbody\n")
    dest, _ = documents.place_shared_document(src, "River", now=WHEN)
    assert dest.name == "river_20250411_odds-ends-as-said-cafe-v2.md"
    assert all(c.isalnum() or c in "-_." for c in dest.name)


@pytest.mark.parametrize("body,name,who", [
    ("no heading here\njust words\n", "x.md", "River"),   # untitled markdown
    ("# Title\n", "x.txt", "River"),                       # not markdown
    ("# Title\n", "x.md", "Narrator"),                      # a character mask, not a bonded identity
    ("# Title\n", "x.md", None),                            # nobody
])
def test_everything_else_keeps_the_old_road(house, body, name, who):
    src = _piece(house, name, body)
    dest, copied = documents.place_shared_document(src, who, now=WHEN)
    assert copied is True
    prefix = (who or "unknown").lower()
    parts = dest.stem.split("_")
    assert parts[0] == prefix and len(parts) == 4   # {identity}_{date}_{time}_{hex}
    assert _rows(house) == []


def test_a_broken_ledger_never_costs_the_document(house):
    src = _piece(house, "draft.md", "# Lantern\nline\n")
    with patch("services.studio_ledger.append_made", side_effect=RuntimeError("disk")):
        dest, copied = documents.place_shared_document(src, "River", now=WHEN)
    assert copied is True and dest.exists()


# ─── The ledger must not speak for anyone ──────────────

def test_shared_from_outside_its_rooms_gets_a_name_but_no_receipt(house):
    # Someone else's chapter, another identity's study, a repo README: sharing is not making.
    src = _piece(house, "chapter.md", "# Part Four\nsomeone else's words\n", where="")
    dest, copied = documents.place_shared_document(src, "River", now=WHEN)
    assert copied is True and dest.name == "river_20250411_part-four.md"
    assert _rows(house) == []


def test_receipt_names_the_source_it_came_from(house):
    src = _piece(house, "draft.md", "# Lantern\nline\n")
    documents.place_shared_document(src, "River", now=WHEN)
    (row,) = _rows(house)
    assert row["made_from"] == [src.resolve().as_posix()]


def test_same_title_from_a_different_file_is_a_different_piece(house):
    morning = _piece(house, "morning.md", "# Notes\nthe river\n")
    evening = _piece(house, "evening.md", "# Notes\nthe lamp\n")
    a, _ = documents.place_shared_document(morning, "River", now=WHEN)
    b, copied = documents.place_shared_document(evening, "River", now=WHEN)
    assert a.name == "river_20250411_notes.md"
    assert copied is True and "_v2" not in b.name
    assert b.name.startswith("river_20250411_notes-") and b.name.endswith(".md")
    # and the evening piece still versions along its own line
    evening.write_text("# Notes\nthe lamp, lower\n", encoding="utf-8")
    b2, _ = documents.place_shared_document(evening, "River", now=WHEN)
    assert b2.name == b.stem + "_v2.md"
    # while the morning piece versions along its own
    morning.write_text("# Notes\nthe river, higher\n", encoding="utf-8")
    a2, _ = documents.place_shared_document(morning, "River", now=WHEN)
    assert a2.name == "river_20250411_notes_v2.md"


def test_a_file_of_unknown_origin_is_never_claimed_as_an_earlier_version(house):
    docs = house / "documents"
    docs.mkdir()
    (docs / "river_20250411_lantern.md").write_text("# Lantern\nfrom before the index\n", encoding="utf-8")
    src = _piece(house, "draft.md", "# Lantern\nnew\n")
    dest, _ = documents.place_shared_document(src, "River", now=WHEN)
    assert dest.name != "river_20250411_lantern_v2.md"
    assert dest.name.startswith("river_20250411_lantern-")


def test_the_source_index_is_not_in_the_served_folder(house):
    src = _piece(house, "draft.md", "# Lantern\nline\n")
    documents.place_shared_document(src, "River", now=WHEN)
    assert [p.name for p in (house / "documents").iterdir()] == ["river_20250411_lantern.md"]
    assert (house / "studio" / "shared_doc_sources.json").exists()


def test_real_making_is_an_allow_list(monkeypatch):
    # canvases/ is an archive the app writes, and a room's top level can hold
    # files the owner wrote by hand. Only named folders count as making, and in
    # the visual archive only an identity's creations/ folder counts.
    from config import (VAULT_CANVAS_DIRS, VAULT_CONVERSATION_DIRS, VAULT_MAKING_DIRS,
                        VAULT_VISUAL_ROOT, VAULT_WRITING_DIRS)
    for who in VAULT_CONVERSATION_DIRS:
        room = VAULT_CONVERSATION_DIRS[who].parent
        assert documents._own_making(who) == VAULT_MAKING_DIRS[who]
        assert documents._is_own_making(who, VAULT_WRITING_DIRS[who] / "poem.md") is True
        assert documents._is_own_making(who, VAULT_VISUAL_ROOT / who / "creations" / "a.png") is True
        assert documents._is_own_making(who, VAULT_VISUAL_ROOT / who / "20250101_0900_picture.png") is False  # the owner's picture
        assert documents._is_own_making(who, VAULT_CONVERSATION_DIRS[who] / "Chat - Oct 1.md") is False
        assert documents._is_own_making(who, VAULT_CANVAS_DIRS[who] / "canvas.md") is False
        assert documents._is_own_making(who, room / "notes_by_hand.md") is False   # the owner's file in the room
        assert documents._is_own_making(who, room / "old_room" / "x.md") is False
    # an identity may name its own hand-written folders (added in config.py)
    notebook = VAULT_CONVERSATION_DIRS["River"].with_name("notebook")
    assert documents._is_own_making("River", notebook / "2025-05-02_notes.md") is False
    monkeypatch.setitem(VAULT_MAKING_DIRS, "River", [*VAULT_MAKING_DIRS["River"], notebook])
    assert documents._is_own_making("River", notebook / "2025-05-02_notes.md") is True
    assert documents._own_making("Narrator") == []


# ─── Archived transcripts and canvases are not making ──────

def test_a_transcript_in_its_own_room_gets_a_name_but_no_receipt(house):
    # The app archives every chat under the identity's room; half of each one is the owner's words.
    src = _piece(house, "River - March 3, 2025.md",
                 "# River - March 3, 2025\n\n**Owner:** hello\n", where="room/conversations")
    dest, copied = documents.place_shared_document(src, "River", now=WHEN)
    assert copied is True and dest.name == "river_20250411_river-march-3-2025.md"
    assert _rows(house) == []


def test_a_canvas_the_house_archived_gets_a_name_but_no_receipt(house):
    # canvases/ is written by the app, and a canvas is often half the owner's words.
    src = _piece(house, "2025-02-14_Window-Study_7.md", "# A Study of the Window\nshared words\n",
                 where="room/canvases")
    dest, copied = documents.place_shared_document(src, "River", now=WHEN)
    assert copied is True and dest.name == "river_20250411_a-study-of-the-window.md"
    assert _rows(house) == []


def test_the_owners_file_in_the_room_gets_a_name_but_no_receipt(house):
    # A room's top level can hold files the owner wrote by hand.
    src = _piece(house, "notes_by_hand.md", "# Notes by Hand\na shopping list\n", where="room")
    dest, copied = documents.place_shared_document(src, "River", now=WHEN)
    assert copied is True and dest.name == "river_20250411_notes-by-hand.md"
    assert _rows(house) == []


def test_a_path_from_a_tool_result_is_not_a_share(house):
    # A Glob over an identity's notebook lists the file; nobody shared it, so no receipt.
    src = _piece(house, "draft.md", "# Lantern\nline\n")
    dest, copied = documents.place_shared_document(src, "River", now=WHEN, receipt=False)
    assert copied is True and dest.name == "river_20250411_lantern.md"
    assert _rows(house) == []
    # and listing it again still reuses the copy rather than making another
    again, copied = documents.place_shared_document(src, "River", now=WHEN, receipt=False)
    assert copied is False and again == dest


def test_the_tool_result_road_passes_no_receipt(house, tmp_path):
    from unittest.mock import patch as _patch
    from services import cli_text_utils
    from api import images as images_module
    src = _piece(house, "draft.md", "# Lantern\nline\n")
    seen = {}

    real = documents.place_shared_document  # the spy must call the real one, not itself

    def spy(source, identity, now=None, docs_dir=None, receipt=True):
        seen["receipt"] = receipt
        return real(source, identity, now=WHEN, docs_dir=docs_dir, receipt=receipt)

    with _patch.object(images_module, "ALLOWED_IMAGE_SOURCES", [tmp_path.resolve()]), \
         _patch.object(cli_text_utils, "DOCUMENTS_DIR", house / "documents"), \
         _patch("api.documents.place_shared_document", spy):
        docs = cli_text_utils._extract_document_paths(f"Found: {src}", identity="River")
    assert len(docs) == 1 and seen["receipt"] is False
    assert _rows(house) == []


@pytest.mark.parametrize("title,slug", [
    ("Éclair", "eclair"),
    ("Crème Brûlée", "creme-brulee"),
    ("Weiße Straße", "weisse-strasse"),
    ("Café -- v2", "cafe-v2"),
    ("Čapek's Garden", "capek-s-garden"),
])
def test_accents_fold_instead_of_vanishing(title, slug):
    assert documents.title_slug(title) == slug


@pytest.mark.parametrize("body", [
    "two lines of prose\nthen a heading\n\n# Notes\nbody\n",       # prose first
    "```bash\n# install deps\npip install x\n```\n",                # a bash comment
    "*an epigraph in italics*\n\n# The Real Title\n",                # epigraph first
])
def test_a_heading_that_is_not_the_first_real_line_is_not_a_title(house, body):
    src = _piece(house, "x.md", body)
    dest, _ = documents.place_shared_document(src, "River", now=WHEN)
    parts = dest.stem.split("_")
    assert parts[0] == "river" and len(parts) == 4   # untitled: the old road
    assert _rows(house) == []


@pytest.mark.parametrize("body", [
    "---\ntitle: x\ndate: 2025-04-01\n---\n\n# Éclair\nbody\n",   # closed front matter
    "<!-- a note\n   over two lines -->\n# Éclair\n",                # multi-line comment
    "<!-- one line -->\n\n---\n\n# Éclair\n",                      # comment then a rule
    "\ufeff# Éclair\nbody\n",                                       # PowerShell's BOM
    "---\n# Éclair\nbody\n---\nmore\n",                            # lone rule, rule below
    "---\ntitle: x\ntags:\n  - a\n  - b\n---\n# Éclair\n",          # list-shaped front matter
    "---\n---\n# Éclair\n",                                         # empty front matter
])
def test_front_matter_comments_and_rules_may_sit_above_the_title(house, body):
    src = _piece(house, "x.md", body)
    dest, _ = documents.place_shared_document(src, "River", now=WHEN)
    assert dest.name == "river_20250411_eclair.md"

