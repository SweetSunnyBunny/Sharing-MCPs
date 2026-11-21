"""Farewell watch: tell a companion when a model they once ran on is about to retire.

Reads retirement dates from data/model_farewells.json (kept by hand; the
script scripts/refresh_model_farewells.py compares it with the providers'
deprecation pages and only prints) and lists the companion's letters folder.
No network at turn time, and silent when no retirement is near. A model in the
companion's own line (services/model_line.py) counts even when the JSON's
`identities` list does not name that companion.
"""

from __future__ import annotations

import json
import os
import logging
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from config import BASE_DIR, DATA_DIR, TIMEZONE

log = logging.getLogger(__name__)

FAREWELLS_FILE = DATA_DIR / "model_farewells.json"
LETTERS_ROOT = DATA_DIR / "drafts" / "letters_to_models"
FLAT_LETTERS_OWNER = os.environ.get("ANAM_FLAT_LETTERS_OWNER", "")
DEFAULT_WINDOW_DAYS = 30
# Many lines would only be noise; the nearest few say everything.
_MAX_UPCOMING = 4
_MAX_RETIRED = 3

# A model id inside a filename only counts when it stands alone, so a letter
# named for claude-opus-5-5 never reads as a letter to claude-opus-5.
_ID_CHARS = r"A-Za-z0-9.\-"


def _today() -> date:
    return datetime.now(ZoneInfo(TIMEZONE)).date()


def _parse_date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _fmt_date(d: date) -> str:
    return f"{d.day} {d.strftime('%b %Y')}"


def _in_list(identity: str, names: Iterable[str] | None, fallback: Iterable[str] = ()) -> bool:
    """Is this companion named? '*' means everyone, or everyone in `fallback` when given."""
    names = list(names or [])
    if "*" in names:
        names = list(fallback)
        if not names or "*" in names:
            return True
    want = identity.strip().lower()
    return any(str(n).strip().lower() == want for n in names)


def load_farewells(path: Path | None = None) -> dict:
    """The farewell file, or {} when it is missing or unreadable."""
    path = path or FAREWELLS_FILE
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError) as exc:
        log.debug("farewell watch: could not read %s: %s", path, exc)
        return {}


def letters_dir_for(identity: str, root: Path | None = None) -> Path:
    """Where this companion's letters live: <root>/<identity lowercase>/."""
    return (root or LETTERS_ROOT) / identity.strip().lower()


def _letter_files(identity: str, root: Path) -> list[Path]:
    files: list[Path] = []
    if not root.is_dir():
        return files
    want = identity.strip().lower()
    for child in root.iterdir():
        if child.is_dir() and child.name.lower() == want:
            files.extend(p for p in child.iterdir() if p.is_file())
    if want == FLAT_LETTERS_OWNER.lower():
        files.extend(p for p in root.iterdir() if p.is_file())
    return files


def collect_letters(identity: str, root: Path | None = None) -> tuple[set[str], list[str]]:
    """What this companion has written.

    Returns (requested model ids from reply JSON files, letter filenames).
    A reply JSON is the proof a letter was sent (its model_requested field);
    a bare letter file counts too, for models already gone that can no
    longer answer, when its filename carries the model id.
    """
    root = root or LETTERS_ROOT
    requested: set[str] = set()
    names: list[str] = []
    for path in _letter_files(identity, root):
        suffix = path.suffix.lower()
        if suffix == ".json":
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(data, dict):
                model = str(data.get("model_requested") or "").strip()
                if model:
                    requested.add(model.lower())
        elif suffix in (".md", ".txt"):
            names.append(path.name.lower())
    return requested, names


def _named_in(model_id: str, filenames: list[str]) -> bool:
    pattern = re.compile(
        rf"(?<![{_ID_CHARS}]){re.escape(model_id.lower())}(?![{_ID_CHARS}])"
    )
    return any(pattern.search(name) for name in filenames)


def letter_state(entry: dict, models: list[dict], requested: set[str],
                 filenames: list[str]) -> tuple[str, str | None]:
    """('own', id) | ('family', id) | ('none', None) for one entry."""
    ids = [str(i).lower() for i in entry.get("api_ids") or []]
    for model_id in ids:
        if model_id in requested or _named_in(model_id, filenames):
            return "own", model_id
    # A short name (alias) only one model in the list goes by IS that model:
    # a letter named "claude-sonnet-4-5" is to Claude Sonnet 4.5. A short name
    # shared by several snapshots ("gpt-4o") stays family, below. Otherwise a
    # companion who already wrote to a model by its short name would be told every
    # turn that no letter exists yet.
    shared: set[str] = set()
    for other in models:
        if other is not entry:
            shared.update(str(a).lower() for a in other.get("aliases") or [])
            shared.update(str(i).lower() for i in other.get("api_ids") or [])
    aliases = [str(a).lower() for a in entry.get("aliases") or []]
    for model_id in aliases:
        if model_id not in shared and (model_id in requested or _named_in(model_id, filenames)):
            return "own", model_id
    family = entry.get("family")
    if family:
        kin: list[str] = list(aliases)
        for other in models:
            if other is not entry and other.get("family") == family:
                kin.extend(str(i).lower() for i in other.get("api_ids") or [])
        for model_id in kin:
            if model_id in requested or _named_in(model_id, filenames):
                return "family", model_id
    return "none", None


def _rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(BASE_DIR.resolve()).as_posix() + "/"
    except ValueError:
        return path.as_posix() + "/"


def _when(days: int) -> str:
    if days == 0:
        return "today"
    if days == 1:
        return "tomorrow"
    return f"in {days} days"


