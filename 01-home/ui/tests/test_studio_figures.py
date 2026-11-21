"""The figure closet: cut-out pictures that dance to the beat. No real renders here."""

import itertools
import json
import math
import re
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from services import studio_figures as figs
from services import studio_hands as hands
from services.studio_hands import StudioRefused

NODE = shutil.which("node")
SHAPES = ("landscape", "square", "vertical")

# The owner's poses live in a folder called "me", and "me" is also a word for the owner. This
# exercises both mappings (_ALIAS for a typed word, _FOLDER for a differently named folder).
ALIAS = {"me": "owner"}
FOLDER = {"owner": "me"}


def cutout(path: Path, size=(200, 300), body=(40, 20, 160, 290), color=(230, 120, 140, 255)):
    """A see-through picture with a solid figure in it (a person: taller than wide, by default)."""
    im = Image.new("RGBA", size, (255, 255, 255, 0))
    im.paste(Image.new("RGBA", (body[2] - body[0], body[3] - body[1]), color), body[:2])
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path)
    return path


@pytest.fixture
def closet(tmp_path):
    root = tmp_path / "figures"
    cutout(root / "me" / "me_pose_cheer.png")
    cutout(root / "me" / "me_pose_shy.png")
    (root / "me" / "me_cheer_bounce.gif").write_bytes(b"GIF89a")
    cutout(root / "me" / "dance.png")
    cutout(root / "me" / "wave.png")
    clawd = root / "clawd"
    for k in range(25):                                    # a wide, short character: 10 units by 8
        cutout(clawd / f"pose_{k:02d}.png", size=(260, 210), body=(5, 5, 255, 205))
    cutout(clawd / "happy.png", size=(260, 210), body=(5, 5, 255, 205))
    (clawd / "README.md").write_text("Clawd, from the MIT ClaudeAnimationBase kit.", encoding="utf-8")
    with patch.object(figs, "FIGURE_ROOT", root), patch.object(hands, "_read_roots", lambda: [tmp_path]), \
            patch.object(hands, "WORK", tmp_path / "work"), \
            patch.dict(figs._ALIAS, ALIAS, clear=True), patch.dict(figs._FOLDER, FOLDER, clear=True):
        yield root


# ── names ─────────────────────────────────────────────────────────────────

def test_names_resolve_through_an_alias_and_old_file_names_are_kept(closet):
    assert figs.resolve_figure("owner-dance")["file"].endswith("dance.png")
    assert figs.resolve_figure("me-dance")["name"] == "owner-dance"
    assert figs.resolve_figure("Me cheer")["file"].endswith("me_pose_cheer.png")
    assert figs.resolve_figure("me_pose_shy")["name"] == "owner-shy"
    assert figs.resolve_figure("clawd-happy")["who"] == "clawd"
    assert figs.resolve_figure("clawd-pose-07")["pose"] == "pose-07"


def test_an_unknown_figure_is_refused_with_the_closet_and_the_nearest(closet):
    with pytest.raises(StudioRefused, match=r"did you mean owner-dance.*It has: .*owner-cheer"):
        figs.resolve_figure("owner-dnace")


def test_the_closet_lists_people_first_then_characters_and_ignores_other_files(closet):
    out = figs.figure_closet("claude")
    assert [p["who"] for p in out["people"]] == ["owner"]
    assert [c["who"] for c in out["characters"]] == ["clawd"]
    owner = out["people"][0]
    assert owner["folder"].endswith("me")
    assert {p["name"] for p in owner["poses"]} == {"owner-cheer", "owner-shy", "owner-dance", "owner-wave"}
    assert len(out["characters"][0]["poses"]) == 26              # README and the gif are not poses
    assert set(out["moves"]) == set(figs.FIGURE_MOVES)
    assert figs.figure_closet("claude", "Me")["people"][0]["who"] == "owner"
    with pytest.raises(StudioRefused, match="It has: clawd, owner"):
        figs.figure_closet("claude", "rowan")


# ── figure_add ────────────────────────────────────────────────────────────

