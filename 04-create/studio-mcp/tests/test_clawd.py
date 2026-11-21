"""The optional live-Clawd add-on, with the kit FAKED: no browser, no painting, no network."""

from __future__ import annotations

import json
import os
import random
import unittest
from pathlib import Path
from unittest import mock

from studio_test_base import TempHome

from studio import clawd, jobs
from studio.common import StudioRefused

# A small stand-in for the kit's src/clawd.js, shaped like the real one (read as text, never run).
FAKE_CLAWD_JS = """
const EMO = {
  neutral: { eyes: 'normal' },
  happy: { eyes: 'happy' },
  surprised: { eyes: 'wide' },
  love: { eyes: 'heart' },
};

function move(style, t, seed) {
  switch (style) {
    case 'bounce': return {};
    case 'sway': return {};
    case 'idle': return {};
  }
  if (style === 'mix') return {};
}
"""


def make_fake_kit(root: Path, source: str = FAKE_CLAWD_JS) -> dict:
    kit = root / "ClaudeAnimationBase"
    for rel in ("src/core.js", "node_modules/p5/lib/p5.min.js", "node_modules/p5.brush/dist/p5.brush.js"):
        (kit / rel).parent.mkdir(parents=True, exist_ok=True)
        (kit / rel).write_text("// fake", encoding="utf-8")
    (kit / "src" / "clawd.js").write_text(source, encoding="utf-8")
    (kit / ".git").mkdir()
    (kit / ".git" / "HEAD").write_text("0123456789abcdef0123456789abcdef01234567\n", encoding="ascii")
    pw = root / "playwright"
    pw.mkdir()
    (pw / "package.json").write_text("{}", encoding="utf-8")
    chrome = root / "chrome.exe"
    chrome.write_text("fake", encoding="utf-8")
    node_dir = root / "node"
    node_dir.mkdir()
    (node_dir / ("node.exe" if os.name == "nt" else "node")).write_text("fake", encoding="utf-8")
    return {"clawd_kit": str(kit), "clawd_playwright": str(pw), "clawd_chromium": str(chrome),
            "node_dir": str(node_dir)}


class TheWords(TempHome):
    def test_names_are_read_from_the_kit_source_as_text(self):
        self.assertEqual(clawd.kit_emotions(FAKE_CLAWD_JS), ("neutral", "happy", "surprised", "love"))
        self.assertEqual(clawd.kit_styles(FAKE_CLAWD_JS), ("bounce", "sway", "idle", "mix"))
        self.assertEqual(clawd.kit_emotions("nothing here"), ())

    def test_without_the_kit_the_tested_names_stand_in_and_say_so(self):
        info = clawd.emotions_and_dances()
        self.assertIn("suspicious", info["emotions"])
        self.assertIn("shimmy", info["dances"])
        self.assertEqual(info["move_words"]["dance"], "mix")
        self.assertEqual(info["move_words"]["still"], "idle")
        self.assertIn("isn't installed", info["read_from"])

    def test_with_the_kit_its_own_names_are_used(self):
        self.write_config(**make_fake_kit(self.home / "tools"))
        info = clawd.emotions_and_dances()
        self.assertEqual(info["emotions"], ["neutral", "happy", "surprised", "love"])
        self.assertIn("installed kit", info["read_from"])
        with self.assertRaisesRegex(StudioRefused, "no emotion called 'sleepy'"):
            clawd.check_emotion("sleepy")

    def test_the_acting_starts_after_a_word_ending_in_a_colon_never_inside_a_time(self):
        self.assertEqual(clawd.split_acting("clawd alive bounce right from 0:20: happy, 0:41 excited"),
                         ("clawd alive bounce right from 0:20", "happy, 0:41 excited"))
        self.assertEqual(clawd.split_acting("clawd alive bounce from 0:20 : happy"),
                         ("clawd alive bounce from 0:20", "happy"))
        self.assertEqual(clawd.split_acting("clawd-happy alive dance right"), ("clawd-happy alive dance right", None))

    def test_emotions_over_time_read_like_a_person_types_them(self):
        self.assertEqual(clawd.parse_acting("happy, 0:41 excited, at 1:10 sleepy"),
                         [[None, "happy"], [41.0, "excited"], [70.0, "sleepy"]])
        self.assertEqual(clawd.parse_acting("happy, excited at 3s"), [[None, "happy"], [3.0, "excited"]])
        for bad, said in (("", "After the colon"), ("happy, excited", "needs a time"),
                          ("happy, 0:20 sad, 0:10 love", "order of time"), ("hapy", "did you mean happy"),
                          ("very very happy", "can't read")):
            with self.assertRaisesRegex(StudioRefused, said):
                clawd.parse_acting(bad)

    def test_only_clawd_comes_alive(self):
        self.assertEqual(clawd.alive_figure("Clawd Happy")["pose"], "happy")
        self.assertEqual(clawd.alive_figure("clawd")["pose"], "neutral")
        self.assertEqual(clawd.alive_figure("clawd-hat-party")["pose"], "hat-party")
        with self.assertRaisesRegex(StudioRefused, "Only Clawd can come alive"):
            clawd.alive_figure("star-wave")
        with self.assertRaisesRegex(StudioRefused, "isn't one"):
            clawd.alive_figure("clawd-zzz")
        self.assertEqual(clawd.check_alive_move("Dance"), "mix")
        with self.assertRaisesRegex(StudioRefused, "move should be one of"):
            clawd.check_alive_move("cartwheel")


