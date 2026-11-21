"""The figure closet: names, figure_add's refusals, figures= words, layout that never overlaps, and
pages whose motion is a pure function of time. Pictures are made in the test or are the package's
own example character; no real person's picture is used."""

from __future__ import annotations

import itertools
import json
import math
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from studio_test_base import TempHome

from studio import figures as figs
from studio import jobs
from studio.common import StudioRefused

SHAPES = ("landscape", "square", "vertical")
LOOKS = ("pills", "kinetic")


def _node() -> str | None:
    node_dir = os.environ.get("STUDIO_NODE_DIR", "")
    for cand in ([str(Path(node_dir) / "node.exe"), str(Path(node_dir) / "node")] if node_dir else []):
        if Path(cand).is_file():
            return cand
    return shutil.which("node")


NODE = _node()
REAL_NODE_DIR = os.environ.get("STUDIO_NODE_DIR", "")

# A tiny stand-in for gsap: records every tween, then reads each figure property's value along the film,
# forwards and backwards, so a seek from either direction can be compared.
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
  for (var i1 = n; i1 >= 0; i1--) { back.push(base + c.to.ease(i1 * step / T)); }
  back.reverse();
  var jump = 0, same = true;
  for (var i = 1; i < fwd.length; i++) { jump = Math.max(jump, Math.abs(fwd[i] - fwd[i - 1])); }
  for (var j = 0; j < Math.min(fwd.length, back.length); j++) { if (Math.abs(fwd[j] - back[j]) > 1e-9) { same = false; } }
  rows.push({sel: c.sel, prop: prop, at: c.at, dur: T, jump: jump, same: same,
             min: Math.min.apply(null, fwd), max: Math.max.apply(null, fwd), vals: T <= 20 ? fwd : null});
});
console.log(JSON.stringify({tweens: calls.length, rows: rows}));
"""


def _beats(seconds: float, bpm: float = 94.0):
    step = 60.0 / bpm
    beats = [round(0.4 + k * step, 3) for k in range(int((seconds - 0.4) / step) + 1)]
    return beats, beats[::4]


def _script(page: str) -> str:
    return re.findall(r"<script>\n(.*?)</script>", page, re.S)[-1]


def _picture(path: Path, size=(200, 300), solid_edge=False, opaque=False):
    from PIL import Image, ImageDraw
    im = Image.new("RGBA", size, (30, 60, 90, 255) if opaque else (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if solid_edge:
        d.rectangle([0, 0, size[0] - 1, size[1] - 1], fill=(200, 100, 50, 255))
        d.rectangle([60, 60, size[0] - 60, size[1] - 60], fill=(0, 0, 0, 0))
    elif not opaque:
        d.ellipse([40, 30, size[0] - 40, size[1] - 20], fill=(220, 120, 60, 255))
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path)
    return path


class ClosetTests(TempHome):
    def test_the_example_star_resolves_forgivingly(self):
        for name in ("star-happy", "Star happy", "star_happy", "STAR-HAPPY"):
            fig = figs.resolve_figure(name)
            self.assertEqual(fig["name"], "star-happy")
            self.assertTrue(Path(fig["file"]).is_file())

    def test_an_unknown_figure_is_refused_with_the_nearest(self):
        with self.assertRaises(StudioRefused) as cm:
            figs.resolve_figure("star-hapy")
        self.assertIn("star-happy", str(cm.exception))

    def test_your_own_closet_wins_and_old_style_names_resolve(self):
        _picture(self.settings.figures_dir / "kite" / "kite_pose_flying.png")
        _picture(self.settings.figures_dir / "star" / "happy.png")
        self.assertEqual(figs.resolve_figure("kite-flying")["name"], "kite-flying")
        listed = {f["who"]: f for f in figs.figure_closet()["figures"]}
        self.assertEqual(listed["star"]["from"], "closet")       # yours, over the example
        self.assertEqual(listed["kite"]["from"], "closet")
        self.assertIn("moves", figs.figure_closet())

    def test_add_refuses_pictures_that_are_not_cut_out(self):
        for kw, says in (({"opaque": True}, "no real transparency"), ({"solid_edge": True}, "edge is solid")):
            p = _picture(self.home / "in" / f"x{len(says)}.png", **kw)
            with self.assertRaises(StudioRefused) as cm:
                figs.figure_add("", str(p), "kite", "x")
            self.assertIn(says, str(cm.exception))
        jpg = self.home / "in" / "x.jpg"
        from PIL import Image
        Image.new("RGB", (50, 50)).save(jpg)
        with self.assertRaises(StudioRefused):
            figs.figure_add("", str(jpg), "kite", "x")

    def test_add_trims_writes_inside_the_closet_and_never_overwrites(self):
        p = _picture(self.home / "in" / "kite.png")
        out = figs.figure_add("", str(p), "Kite", "Flying")
        dest = Path(out["file"])
        self.assertEqual(dest, self.settings.figures_dir / "kite" / "flying.png")
        from PIL import Image
        with Image.open(dest) as im:
            self.assertLess(im.width, 200)                     # the clear margin was trimmed
        with self.assertRaises(StudioRefused) as cm:
            figs.figure_add("", str(p), "kite", "flying")
        self.assertIn("never overwrites", str(cm.exception))
        for bad in ("../up", "a/b", "c:\\x", ""):
            with self.assertRaises(StudioRefused):
                figs.figure_add("", str(p), bad, "pose")


class ParseTests(TempHome):
    def test_the_short_form_and_the_dict_form_say_the_same(self):
        a = figs.parse_figures(["star-happy sway right small from 0:05 to 0:30"])
        b = figs.parse_figures([{"figure": "star-happy", "move": "sway", "place": "right", "size": "small",
                                 "from": "0:05", "to": 30}])
        self.assertEqual(a, b)
        self.assertEqual(a[0]["from"], 5.0)

    def test_then_a_pose_swaps_the_picture_and_a_move_only_changes_the_move(self):
        pose = figs.parse_figures(["star-happy bounce left until 0:20 then wave"])[0]
        self.assertTrue(pose["then"]["file"].endswith("wave.png"))
        self.assertEqual(pose["then"]["at"], 20.0)
        move = figs.parse_figures(["star-happy bounce left until 0:20 then spin"])[0]
        self.assertEqual(move["then"], {"figure": "star-happy", "file": "", "move": "spin", "at": 20.0})

    def test_wrong_figures_are_refused_with_a_sentence(self):
        for spec, says in (("star-happy boogie", "I don't know 'boogie'"),
                           ("star-happy bounce then wave", "but not when"),
                           ("star-happy from 0:30 to 0:20", "ends before"),
                           ("star-happy from 1:00", "past the end"),
                           ("star-happy until", "needs a time"),
                           ("star-happy bounce: happy", "colon"),
                           ("star-happy huge", "I don't know 'huge'")):
            with self.assertRaises(StudioRefused, msg=spec) as cm:
                figs.parse_figures([spec], total=40.0)
            self.assertIn(says, str(cm.exception), spec)
        with self.assertRaises(StudioRefused):
            figs.parse_figures(["star-happy"] * 5)

    def test_alive_is_refused_plainly_when_the_add_on_is_not_set_up(self):
        with self.assertRaises(StudioRefused) as cm:
            figs.parse_figures(["star-happy alive bounce"])
        self.assertIn("alive", str(cm.exception).lower())
        with self.assertRaises(StudioRefused) as cm:
            figs.parse_figures(["clawd alive bounce right: happy"])
        self.assertIn("still", str(cm.exception).lower())
        with self.assertRaises(StudioRefused):
            figs.parse_figures(["clawd alive bounce"], alive_ok=False)

    def test_split_acting_leaves_times_alone(self):
        self.assertEqual(figs.split_acting("x alive from 0:20: happy, 0:41 excited"),
                         ("x alive from 0:20", "happy, 0:41 excited"))
        self.assertEqual(figs.split_acting("x bounce from 0:20 to 1:05"), ("x bounce from 0:20 to 1:05", None))


LONG = "and every paper boat we ever folded sailed back across the harbour singing louder than before"
TALL = {"name": "tall", "aspect": 0.44, "feet_x": 0.49}
WIDE = {"name": "wide", "aspect": 1.25, "feet_x": 0.5}
LEAN = {"name": "lean", "aspect": 0.69, "feet_x": 0.34}


class LayoutTests(TempHome):
    def _check_static(self, figures, boxes, band, shape):
        w, h = figs.shape_size(shape)
        for b in boxes:
            self.assertGreaterEqual(b["reach_left"], -0.01)
            self.assertLessEqual(b["reach_right"], w + 0.01)
            self.assertGreaterEqual(b["reach_top"], -0.01)
            self.assertLessEqual(b["reach_bottom"], h + 0.01)
            if band:
                self.assertTrue(b["reach_bottom"] <= band[0] + 0.01 or b["reach_top"] >= band[1] - 0.01, (band, b))
        for a, b in itertools.combinations(boxes, 2):
            apart = (a["reach_right"] <= b["reach_left"] + 0.01 or b["reach_right"] <= a["reach_left"] + 0.01
                     or a["reach_bottom"] <= b["reach_top"] or b["reach_bottom"] <= a["reach_top"])
            self.assertTrue(apart, (a, b))

    def test_every_mix_of_figures_stays_apart_clear_and_inside(self):
        people = (WIDE, TALL, LEAN, TALL)
        for shape, look in itertools.product(SHAPES, LOOKS):
            band = figs.lyric_band(shape, look, [{"text": "short line"}, {"text": LONG}])
            for n in (1, 2, 3, 4):
                for move in figs.FIGURE_MOVES:
                    for size in figs.FIGURE_SIZES:
                        for places in (("left", "right", "centre", "left"), ("centre", "centre", "left", "right")):
                            fs = [dict(people[k], move=move if k == 0 else ("spin", "wave", "sway", "hop")[k],
                                       place=places[k], size=size) for k in range(n)]
                            boxes = figs.layout(fs, shape, band)
                            self._check_static(fs, boxes, band, shape)
                            self.assertTrue(all(b["height"] > 0.04 * figs.shape_size(shape)[1] for b in boxes))

    def test_a_wide_figure_reads_small_beside_a_tall_one(self):
        band = figs.lyric_band("vertical", "pills", [{"text": "two little lines"}])
        wide, tall = figs.layout([dict(WIDE, move="sway", place="right", size="small"),
                                  dict(TALL, move="still", place="left", size="small")], "vertical", band)
        self.assertLess(tall["reach_right"], wide["reach_left"])
        self.assertLess(wide["height"], 0.85 * tall["height"])

    def test_the_band_grows_with_a_long_line(self):
        short = figs.lyric_band("vertical", "pills", [{"text": "hi"}])
        long = figs.lyric_band("vertical", "pills", [{"text": LONG}])
        self.assertLess(long[0], short[0])
        self.assertEqual(long[1], short[1])

    def test_pictures_are_copied_into_the_project_never_linked(self):
        row = figs.parse_figures(["star-happy bounce left until 0:20 then wave"])[0]
        assets = self.home / "proj" / "assets"
        placed = figs.place_assets([row], assets)[0]
        self.assertTrue(placed["src"].startswith("assets/") and placed["src2"].startswith("assets/"))
        self.assertTrue((assets.parent / placed["src"]).is_file())
        layer = figs.figure_layer([placed], shape="square", seconds=60, beats=[1, 2, 3], downbeats=[1])
        self.assertNotIn(str(figs.EXAMPLES_DIR), layer["html"])
        self.assertIn('id="fig1-b"', layer["html"])
        self.assertIn("swap: true", "\n".join(layer["js"]))

    def test_the_page_has_nothing_random_and_no_clock(self):
        beats, downs = _beats(30)
        rows = figs.parse_figures(["star-happy bounce left", "star-wave spin right"])
        placed = figs.place_assets(rows, self.home / "p" / "assets")
        page = figs.clip_html(title="t", shape="square", seconds=8, figure=placed[0], move="hop",
                              beats=beats, downbeats=downs)
        layer = figs.figure_layer(placed, shape="landscape", seconds=30, beats=beats, downbeats=downs)
        for text in (page, "\n".join(layer["js"])):
            self.assertNotIn("Math.random", text)
            self.assertNotIn("Date", text)
            self.assertNotIn("performance.now", text)
            self.assertNotIn("onUpdate", text)


@unittest.skipUnless(NODE, "node isn't on this machine")
class MotionTests(TempHome):
    """Runs the page's own motion code in node, frame by frame, forwards and backwards."""

    def _run(self, script: str) -> dict:
        js = self.home / "page.js"
        js.write_text(HARNESS.replace("%SCRIPT%", script), encoding="utf-8")
        proc = subprocess.run([NODE, str(js)], capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr[-1500:])
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def _placed(self, move="bounce"):
        row = figs.parse_figures([f"star-happy {move} left"])[0]
        return figs.place_assets([row], self.home / "p" / "assets")[0]

    def test_every_move_in_every_shape_is_one_unbroken_chain_per_property(self):
        beats, downs = _beats(8)
        for shape in SHAPES:
            for move in figs.FIGURE_MOVES:
                fig = self._placed()
                page = figs.clip_html(title="t", shape=shape, seconds=8, figure=fig, move=move,
                                      beats=beats, downbeats=downs)
                out = self._run(_script(page))
                seen = {}
                for r in out["rows"]:
                    key = (r["sel"], r["prop"])
                    self.assertNotIn(key, seen, f"{key} has more than one tween")
                    seen[key] = r
                    self.assertEqual(r["at"], 0)
                    self.assertAlmostEqual(r["dur"], 8, places=5)
                    self.assertTrue(r["same"], f"{key} differs seeking backwards ({move}, {shape})")
                body = {p: seen[("#fig1-body", p)] for p in ("y", "scaleX", "scaleY", "rotation")}
                h = figs.layout([dict(fig, move=move, place="centre")], shape, None, figs.CLIP_HEIGHT)[0]["height"]
                self.assertLess(body["y"]["jump"], 0.08 * h)
                self.assertLess(body["scaleY"]["jump"], 0.025)
                self.assertLess(body["rotation"]["jump"], 3.0)
                self.assertTrue(0.95 < body["scaleY"]["min"] and body["scaleY"]["max"] < 1.05)   # gentle squash
                self.assertTrue(-0.19 * h <= body["y"]["min"] and body["y"]["max"] <= 0.001)      # never below the floor
                if move == "spin":
                    self.assertLess(body["scaleX"]["min"], -0.9)          # the paper-doll turn shows its back
                else:
                    self.assertTrue(0.96 < body["scaleX"]["min"] and body["scaleX"]["max"] < 1.04)
                if move == "still":
                    self.assertLess(abs(body["rotation"]["max"]), 1e-9)

    def test_a_four_minute_song_with_four_figures_stays_a_few_dozen_tweens(self):
        beats, downs = _beats(240)
        rows = figs.parse_figures(["star-happy bounce left until 1:10 then wave", "star-wave spin right",
                                   "star-sleepy sway centre", "star-happy wave left"])
        placed = figs.place_assets(rows, self.home / "p" / "assets")
        layer = figs.figure_layer(placed, shape="landscape", seconds=240, beats=beats, downbeats=downs)
        out = self._run("const tl = gsap.timeline({ paused: true });\n" + "\n".join(layer["js"]))
        self.assertLessEqual(out["tweens"], 40)
        self.assertTrue(all(r["same"] for r in out["rows"]))

    def test_every_frame_of_every_move_stays_inside_its_reach(self):
        beats, downs = _beats(8)
        motion = {}
        for move in figs.FIGURE_MOVES:
            fig = {"src": "assets/x.png", "aspect": 0.7, "feet_x": 0.4, "move": move, "place": "centre"}
            layer = figs.figure_layer([fig], shape="square", seconds=8, beats=beats, downbeats=downs, arrive=1.0)
            h = layer["boxes"][0]["height"]
            out = self._run("const tl = gsap.timeline({ paused: true });\n" + "\n".join(layer["js"]))
            v = {r["prop"]: r["vals"] for r in out["rows"] if r["sel"] == "#fig1-body"}
            motion[move] = [(-y / h, sx, sy, rot) for y, sx, sy, rot in
                            zip(v["y"], v["scaleX"], v["scaleY"], v["rotation"])]
        for shape in SHAPES:
            band = figs.lyric_band(shape, "pills", [{"text": LONG}])
            fs = [dict(TALL, move="spin", place="left", size="large"), dict(WIDE, move="sway", place="right"),
                  dict(LEAN, move="hop", place="centre")]
            boxes = figs.layout(fs, shape, band)
            for f, b in zip(fs, boxes):
                for move in figs._moves_of(f):
                    for lift, sx, sy, rot in motion[move]:
                        a = math.radians(rot)
                        hh, ww = b["height"], b["width"]
                        for dx, dy in ((-f["feet_x"] * ww, 0.0), ((1 - f["feet_x"]) * ww, 0.0),
                                       (-f["feet_x"] * ww, -hh), ((1 - f["feet_x"]) * ww, -hh)):
                            x, y = dx * sx, dy * sy
                            px = b["feet_x"] + x * math.cos(a) - y * math.sin(a)
                            py = b["feet_y"] - lift * hh + x * math.sin(a) + y * math.cos(a)
                            self.assertTrue(b["reach_left"] - 0.5 <= px <= b["reach_right"] + 0.5, (move, b))
                            self.assertTrue(b["reach_top"] - 0.5 <= py <= b["reach_bottom"] + 0.5, (move, b))


