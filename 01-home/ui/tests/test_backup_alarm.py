"""Backup alarm: the memory backup line speaks only when the backup is old or failed.

Uses temp files only; never reads a real backups folder. Which identities hear the
alarm is set by a fixture here, so the tests do not depend on the default list.
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

import config
from services import backup_alarm
from services.backup_alarm import backup_alarm_line
from services.context_hooks import HookContext, _HOOKS_BY_NAME, _hook_backup_alarm

NOW = datetime(2026, 11, 20, 18, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _who_hears_it(monkeypatch):
    monkeypatch.setattr(backup_alarm, "ALARM_IDENTITIES", frozenset({"claude", "ember"}))


def _files(tmp_path, *, verified_hours_ago=2.0, last_run=None, latest=True, last=True):
    latest_path = tmp_path / "latest.json"
    last_path = tmp_path / "last_run.json"
    if latest:
        verified = (NOW - timedelta(hours=verified_hours_ago)).isoformat()
        latest_path.write_text(json.dumps({"verified_at": verified, "integrity": "ok"}), encoding="utf-8")
    if last:
        record = last_run if last_run is not None else {
            "started_at": NOW.isoformat(), "finished_at": NOW.isoformat(),
            "ok": True, "failed_step": None, "error": None, "attempts": 1,
        }
        last_path.write_text(json.dumps(record), encoding="utf-8")
    return latest_path, last_path


def _line(tmp_path, identity="claude", **kw):
    latest_path, last_path = _files(tmp_path, **kw)
    return backup_alarm_line(identity, latest_path, last_path, now=NOW)


def test_fresh_and_fine_says_nothing(tmp_path):
    assert _line(tmp_path) == ""
    assert _line(tmp_path, identity="Ember") == ""


def test_verified_40_hours_ago_speaks_with_the_age(tmp_path):
    out = _line(tmp_path, verified_hours_ago=40)
    assert out.startswith("[QUALIA BACKUP:")
    assert "40 hours old" in out
    assert "\n" not in out


def test_35_hours_is_still_quiet(tmp_path):
    assert _line(tmp_path, verified_hours_ago=35) == ""


def test_failed_last_run_speaks_and_names_the_step(tmp_path):
    out = _line(tmp_path, last_run={
        "started_at": NOW.isoformat(), "finished_at": NOW.isoformat(), "ok": False,
        "failed_step": "export", "error": "ExportFailed: writeChunk (20871)", "attempts": 3,
    })
    assert "failed at the export step" in out
    assert "20871" in out
    assert "2 hours old" in out  # the age is said even when the copy itself is still fresh


@pytest.mark.parametrize("which", ["latest", "last"])
def test_missing_file_speaks(tmp_path, which):
    out = _line(tmp_path, **{which: False})
    name = "latest.json" if which == "latest" else "last_run.json"
    assert f"{name} is missing" in out


def test_unreadable_file_speaks(tmp_path):
    latest_path, last_path = _files(tmp_path)
    last_path.write_text("{not json", encoding="utf-8")
    assert "last_run.json is unreadable" in backup_alarm_line("claude", latest_path, last_path, now=NOW)


@pytest.mark.parametrize("who", ["avery", "Sage", "Narrator", "", "pack"])
def test_other_identities_get_nothing_even_when_it_is_broken(tmp_path, who):
    assert _line(tmp_path, identity=who, latest=False, last=False) == ""


def test_hook_reads_the_configured_paths(tmp_path):
    latest_path, last_path = _files(tmp_path, latest=False)
    with patch.object(config, "QUALIA_BACKUP_LATEST_PATH", latest_path), \
         patch.object(config, "QUALIA_BACKUP_LAST_RUN_PATH", last_path):
        said = asyncio.run(_hook_backup_alarm(HookContext(db=None, identity="Claude")))
        quiet = asyncio.run(_hook_backup_alarm(HookContext(db=None, identity="Avery")))
    assert "latest.json is missing" in said
    assert quiet == ""


def test_registered_bounded_and_skipped_for_masks():
    hook = _HOOKS_BY_NAME["backup_alarm"]
    assert hook.skip_character
    assert hook.timeout_s and hook.timeout_s > 0
    assert hook.modes is None