class TheClock(unittest.TestCase):
    def test_every_song_beat_is_exactly_a_whole_kit_beat_even_when_the_tempo_wanders(self):
        rng = random.Random(7)
        beats, t = [], 0.37
        for _ in range(400):           # about 4 minutes, wandering 92-108 BPM
            beats.append(round(t, 4))
            t += 60.0 / rng.uniform(92, 108)
        downs = beats[1::4]
        clock = clawd.kit_clock(beats, downs)
        for k, b in enumerate(clock["beats"]):
            expected = clock["offset"] + (k + clock["c"]) * clock["beat"]
            self.assertAlmostEqual(clawd.song_to_kit(clock, b), expected, places=3)
        first_down = clock["beats"].index(downs[0])
        self.assertEqual((first_down + clock["c"]) % 4, 0)
        self.assertGreaterEqual(clawd.song_to_kit(clock, 0.0), clock["offset"] - 1e-6)

    def test_the_only_timing_error_is_the_drawing_grid(self):
        beats = [0.5 + 0.61 * k for k in range(100)]
        clock = clawd.kit_clock(beats, beats[::4])
        self.assertLessEqual(clawd.worst_drift(clock, 3.0, 40.0), 1 / 24 + 1e-4)   # rounded to 4 places

    def test_no_beats_is_a_plain_100_bpm(self):
        clock = clawd.kit_clock([], [])
        self.assertAlmostEqual(clock["bpm"], 100.0, places=3)

    def test_drawings_are_painted_where_they_are_shown(self):
        times = clawd.drawing_times(10.0, 1.0)
        self.assertEqual(len(times), 12)
        self.assertAlmostEqual(times[0], 10.0 + 0.3 / 12, places=4)


