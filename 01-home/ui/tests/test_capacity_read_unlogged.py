"""The capacity read must not call an empty log a bright day.

With nothing logged yet, the day's score was zero, and zero was read as BRIGHT, so any identity
that woke before the day's first log was told there was plenty of energy to match.
"""
import asyncio

import services.context_hooks as ch


def _read(monkeypatch, state, rain=(False, "")):
    monkeypatch.setattr(ch, "_build_today_state", lambda now: state)
    # The public copy only asks the weather when weather sensitivity is turned on.
    monkeypatch.setenv("ANAM_WEATHER_SENSITIVITY", "1")

    async def fake_rain():
        return rain

    monkeypatch.setattr(ch, "_weather_sensitivity_risk", fake_rain)
    return asyncio.run(ch._hook_spoons_forecast(None))


def test_nothing_logged_is_not_bright(monkeypatch):
    out = _read(monkeypatch, {})
    assert "BRIGHT" not in out
    assert "room today" not in out
    assert "nothing logged yet today" in out


def test_nothing_logged_says_it_knows_nothing_either_way(monkeypatch):
    out = _read(monkeypatch, {})
    assert "capacity read: NOT LOGGED YET" in out
    assert "good day" in out  # warns against reading the empty log as one


def test_rain_alone_does_not_invent_a_steady_day(monkeypatch):
    out = _read(monkeypatch, {}, rain=(True, "rain coming"))
    assert "capacity read: NOT LOGGED YET" in out
    assert "rain coming" in out  # the sky is real data, so it stays in the read


def test_a_real_good_log_is_still_bright(monkeypatch):
    out = _read(monkeypatch, {"spoons": 12, "pain": "none", "energy": "good",
                              "wellness": {"sleep_hours": 8}})
    assert "capacity read: BRIGHT" in out


def test_a_logged_none_for_pain_alone_counts_as_logged(monkeypatch):
    out = _read(monkeypatch, {"pain": "none"})
    assert "capacity read: BRIGHT" in out


def test_a_real_hard_log_is_still_tender(monkeypatch):
    out = _read(monkeypatch, {"spoons": 2, "pain": "bad", "energy": "crashed"})
    assert "capacity read: TENDER" in out
