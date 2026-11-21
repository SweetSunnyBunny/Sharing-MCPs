"""Tool friction: where the companions' tool calls catch, from the tool_audit trail, read-only."""

# ANAM GUIDE: TOOL FRICTION (the tool-call audit as a standing, read-only report)
# What: reads tool_audit for a window of days and says, in a short text, which
#       tools fail most and why, which names the companions keep trying that
#       do not exist (the wish list), which refusals were never followed by the
#       real call, which tools are slow, and which plain-words searches missed.
# Called by: scripts/anam_context_mcp.py (the anam-context tool tool_friction).
# Edit here when: the gateway's refusal sentences change (services/anam_tool_gateway.py,
#       _explain_invalid and _no_such_tool) or a new cause of failure needs its own class.
#
# Why: faults in tool use rarely announce themselves. A prompt can name a tool
# that does not exist, or an argument can be dropped without an error, and
# nobody notices until someone reads the audit table by hand. The "did you mean"
# refusals matter as well, since a wrong name tried again and again shows what
# a companion expected to find. This report gives that read in one call.
#
# Privacy: the report shows tool names, argument NAMES, companion names, counts
# and a companion's own plain-words discover query about tools (cut to 80
# characters). Never an argument value, message text, memory text, or anything
# else from a tool's input or output. Every name shown is matched against a
# strict name pattern first; anything else is not shown. Rows are read through
# the read window's read-only connection (services/anam_read_window.py).

from __future__ import annotations

import json
import re
import time
from collections import Counter, defaultdict
from typing import Iterable

from services.log_redaction import redact_text

FOLLOW_UP_SECONDS = 15 * 60  # a refusal or a search is judged by what came in the next 15 minutes
MIN_CALLS_TO_RANK = 8
MAX_DAYS = 30
QUERY_CHARS = 80

_GATEWAY_NAMES = {"anam", "anam_invoke", "anam_discover", "anam_job", "anam_result"}
_NAME = r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,59}"
_NAME_RE = re.compile(rf"^{_NAME}$")
_OP_RE = re.compile(r'"operation"\s*:\s*"(\w+)"')
_TOOL_RE = re.compile(rf'"tool"\s*:\s*"({_NAME})"')
_JOB_IN_RE = re.compile(r'"job_id"\s*:\s*"([0-9a-f]{8,64})"')
_QUERY_RE = re.compile(r'"query"\s*:\s*"((?:[^"\\]|\\.)*)')
_RUNNING_RE = re.compile(r'"status"\s*:\s*"running"')
_NO_ARG_RE = re.compile(rf"it has no argument called ({_NAME})(?= \(did you mean ({_NAME})\?\)|[;.])")
_NO_ARG_ANY_RE = re.compile(r"it has no argument called")
_NO_TOOL_RE = re.compile(rf"There is no tool called '({_NAME})'")
_NEAREST_RE = re.compile(rf"(?:Perhaps|Closest names): ({_NAME})[ ,.(]")

# Cause classes, in the order they are recognised. A refusal is the gateway
# saying no before anything ran; the rest happened while or after it ran.
WRONG_ARG = "wrong argument name"
MISSING_ARG = "missing argument"
WRONG_TYPE = "wrong value type"
DONT_FIT = "arguments don't fit"
NO_TOOL = "no such tool"
NO_SERVER = "no such server"
AMBIGUOUS = "name on two servers"
OUTSIDE = "argument outside arguments={}"
NO_TOOLBOX = "toolbox not connected"
UPSTREAM = "tool failed"
INTERRUPTED = "interrupted"
OTHER = "other error"
REFUSALS = {WRONG_ARG, MISSING_ARG, WRONG_TYPE, DONT_FIT, NO_TOOL, NO_SERVER, AMBIGUOUS, OUTSIDE}


def _short(tool_name: str) -> str:
    return re.split(r"__|\.", str(tool_name or "").strip())[-1]


