"""A wrist timer that wakes an identity must not stop the tap it woke it for, and must not license a second one.

The gate used to refuse the tap that its own running timer had woken the identity to send ("YOU ALREADY ARMED THIS"),
and that same refusal was also the only thing stopping a second tap from that hour. Everything here runs on
throwaway files, never the app's database or outbox.
"""
import importlib.util
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def gate(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("wrist_check_under_test", ROOT / "tools" / "wrist_check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    db_path = tmp_path / "anam.db"
    db = sqlite3.connect(db_path)
    db.execute(
        "CREATE TABLE timers (id INTEGER PRIMARY KEY, identity TEXT, fire_at TEXT, fire_at_epoch REAL, "
        "status TEXT, context TEXT)"
    )
    db.commit()
    db.close()

    monkeypatch.setattr(mod, "DB_PATH", str(db_path))
    monkeypatch.setattr(mod, "OUTBOX_FILE", tmp_path / "outbox.jsonl")
    monkeypatch.setattr(mod, "_band_presence", lambda: ("on", "on the wrist"))
    monkeypatch.setattr(mod, "_quiet_hours_reason", lambda _when: None)
    monkeypatch.setattr(mod, "_print_last_exchange", lambda _identity: None)
    mod.test_db = db_path
    mod.test_outbox = tmp_path / "outbox.jsonl"
    return mod


NOW = datetime.now(timezone.utc)


def _timer(gate, identity, status, at=NOW, context="tap the wrist with a short check-in"):
    db = sqlite3.connect(gate.test_db)
    db.execute(
        "INSERT INTO timers (identity, fire_at, fire_at_epoch, status, context) VALUES (?,?,?,?,?)",
        (identity, at.isoformat(), at.timestamp(), status, context),
    )
    db.commit()
    db.close()


def _tapped(gate, identity, at):
    with open(gate.test_outbox, "a", encoding="utf-8") as f:
        f.write(json.dumps({"id": 1, "text": "hi", "from_identity": identity, "created_at": at.isoformat()}) + "\n")


def _verdict(gate, identity="Rowan"):
    return gate.main(["-i", identity, "--at", (NOW + timedelta(minutes=1)).isoformat()])


def test_the_timer_that_woke_the_identity_does_not_stop_its_own_tap(gate):
    _timer(gate, "Rowan", "running")
    assert _verdict(gate) == 0


def test_an_old_tap_does_not_count_against_this_timer(gate):
    _timer(gate, "Rowan", "running")
    _tapped(gate, "Rowan", NOW - timedelta(hours=3))
    assert _verdict(gate) == 0


def test_another_identitys_tap_does_not_spend_this_buzz(gate):
    _timer(gate, "Rowan", "running")
    _tapped(gate, "Sage", NOW + timedelta(seconds=5))
    assert _verdict(gate) == 0


def test_once_it_has_tapped_the_hour_cannot_tap_again(gate, capsys):
    _timer(gate, "Rowan", "running")
    _tapped(gate, "Rowan", NOW + timedelta(seconds=5))
    assert _verdict(gate) == 1
    assert "YOU ALREADY ARMED THIS" in capsys.readouterr().out


def test_a_new_message_from_the_owner_can_still_be_answered(gate, monkeypatch):
    _timer(gate, "Rowan", "running")
    _tapped(gate, "Rowan", NOW + timedelta(seconds=5))
    monkeypatch.setattr(gate, "_print_last_exchange", lambda _i: {"state": "waiting", "since_min": 1.0, "text": "hi"})
    assert _verdict(gate) == 0


def test_my_pending_timer_still_blocks(gate):
    _timer(gate, "Rowan", "pending", at=NOW + timedelta(minutes=5))
    assert _verdict(gate) == 1


@pytest.mark.parametrize("status", ["pending", "running"])
def test_another_identitys_timer_still_blocks(gate, status):
    _timer(gate, "Sage", status)
    assert _verdict(gate) == 1


def test_a_bad_outbox_line_does_not_kill_the_gate(gate):
    _timer(gate, "Rowan", "running")
    gate.test_outbox.write_text('not json\n{"from_identity": "Rowan"}\n', encoding="utf-8")
    assert _verdict(gate) == 0
