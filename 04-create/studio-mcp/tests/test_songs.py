"""Songs: finding them, their folders, their lyrics, the timing job, the two checks and lines placed by ear.

Everything here is invented: a made-up song called "Paper Boats", synthetic tones for audio,
and fake word timings. No model runs and nothing touches the network.
"""

import json
import shutil
import sys
import unittest
from pathlib import Path

from studio_test_base import TempHome, tone_wav
from studio import config, jobs, lyric_lines, songs
from studio.common import StudioRefused

SHEET = """[Verse]
Fold the paper, set it down
Let the river take it round
[Chorus]
Paper boats are sailing home
Over water, all alone
"""

# Fake word timings for SHEET's 22 words, as the worker would write them.
WORDS = [("fold", 1.0, 1.3), ("the", 1.3, 1.4), ("paper", 1.4, 1.9), ("set", 2.0, 2.2), ("it", 2.2, 2.3),
         ("down", 2.3, 2.9), ("let", 3.2, 3.4), ("the", 3.4, 3.5), ("river", 3.5, 3.9), ("take", 3.9, 4.2),
         ("it", 4.2, 4.3), ("round", 4.3, 4.9), ("paper", 6.0, 6.4), ("boats", 6.4, 6.8), ("are", 6.8, 7.0),
         ("sailing", 7.0, 7.6), ("home", 7.6, 8.2), ("over", 8.5, 8.9), ("water", 8.9, 9.4), ("all", 9.4, 9.6),
         ("alone", 9.6, 10.4)]


def voice_wav(path, seconds, voiced, rate=8000):
    """A vocal-only wav: a 220 Hz tone inside the voiced spans and silence elsewhere (no beat clicks)."""
    import math
    import struct
    import wave
    path = Path(path)
    frames = bytearray()
    for i in range(int(seconds * rate)):
        t = i / rate
        x = 0.4 * math.sin(2 * math.pi * 220 * t) if any(a <= t < b for a, b in voiced) else 0.0
        frames += struct.pack("<h", int(x * 32767))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))
    return path


def timing_json(words=WORDS, vocal=""):
    return {"word_timings": [{"word": w, "start": s, "end": e, "score": 0.9} for w, s, e in words],
            "beats": [0.5 * i for i in range(1, 60)], "downbeats": [2.0 * i for i in range(1, 15)],
            "vocal": vocal}


class SongsCase(TempHome):
    def song_folder(self, name="Paper_Boats"):
        d = self.settings.song_folders_dirs[0] / name
        d.mkdir(parents=True, exist_ok=True)
        return d

    def make_song(self, seconds=30.0, where=None, name="Paper Boats.wav", voiced=None):
        where = where or self.song_folder()
        return tone_wav(Path(where) / name, seconds=seconds, voiced=voiced)

    def time_it(self, audio, title="Paper Boats", sheet=SHEET, words=WORDS, vocal=""):
        """Write a timing folder the way the timing job leaves it (without running any model)."""
        cache = songs.cache_dir(audio, title)
        cache.mkdir(parents=True, exist_ok=True)
        (cache / "lyrics.txt").write_text(songs.clean_sheet(sheet), encoding="utf-8")
        (cache / "timing.json").write_text(json.dumps(timing_json(words, vocal)), encoding="utf-8")
        lyric_lines.build(cache / "lyrics.txt", cache / "timing.json", cache / "song")
        return cache