def _shown(name: str | None) -> str:
    """A name fit to show, or a placeholder. Never free text."""
    name = str(name or "")
    return name if _NAME_RE.match(name) else "(unreadable name)"


def read_call(tool_name: str, input_summary: str) -> tuple[str, str]:
    """(kind, tool) for one tool_audit row.

    kind: invoke | discover | job | result (through the anam gateway), direct (an
    MCP tool called by its own name), or harness (the CLI's own Bash, Read, ...).
    tool: the real tool, seen through the gateway; "" when there is none.
    """
    name = str(tool_name or "").strip()
    short = _short(name)
    summary = str(input_summary or "")
    if short in _GATEWAY_NAMES:
        if short in ("anam_invoke", "anam_discover", "anam_job", "anam_result"):
            kind = short.split("_", 1)[1]
        else:
            match = _OP_RE.search(summary)
            kind = match.group(1) if match and match.group(1) in ("invoke", "discover", "job", "result") else "invoke"
        tool = _TOOL_RE.search(summary)
        return kind, (tool.group(1) if tool else ("" if kind != "invoke" else "(unreadable name)"))
    if "mcp" not in name.lower():
        return "harness", short
    return "direct", short


def cause_of(output_head: str) -> str | None:
    """The cause class of one reply's first characters, or None when it went through.

    "running" is its own answer: not a failure, a tool that outlasted the wait.
    """
    head = str(output_head or "")
    if _RUNNING_RE.search(head[:120]):
        return "running"
    if "Those arguments don't fit" in head:
        if _NO_ARG_ANY_RE.search(head):
            return WRONG_ARG
        if "missing " in head:
            return MISSING_ARG
        if " should be " in head or " must be one of" in head:
            return WRONG_TYPE
        return DONT_FIT
    if "There is no tool called" in head:
        return NO_TOOL
    if "There is no server called" in head:
        return NO_SERVER
    if "lives on more than one server" in head:
        return AMBIGUOUS
    if "The anam tool has no field called" in head or "validation error for call[anam]" in head:
        return OUTSIDE
    if "No such tool available" in head:
        return NO_TOOLBOX
    if "Tool delivery failed" in head:
        return UPSTREAM
    if "Execution was interrupted" in head:
        return INTERRUPTED
    start = head.lstrip()[:60]
    if (start.startswith(("Error", "<tool_use_error>")) or "Error calling tool" in start
            or re.match(r'\{\s*"ok"\s*:\s*false', start) or re.search(r'"isError"\s*:\s*true', head[:200])):
        return OTHER
    return None


def _query_of(summary: str) -> str:
    match = _QUERY_RE.search(str(summary or ""))
    if not match:
        return ""
    raw = match.group(1)
    try:
        text = json.loads(f'"{raw}"')
    except ValueError:
        text = raw.replace('\\"', '"')
    text = redact_text(" ".join(str(text).split()))
    return text[:QUERY_CHARS]


def _prepare(rows: Iterable[dict]) -> list[dict]:
    out = []
    for row in rows:
        kind, tool = read_call(row.get("tool_name"), row.get("input_summary"))
        head = str(row.get("output_head") or "")
        out.append({
            "id": int(row.get("id") or 0),
            "who": str(row.get("identity") or ""),
            "at": int(row.get("created_at_epoch") or 0),
            "kind": kind, "tool": tool, "cause": cause_of(head),
            "summary": str(row.get("input_summary") or ""), "head": head,
        })
    out.sort(key=lambda r: (r["at"], r["id"]))
    return out


def _is_error(row: dict) -> bool:
    return row["cause"] not in (None, "running")


def _rate(errors: int, calls: int) -> str:
    return f"{(100.0 * errors / calls):.1f}%" if calls else "0%"


def _totals(rows: list[dict]) -> tuple[int, int, int]:
    house = [r for r in rows if r["kind"] != "harness"]
    refused = sum(r["cause"] in REFUSALS for r in house)
    failed = sum(_is_error(r) and r["cause"] not in REFUSALS for r in house)
    return len(house), refused, failed


