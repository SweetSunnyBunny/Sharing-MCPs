"""Clawd alive: the kit's own animation as an option beside the flat cut-out figures.

No real paint here: the renderer is faked, so these tests need no browser and no GPU."""

import json
import re
from pathlib import Path
from unittest.mock import patch

import pytest

from services import film_door
from services import studio_clawd as clawd
from services import studio_figures as figs
from services import studio_hands as hands
from services.studio_hands import StudioRefused

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def kit_ok():
    with patch.object(clawd, "need_kit", lambda: None):
        yield


@pytest.fixture
def house(tmp_path, kit_ok):
    films, jobs, cache = tmp_path / "films", tmp_path / "jobs", tmp_path / "clawd_cache"
    films.mkdir()
    jobs.mkdir()
    with patch.object(film_door, "FILMS", films), patch.object(film_door, "JOBS", jobs), \
            patch.object(clawd, "CACHE", cache), patch.object(film_door, "_need_hyperframes", lambda: None), \
            patch.object(hands, "_read_roots", lambda: [tmp_path]):
        yield tmp_path


# ── the kit's names, read as text ──────────────────────────────────────────

def test_the_kits_emotion_and_dance_names_are_all_known_here():
    """Fails when the kit's clawd.js names an emotion or dance this app does not know (keep the constant)."""
    text = clawd._kit_text("src/clawd.js")
    if not text:
        pytest.skip(f"the kit isn't at {clawd.KIT_DIR} on this machine")
    assert set(clawd.kit_emotions(text)) <= set(clawd._EMOTIONS_0AC8BF2)
    assert set(clawd.kit_styles(text)) <= set(clawd._STYLES_0AC8BF2)
    assert len(clawd.kit_emotions(text)) == 31 and "suspicious" in clawd.kit_emotions(text)


def test_names_are_read_from_source_text_without_running_it():
    src = ("const EMO = {\n  calm: { eyes: 'x', body: t => 1 },\n  giddy: { eyes: 'y' },\n};\n"
           "function move(style, t, seed = 0) {\n  if (style === 'mix') style = 'a';\n  switch (style) {\n"
           "    case 'bop': o.dy = 1; break;\n    case 'twirl': break;\n  }\n  return o;\n}\n")
    assert clawd.kit_emotions(src) == ("calm", "giddy")
    assert clawd.kit_styles(src) == ("bop", "twirl", "mix")
    assert clawd.kit_emotions("nothing here") == () and clawd.kit_styles("") == ()


def test_the_lists_fall_back_to_the_known_names_and_the_move_words_map_onto_the_kit():
    assert set(clawd.CLAWD_EMOTIONS) == set(clawd._EMOTIONS_0AC8BF2)
    assert clawd.ALIVE_MOVES["dance"] == "mix" and clawd.ALIVE_MOVES["still"] == "idle"
    assert all(clawd.ALIVE_MOVES[s] == s for s in clawd.CLAWD_STYLES)


# ── the words ──────────────────────────────────────────────────────────────

def test_the_acting_starts_after_the_first_word_ending_in_a_colon_never_inside_a_time():
    assert clawd.split_acting("clawd alive dance right from 0:20: happy, 0:41 excited") == \
        ("clawd alive dance right from 0:20", "happy, 0:41 excited")
    assert clawd.split_acting("clawd alive bounce : happy") == ("clawd alive bounce", "happy")
    assert clawd.split_acting("clawd-happy alive bounce right from 0:20") == \
        ("clawd-happy alive bounce right from 0:20", None)


def test_emotions_over_time_read_like_a_person_types_them():
    assert clawd.parse_acting("happy, 0:41 excited, 1:10 sleepy") == [[None, "happy"], [41.0, "excited"],
                                                                      [70.0, "sleepy"]]
    assert clawd.parse_acting("happy; at 0:41 excited; sleepy at 1:10") == [[None, "happy"], [41.0, "excited"],
                                                                           [70.0, "sleepy"]]
    assert clawd.parse_acting("0:05 love") == [[5.0, "love"]]
    assert clawd.parse_acting("SUSPICIOUS") == [[None, "suspicious"]]          # no still, but the kit has it


