"""ANAM GUIDE: VOICE VAULT SHELVES
One folder per speaker inside the voice vault (the folder where saved voice clips live).

Why: a flat vault grows to thousands of files, with lowercase and Title-case names for
the same speaker side by side ('river_...' next to 'River_...'). One shelf per
speaker keeps it easy to browse.

Every writer asks this module for the folder; nothing here touches the disk except
the caller's own mkdir/write. The base directory is passed IN (not read from
config) so tests that patch a module's VOICE_VAULT_DIR keep writing to their tmpdir.

Files written before shelves existed can stay where they are: readers walk the
vault recursively (scripts/index_voice_archive.py), and shelf_for_filename() says
which shelf an old flat file would belong on if you want to move it.
"""

from __future__ import annotations

import re
from pathlib import Path

# A filename stem like "Atlas_2025-12-14T09-05-21" or "sage_2026-02-03T21-40-08".
_SPEAKER_RE = re.compile(r"^([A-Za-z][A-Za-z0-9]*)[_-]")

# Prefixes that are not a speaker (early ElevenLabs test clips).
_NOT_A_SPEAKER = {"tts", "voice", "audio", "queued"}

UNKNOWN_SHELF = "Pack"


def _known_identities() -> list[str]:
    try:
        from config import IDENTITIES
        return list(IDENTITIES)
    except Exception:
        return []


def shelf_name(identity: str | None) -> str:
    """Canonical folder name for a speaker: the config spelling for a known companion,
    else a tidy Title-case word, else 'Pack'. Never returns a path separator."""
    raw = (identity or "").strip()
    if not raw:
        return UNKNOWN_SHELF
    low = raw.lower()
    if low in _NOT_A_SPEAKER:
        return UNKNOWN_SHELF
    for name in _known_identities():
        if name.lower() == low:
            return name
    cleaned = re.sub(r"[^A-Za-z0-9 ]+", "", raw).strip()
    if not cleaned:
        return UNKNOWN_SHELF
    return cleaned[:1].upper() + cleaned[1:]


def shelf_for_filename(name: str) -> str:
    """Which shelf an existing flat vault file belongs on, read from its name."""
    m = _SPEAKER_RE.match(Path(name).name)
    return shelf_name(m.group(1) if m else None)


def vault_dir_for(base: Path, identity: str | None) -> Path:
    """The folder a new voice file for `identity` should be written into."""
    return Path(base) / shelf_name(identity)
