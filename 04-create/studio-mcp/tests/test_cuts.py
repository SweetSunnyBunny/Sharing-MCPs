"""video_cut and media_info on synthetic clips made by ffmpeg inside the test (test patterns and
tones); no real video or song is used."""

from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path

from studio_test_base import TempHome

from studio import cuts
from studio.common import StudioRefused

FFMPEG = shutil.which("ffmpeg")


def _make(cmd: list[str]) -> None:
    subprocess.run([FFMPEG, "-y", "-v", "error", *cmd], check=True, capture_output=True)


@unittest.skipUnless(FFMPEG and shutil.which("ffprobe"), "ffmpeg isn't on this machine")
class CutTests(TempHome):
    def setUp(self):
        super().setUp()
        self.src = self.home / "clips"
        self.src.mkdir()
        self.a = self.src / "a.mp4"
        self.b = self.src / "b.mp4"
        self.mute = self.src / "mute.mp4"
        self.song = self.src / "tone.mp3"
        _make(["-f", "lavfi", "-i", "testsrc=size=320x240:rate=25:duration=2", "-f", "lavfi", "-i",
               "sine=frequency=440:duration=2", "-shortest", "-pix_fmt", "yuv420p", str(self.a)])
        _make(["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=2", "-f", "lavfi", "-i",
               "sine=frequency=660:duration=2", "-shortest", "-pix_fmt", "yuv420p", str(self.b)])
        _make(["-f", "lavfi", "-i", "smptebars=size=320x240:rate=25:duration=2", "-pix_fmt", "yuv420p",
               str(self.mute)])
        _make(["-f", "lavfi", "-i", "sine=frequency=330:duration=5", str(self.song)])

    def _info(self, path):
        return cuts.media_info(str(path))

    def test_trim_merge_swap_and_fade_each_make_a_new_file(self):
        t = cuts.video_cut("Tester", "trim", [str(self.a)], {"start": 0.5, "end": 1.5}, "trimmed")
        self.assertAlmostEqual(t["seconds"], 1.0, delta=0.15)
        self.assertTrue(Path(t["path"]).parent == self.settings.work_root / "tester")
        self.assertIn("megabytes", t)
        self.assertIn("took_seconds", t)
        m = cuts.video_cut("Tester", "merge", [str(self.a), str(self.b), str(self.mute)])
        self.assertAlmostEqual(m["seconds"], 6.0, delta=0.3)
        self.assertEqual((m["width"], m["height"]), (320, 240))      # fitted to the first clip
        self.assertIn("audio_codec", m)                              # the silent clip got silence
        x = cuts.video_cut("Tester", "merge", [str(self.a), str(self.b)],
                           {"transition": " Dissolve ", "transition_duration": 0.5})
        self.assertAlmostEqual(x["seconds"], 3.5, delta=0.3)
        s = cuts.video_cut("Tester", "swap_audio", [str(self.mute), str(self.song)], {"fade_out": 0.5})
        self.assertAlmostEqual(s["seconds"], 2.0, delta=0.2)
        self.assertEqual(s["audio_codec"], "aac")
        f = cuts.video_cut("Tester", "fade", [str(self.a)], {"fade_in": 0.3, "fade_out": 0.3})
        self.assertEqual(f["kind"], "video")

    def test_frames_to_a_video(self):
        frames = self.home / "frames"
        frames.mkdir()
        from PIL import Image
        for i in range(10):
            Image.new("RGB", (101, 80), (i * 20, 40, 90)).save(frames / f"frame_{i:04d}.png")
        out = cuts.video_cut("", "from_frames", [str(frames)], {"fps": 10})
        self.assertAlmostEqual(out["seconds"], 1.0, delta=0.15)

    def test_it_never_overwrites_and_refuses_plainly(self):
        cuts.video_cut("", "trim", [str(self.a)], {"duration": 1}, "same_name")
        with self.assertRaises(StudioRefused) as cm:
            cuts.video_cut("", "trim", [str(self.a)], {"duration": 1}, "same_name")
        self.assertIn("never overwrites", str(cm.exception))
        for verb, inputs, options, says in (
                ("chop", [self.a], {}, "verb should be"),
                ("trim", [self.a], {}, "needs start"),
                ("trim", [self.a, self.b], {"start": 1}, "one video"),
                ("merge", [self.a], {}, "two or more"),
                ("merge", [self.a, self.b], {"transition": "spiral"}, "transition should be"),
                ("swap_audio", [self.song, self.a], {}, "[video, audio]"),
                ("fade", [self.a], {}, "fade_in"),
                ("trim", [self.a], {"start": "soon"}, "number")):
            with self.assertRaises(StudioRefused, msg=verb) as cm:
                cuts.video_cut("", verb, [str(p) for p in inputs], options)
            self.assertIn(says, str(cm.exception))
        outside = Path(self.home.parent) / "not-a-read-root.mp4"
        with self.assertRaises(StudioRefused):
            cuts.video_cut("", "trim", [str(outside)], {"duration": 1})

    def test_a_song_with_cover_art_is_audio_not_video(self):
        cover = self.src / "cover.png"
        from PIL import Image
        Image.new("RGB", (64, 64), (200, 120, 40)).save(cover)
        with_art = self.src / "with_art.mp3"
        _make(["-i", str(self.song), "-i", str(cover), "-map", "0:a", "-map", "1:v", "-c:a", "copy",
               "-c:v", "png", "-disposition:v", "attached_pic", str(with_art)])
        info = cuts.media_info(str(with_art), loudness=True)
        self.assertEqual(info["kind"], "audio")
        self.assertTrue(info["cover_art"])
        self.assertIn("lufs", info)
        self.assertEqual(cuts.media_info(str(self.mute))["note"], "This video has no sound.")
        self.assertEqual(cuts.media_info(str(cover))["kind"], "picture")


if __name__ == "__main__":
    unittest.main()