def cut_check(rows: Iterable[dict]) -> dict[str, int]:
    """How often the refusal sentence survives the ~200-character cut of output_head.

    A refusal names its argument at the START of the reply. It is "read in full"
    when the sentence reaches "It takes:" (every problem named), "cut after a
    name" when at least one name was read whole but the list was cut, and "name
    lost" when "it has no argument called" is there with no whole name after it.
    """
    stats = Counter()
    for row in _prepare(rows):
        head = row["head"]
        if row["cause"] in (WRONG_ARG, MISSING_ARG, WRONG_TYPE, DONT_FIT):
            stats["refusals"] += 1
            if "It takes:" in head:
                stats["read_in_full"] += 1
            elif row["cause"] == WRONG_ARG and not _NO_ARG_RE.search(head):
                stats["name_lost"] += 1
            else:
                stats["cut_after_a_name"] += 1
        elif row["cause"] == NO_TOOL:
            stats["wrong_tool_names"] += 1
            if _NO_TOOL_RE.search(head) and _NEAREST_RE.search(head):
                stats["wrong_tool_with_nearest"] += 1
        if row["kind"] == "invoke":
            stats["invokes"] += 1
            stats["invoke_tool_read"] += row["tool"] not in ("", "(unreadable name)")
    return dict(stats)


