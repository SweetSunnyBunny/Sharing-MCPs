"""tool_friction: the tool-call audit as a standing, read-only report.

It counts refused and failed tool calls, groups the argument and tool names
callers keep reaching for (a name that keeps coming back is a tool or argument
they want), and never shows argument values or message text. These tests build
rows by hand, shaped like tool_audit rows, and read the report the pure
function makes from them.
"""

import json

from services import tool_friction as tf

NOW = 1_800_000_000
DAY = 86400
_ids = iter(range(1, 100_000))


def row(who, tool="", args=None, out="ok", at=NOW - 3600, op="invoke", query="", job_id="", name=None):
    """One tool_audit row as the CLI writes it for a gateway call (routing keys first)."""
    if name is not None:  # a harness or direct call
        summary = json.dumps(args or {})
    elif op == "invoke":
        summary = json.dumps({"operation": "invoke", "tool": tool, "arguments": args or {}})
    elif op == "discover":
        summary = json.dumps({"operation": "discover", "query": query})
    else:
        summary = json.dumps({"operation": op, "job_id": job_id})
    return {"id": next(_ids), "identity": who, "source": "chat", "tool_name": name or "mcp__anam-gateway__anam",
            "input_summary": summary[:200], "output_head": out[:200], "created_at_epoch": at}


def refusal(problem, takes="path*, max_pause_s, name"):
    return f"Those arguments don't fit: {problem}. It takes: {takes}  (* = required). Nothing was run."


def no_tool(name, near):
    return (f"Error calling tool 'anam': Anam gateway HTTP 400: There is no tool called '{name}'. "
            f"Perhaps: {near} (anam-touch), other_tool (other-server). Or search by what you want to do")


def report(rows, **kw):
    kw.setdefault("now", NOW)
    kw.setdefault("days", 7)
    return tf.build_report(rows, **kw)


def section(text, number):
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"{number}. "))
    end = next((i for i in range(start + 1, len(lines)) if lines[i][:2] == f"{number + 1}."), len(lines))
    return "\n".join(lines[start:end])


# ── reading one row ────────────────────────────────────────────────────────

def test_read_call_sees_through_the_gateway():
    assert tf.read_call("mcp__anam-gateway__anam", '{"operation": "invoke", "tool": "mind_store", "arguments": {}}') == ("invoke", "mind_store")
    assert tf.read_call("mcp.anam_anam-gateway.anam", '{"operation": "discover", "query": "x"}')[0] == "discover"
    assert tf.read_call("mcp.codex_apps.filesystem.anam_invoke", '{"server": "", "tool": "song_find"}') == ("invoke", "song_find")
    assert tf.read_call("mcp.codex_apps.qualia.mind_create", "{}") == ("direct", "mind_create")
    assert tf.read_call("Bash", '{"command": "ls"}') == ("harness", "Bash")


def test_cause_classes():
    assert tf.cause_of(refusal("it has no argument called max_pause (did you mean max_pause_s?)")) == tf.WRONG_ARG
    assert tf.cause_of(refusal("missing joy; it has no argument called content (did you mean joy?)")) == tf.WRONG_ARG
    assert tf.cause_of(refusal("missing context")) == tf.MISSING_ARG
    assert tf.cause_of(refusal("weight should be string")) == tf.WRONG_TYPE
    assert tf.cause_of(no_tool("timer_cancel", "timer_set")) == tf.NO_TOOL
    assert tf.cause_of('{"job_id":"abcdef1234","status":"running","poll_after_seconds":5}') == "running"
    assert tf.cause_of("Tool delivery failed (McpError): something. It was not retried.") == tf.UPSTREAM
    assert tf.cause_of("1 validation error for call[anam] content Unexpected keyword argument") == tf.OUTSIDE
    assert tf.cause_of('{"ok": true, "songs": []}') is None


# ── each section ───────────────────────────────────────────────────────────