@pytest.mark.parametrize("text,said", [
    ("happyy", r"no emotion called 'happyy' \(did you mean happy\?\).*For example \"clawd alive"),
    ("happy, sad", r"'sad' needs a time before it.*For example"),
    ("happy, 0:30 sad, 0:20 love", r"in order of time.*For example"),
    ("happy, 0:30 very sad", r"can't read '0:30 very sad'.*For example"),
    ("happy, 0:7x sad", r"can't read|should be a time"),
    ("", r"After the colon come his emotions"),
])
def test_unclear_acting_is_refused_with_a_correct_example(text, said):
    with pytest.raises(StudioRefused, match=said):
        clawd.parse_acting(text)


def test_only_clawd_comes_alive_and_his_name_takes_any_kit_emotion():
    assert clawd.alive_figure("clawd") == {"who": "clawd", "pose": "neutral", "name": "clawd", "file": ""}
    assert clawd.alive_figure("clawd-suspicious")["pose"] == "suspicious"
    assert clawd.alive_figure("Clawd wave")["pose"] == "wave"
    with pytest.raises(StudioRefused, match="Only Clawd can come alive.*'owner' is a cut-out"):
        clawd.alive_figure("owner-shy")
    with pytest.raises(StudioRefused, match="did you mean clawd-happy"):
        clawd.alive_figure("clawd-hapy")


# ── alive in figures= ──────────────────────────────────────────────────────

def test_an_alive_clawd_in_figures_carries_his_dance_acting_and_box(kit_ok):
    row = figs.parse_figures(["clawd alive dance right small from 0:20: happy, 0:41 excited, 1:10 sleepy"],
                             total=200.0)[0]
    assert row["alive"]["style"] == "mix" and row["move"] == "dance"
    assert row["alive"]["keys"] == [[None, "happy"], [41.0, "excited"], [70.0, "sleepy"]]
    assert row["from"] == 20.0 and row["place"] == "right" and row["size"] == "small"
    assert row["reach"] == {"left": row["aspect"] / 2, "right": row["aspect"] / 2, "up": 1.0, "down": 0.0}
    calm = figs.parse_figures(["clawd-sleepy alive still"], 200.0)[0]
    assert calm["alive"]["style"] == "idle" and calm["alive"]["keys"] == [[None, "sleepy"]]
    waving = figs.parse_figures(["clawd-wave alive"], 200.0)[0]
    assert waving["alive"]["wave"] is True and waving["alive"]["keys"] == [[None, "happy"]]
    timed = figs.parse_figures(["clawd alive bounce: 0:30 love"], 200.0)[0]
    assert timed["alive"]["keys"] == [[None, "neutral"], [30.0, "love"]]     # plain until his first time


def test_without_alive_nothing_changes(kit_ok, tmp_path):
    root = tmp_path / "figures"
    (root / "clawd").mkdir(parents=True)
    from PIL import Image
    Image.new("RGBA", (260, 210), (0, 0, 0, 0)).save(root / "clawd" / "happy.png")
    with patch.object(figs, "FIGURE_ROOT", root):
        row = figs.parse_figures(["clawd-happy bounce right small"], 200.0)[0]
    assert "alive" not in row and row["move"] == "bounce" and row["file"].endswith("happy.png")


@pytest.mark.parametrize("words,said", [
    ("clawd alive moonwalk", r"I don't know 'moonwalk'.*a dance \(bounce, hop, roof"),
    ("clawd alive bounce until 0:30 then sad", r"emotions after a colon, not with 'then'"),
    ("clawd alive bounce: happy, 3:50 sad", r"past the end of the song"),
    ("clawd alive bounce to 1:00: happy, 1:30 sad", r"after he has gone"),
    ("clawd bounce: happy", r"add 'alive'"),
    ("owner-shy alive", r"Only Clawd can come alive"),
])
def test_alive_figures_refuse_unclear_words_plainly(kit_ok, words, said):
    with pytest.raises(StudioRefused, match=said):
        figs.parse_figures([words], 200.0)


def test_an_alive_figure_is_capped_and_music_video_assemble_refuses_it(kit_ok):
    with pytest.raises(StudioRefused, match=r"at most 5 minutes.*'from' and 'to'"):
        figs.parse_figures(["clawd alive bounce"], 400.0)
    assert figs.parse_figures(["clawd alive bounce from 1:00 to 5:00"], 400.0)[0]["alive"]
    with pytest.raises(StudioRefused, match="lyric_video_start .*or clawd_clip, not here"):
        figs.parse_figures(["clawd alive bounce"], 200.0, alive_ok=False)