class FindTest(SongsCase):
    def test_song_in_folder_and_music_is_one_row(self):
        audio = self.make_song()
        music = self.settings.music_dirs[0]
        music.mkdir(parents=True, exist_ok=True)
        shutil.copy2(audio, music / "Paper Boats.wav")
        self.make_song(where=music, name="Lantern Light.wav", seconds=5)
        found = songs.song_find("paper boats")
        self.assertEqual(found["found"], 1)
        row = found["songs"][0]
        self.assertEqual(row["where"], "song folder")
        self.assertEqual(row["also_at"][0]["same_file"], True)
        self.assertFalse(row["prepared"])
        self.assertEqual(songs.song_find("")["found"], 2)

    def test_folder_waiting_for_its_song(self):
        d = self.song_folder("Lantern_Light")
        (d / "references").mkdir()
        out = songs.song_find("")
        self.assertEqual(out["songs"], [])
        self.assertEqual(out["folders_waiting"][0]["title"], "Lantern Light")

    def test_two_matches_ask_for_the_path(self):
        music = self.settings.music_dirs[0]
        self.make_song(where=music, name="Paper Boats (morning).wav", seconds=3)
        self.make_song(where=music, name="Paper Boats (evening).wav", seconds=4)
        with self.assertRaises(StudioRefused) as caught:
            songs.resolve_song("paper boats")
        self.assertIn("Pass the path", str(caught.exception))
        audio, title = songs.resolve_song(str(music / "Paper Boats (evening).wav"))
        self.assertEqual(title, "Paper Boats (evening)")

    def test_unknown_song(self):
        with self.assertRaises(StudioRefused):
            songs.resolve_song("nothing like this")

    def test_outside_paths_are_refused(self):
        outside = Path(self.home).parent / "elsewhere-song.wav"
        tone_wav(outside, seconds=1)
        try:
            with self.assertRaises(StudioRefused) as caught:
                songs.resolve_song(str(outside))
            self.assertIn("outside the folders", str(caught.exception))
        finally:
            outside.unlink(missing_ok=True)


class FolderTest(SongsCase):
    def test_what_a_folder_has(self):
        audio = self.make_song()
        d = audio.parent
        (d / "Paper_Boats.md").write_text(SHEET, encoding="utf-8")
        (d / "references").mkdir()
        tone_wav(d / "references" / "not-a-picture.wav", seconds=0.5)
        frames = d / "key_frames"
        frames.mkdir()
        for n in ("01_0-00_dock.png", "02_0-12_river.png", "03_0-12_bridge.png", "loose.png"):
            (frames / n).write_bytes(b"\x89PNG")
        out = songs.song_folder("", "Paper Boats", shots=True)
        self.assertIn("the song", out["has"])
        self.assertIn("lyrics", out["has"])
        self.assertIn("references", out["missing"])
        shots = out["key_frame_shots"]
        self.assertEqual(shots["count"], 2)
        self.assertEqual(shots["list"][0]["end"], 12)
        self.assertEqual(shots["list"][1]["label"], "bridge")
        self.assertIn("both stamped 0:12", shots["skipped"][0]["reason"])
        self.assertIn("the timing: song_prepare(song) will do it now", out["missing"])

    def test_a_picture_straight_in_the_folder_is_a_reference(self):
        audio = self.make_song()
        d = audio.parent
        (d / "Paper_Boats.md").write_text(SHEET, encoding="utf-8")
        sheet = d / "keeper_character_sheet.png"
        for name in (sheet.name, "04_0-30_lamp.png", "paper_boats_cover_1a2b3c4d.png", "dock_depth.png",
                     "shot2.png", "B-roll.png"):
            (d / name).write_bytes(b"\x89PNG")
        tone_wav(d / "shot1.mp4", seconds=0.2)           # a clip beside its shot still
        before = {str(p): p.stat().st_mtime_ns for p in d.rglob("*")}
        out = songs.song_folder("", "Paper Boats")
        self.assertEqual({str(p): p.stat().st_mtime_ns for p in d.rglob("*")}, before)
        self.assertEqual(out["references"]["count"], 1)
        self.assertEqual(out["references"]["in_folder_itself"], [str(sheet)])
        self.assertEqual(out["references"]["shot_pictures"], 2)
        self.assertIn("1 reference (in the folder itself)", out["has"])
        self.assertIn("1 reference (in the folder itself)", out["says"])
        self.assertNotIn("references", out["missing"])
        self.assertEqual(out["lyrics_in_folder"], str(d / "Paper_Boats.md"))
        self.assertEqual([Path(f["path"]).name for f in songs.key_frame_times(d)], ["04_0-30_lamp.png"])
        (d / "cover.png").write_bytes(b"\x89PNG")           # the palette's cover, and still a reference
        (d / "references").mkdir()
        (d / "references" / "harbour.png").write_bytes(b"\x89PNG")
        out = songs.song_folder("", "Paper Boats")
        self.assertEqual(out["references"]["may_be_cover"], [str(d / "cover.png")])
        self.assertIn("3 references (2 in the folder itself, the rest in references)", out["has"])

    def test_subset_never_claims(self):
        self.song_folder("Paper_Boats")
        out = songs.song_folder("", "Boats")
        self.assertFalse(out.get("found", True))

    def test_make_a_new_folder(self):
        out = songs.song_folder("A Maker", "Lantern Light", make=False)
        self.assertFalse(out["found"])
        self.assertFalse((self.settings.song_folders_dirs[0] / "Lantern_Light").exists())
        made = songs.song_folder("A Maker", "Lantern Light", make=True)
        self.assertTrue(made["made"])
        self.assertTrue((self.settings.song_folders_dirs[0] / "Lantern_Light" / "references").is_dir())
        again = songs.song_folder("A Maker", "Lantern Light", make=True)
        self.assertFalse(again["made"])

    def test_make_refuses_outside_home(self):
        outside = Path(self.home).parent / f"{Path(self.home).name}-folders"
        outside.mkdir()
        try:
            self.write_config(song_folders_dirs=[str(outside)])
            with self.assertRaises(StudioRefused):
                songs.song_folder("", "Lantern Light", make=True)
            self.assertEqual(list(outside.iterdir()), [])
        finally:
            shutil.rmtree(outside, ignore_errors=True)