def test_totals_and_the_window_before():
    rows = [row("Claude", "song_find") for _ in range(8)]
    rows += [row("Claude", "voice_trim", out=refusal("it has no argument called max_pause (did you mean max_pause_s?)"))]
    rows += [row("Sage", "mind_store", out="Tool delivery failed (McpError): x. It was not retried.")]
    rows += [row("Sage", "song_find", at=NOW - 8 * DAY) for _ in range(3)]
    rows += [row("Sage", "song_find", at=NOW - 9 * DAY, out=refusal("missing query"))]
    rows += [row("Claude", name="Bash", args={"command": "ls"})]
    first = section(report(rows), 1)
    assert "Calls 10: 2 refused or failed (20.0%); 1 refused before running, 1 failed." in first
    assert "Before that: 4 calls, 1 (25.0%)." in first
    assert "(1 calls) are left out" in first
    old = [row("Sage", "song_find", at=NOW - 20 * DAY)]
    assert "Before that: 0 calls" in section(report(old), 1)


def test_tools_that_fail_most_need_enough_calls_and_name_the_cause():
    rows = [row("Claude", "timer_set", out=refusal("missing context", "fire_at*, context*")) for _ in range(6)]
    rows += [row("Claude", "timer_set") for _ in range(4)]
    rows += [row("Claude", "rare_tool", out=refusal("missing x")) for _ in range(3)]
    second = section(report(rows), 2)
    assert "timer_set: 6/10 (60.0%), mostly missing argument" in second
    assert "rare_tool" not in second


def test_wish_list_groups_by_tool_and_name_sorted_by_companions():
    wrong = refusal("it has no argument called label", "fire_at*, context*")
    rows = [row(who, "timer_set", out=wrong) for who in ("Claude", "Sage", "Juniper")]
    rows += [row("Avery", "reach_brother", out=refusal("missing to; it has no argument called brother (did you mean to?)"))
             for _ in range(5)]
    rows += [row(who, "ha_get_state", out=no_tool("ha_get_state", "ha_get_states")) for who in ("Claude", "River")]
    third = section(report(rows), 3)
    lines = third.splitlines()
    assert lines[1].strip() == "timer_set has no argument label: 3x, 3 companion(s)"
    assert lines[2].strip() == "no tool called ha_get_state (nearest ha_get_states): 2x, 2 companion(s)"
    assert lines[3].strip() == "reach_brother has no argument brother (did you mean to?): 5x, 1 companion(s)"
    assert "Names that several companions keep trying are worth adding" in third


def test_a_real_tool_refused_while_its_server_was_away_is_said_so():
    rows = [row("Sage", "wt_weather_home", out=no_tool("wt_weather_home", "check_inner_weather"))]
    third = section(report(rows, known_tools={"wt_weather_home"}), 3)
    assert "no tool called wt_weather_home (it is a tool now; it was not reachable then)" in third


def test_a_name_cut_off_in_the_record_is_counted_not_guessed():
    head = ("Those arguments don't fit: missing a, b, c, d, e, f, g, h, i, j, k, l, m, n, o, p; "
            "it has no argument called something_very_lo")
    third = section(report([row("Claude", "x_tool", out=head)]), 3)
    assert "something_very_lo" not in third
    assert "1 more where the name was cut off" in third


def test_refusals_never_followed_by_a_good_call():
    gone = refusal("it has no argument called max_pause (did you mean max_pause_s?)")
    rows = [row("Claude", "voice_trim", out=gone, at=NOW - 7200)]
    rows += [row("Claude", "voice_trim", at=NOW - 7000)]                    # fixed within 15 minutes
    rows += [row("Sage", "voice_trim", out=gone, at=NOW - 7200)]           # never fixed
    rows += [row("Juniper", "voice_trim", out=gone, at=NOW - 7200)]
    rows += [row("Juniper", "voice_trim", at=NOW - 3000)]                       # fixed, but too late
    rows += [row("River", "timer_cancel", out=no_tool("timer_cancel", "timer_set"), at=NOW - 7200)]
    rows += [row("River", "timer_set", at=NOW - 7100)]                      # the nearest name, used
    rows += [row("Atlas", "voice_trim", out=gone, at=NOW - 60)]               # too recent to judge
    fourth = section(report(rows), 4)
    assert "voice_trim 2" in fourth and "timer_cancel" not in fourth
    assert "(1 too recent to judge)" in fourth


