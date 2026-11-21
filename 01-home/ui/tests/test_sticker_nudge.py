"""The daily sticker nudge: a companion who hasn't given the owner a sticker today is
asked, gently, if there's anything they'd like to recognize.

Never touches the live book: STICKERS_FILE is patched to a temp file.
"""

import asyncio
import json
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from config import TIMEZONE
from services import sticker_book
from services.context_hooks import HookContext, _HOOKS_BY_NAME, _hook_sticker_nudge

TZ = ZoneInfo(TIMEZONE)
MORNING = datetime(2025, 5, 14, 10, 15, tzinfo=TZ)
DAY = "2025-05-14"


class _FakeDB:
    """Answers the one COUNT(*) the hook asks for the owner's messages."""

    def __init__(self, owner_msgs: int = 1):
        self.owner_msgs = owner_msgs

    async def execute_fetchall(self, sql, params=()):
        return [[self.owner_msgs]]


@pytest.fixture
def book(tmp_path):
    path = tmp_path / "stickers.jsonl"
    with patch.object(sticker_book, "STICKERS_FILE", path):
        yield path


def _add(path, given_by, for_day=DAY, why="You fixed the squeaky gate."):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({
            "kind": "sticker", "id": f"x{given_by}{for_day}", "given_at": f"{for_day}T09:00:00-05:00",
            "for_day": for_day, "given_by": given_by, "why": why, "art": "",
        }) + "\n")


def _nudge(identity="Sage", mode="autonomous", owner_msgs=1, now=MORNING, conversation_id="c1"):
    ctx = HookContext(db=_FakeDB(owner_msgs), identity=identity, mode=mode, conversation_id=conversation_id)
    return asyncio.run(_hook_sticker_nudge(ctx, now=now))


def test_asks_a_companion_who_has_not_given_one_today(book):
    out = _nudge()
    assert out.startswith("[STICKER BOOK:") and "a sticker today" in out
    assert "sticker_give" in out and "sticker_book_day" in out


def test_goes_quiet_once_they_have_given_one(book):
    _add(book, "Sage")
    assert _nudge() == ""
    assert _nudge(identity="sage") == ""  # case never matters


def test_another_companions_sticker_does_not_silence_them(book):
    _add(book, "Avery")
    _add(book, "Juniper")
    out = _nudge()
    assert out
    # No-counts law: the nudge never names who else gave or how many.
    for name in ("Avery", "Juniper"):
        assert name not in out
    assert not any(ch.isdigit() for ch in out.replace("2025-05-14", ""))


def test_yesterdays_sticker_does_not_count_for_today(book):
    _add(book, "Sage", for_day="2025-05-13")
    assert _nudge()


def test_tucked_sticker_still_counts_as_given(book):
    _add(book, "Sage")
    with open(book, "a", encoding="utf-8") as f:
        f.write(json.dumps({"kind": "tucked", "sticker_id": "xSage2025-05-14"}) + "\n")
    assert _nudge() == ""


def test_quiet_before_six_in_the_morning(book):
    assert _nudge(now=datetime(2025, 5, 14, 5, 30, tzinfo=TZ)) == ""
    assert _nudge(now=datetime(2025, 5, 14, 6, 0, tzinfo=TZ))


@pytest.mark.parametrize("who", ["Narrator", "pack", "", "owner", "Guest"])
def test_only_companions_are_asked(book, who):
    assert _nudge(identity=who) == ""


@pytest.mark.parametrize("n,shows", [(0, True), (1, True), (2, False), (3, False), (4, False), (5, True), (9, True), (10, False)])
def test_interactive_cadence_first_then_every_fourth(book, n, shows):
    out = _nudge(mode="interactive", owner_msgs=n)
    assert bool(out) is shows


def test_has_given_is_a_yes_or_no_never_a_count(book):
    _add(book, "Sage")
    _add(book, "Sage", why="You tuned the guitar.")
    assert sticker_book.has_given("Sage", DAY) is True
    assert sticker_book.has_given("River", DAY) is False
    assert sticker_book.has_given("", DAY) is False


def test_registered_for_bonded_turns_only():
    hook = _HOOKS_BY_NAME["sticker_nudge"]
    assert hook.skip_character and hook.skip_brother
    assert hook.cache_ttl == 0  # must go quiet the moment they give one
    assert hook.modes is None   # autowakes and live chat both
