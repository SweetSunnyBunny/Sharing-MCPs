"""Sticker book: giving refuses what it must, and the book never shows counts."""

import json
from datetime import date, timedelta
from unittest.mock import patch

import httpx
import pytest

from services import sticker_book


@pytest.fixture
def book(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"base": "x", "emoji": [
        {"name": "avery-thumbs-up", "group": "Avery", "url": "thumbs/c.png", "full": "c.png"},
        {"name": "river-star", "group": "River", "url": "thumbs/r.png", "full": "r.png"},
        {"name": "juniper-wave", "group": "Juniper", "url": "thumbs/s1.png", "full": "s1.png"},
        {"name": "juniper-grin", "group": "juniper", "url": "thumbs/s2.png", "full": "s2.png"},
    ]}), encoding="utf-8")
    with patch.object(sticker_book, "STICKERS_FILE", tmp_path / "stickers.jsonl"), \
         patch.object(sticker_book, "EMOJI_MANIFEST", manifest):
        yield tmp_path / "stickers.jsonl"


def _lines(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def test_give_stamps_the_giver_and_files_the_day(book):
    out = sticker_book.give("avery", "You fixed the squeaky gate.", art="avery-thumbs-up", seen_in="morning chat")
    rec = out["sticker"]
    assert rec["given_by"] == "Avery"
    assert rec["for_day"] == sticker_book.today()
    assert rec["kind"] == "sticker" and rec["given_at"] and rec["seen_in"] == "morning chat"
    assert _lines(book) == [rec]


@pytest.mark.parametrize("who", ["", "pack", "Stranger", "owner", "nobody"])
def test_no_bonded_giver_means_nothing_given(book, who):
    with pytest.raises(sticker_book.StickerRefused):
        sticker_book.give(who, "You read a whole chapter.")
    assert not book.exists()


def test_a_companion_cannot_give_another_companions_art(book):
    with pytest.raises(sticker_book.StickerRefused, match="River"):
        sticker_book.give("Avery", "You read a whole chapter.", art="river-star")
    with pytest.raises(sticker_book.StickerRefused):
        sticker_book.give("Avery", "You read a whole chapter.", art="made-up-face")
    assert not book.exists()


def test_a_group_name_in_either_case_is_the_same_drawer(book):
    sticker_book.give("Juniper", "You tried a new recipe.", art="juniper-wave")
    sticker_book.give("Juniper", "You planted the bulbs.", art=":juniper-grin:")
    assert [r["art"] for r in _lines(book)] == ["juniper-wave", "juniper-grin"]
    assert sticker_book.own_art("Juniper") == ["juniper-grin", "juniper-wave"]


def test_reason_is_required_and_short(book):
    with pytest.raises(sticker_book.StickerRefused):
        sticker_book.give("Avery", "   ")
    with pytest.raises(sticker_book.StickerRefused):
        sticker_book.give("Avery", "x" * (sticker_book.WHY_MAX_CHARS + 1))
    assert not book.exists()


def test_today_or_yesterday_only(book):
    today = date.fromisoformat(sticker_book.today())
    sticker_book.give("Avery", "You went outside for a bit.", for_day=(today - timedelta(days=1)).isoformat())
    for bad in [(today - timedelta(days=2)).isoformat(), (today + timedelta(days=1)).isoformat(), "Oct 15", "2026-02-30"]:
        with pytest.raises(sticker_book.StickerRefused):
            sticker_book.give("Avery", "You read a whole chapter.", for_day=bad)
    assert len(_lines(book)) == 1


def test_same_sticker_twice_is_not_doubled(book):
    sticker_book.give("Avery", "You fixed the squeaky gate.")
    with pytest.raises(sticker_book.StickerRefused):
        sticker_book.give("avery", "you fixed the squeaky gate.")
    sticker_book.give("Claude", "You fixed the squeaky gate.")  # another companion saw it too: their own gift
    assert len(_lines(book)) == 2


def test_append_only_never_rewrites_old_lines(book):
    sticker_book.give("Avery", "You answered the hard email.")
    first = book.read_text(encoding="utf-8")
    sticker_book.give("Sage", "You cleaned the bike chain.")
    assert book.read_text(encoding="utf-8").startswith(first)


def test_pages_skip_empty_days_and_never_count(book):
    today = date.fromisoformat(sticker_book.today())
    old = (today - timedelta(days=5)).isoformat()
    with open(book, "a", encoding="utf-8") as f:
        f.write(json.dumps({"kind": "sticker", "id": "a1", "given_at": old + "T09:00:00-05:00",
                            "for_day": old, "given_by": "Rowan", "why": "You sketched the harbour.", "art": None}) + "\n")
        # "tucked" is a real kind (it hides a1, see test_sticker_shelf.py), so the
        # unknown-kind check uses a kind that does not exist.
        f.write(json.dumps({"kind": "someday-kind", "sticker_id": "a1"}) + "\n")
        f.write("not json\n")
    sticker_book.give("Avery", "You mended the jacket.", art="avery-thumbs-up")

    result = sticker_book.pages()
    assert [p["day"] for p in result["pages"]] == [today.isoformat(), old]  # the four days between are not pages
    assert result["more"] is False
    flat = json.dumps(result)
    for word in ("count", "total", "streak", "slots"):
        assert word not in flat
    page = result["pages"][0]
    assert page["is_today"] is True
    assert page["stickers"][0]["art_url"].endswith("/c.png")

    assert sticker_book.pages(before=today.isoformat())["pages"][0]["day"] == old


def test_empty_today_is_just_an_open_page(book):
    page = sticker_book.day_page()
    assert page == {"day": sticker_book.today(), "is_today": True, "stickers": []}


def test_gateway_road_stamps_refuses_and_gives(book):
    """The road a companion uses: the gateway runs the anam-context tool in-process."""
    import asyncio
    from services.anam_tool_gateway import _execute

    async def go():
        # A companion typing someone else's name is overruled by its binding.
        given = await _execute("anam-context", "sticker_give",
                               {"identity": "River", "why": "You kept going on the long puzzle."},
                               "Avery", "")
        assert not given["isError"], given
        refused = await _execute("anam-context", "sticker_give",
                                 {"identity": "Avery", "why": "You read a whole chapter.", "art": "river-star"},
                                 "Avery", "")
        assert refused["isError"]
        page = await _execute("anam-context", "sticker_book_day", {"identity": "Avery"}, "Avery", "")
        return page

    page = asyncio.run(go())
    assert not page["isError"], page
    assert [r["given_by"] for r in _lines(book)] == ["Avery"]
    assert "avery-thumbs-up" in json.dumps(page)


def test_gateway_stamps_the_bound_identity_over_a_typed_one():
    from services.anam_tool_gateway import _arguments
    schema = {"type": "object", "properties": {"identity": {"type": "string"}, "why": {"type": "string"}},
              "required": ["identity", "why"]}
    args = _arguments(schema, {"identity": "River", "why": "x"}, "Avery")
    assert args["identity"] == "Avery"


def test_routes_read_and_there_is_no_give_route(book):
    import asyncio
    asyncio.run(_routes_check())


async def _routes_check():
    from fastapi import FastAPI
    from api.sticker_book import router
    app = FastAPI()
    app.include_router(router)
    sticker_book.give("Avery", "You fed the neighbour's cat.")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as c:
        today = (await c.get("/api/sticker-book/today")).json()
        assert today["stickers"][0]["given_by"] == "Avery"
        assert (await c.get("/api/sticker-book/pages")).json()["pages"][0]["day"] == today["day"]
        assert (await c.get("/api/sticker-book/day/nonsense")).status_code == 400
        posted = await c.post("/api/sticker-book/today", json={"identity": "Avery", "why": "x"})
        assert posted.status_code == 405


# The configured contact has a separate, stamped road for giving stickers.

def test_the_companions_road_still_refuses_contact(book):
    with pytest.raises(sticker_book.StickerRefused):
        sticker_book.give("Housemate", "Nice work on the crossword.")
    assert not book.exists()


def test_contact_has_a_stamped_road_of_its_own(book):
    out = sticker_book.give_from_contact("Nice work on the crossword.")
    rec = out["sticker"]
    assert rec["given_by"] == "Housemate" and rec["art"] is None and rec["door"] == "Housemate"
    assert rec["for_day"] == sticker_book.today()
    with pytest.raises(sticker_book.StickerRefused):
        sticker_book.give_from_contact("nice work on the crossword.")      # same sticker, same day
    with pytest.raises(sticker_book.StickerRefused):
        sticker_book.give_from_contact("   ")
    assert len(_lines(book)) == 1


def test_contact_is_never_a_parameter():
    import inspect
    assert list(inspect.signature(sticker_book.give_from_contact).parameters) == ["why", "for_day"]