class TheMatte(unittest.TestCase):
    def test_alpha_and_colour_come_back_from_white_and_black(self):
        for colour, a in (((215, 118, 85), 1.0), ((215, 118, 85), 0.6), ((40, 30, 20), 0.3), ((10, 200, 90), 0.9)):
            white = tuple(round(c * a + 255 * (1 - a)) for c in colour)
            black = tuple(round(c * a) for c in colour)
            r, g, b, alpha = clawd.two_ground_alpha(white, black)
            self.assertLessEqual(abs(alpha - round(a * 255)), 2)
            for got, want in zip((r, g, b), colour):
                self.assertLessEqual(abs(got - want), 3)

    def test_the_faintest_and_the_pale_washes_are_dropped(self):
        a = 0.08                       # under the floor
        c = (120, 120, 120)
        self.assertEqual(clawd.two_ground_alpha(tuple(round(x * a + 255 * (1 - a)) for x in c),
                                                tuple(round(x * a) for x in c)), (0, 0, 0, 0))
        a, pale = 0.4, (250, 245, 235)  # a see-through pale wash
        self.assertEqual(clawd.two_ground_alpha(tuple(round(x * a + 255 * (1 - a)) for x in pale),
                                                tuple(round(x * a) for x in pale)), (0, 0, 0, 0))
        dark = (60, 40, 30)            # ink at the same alpha is kept
        self.assertNotEqual(clawd.two_ground_alpha(tuple(round(x * a + 255 * (1 - a)) for x in dark),
                                                   tuple(round(x * a) for x in dark))[3], 0)

    def test_the_driver_solves_the_same_matte_and_keeps_the_network_out(self):
        js = clawd.DRIVER.read_text(encoding="utf-8")
        self.assertIn("let a = 1 - d / 255", js)
        self.assertIn("k[i + j] / a", js)
        self.assertIn("startsWith('file:') ? r.continue() : r.abort()", js)
        self.assertNotIn("studio.html", js.replace("Its studio page", ""))
        self.assertNotIn("C:/", js)
        self.assertIn("never overwritten", js)
        self.assertIn("'libvpx-vp9', '-pix_fmt', 'yuva420p'", js)

    def test_the_maker_script_needs_its_paths_and_never_overwrites(self):
        maker = clawd.DRIVER.parents[2] / "addons" / "clawd" / "make_clawd_poses.mjs"
        text = maker.read_text(encoding="utf-8")
        self.assertIn("for (const need of ['kit', 'out', 'playwright', 'chrome'])", text)
        self.assertIn("if (existsSync(f)) { skipped.push(p.name); continue; }", text)
        self.assertNotIn("overwrite)", text)
        self.assertIn("r.abort()", text)
        self.assertIn("JohnHeibel/ClaudeAnimationBase", text)


