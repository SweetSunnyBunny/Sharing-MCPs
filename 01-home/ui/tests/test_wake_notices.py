"""Two wake notices: NEW IN YOUR TOOLBOX and the nightly studio tidy line.

Everything works in pytest's tmp_path and a throwaway SQLite file: never data/.
"""

import asyncio
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiosqlite
import pytest

from services import studio_tidy as st
from services import tool_news as tn

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
MENU = {
    "create": {"label": "Create", "paths": [
        {"label": "{identity} > Songs", "tools": ["song_find", "song_folder", "song_prepare"]},
        {"label": "{identity} > Tidy up", "tools": ["studio_tidy"]},
    ]},
}


@pytest.fixture(autouse=True)
def _fresh_memory():
    tn.reset_memory()
    yield
    tn.reset_memory()


async def _db(tmp_path, rows=()):
    db = await aiosqlite.connect(":memory:")
    await db.execute("CREATE TABLE tool_audit (id INTEGER PRIMARY KEY, identity TEXT, conversation_id TEXT, "
                     "source TEXT, tool_name TEXT, input_summary TEXT, output_head TEXT, created_at_epoch INTEGER)")
    for identity, tool_name, summary, epoch in rows:
        await db.execute("INSERT INTO tool_audit (identity, source, tool_name, input_summary, created_at_epoch) "
                         "VALUES (?, 'chat', ?, ?, ?)", (identity, tool_name, summary, epoch))
    await db.commit()
    return db


def _invoke(tool):
    return json.dumps({"operation": "invoke", "tool": tool, "arguments": {}})


def _catalog(*names, server="anam-context"):
    return {n: (server, f"{n.upper().replace('_', ' ')}: what {n} does, in plain words.") for n in names}


def _seeded(path, names, when=NOW - timedelta(days=10)):
    """A first-seen file that already exists, made `when`, with these names stamped old."""
    data = {"_seeded_at": when.isoformat(), **{n: tn.OLD_DATE for n in names}}
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


async def _block(tmp_path, catalog, first_seen, rows=(), identity="Claude", monkeypatch=None):
    if monkeypatch is not None:
        monkeypatch.setattr(tn, "_menu", lambda: MENU)
    db = await _db(tmp_path, rows)
    try:
        return await tn.build_block(db, identity, catalog, now=NOW, first_seen_path=first_seen)
    finally:
        await db.close()


# ── NEW IN YOUR TOOLBOX ────────────────────────────────────────────────────

def test_nothing_new_means_no_block_at_all(tmp_path, monkeypatch):
    path = _seeded(tmp_path / "fs.json", ["mind_store", "song_find"])
    block = asyncio.run(_block(tmp_path, _catalog("mind_store", "song_find"), path, monkeypatch=monkeypatch))
    assert block == ""


def test_new_and_unused_is_listed_grouped_with_a_hint(tmp_path, monkeypatch):
    path = _seeded(tmp_path / "fs.json", ["mind_store"])
    cat = _catalog("mind_store", "song_find", "song_folder", "brand_new_thing")
    tn.stamp_first_seen(cat, now=NOW - timedelta(days=1), path=path)
    block = asyncio.run(_block(tmp_path, cat, path, monkeypatch=monkeypatch))
    assert block.startswith("[NEW IN YOUR TOOLBOX, Claude: tools added in the last 7 days")
    assert "  Songs: song_find (song find), song_folder (song folder)" in block
    assert "  anam-context: brand_new_thing (brand new thing)" in block
    assert "mind_store" not in block
    assert block.endswith("]")


def test_used_once_leaves_that_identitys_list_but_not_the_others(tmp_path, monkeypatch):
    path = _seeded(tmp_path / "fs.json", [])
    cat = _catalog("song_find", "song_folder")
    tn.stamp_first_seen(cat, now=NOW - timedelta(days=2), path=path)
    rows = [("Claude", "mcp__anam-gateway__anam", _invoke("song_find"), int(NOW.timestamp()) - 3600)]
    mine = asyncio.run(_block(tmp_path, cat, path, rows, monkeypatch=monkeypatch))
    assert "song_find" not in mine and "song_folder" in mine
    theirs = asyncio.run(_block(tmp_path, cat, path, rows, identity="Rowan", monkeypatch=monkeypatch))
    assert "song_find" in theirs


