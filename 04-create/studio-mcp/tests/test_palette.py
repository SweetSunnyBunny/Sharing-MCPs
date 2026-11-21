"""Colour: palettes, readable lyric colours, cover art, and one LUT for stills and video.

All pictures are drawn here in code; the audio is a synthetic tone. ffmpeg is used for the
song-with-cover-art and the video grade.
"""

import subprocess
import unittest
from pathlib import Path

from PIL import Image

from studio_test_base import TempHome, tone_wav
from studio import config, palette as pal
from studio.common import StudioRefused


def stripes(path: Path, colours, size=(240, 120)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", size)
    w = size[0] // len(colours)
    for i, c in enumerate(colours):
        im.paste(c, (i * w, 0, (i + 1) * w, size[1]))
    im.save(path)
    return path


class PaletteTest(TempHome):
    def test_palette_of_finds_the_colours(self):
        p = stripes(self.home / "sea.png", [(20, 60, 120), (240, 230, 200), (200, 80, 40)])
        with Image.open(p) as im:
            rows = pal.palette_of(im, 3)
        hexes = {r["hex"] for r in rows}
        self.assertIn("#143C78", hexes)
        self.assertAlmostEqual(sum(r["share"] for r in rows), 1.0, places=2)

    def test_readable_colours_or_the_default(self):
        good = pal.lyric_colors([{"rgb": [30, 90, 140], "share": 0.5}, {"rgb": [245, 240, 230], "share": 0.3},
                                 {"rgb": [10, 12, 20], "share": 0.2}])
        self.assertFalse(good["fell_back"])
        self.assertGreaterEqual(good["contrast"]["text_on_pill"], pal.MIN_CONTRAST)
        grey = pal.lyric_colors([{"rgb": [128, 128, 128], "share": 1.0}])
        self.assertTrue(grey["fell_back"])
        self.assertIn("hard to read", grey["why"])
        self.assertEqual(grey["pill"], pal.default_colors()["pill"])
        self.assertTrue(pal.lyric_colors([])["fell_back"])

    def test_contrast_numbers(self):
        self.assertEqual(pal.contrast((255, 255, 255), (0, 0, 0)), 21.0)
        self.assertEqual(pal.contrast((10, 10, 10), (10, 10, 10)), 1.0)

    def test_style_overrides_refuse_odd_values(self):
        with self.assertRaises(StudioRefused):
            pal.style_overrides({"pill": "red; } body { display:none", "text": "#FFFFFF", "glow": "#FFFFFF",
                                 "bg_from": "#000000", "bg_to": "#000000"})

    def test_picture_palette_writes_a_swatch_and_never_overwrites(self):
        p = stripes(self.settings.work_dir("Tester") / "sea.png", [(20, 60, 120), (240, 230, 200)])
        a = pal.picture_palette("Tester", str(p), 2)
        b = pal.picture_palette("Tester", str(p), 2)
        self.assertNotEqual(a["swatch"], b["swatch"])
        self.assertTrue(Path(a["swatch"]).is_file())
        with self.assertRaises(StudioRefused):
            pal.picture_palette("Tester", str(p), 40)

    def test_cover_art_inside_the_song_and_beside_it(self):
        music = self.settings.music_dirs[0]
        cover = stripes(self.home / "art.png", [(30, 90, 140), (245, 240, 230), (10, 12, 20)])
        wav = tone_wav(self.home / "t.wav", seconds=1)
        mp3 = music / "Paper Boats.mp3"
        music.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(wav), "-i", str(cover), "-map", "0:a", "-map", "1:v",
                        "-c:a", "libmp3lame", "-c:v", "png", "-disposition:v", "attached_pic", "-id3v2_version", "3",
                        str(mp3)], check=True, capture_output=True)
        read = pal.cover_colors(mp3)
        self.assertEqual(read["read_from"], "cover art")
        plain = tone_wav(music / "Lantern Light.wav", seconds=1)
        with self.assertRaisesRegex(StudioRefused, "no cover art"):
            pal.cover_colors(plain)
        stripes(music / "cover.png", [(30, 90, 140), (245, 240, 230)])
        self.assertIn("beside the song", pal.cover_colors(plain)["read_from"])


