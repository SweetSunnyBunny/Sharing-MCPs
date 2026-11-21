"""Music-reactive backdrops and frame shapes for the HyperFrames lyric video and the music-video
assembler. No network, no real HyperFrames render."""

import json
import re
import shutil
import subprocess
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from PIL import Image

from services import film_door as door
from services import studio_hands as hands
from services import studio_picture as sp

NODE = Path(shutil.which("node") or "node-not-found")
LINES = [{"section": "Verse", "text": "one", "cover": 1.0, "start": 4.0, "end": 6.0},
         {"section": "Verse", "text": "a much longer line that has to wrap in a narrow frame", "cover": 1.0,
          "start": 8.0, "end": 11.0},
         {"section": "Chorus", "text": "three", "cover": 1.0, "start": 12.0, "end": 14.0}]
TIMING = {"beats": [0.5 * i for i in range(1, 60)], "downbeats": [2.0 * i for i in range(1, 15)]}
ENVELOPE = {"version": hands.ENVELOPE_VERSION, "hz": hands.ENVELOPE_HZ,
            "song": [20] * 150 + [95] * 151, "vocal": [0] * 150 + [90] * 151}
HF_ARGS = dict(title="Morning Tide", credit="words by River", background="", song="assets/song.mp3",
               seconds=30.0, lines=hands.lines_for_props(LINES, 30.0), downbeats=TIMING["downbeats"])


@pytest.fixture
def house(tmp_path):
    music = tmp_path / "Music"
    studio = tmp_path / "data" / "films" / "remotion-studio"
    for d in (music, studio / "out", studio / "src", studio / "public"):
        d.mkdir(parents=True)
    (studio / "package.json").write_text("{}", encoding="utf-8")
    (studio / "src" / "LyricVideo.tsx").write_text("//", encoding="utf-8")
    (music / "Morning Tide.mp3").write_bytes(b"tide" * 50)
    hf = tmp_path / "hf.cmd"
    hf.write_bytes(b"")
    with patch.object(hands, "MUSIC_HOME", music), patch.object(hands, "PACK_SONGS", tmp_path / "PackSongs"), \
            patch.object(hands, "PACK_LYRICS_DIR", tmp_path / "Shelf"), patch.object(hands, "SONGS", tmp_path / "songs"), \
            patch.object(hands, "WORK", tmp_path / "work"), patch.object(hands, "_read_roots", lambda: [tmp_path]), \
            patch.object(hands, "_seconds", lambda p: 30.0), patch.object(hands, "HF_FONTS", tmp_path / "no-fonts"), \
            patch.object(hands, "SONG_FOLDERS", tmp_path / "Videos"), \
            patch.object(door, "FILMS", tmp_path / "data" / "films"), patch.object(door, "HF_CMD", hf), \
            patch.object(door, "STUDIO", studio), patch.object(door, "JOBS", tmp_path / "jobs"):
        yield tmp_path


def _prepared(house):
    cache = hands.cache_dir(house / "Music" / "Morning Tide.mp3", "Morning Tide")
    cache.mkdir(parents=True)
    (cache / "song.lines.json").write_text(json.dumps(LINES), encoding="utf-8")
    (cache / "timing.json").write_text(json.dumps(TIMING), encoding="utf-8")
    return cache


def _script(html: str) -> str:
    return html.split("<script>")[-1].split("</script>")[0]


# ── the names other tools read ──

def test_the_vocabulary_constants_are_exactly_these():
    assert hands.BACKDROPS == ("", "bars", "wash", "pulse")
    assert hands.SHAPES == ("landscape", "square", "vertical")
    assert [hands.shape_size(s) for s in hands.SHAPES] == [(1920, 1080), (1080, 1080), (1080, 1920)]


def test_unknown_names_are_refused_with_the_list():
    with pytest.raises(hands.StudioRefused, match="bars, wash, pulse"):
        hands.check_backdrop("sparkles")
    with pytest.raises(hands.StudioRefused, match="landscape, square, vertical"):
        hands.check_shape("portrait")
    assert hands.check_backdrop("none") == "" and hands.check_backdrop(" Bars ") == "bars"
    assert hands.check_shape("") == "landscape"


# ── the page ──

def test_landscape_with_no_backdrop_is_todays_page_byte_for_byte():
    for look in hands.LOOKS:
        plain = hands.hf_index_html(**HF_ARGS, look=look)
        assert hands.hf_index_html(**HF_ARGS, look=look, shape="landscape", backdrop="", beats=TIMING["beats"],
                                   envelope=ENVELOPE) == plain
        assert "<style>" + hands.HF_STYLE + "    </style>" in plain
        assert 'data-width="1920" data-height="1080"' in plain and "bd-" not in plain


