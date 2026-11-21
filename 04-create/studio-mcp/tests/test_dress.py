"""video_dress on synthetic clips and a picture made inside the test (test patterns, tones and a
drawn grid); no real video, song or picture is used."""

from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path

from studio_test_base import TempHome

from studio import dress, jobs, vocabulary
from studio.common import StudioRefused, ffprobe_json

FFMPEG = shutil.which("ffmpeg")
PROBE = {"seconds": 4.0, "has_audio": True, "has_video": True, "width": 640, "height": 360, "fps": 25.0}


def _make(cmd: list[str]) -> None:
    subprocess.run([FFMPEG, "-y", "-v", "error", *cmd], check=True, capture_output=True)


def _stream_seconds(path) -> dict:
    out = {}
    for s in ffprobe_json(Path(path)).get("streams", []):
        out[s["codec_type"]] = float(s.get("duration") or 0)
    return out


class DressPlainTests(TempHome):
    """The arithmetic and the commands, with no ffmpeg run."""

    def test_filter_values_survive_both_levels_of_quoting(self):
        self.assertEqual(dress.filter_value("C:/Fonts/a.ttf"), "'C\\:/Fonts/a.ttf'")
        quoted = dress.filter_value("C:/it's, [a]; 100%/f.ttf")
        self.assertTrue(quoted.startswith("'") and quoted.endswith("'"))
        self.assertIn("\\:", quoted)
        self.assertIn("'\\''", quoted)          # the apostrophe leaves the quotes, escaped, and comes back

    def test_atempo_chains_stay_in_range_and_multiply_to_the_factor(self):
        for factor in (0.25, 0.3, 0.5, 0.8, 1, 1.5, 2, 3, 4):
            stages = [float(s.split("=")[1]) for s in dress._atempo(factor).split(",")]
            self.assertTrue(all(0.5 <= s <= 2 for s in stages), (factor, stages))
            product = 1.0
            for s in stages:
                product *= s
            self.assertAlmostEqual(product, factor, places=4)

    def test_resize_never_stretches(self):
        landscape = dict(PROBE, width=1920, height=1080)
        self.assertEqual(dress.resize_frame(landscape, {"aspect": "9:16"}), (608, 1080, "cover"))
        self.assertEqual(dress.resize_frame(landscape, {"aspect": "1:1", "fit": "contain"}), (1920, 1920, "contain"))
        self.assertEqual(dress.resize_frame(landscape, {"aspect": "9:16", "quality": "high"}), (1080, 1920, "cover"))
        self.assertEqual(dress.resize_frame(landscape, {"quality": "medium"}), (1280, 720, "cover"))
        self.assertEqual(dress.resize_frame(landscape, {"width": 960}), (960, 540, "cover"))
        self.assertEqual(dress.resize_frame(landscape, {"aspect": " 16:9 ", "fit": " COVER "})[2], "cover")
        for options, says in (({}, "needs an aspect"), ({"aspect": "3:2"}, "aspect should be"),
                              ({"aspect": "1:1", "width": 50}, "not both"), ({"quality": "max"}, "quality should be"),
                              ({"aspect": "1:1", "fit": "stretch"}, "fit should be")):
            with self.assertRaises(StudioRefused, msg=options) as cm:
                dress.resize_frame(landscape, options)
            self.assertIn(says, str(cm.exception))

    def test_every_verb_builds_one_ffmpeg_command_that_never_overwrites(self):
        folder = self.home / "scratch"
        folder.mkdir()
        src, out = Path("in.mp4"), self.home / "out.mp4"
        cases = {"grain": ({"mode": "digital", "static": True}, "noise="),
                 "vignette": ({"intensity": 0.6}, "blend=all_mode=multiply"),
                 "speed": ({"factor": 3}, "atempo=2,atempo=1.5"),
                 "resize": ({"aspect": "4:5"}, "crop="),
                 "crop": ({"width": 200, "height": 100}, "crop=200:100:220:130"),
                 "extract_audio": ({"format": "flac"}, "flac"),
                 "ken_burns": ({"move": "left", "seconds": 2}, "perspective=")}
        for verb, (options, expect) in cases.items():
            cmd, said = dress.dress_command(verb, src, options, out, dict(PROBE), folder)
            self.assertIn("-n", cmd, verb)
            self.assertEqual(cmd[-1], str(out), verb)
            self.assertIn(expect, " ".join(cmd), verb)
        grain, _ = dress.dress_command("grain", src, {}, out, dict(PROBE), folder)
        self.assertIn("-maxrate", grain)
        self.assertIn("grain", grain[grain.index("-tune") + 1])
        self.assertTrue((folder / "vignette_mask.png").is_file())
        silent = dict(PROBE, has_audio=False)
        cmd, said = dress.dress_command("speed", src, {"factor": 0.5}, out, silent, folder)
        self.assertIn("-an", cmd)
        self.assertNotIn("atempo", " ".join(cmd))
        with self.assertRaises(StudioRefused):
            dress.dress_command("extract_audio", src, {}, out, silent, folder)

    def test_ken_burns_moves_ease_on_a_sub_pixel_window(self):
        for move in dress.KEN_BURNS_MOVES:
            vf, w, h, frames, fps, said = dress.ken_burns_filter({"move": f" {move.upper()} ", "seconds": 2, "fps": 25})
            self.assertEqual((w, h, frames), (1920, 1080, 50))
            self.assertIn("interpolation=cubic:eval=frame", vf)
            self.assertIn("cos(PI*in/49)", vf)
            self.assertNotIn("zoompan", vf)
        with self.assertRaises(StudioRefused):
            dress.ken_burns_filter({"move": "spiral"})
        with self.assertRaises(StudioRefused):
            dress.ken_burns_filter({"size": "huge"})

    def test_unknown_verbs_and_options_are_refused_with_what_is_allowed(self):
        with self.assertRaises(StudioRefused) as cm:
            dress.video_dress("", "sparkle", "x.mp4")
        self.assertIn("verb should be one of text, grain", str(cm.exception))
        with self.assertRaises(StudioRefused) as cm:
            dress.video_dress("", "speed", "x.mp4", {"factor": 2, "pitch": 1})
        self.assertIn("speed takes the options factor; not pitch", str(cm.exception))
        for word in ("KenBurns", "noise", " Audio "):      # the forgiving names reach the input check
            with self.assertRaises(StudioRefused) as cm:
                dress.video_dress("", word, "nowhere.mp4")
            self.assertIn("There is no input", str(cm.exception))

    def test_the_vocabulary_lists_every_word_and_sorts_every_option(self):
        tools = vocabulary.studio_vocabulary()["tools"]
        self.assertEqual(tools["video_dress"]["verb"]["words"], list(dress.DRESS_VERBS))
        self.assertEqual(tools["video_dress"]["position"]["words"], list(dress.TEXT_POSITIONS))
        self.assertEqual(tools["video_dress"]["move"]["words"], list(dress.KEN_BURNS_MOVES))
        self.assertEqual(tools["video_dress"]["format"]["default"], "mp3")
        worded = {e[1] for e in vocabulary.OPTIONS if e[0] == "video_dress"}
        for verb, names in dress.DRESS_OPTIONS.items():
            for name in names:
                self.assertTrue(name in worded or name in vocabulary.FREE_ARGS,
                                f"video_dress's {verb} option {name} is neither a listed word nor a free value")
        self.assertIn("video_dress", vocabulary.studio_vocabulary("dressing")["tools"])
        self.assertIn("video_dress", vocabulary.studio_vocabulary("9:16")["tools"])

    def test_words_are_kept_as_written(self):
        self.assertEqual(dress.clean_words("  Don't\tstop:  50%,\r\n\"yes\"\u200d "), "Don't stop: 50%,\n\"yes\"")
        self.assertEqual(dress.clean_words("\n\n"), "")