class LyricsTest(SongsCase):
    def test_order_passed_folder_beside_kept(self):
        audio = self.make_song()
        with self.assertRaises(StudioRefused) as caught:
            songs.gather_lyrics(audio, "Paper Boats")
        self.assertIn("never guess or transcribe", str(caught.exception))
        (audio.parent / "Paper Boats lyrics.txt").write_text("beside words here now", encoding="utf-8")
        self.assertEqual(songs.gather_lyrics(audio, "Paper Boats")[0], "beside words here now")
        (audio.parent / "Paper_Boats.md").write_text("folder words here now", encoding="utf-8")
        # Both forms sit in the same folder here; the folder's own sheet comes first.
        self.assertEqual(songs.gather_lyrics(audio, "Paper Boats")[0], "folder words here now")
        self.assertEqual(songs.gather_lyrics(audio, "Paper Boats", lyrics="passed words")[0], "passed words")

    def test_sidecar_forms(self):
        music = self.settings.music_dirs[0]
        audio = self.make_song(where=music, name="Lantern Light.wav", seconds=2)
        for form in ("Lantern Light.txt", "Lantern Light_lyrics.md", "Lantern Light-lyrics.txt"):
            p = music / form
            p.write_text("the words of it", encoding="utf-8")
            self.assertEqual(songs.lyrics_beside(audio), p)
            p.unlink()
        (music / "Lantern Light.md").write_text("   \n", encoding="utf-8")
        self.assertIsNone(songs.lyrics_beside(audio))

    def test_beat_map_named_for_the_song_is_never_lyrics(self):
        audio = self.make_song()
        beat_map = "\n".join(["# Shots", "0:00 - 0:10 the dock at dawn", "0:10 - 0:20 a boat drifts",
                              "0:20 - 0:31 the river bends", "0:31 - 0:40 lights on the water"])
        (audio.parent / "Paper_Boats.md").write_text(beat_map, encoding="utf-8")
        self.assertTrue(songs.is_beat_map(beat_map))
        self.assertIsNone(songs.lyrics_in_folder(audio.parent, "Paper Boats"))
        table = "| Start | End | Scene | Notes |\n|---|---|---|---|\n| 0:00 | 0:10 | dock | |\n"
        self.assertTrue(songs.is_beat_map(table))
        self.assertFalse(songs.is_beat_map(SHEET))

    def test_clean_sheet_drops_title_and_style(self):
        blocks = ("**Title:** Paper Boats\n\n**Lyrics:**\n[Verse]\nFold the paper, set it down\n[Chorus]\n"
                  "Paper boats are sailing home\n\n**Style:** gentle folk, warm guitar\n")
        self.assertEqual(songs.clean_sheet(blocks), "[Verse]\nFold the paper, set it down\n[Chorus]\n"
                                                    "Paper boats are sailing home")
        bare = "Title: Paper Boats\nFold the paper, set it down\nLet the river take it round\nStyle: folk\n"
        self.assertEqual(songs.clean_sheet(bare), "Fold the paper, set it down\nLet the river take it round")
        heading = "## Lyrics\nFold the paper\nLet the river\n## Notes\nnot sung\n"
        self.assertEqual(songs.clean_sheet(heading), "Fold the paper\nLet the river")
        self.assertNotIn("[Verse]", songs.sung_text(SHEET))

    def test_shelf_is_used_only_when_one_sheet_fits(self):
        audio = self.make_song()
        shelf = self.home / "lyrics"
        shelf.mkdir()
        (shelf / "paper boats.md").write_text(SHEET, encoding="utf-8")
        self.assertEqual(songs.gather_lyrics(audio, "Paper Boats")[1], str(shelf / "paper boats.md"))
        (shelf / "paper boats draft.txt").write_text(SHEET, encoding="utf-8")
        with self.assertRaises(StudioRefused):
            songs.gather_lyrics(audio, "Paper Boats")

    def test_vocal_stem_beside_the_song(self):
        audio = self.make_song()
        self.assertEqual(songs.vocal_stem_for(audio), {})
        stem = tone_wav(audio.parent / "Paper Boats (Vocals).wav", seconds=1)
        self.assertEqual(songs.vocal_stem_for(audio)["vocal"], str(stem))
        # the stem itself is never listed as a second song
        self.assertEqual(songs.song_find("paper")["found"], 1)