@pytest.mark.parametrize("shape", ["landscape", "square", "vertical"])
@pytest.mark.parametrize("backdrop", ["", "bars", "wash", "pulse"])
@pytest.mark.parametrize("look", ["pills", "kinetic"])
def test_every_backdrop_in_every_shape_makes_a_whole_deterministic_page(shape, backdrop, look, tmp_path):
    w, h = hands.shape_size(shape)
    html = hands.hf_index_html(**HF_ARGS, look=look, shape=shape, backdrop=backdrop, beats=TIMING["beats"],
                               envelope=ENVELOPE)
    assert f'data-width="{w}" data-height="{h}"' in html and f'content="width={w}, height={h}"' in html
    assert html == hands.hf_index_html(**HF_ARGS, look=look, shape=shape, backdrop=backdrop,
                                       beats=TIMING["beats"], envelope=ENVELOPE)          # same in, same out
    for banned in ("Math.random", "Date.now", "performance.now", "requestAnimationFrame", "setTimeout",
                   "setInterval", "onUpdate", "repeat: -1", "AudioContext", "<br"):
        assert banned not in html
    back = html.split('<div id="back">')[1].split('<div id="stage">')[0]
    if backdrop:
        assert f"// backdrop: {backdrop}" in html and 'class="bd"' in back      # under the words, in #back
    if shape != "landscape":
        assert hands.shape_css(shape) in html and "overflow-wrap: anywhere" in html
    if NODE.is_file():
        js = tmp_path / "page.js"           # the page's script must at least parse
        js.write_text(_script(html), encoding="utf-8")
        proc = subprocess.run([str(NODE), "--check", str(js)], capture_output=True, text=True, timeout=60)
        assert proc.returncode == 0, proc.stderr


def test_backdrops_work_over_a_background_picture_and_in_the_song_colours():
    cover = {"pill": "rgba(90,40,120,0.90)", "text": "#FFF2FA", "glow": "rgba(255,180,220,0.14)",
             "bg_from": "#0a0610", "bg_to": "#2a1830"}
    html = hands.hf_index_html(**dict(HF_ARGS, background="assets/bg_x.png"), look="pills", backdrop="pulse",
                               beats=TIMING["beats"], envelope=ENVELOPE, palette=cover)
    back = html.split('<div id="back">')[1]
    assert back.index('id="bg"') < back.index('class="veil"') < back.index('id="bd-pulse"')
    assert "rgba(255,180,220,0.50)" in html                                  # the cover's glow, not the house's


def _pulse_rows(html):
    data = re.search(r"var P = \[([^\]]*)\]", html).group(1)
    nums = [float(x) for x in data.split(",")]
    return [nums[i:i + 7] for i in range(0, len(nums), 7)]


def test_the_pulse_is_one_unbroken_chain_stronger_on_downbeats_and_when_loud():
    html = hands.hf_index_html(**HF_ARGS, look="pills", backdrop="pulse", beats=TIMING["beats"], envelope=ENVELOPE)
    rows = _pulse_rows(html)
    assert rows[0][0] == 0
    for a, b in zip(rows, rows[1:]):
        assert abs(a[0] + a[5] - b[0]) < 0.002          # no gaps: every frame sits inside exactly one tween
        assert abs(a[3] - b[1]) < 0.002 or b[6] == 1     # it starts where the last ended, unless a beat lands
    assert abs(rows[-1][0] + rows[-1][5] - 30.0) < 0.002
    peak = {r[0]: r[1] for r in rows if r[6] == 1}
    assert peak[4.0] > peak[4.5]                          # downbeat beats an ordinary beat (quiet half)
    assert peak[20.0] > peak[4.0] and peak[20.5] > peak[4.5]   # loud half beats the quiet half


def test_the_bars_are_one_tween_per_pair_driven_by_an_ease_and_the_wash_follows_the_loudness():
    bars = hands.hf_index_html(**HF_ARGS, look="pills", backdrop="bars", beats=TIMING["beats"], envelope=ENVELOPE,
                               shape="vertical")
    halves = hands._BAR_HALVES["vertical"]
    assert bars.count('class="bdb ') == 2 * halves and "ease: height(k, lean, taper)" in bars
    wash = hands.hf_index_html(**HF_ARGS, look="pills", backdrop="wash", beats=TIMING["beats"], envelope=ENVELOPE)
    a = [float(x) for x in re.search(r"A = \[([^\]]*)\]", wash).group(1).split(",")]
    opacity = a[0::2]
    quiet, loud = opacity[2:20], opacity[44:58]          # 1-10 s against 22-29 s
    assert min(loud) > max(quiet)


