"""Music videos from shots: the shot map and the assembler.

Invented song ("Paper Boats"), synthetic tone, clips made by ffmpeg's test patterns, stills drawn in code.
HyperFrames' check is replaced by a stand-in here; the real one runs in test_hyperframes' opt-in test.
"""

import json
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from studio import assemble, hyperframes as hf
from studio.common import StudioRefused
from test_hyperframes import LINES, StudioCase, make_video

OK = {"ok": True, "errors": 0, "warnings": 4, "findings": []}

BEAT_MAP = """# Paper Boats: beat map

0:00 - 0:04 the harbour at dawn, a lighthouse blinking
0:04 - 0:09 a paper boat set on the water
0:09 - 0:16 the boat drifts past the lighthouse
"""


class ShotPlanTest(StudioCase):
    def setUp(self):
        super().setUp()
        self.audio, self.cache = self.make_timed_song()
        work = self.settings.work_dir("Tester")
        self.clip = make_video(work / "boat.mp4", seconds=3)
        self.still = work / "harbour.png"
        Image.new("RGB", (320, 180), (20, 60, 120)).save(self.still)

    def test_plan_fills_ends_and_notes_short_clips(self):
        given, notes = assemble.plan_shots([{"start": 0, "clip": str(self.still)},
                                            {"start": 4, "end": 9, "clip": str(self.clip)},
                                            {"start": 12, "clip": ""}], 16.0)
        self.assertEqual(given[0]["end"], 4.0)             # a still runs to the next shot
        self.assertEqual(given[1]["end"], 7.0)             # a 3 s clip asked for 5 s ends early
        self.assertTrue(any("ends early" in n for n in notes))
        self.assertTrue(any("no clip yet" in n for n in notes))

    def test_refusals(self):
        with self.assertRaisesRegex(StudioRefused, "overlaps"):
            assemble.plan_shots([{"start": 0, "end": 5, "clip": str(self.still)},
                                 {"start": 4, "clip": str(self.still)}], 16.0)
        with self.assertRaisesRegex(StudioRefused, "past the end"):
            assemble.plan_shots([{"start": 20, "clip": str(self.still)}], 16.0)
        with self.assertRaises(StudioRefused):
            assemble.plan_shots([{"start": 0, "clip": str(self.home.parent / "elsewhere.mp4")}], 16.0)
        with self.assertRaisesRegex(StudioRefused, "Not one shot"):
            assemble.plan_shots([{"start": 0, "clip": ""}], 16.0)

    def test_project_names(self):
        self.assertEqual(assemble.mv_project_name("Paper Boats"), "hf-mv-paper-boats")
        self.assertEqual(assemble.mv_project_name("Paper Boats", "v2", "vertical"), "hf-mv-paper-boats-vertical-v2")


class AssembleTest(ShotPlanTest):
    def assemble(self, **kw):
        args = dict(shots=[{"start": 0, "clip": str(self.still)}, {"start": 4, "clip": str(self.clip)}])
        args.update(kw)
        return assemble.music_video_assemble("Tester", "Paper Boats", kw.pop("title", "Paper Boats"),
                                             _check=lambda p: dict(OK), **args)

    def test_builds_one_project_with_shots_words_and_song(self):
        res = self.assemble(backdrop="bars")
        folder = Path(res["folder"])
        self.assertEqual(res["project"], "hf-mv-paper-boats")
        page = (folder / "index.html").read_text(encoding="utf-8")
        self.assertIn('<video id="shot-2" class="clip shot" src="assets/shot_02.mp4"', page)
        self.assertIn("muted playsinline", page)
        self.assertIn('<img id="shot-1-img" class="still"', page)
        self.assertIn("Paper boats are sailing home", page)
        self.assertIn('id="bd-bars"', page)
        self.assertTrue((folder / "assets" / "song.wav").is_file())
        record = json.loads((folder / "shots.json").read_text(encoding="utf-8"))
        self.assertEqual(record["gaps"][0]["from"], 7.0)
        self.assertIn("film_render_start(project='hf-mv-paper-boats'", res["next_step"])

    def test_never_overwrites_a_project(self):
        self.assemble()
        with self.assertRaisesRegex(StudioRefused, "never overwrites"):
            self.assemble()
        self.assertEqual(self.assemble(version="v2")["project"], "hf-mv-paper-boats-v2")

    def test_a_failed_check_takes_the_project_down(self):
        with self.assertRaisesRegex(StudioRefused, "taken down"):
            assemble.music_video_assemble("Tester", "Paper Boats", "Paper Boats",
                                          [{"start": 0, "clip": str(self.still)}],
                                          _check=lambda p: {"ok": False, "errors": 1, "findings": ["error: x"]})
        self.assertFalse((self.settings.projects_dir / "hf-mv-paper-boats").exists())

    def test_untimed_song_with_words_is_refused_before_copying(self):
        (self.cache / "song.lines.json").unlink()
        with self.assertRaisesRegex(StudioRefused, "lyrics=false"):
            self.assemble()
        self.assertFalse((self.settings.projects_dir / "hf-mv-paper-boats").exists())
        res = self.assemble(lyrics=False)
        page = (Path(res["folder"]) / "index.html").read_text(encoding="utf-8")
        self.assertNotIn('id="titlecard"', page)

    def test_vertical_shape(self):
        res = self.assemble(shape="vertical", look="kinetic")
        self.assertEqual(res["size"], [1080, 1920])
        self.assertIn("hf-mv-paper-boats-vertical", res["project"])
        self.assertIn("paper_boats_vertical", res["next_step"])


