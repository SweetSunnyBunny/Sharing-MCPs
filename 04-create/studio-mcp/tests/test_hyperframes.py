"""HyperFrames: the lyric video page, backdrops, shapes, the lyric video job, renders and film_look.

Everything here is invented: a made-up song called "Paper Boats", a synthetic tone for audio and a
hand-written timing. The default suite runs no HyperFrames, no browser and no model. The tests marked
STUDIO_REAL_TOOLS=1 run the real HyperFrames (Node 22+ on PATH, or node_dir set) on a tiny project.
"""

import json
import os
import re
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from studio_test_base import TempHome, tone_wav
from studio import config, hyperframes as hf, jobs
from studio.common import StudioRefused

REAL = os.environ.get("STUDIO_REAL_TOOLS") == "1"

SHEET = """[Verse]
Fold the paper, set it down
Let the river take it round
[Chorus]
Paper boats are sailing home
Over water, all alone
"""

LINES = [
    {"section": "Verse", "text": "Fold the paper, set it down", "cover": 1.0, "start": 3.0, "end": 4.9},
    {"section": "Verse", "text": "Let the river take it round", "cover": 1.0, "start": 5.2, "end": 7.0},
    {"section": "Chorus", "text": "Paper boats are sailing home", "cover": 1.0, "start": 8.0, "end": 10.0},
    {"section": "Chorus", "text": "Over water, all alone", "cover": 1.0, "start": 10.4, "end": 12.4},
]


def timing(seconds=16.0):
    return {"word_timings": [], "beats": [0.5 * i for i in range(int(seconds * 2))],
            "downbeats": [2.0 * i for i in range(int(seconds / 2))], "vocal": ""}


def make_video(path: Path, seconds=3, size="320x180", color=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    src = f"color=c={color}:s={size}:d={seconds}" if color else f"testsrc=size={size}:rate=30:duration={seconds}"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", src, "-pix_fmt", "yuv420p", str(path)],
                   check=True, capture_output=True)
    return path


class StudioCase(TempHome):
    """A timed, invented song in its own song folder, the way the timing job leaves it."""

    def make_timed_song(self, seconds=16.0, title="Paper Boats", lines=LINES):
        from studio import songs
        folder = self.settings.song_folders_dirs[0] / title.replace(" ", "_")
        folder.mkdir(parents=True, exist_ok=True)
        audio = tone_wav(folder / f"{title}.wav", seconds=seconds, voiced=[(3, 12.4)])
        cache = songs.cache_dir(audio, title)
        cache.mkdir(parents=True, exist_ok=True)
        (cache / "lyrics.txt").write_text(songs.clean_sheet(SHEET), encoding="utf-8")
        (cache / "timing.json").write_text(json.dumps(timing(seconds)), encoding="utf-8")
        (cache / "song.lines.json").write_text(json.dumps(lines), encoding="utf-8")
        (cache / "song.check.json").write_text(json.dumps({"unsheeted": [], "long_lines": []}), encoding="utf-8")
        return audio, cache


class WordsTest(TempHome):
    def test_words_forgive_case_and_spaces(self):
        self.assertEqual(hf.check_look(" Kinetic "), "kinetic")
        self.assertEqual(hf.check_shape("VERTICAL"), "vertical")
        self.assertEqual(hf.check_backdrop("none"), "")
        self.assertEqual(hf.check_backdrop("Bars"), "bars")
        self.assertEqual(hf.shape_size("square"), (1080, 1080))
        self.assertEqual(hf.check_version("V2"), "v2")

    def test_wrong_words_are_refused_with_the_list(self):
        with self.assertRaisesRegex(StudioRefused, "pills, kinetic"):
            hf.check_look("sparkly")
        with self.assertRaisesRegex(StudioRefused, "bars, wash, pulse"):
            hf.check_backdrop("confetti")
        with self.assertRaisesRegex(StudioRefused, "v2"):
            hf.check_version("second")