def test_add_refuses_a_picture_that_is_not_cut_out(closet, tmp_path):
    flat = tmp_path / "flat.png"
    Image.new("RGBA", (100, 100), (255, 255, 255, 255)).save(flat)
    with pytest.raises(StudioRefused, match="isn't cut out yet"):
        figs.figure_add("claude", str(flat), "owner", "flat")
    jpg = tmp_path / "photo.jpg"
    Image.new("RGB", (50, 50), "white").save(jpg)
    with pytest.raises(StudioRefused, match="see-through"):
        figs.figure_add("claude", str(jpg), "owner", "photo")
    framed = tmp_path / "framed.png"                       # a hole in the middle, solid all round the edge
    im = Image.new("RGBA", (100, 100), (255, 255, 255, 255))
    im.paste(Image.new("RGBA", (60, 60), (0, 0, 0, 0)), (20, 20))
    im.save(framed)
    with pytest.raises(StudioRefused, match="edge is solid"):
        figs.figure_add("claude", str(framed), "owner", "framed")


def test_add_trims_writes_inside_the_closet_and_never_overwrites(closet, tmp_path):
    src = cutout(tmp_path / "in" / "new.png", size=(400, 500), body=(100, 50, 200, 450))
    out = figs.figure_add("claude", str(src), "Me", "Twirl")
    assert out["name"] == "owner-twirl" and Path(out["file"]) == closet / "me" / "twirl.png"
    assert out["size"] == [108, 408]                       # the figure plus 4 px all round
    before = (closet / "me" / "dance.png").read_bytes()
    with pytest.raises(StudioRefused, match="already in the closet.*never overwrites"):
        figs.figure_add("claude", str(src), "owner", "dance")
    with pytest.raises(StudioRefused, match="already in the closet"):
        figs.figure_add("claude", str(src), "me", "cheer")          # the old me_pose_cheer.png counts
    assert (closet / "me" / "dance.png").read_bytes() == before
    made = figs.figure_add("claude", str(src), "Mr_Fox", "wave")    # a new character is fine
    assert Path(made["file"]).parent == closet / "mr-fox"
    for bad in ("../escape", "a\\b", "c:x", ""):
        with pytest.raises(StudioRefused):
            figs.figure_add("claude", str(src), bad, "pose")
    with pytest.raises(StudioRefused):
        figs.figure_add("claude", str(src), "clawd", "../../up")
    assert not (tmp_path / "escape").exists() and not (closet.parent / "up.png").exists()


# ── figures= ──────────────────────────────────────────────────────────────

def test_the_short_form_and_the_dict_form_say_the_same(closet):
    a = figs.parse_figures("owner-dance bounce left large from 0:20 until 1:10 then wave", total=200)[0]
    b = figs.parse_figures([{"figure": "Me dance", "move": "bounce", "where": "left", "size": "large",
                             "from": "0:20", "then": "wave", "at": "1:10"}], total=200)[0]
    for row in (a, b):
        assert (row["figure"], row["move"], row["place"], row["size"], row["from"], row["to"]) == \
               ("owner-dance", "bounce", "left", "large", 20.0, None)
        assert row["then"]["figure"] == "owner-wave" and row["then"]["at"] == 70.0 and row["then"]["file"]


def test_then_a_move_word_with_no_such_pose_changes_the_move_only(closet):
    row = figs.parse_figures(["clawd-happy hop centre to 1:00 then spin at 0:30"])[0]
    assert row["to"] == 60.0 and row["then"] == {"figure": "clawd-happy", "file": "", "move": "spin", "at": 30.0}
    row = figs.parse_figures(["owner-dance sway, center"])[0]
    assert row["place"] == "centre" and "then" not in row
    places = [r["place"] for r in figs.parse_figures(["owner-dance", "owner-cheer", "clawd-happy"])]
    assert places == ["left", "right", "centre"]


@pytest.mark.parametrize("spec,says", [
    (["owner-dance boogie"], r"I don't know 'boogie'.*For example"),
    ([{"figure": "owner-dance", "move": "boogie"}], "move should be one of bounce, sway, spin, hop, wave, still"),
    ([{"figure": "owner-dance", "place": "up top"}], "place should be one of left, centre, right.*For example"),
    ([{"figure": "owner-dance", "size": "huge"}], "size should be one of small, medium, large"),
    (["nobody-here bounce"], "no figure 'nobody-here'.*It has"),
    (["owner-dance bounce from"], "needs a time after it"),
    (["owner-dance bounce then wave"], "not when"),
    (["owner-dance from 0:30 to 0:10"], "ends before"),
    (["owner-dance from 9:00"], "past the end of the song"),
    ([1, 2], "should be a few words"),
    (["owner-dance"] * 5, "4 is the most"),
])
def test_wrong_figures_are_refused_with_a_sentence(closet, spec, says):
    with pytest.raises(StudioRefused, match=says):
        figs.parse_figures(spec, total=180)


