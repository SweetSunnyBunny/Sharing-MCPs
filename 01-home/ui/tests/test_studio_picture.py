"""Studio picture: palettes, one LUT for stills and video, video dressing, shot maps and the
music-video assembler. No network, no real HyperFrames, no real kino."""

import json
import re
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from services import film_door as door
from services import studio_hands as hands
from services import studio_picture as sp


@pytest.fixture
def house(tmp_path):
    kino = tmp_path / "kino.exe"
    kino.write_bytes(b"")
    with patch.object(hands, "WORK", tmp_path / "work"), \
            patch.object(hands, "SONGS", tmp_path / "songs"), \
            patch.object(hands, "KINO", kino), \
            patch.object(hands, "HF_FONTS", tmp_path / "fonts"), \
            patch.object(hands, "_read_roots", lambda: [tmp_path]), \
            patch.object(sp, "LUTS", tmp_path / "luts"), \
            patch.object(door, "FILMS", tmp_path / "films"), \
            patch.object(door, "JOBS", tmp_path / "jobs"):
        (tmp_path / "films").mkdir()
        yield tmp_path


def _no_subprocess(*a, **k):
    raise AssertionError("nothing should have run")


# ── colour ──

def test_palette_of_a_known_two_colour_picture(house):
    im = Image.new("RGB", (300, 100), (200, 40, 40))
    im.paste((30, 60, 160), (0, 0, 100, 100))
    im.save(house / "two.png")
    r = sp.picture_palette("rowan", str(house / "two.png"), 4)
    top = r["colors"][:2]
    assert top[0]["hex"] == "#C82828" and abs(top[0]["share"] - 0.667) < 0.02
    assert top[1]["hex"] == "#1E3CA0" or abs(top[1]["rgb"][2] - 160) <= 3
    assert abs(top[1]["share"] - 0.333) < 0.02
    assert Path(r["swatch"]).is_file() and r["read_from"] == "picture"
    assert set(r["lyric_colors"]) >= {"pill", "text", "glow", "bg_from", "bg_to"}


def test_contrast_numbers_and_the_cream_on_teal_fallback():
    assert sp.contrast((255, 255, 255), (0, 0, 0)) == 21.0
    assert sp.luminance((0, 0, 0)) == 0
    greys = [{"rgb": [128, 128, 128], "share": 0.6}, {"rgb": [110, 110, 110], "share": 0.4}]
    out = sp.lyric_colors(greys)
    assert out["fell_back"] is True and out["text"] == "#FFF6E6" and out["pill"] == "rgba(43,121,112,0.90)"
    assert "hard to read" in out["why"]
    bright = [{"rgb": [20, 30, 60], "share": 0.5}, {"rgb": [200, 120, 40], "share": 0.3},
              {"rgb": [250, 245, 230], "share": 0.2}]
    good = sp.lyric_colors(bright)
    assert good["fell_back"] is False
    assert good["contrast"]["text_on_pill"] >= 4.5 and good["contrast"]["text_on_backdrop"] >= 4.5
    css = sp.hf_style_overrides(good)
    assert ".pill { background: rgba(" in css and good["text"] in css
    with pytest.raises(hands.StudioRefused):
        sp.hf_style_overrides(dict(good, pill="red; } body { x"))