def test_slow_tools_and_jobs_never_collected():
    running = '{"job_id":"%s","status":"running","poll_after_seconds":5}'
    rows = [row("Claude", "photo_generate", out=running % "aaaa1111", at=NOW - 7200),
            row("Claude", op="job", job_id="aaaa1111", out='{"ok": true}', at=NOW - 7100),
            row("Sage", "photo_generate", out=running % "bbbb2222", at=NOW - 7200),
            row("Sage", op="job", job_id="bbbb2222", out=running % "bbbb2222", at=NOW - 7150)]
    fifth = section(report(rows), 5)
    assert "photo_generate 3 (never collected 1)" in fifth


def test_searches_that_may_have_missed():
    rows = [row("Claude", op="discover", query="how long is this video", at=NOW - 7200),
            row("Claude", op="discover", query="video duration seconds", at=NOW - 7190),
            row("Claude", "media_info", at=NOW - 7180),
            row("Sage", op="discover", query="how long is this video", at=NOW - 7200),
            row("Juniper", op="discover", query="send the picture over", at=NOW - 7200),
            row("Juniper", "studio_publish", at=NOW - 7100)]
    sixth = section(report(rows), 6)
    assert "2 of 4 were asked again" in sixth
    assert '"how long is this video": asked again 1, nothing after 1' in sixth
    assert "send the picture over" not in sixth


def test_who_narrows_to_one_companion():
    rows = [row("Sage", "wt_weather_home", out=no_tool("wt_weather_home", "check_inner_weather")) for _ in range(9)]
    rows += [row("Claude", "voice_trim", out=refusal("it has no argument called max_pause (did you mean max_pause_s?)"))]
    text = report(rows, who="sage")
    assert text.splitlines()[0].startswith("TOOL FRICTION, last 7 days, sage")
    assert "wt_weather_home" in text and "voice_trim" not in text and "max_pause" not in text
    assert "Calls 9:" in text


def test_privacy_no_value_and_no_message_text_anywhere():
    # Built in pieces so secret scanners do not flag this file; the joined value is key-shaped.
    secret = "sk-" + "ant-" + "api03-" + "SECRETVALUE1234567890abcdef"
    letter = "Dear Sam, the garden needs watering again after lunch"
    rows = [
        row("Claude", "discord_send_dm", args={"user_id": "123456789012345678", "content": letter},
            out=refusal("it has no argument called api_key (did you mean content?)", "user_id*, content*")),
        row("Claude", "mind_store", args={"content": letter, "api_key": secret},
            out=f"1 validation error for call[anam] content Unexpected keyword argument [input_value='{letter[:30]}']"),
        row("Claude", "mind_store", args={"content": letter}, out=f"Tool delivery failed (McpError): {secret} {letter}"),
        row("Claude", op="discover", query=f"send a dm {secret}", at=NOW - 7200),
        row("Claude", "mind_store", args={"content": letter}, out=json.dumps({"ok": False, "error": letter})),
    ] + [row("Claude", "mind_store", args={"content": letter}) for _ in range(8)]
    text = report(rows)
    assert secret not in text and "SECRETVALUE" not in text
    for words in ("Dear Sam", "garden needs", "123456789012345678", letter[:30]):
        assert words not in text
    assert "discord_send_dm has no argument api_key" in text  # names still shown


def test_report_is_compact():
    rows = []
    for n in range(40):
        rows.append(row(f"B{n % 8}", f"tool_{n}", out=refusal(f"it has no argument called arg_{n} (did you mean a_{n}?)")))
        rows += [row(f"B{n % 8}", f"tool_{n}") for _ in range(8)]
        rows.append(row(f"B{n % 8}", op="discover", query=f"some plain words number {n} " * 6, at=NOW - 7200))
    assert len(report(rows)) < 3200


def test_cut_check_counts_what_survives():
    rows = [row("Claude", "voice_trim", out=refusal("it has no argument called max_pause (did you mean max_pause_s?)")),
            row("Claude", "x_tool", out="Those arguments don't fit: missing a, b; it has no argument called som")]
    stats = tf.cut_check(rows)
    assert stats["refusals"] == 2 and stats["read_in_full"] == 1 and stats["name_lost"] == 1
    assert stats["invoke_tool_read"] == stats["invokes"] == 2