def test_a_missing_kit_is_refused_with_where_it_should_be_and_that_stills_work(tmp_path):
    with patch.object(clawd, "KIT_DIR", tmp_path / "nope"):
        with pytest.raises(StudioRefused, match=r"isn't ready at .*nope.*never clones or installs.*stills still work"):
            clawd.need_kit()
        with pytest.raises(StudioRefused, match="stills still work"):
            figs.parse_figures(["clawd alive bounce"], 200.0)
    assert not (tmp_path / "nope").exists()
    kit = tmp_path / "kit"
    for rel in ("src/clawd.js", "src/core.js"):
        (kit / rel).parent.mkdir(parents=True, exist_ok=True)
        (kit / rel).write_text("x", encoding="utf-8")
    with patch.object(clawd, "KIT_DIR", kit):
        with pytest.raises(StudioRefused, match="its node_modules missing"):
            clawd.need_kit()


# ── the beats ──────────────────────────────────────────────────────────────

def test_every_song_beat_is_exactly_a_whole_kit_beat_even_when_the_tempo_wanders():
    beats, t = [], 0.37
    for k in range(400):                                   # 4+ minutes, tempo drifting 92 -> 108 BPM and back
        beats.append(round(t, 4))
        t += 60.0 / (100 + 8 * __import__("math").sin(k / 40))
    downs = beats[3::4]
    clock = clawd.kit_clock(beats, downs)
    for k, b in enumerate(beats):
        pos = (clawd.song_to_kit(clock, b) - clock["offset"]) / clock["beat"]
        assert abs(pos - (k + clock["c"])) < 1e-3          # no drift at any beat, however long
    first_down = beats.index(downs[0])
    assert (first_down + clock["c"]) % 4 == 0              # a bar starts on the song's first downbeat
    assert (clawd.song_to_kit(clock, 0.0) - clock["offset"]) / clock["beat"] >= 0   # 'mix' never sees a negative beat
    assert abs(clock["bpm"] - 100) < 3


def test_the_only_timing_error_is_the_drawing_grid():
    clock = clawd.kit_clock([0.5 + 0.62 * k for k in range(300)], [0.5 + 2.48 * k for k in range(75)])
    assert clawd.worst_drift(clock, 0.0, 180.0) <= 1 / (2 * clawd.FPS) + 1e-4
    times = clawd.drawing_times(10.0, 2.0)
    assert len(times) == 24 and times[0] == pytest.approx(10.0 + clawd.SHOW_AT / 12)


# ── his box and the layout ─────────────────────────────────────────────────

def test_his_box_is_wide_for_a_walk_and_tall_for_a_hop_and_the_layout_keeps_him_in_his_slot(kit_ok):
    assert clawd.box_units("walk", ["happy"])["half"] > clawd.box_units("bounce", ["happy"])["half"]
    assert clawd.box_units("hop", ["happy"])["top"] > clawd.box_units("bounce", ["happy"])["top"]
    assert clawd.box_units("bounce", ["idea"])["top"] > clawd.box_units("bounce", ["happy"])["top"]
    rows = figs.parse_figures(["clawd alive walk right small: happy"], 200.0)
    rows.append({"figure": "owner-shy", "move": "still", "place": "left", "size": "small", "aspect": 0.8,
                 "feet_x": 0.5})
    for shape in ("landscape", "square", "vertical"):
        w, h = hands.shape_size(shape)
        band = (int(h * 0.7), int(h * 0.85))
        boxes = figs.layout(rows, shape, band)
        me, other = boxes
        assert me["reach_left"] >= other["reach_right"]                   # never meets the other figure
        assert me["slot"][0] - 1e-6 <= me["left"] and me["left"] + me["width"] <= me["slot"][1] + 1e-6
        assert me["feet_y"] <= band[0] + 1e-6 and me["top"] >= 0           # off the words, in the frame
        assert me["width"] / me["height"] == pytest.approx(rows[0]["aspect"], rel=1e-3)


# ── painting (faked) and the cache ─────────────────────────────────────────