class LyricLinesTest(unittest.TestCase):
    def test_align_and_cover(self):
        lines = lyric_lines.align(SHEET, timing_json())
        self.assertEqual(len(lines), 4)
        self.assertEqual(lines[0]["section"], "Verse")
        self.assertEqual((lines[0]["start"], lines[0]["end"]), (1.0, 2.9))
        self.assertEqual(lines[2]["section"], "Chorus")
        self.assertEqual(lines[2]["cover"], 1.0)
        missing = [w for w in WORDS if w[0] not in ("over", "water", "all", "alone")]
        lines = lyric_lines.align(SHEET, timing_json(missing))
        self.assertEqual(lines[3]["cover"], 0.0)
        self.assertNotIn("start", lines[3])

    def test_squashed(self):
        quick = [(w, 1 + i * 0.05, 1.04 + i * 0.05) for i, (w, _s, _e) in enumerate(WORDS)]
        lines = lyric_lines.align(SHEET, timing_json(quick))
        self.assertIn("squashed", lines[0]["check"])

    def test_parenthesis_is_sung(self):
        lines = lyric_lines.load_lines("(ooh the water)\n[Bridge]\n\n")
        self.assertEqual(lines[0]["toks"], ["ooh", "the", "water"])


class ChecksTest(SongsCase):
    def test_long_line_is_flagged_and_ear_line_is_not(self):
        lines = [{"text": "fold the paper set it down", "start": 1.0, "end": 3.0, "cover": 1},
                 {"text": "let the river take it round", "start": 3.2, "end": 5.0, "cover": 1},
                 {"text": "paper boats", "start": 6.0, "end": 26.0, "cover": 1},
                 {"text": "over water all alone", "start": 27.0, "end": 29.0, "cover": 1}]
        flags = songs.line_flags(lines)
        self.assertIn("may have more words than the sheet", flags[2])
        self.assertEqual(flags[0], "")
        lines[2]["placed_by"] = "ear"
        self.assertEqual(songs.line_flags(lines)[2], "")
        held = [{"text": "home", "start": 0.0, "end": 3.9, "cover": 1}]
        self.assertEqual(songs.long_lines(held), [])        # under LONG_LINE_MIN_S: a held note

    def test_low_cover_and_untimed(self):
        flags = songs.line_flags([{"text": "a b c d", "cover": 0.25, "start": 1, "end": 2}, {"text": "x", "cover": 0}])
        self.assertIn("25%", flags[0])
        self.assertIn("not timed", flags[1])

    def test_singing_with_no_words_under_it(self):
        vocal = voice_wav(self.home / "vocal.wav", seconds=20, voiced=[(2.0, 16.0)])
        words = [{"start": 2.0, "end": 2.4}, {"start": 2.5, "end": 3.0}, {"start": 3.1, "end": 4.0}]
        found = songs.find_unsheeted(vocal, words)
        self.assertEqual(len(found), 1)
        self.assertAlmostEqual(found[0]["from"], 4.3, delta=0.2)
        self.assertAlmostEqual(found[0]["to"], 16.0, delta=0.3)
        # a word the aligner stretched over the whole thing covers only WORD_COVER_MAX_S
        stretched = words + [{"start": 4.1, "end": 15.9}]
        self.assertEqual(len(songs.find_unsheeted(vocal, stretched)), 1)
        # a span placed by ear counts as sung, whole
        self.assertEqual(songs.find_unsheeted(vocal, words, placed=[(4.0, 16.0)]), [])
        sentence = songs.unsheeted_sentence(found)
        self.assertIn("Ask the person you make videos with", sentence)
        self.assertIn("0:04 to 0:16", sentence)

    def test_check_song_writes_the_report_and_notes(self):
        audio = self.make_song()
        vocal = voice_wav(self.home / "vocal.wav", 30, [(1.0, 10.5), (14.0, 24.0)])
        cache = self.time_it(audio, vocal=str(vocal))
        report = songs.check_song(cache, fresh=True)
        self.assertEqual(len(report["unsheeted"]), 1)
        self.assertGreaterEqual(report["unsheeted"][0]["from"], 13.5)
        self.assertIn("thresholds", report)
        (cache / songs.TUNED_NOTE).write_text("# notes\n\nFrom 0:14 to the end is only humming; that is right.\n",
                                              encoding="utf-8")
        report = songs.check_song(cache)
        self.assertTrue(report["tuned_notes"])
        summary = songs.prepared_summary(cache)
        self.assertIn("already has a note", summary["ask"])

    def test_check_without_vocal_records_the_error(self):
        audio = self.make_song()
        cache = self.time_it(audio, vocal="")
        report = songs.check_song(cache, fresh=True)
        self.assertIn("error", report)
        self.assertIn("could not run", songs.prepared_summary(cache)["ask"])