class PageTest(TempHome):
    def page(self, **kw):
        args = dict(title="Paper Boats", credit="a test", look="pills", background="", song="assets/song.wav",
                    seconds=16.0, lines=[dict(l) for l in LINES], downbeats=timing()["downbeats"])
        args.update(kw)
        return hf.lyric_index_html(**args)

    def test_contract(self):
        html = self.page()
        self.assertIn('data-composition-id="main"', html)
        self.assertIn('window.__timelines["main"] = tl;', html)
        self.assertIn('<audio id="song"', html)
        self.assertIn(hf.GSAP_URL, html)
        self.assertIn("gsap.timeline({ paused: true })", html)
        self.assertIn('id="titlecard"', html)          # first line at 3 s: room for a title card
        self.assertEqual(html.count('class="clip low"'), 4)

    def test_no_title_card_when_the_singing_starts_at_once(self):
        early = [dict(l, start=l["start"] - 2.5, end=l["end"] - 2.5) for l in LINES]
        self.assertNotIn('id="titlecard"', self.page(lines=early))

    def test_default_colours_are_untouched_and_a_palette_recolours(self):
        plain = self.page()
        self.assertEqual(plain, self.page(palette=None))
        coloured = self.page(palette={"pill": "rgba(10,20,30,0.90)", "text": "#FAFAFA", "glow": "rgba(1,2,3,0.14)",
                                      "bg_from": "#000000", "bg_to": "#111111"})
        self.assertIn(".pill { background: rgba(10,20,30,0.90); }", coloured)

    def test_font_file_only_when_given(self):
        self.assertNotIn("@font-face", self.page())
        self.assertIn("@font-face", self.page(font=True))

    def test_shapes(self):
        for shape, (w, h) in hf.SHAPE_SIZES.items():
            html = self.page(shape=shape)
            self.assertIn(f'data-width="{w}" data-height="{h}"', html)
        self.assertIn("padding-bottom: 330px", self.page(shape="vertical"))
        self.assertNotIn("padding-bottom: 330px", self.page(shape="landscape"))

    def test_kinetic_words_arrive_one_by_one(self):
        html = self.page(look="kinetic")
        self.assertIn('id="l0w0"', html)
        self.assertIn('tl.fromTo("#stage"', html)

    def test_every_frame_is_a_pure_function_of_time(self):
        env = {"hz": 10, "song": [(i * 7) % 100 for i in range(170)], "vocal": [(i * 3) % 100 for i in range(170)]}
        for name in ("bars", "wash", "pulse"):
            for shape in hf.SHAPES:
                html = self.page(backdrop=name, shape=shape, beats=timing()["beats"], envelope=env)
                script = html.split("<script>", 2)[-1]
                for forbidden in ("Math.random", "Date.now", "new Date", "performance.now", "onUpdate",
                                  "setTimeout", "requestAnimationFrame"):
                    self.assertNotIn(forbidden, script, f"{name}/{shape} uses {forbidden}")
                self.assertNotIn("filter:", script)          # a CSS filter string is never tweened
                self.assertIn(f'id="bd-{"bars" if name == "bars" else "wa" if name == "wash" else "pulse"}"', html)

    def test_bars_are_one_tween_per_bar_pair_not_one_per_sample(self):
        env = {"hz": 10, "song": [50] * 2400, "vocal": [50] * 2400}      # four minutes of loudness
        parts = hf.backdrop_parts("bars", seconds=240, beats=[0.5 * i for i in range(480)], downbeats=[], envelope=env)
        self.assertEqual(sum(l.count("tl.fromTo") for l in parts["js"]), 1)   # inside one loop over the bars
        self.assertIn("for (var k = 0; k < H; k++)", "\n".join(parts["js"]))

    def test_no_backdrop_is_empty(self):
        self.assertEqual(hf.backdrop_parts(""), {"css": "", "html": "", "js": []})