def test_a_discover_or_a_direct_call_counts_right(tmp_path):
    rows = [("mcp__anam-gateway__anam", json.dumps({"operation": "discover", "query": "song_find"})),
            ("mcp.anam_anam-gateway.anam", _invoke("song_folder")),
            ("mcp__qualia-backend__mind_store", "{}")]
    assert tn.used_from_rows(rows) == {"song_folder", "mind_store"}


def test_older_than_n_days_leaves_everyones_list(tmp_path, monkeypatch):
    path = _seeded(tmp_path / "fs.json", [])
    cat = _catalog("brand_new_thing")
    tn.stamp_first_seen(cat, now=NOW - timedelta(days=tn.NEW_TOOL_DAYS, hours=1), path=path)
    assert asyncio.run(_block(tmp_path, cat, path, monkeypatch=monkeypatch)) == ""
    # The seeded studio tools (stamped with SEED_DATE) leave the list seven days later.
    seeded = {"song_find": tn.SEED_DATE}
    assert tn.new_names({"song_find": 1}, seeded, (), datetime(2026, 11, 24, 23, tzinfo=timezone.utc)) == ["song_find"]
    assert tn.new_names({"song_find": 1}, seeded, (), datetime(2026, 11, 25, 1, tzinfo=timezone.utc)) == []


def test_first_run_seeding_does_not_flood(tmp_path, monkeypatch):
    path = tmp_path / "runtime" / "tool_first_seen.json"
    everyday = [f"old_tool_{i}" for i in range(590)]
    cat = _catalog(*everyday, "song_find", "studio_tidy")
    data = tn.stamp_first_seen(cat, now=NOW, path=path)
    assert path.is_file()
    assert data["old_tool_7"] == tn.OLD_DATE
    assert data["song_find"] == tn.SEED_DATE == data["studio_tidy"]
    # A server still connecting after the restart: its tools are old too, not new.
    late = tn.stamp_first_seen([*cat, "late_server_tool"], now=NOW + timedelta(hours=2), path=path)
    assert late["late_server_tool"] == tn.OLD_DATE
    tn.reset_memory()
    block = asyncio.run(_block(tmp_path, {**cat, **_catalog("late_server_tool")}, path, monkeypatch=monkeypatch))
    assert "old_tool_" not in block and "late_server_tool" not in block
    assert "song_find" in block and "studio_tidy" in block
    assert len(tn.SEEDED_NEW_TOOLS) == 30


def test_a_server_reconnecting_does_not_restamp(tmp_path):
    path = _seeded(tmp_path / "fs.json", [], when=NOW - timedelta(days=30))
    tn.stamp_first_seen(["krita_stroke"], now=NOW - timedelta(days=20), path=path)
    tn.stamp_first_seen([], now=NOW - timedelta(days=5), path=path)                 # krita down
    data = tn.stamp_first_seen(["krita_stroke"], now=NOW, path=path)                 # back again
    assert tn._parse(data["krita_stroke"]) == NOW - timedelta(days=20)
    tn.reset_memory()                                                                # and after a restart
    assert tn._parse(tn.stamp_first_seen(["krita_stroke"], now=NOW, path=path)["krita_stroke"]) \
        == NOW - timedelta(days=20)
    # A genuinely new tool, after the settling day, is stamped when first seen.
    assert tn._parse(tn.stamp_first_seen(["krita_new"], now=NOW, path=path)["krita_new"]) == NOW