def test_no_envelope_still_makes_a_page():
    html = hands.hf_index_html(**dict(HF_ARGS, downbeats=[]), look="pills", backdrop="bars", beats=[], envelope=None)
    assert "// backdrop: bars" in html and "var BEAT = []" in html
    assert "var P = [0,0.06,1,0.06,1,30,0]" in hands.hf_index_html(
        **dict(HF_ARGS, downbeats=[]), look="pills", backdrop="pulse", beats=[], envelope=None)


# ── the envelope ──

def _wav(path: Path, seconds=4.0, rate=8000):
    t = np.arange(int(seconds * rate)) / rate
    amp = np.where(t < seconds / 2, 0.01, 0.6)
    x = (np.sin(2 * np.pi * 220 * t) * amp * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(x.tobytes())


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg isn't on this machine")
def test_the_envelope_is_plain_json_in_the_cache_and_made_once(tmp_path):
    song, vocal = tmp_path / "song.wav", tmp_path / "vocal.wav"
    _wav(song)
    _wav(vocal)
    cache = tmp_path / "cache"
    env = hands.song_envelope(cache, song, {"vocal": str(vocal)})
    kept = json.loads((cache / hands.ENVELOPE_NAME).read_text(encoding="utf-8"))
    assert kept == env and env["hz"] == hands.ENVELOPE_HZ and "vocal_is_song" not in env
    assert len(env["song"]) == 40 and max(env["song"][:18]) < min(env["song"][22:])
    with patch.object(hands, "_envelope_of", lambda p: pytest.fail("made again")):
        assert hands.song_envelope(cache, song, {"vocal": str(vocal)}) == env
    alone = hands.song_envelope(tmp_path / "cache2", song, {})
    assert alone["vocal_is_song"] is True and alone["vocal"] == alone["song"]


# ── lyric_video: shapes, names, studios ──

def test_each_shape_has_its_own_project_and_file_name(house):
    _prepared(house)
    jobs = {s: hands.lyric_video_plan("river", "morning tide", "Morning Tide", shape=s) for s in hands.SHAPES}
    assert jobs["landscape"]["project"] == "hf-lyric-morning-tide" and "out_name" not in jobs["landscape"]
    assert Path(jobs["landscape"]["out"]).name == "morning_tide.mp4"
    assert jobs["vertical"]["project"] == "hf-lyric-morning-tide-vertical"
    assert Path(jobs["vertical"]["out"]).name == "morning_tide_vertical.mp4"
    assert Path(jobs["square"]["out"]).name == "morning_tide_square.mp4"
    assert len({j["out"] for j in jobs.values()}) == 3 and len({j["project"] for j in jobs.values()}) == 3
    v2 = hands.lyric_video_plan("river", "morning tide", "Morning Tide", shape="vertical", version="v2")
    assert Path(v2["out"]).name == "morning_tide_vertical_v2.mp4"
    long = hands.hf_project_name("x" * 80, "vertical")
    assert long.endswith("-vertical") and len(long) <= 64


def test_remotion_refuses_backdrops_and_other_shapes_plainly(house):
    _prepared(house)
    with pytest.raises(hands.StudioRefused, match="Backdrops are HyperFrames only"):
        hands.lyric_video_plan("river", "morning tide", "Morning Tide", studio="remotion", backdrop="bars")
    with pytest.raises(hands.StudioRefused, match="landscape only"):
        hands.lyric_video_plan("river", "morning tide", "Morning Tide", studio="remotion", shape="vertical")
    with pytest.raises(hands.StudioRefused, match="bars, wash, pulse"):
        hands.lyric_video_plan("river", "morning tide", "Morning Tide", backdrop="lasers")
    assert hands.lyric_video_plan("river", "morning tide", "Morning Tide", studio="remotion")["shape"] == "landscape"


def test_a_vertical_pulse_video_is_written_and_rendered_under_its_own_name(house):
    cache = _prepared(house)
    job = hands.lyric_video_start("river", "morning tide", "Morning Tide", shape="vertical", backdrop="pulse",
                                  _spawn=lambda *a: 9)
    started = []
    with patch.object(hands, "song_envelope", lambda c, a, t: dict(ENVELOPE)):
        done = hands.run(job["job_id"], _render_start=lambda m, c, t, **kw: started.append((c, kw)) or {"job_id": "x-1"})
    assert done["status"] == "done"
    comp, kw = started[0]
    assert comp == "hf-lyric-morning-tide-vertical" and kw["out_name"] == "morning_tide_vertical"
    project = door.FILMS / comp
    html = (project / "index.html").read_text(encoding="utf-8")
    assert 'data-width="1080" data-height="1920"' in html and 'id="bd-pulse"' in html
    meta = json.loads((project / "lines.json").read_text(encoding="utf-8"))
    assert meta["shape"] == "vertical" and meta["backdrop"] == "pulse"
    # the landscape cut of the same film is untouched by it
    plain = hands.lyric_video_start("river", "morning tide", "Morning Tide", _spawn=lambda *a: 9)
    started.clear()
    hands.run(plain["job_id"], _render_start=lambda m, c, t, **kw: started.append((c, kw)) or {"job_id": "x-2"})
    assert started[0][0] == "hf-lyric-morning-tide" and "out_name" not in started[0][1]
    assert "bd-" not in (door.FILMS / "hf-lyric-morning-tide" / "index.html").read_text(encoding="utf-8")
    assert not (cache / hands.ENVELOPE_NAME).exists()          # no backdrop, no envelope made


# ── music_video_assemble ──

PASS = lambda project: ({"errors": 0, "warnings": 0, "runtime_errors": 0, "passed": True}, "Check passed")


def _mv_song(house):
    song = house / "Rain Song.mp3"
    song.write_bytes(b"ID3 not really a song")
    cache = hands.cache_dir(song, "Rain Song")
    cache.mkdir(parents=True)
    (cache / "song.lines.json").write_text(json.dumps(LINES), encoding="utf-8")
    (cache / "timing.json").write_text(json.dumps(TIMING), encoding="utf-8")
    (house / "a.mp4").write_bytes(b"video a")
    Image.new("RGB", (32, 18), (40, 70, 110)).save(house / "still.png")
    return song


def _length(p):
    return 30.0 if Path(p).suffix == ".mp3" else 8.0


def test_assemble_takes_a_shape_and_a_backdrop_for_the_gaps(house):
    song = _mv_song(house)
    shots = [{"start": 3, "clip": str(house / "a.mp4")}, {"start": 20, "end": 26, "clip": str(house / "still.png")}]
    with patch.object(sp, "_seconds", _length), patch.object(hands, "song_envelope", lambda c, a, t: dict(ENVELOPE)):
        r = sp.music_video_assemble("avery", str(song), "Rain Song", shots, shape="vertical", backdrop="bars",
                                    _check=PASS)
        plain = sp.music_video_assemble("avery", str(song), "Rain Song", shots, _check=PASS)
    assert r["project"] == "hf-mv-rain-song-vertical" and plain["project"] == "hf-mv-rain-song"
    html = (Path(r["folder"]) / "index.html").read_text(encoding="utf-8")
    assert 'data-width="1080" data-height="1920"' in html and "object-fit: cover" in html
    back = html.split('<div id="back">')[1].split("<video")[0]
    assert 'id="bd-bars"' in back                         # under the shots, so it shows in the gaps
    assert "out_name='rain_song_vertical'" in r["next_step"]
    record = json.loads((Path(r["folder"]) / "shots.json").read_text(encoding="utf-8"))
    assert record["shape"] == "vertical" and record["size"] == [1080, 1920] and record["backdrop"] == "bars"
    plain_html = (Path(plain["folder"]) / "index.html").read_text(encoding="utf-8")
    assert "bd-" not in plain_html and 'data-width="1920" data-height="1080"' in plain_html
    assert "out_name" not in plain["next_step"]
    with patch.object(sp, "_seconds", _length):
        with pytest.raises(hands.StudioRefused, match="bars, wash, pulse"):
            sp.music_video_assemble("avery", str(song), "T", shots, backdrop="glitter", _check=PASS)
        with pytest.raises(hands.StudioRefused, match="landscape, square, vertical"):
            sp.music_video_assemble("avery", str(song), "T", shots, shape="tall", _check=PASS)


def test_the_assembled_page_without_new_options_is_unchanged():
    shots = [{"id": "shot-1", "kind": "video", "src": "assets/shot_01.mp4", "start": 3.0, "end": 9.0}]
    args = dict(title="T", credit="", look="pills", song="assets/song.mp3", seconds=30.0, shots=shots,
                lines=HF_ARGS["lines"], downbeats=TIMING["downbeats"], colors=None)
    plain = sp.mv_index_html(**args)
    assert sp.mv_index_html(**args, shape="landscape", backdrop="", beats=TIMING["beats"], envelope=ENVELOPE) == plain
    assert '<div id="back"><div class="night"></div><div id="glow"></div></div>' in plain