class CheckParseTest(TempHome):
    CLEAN_JSON = json.dumps({"ok": True, "lint": {"ok": True, "errorCount": 0, "warningCount": 2, "findings": [
        {"severity": "warning", "message": "nested element", "selector": "#line-0"}]},
        "runtime": {"ok": True, "errorCount": 0, "warningCount": 0, "findings": []}})
    BAD_JSON = json.dumps({"ok": False, "lint": {"ok": False, "errorCount": 1, "warningCount": 0, "findings": [
        {"severity": "error", "message": "missing asset", "selector": "#bg"}]}})

    def fake_run(self, stdout, code=0):
        return mock.patch.object(hf, "run", return_value=subprocess.CompletedProcess([], code, stdout, ""))

    def test_clean_json_passes(self):
        with self.fake_run(self.CLEAN_JSON):
            res = hf.hf_check(self.home)
        self.assertTrue(res["ok"])
        self.assertEqual(res["errors"], 0)
        self.assertEqual(res["warnings"], 2)

    def test_errors_fail_and_are_quoted(self):
        with self.fake_run(self.BAD_JSON, code=1):
            res = hf.hf_check(self.home)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"], 1)
        self.assertIn("missing asset", " ".join(res["findings"]))

    def test_plain_text_clean_lint_is_not_read_as_errors(self):
        # a lint with nothing to say prints "0 errors, 0 warnings", not "0 error(s), 0 warning(s)"
        text = "Lint\n  ✓ 0 errors, 0 warnings\nRuntime\n  ✓ 0 errors, 0 warnings\nCheck passed\n"
        counts = hf.check_counts(text)
        self.assertEqual(counts["errors"], 0)
        self.assertTrue(counts["passed"])
        self.assertEqual(hf.check_counts("2 error(s), 1 warning(s)\nCheck failed")["errors"], 2)

    def test_error_lines_skip_gpu_chatter(self):
        said = hf.error_lines("[hyperframes] browserGpuMode probe: auto\nError: cannot open index.html", "")
        self.assertNotIn("browserGpuMode", said)
        self.assertIn("cannot open", said)


class LookTimesTest(TempHome):
    def test_words(self):
        self.assertEqual(hf.look_times("every 5", 16), [0, 5, 10, 15])
        self.assertEqual(hf.look_times("3, 6.5, 0:10", 16), [3, 6.5, 10])
        self.assertEqual(len(hf.look_times("beats", 16)), 12)          # no lines: spread evenly
        self.assertEqual(len(hf.look_times("every 0.5", 100)), hf.SHEET_MAX_FRAMES)
        with self.assertRaises(StudioRefused):
            hf.look_times("whenever", 10)

    def test_beats_follow_the_lines(self):
        lines = self.home / "lines.json"
        lines.write_text(json.dumps({"lines": LINES}), encoding="utf-8")
        self.assertEqual(hf.look_times("beats", 16, lines), [3.35, 5.55, 8.35, 10.75])