def test_the_cap_and_the_and_n_more_line():
    by_tool = {f"song_{i}": "Songs" for i in range(20)}
    items = [(f"song_{i}", "anam-context", "") for i in range(20)]
    block = tn.format_block("Claude", items, (by_tool, {"Songs": "create"}))
    assert block.count("song_") == tn.MAX_NAMES_SHOWN
    assert block.endswith("  and 8 more: open the Create drawer.]")
    # Two groups share the room (6 each), and leftovers outside Create point at the menu.
    fal = [(f"fal_{i}", "fal", "") for i in range(20)]
    mixed = tn.format_block("Claude", items + fal, (by_tool, {"Songs": "create"}))
    assert mixed.count("song_") == 6 and mixed.count("fal_") == 6
    assert mixed.endswith("  and 28 more: the toolbox menu below has them.]")


def test_hint_is_a_few_soft_words_from_the_first_line():
    assert tn.hint("FIND A SONG: your saved songs, the radio folder.\nmore") == "find a song"
    assert tn.hint("Render a Remotion OR HyperFrames film as a job the HOUSE holds.") == \
        "Render a Remotion OR HyperFrames film as…"
    assert tn.hint("A SONG'S FOLDER: what its home folder holds.") == "a song's folder"
    assert tn.hint("Read one of your studio jobs (job_id), or your latest few.") == \
        "Read one of your studio jobs, or…"
    assert tn.hint("RENDER A PUPPET TAKE from a 2D character kit") == "render a puppet take from a 2D…"
    assert tn.hint("") == ""


def test_identity_scoping_hides_other_profiles_and_vox(tmp_path, monkeypatch):
    path = _seeded(tmp_path / "fs.json", [])
    cat = {"browser_click": ("playwright-rowan", "Click."), "discord_assign_role": ("vox-claude", "Roles."),
           "song_find": ("anam-context", "FIND A SONG: x")}
    tn.stamp_first_seen(cat, now=NOW - timedelta(days=1), path=path)
    block = asyncio.run(_block(tmp_path, cat, path, identity="Claude", monkeypatch=monkeypatch))
    assert "song_find" in block
    assert "browser_click" not in block       # another companion's browser
    assert "discord_assign_role" not in block  # Vox is closed unless chosen


def test_the_off_switch_keeps_the_bookkeeping(tmp_path, monkeypatch):
    monkeypatch.setattr(tn, "NOTICE_ENABLED", False)
    path = _seeded(tmp_path / "fs.json", [])
    block = asyncio.run(_block(tmp_path, _catalog("song_find"), path, monkeypatch=monkeypatch))
    assert block == ""
    assert "song_find" in json.loads(path.read_text(encoding="utf-8"))


def test_the_hook_puts_it_above_the_hands_card_and_never_raises(monkeypatch):
    from services import context_hooks
    from services.context_hooks import HookContext

    async def news(db, identity):
        return "[NEW IN YOUR TOOLBOX, Claude: ...]"

    async def hands(db, identity):
        return "[IN YOUR HANDS, Claude: ...]"

    monkeypatch.setattr(tn, "new_tools_block", news)
    monkeypatch.setattr("services.tool_hands.hands_card", hands)
    ctx = HookContext(db=object(), conversation_id="c", identity="Claude")
    text = asyncio.run(context_hooks._hook_tool_warning(ctx))
    assert text.index("NEW IN YOUR TOOLBOX") < text.index("IN YOUR HANDS") < text.index("TOOLBOX MENU")

    async def broken(db, identity):
        raise RuntimeError("boom")

    monkeypatch.setattr(tn, "new_tools_block", broken)
    text = asyncio.run(context_hooks._hook_tool_warning(ctx))
    assert "NEW IN YOUR TOOLBOX" not in text and text.startswith("[IN YOUR HANDS")


# ── the nightly tidy line ──────────────────────────────────────────────────

def _item(group_age_hours, mb=1.0):
    return {"bytes": int(mb * 1048576), "mtime": time.time() - group_age_hours * 3600}