class ClipTests(TempHome):
    def test_figure_clip_builds_a_self_contained_project_and_starts_a_draft_job(self):
        out = figs.figure_clip("Tester", "star-happy", move="Bounce", seconds=6, _spawn=lambda job_id, log: 4242)
        project = Path(out["folder"])
        self.assertTrue(project.name.startswith("hf-figure-star-happy-bounce"))
        self.assertTrue((project / "index.html").is_file() and (project / "hyperframes.json").is_file())
        self.assertTrue(any(p.name.startswith("figure_1_a_") for p in (project / "assets").iterdir()))
        page = (project / "index.html").read_text(encoding="utf-8")
        self.assertNotIn(str(figs.EXAMPLES_DIR), page)
        job = jobs.read(out["job_id"])
        self.assertEqual(job["kind"], "figure_clip")
        self.assertTrue(job["draft"])
        self.assertIn(str(Path("out") / "drafts"), job["out"])
        again = figs.figure_clip("Tester", "star-happy", move="bounce", seconds=6, _spawn=lambda j, l: 1)
        self.assertNotEqual(again["folder"], out["folder"])          # a second clip never overwrites

    def test_figure_clip_refuses_plainly(self):
        for kwargs, says in (({"move": "moonwalk"}, "move should be"), ({"seconds": 1}, "between 2"),
                             ({"shape": "round"}, "shape"), ({"background": "nowhere.png"}, "no background")):
            with self.assertRaises(StudioRefused, msg=kwargs) as cm:
                figs.figure_clip("", "star-happy", _spawn=lambda j, l: 1, **kwargs)
            self.assertIn(says.lower(), str(cm.exception).lower())
        self.assertEqual(list(self.settings.projects_dir.iterdir()), [])

    def test_the_clip_job_checks_renders_and_lands_only_a_final(self):
        from studio import hyperframes as hf
        saved = (hf.hf_check, hf.render_project)
        try:
            hf.hf_check = lambda project: {"ok": True, "errors": 0, "warnings": 0, "findings": []}

            def fake_render(job, project, out, draft, **_):
                Path(out).parent.mkdir(parents=True, exist_ok=True)
                Path(out).write_bytes(b"\x00" * 64)
                return 0
            hf.render_project = fake_render
            for draft in (True, False):
                started = figs.figure_clip("", "star-wave", move="wave", draft=draft, _spawn=lambda j, l: 1)
                done = jobs.run(started["job_id"])
                self.assertEqual(done["status"], "done", done.get("error"))
                self.assertEqual(bool(done["landed"]), not draft)
            landed = list((self.settings.output_dir / "clips").iterdir())
            self.assertEqual(len(landed), 1)
            hf.hf_check = lambda project: {"ok": False, "errors": 2, "warnings": 0, "findings": ["bad thing"]}
            started = figs.figure_clip("", "star-happy", draft=True, _spawn=lambda j, l: 1)
            failed = jobs.run(started["job_id"])
            self.assertEqual(failed["status"], "failed")
            self.assertIn("bad thing", failed["error"])
            self.assertFalse(Path(started["folder"]).exists())        # taken down again
        finally:
            hf.hf_check, hf.render_project = saved


@unittest.skipUnless(os.environ.get("STUDIO_REAL_TOOLS") == "1", "real HyperFrames runs are opt-in (STUDIO_REAL_TOOLS=1)")
class RealHyperFramesTests(TempHome):
    def setUp(self):
        super().setUp()
        if REAL_NODE_DIR:          # TempHome clears STUDIO_* settings; keep the node folder given to the run
            os.environ["STUDIO_NODE_DIR"] = REAL_NODE_DIR
        from studio import config
        self.settings = config.ensure_home(config.load(refresh=True))

    def test_a_figure_clip_project_passes_hyperframes_check(self):
        from studio import hyperframes as hf
        out = figs.figure_clip("", "star-happy", move="spin", seconds=4, _spawn=lambda j, l: 1)
        report = hf.hf_check(Path(out["folder"]))
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["errors"], 0)


if __name__ == "__main__":
    unittest.main()