# ── the page ──────────────────────────────────────────────────────────────

def _beats(seconds, step=0.64):
    beats = [round(0.14 + k * step, 3) for k in range(int(seconds / step))]
    return beats, beats[::4]


def _placed(closet, name="owner-dance", **extra):
    fig = figs.resolve_figure(name)
    row = {**fig, "figure": fig["name"], "move": "bounce", "place": "left", "size": "medium", "from": None,
           "to": None, **extra}
    return figs.place_assets([row], closet.parent / "assets")[0]


def _script(page: str) -> str:
    return re.findall(r"<script>\n(.*?)</script>", page, re.S)[-1]


# A tiny stand-in for gsap: records every tween, then reads each figure property's value along the film.
HARNESS = r"""
var calls = [];
var tlStub = {fromTo: function (s, a, b, p) { calls.push({sel: s, from: a, to: b, at: p}); return tlStub; },
              to: function (s, b, p) { calls.push({sel: s, from: null, to: b, at: p}); return tlStub; },
              seek: function () { return tlStub; }};
var gsap = {timeline: function () { return tlStub; }};
var window = {__timelines: {}};
%SCRIPT%
var rows = [], step = 1 / 30;
calls.forEach(function (c) {
  if (typeof c.sel !== "string" || c.sel.indexOf("#fig") !== 0) { return; }
  var prop = Object.keys(c.from).filter(function (k) { return k !== "immediateRender"; })[0];
  var T = c.to.duration, base = c.from[prop], fwd = [], back = [];
  var n = Math.floor(T / step + 1e-9);
  for (var i0 = 0; i0 <= n; i0++) { fwd.push(base + c.to.ease(i0 * step / T)); }
  for (var i1 = n; i1 >= 0; i1--) { back.push(base + c.to.ease(i1 * step / T)); }   // seeking backwards
  back.reverse();
  var jump = 0, same = true;
  for (var i = 1; i < fwd.length; i++) { jump = Math.max(jump, Math.abs(fwd[i] - fwd[i - 1])); }
  for (var j = 0; j < Math.min(fwd.length, back.length); j++) { if (Math.abs(fwd[j] - back[j]) > 1e-9) { same = false; } }
  rows.push({sel: c.sel, prop: prop, at: c.at, dur: T, jump: jump, same: same,
             min: Math.min.apply(null, fwd), max: Math.max.apply(null, fwd), vals: T <= 20 ? fwd : null});
});
console.log(JSON.stringify({tweens: calls.length, rows: rows}));
"""