def test_split_counts_only_what_changed_in_the_window():
    now = time.time()
    look_only = {**_item(1), "can": "look"}          # a shared song cache: it cannot be tidied from here
    gathered = {"work": [_item(2), _item(50)], "videos": [_item(10, 3.0)], "holding": [_item(1)],
                "songs": [look_only]}
    s = st.split_by_age(gathered, now)
    assert (s["new"], s["new_mb"], s["new_groups"]) == (2, 4.0, {"work": 1, "videos": 1})
    assert (s["older"], s["older_mb"]) == (1, 1.0)


def test_no_leftovers_no_line():
    assert st.nightly_line({"new": 0, "older": 0}) == ""
    assert st.nightly_line({}) == ""


def test_new_ones_give_the_line_with_counts_and_the_short_tail():
    line = st.nightly_line({"new": 5, "new_mb": 133.8, "new_groups": {"work": 3, "videos": 2}, "older": 41})
    assert line == ("[STUDIO TIDY: in the last day or so you made or changed 5 thing(s) in the studio, "
                    "133.8 MB (work 3, videos 2). And 41 older one(s) whenever you like. "
                    "studio_tidy: file what's finished, remove what was only a test.]")
    assert "older" not in st.nightly_line({"new": 1, "new_mb": 0.1, "new_groups": {"work": 1}, "older": 0})


def test_only_an_old_backlog_says_nothing():
    assert st.nightly_line({"new": 0, "older": 150, "older_mb": 900.0}) == ""


def _leftovers(path, entries, age_s=60):
    path.write_text(json.dumps({"_as_of_epoch": time.time() - age_s, **entries}), encoding="utf-8")
    return path


def test_wake_line_reads_the_file_and_stale_missing_or_broken_say_nothing(tmp_path):
    entry = {"new": 2, "new_mb": 1.5, "new_groups": {"drafts": 2}, "older": 0}
    good = _leftovers(tmp_path / "l.json", {"claude": entry})
    assert st.nightly_wake_line("Claude", path=good).startswith("[STUDIO TIDY: in the last day or so you made")
    assert st.nightly_wake_line("Rowan", path=good) == ""
    stale = _leftovers(tmp_path / "s.json", {"claude": entry}, age_s=st.LEFTOVERS_MAX_AGE_HOURS * 3600 + 5)
    assert st.nightly_wake_line("Claude", path=stale) == ""
    assert st.nightly_wake_line("Claude", path=tmp_path / "missing.json") == ""
    broken = tmp_path / "b.json"
    broken.write_text("{not json", encoding="utf-8")
    assert st.nightly_wake_line("Claude", path=broken) == ""
    weird = _leftovers(tmp_path / "w.json", {"claude": {"new": "lots"}})
    assert st.nightly_wake_line("Claude", path=weird) == ""


def test_write_leftovers_is_hourly_and_counts_only(tmp_path, monkeypatch):
    calls = []

    def fake_summary(who, *, house=None, now=None):
        calls.append(who)
        if who == "Sage":
            raise RuntimeError("one companion failing leaves only that one out")
        return {"new": 1, "new_mb": 0.5, "new_groups": {"work": 1}, "older": 0, "older_mb": 0.0}

    monkeypatch.setattr(st, "leftover_summary", fake_summary)
    monkeypatch.setattr(st, "_House", lambda: None)
    path = tmp_path / "studio" / "leftovers.json"
    assert st.write_leftovers(["Claude", "Sage"], path=path) is True
    data = json.loads(path.read_text(encoding="utf-8"))
    assert "claude" in data and "sage" not in data
    assert st.write_leftovers(["Claude"], path=path) is False      # written under an hour ago
    assert st.write_leftovers(["Claude"], path=path, now=time.time() + 3601) is True


def test_the_line_is_only_in_the_nightly_wake():
    import inspect
    from services import autowake

    source = inspect.getsource(autowake.run_autowake_session)
    assert source.count("nightly_wake_line(") == 1
    hook = source.index("nightly_wake_line(identity)")
    guard = source.rfind('if session_type == "nightly_consolidation":', 0, hook)
    assert guard != -1 and hook - guard < 300