class LineSetTest(SongsCase):
    def setUp(self):
        super().setUp()
        self.audio = self.make_song(seconds=30)
        self.cache = self.time_it(self.audio, vocal=str(self.audio))

    def lines(self):
        return json.loads((self.cache / "song.lines.json").read_text(encoding="utf-8"))

    def test_song_lines(self):
        out = songs.song_lines("", "Paper Boats")
        self.assertEqual(out["count"], 4)
        self.assertEqual(out["lines"][0]["start"], "0:01.0")
        self.assertEqual(songs.song_lines("", "Paper Boats", around="0:20")["showing"], 1)
        self.assertEqual(songs.song_lines("", "Paper Boats", around="river")["lines"][0]["line"], 2)
        with self.assertRaises(StudioRefused):
            songs.song_lines("", "Paper Boats", around="no such words")

    def test_place_by_ear_keeps_one_backup_and_the_aligner_times(self):
        out = songs.song_line_set("A Maker", "Paper Boats", 3, start="0:06", end="0:08.4", note="held long")
        self.assertEqual(out["after"]["start"], "0:06.0")
        line = self.lines()[2]
        self.assertEqual(line["placed_by"], "ear")
        self.assertEqual(line["aligner"], {"start": 6.0, "end": 8.2})
        bak = json.loads((self.cache / songs.LINES_BAK).read_text(encoding="utf-8"))
        self.assertNotIn("placed_by", bak[2])
        songs.song_line_set("A Maker", "Paper Boats", "sailing home", end="0:08.3")
        line = self.lines()[2]
        self.assertEqual(line["aligner"], {"start": 6.0, "end": 8.2})    # never lost
        self.assertEqual(list(self.cache.glob("song.lines.json.bak*")), [self.cache / songs.LINES_BAK])
        bak = json.loads((self.cache / songs.LINES_BAK).read_text(encoding="utf-8"))
        self.assertEqual(bak[2]["end"], 8.4)                              # the newest step back
        self.assertIn("[00:06.00]Paper boats are sailing home", (self.cache / "song.lrc").read_text(encoding="utf-8"))
        tuned = (self.cache / songs.TUNED_NOTE).read_text(encoding="utf-8")
        self.assertIn("A Maker (song_line_set): line 3", tuned)
        self.assertIn("Note: held long", tuned)
        self.assertTrue(songs.hand_tuned(self.cache))

    def test_overlap_names_the_other_line(self):
        with self.assertRaises(StudioRefused) as caught:
            songs.song_line_set("", "Paper Boats", 2, start="0:02")
        said = str(caught.exception)
        self.assertIn("line 1", said)
        self.assertIn("overlap by 0.9 s", said)
        self.assertIn("Nothing was changed", said)
        with self.assertRaises(StudioRefused) as caught:
            songs.song_line_set("", "Paper Boats", 2, end="0:06.5")
        self.assertIn("line 3", str(caught.exception))

    def test_refusals(self):
        with self.assertRaises(StudioRefused):
            songs.song_line_set("", "Paper Boats", 1, start="0:03", end="0:02")
        with self.assertRaises(StudioRefused) as caught:
            songs.song_line_set("", "Paper Boats", 4, end="0:45")
        self.assertIn("past the end of the song", str(caught.exception))
        with self.assertRaises(StudioRefused) as caught:
            songs.song_line_set("", "Paper Boats", "paper", start="0:01")
        self.assertIn("won't guess", str(caught.exception))
        with self.assertRaises(StudioRefused):
            songs.song_line_set("", "Paper Boats", 9, start="0:01")
        with self.assertRaises(StudioRefused):
            songs.song_line_set("", "Paper Boats", 1)
        with self.assertRaises(StudioRefused):
            songs.song_line_set("", "Paper Boats", 1, start="1:75")
        self.assertFalse((self.cache / songs.LINES_BAK).exists())

    def test_new_words_on_a_hand_tuned_song_need_redo(self):
        songs.song_line_set("", "Paper Boats", 1, start="0:00.8")
        new_sheet = SHEET + "Paper boats are sailing home\n"
        with self.assertRaises(StudioRefused) as caught:
            songs.prepare_plan("", "Paper Boats", lyrics=new_sheet)
        self.assertIn("redo=true", str(caught.exception))
        plan = songs.prepare_plan("", "Paper Boats", lyrics=new_sheet, redo=True)
        self.assertEqual(plan["state"], "hand_tuned")
        self.assertFalse(plan["prepared"])
        same = songs.prepare_plan("", "Paper Boats", lyrics=SHEET)
        self.assertTrue(same["prepared"])