class FakeRun:
    def __init__(self):
        self.calls = []

    def __call__(self, cmd, env=None, cwd=None, capture_output=None, text=None, timeout=None):
        self.calls.append({"cmd": cmd, "env": env})
        job = json.loads(Path(cmd[-1].split("=", 1)[1]).read_text(encoding="utf-8"))
        Path(job["out"]).write_bytes(b"webm")
        out = json.dumps({"ok": True, "drawings": len(job["taus"]), "ms_per_drawing": 400, "seconds_total": 9.0,
                          "renderer": "fake", "edge_frames": 0})

        class P:
            returncode, stdout, stderr = 0, "drawing 1/24\n" + out, ""
        return P()


def _job(u=20.0, keys=None):
    clock = clawd.kit_clock([0.5 + 0.6 * k for k in range(40)], [0.5 + 2.4 * k for k in range(10)])
    alive = {"style": "bounce", "keys": keys or [[None, "happy"], [3.0, "surprised"]], "seed": 0}
    return clawd.paint_job(alive=alive, start=0.0, seconds=2.0, clock=clock, u=u)


def test_the_same_request_is_painted_once_and_the_key_follows_what_changes_the_pictures(house, monkeypatch):
    monkeypatch.setenv("ANAM_API_KEY", "secret-should-not-pass")
    run = FakeRun()
    a = clawd.paint(_job(), "test", _run=run)
    b = clawd.paint(_job(), "test", _run=run)
    assert len(run.calls) == 1 and a["cached"] is False and b["cached"] is True and a["key"] == b["key"]
    side = json.loads(Path(a["json"]).read_text(encoding="utf-8"))
    assert side["what"] == "test" and "MIT" in side["kit"] and side["drawings"] == 24
    assert "ANAM_API_KEY" not in run.calls[0]["env"]                    # the app's keys never reach node
    assert set(run.calls[0]["env"]) <= set(clawd._ENV_KEEP)
    assert clawd.cache_key(_job(u=21.0)) != a["key"]
    assert clawd.cache_key(_job(keys=[[None, "happy"], [3.0, "love"]])) != a["key"]
    job = _job()
    assert len(job["taus"]) == 24 and job["width"] % 2 == 0 and job["height"] % 2 == 0
    assert job["keys"][0][1] == "happy" and job["keys"][1][1] == "surprised"


def test_a_failed_paint_is_refused_plainly(house):
    def bad(*a, **k):
        class P:
            returncode, stdout, stderr = 1, json.dumps({"ok": False, "error": "chrome went away"}), ""
        return P()
    with pytest.raises(StudioRefused, match="Painting Clawd failed: chrome went away"):
        clawd.paint(_job(), "x", _run=bad)


def test_place_alive_paints_at_the_layout_size_and_copies_the_video_in(house, tmp_path):
    rows = figs.parse_figures(["clawd alive bounce right: happy, 0:05 love"], 30.0)
    boxes = figs.layout(rows, "square", None)
    seen = {}

    def fake(job, what, log=None):
        seen.update(job=job, what=what)
        p = tmp_path / "p.webm"
        p.write_bytes(b"w")
        return {"webm": str(p), "key": "abcdef1234567", "cached": False}
    assets = tmp_path / "assets"
    assets.mkdir()
    out = clawd.place_alive(rows, boxes, seconds=30.0, beats=[0.5 + 0.5 * k for k in range(60)],
                            downbeats=[0.5 + 2 * k for k in range(15)], arrive=2.0, assets=assets, _paint=fake)[0]
    assert out["video"].startswith("assets/figure_1_alive_") and (assets / out["video"][7:]).is_file()
    assert out["video_start"] == 2.0 and out["video_dur"] == 28.0       # arrives after the title, to the end
    units = clawd.box_units("bounce", ["happy", "love"])
    assert seen["job"]["u"] == pytest.approx(boxes[0]["height"] / (units["top"] + units["bottom"]), abs=1e-3)
    assert len(seen["job"]["taus"]) == 28 * clawd.FPS and "0:05.0 love" in seen["what"]