class TheKit(TempHome):
    def setUp(self):
        super().setUp()
        self.kit = make_fake_kit(self.home / "tools")
        self.write_config(**self.kit)

    def test_each_missing_piece_is_refused_and_the_stills_still_work(self):
        clawd.need_kit()
        for key in ("clawd_kit", "clawd_playwright", "clawd_chromium"):
            cfg = dict(self.kit)
            cfg[key] = ""
            self.write_config(**cfg)
            with self.assertRaisesRegex(StudioRefused, "still figures still work"):
                clawd.need_kit()
        os.remove(Path(self.kit["clawd_kit"]) / "node_modules" / "p5" / "lib" / "p5.min.js")
        self.write_config(**self.kit)
        with self.assertRaisesRegex(StudioRefused, "npm ci --ignore-scripts"):
            clawd.need_kit()

    def test_the_commit_is_read_as_text(self):
        self.assertEqual(clawd.kit_commit(), "0123456789abcdef0123456789abcdef01234567")

    def test_the_environment_carries_no_secret(self):
        planted = {"OPENAI_API_KEY": "s1", "GITHUB_TOKEN": "s2", "SOME_SECRET": "s3", "NPM_AUTH": "s4"}
        with mock.patch.dict(os.environ, planted):
            env = clawd.scrubbed_env()
        for name in planted:
            self.assertNotIn(name, env)
        self.assertIn(self.kit["node_dir"], env["PATH"])

    def _fake_run(self, calls):
        def run(cmd, env, cwd, capture_output, text, timeout):
            calls.append(cmd)
            job = json.loads(Path(cmd[-1].split("=", 1)[1]).read_text(encoding="utf-8"))
            Path(job["out"]).write_bytes(b"fake webm")

            class P:
                returncode = 0
                stdout = json.dumps({"ok": True, "drawings": len(job["taus"]), "ms_per_drawing": 400})
                stderr = ""
            return P()
        return run

    def test_the_same_acting_is_painted_once(self):
        alive = {"style": "bounce", "move_word": "bounce", "keys": [[None, "happy"]], "seed": 0}
        job = clawd.paint_job(alive=alive, start=0.0, seconds=2.0, clock=clawd.kit_clock([], []), u=20)
        calls = []
        first = clawd.paint(job, "test", _run=self._fake_run(calls))
        again = clawd.paint(job, "test", _run=self._fake_run(calls))
        self.assertFalse(first["cached"])
        self.assertTrue(again["cached"])
        self.assertEqual(len(calls), 1)
        self.assertTrue(first["webm"].startswith(str(self.home)))
        self.assertIn("MIT", json.loads(Path(first["json"]).read_text(encoding="utf-8"))["kit"])
        other = clawd.paint_job(alive=dict(alive, keys=[[None, "love"]]), start=0.0, seconds=2.0,
                                clock=clawd.kit_clock([], []), u=20)
        self.assertNotEqual(clawd.cache_key(job), clawd.cache_key(other))

    def test_parse_alive_and_paint_alive_place_him_in_his_box(self):
        row = clawd.parse_alive({"figure": "clawd-happy", "move": "bounce", "acting": "happy, 0:03 love"},
                                total=20.0)
        self.assertEqual(row["alive"]["style"], "bounce")
        self.assertAlmostEqual(row["aspect"], clawd.box_aspect(row["units"]))
        with self.assertRaisesRegex(StudioRefused, "not with 'then'"):
            clawd.parse_alive({"figure": "clawd", "then": "wave"}, total=20.0)
        with self.assertRaisesRegex(StudioRefused, "at most 5 minutes"):
            clawd.parse_alive({"figure": "clawd"}, total=400.0)
        assets = self.home / "projects" / "hf-test" / "assets"
        assets.mkdir(parents=True)
        painted = []

        def fake_paint(job, what, log=None):
            painted.append(job)
            webm = self.home / "clawd_cache" / "k.webm"
            webm.parent.mkdir(parents=True, exist_ok=True)
            webm.write_bytes(b"webm")
            return {"webm": str(webm), "key": "abcdef0123456789", "cached": False}

        out = clawd.paint_alive(dict(row, figure="clawd-happy", **{"from": 2.0}), {"height": 300.0},
                                seconds=20.0, beats=[], downbeats=[], arrive=1.0, assets=assets, _paint=fake_paint)
        self.assertEqual(out["video_start"], 2.0)
        self.assertEqual(out["video_dur"], 18.0)
        self.assertTrue((assets / Path(out["video"]).name).is_file())
        self.assertEqual(painted[0]["height"] % 2, 0)

    def test_clawd_clip_builds_one_job_that_paints_then_renders(self):
        written = {}

        class FakeHF:
            @staticmethod
            def shape_size(shape):
                return {"square": (1080, 1080), "landscape": (1920, 1080), "vertical": (1080, 1920)}[shape]

            @staticmethod
            def write_project_files(project, html, assets):
                (project / "index.html").write_text(html, encoding="utf-8")
                written["html"] = html

            @staticmethod
            def hf_check(project):
                return {"ok": True, "errors": 0, "warnings": 0, "findings": []}

            @staticmethod
            def render_project(job, project, out, draft):
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(b"mp4")
                return 0

        spawned = []
        with mock.patch.object(clawd, "_hyperframes", return_value=FakeHF):
            r = clawd.clawd_clip("Wren", acting="bounce: happy, 0:03 surprised", seconds=6, draft=False,
                                 _spawn=lambda job_id, log: spawned.append(job_id) or 0)
            job = jobs.read(r["job_id"])
            self.assertEqual(job["kind"], "clawd_clip")
            self.assertTrue(job["heavy"])
            self.assertIn("data-composition-id=\"main\"", written["html"])
            self.assertIn("assets/clawd_alive.webm", written["html"])
            self.assertNotIn("Math.random", written["html"])
            self.assertNotIn("Date.now", written["html"])

            def fake_paint(job, what, log=None):
                webm = self.home / "clawd_cache" / "x.webm"
                webm.parent.mkdir(parents=True, exist_ok=True)
                webm.write_bytes(b"webm")
                return {"webm": str(webm), "key": "x" * 20, "cached": False}

            out = clawd.run_clawd_clip_job(job, _paint=fake_paint)
        self.assertNotIn("error", out)
        self.assertTrue(Path(out["video"]).is_file())
        self.assertTrue(out["landed"].startswith(str(self.settings.output_dir / "clips")))
        for bad, said in (("", "Say what he does"), ("cartwheel: happy", "I don't know 'cartwheel:'".replace(":", "")),
                          ("happy, 0:09 love", "past the end")):
            with mock.patch.object(clawd, "_hyperframes", return_value=FakeHF):
                with self.assertRaises(StudioRefused):
                    clawd.clawd_clip(acting=bad, seconds=6, _spawn=lambda *a: 0)
        with self.assertRaisesRegex(StudioRefused, "between 2 and 60"):
            with mock.patch.object(clawd, "_hyperframes", return_value=FakeHF):
                clawd.clawd_clip(acting="happy", seconds=90, _spawn=lambda *a: 0)


if __name__ == "__main__":
    unittest.main()