class LyricJobTest(StudioCase):
    def start(self, **kw):
        return hf.lyric_video_start("Tester", "Paper Boats", kw.pop("title", "Paper Boats"),
                                    _spawn=lambda *a: 0, **kw)

    def setUp(self):
        super().setUp()
        self.audio, self.cache = self.make_timed_song()
        self.hf_ok = mock.patch.object(hf, "need_hyperframes", return_value=None)
        self.hf_ok.start()

    def tearDown(self):
        self.hf_ok.stop()
        super().tearDown()

    def fake_render(self, job, project, out, draft, **kw):
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"\x00" * 2048)
        return 0

    def run_job(self, job, check=None):
        check = check or {"ok": True, "errors": 0, "warnings": 3, "findings": []}
        with mock.patch.object(hf, "hf_check", return_value=check), \
                mock.patch.object(hf, "render_project", side_effect=self.fake_render):
            return jobs.run(job["job_id"])

    def test_plan_and_paths(self):
        job = self.start()
        self.assertEqual(job["status"], "queued")
        self.assertTrue(job["prepared"])
        self.assertNotIn("lyrics_text", job)
        self.assertEqual(Path(job["out"]), self.settings.projects_dir / "hf-lyric-paper-boats" / "out" / "paper_boats.mp4")
        vertical = self.start(shape="vertical", draft=True)
        self.assertEqual(Path(vertical["out"]).parent.name, "drafts")
        self.assertIn("hf-lyric-paper-boats-vertical", vertical["out"])
        self.assertTrue(Path(vertical["out"]).name.endswith("_vertical.mp4"))

    def test_final_is_rendered_and_lands_in_the_finished_folder(self):
        job = self.run_job(self.start(backdrop="pulse"))
        self.assertEqual(job["status"], "done", job.get("error"))
        landed = Path(job["landed"])
        self.assertEqual(landed.parent, self.settings.finished_dir)
        self.assertTrue(landed.is_file())
        page = (self.settings.projects_dir / "hf-lyric-paper-boats" / "index.html").read_text(encoding="utf-8")
        self.assertIn("Fold the paper, set it down", page)
        self.assertIn('id="bd-pulse"', page)
        self.assertTrue((self.settings.projects_dir / "hf-lyric-paper-boats" / "assets" / "song.wav").is_file())
        self.assertIn("film_look", job["next_step"])

    def test_draft_never_lands(self):
        job = self.run_job(self.start(draft=True))
        self.assertEqual(job["status"], "done", job.get("error"))
        self.assertEqual(job["landed"], "")
        self.assertFalse(self.settings.finished_dir.exists() and any(self.settings.finished_dir.iterdir()))
        self.assertIn("DRAFT", job["next_step"])

    def test_never_overwrites_a_video(self):
        job = self.run_job(self.start())
        self.assertEqual(job["status"], "done")
        with self.assertRaisesRegex(StudioRefused, "never overwrites"):
            self.start()
        self.assertEqual(self.start(version="v2")["version"], "v2")

    def test_failed_check_renders_nothing(self):
        job = self.run_job(self.start(), check={"ok": False, "errors": 2, "warnings": 0,
                                                "findings": ["error: missing asset (#bg)"]})
        self.assertEqual(job["status"], "failed")
        self.assertIn("missing asset", job["error"])
        self.assertFalse(Path(job["out"]).exists())

    def test_weak_lines_reach_next_step(self):
        lines = [dict(l) for l in LINES]
        lines[2]["cover"] = 0.3
        (self.cache / "song.lines.json").write_text(json.dumps(lines), encoding="utf-8")
        job = self.run_job(self.start())
        self.assertIn("by ear", job["next_step"])

    def test_untimed_song_needs_the_media_python(self):
        (self.cache / "song.lines.json").unlink()
        with self.assertRaisesRegex(StudioRefused, "media"):
            self.start()

    def test_background_must_be_readable(self):
        with self.assertRaises(StudioRefused):
            self.start(background=str(Path.home() / "nowhere" / "bg.png"))