def test_the_page_plays_the_painted_video_and_moves_nothing_else(kit_ok):
    row = figs.parse_figures(["clawd alive bounce right"], 30.0)[0]
    row.update(video="assets/figure_1_alive_x.webm", video_start=2.0, video_dur=28.0)
    layer = figs.figure_layer([row], shape="vertical", seconds=30.0, beats=[0.5 * k for k in range(60)])
    assert re.search(r'<video id="fig1-v" class="fig-pose" src="assets/figure_1_alive_x.webm" data-start="2.000" '
                     r'data-duration="28.000"[^>]* muted', layer["html"])
    assert "fig1-shadow" not in layer["html"]                               # his own painted shadow is in the video
    assert any('alive: true' in j for j in layer["js"])
    assert "if (o.alive)" in figs.FIGURE_JS


# ── clawd_clip ─────────────────────────────────────────────────────────────

def test_clawd_clip_builds_the_page_and_hands_the_paint_to_a_runner(house):
    spawned = []
    out = clawd.clawd_clip("claude", "bounce: happy, 0:03 surprised, 0:05.5 love", seconds=8,
                           _spawn=lambda job_id, log: spawned.append(job_id) or 4242)
    project = film_door.FILMS / out["project"]
    assert out["project"] == "hf-clawd-happy-bounce" and out["draft"] is True and spawned == [out["job_id"]]
    html = (project / "index.html").read_text(encoding="utf-8")
    assert 'src="assets/clawd_alive.webm"' in html and "<video" in html
    job = film_door._read_job(out["job_id"])
    assert job["kind"] == "clawd_clip" and len(job["paint"]["taus"]) == 8 * clawd.FPS
    assert [k[1] for k in job["paint"]["keys"]] == ["happy", "surprised", "love"]
    record = json.loads((project / "clawd.json").read_text(encoding="utf-8"))
    assert record["kit_style"] == "bounce" and record["drift_s"] <= 1 / (2 * clawd.FPS) + 1e-4


@pytest.mark.parametrize("acting,kw,said", [
    ("bounce: happy, 0:09 love", {}, r"past the end of a 8-second clip"),
    ("bounce: happy", {"seconds": 90}, r"between 2 and 60"),
    ("moonwalk: happy", {}, r"I don't know 'moonwalk' before the colon"),
    ("bounce: happy, love", {}, r"'love' needs a time"),
])
def test_clawd_clip_refuses_plainly(house, acting, kw, said):
    with pytest.raises(StudioRefused, match=said):
        clawd.clawd_clip("claude", acting, _spawn=lambda *a: 1, **kw)
    assert not any(film_door.FILMS.iterdir())


def test_the_clip_runner_paints_then_hands_the_render_to_the_film_door(house, tmp_path):
    out = clawd.clawd_clip("claude", "happy", seconds=4, _spawn=lambda *a: 1)
    job = film_door._read_job(out["job_id"])
    webm = tmp_path / "x.webm"
    webm.write_bytes(b"w")
    started = []
    done = clawd.run_clip(job, _paint=lambda j, w, log=None: {"webm": str(webm), "key": "k", "cached": True},
                          _check=False, _render_start=lambda *a, **k: started.append(k) or {"job_id": "r1"},
                          _arm=lambda *a: pytest.fail("no wake on success: the film door wakes"))
    assert done["status"] == "done" and done["render_job"] == "r1" and started[0]["draft"] is True
    assert (film_door.FILMS / out["project"] / "assets" / "clawd_alive.webm").is_file()
    job2 = film_door._read_job(clawd.clawd_clip("claude", "happy", seconds=4, _spawn=lambda *a: 1)["job_id"])

    def broken(*a, **k):
        raise StudioRefused("Painting Clawd failed: no GPU")
    woke = []
    failed = clawd.run_clip(job2, _paint=broken, _check=False, _arm=lambda who, text: woke.append(text) or {})
    assert failed["status"] == "failed" and "no GPU" in woke[0]


# ── the driver stays inside the safety rules ────────────────────────────────

def test_the_driver_blocks_the_network_and_never_writes_into_the_kit():
    text = (ROOT / "tools" / "clawd_alive_render.mjs").read_text(encoding="utf-8")
    assert "startsWith('file:') ? r.continue() : r.abort()" in text
    assert "studio.html" not in text.replace("Its studio.html is never opened", "")
    assert not re.search(r"writeFileSync\(\s*join\(KIT", text)
    assert "PROJECT = {" in text                      # our own tempo, not the kit's config.js