def build_report(rows: Iterable[dict], *, now: float | None = None, days: float = 7, who: str = "",
                 hours: float | None = None, known_tools: set[str] | None = None) -> str:
    """The friction report as compact text. Pure: rows are dicts shaped like tool_audit rows.

    rows should cover the window AND the window before it (for the comparison).
    `hours`, when given, replaces `days` (used to look at the hours since a restart).
    `known_tools`: names connected now, if known; a "no such tool" for one of them
    was a server that was away, not a name that does not exist.
    """
    now = float(now if now is not None else time.time())
    span = float(hours) * 3600 if hours else max(1.0, min(float(days or 7), MAX_DAYS)) * 86400
    start, prev_start = now - span, now - 2 * span
    every = _prepare(rows)
    who = str(who or "").strip()
    mine = (lambda r: r["who"].lower() == who.lower()) if who else (lambda r: True)
    window = [r for r in every if start <= r["at"] <= now and mine(r)]
    before = [r for r in every if prev_start <= r["at"] < start and mine(r)]
    label = (f"{hours:g} hour" + ("" if float(hours) == 1 else "s")) if hours else f"{span / 86400:g} days"
    lines = [f"TOOL FRICTION, last {label}, {who or 'everyone'} (tool names, argument names and counts only)"]

    # 1. Totals, and the window before for comparison.
    calls, refused, failed = _totals(window)
    p_calls, p_refused, p_failed = _totals(before)
    harness = sum(r["kind"] == "harness" for r in window)
    lines.append(f"1. Calls {calls}: {refused + failed} refused or failed ({_rate(refused + failed, calls)}); "
                 f"{refused} refused before running, {failed} failed. "
                 f"Before that: {p_calls} calls, {p_refused + p_failed} ({_rate(p_refused + p_failed, p_calls)}). "
                 f"Shell/file tools of the CLI ({harness} calls) are left out.")

    # 2. Tools that fail most.
    per: dict[str, Counter] = defaultdict(Counter)
    for r in window:
        if r["kind"] in ("invoke", "direct"):
            per[r["tool"]]["calls"] += 1
            if _is_error(r):
                per[r["tool"]]["errors"] += 1
                per[r["tool"]]["cause:" + r["cause"]] += 1
    ranked = sorted(((t, c) for t, c in per.items() if c["calls"] >= MIN_CALLS_TO_RANK and c["errors"]),
                    key=lambda tc: (-tc[1]["errors"] / tc[1]["calls"], -tc[1]["errors"]))
    lines.append(f"2. Fail most (at least {MIN_CALLS_TO_RANK} calls):")
    for tool, c in ranked[:8]:
        cause = max((k for k in c if k.startswith("cause:")), key=lambda k: c[k])[6:]
        lines.append(f"   {_shown(tool)}: {c['errors']}/{c['calls']} ({_rate(c['errors'], c['calls'])}), mostly {cause}")
    if not ranked:
        lines.append("   none")

    # 3. Names reached for that are not there.
    # Keyed by (tool, wrong name) or ("", wrong tool name); the nearest real name
    # shown is the one the gateway offered most often.
    wished: dict[tuple[str, str], set] = defaultdict(set)
    wished_n: Counter = Counter()
    nearest: dict[tuple[str, str], Counter] = defaultdict(Counter)
    lost = 0
    for r in window:
        found: list[tuple[tuple[str, str], str]] = []
        if r["cause"] == WRONG_ARG:
            pairs = _NO_ARG_RE.findall(r["head"])
            if not pairs:
                lost += 1
            found = [((_shown(r["tool"]), _shown(name)), _shown(near) if near else "") for name, near in pairs]
        elif r["cause"] == NO_TOOL:
            name = _NO_TOOL_RE.search(r["head"])
            near = _NEAREST_RE.search(r["head"])
            found = [(("", _shown(name.group(1) if name else r["tool"])), _shown(near.group(1)) if near else "")]
        for key, near in found:
            wished[key].add(r["who"].lower())
            wished_n[key] += 1
            if near:
                nearest[key][near] += 1
    lines.append("3. Names reached for that are not there:")
    for key in sorted(wished, key=lambda k: (-len(wished[k]), -wished_n[k], k))[:12]:
        tool, name = key
        near = nearest[key].most_common(1)[0][0] if nearest[key] else ""
        if tool:
            said = f"{tool} has no argument {name}" + (f" (did you mean {near}?)" if near else "")
        elif known_tools and name in known_tools:
            # A real tool refused by name: its server was away then, or it was not built yet.
            said = f"no tool called {name} (it is a tool now; it was not reachable then)"
        else:
            said = f"no tool called {name}" + (f" (nearest {near})" if near else "")
        lines.append(f"   {said}: {wished_n[key]}x, {len(wished[key])} companion(s)")
    if not wished:
        lines.append("   none")
    if lost:
        lines.append(f"   ({lost} more where the name was cut off in the record)")
    lines.append("   Names that several companions keep trying are worth adding, as an alias, an argument or a tool.")

    # 4. Refusals never followed by the real call.
    by_who: dict[str, list[dict]] = defaultdict(list)
    for r in every:
        if mine(r):
            by_who[r["who"].lower()].append(r)
    dropped: Counter = Counter()
    too_new = 0
    for r in window:
        if r["cause"] not in REFUSALS or r["kind"] not in ("invoke", "direct"):
            continue
        if r["at"] > now - FOLLOW_UP_SECONDS:
            too_new += 1
            continue
        targets = {r["tool"]}
        if r["cause"] == NO_TOOL:
            targets |= set(re.findall(rf"({_NAME}) \(", r["head"].split("Perhaps:", 1)[-1])) if "Perhaps:" in r["head"] else set()
        done = any(
            later["kind"] in ("invoke", "direct") and later["tool"] in targets and not _is_error(later)
            and (later["at"], later["id"]) > (r["at"], r["id"]) and later["at"] <= r["at"] + FOLLOW_UP_SECONDS
            for later in by_who[r["who"].lower()]
        )
        if not done:
            dropped[_shown(r["tool"])] += 1
    lines.append("4. Refused and never followed by a good call within 15 minutes (it probably never happened):")
    lines.append("   " + (", ".join(f"{t} {n}" for t, n in dropped.most_common(10)) or "none")
                 + (f" ({too_new} too recent to judge)" if too_new else ""))

    # 5. Slow tools: "still running" replies, and jobs never collected.
    job_tool: dict[str, str] = {}
    for r in every:
        if r["kind"] == "invoke":
            for job in _JOB_IN_RE.findall(r["head"][:120]):
                job_tool.setdefault(job, r["tool"])
    collected = {job for r in every if r["kind"] == "job" and r["cause"] != "running"
                 for job in _JOB_IN_RE.findall(r["summary"])}
    running: Counter = Counter()
    open_jobs: dict[str, set] = defaultdict(set)
    for r in window:
        if r["cause"] != "running":
            continue
        jobs = _JOB_IN_RE.findall(r["head"][:120]) or _JOB_IN_RE.findall(r["summary"])
        tool = r["tool"] if r["kind"] == "invoke" else job_tool.get(jobs[0] if jobs else "", "(a job)")
        running[_shown(tool)] += 1
        for job in jobs:
            if job not in collected:
                open_jobs[_shown(tool)].add(job)
    lines.append("5. Slow (\"still running\" replies, and jobs never collected):")
    lines.append("   " + (", ".join(f"{t} {n} (never collected {len(open_jobs.get(t, ()))})"
                                    for t, n in running.most_common(8)) or "none"))

    # 6. Plain-words searches that may have missed.
    asked_again: Counter = Counter()
    nothing: Counter = Counter()
    searches = 0
    for r in window:
        if r["kind"] != "discover":
            continue
        query = _query_of(r["summary"])
        if not query:
            continue
        searches += 1
        if r["at"] > now - FOLLOW_UP_SECONDS:
            continue
        nxt = next((later for later in by_who[r["who"].lower()]
                    if later["kind"] in ("invoke", "direct", "discover")
                    and (later["at"], later["id"]) > (r["at"], r["id"]) and later["at"] <= r["at"] + FOLLOW_UP_SECONDS),
                   None)
        key = query.lower()
        if nxt is None:
            nothing[key] += 1
        elif nxt["kind"] == "discover" and _query_of(nxt["summary"]).lower() != key:
            asked_again[key] += 1
    misses = Counter(asked_again) + Counter(nothing)
    lines.append(f"6. Searches that may have missed: {sum(misses.values())} of {searches} were asked again "
                 "in other words, or nothing followed within 15 minutes:")
    for query, n in misses.most_common(5):
        how = ", ".join(part for part in (f"asked again {asked_again[query]}" if asked_again[query] else "",
                                          f"nothing after {nothing[query]}" if nothing[query] else "") if part)
        lines.append(f"   \"{query}\": {how}")
    if not misses:
        lines.append("   none")
    return "\n".join(lines)


