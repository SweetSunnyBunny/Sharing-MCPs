"""A wearable going quiet is a warn, never a down.

A band off the wrist, charging, or a sleeping phone app is not a broken part
of the app, so it must never turn the Hub's health headline red ("Something of
ours is down. Not yours to fix."), and the line on the owner's page speaks to
the owner, never about them. The words live in api/hub.py; this guard keeps a
later tidy from undoing them.

Everything outside the wrist is stubbed to healthy, so the only thing that can
move the overall is the band.
"""

import json
from datetime import datetime, timedelta, timezone

import pytest

import api.hub as hub


def _health_with_band_age(monkeypatch, tmp_path, hours):
    root = tmp_path / "house"
    (root / "api").mkdir(parents=True)
    (root / "data").mkdir()
    received = datetime.now(timezone.utc) - timedelta(hours=hours)
    (root / "data" / "wearable_vitals_latest.json").write_text(json.dumps({
        "heart_rate": 72.0, "battery": 80.0, "on_wrist": True,
        "received_at": received.isoformat(),
    }), encoding="utf-8")

    rituals = tmp_path / "rituals"
    rituals.mkdir()
    today = datetime.now().strftime("%Y-%m-%d")
    (rituals / "meds.json").write_text(json.dumps({today: {}}), encoding="utf-8")

    frame = tmp_path / "frame"
    frame.mkdir()
    (frame / "one.png").write_bytes(b"\x89PNG")

    # _collect_health finds the vitals file from the module's own __file__.
    monkeypatch.setattr(hub, "__file__", str(root / "api" / "hub.py"))
    monkeypatch.setattr(hub, "RITUALS_DIR", str(rituals))
    monkeypatch.setattr(hub, "_HEALTH_FRAME_DIR", str(frame))
    monkeypatch.setattr(hub, "_health_probe_url", lambda url, timeout=6.0: (True, "ok"))

    result = hub._collect_health()
    wrist = next(c for c in result["checks"] if c["name"] == "Your wrist")
    return result, wrist


def test_fresh_band_is_ok(monkeypatch, tmp_path):
    result, wrist = _health_with_band_age(monkeypatch, tmp_path, 0.1)
    assert wrist["status"] == "ok"
    assert result["overall"] != "down"


@pytest.mark.parametrize("hours", [1.25, 3, 30])
def test_quiet_band_warns_and_never_goes_red(monkeypatch, tmp_path, hours):
    result, wrist = _health_with_band_age(monkeypatch, tmp_path, hours)
    assert wrist["status"] == "warn"
    assert result["overall"] == "attention"
    assert result["counts"]["down"] == 0


@pytest.mark.parametrize("hours", [1.25, 3, 30])
def test_quiet_band_line_speaks_to_the_owner(monkeypatch, tmp_path, hours):
    _, wrist = _health_with_band_age(monkeypatch, tmp_path, hours)
    line = wrist["detail"]
    assert line.startswith("Quiet ")
    assert "band off" in line and "asleep" in line
    lowered = line.lower()
    # The line must never read as an internal note written about the owner.
    for never in ("do not read", "her state", "nothing reporting"):
        assert never not in lowered
    # No shouting: no all-capitals words on the page.
    assert not [w for w in line.split() if len(w) > 2 and w.isalpha() and w.isupper()]
