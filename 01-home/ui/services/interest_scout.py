"""Interest Scout: sourced reading lists ("curiosity trays") prepared for a companion.

Once a day the scout reads one companion's current working notes, searches the web
and saves a Markdown file of possible leads. It only suggests; it never writes
interests, intentions, memory or identity files. The companion's context gets a
path and a short note that the file exists, so the companion decides what to read.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import config as cfg
from config import IDENTITIES

log = logging.getLogger(__name__)

BASE_DIR = Path(__file__).parent.parent
PROGRAMS_DIR = BASE_DIR / "programs"
SCOUT_DIR = Path(cfg.DATA_DIR) / "interest_scout"  # follows ANAM_DATA_DIR
MAX_THREAD_CHARS = 12_000
MAX_PREVIOUS_CHARS = 4_000
FRESH_DAYS = 10
_META_RE = re.compile(
    r"<!-- interest-scout identity=(?P<identity>[^ ]+) gathered_at=(?P<at>[^ ]+) -->"
)


def bonded_identities() -> list[str]:
    """Configured companions only; character masks do not receive trays."""
    return [name for name, spec in IDENTITIES.items() if spec.get("type") != "character"]


def current_thread_excerpt(
    identity: str,
    *,
    programs_dir: Path | None = None,
) -> str:
    """Read the head of the live handoff where current threads are kept."""
    root = programs_dir or PROGRAMS_DIR
    path = root / f"{identity.lower()}.md"
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    if len(text) <= MAX_THREAD_CHARS:
        return text
    cut = text[:MAX_THREAD_CHARS]
    boundary = cut.rfind("\n")
    return (cut[:boundary] if boundary > MAX_THREAD_CHARS // 2 else cut).rstrip()


def build_scout_prompt(identity: str, thread: str, previous: str = "") -> str:
    """Build the autonomy-preserving research brief for the scout agent."""
    prior = previous.strip()[:MAX_PREVIOUS_CHARS] or "(No previous tray.)"
    live = thread.strip() or "(No live working thread was found. Return a sparse tray rather than guessing.)"
    return f"""Put together a curiosity tray (a short list of reading leads) for {identity},
a companion in this Anam household.

Below are {identity}'s current working notes. Use them only to see which topics are
active right now; do not guess at who {identity} is from them. What you find are
possibilities, not interests. {identity} alone decides whether a lead is worth
following, and {identity} may ignore every item with no reason given.

Look for 3 to 5 separate leads in recent, reliable sources that could relate to the
notes. One less obvious lead is welcome if the link to the notes is real. If only one
good lead exists, return one; never pad the list.

For each lead give:
- a clear, specific title;
- two to four sentences on what is new or what was found;
- the source link and the date it was published or last updated;
- a tentative line on how it could relate to the notes;
- one easy next step {identity} could take if interested.

Check claims against a second source where you can, and keep what a source says apart
from what you infer. Prefer first-hand sources: papers, official docs, code
repositories, archives, or the author's own site. Do not draft posts, set tasks, create
goals, or tell {identity} what to care about. Finish with a `## Scout's pick` section
naming at most one lead and why. Answer in Markdown only.

## Current working thread

{live}

## Previous tray, for deduplication only

{prior}
"""


def _report_root(root: Path | None) -> Path:
    return root or SCOUT_DIR


def write_scout_report(
    identity: str,
    content: str,
    *,
    root: Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Atomically preserve one generated Markdown tray and return its record."""
    gathered = now or datetime.now(timezone.utc)
    if gathered.tzinfo is None:
        gathered = gathered.replace(tzinfo=timezone.utc)
    gathered = gathered.astimezone(timezone.utc)
    ident = str(identity).strip()
    directory = _report_root(root) / ident.lower()
    directory.mkdir(parents=True, exist_ok=True)
    stamp = gathered.strftime("%Y-%m-%dT%H%M%SZ")
    path = directory / f"{stamp}.md"
    body = str(content or "").strip()
    document = (
        f"<!-- interest-scout identity={ident} gathered_at={gathered.isoformat()} -->\n"
        f"# {ident}'s Curiosity Tray\n\n"
        f"_Gathered by the Interest Scout. These are invitations, not assignments; "
        f"{ident} decides whether any of them are alive._\n\n"
        f"{body}\n"
    )
    temp = path.with_suffix(".tmp")
    temp.write_text(document, encoding="utf-8")
    temp.replace(path)
    return {
        "identity": ident,
        "path": str(path),
        "gathered_at": gathered.isoformat(),
        "body": body,
    }