class RenderAndLookTest(StudioCase):
    def project(self, name="hf-figure-test"):
        p = self.settings.projects_dir / name
        hf.write_project_files(p, "<!doctype html><html></html>", {})
        return p

    def test_write_project_files(self):
        song = tone_wav(self.home / "x.wav", seconds=1)
        p = hf.write_project_files(self.settings.projects_dir / "hf-x", "<html></html>", {"song.wav": song})
        self.assertTrue(hf.is_project(p))
        self.assertTrue((p / "assets" / "song.wav").is_file())
        with self.assertRaises(StudioRefused):
            hf.write_project_files(self.settings.projects_dir / "hf-y", "", {"../evil.wav": song})

    def test_film_render_start_and_run(self):
        self.project()
        with mock.patch.object(hf, "need_hyperframes", return_value=None):
            job = hf.film_render_start("Tester", "hf-figure-test", "Star Hop", draft=True, _spawn=lambda *a: 0)
        self.assertTrue(job["out"].endswith(os.path.join("out", "drafts", "star_hop.mp4")))
        with mock.patch.object(hf, "render_project",
                               side_effect=lambda j, p, o, d, **k: (o.parent.mkdir(parents=True, exist_ok=True),
                                                                    o.write_bytes(b"x" * 100))[-1] and 0):
            done = jobs.run(job["job_id"])
        self.assertEqual(done["status"], "done", done.get("error"))
        self.assertEqual(done["landed"], "")      # a draft

    def test_render_refusals(self):
        with mock.patch.object(hf, "need_hyperframes", return_value=None):
            with self.assertRaises(StudioRefused):
                hf.film_render_start("Tester", "../outside", "x")
            with self.assertRaises(StudioRefused):
                hf.film_render_start("Tester", "hf-missing", "x")
            self.project()
            with self.assertRaisesRegex(StudioRefused, "crf"):
                hf.film_render_start("Tester", "hf-figure-test", "x", crf=99)

    def test_render_command(self):
        cmd = hf.render_command(Path("out.mp4"), draft=True, crf=20, workers=2)
        self.assertIn("render", cmd)
        self.assertIn("--quality=draft", cmd)
        self.assertIn("--crf=20", cmd)
        self.assertIn("--workers=2", cmd)

    def test_contact_sheet_of_a_video(self):
        video = make_video(self.settings.work_dir("Tester") / "clip.mp4", seconds=4)
        text, data, mime = hf.contact_sheet(str(video), "every 1", "Tester")
        self.assertEqual(mime, "image/png")
        self.assertTrue(data.startswith(b"\x89PNG"))
        self.assertIn("4 frames", text)

    def test_contact_sheet_refusals(self):
        with self.assertRaises(StudioRefused):
            hf.contact_sheet("")
        with self.assertRaisesRegex(StudioRefused, "song, not a video"):
            hf.contact_sheet(str(self.home / "a.mp3"))
        job = jobs.start("render", "Tester", "x", {}, _spawn=lambda *a: 0)
        with self.assertRaisesRegex(StudioRefused, "queued"):
            hf.contact_sheet(job["job_id"])

    def test_snapshot_never_asks_for_a_description(self):
        p = self.project()
        p.joinpath("index.html").write_text('<div data-composition-id="main" data-duration="4"></div>', encoding="utf-8")
        seen = {}

        def fake(cmd, **kw):
            seen["cmd"] = cmd
            snaps = p / "snapshots"
            snaps.mkdir(exist_ok=True)
            from PIL import Image
            Image.new("RGB", (8, 8)).save(snaps / "contact-sheet.jpg")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with mock.patch.object(hf, "run", side_effect=fake):
            text, data, mime = hf.contact_sheet("hf-figure-test", "1, 2")
        self.assertIn("--describe", seen["cmd"])
        self.assertEqual(seen["cmd"][seen["cmd"].index("--describe") + 1], "false")
        self.assertEqual(mime, "image/jpeg")
        self.assertNotIn("GEMINI_API_KEY", hf.hf_env())
        self.assertEqual(hf.hf_env()["HYPERFRAMES_NO_TELEMETRY"], "1")


@unittest.skipUnless(REAL, "set STUDIO_REAL_TOOLS=1 to run the real HyperFrames (Node 22+ needed)")
class RealHyperFramesTest(StudioCase):
    def setUp(self):
        super().setUp()
        node = os.environ.get("STUDIO_TEST_NODE_DIR", "")
        if node:
            self.write_config(node_dir=node)

    def test_check_snapshot_and_draft_render(self):
        audio, cache = self.make_timed_song(seconds=8.0, lines=LINES[:2])
        project = self.settings.projects_dir / "hf-lyric-real"
        page = hf.lyric_index_html(title="Paper Boats", credit="", look="pills", background="",
                                   song="assets/song.wav", seconds=8.0, lines=LINES[:2],
                                   downbeats=[0, 2, 4, 6], beats=[0.5 * i for i in range(16)], backdrop="bars",
                                   envelope={"hz": 10, "song": [60] * 81, "vocal": [40] * 81})
        hf.write_project_files(project, page, {"song.wav": audio})
        check = hf.hf_check(project)
        self.assertTrue(check["ok"], check)
        self.assertEqual(check["errors"], 0)
        text, data, mime = hf.contact_sheet("hf-lyric-real", "3.5, 6")
        self.assertGreater(len(data), 1000)
        job = {"job_id": jobs.new_job_id("tester"), "log": str(self.home / "render.log"), "limit_s": 900}
        out = project / "out" / "drafts" / "real.mp4"
        self.assertEqual(hf.render_project(job, project, out, True), 0)
        self.assertTrue(out.is_file() and out.stat().st_size > 10_000)


if __name__ == "__main__":
    unittest.main()
