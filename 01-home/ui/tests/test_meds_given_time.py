"""The real time on the meds box, and an undo that undoes.

Ticking a dose can carry the time it was actually taken, so a late tick does
not record the wrong time and nobody has to edit meds.json by hand. These tests
pin how typed times are read and how the endpoint stores them.
"""

import asyncio
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from config import TIMEZONE
from services.hub_meds import resolve_given_time

TZ = ZoneInfo(TIMEZONE)
NOON = datetime(2026, 5, 12, 13, 10, tzinfo=TZ)


@pytest.mark.parametrize("text", ["07:15", "7:15", "7:15a", "7:15am", "7:15 AM", "7:15a.m."])
def test_morning_forms_all_land_at_quarter_past_seven_today(text):
    got = resolve_given_time(text, NOON)
    assert got == datetime(2026, 5, 12, 7, 15, tzinfo=TZ)


def test_picker_24h_evening_is_pm():
    got = resolve_given_time("19:40", datetime(2026, 5, 12, 20, 55, tzinfo=TZ))
    assert got == datetime(2026, 5, 12, 19, 40, tzinfo=TZ)


def test_time_not_yet_come_means_last_night():
    just_after_midnight = datetime(2026, 5, 13, 0, 20, tzinfo=TZ)
    got = resolve_given_time("11:05p", just_after_midnight)
    assert got == datetime(2026, 5, 12, 23, 5, tzinfo=TZ)


@pytest.mark.parametrize("text", ["", "   ", "soon", "25:00", "8"])
def test_unreadable_is_none_never_a_guess(text):
    assert resolve_given_time(text, NOON) is None


@pytest.fixture
def hub_with_tmp_meds(tmp_path, monkeypatch):
    import api.hub as hub

    meds = tmp_path / "meds.json"
    meds.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(hub, "MEDS_FILE", meds)
    monkeypatch.setattr(hub, "_remote_hub_enabled", lambda: False)

    async def _no_timeline(**_kwargs):
        return None

    monkeypatch.setattr(hub, "_record_hub_timeline", _no_timeline)
    monkeypatch.setattr(hub, "_now_local", lambda: NOON)
    return hub, meds


def test_endpoint_logs_the_given_time_and_says_who(hub_with_tmp_meds):
    hub, meds = hub_with_tmp_meds
    out = asyncio.run(hub.toggle_med("am", hub.MedBody(time="07:15")))
    assert out["ok"] is True
    entry = json.loads(meds.read_text(encoding="utf-8"))["2026-05-12"]["am"]
    assert entry["taken"] is True
    assert entry["time"] == "7:15a"
    assert entry["taken_at"].startswith("2026-05-12T07:15:00")
    assert "by hand" in entry["logged_by"]


def test_bare_tap_still_means_now(hub_with_tmp_meds):
    hub, meds = hub_with_tmp_meds
    asyncio.run(hub.toggle_med("pm", None))
    entry = json.loads(meds.read_text(encoding="utf-8"))["2026-05-12"]["pm"]
    assert entry["time"] == "1:10p"
    assert "logged_by" not in entry


def test_undo_clears_instead_of_restamping(hub_with_tmp_meds):
    hub, meds = hub_with_tmp_meds
    asyncio.run(hub.toggle_med("am", hub.MedBody(time="07:15")))
    asyncio.run(hub.toggle_med("am", hub.MedBody(undo=True)))
    entry = json.loads(meds.read_text(encoding="utf-8"))["2026-05-12"]["am"]
    assert entry["taken"] is False


def test_bad_time_is_refused(hub_with_tmp_meds):
    hub, meds = hub_with_tmp_meds
    out = asyncio.run(hub.toggle_med("am", hub.MedBody(time="whenever")))
    assert getattr(out, "status_code", None) == 400
    assert json.loads(meds.read_text(encoding="utf-8")) == {}
