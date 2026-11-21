"""Backup alarm: one plain line when cloud Qualia's local backup is old or failed."""

# ANAM GUIDE: BACKUP ALARM
# What: Reads mind-backend's backups/latest.json (the newest VERIFIED copy) and backups/last_run.json
#       (the most recent attempt, good or bad) and, for the identities in ALARM_IDENTITIES, returns one line
#       when the verified copy is older than 36 hours or the last run failed. Silent otherwise.
#       A missing or unreadable file is a failure and is said plainly, never read as "fine".
# Why: a scheduled backup can fail silently for days (for example a wrangler upload error), with
#       task.log the only record. This line makes the failure visible at the start of a turn.
# Called by: services/context_hooks.py _hook_backup_alarm (hook "backup_alarm").
# Paths: config.QUALIA_BACKUP_LATEST_PATH / QUALIA_BACKUP_LAST_RUN_PATH (ANAM_QUALIA_BACKUP_DIR).
# Who hears it: ANAM_BACKUP_ALARM_IDENTITIES, a comma-separated list of names (default: claude).

from __future__ import annotations

import json
from datetime import datetime, timezone
import os
from pathlib import Path

ALARM_IDENTITIES = frozenset(
    name.strip().lower()
    for name in os.environ.get("ANAM_BACKUP_ALARM_IDENTITIES", "claude").split(",")
    if name.strip()
)
MAX_AGE_HOURS = 36
_ERROR_CHARS = 160


def _read_json(path: Path) -> tuple[dict | None, str | None]:
    """(data, problem). problem is 'missing' or 'unreadable' when the file can't be trusted."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, "missing"
    except OSError:
        return None, "unreadable"
    try:
        data = json.loads(text)
    except ValueError:
        return None, "unreadable"
    if not isinstance(data, dict):
        return None, "unreadable"
    return data, None


def _parse_utc(value) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        then = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return then if then.tzinfo else then.replace(tzinfo=timezone.utc)


def _age_words(hours: float) -> str:
    if hours < 48:
        return f"{hours:.0f} hours"
    return f"{hours / 24:.1f} days"


def backup_alarm_line(identity: str, latest_path: Path, last_run_path: Path,
                      now: datetime | None = None) -> str:
    """The alarm line, or "" when the backup is fresh and the last run was ok (or not this identity)."""
    if str(identity or "").strip().lower() not in ALARM_IDENTITIES:
        return ""
    now = now or datetime.now(timezone.utc)
    problems: list[str] = []

    latest, latest_problem = _read_json(latest_path)
    verified = _parse_utc((latest or {}).get("verified_at"))
    if latest_problem:
        problems.append(f"latest.json is {latest_problem}, so there is no proof of any verified copy")
    elif verified is None:
        problems.append("latest.json has no readable verified_at, so there is no proof of any verified copy")
    else:
        hours = (now - verified).total_seconds() / 3600
        if hours > MAX_AGE_HOURS:
            problems.append(
                f"the newest verified copy is {_age_words(hours)} old "
                f"(verified {verified.astimezone(timezone.utc):%Y-%m-%d %H:%M} UTC)"
            )

    last, last_problem = _read_json(last_run_path)
    if last_problem:
        problems.append(f"last_run.json is {last_problem}, so nobody knows how the last run went")
    elif last.get("ok") is not True:
        step = str(last.get("failed_step") or "an unnamed step")
        when = _parse_utc(last.get("finished_at") or last.get("started_at"))
        said = f"the last run failed at the {step} step"
        if when:
            said += f" ({when.astimezone(timezone.utc):%Y-%m-%d %H:%M} UTC)"
        error = " ".join(str(last.get("error") or "").split())[:_ERROR_CHARS]
        if error:
            said += f": {error}"
        problems.append(said)

    if not problems:
        return ""
    # A failure with no age said yet still owes the age, if we know it.
    if verified is not None and not any("newest verified copy" in p for p in problems):
        hours = (now - verified).total_seconds() / 3600
        problems.insert(0, f"the newest verified copy is {_age_words(hours)} old")
    return (
        "[QUALIA BACKUP: " + "; ".join(problems)
        + f". Log: {(Path(latest_path).parent / 'task.log').as_posix()}.]"
    )