def _run(script: str, tmp: Path) -> dict:
    js = tmp / "page.js"
    js.write_text(HARNESS.replace("%SCRIPT%", script), encoding="utf-8")
    proc = subprocess.run([NODE, str(js)], capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert proc.returncode == 0, proc.stderr[-1500:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


@pytest.mark.skipif(not NODE, reason="node isn't on this machine")
@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("move", list(figs.FIGURE_MOVES))
def test_every_move_in_every_shape_is_a_valid_page_of_unbroken_chains(closet, tmp_path, move, shape):
    beats, downs = _beats(8)
    fig = _placed(closet)
    page = figs.clip_html(title="t", shape=shape, seconds=8, figure=fig, move=move, beats=beats, downbeats=downs)
    (tmp_path / "check.js").write_text(_script(page), encoding="utf-8")
    proc = subprocess.run([NODE, "--check", str(tmp_path / "check.js")], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    out = _run(_script(page), tmp_path)
    seen = {}
    for r in out["rows"]:
        key = (r["sel"], r["prop"])
        assert key not in seen, f"{key} has more than one tween: it must be one unbroken chain"
        seen[key] = r
        assert r["at"] == 0 and abs(r["dur"] - 8) < 1e-6, r
        assert r["same"], f"{key} gives a different value seeking backwards"
    body = {p: seen[("#fig1-body", p)] for p in ("y", "scaleX", "scaleY", "rotation")}
    h = figs.layout([dict(fig, move=move, place="centre")], shape, None, figs.CLIP_HEIGHT)[0]["height"]
    assert body["y"]["jump"] < 0.08 * h                     # never a jump between frames (a hop is fast, not a cut)
    assert body["scaleY"]["jump"] < 0.025 and body["rotation"]["jump"] < 3.0
    assert 0.95 < body["scaleY"]["min"] and body["scaleY"]["max"] < 1.05     # a person, not a ball
    assert -0.19 * h <= body["y"]["min"] and body["y"]["max"] <= 0.001      # the figure never sinks below the floor
    if move != "spin":
        assert 0.96 < body["scaleX"]["min"] and body["scaleX"]["max"] < 1.04
        assert body["scaleX"]["jump"] < 0.02
    else:
        assert body["scaleX"]["min"] < -0.9                  # the paper-doll turn shows the other side
    if move == "still":
        assert body["y"]["min"] > -0.06 * h and abs(body["rotation"]["max"]) < 1e-9


@pytest.mark.skipif(not NODE, reason="node isn't on this machine")
def test_a_four_minute_song_with_four_figures_stays_a_few_dozen_tweens(closet, tmp_path):
    beats, downs = _beats(240)
    figures = [_placed(closet, move=m, place=p) for m, p in (("bounce", "left"), ("spin", "right"),
                                                               ("sway", "centre"), ("wave", "left"))]
    figures[0]["then"] = {"figure": "owner-wave", "file": "", "move": "hop", "at": 70.0}
    layer = figs.figure_layer(figures, shape="landscape", seconds=240, beats=beats, downbeats=downs)
    out = _run("const tl = gsap.timeline({ paused: true });\n" + "\n".join(layer["js"]), tmp_path)
    assert out["tweens"] <= 40
    assert all(r["same"] for r in out["rows"])


def test_the_pictures_are_copied_into_the_project_never_linked(closet, tmp_path):
    fig = _placed(closet, then={"figure": "owner-wave", "file": figs.resolve_figure("owner-wave")["file"],
                                "move": "bounce", "at": 30.0})
    assert fig["src"].startswith("assets/") and fig["src2"].startswith("assets/")
    assert (closet.parent / fig["src"]).is_file() and (closet.parent / fig["src2"]).is_file()
    layer = figs.figure_layer([fig], shape="square", seconds=60, beats=[1, 2, 3], downbeats=[1])
    assert str(closet) not in layer["html"] and 'id="fig1-b"' in layer["html"]
    assert "swap: true" in "\n".join(layer["js"])


LONG = "this is a long line of words that keeps on going so the lyric band has to wrap it onto two rows"


_MOTION: dict = {}


def _motion(move: str, tmp: Path) -> list[tuple[float, float, float, float]]:
    """Every frame of one move (8 s at 94 BPM, through the beat ramps at both ends): (lift as a share of
    the height, scaleX, scaleY, rotation in degrees), read from the real page script."""
    if move not in _MOTION:
        beats, downs = _beats(8)
        fig = {"src": "assets/x.png", "aspect": 0.7, "feet_x": 0.4, "move": move, "place": "centre"}
        layer = figs.figure_layer([fig], shape="square", seconds=8, beats=beats, downbeats=downs, arrive=1.0)
        h = layer["boxes"][0]["height"]
        out = _run("const tl = gsap.timeline({ paused: true });\n" + "\n".join(layer["js"]), tmp)
        v = {r["prop"]: r["vals"] for r in out["rows"] if r["sel"] == "#fig1-body"}
        _MOTION[move] = [(-y / h, sx, sy, rot) for y, sx, sy, rot in zip(v["y"], v["scaleX"], v["scaleY"], v["rotation"])]
    return _MOTION[move]


def _corners(box: dict, feet_x: float, frame) -> list[tuple[float, float]]:
    """The four corners of the picture at one frame: GSAP's transform about the feet (translate, rotate, scale)."""
    lift, sx, sy, rot = frame
    h, w = box["height"], box["width"]
    a = math.radians(rot)
    pts = []
    for dx, dy in ((-feet_x * w, 0.0), ((1 - feet_x) * w, 0.0), (-feet_x * w, -h), ((1 - feet_x) * w, -h)):
        x, y = dx * sx, dy * sy
        pts.append((box["feet_x"] + x * math.cos(a) - y * math.sin(a),
                    box["feet_y"] - lift * h + x * math.sin(a) + y * math.cos(a)))
    return pts


def _check_frames(figures, boxes, band, shape, tmp):
    """At rest and on every frame of every move: inside its own reach, the reach inside the frame, clear
    of the words, and no two figures' reaches meeting."""
    w, h = hands.shape_size(shape)
    for f, b in zip(figures, boxes):
        assert 0 <= b["reach_left"] and b["reach_right"] <= w and 0 <= b["reach_top"] and b["reach_bottom"] <= h, b
        if band:
            assert b["reach_bottom"] <= band[0] or b["reach_top"] >= band[1], (band, b)
        for move in figs._moves_of(f):
            for frame in _motion(move, tmp):
                for x, y in _corners(b, f["feet_x"], frame):
                    assert b["reach_left"] - 0.5 <= x <= b["reach_right"] + 0.5, (move, frame, b)
                    assert b["reach_top"] - 0.5 <= y <= b["reach_bottom"] + 0.5, (move, frame, b)
    for (fa, a), (fb, b) in itertools.combinations(zip(figures, boxes), 2):
        apart = a["reach_right"] <= b["reach_left"] or b["reach_right"] <= a["reach_left"] or \
            a["reach_bottom"] <= b["reach_top"] or b["reach_bottom"] <= a["reach_top"]
        assert apart, f"{fa['name']} and {fb['name']} meet: {a} / {b}"


CLAWD = {"name": "clawd-sleepy", "aspect": 1.25, "feet_x": 0.5}         # 10 wide by 8 tall
SHY = {"name": "owner-shy", "aspect": 0.46, "feet_x": 0.52}             # a tall, narrow pose
DANCE = {"name": "owner-dance", "aspect": 0.66, "feet_x": 0.31}         # a pose with the feet off to one side


@pytest.mark.skipif(not NODE, reason="node isn't on this machine")
@pytest.mark.parametrize("shape", SHAPES)
def test_a_wide_mascot_on_the_right_and_a_tall_person_on_the_left_never_overlap(shape, tmp_path):
    """figures=["clawd-sleepy sway right small", "owner-shy still left small from 0:09"]: a wide mascot
    must not be drawn as tall as the person beside it, or stand over them."""
    lines = [{"text": "a short first line of words,"}, {"text": "and a second one to follow."}]
    band = figs.lyric_band(shape, "pills", lines)
    figures = [dict(CLAWD, move="sway", place="right", size="small"),
               dict(SHY, move="still", place="left", size="small")]
    boxes = figs.layout(figures, shape, band)
    _check_frames(figures, boxes, band, shape, tmp_path)
    clawd, person = boxes
    assert person["reach_right"] < clawd["reach_left"]                  # the person on the left, the mascot on the right
    assert clawd["height"] < 0.85 * person["height"]                    # a mascot reads small beside a person


@pytest.mark.skipif(not NODE, reason="node isn't on this machine")
@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("look", hands.LOOKS)
def test_every_move_every_mix_of_figures_stays_apart_clear_and_inside(shape, look, tmp_path):
    lines = [{"text": "short line"}, {"text": LONG}]
    band = figs.lyric_band(shape, look, lines)
    people = (CLAWD, SHY, DANCE)
    for n in (1, 2, 3):
        for moves in itertools.product(figs.FIGURE_MOVES, repeat=1):
            for size in figs.FIGURE_SIZES:
                for places in (("left", "right", "centre"), ("right", "left", "centre"), ("centre", "centre", "left")):
                    figures = [dict(people[k], move=moves[0] if k == 0 else ("spin", "wave", "sway")[k],
                                    place=places[k], size=size) for k in range(n)]
                    boxes = figs.layout(figures, shape, band)
                    _check_frames(figures, boxes, band, shape, tmp_path)
                    assert all(b["height"] > 0.06 * hands.shape_size(shape)[1] for b in boxes)
    w, _ = hands.shape_size(shape)
    for person in people:
        for move in figs.FIGURE_MOVES:
            alone = [dict(person, move=move, place="centre")]
            _check_frames(alone, figs.layout(alone, shape, None, figs.CLIP_HEIGHT), None, shape, tmp_path)
            left = figs.layout([dict(person, move=move, place="left", size="small")], shape, band)[0]
            assert left["reach_left"] < 0.1 * w                          # one figure alone keeps to its side


def test_the_band_grows_with_a_long_line():
    short = figs.lyric_band("vertical", "pills", [{"text": "hi"}])
    long = figs.lyric_band("vertical", "pills", [{"text": LONG}])
    assert long[0] < short[0] and long[1] == short[1]
    assert figs.lyric_band("square", "pills", []) is None


# ── the tools ─────────────────────────────────────────────────────────────

def test_figure_clip_builds_a_self_contained_project_and_starts_a_draft(closet, tmp_path):
    films = tmp_path / "films"
    started = {}

    def start(maker, project, title, **kw):
        started.update(maker=maker, project=project, title=title, **kw)
        return {"job_id": "claude-20261120120000-abcd"}

    with patch.object(figs.film_door, "FILMS", films):
        out = figs.figure_clip("claude", "Me dance", "spin", _check=False, _start=start)
        again = figs.figure_clip("claude", "owner-dance", "spin", _check=False, _start=start)
    assert out["project"] == "hf-figure-owner-dance-spin" and again["project"] == "hf-figure-owner-dance-spin-2"
    assert started["draft"] is True and started["studio"] == "hyperframes" and started["maker"] == "Claude"
    assert "drafts" in out["lands_in"]
    page = (films / out["project"] / "index.html").read_text(encoding="utf-8")
    assert "assets/figure_1_a_dance.png" in page and str(closet) not in page and "<audio" not in page
    assert (films / out["project"] / "assets" / "figure_1_a_dance.png").is_file()


def test_figure_clip_refuses_plainly(closet, tmp_path):
    with patch.object(figs.film_door, "FILMS", tmp_path / "films"):
        with pytest.raises(StudioRefused, match="move should be one of"):
            figs.figure_clip("claude", "owner-dance", "moonwalk", _check=False, _start=lambda *a, **k: {})
        with pytest.raises(StudioRefused, match="shape should be one of"):
            figs.figure_clip("claude", "owner-dance", shape="round", _check=False, _start=lambda *a, **k: {})
        with pytest.raises(StudioRefused, match="seconds should be between"):
            figs.figure_clip("claude", "owner-dance", seconds=600, _check=False, _start=lambda *a, **k: {})
        with pytest.raises(StudioRefused, match="isn't a configured companion"):
            figs.figure_clip("stranger", "owner-dance", _check=False, _start=lambda *a, **k: {})
    assert not (tmp_path / "films").exists()


def test_a_lyric_video_refuses_figures_on_remotion(closet):
    with pytest.raises(StudioRefused, match="HyperFrames only"):
        hands.lyric_video_plan("claude", "song", "T", studio="remotion", figures=["owner-dance"])


@pytest.mark.skipif(not NODE, reason="node isn't on this machine")
@pytest.mark.parametrize("look", hands.LOOKS)
def test_the_lyric_page_and_the_music_video_page_carry_the_figures(closet, tmp_path, look):
    from services import studio_picture as pic
    beats, downs = _beats(30)
    lines = [{"text": "first line here", "start": 5.0, "end": 7.0}, {"text": "second", "start": 9.0, "end": 11.0}]
    fig = _placed(closet)
    page = hands.hf_index_html(title="T", credit="", look=look, background="", song="assets/song.mp3",
                               seconds=30, lines=lines, downbeats=downs, beats=beats, backdrop="bars",
                               envelope={"hz": 10, "song": [50] * 300, "vocal": [40] * 300}, figures=[fig])
    assert page.index('<div id="figs">') > page.index('<div id="back">') and \
        page.index('<div id="figs">') < page.index('<div id="stage">')
    assert "f0: 4.5" in page                                 # the figure arrives as the title card goes
    out = _run(_script(page), tmp_path)
    assert all(r["same"] for r in out["rows"])
    shots = [{"id": "shot-1", "kind": "still", "src": "assets/shot_01.png", "start": 0.0, "end": 30.0}]
    mv = pic.mv_index_html(title="T", credit="", look=look, song="assets/song.mp3", seconds=30, shots=shots,
                           lines=lines, downbeats=downs, beats=beats, figures=[fig])
    assert mv.index('<div id="figs">') > mv.index('id="shot-1"')
    _run(_script(mv), tmp_path)
    assert hands.hf_index_html(title="T", credit="", look=look, background="", song="s.mp3", seconds=30,
                               lines=lines, downbeats=downs) == \
        hands.hf_index_html(title="T", credit="", look=look, background="", song="s.mp3", seconds=30,
                            lines=lines, downbeats=downs, figures=None)


def test_the_tools_register():
    import asyncio
    from fastmcp import FastMCP
    m = FastMCP("t")
    figs.register(m)
    tools = asyncio.run(m.get_tools())
    names = set(tools if isinstance(tools, dict) else [t.name for t in tools])
    assert {"figure_closet", "figure_add", "figure_clip"} <= names


def test_the_module_names_no_other_studio_drawers():
    text = Path(figs.__file__).read_text(encoding="utf-8").lower()
    for word in ("sticker", "coloring", "colouring", "comfort"):
        assert word not in text