class GradeTest(TempHome):
    def test_built_in_cube_is_written_once_as_a_real_file(self):
        path = pal.look_cube("Warm")
        size, rows = pal.read_cube(path)
        self.assertEqual(size, pal.LOOK_CUBE_SIZE)
        self.assertEqual(len(rows), size ** 3)
        self.assertTrue(str(path).startswith(str(self.home)))
        with self.assertRaises(StudioRefused):
            pal.look_cube("sepia")

    def test_cube_refusals(self):
        one_d = self.home / "a.cube"
        one_d.write_text("LUT_1D_SIZE 2\n0 0 0\n1 1 1\n", encoding="utf-8")
        with self.assertRaisesRegex(StudioRefused, "1D"):
            pal.read_cube(one_d)
        short = self.home / "b.cube"
        short.write_text("LUT_3D_SIZE 2\n0 0 0\n", encoding="utf-8")
        with self.assertRaisesRegex(StudioRefused, "rows"):
            pal.read_cube(short)

    def test_half_strength_is_halfway(self):
        size, rows = 2, [(0.5, 0.5, 0.5)] * 8
        text = pal.blended_cube(size, rows, 0.5, "half")
        first = text.splitlines()[4]
        self.assertEqual(first, "0.250000 0.250000 0.250000")

    def test_still_and_video_get_the_same_colour(self):
        work = self.settings.work_dir("Tester")
        still = stripes(work / "frame.png", [(200, 120, 60), (40, 90, 160)], size=(320, 180))
        video = work / "frame.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-loop", "1", "-i", str(still), "-t", "1", "-r", "10",
                        "-pix_fmt", "yuv444p", "-c:v", "libx264", "-crf", "0", str(video)], check=True,
                       capture_output=True)
        a = pal.picture_grade("Tester", str(still), look="dusk")
        b = pal.picture_grade("Tester", str(video), look="dusk")
        self.assertEqual(a["kind"], "picture")
        self.assertEqual(b["kind"], "video")
        frame = work / "graded_frame.png"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", b["path"], "-frames:v", "1", str(frame)], check=True,
                       capture_output=True)
        from PIL import ImageStat
        with Image.open(a["path"]) as x, Image.open(frame) as y:
            ax = ImageStat.Stat(x.convert("RGB")).mean
            ay = ImageStat.Stat(y.convert("RGB")).mean
        self.assertTrue(all(abs(p - q) < 4 for p, q in zip(ax, ay)), (ax, ay))
        with self.assertRaisesRegex(StudioRefused, "never overwrites"):
            pal.picture_grade("Tester", str(still), look="dusk")

    def test_grade_needs_one_of_lut_or_look(self):
        p = stripes(self.settings.work_dir("Tester") / "x.png", [(1, 2, 3)])
        with self.assertRaisesRegex(StudioRefused, "neither"):
            pal.picture_grade("Tester", str(p))
        with self.assertRaisesRegex(StudioRefused, "both"):
            pal.picture_grade("Tester", str(p), lut="x.cube", look="warm")
        with self.assertRaisesRegex(StudioRefused, "strength"):
            pal.picture_grade("Tester", str(p), look="warm", strength=2)

    def test_secrets_never_reach_the_tools(self):
        import os
        os.environ["SOME_API_KEY"] = "not-a-real-key"
        try:
            env = pal.clean_env()
            self.assertNotIn("SOME_API_KEY", env)
            self.assertEqual(env["PYTHONUTF8"], "1")
        finally:
            os.environ.pop("SOME_API_KEY", None)


if __name__ == "__main__":
    unittest.main()
