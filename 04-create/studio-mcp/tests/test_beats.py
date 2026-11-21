"""Reading a hand-written beat map. Every map here is invented for the test (a song about paper
boats and a lighthouse); no real song, lyric or plan is used."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from studio_test_base import TempHome, tone_wav

from studio import beats
from studio.common import StudioRefused

LINES_FORM = """# Paper Boats

Intro
0:00 - 0:10 Dawn over the harbour, the lighthouse still blinking
- 0:10 - 0:18 A child folds the first boat (close on the hands)
- 0:19 - 0:28 - The boat touches the water
- 00:28 - 00:40 - Wide: a whole fleet of paper boats

Chorus
0:40 -0:52 The lighthouse beam sweeps over the boats
0:50 - 0:55 Overlapping on purpose: rain begins
1:10 The last boat, alone
this line has no time at all, so it is quoted back
"""

TABLE_FORM = """Copy this file into the song's folder and fill in the rows.

| Start | End | Scene | Notes |
|---|---|---|---|
| 0:00 | 0:12 | Harbour at dawn | slow |
| | | CHORUS | |
| 0.12 | 0:20 | Boats on the water | |
| 0:20 | | Lighthouse keeper waves | |
| 0:30 | 0:36 | | |
| | | | |
| 0:36 | soon | The storm | |
| | 0:50 | an end with no start | |
| 44 | 0:58 | Sunrise again | read as seconds |
"""

LYRICS = """[Verse]
Fold the paper, fold it twice
Set it sailing, make it nice
[Chorus]
Paper boats on silver water
"""


class ParseTests(unittest.TestCase):
    def test_every_line_form_is_read_and_nothing_is_dropped(self):
        read = beats.read_beats(LINES_FORM, total=80.0)
        got = [(b["start"], b["end"], b["words"]) for b in read["beats"]]
        self.assertEqual(got[0], ("0:00", "0:10", "Dawn over the harbour, the lighthouse still blinking"))
        self.assertEqual(got[1], ("0:10", "0:18", "A child folds the first boat (close on the hands)"))
        self.assertEqual(got[2], ("0:19", "0:28", "The boat touches the water"))
        self.assertEqual(got[3], ("0:28", "0:40", "Wide: a whole fleet of paper boats"))
        self.assertEqual(got[4][:2], ("0:40", "0:52"))
        self.assertEqual(read["beats"][4]["heading"], "Chorus")
        self.assertEqual(read["beats"][0]["heading"], "Intro")
        last = read["beats"][-1]
        self.assertEqual((last["start"], last["end"]), ("1:10", "1:20"))
        self.assertEqual(last["end_assumed"], "runs to the end of the song")
        self.assertEqual(read["title"], "Paper Boats")
        self.assertEqual(len(read["unread"]), 1)
        self.assertIn("no time range", read["unread"][0]["why"])
        self.assertEqual(read["overlaps"][0]["beats"], [5, 6])
        self.assertEqual([g["from"] for g in read["gaps"]], ["0:55"])      # 0:18 -> 0:19 is "next", not a gap

    def test_the_table_form_with_autocorrect_headings_and_unread_rows(self):
        read = beats.read_beats(TABLE_FORM, total=60.0)
        b = {x["n"]: x for x in read["beats"]}
        self.assertEqual(b[1]["words"], "Harbour at dawn")
        self.assertEqual(b[1]["notes"], {"notes": "slow"})
        self.assertEqual(b[2]["start"], "0:12")
        self.assertEqual(b[2]["read_as"], ["read 0.12 as 0:12"])
        self.assertEqual(b[2]["heading"], "CHORUS")
        self.assertEqual(b[3]["end"], "0:30")
        self.assertEqual(b[3]["end_assumed"], "from the next row's start")
        self.assertTrue(b[4]["not_written"])
        self.assertEqual(b[5]["start"], "0:44")
        self.assertEqual(b[5]["read_as"], ["read 44 as 44 seconds"])
        whys = [u["why"] for u in read["unread"]]
        self.assertTrue(any("isn't a time" in w for w in whys))
        self.assertTrue(any("End but no Start" in w for w in whys))
        self.assertEqual(read["not_written"], [4])
        self.assertEqual(read["template_text"], 1)

    def test_a_table_without_its_bars_or_rule_row_is_still_read(self):
        text = "Start | End | Scene\n0:00 | 0:05 | Fog\n0:05 | 0:09 | Beam\n"
        read = beats.read_beats(text)
        self.assertEqual([x["words"] for x in read["beats"]], ["Fog", "Beam"])

    def test_cell_times_forgive_spaces_dashes_and_odd_spaces(self):
        self.assertEqual(beats.cell_time(" 0:44 -"), (44.0, ""))
        self.assertEqual(beats.cell_time("1:05.5"), (65.5, ""))
        self.assertEqual(beats.cell_time("0 :44".replace(" ", "")), (44.0, ""))
        self.assertEqual(beats.cell_time("0.44")[0], 44.0)
        self.assertIsNone(beats.cell_time("0:75"))
        self.assertIsNone(beats.cell_time("later"))

    def test_lyrics_are_never_a_beat_map(self):
        self.assertFalse(beats.looks_like_beat_map(LYRICS))
        self.assertTrue(beats.looks_like_beat_map(LINES_FORM))
        self.assertTrue(beats.looks_like_beat_map(TABLE_FORM))

    def test_key_frames_and_sections_land_in_their_beats(self):
        frames = [{"seconds": 5.0, "path": "key_frames/01_0-05_harbour.png"},
                  {"seconds": 45.0, "path": "key_frames/02_0-45_beam.png"},
                  {"seconds": 99.0, "path": "key_frames/03_1-39_late.png"}]
        lines = [{"section": "Verse", "text": "x", "start": 2.0, "end": 9.0},
                 {"section": "Chorus", "text": "y", "start": 41.0, "end": 50.0}]
        read = beats.read_beats(LINES_FORM, total=80.0, frames=frames, lines=lines)
        b = read["beats"]
        self.assertEqual(b[0]["key_frames"], ["01_0-05_harbour.png"])
        self.assertEqual(b[0]["in_song"], ["Verse"])
        self.assertEqual(b[4]["key_frames"], ["02_0-45_beam.png"])
        self.assertEqual(b[4]["in_song"], ["Chorus"])
        self.assertEqual(read["key_frames_outside"], ["03_1-39_late.png"])
        self.assertIn(2, read["without_key_frame"])


class FolderTests(TempHome):
    def _song_folder(self) -> Path:
        folder = self.settings.song_folders_dirs[0] / "Paper_Boats"
        tone_wav(folder / "Paper Boats.wav", seconds=6.0)
        (folder / "Paper Boats.md").write_text(LYRICS, encoding="utf-8")
        (folder / "story_beats.md").write_text("0:00 - 0:05 not this one\n0:05 - 0:09 nor this\n"
                                               "0:09 - 0:12 still no\n", encoding="utf-8")
        (folder / "beat_map.md").write_text(LINES_FORM, encoding="utf-8")
        kf = folder / "key_frames"
        kf.mkdir()
        from PIL import Image
        Image.new("RGB", (8, 8)).save(kf / "01_0-02_harbour.png")
        return folder

    def _snapshot(self, folder: Path) -> dict:
        return {str(p): (p.stat().st_size, p.stat().st_mtime_ns) for p in folder.rglob("*")}

    def test_it_finds_the_beat_map_by_name_and_never_writes(self):
        folder = self._song_folder()
        before = self._snapshot(folder)
        read = beats.read_beat_map("Paper Boats")
        self.assertEqual(Path(read["beat_map"]).name, "beat_map.md")
        self.assertEqual(read["count"], 7)
        self.assertIn("7 beats in beat_map.md", read["says"])
        self.assertEqual(read["beats"][0]["key_frames"], ["01_0-02_harbour.png"])
        self.assertFalse(read["timed_song"])
        self.assertIn("in_song_note", read)
        self.assertEqual(self._snapshot(folder), before)

    def test_without_a_named_map_it_reads_the_note_made_of_times_never_lyrics_or_story(self):
        folder = self._song_folder()
        (folder / "beat_map.md").unlink()
        (folder / "shots for the harbour.md").write_text(LINES_FORM, encoding="utf-8")
        read = beats.read_beat_map("Paper Boats")
        self.assertEqual(Path(read["beat_map"]).name, "shots for the harbour.md")

    def test_a_timed_song_adds_its_sections(self):
        folder = self._song_folder()
        from studio import songs
        cache = songs.cache_dir(folder / "Paper Boats.wav", "Paper Boats")
        cache.mkdir(parents=True, exist_ok=True)
        (cache / "song.lines.json").write_text(json.dumps(
            [{"section": "Verse", "text": "Fold the paper", "cover": 1.0, "start": 1.0, "end": 4.0}]),
            encoding="utf-8")
        read = beats.read_beat_map("Paper Boats")
        self.assertTrue(read["timed_song"])
        self.assertEqual(read["beats"][0]["in_song"], ["Verse"])

    def test_no_map_and_overlaps_are_refused_plainly(self):
        folder = self._song_folder()
        with self.assertRaises(StudioRefused) as cm:
            beats.beat_spans("Paper Boats", 80.0)
        self.assertIn("overlap", str(cm.exception))
        (folder / "beat_map.md").unlink()
        with self.assertRaises(StudioRefused) as cm:
            beats.read_beat_map("Paper Boats")
        self.assertIn("no beat map", str(cm.exception))
        with self.assertRaises(StudioRefused):
            beats.read_beat_map("A Song That Is Not Here")

    def test_spans_for_a_clean_map(self):
        folder = self._song_folder()
        (folder / "beat_map.md").write_text("0:00 - 0:02 Fog\n0:02 - 0:04 Beam\n0:04 - 0:06 Boats\n",
                                            encoding="utf-8")
        spans = beats.beat_spans("Paper Boats", 6.0)
        self.assertEqual([(s["start"], s["end"]) for s in spans], [(0.0, 2.0), (2.0, 4.0), (4.0, 6.0)])
        self.assertEqual(spans[1]["name"], "2. Beam")


if __name__ == "__main__":
    unittest.main()