@unittest.skipUnless(FFMPEG and shutil.which("ffprobe"), "ffmpeg isn't on this machine")
class DressTests(TempHome):
    def setUp(self):
        super().setUp()
        self.src = self.home / "clips"
        self.src.mkdir()
        self.clip = self.src / "clip.mp4"
        self.mute = self.src / "mute.mp4"
        self.still = self.src / "grid.png"
        _make(["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=3", "-f", "lavfi", "-i",
               "sine=frequency=440:duration=3", "-shortest", "-pix_fmt", "yuv420p", str(self.clip)])
        _make(["-f", "lavfi", "-i", "smptebars=size=320x240:rate=25:duration=2", "-pix_fmt", "yuv420p", str(self.mute)])
        from PIL import Image, ImageDraw
        im = Image.new("RGB", (800, 500), (30, 40, 70))
        draw = ImageDraw.Draw(im)
        for x in range(0, 800, 50):
            draw.line([(x, 0), (x, 500)], fill=(200, 200, 220), width=2)
        im.save(self.still)

    def _frame(self, video, t: float):
        import numpy as np
        from PIL import Image
        png = self.home / f"frame_{t}.png"
        png.unlink(missing_ok=True)
        _make(["-ss", str(t), "-i", str(video), "-frames:v", "1", str(png)])
        with Image.open(png) as im:
            return np.asarray(im.convert("RGB")).astype(int)

    def test_every_verb_makes_a_new_file_in_the_work_folder(self):
        work = self.settings.work_root / "tester"
        for verb, src, options, kind in (
                ("text", self.clip, {"text": "hello there"}, "video"),
                ("grain", self.clip, {"intensity": 0.2, "mode": "color"}, "video"),
                ("vignette", self.clip, {}, "video"),
                ("speed", self.clip, {"factor": 2}, "video"),
                ("resize", self.clip, {"aspect": "1:1"}, "video"),
                ("crop", self.clip, {"width": 320, "height": 200, "x": 0, "y": 0}, "video"),
                ("extract_audio", self.clip, {"format": "wav"}, "audio"),
                ("ken_burns", self.still, {"seconds": 1, "size": "320x180", "move": "up"}, "video")):
            r = dress.video_dress("Tester", verb, str(src), options)
            self.assertEqual(Path(r["path"]).parent, work, verb)
            self.assertEqual(r["kind"], kind, verb)
            self.assertIn("next_step", r)
            self.assertIn("took_seconds", r)
            self.assertIn("megabytes", r)
            self.assertNotIn("job_id", r)
        self.assertFalse([p for p in work.iterdir() if p.name.startswith(".dress_")], "scratch files were left")
        square = dress.video_dress("Tester", "resize", str(self.clip), {"aspect": "1:1"})
        self.assertEqual((square["width"], square["height"]), (360, 360))
        self.assertIn("nothing is stretched", square["fitted"])
        audio = dress.video_dress("Tester", "extract_audio", str(self.clip), {"format": " AAC "})
        self.assertTrue(audio["path"].endswith(".m4a"))
        drift = dress.video_dress("Tester", "kenburns", str(self.still), {"seconds": 2, "size": "320x180", "fps": 25})
        self.assertEqual(drift["frames"], 50)

    def test_names_step_on_and_a_chosen_name_is_never_overwritten(self):
        a = dress.video_dress("", "crop", str(self.clip), {"width": 200, "height": 200})
        b = dress.video_dress("", "crop", str(self.clip), {"width": 200, "height": 200})
        self.assertNotEqual(a["path"], b["path"])
        if Path(a["path"]).stem in Path(b["path"]).stem:
            self.assertTrue(Path(b["path"]).stem.endswith("_2"))
        dress.video_dress("", "vignette", str(self.clip), {}, out_name="dark corners")
        with self.assertRaises(StudioRefused) as cm:
            dress.video_dress("", "vignette", str(self.clip), {}, out_name="dark corners")
        self.assertIn("never overwrites", str(cm.exception))

    def test_refusals_are_plain(self):
        for verb, src, options, says in (
                ("ken_burns", self.clip, {}, "one still picture"),
                ("grain", self.still, {}, "use verb ken_burns"),
                ("grain", self.clip, {"mode": "sparkly"}, "mode should be one of film, digital, color"),
                ("grain", self.clip, {"intensity": 3}, "between 0 and 1"),
                ("speed", self.clip, {}, "needs options {factor"),
                ("speed", self.clip, {"factor": 10}, "between 0.25 and 4"),
                ("crop", self.clip, {"width": 2000, "height": 100}, "bigger than"),
                ("crop", self.clip, {"width": 300, "height": 300, "x": 500}, "runs past the edge"),
                ("crop", self.clip, {"width": 300}, "needs width and height"),
                ("extract_audio", self.mute, {}, "no sound"),
                ("extract_audio", self.clip, {"format": "opus"}, "format should be one of"),
                ("text", self.clip, {}, "needs the words"),
                ("text", self.clip, {"text": "hi", "position": "sideways"}, "position should be one of"),
                ("text", self.clip, {"text": "hi", "start": 9}, "past the end"),
                ("text", self.clip, {"text": "hi", "start": 2, "end": 1}, "after their start"),
                ("text", self.clip, {"text": "hi", "color": "rgb(1,2,3)"}, "color should be"),
                ("text", self.clip, {"text": "hi", "size": 400, "position": "top"}, "more than the frame holds")):
            with self.assertRaises(StudioRefused, msg=(verb, options)) as cm:
                dress.video_dress("", verb, str(src), options)
            self.assertIn(says, str(cm.exception), (verb, options))
        outside = Path(self.home.parent) / "not-a-read-root.mp4"
        with self.assertRaises(StudioRefused):
            dress.video_dress("", "grain", str(outside))

    def test_awkward_words_and_an_awkward_font_path_are_drawn_as_written(self):
        if not dress.system_fonts():
            self.skipTest("no font file found on this machine")
        if not dress.has_filter("drawtext"):
            self.skipTest("this ffmpeg has no drawtext")
        words = "It's 5:30, 100% \"done\" {%{pts}} \\o/ 😀 Привет こんにちは"
        r = dress.video_dress("", "text", str(self.clip), {"text": words, "position": "center", "start": 0.5,
                                                           "end": "0:02.5", "size": 22})
        self.assertEqual(" ".join(r["lines"]), words)
        self.assertEqual(r["shown_from"], 0.5)
        self.assertEqual(r["shown_to"], 2.5)
        before, during = self._frame(self.clip, 1.5), self._frame(r["path"], 1.5)
        middle = slice(150, 210)
        self.assertGreater(abs(during[middle] - before[middle]).mean(), 3, "no words were drawn in the middle")
        self.assertLess(abs(self._frame(r["path"], 0.04) - self._frame(self.clip, 0.04)).mean(), 2,
                        "the words were there before their start")
        # a font in a folder whose name has an apostrophe, a comma, brackets, a semicolon and a percent sign
        odd = self.home / "it's, [odd]; 100%"
        odd.mkdir()
        font = odd / ("face" + dress.system_fonts()[0].suffix)
        shutil.copy(dress.system_fonts()[0], font)
        r = dress.video_dress("", "text", str(self.clip), {"text": "Hi: it's me, 50%", "font": str(font)})
        self.assertIn("your font", r["font_chosen"])
        # a character no font has is left out, and the reply says so
        r = dress.video_dress("", "text", str(self.clip), {"text": "odd \U000F0001 one"})
        self.assertEqual(r["left_out"], ["\U000F0001"])
        self.assertIn("left out", r["note"])

    def test_long_words_wrap_inside_the_frame(self):
        if not dress.system_fonts():
            self.skipTest("no font file found on this machine")
        words = "a line of words far too long to sit on one line of a small frame without running off it"
        faces, _ = dress.pick_faces(words, 30, None)
        plan = dress.text_plan(words, 640, 360, {"size": 30}, None)
        self.assertGreater(len(plan["lines"]), 1)
        for line in plan["lines"]:
            self.assertLessEqual(dress._line_width(line, faces), 640 * (1 - 2 * dress.MARGIN_X) + 0.5)
        for run in plan["runs"]:
            self.assertGreaterEqual(run["x"], 0)
        word = "x" * 80
        plan = dress.text_plan(word, 640, 360, {"size": 30}, None)
        self.assertEqual("".join(plan["lines"]), word)          # one long word is broken, not clipped

    def test_speed_keeps_picture_and_sound_together(self):
        for factor in (0.5, 2, 3):
            r = dress.video_dress("", "speed", str(self.clip), {"factor": factor})
            lengths = _stream_seconds(r["path"])
            self.assertAlmostEqual(lengths["video"], 3 / factor, delta=0.1, msg=factor)
            self.assertAlmostEqual(lengths["audio"], lengths["video"], delta=0.1, msg=factor)
        silent = dress.video_dress("", "speed", str(self.mute), {"factor": 0.5})
        self.assertAlmostEqual(silent["seconds"], 4.0, delta=0.15)
        self.assertNotIn("audio_codec", silent)

    def test_a_long_dressing_becomes_a_job(self):
        spawned = []
        old = dress.INLINE_WORK_S
        dress.INLINE_WORK_S = 0.0
        try:
            r = dress.video_dress("Tester", "grain", str(self.clip), {"intensity": 0.1},
                                  _spawn=lambda job_id, log: spawned.append(job_id) or 0)
        finally:
            dress.INLINE_WORK_S = old
        self.assertEqual(spawned, [r["job_id"]])
        self.assertIn("film_render_status", r["next_step"])
        self.assertFalse(Path(r["out"]).exists())
        done = jobs.run(r["job_id"])
        self.assertEqual(done["status"], "done", done.get("log_tail"))
        self.assertTrue(Path(done["out"]).is_file())
        self.assertGreater(done["megabytes"], 0)
        self.assertFalse(list(self.settings.work_root.glob("*/.dress_*")), "the job left its scratch folder")


if __name__ == "__main__":
    unittest.main()