def test_cube_files_are_real_cubes(house):
    path = sp.look_cube("warm")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == 'TITLE "warm"' and lines[1] == "LUT_3D_SIZE 17"
    assert lines[2] == "DOMAIN_MIN 0.0 0.0 0.0" and lines[3] == "DOMAIN_MAX 1.0 1.0 1.0"
    assert len(lines) == 4 + 17 ** 3
    assert all(0 <= float(x) <= 1 for row in lines[4:] for x in row.split())
    ident = house / "ident.cube"
    ident.write_text(sp.identity_cube(5), encoding="utf-8")
    size, rows = sp.read_cube(ident)
    assert size == 5 and len(rows) == 125
    for i, (r, g, b) in enumerate(rows):            # red changes fastest, every channel climbs
        assert (r, g, b) == pytest.approx(((i % 5) / 4, (i // 5 % 5) / 4, (i // 25) / 4))
    one_d = house / "flat.cube"
    one_d.write_text("LUT_1D_SIZE 2\n0 0 0\n1 1 1\n", encoding="utf-8")
    with pytest.raises(hands.StudioRefused, match="1D"):
        sp.read_cube(one_d)
    short = house / "short.cube"
    short.write_text("LUT_3D_SIZE 2\n0 0 0\n", encoding="utf-8")
    with pytest.raises(hands.StudioRefused, match="rows"):
        sp.read_cube(short)
    with pytest.raises(hands.StudioRefused):
        sp.look_cube("sepia-ish")


def test_grading_a_still_with_one_lut(house):
    Image.new("RGB", (40, 20), (100, 120, 140)).save(house / "frame.png")
    ident = house / "ident.cube"
    ident.write_text(sp.identity_cube(9), encoding="utf-8")
    same = sp.picture_grade("juniper", str(house / "frame.png"), lut=str(ident))
    px = Image.open(same["path"]).getpixel((5, 5))
    assert all(abs(a - b) <= 1 for a, b in zip(px, (100, 120, 140)))
    warm = sp.picture_grade("juniper", str(house / "frame.png"), look="warm")
    r, g, b = Image.open(warm["path"]).getpixel((5, 5))
    assert r > 100 and b < 140
    half = sp.picture_grade("juniper", str(house / "frame.png"), look="warm", strength=0.5)
    hr, _, hb = Image.open(half["path"]).getpixel((5, 5))
    assert 100 < hr < r and b < hb < 140
    with pytest.raises(hands.StudioRefused, match="never overwrites"):
        sp.picture_grade("juniper", str(house / "frame.png"), look="warm")
    assert Image.open(house / "frame.png").getpixel((5, 5)) == (100, 120, 140)
    assert not list((hands.WORK / "juniper" / "graded").glob("*.cube"))     # the strength cube is cleaned up


def test_grading_refuses_before_anything_runs(house):
    Image.new("RGB", (8, 8)).save(house / "p.png")
    (house / "notes.txt").write_text("x", encoding="utf-8")
    with patch.object(sp.subprocess, "run", _no_subprocess):
        for kwargs in ({}, {"lut": "x.cube", "look": "warm"}, {"look": "warm", "strength": 0},
                       {"look": "warm", "strength": 2}, {"look": "neon"}, {"look": "warm", "strength": "lots"}):
            with pytest.raises(hands.StudioRefused):
                sp.picture_grade("juniper", str(house / "p.png"), **kwargs)
        with pytest.raises(hands.StudioRefused, match="isn't a png"):
            sp.picture_grade("juniper", str(house / "notes.txt"), look="warm")
        with pytest.raises(hands.StudioRefused, match="outside"):
            sp.picture_grade("juniper", r"C:\Windows\win.ini", look="warm")
        for n in (1, 13, "many"):
            with pytest.raises(hands.StudioRefused):
                sp.picture_palette("juniper", str(house / "p.png"), n)
    assert not (hands.WORK / "juniper" / "graded").exists()


def test_video_grade_command_never_overwrites_and_matches_the_still_interpolation(house):
    cmd = sp.grade_video_command(Path("C:/in.mp4"), "warm.cube", Path("C:/out.mp4"))
    assert "-n" in cmd and "-y" not in cmd
    assert "lut3d=file=warm.cube:interp=trilinear" in cmd
    with pytest.raises(hands.StudioRefused):
        sp.grade_video_command(Path("C:/in.mp4"), "C:/my luts/x.cube", Path("C:/out.mp4"))


def _encode_of(cmd):
    return {k: cmd[cmd.index(k) + 1] for k in ("-c:v", "-crf", "-preset", "-maxrate", "-bufsize", "-pix_fmt", "-c:a")}


def test_grade_and_grain_encode_to_a_sane_size(house):
    # Without these settings a 10 s clip could come out over 100 MB with grain or a grade.
    grade = _encode_of(sp.grade_video_command(Path("C:/in.mp4"), "warm.cube", Path("C:/out.mp4")))
    assert grade == {"-c:v": "libx264", "-crf": "18", "-preset": "medium", "-maxrate": "12M",
                     "-bufsize": "24M", "-pix_fmt": "yuv420p", "-c:a": "copy"}
    # Grain's encode is checked with video_dress, in tests/test_studio_dress.py.


def test_video_replies_carry_megabytes_and_the_time_it_took(house):
    (house / "clip.mp4").write_bytes(b"v")
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if len(calls) == 1 and "copy" in cmd:      # mp4 can't hold this sound as it is
            Path(cmd[-1]).write_bytes(b"half")
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="codec not supported")
        Path(cmd[-1]).write_bytes(b"x" * 2_097_152)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    from services import studio_dress
    stand_in = {"seconds": 3.0, "has_audio": True, "has_video": True, "width": 640, "height": 360, "fps": 25.0}
    with patch.object(sp.subprocess, "run", fake_run), patch.object(studio_dress, "_probe", lambda p: dict(stand_in)), \
            patch.object(hands, "_ffprobe", lambda p: {"format": {"duration": "3.0"}, "streams": []}):
        r = studio_dress.video_dress("river", "grain", str(house / "clip.mp4"), {}, out_name="grained")
        assert r["megabytes"] == 2.0 and isinstance(r["took_seconds"], float)
        assert calls[1][calls[1].index("-c:a") + 1] == "aac"                  # the one retry made it aac
        g = sp.picture_grade("river", str(house / "clip.mp4"), look="warm")
        assert g["kind"] == "video" and g["megabytes"] == 2.0 and "took_seconds" in g
        assert "seconds" in r and "seconds" in g      # a graded clip states its length, as video_dress does


# ── video_dress ──
# Its verbs live in services/studio_dress.py and are tested in tests/test_studio_dress.py.
# The env cleaner they share is tested here.

def test_clean_env_takes_the_keys_out():
    with patch.dict("os.environ", {"ANTHROPIC_API_KEY": "k", "OPENAI_API_KEY": "k", "HF_TOKEN": "t",
                                   "DB_PASSWORD": "p", "CLIENT_SECRET": "s", "PATH": "C:/bin"}):
        env = sp.clean_env()
    assert not {"ANTHROPIC_API_KEY", "OPENAI_API_KEY", "HF_TOKEN", "DB_PASSWORD", "CLIENT_SECRET"} & set(env)
    assert env["PATH"] == "C:/bin" and env["PYTHONIOENCODING"] == "utf-8"


# ── shot_map ──

def _timed_song(house, *, check=None) -> Path:
    song = house / "Rain Song.mp3"
    song.write_bytes(b"ID3 not really a song")
    cache = hands.cache_dir(song, "Rain Song")
    cache.mkdir(parents=True)
    lines = [{"section": "Intro", "text": "(rain)", "start": 4.0, "end": 6.0, "cover": 1.0},
             {"section": "Verse 1", "text": "first <b>&\"line\"", "start": 10.0, "end": 12.0, "cover": 1.0},
             {"section": "Verse 1", "text": "second line", "start": 13.0, "end": 15.0, "cover": 0.3},
             {"section": "Chorus", "text": "chorus one", "start": 20.0, "end": 22.0, "cover": 1.0},
             {"section": "Verse 2", "text": "third line", "start": 30.0, "end": 32.0, "cover": 1.0},
             {"section": "Chorus", "text": "chorus two", "start": 40.0, "end": 42.0, "cover": 1.0},
             {"section": "Chorus", "text": "untimed tail", "cover": 0.0}]
    (cache / "song.lines.json").write_text(json.dumps(lines), encoding="utf-8")
    (cache / "timing.json").write_text(json.dumps({"downbeats": [i * 2.0 for i in range(30)],
                                                   "beats": []}), encoding="utf-8")
    if check is not None:
        (cache / "song.check.json").write_text(json.dumps(check), encoding="utf-8")
    return song


def test_shot_map_from_a_small_timed_song(house):
    song = _timed_song(house, check={"unsheeted": [{"from": 44.0, "to": 52.0, "seconds": 8.0}]})
    with patch.object(sp, "_seconds", lambda p: 60.0):
        r = sp.shot_map("sage", str(song), title="Rain Song Video")
    md = Path(r["shot_map"]).read_text(encoding="utf-8")
    assert "## INTRO · 0:00.0 – 0:10.0 · 10 s · 5 bars" in md
    assert "## VERSE 1 · 0:10.0 – 0:20.0" in md and "## CHORUS 1 · 0:20.0 – 0:30.0" in md
    assert "## CHORUS 2 · 0:40.0 – 1:00.0" in md and "## VERSE 2" in md
    assert '*"second line"* `0:13.0` **[CHECK]**: shot: ' in md
    assert "*(time guessed)*" in md and "**Shot:** " in md
    assert "Check before you plan:" in md and '"second line"' in md.split("---")[0]
    assert "0:44.0 to 0:52.0" in md.split("---")[0]
    data = json.loads(Path(r["shots_json"]).read_text(encoding="utf-8"))
    assert [s["name"] for s in data["sections"]] == ["INTRO", "VERSE 1", "CHORUS 1", "VERSE 2", "CHORUS 2"]
    assert data["sections"][0]["start"] == 0 and data["sections"][-1]["end"] == 60.0
    assert all(s["clip"] == "" for s in data["sections"]) and data["unsheeted"]
    with patch.object(sp, "_seconds", lambda p: 60.0):
        again = sp.shot_map("sage", str(song), title="Rain Song Video",
                            shots=[{"name": "open", "start": 0, "end": 25}, {"name": "rest", "start": 25, "end": 60}])
    assert again["shot_map"].endswith("shot_map_2.md") and again["shots_json"].endswith("shots_2.json")
    assert again["sections"] == 2 and Path(r["shot_map"]).read_text(encoding="utf-8") == md


def test_shot_map_says_when_the_singing_check_has_not_run(house):
    song = _timed_song(house)
    with patch.object(sp, "_seconds", lambda p: 60.0), patch.object(hands, "_ensure_checked", lambda c: None):
        r = sp.shot_map("sage", str(song))
    md = Path(r["shot_map"]).read_text(encoding="utf-8")
    assert "hasn't run on this song yet" in md
    # never an empty list that reads as "none"
    assert r["unsheeted"] is None and "hasn't run" in r["unsheeted_note"]


def test_shot_map_runs_the_check_itself_and_marks_the_stretches_in_their_section(house):
    song = _timed_song(house)
    ran = []

    def check(cache):
        ran.append(cache)
        (cache / "song.check.json").write_text(json.dumps(
            {"unsheeted": [{"from": 44.0, "to": 52.0, "seconds": 8.0}]}), encoding="utf-8")

    with patch.object(sp, "_seconds", lambda p: 60.0), patch.object(hands, "_ensure_checked", check):
        r = sp.shot_map("sage", str(song))
    md = Path(r["shot_map"]).read_text(encoding="utf-8")
    assert ran and r["unsheeted"] == [{"from": 44.0, "to": 52.0, "seconds": 8.0}]
    chorus2 = md.split("## CHORUS 2")[1]
    assert "*(singing with no words on the sheet 0:44.0-0:52.0)*: shot: " in chorus2
    assert chorus2.index('"chorus two"') < chorus2.index("singing with no words")     # in time order
    header = md.split("---")[0]
    assert max(len(l) for l in header.splitlines()) < 130                               # short lines
    assert "nothing in a fresh map is" in header


def test_shot_map_says_when_the_singing_check_could_not_run(house):
    song = _timed_song(house, check={"unsheeted": [], "error": "FileNotFoundError: no vocal stem"})
    with patch.object(sp, "_seconds", lambda p: 60.0):
        r = sp.shot_map("sage", str(song))
    assert r["unsheeted"] is None and "could not run" in r["unsheeted_note"]
    assert "could not run" in Path(r["shot_map"]).read_text(encoding="utf-8")


def test_shot_map_refuses_an_untimed_song_and_bad_spans(house):
    song = house / "Quiet.mp3"
    song.write_bytes(b"x")
    with pytest.raises(hands.StudioRefused, match="song_prepare"):
        sp.shot_map("sage", str(song))
    timed = _timed_song(house)
    with patch.object(sp, "_seconds", lambda p: 60.0):
        for spans in ([{"start": 0, "end": 30}, {"start": 20, "end": 40}], [{"start": 50, "end": 70}],
                      [{"start": 5, "end": 2}], [{"start": "soon", "end": 3}]):
            with pytest.raises(hands.StudioRefused):
                sp.shot_map("sage", str(timed), shots=spans)


# ── music_video_assemble ──

def _clips(house):
    (house / "a.mp4").write_bytes(b"video a")
    (house / "b.mp4").write_bytes(b"video b")
    Image.new("RGB", (32, 18), (40, 70, 110)).save(house / "still.png")


def _length(p):
    return 60.0 if Path(p).suffix == ".mp3" else 8.0


PASS = lambda project: ({"errors": 0, "warnings": 3, "runtime_errors": 0, "passed": True}, "Check passed")


def test_assemble_writes_a_project_that_keeps_the_contract(house):
    song = _timed_song(house)
    _clips(house)
    shots = [{"start": 3, "clip": str(house / "a.mp4")}, {"start": 20, "end": 26, "clip": str(house / "still.png")},
             {"start": 30, "end": 50, "clip": str(house / "b.mp4")}]
    with patch.object(sp, "_seconds", _length):
        r = sp.music_video_assemble("avery", str(song), "Rain & Song", shots, look="pills", made_for="owner",
                                    _check=PASS)
    project = Path(r["folder"])
    assert r["project"] == "hf-mv-rain-song" and project.parent == door.FILMS
    assert sorted(p.name for p in (project / "assets").iterdir()) == ["shot_01.mp4", "shot_02.png", "shot_03.mp4", "song.mp3"]
    html = (project / "index.html").read_text(encoding="utf-8")
    assert html.count("gsap.timeline(") == 1 and html.count('window.__timelines["main"] = tl;') == 1
    assert 'data-composition-id="main"' in html
    assert re.search(r'<audio id="song" src="assets/song\.mp3" data-start="0" data-duration="60\.000"', html)
    videos = re.findall(r"<video [^>]*>", html)
    assert len(videos) == 2
    for v in videos:
        assert " muted" in v and " playsinline" in v and "data-start=" in v and "crossorigin" not in v
    assert re.search(r'id="shot-1"[^>]*data-start="3\.000" data-duration="8\.000"', html)   # its own length
    assert re.search(r'id="shot-3"[^>]*data-start="30\.000" data-duration="8\.000"', html)  # capped to the clip
    for section in re.findall(r"<section .*?</section>", html, re.S):
        assert "<video" not in section                    # never a video inside a timed wrapper
    assert 'tl.fromTo("#shot-2-img", {scale: 1.0}, {scale: 1.08' in html
    assert "first &lt;b&gt;&amp;&quot;line&quot;" in html and "<b>&" not in html
    assert "Rain &amp; Song" in html
    for banned in ("Math.random", "repeat: -1", "repeat:-1", "<br", "Date.now", "performance.now"):
        assert banned not in html
    record = json.loads((project / "shots.json").read_text(encoding="utf-8"))
    assert record["made_for"] == "owner" and record["gaps"][0] == {"from": 0.0, "to": 3}
    assert any("ends early" in n for n in r["notes"])
    assert "film_render_start(studio='hyperframes', composition='hf-mv-rain-song'" in r["next_step"]
    assert json.loads((project / "lines.json").read_text(encoding="utf-8"))["lines"]
    with patch.object(sp, "_seconds", _length):
        with pytest.raises(hands.StudioRefused, match="never overwrites"):
            sp.music_video_assemble("avery", str(song), "Rain & Song", shots, _check=PASS)
        v2 = sp.music_video_assemble("avery", str(song), "Rain & Song", shots, version="v2", lyrics=False,
                                     look="kinetic", _check=PASS)
    html2 = (Path(v2["folder"]) / "index.html").read_text(encoding="utf-8")
    assert v2["project"] == "hf-mv-rain-song-v2" and 'class="pill' not in html2 and "line-0" not in html2


def test_assemble_takes_a_filled_shots_json(house):
    song = _timed_song(house)
    _clips(house)
    with patch.object(sp, "_seconds", _length):
        m = sp.shot_map("avery", str(song))
        data = json.loads(Path(m["shots_json"]).read_text(encoding="utf-8"))
        data["sections"][1]["clip"] = str(house / "a.mp4")
        data["sections"][2]["clip"] = str(house / "still.png")
        Path(m["shots_json"]).write_text(json.dumps(data), encoding="utf-8")
        r = sp.music_video_assemble("avery", str(song), "From The Map", m["shots_json"], _check=PASS)
    assert r["shots"] == 2 and sum("no clip yet" in n for n in r["notes"]) == 3


def test_assemble_refuses_plainly_and_leaves_nothing(house):
    song = _timed_song(house)
    _clips(house)
    a, s = str(house / "a.mp4"), str(house / "still.png")
    untimed = house / "Quiet.mp3"
    untimed.write_bytes(b"x")
    cases = [
        ((str(song), "T", [{"start": 0, "end": 10, "clip": a}, {"start": 5, "clip": s}]), "overlaps"),
        ((str(song), "T", [{"start": 58, "end": 70, "clip": s}]), "past the end"),
        ((str(song), "T", [{"start": 61, "clip": a}]), "past the end"),
        ((str(song), "T", [{"start": 0, "clip": str(house / "missing.mp4")}]), "There is no clip"),
        ((str(song), "T", [{"start": 0, "clip": r"C:\Windows\win.ini"}]), "outside"),
        ((str(song), "T", [{"start": 0, "clip": ""}]), "Not one shot"),
        ((str(song), "", [{"start": 0, "clip": a}]), "title"),
        ((str(untimed), "T", [{"start": 0, "clip": a}]), "isn't timed yet"),
    ]
    with patch.object(sp, "_seconds", _length):
        for args, said in cases:
            with pytest.raises(hands.StudioRefused, match=said):
                sp.music_video_assemble("avery", *args, _check=PASS)
        with pytest.raises(hands.StudioRefused, match="look"):
            sp.music_video_assemble("avery", str(song), "T", [{"start": 0, "clip": a}], look="disco", _check=PASS)
        failed = lambda project: ({"errors": 2, "warnings": 0, "passed": False}, "✗ media_missing_id: <audio>")
        with pytest.raises(hands.StudioRefused, match="2 error"):
            sp.music_video_assemble("avery", str(song), "T", [{"start": 0, "clip": a}], _check=failed)
    assert not any(door.FILMS.iterdir())


def test_check_counts_reads_the_hyperframes_summary():
    text = ("\x1b[33m  0 error(s), 48 warning(s), 0 info(s)\x1b[0m\n\nRuntime\n  ◇ 0 errors, 0 warnings\n\n"
            "Layout\n  ◇ 0 issues\n\n◇  Check passed\n")
    assert sp.check_counts(text) == {"errors": 0, "warnings": 48, "runtime_errors": 0, "passed": True}
    assert sp.check_counts("2 error(s), 1 warning(s)\nCheck failed")["passed"] is False
    clean = "Lint\n  ◇ 0 errors, 0 warnings\n\nRuntime\n  ◇ 0 errors, 0 warnings\n\n◇  Check passed\n"
    assert sp.check_counts(clean) == {"errors": 0, "warnings": 0, "runtime_errors": 0, "passed": True}


def test_the_tools_register():
    import asyncio
    from fastmcp import FastMCP
    m = FastMCP("t")
    sp.register(m)
    tools = asyncio.run(m.get_tools())
    names = set(tools if isinstance(tools, dict) else [t.name for t in tools])
    assert {"picture_palette", "picture_grade", "video_dress", "shot_map", "music_video_assemble"} <= names