class ShotMapTest(StudioCase):
    def test_map_by_sections(self):
        audio, cache = self.make_timed_song()
        lines = [dict(l) for l in LINES]
        lines[3]["cover"] = 0.2                       # a line the checker doubts
        (cache / "song.lines.json").write_text(json.dumps(lines), encoding="utf-8")
        res = assemble.shot_map("Tester", "Paper Boats")
        self.assertEqual(res["sections"], 2)
        md = Path(res["shot_map"]).read_text(encoding="utf-8")
        self.assertIn("## VERSE · 0:00.0", md)
        self.assertIn("## CHORUS · 0:08.0", md)
        self.assertIn("[CHECK]", md)
        self.assertEqual(res["unsheeted"], [])
        again = assemble.shot_map("Tester", "Paper Boats")
        self.assertNotEqual(again["shot_map"], res["shot_map"])     # a second map is shot_map_2.md

    def test_unchecked_song_says_so_rather_than_none(self):
        audio, cache = self.make_timed_song()
        (cache / "song.check.json").write_text(json.dumps({"error": "no vocal stem", "unsheeted": []}),
                                               encoding="utf-8")
        res = assemble.shot_map("Tester", "Paper Boats")
        self.assertIsNone(res["unsheeted"])
        self.assertIn("could not run", res["unsheeted_note"])

    def test_map_by_beat_map(self):
        audio, cache = self.make_timed_song()
        (audio.parent / "beat_map.md").write_text(BEAT_MAP, encoding="utf-8")
        res = assemble.shot_map("Tester", "Paper Boats", shots="beat_map")
        self.assertEqual(res["sections"], 3)
        self.assertTrue(res["outline"][0].startswith("1. the harbour at dawn"))
        with self.assertRaisesRegex(StudioRefused, "beat_map"):
            assemble.shot_map("Tester", "Paper Boats", shots="storyboard")

    def test_overlapping_beats_are_refused(self):
        audio, cache = self.make_timed_song()
        (audio.parent / "beat_map.md").write_text(BEAT_MAP.replace("0:04 - 0:09", "0:03 - 0:09"), encoding="utf-8")
        with self.assertRaisesRegex(StudioRefused, "overlap"):
            assemble.shot_map("Tester", "Paper Boats", shots="beat_map")

    def test_untimed_song_is_refused(self):
        audio, cache = self.make_timed_song()
        (cache / "song.lines.json").unlink()
        with self.assertRaisesRegex(StudioRefused, "song_prepare"):
            assemble.shot_map("Tester", "Paper Boats")


@unittest.skipUnless(__import__("os").environ.get("STUDIO_REAL_TOOLS") == "1",
                     "set STUDIO_REAL_TOOLS=1 to run the real HyperFrames check (Node 22+ needed)")
class RealAssembleTest(StudioCase):
    def test_real_check_passes(self):
        import os
        node = os.environ.get("STUDIO_TEST_NODE_DIR", "")
        if node:
            self.write_config(node_dir=node)
        self.make_timed_song()
        work = self.settings.work_dir("Tester")
        clip = make_video(work / "boat.mp4", seconds=3)
        still = work / "harbour.png"
        Image.new("RGB", (320, 180), (20, 60, 120)).save(still)
        res = assemble.music_video_assemble("Tester", "Paper Boats", "Paper Boats",
                                            [{"start": 0, "clip": str(still)}, {"start": 4, "clip": str(clip)}],
                                            backdrop="pulse", shape="square")
        self.assertEqual(res["check"]["errors"], 0)
        text, data, mime = hf.contact_sheet(res["project"], "2, 5, 10")
        self.assertGreater(len(data), 1000)


if __name__ == "__main__":
    unittest.main()