class PropsTest(unittest.TestCase):
    def test_lines_for_props(self):
        lines = [{"text": "fold the paper set it down", "start": 1.0, "end": 3.0},
                 {"text": "a line nobody found"},
                 {"text": "paper boats", "start": 6.0, "end": 26.0},
                 {"text": "over water all alone", "start": 27.0, "end": 29.0},
                 {"text": "a held line by ear", "start": 30.0, "end": 39.0, "placed_by": "ear"},
                 {"text": "the last of it", "start": 40.0, "end": 41.0}]
        out = songs.lines_for_props(lines, 50.0)
        self.assertTrue(out[1]["guessed"])
        self.assertTrue(3.0 < out[1]["start"] < 6.0)
        self.assertLessEqual(out[2]["end"], 6.0 + 2.5 + songs.HOLD_AFTER_LINE_S + 0.001)   # capped
        self.assertAlmostEqual(out[4]["end"], 39.4, places=3)                                 # ear: whole span
        self.assertLessEqual(out[3]["end"], out[4]["start"] - songs.LINE_GAP_S + 0.001)
        with self.assertRaises(StudioRefused):
            songs.lines_for_props([{"text": "x"}], 10)


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is not installed")
class EnvelopeTest(SongsCase):
    def test_envelope_is_made_once(self):
        audio = self.make_song(seconds=6, voiced=[(3.0, 6.0)])
        cache = self.home / "timing" / "x"
        env = songs.song_envelope(cache, audio)
        self.assertEqual(env["hz"], 10)
        self.assertAlmostEqual(len(env["song"]), 60, delta=1)
        self.assertTrue(env["vocal_is_song"])
        self.assertGreater(sum(env["song"][40:]), sum(env["song"][:20]))
        self.assertTrue(all(0 <= v <= 100 for v in env["song"]))
        again = songs.song_envelope(cache, audio)
        self.assertEqual(again, json.loads((cache / songs.ENVELOPE_NAME).read_text(encoding="utf-8")))