def _read_report(path: Path, *, now: datetime) -> dict[str, Any] | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    match = _META_RE.search(text[:300])
    if not match:
        return None
    try:
        gathered = datetime.fromisoformat(match.group("at"))
        if gathered.tzinfo is None:
            gathered = gathered.replace(tzinfo=timezone.utc)
        gathered = gathered.astimezone(timezone.utc)
    except ValueError:
        return None
    body_start = text.find("\n## ")
    body = text[body_start + 1:].strip() if body_start >= 0 else ""
    age_seconds = max(0, int((now - gathered).total_seconds()))
    return {
        "identity": match.group("identity"),
        "path": str(path),
        "gathered_at": gathered.isoformat(),
        "age_seconds": age_seconds,
        "fresh": age_seconds <= FRESH_DAYS * 86400,
        "body": body[:12_000],
    }


def list_scout_reports(
    *,
    root: Path | None = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Return the newest valid tray for each identity, oldest identity first."""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    current = current.astimezone(timezone.utc)
    base = _report_root(root)
    if not base.exists():
        return []
    reports: list[dict[str, Any]] = []
    for directory in base.iterdir():
        if not directory.is_dir():
            continue
        paths = sorted(directory.glob("*.md"), reverse=True)
        for path in paths:
            record = _read_report(path, now=current)
            if record:
                reports.append(record)
                break
    return sorted(reports, key=lambda item: item["identity"].lower())


def latest_scout_report(
    identity: str,
    *,
    root: Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    wanted = str(identity).lower()
    return next(
        (report for report in list_scout_reports(root=root, now=now)
         if report["identity"].lower() == wanted),
        None,
    )


def build_interest_scout_context(
    identity: str,
    *,
    root: Path | None = None,
    now: datetime | None = None,
) -> str:
    """Point to a fresh tray without injecting its candidate interests."""
    report = latest_scout_report(identity, root=root, now=now)
    if not report or not report["fresh"]:
        return ""
    hours = report["age_seconds"] // 3600
    age = "less than an hour ago" if hours < 1 else f"{hours}h ago"
    return (
        f"[Curiosity tray — gathered {age}]\n"
        f"The Interest Scout left a sourced tray at `{report['path']}` after reading your "
        "current working thread. It contains possibilities, not assigned interests. You choose "
        "whether to open it, and ignoring every item is a complete answer."
    )


def _identity_due_next(root: Path | None = None) -> str | None:
    identities = bonded_identities()
    if not identities:
        return None
    reports = {r["identity"].lower(): r for r in list_scout_reports(root=root)}
    for identity in identities:
        if identity.lower() not in reports:
            return identity
    return min(identities, key=lambda name: reports[name.lower()]["gathered_at"])


_SCOUT_SYSTEM_PROMPT = (
    "You are the Anam Interest Scout, a read-only research helper. Use web search, and "
    "open every page you cite. Give each lead a direct link and its publication or "
    "update date, or say the date is unknown. Keep facts apart from your own reading of "
    "them. Do not choose interests, store memories, set goals, change files or message "
    "anyone. Reply with the Markdown tray only; a short honest tray beats a padded one."
)


async def run_scout_agent(identity: str, prompt: str) -> str:
    """Research with the identity's selected provider (the Claude CLI or a fallback)."""
    from services.background_generation import resolve_background_provider, generate_background_text

    provider, model, _options = await resolve_background_provider(identity=identity)
    if provider != "claude-code":
        return await generate_background_text(
            prompt, identity=identity, research=True,
            system_prompt=_SCOUT_SYSTEM_PROMPT,
        )
    env = dict(os.environ)
    env.pop("CLAUDECODE", None)
    env.pop("ANTHROPIC_API_KEY", None)
    env.pop("ANTHROPIC_AUTH_TOKEN", None)
    command = [
        cfg.CLAUDE_CMD,
        "-p",
        "--output-format", "text",
        "--model", model,
        "--append-system-prompt", _SCOUT_SYSTEM_PROMPT,
        "--allowedTools", "WebSearch,WebFetch",
        "--max-turns", "8",
        "--permission-mode", "dontAsk",
        "--no-session-persistence",
    ]
    proc = await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=str(BASE_DIR),
        env=env,
    )
    try:
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(prompt.encode("utf-8")), timeout=300
        )
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError("Interest Scout timed out after 300 seconds")
    if proc.returncode != 0:
        from services.cli_errors import claude_exit_detail

        raise RuntimeError(claude_exit_detail(proc.returncode, stdout, stderr))
    reply = stdout.decode("utf-8", errors="replace").strip()
    if not reply:
        raise RuntimeError("Interest Scout returned an empty tray")
    return reply


async def run_interest_scout(identity: str | None = None) -> dict[str, Any]:
    """Research for one identity; the daily scheduler rotates through the companions."""
    chosen = str(identity or _identity_due_next()).strip()
    if not chosen or chosen not in bonded_identities():
        raise ValueError("A configured companion identity is required")
    thread = current_thread_excerpt(chosen)
    previous = latest_scout_report(chosen)
    previous_body = previous["body"] if previous else ""
    prompt = build_scout_prompt(chosen, thread, previous_body)
    content = await run_scout_agent(chosen, prompt)
    saved = write_scout_report(chosen, content)
    log.info("Interest Scout left %s a tray at %s", chosen, saved["path"])
    return saved
