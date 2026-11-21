"""Studio hands: the finishing doors, notes and reading."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from services import film_door as door
from services import studio_hands as hands


@pytest.fixture
def house(tmp_path):
    skills = tmp_path / "skills"
    (skills / "garden-log").mkdir(parents=True)
    (tmp_path / "vault").mkdir()
    (tmp_path / "prompts").mkdir()
    exe = tmp_path / "python.exe"
    exe.write_bytes(b"")
    kit = tmp_path / "kit"
    kit.mkdir()
    (kit / "take.js").write_text("//", encoding="utf-8")
    with patch.object(hands, "WORK", tmp_path / "work"), patch.object(hands, "SKILLS", skills), \
            patch.object(hands, "SKILL_EDITS_LOG", tmp_path / "studio" / "skill_edits.jsonl"), \
            patch.object(hands, "MEDIA_PY", exe), patch.object(hands, "FIGURE_KIT", kit), \
            patch.object(hands, "_read_roots", lambda: [tmp_path]), \
            patch.object(hands, "_note_roots", lambda: [tmp_path / "vault", skills, tmp_path / "prompts"]), \
            patch.object(hands, "ROOT", tmp_path / "anam"), \
            patch.object(door, "JOBS", tmp_path / "jobs"):
        yield tmp_path


def _picture(path: Path, size=(400, 200)) -> Path:
    Image.new("RGB", size, (200, 80, 80)).save(path)
    return path


# ── pictures ──

def test_resize_and_crop_make_new_files_and_leave_the_original(house):
    src = _picture(house / "art.png")
    small = hands.picture_finish("rowan", [str(src)], "resize", {"longest": 100})
    assert (small["width"], small["height"]) == (100, 50) and Path(small["path"]).is_file()
    part = hands.picture_finish("rowan", [str(src)], "crop", {"box": "0,0,0.5,1"})
    assert (part["width"], part["height"]) == (200, 200)
    assert Image.open(src).size == (400, 200)
    with pytest.raises(hands.StudioRefused, match="never overwrites"):
        hands.picture_finish("rowan", [str(src)], "resize", {"longest": 100})


def test_picture_finish_refuses_what_it_cannot_do(house):
    src = _picture(house / "art.png")
    for images, do, options in (([str(src)], "sparkle", {}), ([], "resize", {}), ([str(src)], "resize", {}),
                                ([str(src)], "crop", {"box": "0,0,900,900"}), ([str(src)], "crop", {"box": "left"})):
        with pytest.raises(hands.StudioRefused):
            hands.picture_finish("rowan", images, do, options)
    note = house / "note.txt"
    note.write_text("x", encoding="utf-8")
    with pytest.raises(hands.StudioRefused, match="isn't a picture"):
        hands.picture_finish("rowan", [str(note)], "resize", {"longest": 10})


def test_upscale_is_a_heavy_job_that_wakes_its_maker(house):
    src = _picture(house / "poster.png")
    job = hands.picture_finish("atlas", [str(src)], "upscale", {"print_width_in": 5.5}, _spawn=lambda *a: 7)
    assert job["kind"] == "command" and job["heavy"] is True and job["out"].endswith("poster_x2.png")
    cmd = job["steps"][0]["cmd"]
    assert "-I" in cmd and cmd[cmd.index("--dpi-width-in") + 1] == "5.5" and "--force" not in cmd
    woke = []

    def fake_step(cmd, cwd, log, deadline):
        Path(job["out"]).write_bytes(b"bigger")
        return 0

    with patch.object(hands, "_run_step", fake_step):
        done = hands.run(job["job_id"], _arm=lambda who, text: woke.append((who, text)) or {"timer_id": 3})
    assert done["status"] == "done" and woke[0][0] == "Atlas" and "upscale finished" in woke[0][1]
    assert not (house / "jobs" / hands.HEAVY_LOCK_NAME).exists()


def test_a_command_job_that_makes_nothing_fails_and_still_wakes(house):
    src = _picture(house / "poster.png")
    job = hands.picture_finish("atlas", [str(src)], "upscale", {}, _spawn=lambda *a: 7)
    woke = []
    with patch.object(hands, "_run_step", lambda *a: 1):
        done = hands.run(job["job_id"], _arm=lambda who, text: woke.append(text) or {})
    assert done["status"] == "failed" and "exited 1" in done["error"] and "did NOT finish" in woke[0]


def test_figure_take_plans_frames_then_an_mp4_at_the_takes_own_fps(house):
    take = house / "wave_hello.json"
    take.write_text(json.dumps({"fps": 24, "frames": []}), encoding="utf-8")
    job = hands.figure_take("sage", str(take), _spawn=lambda *a: 7)
    first, second = job["steps"]
    assert first["cmd"][1:3] == ["take.js", str(take)] and first["cwd"] == str(house / "kit")
    assert second["cmd"][second["cmd"].index("-framerate") + 1] == "24" and job["out"].endswith(".mp4")
    peek = hands.figure_take("sage", str(take), only="0,50", _spawn=lambda *a: 7)
    assert len(peek["steps"]) == 1 and peek["steps"][0]["cmd"][-1] == "0,50" and peek["out"] == ""
    with pytest.raises(hands.StudioRefused, match="frame numbers"):
        hands.figure_take("sage", str(take), only="0; rm -rf", _spawn=lambda *a: 7)


def test_print_make_and_words_check_refuse_before_running_anything(house):
    doc = house / "kit.txt"
    doc.write_text("x", encoding="utf-8")
    with patch.object(hands, "_script", lambda *a, **k: pytest.fail("ran a script")):
        with pytest.raises(hands.StudioRefused, match="html or .md"):
            hands.print_make("atlas", "book", str(doc))
        with pytest.raises(hands.StudioRefused, match="script as a .json"):
            hands.print_make("atlas", "comic", str(doc))
        with pytest.raises(hands.StudioRefused, match="book .* or comic"):
            hands.print_make("atlas", "poster", str(doc))
        page = house / "kit.html"
        page.write_text("<p>x</p>", encoding="utf-8")
        with pytest.raises(hands.StudioRefused, match="size looks like"):
            hands.print_make("atlas", "book", str(page), options={"size": "big; rm"})
        with pytest.raises(hands.StudioRefused, match="exactly two words"):
            hands.words_check("river", "river shiver quiver", "rhyme")
        with pytest.raises(hands.StudioRefused, match="kind should be"):
            hands.words_check("river", "a line", "vibes")
        with pytest.raises(hands.StudioRefused, match="ONE name|one name"):
            hands.portrait_meter("atlas", str(_picture(house / "p.png")), "claude and juniper")


def test_words_check_say_reads_plain_lines_as_a_verse_and_each_kind_has_its_own_next_step(house):
    import subprocess
    seen = {}

    def fake_run(cmd, timeout=120, cwd=None):
        sheet = Path(cmd[-1]).read_text(encoding="utf-8")
        seen["sheet"] = sheet
        # what scan_lyrics.py prints: L<line in the file> [<section>]: <line>
        n = sheet.splitlines().index("a postcard to NASA") + 1
        return subprocess.CompletedProcess(cmd, 1, stdout=f"ACRONYM NASA\n  L{n} [Verse]: a postcard to NASA\n", stderr="")

    with patch.object(hands, "_run", fake_run), patch.object(hands, "SAY_SCANNER", "say.py"):
        plain =hands.words_check("river", "a first line\na postcard to NASA", "say")
        assert seen["sheet"].startswith("[Verse]\n")
        assert "L2: a postcard to NASA" in plain["result"] and "[Verse]" not in plain["result"]
        assert "tag" not in plain["result"].lower() and "tag" not in plain["next_step"].lower()
        tagged = hands.words_check("river", "[Chorus]\na postcard to NASA", "say")
        assert seen["sheet"] == "[Chorus]\na postcard to NASA\n"
        assert "L2 [Verse]" in tagged["result"]                    # a sheet with its own tags is left as it is
    steps = {k: hands.WORDS_NEXT_STEP[k] for k in ("scan", "ends", "rhyme", "say")}
    assert len(set(steps.values())) == 4 and "one-syllable" in steps["scan"]
    assert "one-syllable" not in steps["say"] and "Suno" in steps["say"]


# ── notes ──

def test_note_write_appends_and_edits_in_utf8(house):
    note = house / "vault" / "watch.md"
    hands.note_write("claude", str(note), append="# watch\nchère 日本語 ❤", create=True)
    hands.note_write("claude", str(note), append="second line")
    assert note.read_text(encoding="utf-8") == "# watch\nchère 日本語 ❤\nsecond line\n"
    assert not list(note.parent.glob("*.bak-*"))                       # a plain append needs no backup
    out = hands.note_write("claude", str(note), find="second line", replace="second line, kept")
    assert "kept" in note.read_text(encoding="utf-8") and Path(out["backup"]).is_file()
    with pytest.raises(hands.StudioRefused, match="matched 2 places"):
        hands.note_write("claude", str(note), find="ch", replace="x")       # "watch" and "chère"
    with pytest.raises(hands.StudioRefused, match="matched nothing in .*read_text shows the exact words") as none:
        hands.note_write("claude", str(note), find="not there", replace="x")
    assert "longer piece" not in str(none.value)          # that advice is for too MANY matches
    with pytest.raises(hands.StudioRefused, match="either append"):
        hands.note_write("claude", str(note), append="a", find="b")


def test_a_skill_edit_keeps_one_backup_and_is_logged_with_a_name(house):
    skill = house / "skills" / "garden-log" / "SKILL.md"
    skill.write_text("water the beans\n", encoding="utf-8")
    (skill.parent / "SKILL.md.bak-2025-02-01").write_text("older", encoding="utf-8")
    out = hands.note_write("ember", str(skill), append="- 3 Mar: beans are up")
    backups = list(skill.parent.glob("SKILL.md.bak-*"))
    assert len(backups) == 1 and backups[0].read_text(encoding="utf-8") == "water the beans\n"
    row = json.loads((house / "studio" / "skill_edits.jsonl").read_text(encoding="utf-8").strip())
    assert row["who"] == "Ember" and row["action"] == "append" and row["backup"] == out["backup"]
    assert "shared skill changed" in out["note"]


def test_note_write_never_touches_prompts_code_or_folders_outside_its_roots(house):
    prompt = house / "prompts" / "claude.md"
    prompt.write_text("who I am", encoding="utf-8")
    with pytest.raises(hands.StudioRefused, match="isn't a note"):
        hands.note_write("claude", str(prompt), append="x")
    code = house / "vault" / "tool.py"
    with pytest.raises(hands.StudioRefused, match="isn't a note"):
        hands.note_write("claude", str(code), append="x", create=True)
    with pytest.raises(hands.StudioRefused, match="outside the folders"):
        hands.note_write("claude", str(house / "elsewhere.md"), append="x", create=True)
    with pytest.raises(hands.StudioRefused, match="no file"):
        hands.note_write("claude", str(house / "vault" / "missing.md"), append="x")
    with pytest.raises(hands.StudioRefused):
        hands.note_write("mallory", str(house / "vault" / "a.md"), append="x", create=True)
    assert prompt.read_text(encoding="utf-8") == "who I am"


# ── reading ──

def test_read_text_strips_html_reads_ranges_and_refuses_secrets(house):
    page = house / "vault" / "post.html"
    page.write_text("<html><head><style>p{}</style></head><body><h1>Notes</h1><p>caf&eacute; &amp; "
                    "čaj</p><script>x()</script></body></html>", encoding="utf-8")
    text = hands.read_text(str(page))["text"]
    assert text == "Notes\ncafé & čaj"
    assert "<h1>" in hands.read_text(str(page), strip_html=False)["text"]
    long = house / "vault" / "long.md"
    long.write_text("\n".join(f"line {n}" for n in range(1, 101)), encoding="utf-8")
    part = hands.read_text(str(long), start_line=40, lines=3)
    assert part["text"] == "line 40\nline 41\nline 42" and part["total_lines"] == 100
    cut = hands.read_text(str(long), max_chars=200)
    assert cut["truncated"] is True and "start_line=" in cut["next_step"]
    env = house / "vault" / ".env"
    env.write_text("KEY=1", encoding="utf-8")
    with pytest.raises(hands.StudioRefused, match="isn't a text file"):
        hands.read_text(str(env))