class PrepareJobTest(SongsCase):
    def setUp(self):
        super().setUp()
        self.write_config(media_python=sys.executable)
        self.audio = self.make_song(seconds=30, voiced=[(1.0, 10.5)])
        (self.audio.parent / "Paper_Boats.md").write_text("**Title:** Paper Boats\n\n" + SHEET, encoding="utf-8")
        self.calls = []

        def fake_worker(job, cmd):
            self.calls.append(cmd)
            out = Path(cmd[cmd.index("--out-dir") + 1])
            sung = Path(cmd[cmd.index("--lyrics") + 1]).read_text(encoding="utf-8")
            self.assertNotIn("[Verse]", sung)
            self.assertNotIn("Title", sung)
            (out / "timing.json").write_text(json.dumps(timing_json(vocal=str(self.audio))), encoding="utf-8")
            return 0

        self._real = songs._run_worker
        songs._run_worker = fake_worker

    def tearDown(self):
        songs._run_worker = self._real
        super().tearDown()

    def test_needs_media_python(self):
        self.write_config()
        with self.assertRaises(StudioRefused) as caught:
            songs.prepare_start("", "Paper Boats", _spawn=lambda *_: 0)
        self.assertIn("media_python", str(caught.exception))

    def test_the_job_times_the_song(self):
        job = songs.prepare_start("A Maker", "Paper Boats", _spawn=lambda *_: 0)
        self.assertEqual(job["status"], "queued")
        self.assertNotIn("lyrics_text", job)
        done = jobs.run(job["job_id"])
        self.assertEqual(done["status"], "done", done.get("error"))
        self.assertEqual(done["lines"], 4)
        self.assertEqual(done["timed"], 4)
        self.assertNotIn("lyrics_text", done)
        cmd = self.calls[0]
        self.assertIn("--beat-checkpoint", cmd)
        self.assertIn(str(self.settings.separator_model_dir), cmd)
        cache = Path(done["cache"])
        for name in ("lyrics.txt", "timing.json", "song.lines.json", "song.lrc", "song.check.json"):
            self.assertTrue((cache / name).is_file(), name)
        again = songs.prepare_start("A Maker", "Paper Boats", _spawn=lambda *_: 0)
        self.assertEqual(again["status"], "done")
        self.assertIn("Already timed", again["next_step"])

    def test_new_words_keep_the_old_lines_once(self):
        job = songs.prepare_start("", "Paper Boats", _spawn=lambda *_: 0)
        jobs.run(job["job_id"])
        job = songs.prepare_start("", "Paper Boats", lyrics=SHEET + "All alone\n", _spawn=lambda *_: 0)
        done = jobs.run(job["job_id"])
        self.assertEqual(done["status"], "done", done.get("error"))
        self.assertTrue((Path(done["cache"]) / songs.RETIMED_BAK).is_file())

    def test_a_failed_worker_fails_the_job(self):
        songs._run_worker = lambda job, cmd: 3
        job = songs.prepare_start("", "Paper Boats", _spawn=lambda *_: 0)
        done = jobs.run(job["job_id"])
        self.assertEqual(done["status"], "failed")
        self.assertIn("exited 3", done["error"])

    def test_vocal_stem_is_passed(self):
        tone_wav(self.audio.parent / "Paper Boats_vocals.wav", seconds=30, voiced=[(1.0, 10.5)])
        job = songs.prepare_start("", "Paper Boats", _spawn=lambda *_: 0)
        jobs.run(job["job_id"])
        self.assertIn("--vocal", self.calls[0])


class RegisterTest(unittest.TestCase):
    def test_tools_register(self):
        from fastmcp import FastMCP
        import asyncio
        mcp = FastMCP("t")
        songs.register(mcp)
        tools = asyncio.run(mcp.get_tools())
        self.assertEqual(set(tools) & {"song_find", "song_folder", "song_prepare", "song_lines", "song_line_set"},
                         {"song_find", "song_folder", "song_prepare", "song_lines", "song_line_set"})


if __name__ == "__main__":
    unittest.main()