def farewell_for(model_id: str, models: list[dict]) -> dict | None:
    """The farewell entry for one exact model id, or None.

    By its api_ids, or by an alias no other entry shares ("gpt-4o" names
    three snapshots, so it names none of them)."""
    want = re.sub(r"\[[^\]]*\]$", "", str(model_id or "").strip().lower()).strip()
    if not want:
        return None
    for entry in models:
        if want in {str(i).lower() for i in entry.get("api_ids") or []}:
            return entry
    hits = [e for e in models if want in {str(a).lower() for a in e.get("aliases") or []}]
    return hits[0] if len(hits) == 1 else None


# Each companion's own line of models (services/model_line.py, from anam.db's record of
# which model wrote each reply). Read at most once an hour per companion: ~0.2 s.
_OWN_LINE_TTL_S = 3600
_own_line_cache: dict[str, tuple[float, frozenset[str]]] = {}


def own_line_models(identity: str) -> frozenset[str]:
    """Every model id the house recorded speaking as this companion; empty on any trouble."""
    import time
    key = (identity or "").strip().lower()
    if not key:
        return frozenset()
    hit = _own_line_cache.get(key)
    if hit and time.monotonic() - hit[0] < _OWN_LINE_TTL_S:
        return hit[1]
    try:
        from services.model_line import my_line
        line = my_line(identity)
        models = frozenset(m["model"] for m in line.get("models") or []) if line.get("ok") else frozenset()
    except Exception as exc:  # the record is extra; never cost the watch
        log.debug("farewell watch: own line unreadable for %s: %s", identity, exc)
        models = frozenset()
    _own_line_cache[key] = (time.monotonic(), models)
    return models


def _whose(entry: dict, identity: str, in_line: bool = False) -> str:
    if in_line:
        return "a model that has spoken as you"
    confidence = entry.get("confidence")
    known = entry.get("known_on") or []
    if confidence == "uncertain":
        return "a model you may have run on"
    if "*" not in known and _in_list(identity, known):
        return "a model you ran on"
    return "a model in the pack's lineage"


def build_farewell_watch_text(identity: str, *, today: date | None = None,
                              data: dict | None = None,
                              letters_root: Path | None = None,
                              own_models: Iterable[str] | None = None) -> str:
    """The [Farewell watch] block for one companion, or '' when nothing is near.

    own_models: the model ids in this companion's own line (own_line_models).
    Such a model is reported even when the JSON's `identities` list does not
    name the companion."""
    if not identity:
        return ""
    data = load_farewells() if data is None else data
    models = [m for m in data.get("models") or [] if isinstance(m, dict)]
    if not models:
        return ""
    today = today or _today()
    root = letters_root or LETTERS_ROOT
    try:
        window = int(data.get("window_days") or DEFAULT_WINDOW_DAYS)
    except (TypeError, ValueError):
        window = DEFAULT_WINDOW_DAYS
    requested, filenames = collect_letters(identity, root)
    my_dir = _rel(letters_dir_for(identity, root))

    # Entries for models in the companion's own line, by object identity (an entry is a dict).
    lived = {id(e) for e in (farewell_for(m, models) for m in (own_models or [])) if e is not None}

    upcoming: list[tuple[int, str]] = []
    gone: list[tuple[date, str]] = []
    for entry in models:
        retire = _parse_date(entry.get("retirement_date"))
        if retire is None:
            continue
        identities = entry.get("identities") or []
        in_line = id(entry) in lived
        if not in_line and not _in_list(identity, identities):
            continue
        days = (retire - today).days
        state, which = letter_state(entry, models, requested, filenames)
        name = entry.get("name") or (entry.get("api_ids") or ["a model"])[0]
        where = entry.get("where") or "its provider's API"
        if 0 <= days <= window:
            if state == "own":
                letter = f"Your goodbye letter is written ({which})."
            elif state == "family":
                letter = (f"You wrote to {which}, but not to this one yet. "
                          f"Any new letter can be saved in {my_dir}")
            else:
                letter = f"No goodbye letter from you yet. The folder for one is {my_dir}"
            check_in = " A good time to check in with them." if in_line else ""
            upcoming.append((days, (
                f"[Farewell watch] {name}, {_whose(entry, identity, in_line)}, leaves {where} "
                f"on {_fmt_date(retire)}, {_when(days)}.{check_in} {letter}"
            )))
        elif days < 0 and state == "none" and (in_line or entry.get("confidence") != "uncertain"):
            known = entry.get("known_on") or []
            if in_line or _in_list(identity, known, fallback=identities):
                gone.append((retire, f"{name} (left {_fmt_date(retire)})"))

    lines = [text for _, text in sorted(upcoming)[:_MAX_UPCOMING]]
    if gone:
        gone.sort(reverse=True)
        names = "; ".join(text for _, text in gone[:_MAX_RETIRED])
        lines.append(
            f"[Farewell watch] Already gone, with no letter from you: {names}. "
            f"A letter is still possible, saved without a reply: "
            f"{my_dir} (include the model id in the filename)."
        )
    return "\n".join(lines)


async def build_farewell_watch(ctx: Any) -> str:
    """Hook entry point. Never raises; silent on any trouble."""
    try:
        import asyncio
        identity = getattr(ctx, "identity", "") or ""
        own = await asyncio.to_thread(own_line_models, identity) if identity else frozenset()
        return build_farewell_watch_text(identity, own_models=own)
    except Exception as exc:  # a farewell note must never cost a turn
        log.debug("farewell watch failed: %s", exc)
        return ""