def load_rows(days: float = 7, hours: float | None = None, now: float | None = None) -> list[dict]:
    """tool_audit rows for the window and the one before it, read-only."""
    from services.anam_read_window import _open

    now = float(now if now is not None else time.time())
    span = float(hours) * 3600 if hours else max(1.0, min(float(days or 7), MAX_DAYS)) * 86400
    with _open("anam") as conn:
        cursor = conn.execute(
            "SELECT id, identity, source, tool_name, input_summary, output_head, created_at_epoch "
            "FROM tool_audit WHERE created_at_epoch >= ? ORDER BY id",
            (int(now - 2 * span),),
        )
        columns = [d[0] for d in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]


def live_tool_names() -> set[str]:
    """Tool names connected right now, best-effort (empty when this runs outside Anam)."""
    names: set[str] = set()
    try:
        from services.mcp_bridge import mcp_bridge
        names |= set(mcp_bridge._tool_server_map)
    except Exception:
        pass
    try:
        from scripts.anam_context_mcp import mcp
        names |= set(getattr(getattr(mcp, "_tool_manager", None), "_tools", {}) or {})
    except Exception:
        pass
    return names


def friction_report(days: int = 7, who: str = "") -> str:
    """The report for the last `days` (1 to 30), for everyone or one companion."""
    days = max(1, min(int(days or 7), MAX_DAYS))
    now = time.time()
    return build_report(load_rows(days, now=now), now=now, days=days, who=who, known_tools=live_tool_names())
