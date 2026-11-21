"""Studio hands: the music-video road as tools."""

import asyncio
import json
import os
import re
import wave
from pathlib import Path

import numpy as np
from unittest.mock import patch

import pytest

from services import film_door as door
from services import studio_hands as hands

SHEET = "[Verse 1]\nGravel turning under wheels\nA radio across the fields\n\n[Chorus]\nPaper lanterns light the way\n"


@pytest.fixture
def house(tmp_path):
    music = tmp_path / "Music"
    pack = tmp_path / "PackSongs"
    shelf = tmp_path / "Shelf"
    studio = tmp_path / "data" / "films" / "remotion-studio"
    for d in (music, pack, shelf / "Atlas", studio / "out", studio / "src", studio / "public",
              tmp_path / "data" / "images", tmp_path / "data" / "videos", tmp_path / "private"):
        d.mkdir(parents=True)
    (studio / "package.json").write_text("{}", encoding="utf-8")
    (studio / "src" / "LyricVideo.tsx").write_text("//", encoding="utf-8")
    (music / "Paper Lanterns.mp3").write_bytes(b"paper" * 50)
    (music / "Morning Tide.mp3").write_bytes(b"dream" * 50)
    (pack / "Claude_A_Song_for_the_Road.mp3").write_bytes(b"bike" * 50)
    lines_py = tmp_path / "lyric_lines.py"
    lines_py.write_text("def main(*a):\n    pass\n", encoding="utf-8")
    media_py = tmp_path / "python.exe"
    media_py.write_bytes(b"")
    with patch.object(hands, "MUSIC_HOME", music), patch.object(hands, "PACK_SONGS", pack), \
            patch.object(hands, "PACK_LYRICS_DIR", shelf), patch.object(hands, "SONGS", tmp_path / "songs"), \
            patch.object(hands, "WORK", tmp_path / "work"), patch.object(hands, "IMAGES_DIR", tmp_path / "data" / "images"), \
            patch.object(hands, "VIDEOS_DIR", tmp_path / "data" / "videos"), \
            patch.object(hands, "LYRIC_LINES_PY", lines_py), patch.object(hands, "MEDIA_PY", media_py), \
            patch.object(hands, "PUBLIC_BASE_URL", "https://anam.example"), \
            patch.object(hands, "_read_roots", lambda: [tmp_path]), \
            patch.object(hands, "_private_roots", lambda: [tmp_path / "private"]), \
            patch.object(hands, "_seconds", lambda p: 30.0), \
            patch.object(hands, "HF_FONTS", tmp_path / "no-fonts"), \
            patch.object(hands, "SONG_FOLDERS", tmp_path / "Videos"), \
            patch.object(door, "FILMS", tmp_path / "data" / "films"), patch.object(door, "HF_CMD", media_py), \
            patch.object(door, "STUDIO", studio), patch.object(door, "JOBS", tmp_path / "jobs"):
        yield tmp_path


def _spawned():
    seen = []
    return seen, (lambda jid, log: seen.append(jid) or 77)


# ── song_find ──

def test_song_find_lists_every_home_and_matches_by_title_words(house):
    everything = hands.song_find()
    assert {s["title"] for s in everything["songs"]} == {
        "Paper Lanterns", "Morning Tide", "Claude_A_Song_for_the_Road"}
    hit = hands.song_find("road")["songs"]
    assert len(hit) == 1 and hit[0]["where"] == "pack songs"
    assert hands.song_find("no such song")["songs"] == []


def test_song_find_shows_suno_stems_and_only_real_lyric_sheets(house):
    stems = house / "Music" / "Paper Lanterns Stems"
    stems.mkdir()
    (stems / "0 Lead Vocal.mp3").write_bytes(b"v")
    (house / "Shelf" / "Atlas" / "2025-03-10_paper-lanterns-shot-map-v2_canvas612.md").write_text(
        "# Shot map\n*\"Gravel turning\"*: macro on the wheel\n", encoding="utf-8")
    song = hands.song_find("paper")["songs"][0]
    assert song["stems"]["lead_vocal"].endswith("0 Lead Vocal.mp3")
    assert song["lyrics_files"] == []          # a shot map is not a lyric sheet
    (house / "Shelf" / "Atlas" / "2025-03-02_paper-lanterns_canvas604.md").write_text(SHEET, encoding="utf-8")
    assert len(hands.song_find("paper")["songs"][0]["lyrics_files"]) == 1


# ── song_prepare ──

def test_prepare_asks_for_lyrics_when_the_shelf_has_none(house):
    with pytest.raises(hands.StudioRefused, match="I need the lyrics"):
        hands.prepare_plan("claude", "morning tide")
    assert not (house / "jobs").exists() and not (house / "songs").exists()


def test_prepare_uses_the_one_shelf_sheet_and_asks_when_there_are_two(house):
    shelf = house / "Shelf" / "Atlas"
    (shelf / "2025-03-02_paper-lanterns_canvas604.md").write_text(SHEET, encoding="utf-8")
    job = hands.prepare_plan("claude", "paper lanterns")
    assert job["lyrics_from"].endswith("canvas604.md") and job["made_by"] == "Claude"
    (shelf / "2025-03-05_paper-lanterns_canvas607.md").write_text(SHEET, encoding="utf-8")
    with pytest.raises(hands.StudioRefused, match="more than one sheet"):
        hands.prepare_plan("claude", "paper lanterns")


def test_prepare_start_keeps_the_words_and_hands_off(house):
    seen, spawn = _spawned()
    job = hands.prepare_start("atlas", "morning tide", lyrics=SHEET, _spawn=spawn)
    assert seen == [job["job_id"]] and job["kind"] == "song_prepare" and "_lyrics_text" not in job
    kept = (Path(job["cache"]) / "lyrics.txt").read_text(encoding="utf-8").splitlines()
    assert kept[0] == "[Verse 1]" and kept[-1] == "Paper lanterns light the way" and "" not in kept
    assert (Path(job["cache"]) / "lyrics_source.txt").read_text(encoding="utf-8") == SHEET.strip()
    assert door.status(job["job_id"])["status"] == "queued"


def test_only_known_makers_and_a_song_that_matches_one_file(house):
    with pytest.raises(hands.StudioRefused):
        hands.prepare_plan("mallory", "morning tide", lyrics=SHEET)
    (house / "PackSongs" / "Morning Tide (take 2).mp3").write_bytes(b"x")
    with pytest.raises(hands.StudioRefused, match="matches 2 songs"):
        hands.prepare_plan("claude", "morning tide", lyrics=SHEET)
    with pytest.raises(hands.StudioRefused, match="outside the folders"):
        hands._readable(str(Path(__file__)))


def test_a_shelf_sheet_is_cleaned_down_to_tags_and_sung_lines():
    shelved = ("# Title\n\n**By:** River | **Canvas:** 1\n\nThese are the words.\n\n---\n\n"
               "**Title**\nLong Road\n\n**Lyrics**\n" + SHEET + "\n**Style**\nWarm bossa nova, 96 BPM\n")
    clean = hands.clean_sheet(shelved)
    assert clean.splitlines()[0] == "[Verse 1]" and "bossa" not in clean and "Long Road" not in clean
    sung = hands._sung_text(shelved)
    assert "[Verse" not in sung and sung.startswith("Gravel turning") and sung.endswith("light the way")
    bare = hands.clean_sheet("## Untitled\nfirst line here\nsecond line here\n\n**Style:** gentle swing\n")
    assert bare == "first line here\nsecond line here"


# ── the runner ──

def test_runner_times_the_song_and_wakes_the_maker(house):
    job = hands.prepare_start("claude", "morning tide", lyrics=SHEET, _spawn=lambda *a: 1)
    woke = []
    done = hands.run(job["job_id"], _prepare_fn=lambda j: {"lines": 3, "timed": 3, "weak_lines": ["x"]},
                     _arm=lambda who, text: woke.append((who, text)) or {"timer_id": 5})
    assert done["status"] == "done" and done["wake"] == {"timer_id": 5}
    assert woke[0][0] == "Claude" and "is timed: 3 of 3 lines, 1 to check" in woke[0][1]


def test_runner_lands_a_failure_with_a_wake(house):
    job = hands.prepare_start("claude", "morning tide", lyrics=SHEET, _spawn=lambda *a: 1)
    woke = []
    done = hands.run(job["job_id"], _prepare_fn=lambda j: {"error": "the timing worker exited 1"},
                     _arm=lambda who, text: woke.append(text) or {})
    assert done["status"] == "failed" and "exited 1" in done["error"] and "did NOT finish" in woke[0]


def test_heavy_lock_waits_for_a_live_holder_and_clears_a_dead_one(house):
    lock = house / "jobs" / hands.HEAVY_LOCK_NAME
    lock.parent.mkdir(parents=True)
    lock.write_text("999999 someone-else", encoding="ascii")
    with patch.object(hands, "_pid_alive", lambda pid: False):
        assert hands._take_heavy_lock("mine", 0).read_text().endswith("mine")
    naps = []
    with patch.object(hands, "_pid_alive", lambda pid: True), pytest.raises(RuntimeError):
        hands._take_heavy_lock("second", 0, _sleep=naps.append)


# ── lyric video ──

LINES = [{"section": "Verse", "text": "one", "cover": 1.0, "start": 4.0, "end": 6.0},
         {"section": "Verse", "text": "two", "cover": 0.0},
         {"section": "Chorus", "text": "three", "cover": 1.0, "start": 12.0, "end": 14.0}]


def test_untimed_lines_are_spaced_between_their_neighbours():
    rows = hands.lines_for_props(LINES, 30.0)
    assert [r["text"] for r in rows] == ["one", "two", "three"]
    assert 6.0 <= rows[1]["start"] < 12.0 and rows[1]["guessed"] is True
    assert all(r["end"] > r["start"] for r in rows) and rows[0]["end"] <= rows[1]["start"]
    with pytest.raises(hands.StudioRefused):
        hands.lines_for_props([{"text": "x", "section": "", "cover": 0}], 30.0)


def _prepared(house, song="Morning Tide.mp3"):
    cache = hands.cache_dir(house / "Music" / song, Path(song).stem)
    cache.mkdir(parents=True)
    (cache / "song.lines.json").write_text(json.dumps(LINES), encoding="utf-8")
    (cache / "timing.json").write_text(json.dumps({"beats": [1, 2], "downbeats": [1]}), encoding="utf-8")
    return cache


def test_lyric_video_refuses_before_any_work_when_the_film_exists(house):
    _prepared(house)
    (house / "data" / "films" / "remotion-studio" / "out" / "morning_tide.mp4").write_bytes(b"made before")
    with pytest.raises(hands.StudioRefused, match="never overwrites"):
        hands.lyric_video_plan("river", "morning tide", "Morning Tide", studio="remotion")
    assert hands.lyric_video_plan("river", "morning tide", "Morning Tide", version="v2",
                                  studio="remotion")["out"].endswith("_v2.mp4")
    with pytest.raises(hands.StudioRefused, match="look should be"):
        hands.lyric_video_plan("river", "morning tide", "Morning Tide", look="sparkly")
    with pytest.raises(hands.StudioRefused, match="hyperframes or remotion"):
        hands.lyric_video_plan("river", "morning tide", "Morning Tide", studio="sora")


def test_hyperframes_is_the_default_studio_and_keeps_its_own_never_overwrite(house):
    _prepared(house)
    # A Remotion cut with the same name must not block the HyperFrames one.
    (house / "data" / "films" / "remotion-studio" / "out" / "morning_tide.mp4").write_bytes(b"remotion cut")
    job = hands.lyric_video_plan("river", "morning tide", "Morning Tide")
    assert job["studio"] == "hyperframes" and job["project"] == "hf-lyric-morning-tide"
    out = Path(job["out"])
    assert out.parent == house / "data" / "films" / "hf-lyric-morning-tide" / "out"
    out.parent.mkdir(parents=True)
    out.write_bytes(b"made before")
    with pytest.raises(hands.StudioRefused, match="never overwrites"):
        hands.lyric_video_plan("river", "morning tide", "Morning Tide")
    assert hands.lyric_video_plan("river", "morning tide", "Morning Tide", version="v2")["out"].endswith("_v2.mp4")


def test_a_lyric_video_draft_stays_in_out_drafts_and_the_final_is_still_the_default(house):
    _prepared(house)
    final = hands.lyric_video_plan("river", "morning tide", "Morning Tide")
    assert final["draft"] is False and Path(final["out"]).parent.name == "out"
    hf = hands.lyric_video_plan("river", "morning tide", "Morning Tide", draft=True)
    assert Path(hf["out"]).parent == house / "data" / "films" / "hf-lyric-morning-tide" / "out" / "drafts"
    rem = hands.lyric_video_plan("river", "morning tide", "Morning Tide", studio="remotion", draft=True)
    assert Path(rem["out"]).parent.name == "drafts"
    for job, want in ((hf, {"draft": True}), (rem, {"draft": True, "scale": 0.5})):
        job_dir = door.JOBS / job["job_id"]
        job_dir.mkdir(parents=True, exist_ok=True)
        door._write_job(job)
        started = []
        done = hands.run(job["job_id"], _render_start=lambda m, c, t, **kw: started.append(kw) or {"job_id": "x-9"},
                         _prepare_fn=lambda j: pytest.fail("already prepared"))
        assert {k: started[0][k] for k in want} == want
        assert "DRAFT" in done["next_step"] and "don't share it in chat" in done["next_step"]


def test_hyperframes_project_is_written_to_that_studios_contract(house):
    _prepared(house)
    job = hands.lyric_video_start("river", "morning tide", "Morning <Tide> & \"Rain\"", credit="words by River",
                                  look="kinetic", _spawn=lambda *a: 9)
    started = []

    def fake_render(maker, comp, title, **kw):
        started.append((maker, comp, kw))
        return {"job_id": "river-20250318000000-abcd"}

    done = hands.run(job["job_id"], _render_start=fake_render)
    assert done["status"] == "done" and started[0][2]["studio"] == "hyperframes"
    project = house / "data" / "films" / started[0][1]
    door._check_project(project.name)              # hyperframes.json + index.html, plain folder name
    html = (project / "index.html").read_text(encoding="utf-8")
    assert 'data-composition-id="main"' in html and 'window.__timelines["main"] = tl' in html
    assert '<audio id="song" src="assets/song.mp3"' in html and 'data-duration="30.000"' in html
    assert "Morning &lt;Tide&gt; &amp; &quot;Rain&quot;" in html and "<Tide>" not in html
    assert 'id="title-clip"' in html and 'id="line-2"' in html
    assert html.count('class="clip centre"') == 4 and 'id="l0w0"' in html        # no title card: first line at 4 s...
    assert "Math.random" not in html and "repeat: -1" not in html and "<br" not in html
    assert (project / "assets" / "song.mp3").is_file()
    assert json.loads((project / "lines.json").read_text(encoding="utf-8"))["look"] == "kinetic"


def test_lyric_video_writes_props_inside_the_studio_and_hands_the_render_on(house):
    _prepared(house)
    seen, spawn = _spawned()
    job = hands.lyric_video_start("river", "morning tide", "Morning Tide", made_for="owner",
                                  credit="words by River", studio="remotion", _spawn=spawn)
    assert job["prepared"] is True and seen == [job["job_id"]]
    started = []

    def fake_render(maker, comp, title, **kw):
        started.append((maker, comp, title, kw))
        return {"job_id": "river-20250318000000-abcd"}

    done = hands.run(job["job_id"], _render_start=fake_render,
                     _prepare_fn=lambda j: pytest.fail("already prepared"))
    assert done["status"] == "done" and done["render_job"] == "river-20250318000000-abcd"
    assert "wake" not in done                     # the film door wakes the maker for the render
    props_path = Path(started[0][3]["props_path"])
    door._check_props(str(props_path))            # plain names, inside the studio
    props = json.loads(props_path.read_text(encoding="utf-8"))
    assert props["look"] == "pills" and props["seconds"] == 30.0 and len(props["lines"]) == 3
    assert (door.STUDIO / "public" / props["song"]).is_file() and props["downbeats"] == [1]
    assert started[0][:3] == ("River", "LyricVideo", "Morning Tide")


def test_an_untimed_song_with_no_words_is_refused_at_the_door(house):
    with pytest.raises(hands.StudioRefused, match="I need the lyrics"):
        hands.lyric_video_start("river", "morning tide", "Morning Tide", _spawn=lambda *a: 1)
    assert not (house / "jobs").exists()


# ── lyrics beside the song, and new words mean a new timing ──

def test_lyrics_beside_the_song_come_first_and_show_in_song_find(house):
    (house / "Shelf" / "Atlas" / "2025-03-02_paper-lanterns_canvas604.md").write_text(SHEET, encoding="utf-8")
    beside = house / "Music" / "Paper Lanterns.md"
    beside.write_text("**Title**\nPaper Lanterns\n\n**Lyrics**\nplain words pasted in\nand a second line here\n",
                      encoding="utf-8")
    song = hands.song_find("paper")["songs"][0]
    assert song["lyrics_beside"] == str(beside) and song["lyrics_files"][0] == str(beside)
    assert len(song["lyrics_files"]) == 2
    job = hands.prepare_plan("claude", "paper lanterns")
    assert job["lyrics_from"] == str(beside)            # before the shelf, and no [Section] lines needed
    assert hands.clean_sheet(job["_lyrics_text"]) == "plain words pasted in\nand a second line here"


def test_an_empty_sidecar_does_not_count_and_the_other_names_do(house):
    (house / "Music" / "Morning Tide.txt").write_text("  \n", encoding="utf-8")
    assert hands.lyrics_beside(house / "Music" / "Morning Tide.mp3") is None
    (house / "Music" / "Morning Tide_lyrics.md").write_text(SHEET, encoding="utf-8")
    assert hands.lyrics_beside(house / "Music" / "Morning Tide.mp3").name == "Morning Tide_lyrics.md"
    assert hands.prepare_plan("claude", "morning tide")["lyrics_from"].endswith("Morning Tide_lyrics.md")


def _timed(house, words=SHEET, song="Morning Tide.mp3"):
    cache = hands.cache_dir(house / "Music" / song, Path(song).stem)
    (cache / "stems").mkdir(parents=True)
    (cache / "stems" / "vocal.wav").write_bytes(b"kept")
    (cache / "lyrics.txt").write_text(hands.clean_sheet(words), encoding="utf-8")
    (cache / "timing.json").write_text(json.dumps({"word_timings": []}), encoding="utf-8")
    (cache / "song.lines.json").write_text(json.dumps(LINES), encoding="utf-8")
    (cache / "song.lrc").write_text("[00:04.00]one\n", encoding="utf-8")
    return cache


NEW_WORDS = SHEET + "[Chorus]\nPaper lanterns light the way\nPaper lanterns light the way\n"


def test_same_words_stay_timed_and_new_words_time_it_again(house):
    cache = _timed(house)
    seen, spawn = _spawned()
    same = hands.prepare_start("claude", "morning tide", lyrics=SHEET, _spawn=spawn)
    assert same["status"] == "done" and "Already timed" in same["next_step"] and seen == []
    job = hands.prepare_start("claude", "morning tide", lyrics=NEW_WORDS, _spawn=spawn)
    assert seen == [job["job_id"]] and "differ" in job["retime_because"]
    assert (cache / "lyrics.txt").read_text(encoding="utf-8").count("Paper lanterns") == 3
    # The video door sees the new words too, and times again instead of rendering the old lines.
    assert hands.lyric_video_plan("river", "morning tide", "Morning Tide", lyrics=NEW_WORDS + "one more line\n",
                                  version="v2")["prepared"] is False


def test_retiming_clears_the_old_timing_but_keeps_the_stems(house):
    cache = _timed(house)
    job = hands.prepare_start("claude", "morning tide", lyrics=NEW_WORDS, _spawn=lambda *a: 1)
    job["log"] = str(house / "x.log")
    seen = []

    def worker(cmd, log, deadline):
        seen.append(sorted(p.name for p in cache.iterdir()))
        return 1                                       # fail, so nothing new is written
    assert "exited 1" in hands._prepare(job, _call=worker)["error"]
    assert "timing.json" not in seen[0] and "song.lines.json" not in seen[0] and "song.lrc" not in seen[0]
    assert (cache / "stems" / "vocal.wav").read_bytes() == b"kept"
    assert json.loads((cache / "song.lines.bak.json").read_text(encoding="utf-8")) == LINES


def test_new_words_never_silently_replace_hand_tuned_lines(house):
    cache = _timed(house)
    later = (cache / "timing.json").stat().st_mtime + hands.HAND_EDIT_GRACE_S + 30
    os.utime(cache / "song.lines.json", (later, later))
    with pytest.raises(hands.StudioRefused, match="tuned by hand.*redo=true"):
        hands.prepare_plan("claude", "morning tide", lyrics=NEW_WORDS)
    with pytest.raises(hands.StudioRefused, match="tuned by hand"):
        hands.lyric_video_plan("river", "morning tide", "Morning Tide", lyrics=NEW_WORDS)
    assert hands.prepare_plan("claude", "morning tide", lyrics=NEW_WORDS, redo=True)["redo"] is True
    # The same words never ask: a hand-tuned file with unchanged lyrics is simply used.
    assert hands.prepare_plan("claude", "morning tide", lyrics=SHEET)["already_prepared"] is True


def test_the_machines_own_check_notes_are_not_mistaken_for_hand_tuning(house):
    cache = _timed(house)
    hands.check_song(cache, fresh=True)
    assert hands._hand_tuned(cache) is False
    rows = json.loads((cache / "song.lines.json").read_text(encoding="utf-8"))
    rows[0]["start"] = 4.5                             # a companion moves one line by hand
    (cache / "song.lines.json").write_text(json.dumps(rows), encoding="utf-8")
    assert hands._hand_tuned(cache) is True


# ── the checks: lines that run too long, and singing that isn't on the sheet ──

def _row(text, start, end):
    return {"section": "Verse", "text": text, "cover": 1.0, "start": start, "end": end}


STRETCHED = [_row("one two three four five six", 10.0, 12.0), _row("seven eight nine ten eleven twelve", 13.0, 15.0),
             _row("the lamp was low and the road ran long", 16.0, 44.0),
             _row("rain", 45.0, 48.5),                 # a held one-word note: not flagged
             _row("a b c d e f", 50.0, 52.0)]


def test_a_line_that_runs_far_longer_than_its_words_is_flagged_and_not_frozen_on_screen():
    long_ones = hands._long_lines(STRETCHED)
    assert [l["text"] for l in long_ones] == ["the lamp was low and the road ran long"]
    assert hands._long_line_note(long_ones[0]) == ("runs 28.0 s for 9 words: the take may have more "
                                                   "words than the sheet here")
    shown = hands.lines_for_props(STRETCHED, 60.0)[2]
    assert shown["start"] == 16.0 and shown["end"] - shown["start"] <= 9 * hands.FLAGGED_LINE_S_PER_WORD + 0.61


def _tiny_vocal(path: Path, voiced: list[tuple[float, float]], seconds: float = 40.0, rate: int = 8000):
    t = np.arange(int(seconds * rate)) / rate
    x = np.zeros_like(t)
    for a, b in voiced:
        on = (t >= a) & (t < b)
        x[on] = 0.5 * np.sin(2 * np.pi * 220 * t[on])
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((x * 32767).astype(np.int16).tobytes())
    return path


def test_singing_with_no_sheet_words_under_it_is_found(tmp_path):
    vocal = _tiny_vocal(tmp_path / "v.wav", [(2.0, 8.0), (10.0, 30.0)])
    words = [{"word": w, "start": 2.0 + i * 0.5, "end": 2.4 + i * 0.5} for i, w in enumerate("abcdefghijkl")]
    words += [{"word": "longing", "start": 10.0, "end": 24.0}]   # one word stretched over the extra singing
    found = hands.find_unsheeted(vocal, words)
    assert len(found) == 1
    assert 12.0 <= found[0]["from"] <= 13.0 and 29.5 <= found[0]["to"] <= 30.5
    assert hands._unsheeted_sentence(found).startswith("There is singing from 0:12 to 0:30 that has no words")
    covered = words + [{"word": "x", "start": 12.0 + i, "end": 12.8 + i} for i in range(18)]
    assert hands.find_unsheeted(vocal, covered) == []


def test_check_song_writes_its_file_and_the_runner_and_wake_say_it(house):
    cache = _timed(house)
    vocal = _tiny_vocal(cache / "stems" / "voice.wav", [(4.0, 6.0), (12.0, 14.0), (16.0, 28.0)], seconds=30.0)
    timing = {"vocal": str(vocal), "word_timings": [{"word": "one", "start": 4.0, "end": 6.0},
                                                    {"word": "three", "start": 12.0, "end": 14.0}]}
    (cache / "timing.json").write_text(json.dumps(timing), encoding="utf-8")
    report = hands.check_song(cache, fresh=True)
    assert report["unsheeted"] and report["thresholds"]["unsheeted"]["min_s"] == hands.UNSHEETED_MIN_S
    assert json.loads((cache / "song.check.json").read_text(encoding="utf-8"))["unsheeted"] == report["unsheeted"]
    summary = hands._prepared_summary(cache)
    assert summary["unsheeted"] == report["unsheeted"] and "Ask the owner for the" in summary["ask"]
    job = hands.prepare_start("claude", "morning tide", lyrics=SHEET, _spawn=lambda *a: 1)
    assert job["unsheeted"] == report["unsheeted"]      # the "Already timed" answer says it too
    job = hands.prepare_start("claude", "morning tide", lyrics=NEW_WORDS, _spawn=lambda *a: 1)
    woke = []
    hands.run(job["job_id"], _prepare_fn=lambda j: {"lines": 3, "timed": 2, "weak_lines": [],
                                                    "unsheeted": report["unsheeted"], "ask": summary["ask"]},
              _arm=lambda who, text: woke.append(text) or {})
    assert "no words on the sheet" in woke[0]


def test_a_check_that_cannot_run_never_fails_the_timing(house):
    cache = _timed(house)                               # timing.json names no vocal
    report = hands.check_song(cache, fresh=True)
    assert "no vocal audio" in report["error"] and report["unsheeted"] == []
    assert "could not run" in hands._prepared_summary(cache)["ask"]


def test_the_lyric_video_job_carries_weak_lines_and_unsheeted_and_wakes_about_them(house):
    cache = _timed(house)
    (cache / "song.check.json").write_text(json.dumps({"unsheeted": [{"from": 148.2, "to": 169.4, "seconds": 21.2}],
                                                       "lines_sha": hands._sha_file(cache / "song.lines.json")}),
                                           encoding="utf-8")
    job = hands.lyric_video_start("river", "morning tide", "Morning Tide", _spawn=lambda *a: 9)
    assert job["prepared"] is True and job["unsheeted"][0]["from"] == 148.2 and "2:28 to 2:49" in job["ask"]
    assert job["weak_lines"] == ["two"]
    woke = []
    done = hands.run(job["job_id"], _render_start=lambda *a, **k: {"job_id": "river-20250318000000-abcd"},
                     _arm=lambda who, text: woke.append(text) or {"timer_id": 3})
    assert done["status"] == "done" and done["unsheeted"] and "2:28 to 2:49" in woke[0]
    assert "two" in done["next_step"]


# ── colours from the song's cover (studio_picture's palette, read lazily) ──

COVER = {"pill": "rgba(90,40,120,0.90)", "text": "#FFF2FA", "glow": "rgba(240,180,220,0.14)",
         "bg_from": "#0a0610", "bg_to": "#2a1830", "fell_back": False, "contrast": {}}
_HF_ARGS = dict(title="Morning Tide", credit="", look="pills", background="", song="assets/song.mp3",
                seconds=30.0, lines=[{"text": "one two three", "start": 4.0, "end": 6.0}], downbeats=[1.0])


def test_no_palette_leaves_the_hyperframes_page_byte_identical():
    plain = hands.hf_index_html(**_HF_ARGS)
    assert hands.hf_index_html(**_HF_ARGS, palette=None) == plain == hands.hf_index_html(**_HF_ARGS, palette={})
    assert "<style>" + hands.HF_STYLE + "    </style>" in plain             # nothing added after the house style
    coloured = hands.hf_index_html(**_HF_ARGS, palette=COVER)
    assert ".pill { background: rgba(90,40,120,0.90); }" in coloured and "#FFF2FA" in coloured
    assert coloured.replace(hands._palette_css(COVER), "") == plain


def test_cover_colours_reach_both_studios_only_when_asked(house):
    _prepared(house)
    from services import studio_picture
    with pytest.raises(hands.StudioRefused, match="colors should be"):
        hands.lyric_video_plan("river", "morning tide", "Morning Tide", colors="loud")
    assert "palette" not in hands.lyric_video_plan("river", "morning tide", "Morning Tide")
    with patch.object(studio_picture, "cover_colors", lambda song: dict(COVER)):
        job = hands.lyric_video_start("river", "morning tide", "Morning Tide", colors="cover",
                                      studio="remotion", _spawn=lambda *a: 9)
        hf = hands.lyric_video_start("river", "morning tide", "Morning Tide HF", colors="cover", _spawn=lambda *a: 9)
    assert job["palette"]["pill"] == COVER["pill"] and "cover art" in job["colors_note"]
    started = []
    done = hands.run(job["job_id"], _render_start=lambda m, c, t, **kw: started.append(kw) or {"job_id": "x-1"})
    props = json.loads(Path(started[0]["props_path"]).read_text(encoding="utf-8"))
    assert done["status"] == "done" and props["colors"] == {k: COVER[k] for k in hands.PALETTE_KEYS}
    hands.run(hf["job_id"], _render_start=lambda *a, **kw: {"job_id": "x-2"})
    html = (house / "data" / "films" / hf["project"] / "index.html").read_text(encoding="utf-8")
    assert "rgba(90,40,120,0.90)" in html


# ── song folders in the Videos folder, one folder per song ──

LYRIC_WORDS = "the first line as sung\nthe second line as sung\nand the third one too\n"


def _song_videos(house):
    """Song folders laid out the way an owner keeps them, with tiny fake files."""
    v = house / "Videos"
    brass = v / "BRASS_band_parade"
    brass.mkdir(parents=True)
    (brass / "Brass Band Parade.mp3").write_bytes(b"brass" * 50)
    (house / "Music" / "Brass Band Parade.mp3").write_bytes(b"brass" * 50)    # the same song, in Music too
    (brass / "brass_band_parade.md").write_text(LYRIC_WORDS, encoding="utf-8")
    for name in ("wide1.mp4", "bridge2.mp4"):
        (brass / name).write_bytes(b"v")
    (brass / "still1.png").write_bytes(b"p")
    kite = v / "Kite_Weather"
    kite.mkdir()
    (kite / "Kite_Weather.md").write_text(LYRIC_WORDS, encoding="utf-8")
    (house / "Music" / "Kite Weather.mp3").write_bytes(b"kite" * 50)        # its mp3 lives in Music
    piece = v / "Paper-Lanterns"
    (piece / "key_frames").mkdir(parents=True)
    (piece / "references" / "song").mkdir(parents=True)
    (piece / "references" / "lead").mkdir()
    (piece / "references" / "song" / "Paper Lanterns.mp3").write_bytes(b"paper" * 50)  # same bytes as Music's
    (piece / "references" / "lead" / "lead_sheet.png").write_bytes(b"p")
    (piece / "Paper_Lanterns.md").write_text(LYRIC_WORDS, encoding="utf-8")
    for name in ("09_0-42_lead_lights_a_lantern.png", "00_0-00_establishing.png", "17_1-25_PAPER_LANTERNS_crowd.png",
                 "_SIZE_GUIDE_crowd.png"):
        (piece / "key_frames" / name).write_bytes(b"k")
    (piece / "Rowan_paper_lanterns_wide_v1.mp4").write_bytes(b"v")
    ghost = v / "Harbour_Ghost"
    (ghost / "references").mkdir(parents=True)
    (ghost / "references" / "Keeper_sheet.png").write_bytes(b"p")
    (ghost / "story_beats.md").write_text("# Beats\nThe light goes out.\n", encoding="utf-8")
    from services import song_names
    for not_songs in (*(n.title() for n in sorted(song_names.NOT_SONG_FOLDERS)), "finished_music_videos"):
        (v / not_songs).mkdir()
    (v / "finished_music_videos" / "Brass Band Parade.mp3").write_bytes(b"finished")
    (v / "loose_video.mp4").write_bytes(b"v")
    return v


def test_the_same_song_in_its_folder_and_in_music_is_one_row_with_the_folder_first(house):
    v = _song_videos(house)
    found = hands.song_find(limit=40)
    brass = [s for s in found["songs"] if hands._norm_title(s["title"]) == "brass band parade"]
    assert len(brass) == 1
    brass = brass[0]
    assert brass["where"] == "song folder" and brass["audio"] == str(v / "BRASS_band_parade" / "Brass Band Parade.mp3")
    assert brass["folder"] == str(v / "BRASS_band_parade") and brass["lyrics_in_folder"].endswith("brass_band_parade.md")
    assert brass["also_at"] == [{"audio": str(house / "Music" / "Brass Band Parade.mp3"), "where": "music",
                                 "same_file": True}]
    assert brass["clips"] == 2 and brass["references"]["count"] == 0
    assert brass["lyrics_files"][0] == brass["lyrics_in_folder"]
    audio, title = hands._resolve_song("brass band parade")       # not "matches 2 songs"
    assert audio == v / "BRASS_band_parade" / "Brass Band Parade.mp3" and title == "Brass Band Parade"
    assert not any("finished" in s["audio"] for s in found["songs"])


def test_a_folder_with_no_audio_pairs_with_the_song_in_music_by_its_title(house):
    v = _song_videos(house)
    kite = hands.song_find("kite weather")["songs"][0]
    assert kite["where"] == "music" and kite["folder"] == str(v / "Kite_Weather")
    assert kite["lyrics_in_folder"].endswith("Kite_Weather.md")
    job = hands.prepare_plan("claude", "kite weather")
    assert job["lyrics_from"] == str(v / "Kite_Weather" / "Kite_Weather.md")


def test_a_song_folders_lyrics_come_before_the_sidecar_and_the_shelf(house):
    v = _song_videos(house)
    (house / "Music" / "Kite Weather.md").write_text(SHEET, encoding="utf-8")
    (house / "Shelf" / "Atlas" / "2025-03-02_kite-weather_canvas1.md").write_text(SHEET, encoding="utf-8")
    assert hands.prepare_plan("claude", "kite weather")["lyrics_from"].endswith("Kite_Weather.md")
    assert hands.prepare_plan("claude", "kite weather", lyrics=SHEET)["lyrics_from"] == "passed in"
    (v / "Kite_Weather" / "Kite_Weather.md").write_text("   \n", encoding="utf-8")   # empty: doesn't count
    assert hands.prepare_plan("claude", "kite weather")["lyrics_from"] == str(house / "Music" / "Kite Weather.md")


def test_story_beats_and_references_are_never_lyrics_and_other_names_are(house):
    v = _song_videos(house)
    ghost = v / "Harbour_Ghost"
    assert hands.lyrics_in_folder(ghost, "Harbour Ghost") is None
    (ghost / "references" / "Harbour_Ghost.md").write_text(LYRIC_WORDS, encoding="utf-8")   # inside references\
    assert hands.lyrics_in_folder(ghost, "Harbour Ghost") is None
    (ghost / "my lyrics.txt").write_text(LYRIC_WORDS, encoding="utf-8")
    assert hands.lyrics_in_folder(ghost, "Harbour Ghost").name == "my lyrics.txt"
    (ghost / "lyrics.md").write_text(LYRIC_WORDS, encoding="utf-8")
    assert hands.lyrics_in_folder(ghost, "Harbour Ghost").name == "lyrics.md"
    (ghost / "harbour-ghost.md").write_text(LYRIC_WORDS, encoding="utf-8")
    assert hands.lyrics_in_folder(ghost, "Harbour Ghost").name == "harbour-ghost.md"


def test_a_short_title_never_claims_a_longer_songs_folder(house):
    v = _song_videos(house)
    (house / "Music" / "Kite.mp3").write_bytes(b"short kite" * 9)
    assert hands.home_folder(house / "Music" / "Kite.mp3", "Kite") is None
    assert hands.home_folder(house / "Music" / "Kite Weather.mp3", "Kite Weather") == v / "Kite_Weather"
    assert hands._norm_title("BRASS_band_parade") == hands._norm_title("Brass Band Parade") == hands._norm_title("brass-band-parade")
    kite = next(s for s in hands.song_find(limit=40)["songs"] if s["title"] == "Kite")
    assert kite["folder"] == "" and kite["lyrics_in_folder"] == ""


def test_a_folder_waiting_for_its_song_is_listed_apart_and_not_songs_folders_are_left_out(house):
    v = _song_videos(house)
    found = hands.song_find(limit=40)
    assert [w["title"] for w in found["folders_waiting"]] == ["Harbour Ghost"]
    assert found["folders_waiting"][0]["references"] == 1 and found["folders_waiting"][0]["lyrics_in_folder"] == ""
    assert not any("Harbour" in s["title"] for s in found["songs"])
    names = {d.name for d in hands.song_folders()}
    assert names == {"BRASS_band_parade", "Kite_Weather", "Paper-Lanterns", "Harbour_Ghost"}


def test_key_frames_with_their_time_in_the_name_are_read_in_time_order(house):
    v = _song_videos(house)
    frames = hands.key_frame_times(v / "Paper-Lanterns")
    assert [f["seconds"] for f in frames] == [0, 42, 85]
    assert frames[1]["label"] == "lead lights a lantern" and frames[2]["path"].endswith("17_1-25_PAPER_LANTERNS_crowd.png")
    assert hands.key_frame_times(v / "Paper-Lanterns" / "key_frames") == frames
    assert hands.key_frame_times(v / "BRASS_band_parade") == []
    piece = hands.song_find("paper")["songs"][0]
    assert piece["where"] == "song folder" and piece["audio"].endswith(r"references\song\Paper Lanterns.mp3")
    assert piece["key_frames"] == {"count": 4, "timed": True, "timed_count": 3}
    assert piece["references"]["count"] == 1 and piece["clips"] == 1


def test_the_folder_copy_still_finds_the_suno_stems_beside_the_music_copy(house):
    _song_videos(house)
    stems = house / "Music" / "Paper Lanterns Stems"
    stems.mkdir()
    (stems / "0 Lead Vocal.mp3").write_bytes(b"v")
    assert hands.song_find("paper")["songs"][0]["stems"]["lead_vocal"].endswith("0 Lead Vocal.mp3")


def test_song_folder_says_what_is_there_and_what_is_missing(house):
    v = _song_videos(house)
    piece = hands.song_folder("rowan", "paper lanterns")
    assert piece["folder"] == str(v / "Paper-Lanterns") and "the song" in piece["has"] and "lyrics" in piece["has"]
    assert "1 reference" in piece["has"] and any("3 with their time" in h for h in piece["has"])
    assert piece["says"].startswith("has: the song, lyrics, 1 reference")
    assert piece["key_frame_shots"]["first"][0] == {"start": 0, "end": 42.0, "label": "establishing",
                                                    "clip": str(v / "Paper-Lanterns" / "key_frames" / "00_0-00_establishing.png")}
    with patch.object(hands, "_seconds", lambda p: 200.0):
        every = hands.song_folder("rowan", "paper lanterns", shots=True)["key_frame_shots"]["list"]
    assert [(s["start"], s.get("end")) for s in every] == [(0, 42.0), (42, 85.0), (85, 200.0)]
    kite = hands.song_folder("claude", "Kite Weather")
    assert kite["has"][0].startswith("the song (it lives outside the folder") and "references" in kite["missing"]
    ghost = hands.song_folder("claude", "Harbour_Ghost")
    assert ghost["missing"] == ["the song", "lyrics"] and "story_beats.md" in ghost["says"]
    assert "waiting for its song" in ghost["says"]


def test_song_folder_makes_a_folder_only_when_asked_and_never_touches_an_existing_one(house):
    v = _song_videos(house)
    before = sorted(str(p) for p in v.rglob("*"))
    plan = hands.song_folder("claude", "morning tide")
    assert plan["folder"] == "" and plan["would_make"] == str(v / "Morning_Tide")
    assert sorted(str(p) for p in v.rglob("*")) == before                # nothing made without make=true
    made = hands.song_folder("claude", "morning tide", make=True)
    assert made["made"] is True and (v / "Morning_Tide" / "references").is_dir()
    assert list((v / "Morning_Tide").rglob("*")) == [v / "Morning_Tide" / "references"]
    again = hands.song_folder("claude", "morning tide", make=True)
    assert again["made"] is False and again["folder"] == str(v / "Morning_Tide")
    hands.song_folder("claude", "brass band parade", make=True)            # already exists: nothing made
    assert sorted(str(p) for p in v.rglob("*")) == sorted(before + [str(v / "Morning_Tide"),
                                                                    str(v / "Morning_Tide" / "references")])
    with pytest.raises(hands.StudioRefused):
        hands.song_folder("mallory", "morning tide")


# ── the ear as a witness, never an author ──

GAPS = [{"from": 64.2, "to": 73.8, "seconds": 9.6}, {"from": 148.2, "to": 169.4, "seconds": 21.2}]


def _gappy(house, gaps=GAPS):
    v = _song_videos(house)
    cache = _timed(house, words=LYRIC_WORDS, song="Kite Weather.mp3")
    (cache / "song.check.json").write_text(json.dumps({"unsheeted": gaps}), encoding="utf-8")
    return v, cache


def _lyric_files_now(house, cache):
    files = [p for p in (cache.iterdir()) if p.name in ("lyrics.txt", "lyrics_sung.txt", "lyrics_source.txt")]
    files += [p for p in (house / "Videos").rglob("*.md")] + [p for p in (house / "Music").glob("*.md")]
    return {str(p): p.read_bytes() for p in files}


def test_hearing_the_gaps_spends_nothing_unless_asked_and_says_the_cost(house):
    _gappy(house)

    async def never(*a):
        raise AssertionError("the ear was called without spend_ok")
    plan = asyncio.run(hands.song_hear_gaps("claude", "kite weather", _hear=never))
    assert plan["spent"] is False and [r["clock"] for r in plan["unsheeted"]] == ["1:04 to 1:14", "2:28 to 2:49"]
    assert plan["seconds"] == 30.8 and 1.5 < plan["cost_cents"] < 1.7 and "Nothing was spent" in plan["says"]
    assert "song_hear_gaps" in hands._unsheeted_sentence(GAPS) and "Ask the owner for the" in hands._unsheeted_sentence(GAPS)


def test_what_the_ear_heard_is_a_labelled_hint_and_never_becomes_lyrics(house):
    v, cache = _gappy(house)
    audio, title = hands._resolve_song("kite weather")
    lyrics_before = hands._gather_lyrics(audio, title, "", "")
    files_before = _lyric_files_now(house, cache)
    clip = house / "clip.mp3"
    clip.write_bytes(b"c")
    heard_clips = []

    async def ear(maker, path):
        heard_clips.append(path)
        return "la la something boats"
    with patch.object(hands, "_cut_gap", lambda c, m, r: clip):
        out = asyncio.run(hands.song_hear_gaps("claude", "kite weather", spend_ok=True, which="1", _hear=ear))
    assert out["spent"] is True and len(out["heard"]) == 1 and heard_clips == [clip]
    row = out["heard"][0]
    assert row["clock"] == "1:04 to 1:14" and row["label"] == hands.HEARD_LABEL
    assert row["ear_heard"].startswith("(A hint for the owner, not lyrics.)")
    md = (cache / "song.heard.md").read_text(encoding="utf-8")
    assert "a hint for the owner, NOT lyrics" in md.splitlines()[0] and "la la something boats" in md
    assert hands._gather_lyrics(audio, title, "", "") == lyrics_before
    assert _lyric_files_now(house, cache) == files_before
    assert "la la" not in (cache / "lyrics.txt").read_text(encoding="utf-8")


def test_hearing_is_capped_by_count_and_by_minutes_and_says_what_was_left_out(house):
    many = [{"from": 10.0 * i, "to": 10.0 * i + 8.0, "seconds": 8.0} for i in range(1, 9)]
    _gappy(house, many)
    plan = hands.hear_gaps_plan("claude", "kite weather")
    assert len(plan["would_hear"]) == 6 and [r["n"] for r in plan["left_out"]] == [7, 8]
    _gappy_long = [{"from": 0.0, "to": 100.0, "seconds": 100.0}, {"from": 120.0, "to": 220.0, "seconds": 100.0}]
    (Path(plan["cache"]) / "song.check.json").write_text(json.dumps({"unsheeted": _gappy_long}), encoding="utf-8")
    plan = hands.hear_gaps_plan("claude", "kite weather")
    assert [r["n"] for r in plan["would_hear"]] == [1] and "minutes" in plan["left_out"][0]["why"]
    with pytest.raises(hands.StudioRefused, match="which="):
        hands.hear_gaps_plan("claude", "kite weather", which="9")


def test_the_ears_reply_is_read_down_to_its_own_words():
    reply = ("LISTENED: x.mp3 (0:10)\nNumbers (librosa): 90 BPM\nListening sheet: a.png\n\n"
             "── 1. 0:00–0:10 · -20 dB\nSoft voice, words like 'hold on'.\n\n"
             "[What this is: the words above come from a model]\nmore")
    assert hands._ear_words(reply) == "Soft voice, words like 'hold on'."


# ── looking and cutting ──

def test_look_times_reads_beats_every_and_seconds():
    assert hands.look_times("3, 6.5, 80", 60) == [3.0, 6.5]
    assert hands.look_times("every 20", 65) == [0.0, 20.0, 40.0, 60.0]
    assert len(hands.look_times("beats", 120)) == 12
    assert len(hands.look_times("every 1", 600)) == hands.SHEET_MAX_FRAMES
    with pytest.raises(hands.StudioRefused):
        hands.look_times("soon", 60)


def test_cut_commands_never_ask_to_overwrite(house):
    a, b, song = Path("a.mp4"), Path("b.mp4"), Path("s.mp3")
    out = Path("o.mp4")
    trim = hands.cut_command("trim", [a], {"start": 10, "end": 25}, out)
    assert trim[3:] == ["trim", "a.mp4", "-s", "10.0", "-e", "25.0", "--accurate", "-o", "o.mp4"]
    assert "--overwrite" not in trim
    assert hands.cut_command("swap_audio", [a, song], {"mix": True}, out)[3:6] == ["add-audio", "a.mp4", "s.mp3"]
    assert hands.cut_command("merge", [a, b], {"transition": "fade"}, out)[-4:] == ["-t", "fade", "-o", "o.mp4"]
    for bad in (("trim", [a], {}), ("merge", [a], {}), ("swap_audio", [song, a], {}),
                ("fade", [a], {}), ("merge", [a, b], {"transition": "spin"})):
        with pytest.raises(hands.StudioRefused):
            hands.cut_command(bad[0], bad[1], bad[2], out)


def test_frames_command_finds_the_pattern_and_first_number(house):
    frames = house / "frames"
    frames.mkdir()
    for n in (60, 61, 62):
        (frames / f"{n:05d}.jpg").write_bytes(b"f")
    cmd = hands.frames_command(frames, {"fps": 24}, Path("o.mp4"))
    assert cmd[cmd.index("-start_number") + 1] == "60" and cmd[cmd.index("-framerate") + 1] == "24"
    assert cmd[cmd.index("-i") + 1].endswith("%05d.jpg") and "-y" not in cmd


# ── publish ──

def _publish(house, **kw):
    sent = []
    reply = kw.pop("reply", {"content": [{"type": "text", "text": "sent"}], "isError": False})
    status = kw.pop("status", 200)

    async def gateway(identity, tool, arguments):
        sent.append((identity, tool, arguments))
        return reply

    async def check(url):
        return status

    args = dict(caption="for you", to=kw.pop("to", "dm"))
    args.update(kw)
    result = asyncio.run(hands.studio_publish("rowan", args.pop("path"), _gateway=gateway, _check=check, **args))
    return result, sent


def test_publish_copies_checks_the_link_then_sends_by_url(house):
    pic = house / "work.png"
    pic.write_bytes(b"png")
    with patch("config.ALLOWED_DISCORD_USER_IDS", [42]):
        result, sent = _publish(house, path=str(pic), name="a ticket")
    dest = Path(result["path"])
    assert dest.parent == house / "data" / "images" and dest.name.startswith("rowan_") and dest.is_file()
    assert result["sent"] is True and result["url"] == "https://anam.example/api/images/file/" + dest.name
    who, tool, arguments = sent[0]
    assert (who, tool) == ("Rowan", "discord_send_dm_file")
    assert arguments["file_url"] == result["url"] and arguments["user_id"] == "42"


def test_publish_sends_nothing_when_the_link_is_dead_or_discord_says_no(house):
    pic = house / "work.png"
    pic.write_bytes(b"png")
    with patch("config.ALLOWED_DISCORD_USER_IDS", [42]):
        with pytest.raises(hands.StudioRefused, match="answered 404"):
            _publish(house, path=str(pic), status=404)
        with pytest.raises(hands.StudioRefused, match="did not confirm"):
            _publish(house, path=str(pic), reply={"content": [{"type": "text", "text": "no file"}], "isError": True})


def test_publish_refuses_private_doors_and_things_that_are_not_media(house):
    secret = house / "private" / "page.png"
    secret.write_bytes(b"png")
    with pytest.raises(hands.StudioRefused, match="private doors"):
        hands.publish_plan("rowan", str(secret))
    note = house / "note.txt"
    note.write_text("x", encoding="utf-8")
    with pytest.raises(hands.StudioRefused, match="pictures, videos and audio"):
        hands.publish_plan("rowan", str(note))


def test_published_names_carry_twelve_random_hex_so_they_cannot_be_guessed(house, voice):
    # The file routes need no login, so <maker>_<date>_<slug> alone would be guessable.
    pic = house / "work.png"
    pic.write_bytes(b"png")
    take = house / "take.mp3"
    take.write_bytes(MP3)
    a = Path(hands.publish_plan("rowan", str(pic), name="hand on it")["dest"]).stem
    b = Path(hands.publish_plan("rowan", str(pic), name="hand on it")["dest"]).stem
    assert re.fullmatch(r"rowan_\d{8}_[0-9a-f]{12}_hand_on_it", a) and a != b
    sound = Path(hands.publish_plan("rowan", str(take), name="reader chapter")["dest"]).stem
    assert re.fullmatch(r"rowan-\d{8}-[0-9a-f]{12}-reader-chapter", sound)


def test_phone_pictures_are_private_doors(tmp_path, monkeypatch):
    # The Pictures folder is readable, but the personal photo folders listed in
    # ANAM_PRIVATE_PICTURES never go out to a public link. Only folder names are used here.
    pictures = tmp_path / "Pictures"
    phone, snaps = pictures / "phone_camera", pictures / "phone_snaps"
    monkeypatch.setenv("ANAM_PRIVATE_PICTURES", os.pathsep.join([str(phone), str(snaps)]))
    assert hands._private_pictures() == [phone, snaps]
    roots = hands._private_roots()
    for folder in (phone, snaps):
        assert folder in roots
    assert pictures / "wallpapers" not in roots
    monkeypatch.delenv("ANAM_PRIVATE_PICTURES")
    assert hands._private_pictures() == []          # nothing is private by name until it is listed


def test_a_big_video_goes_as_its_link(house):
    film = house / "film.mp4"
    film.write_bytes(b"0" * 64)
    with patch("config.ALLOWED_DISCORD_USER_IDS", [42]), patch.object(hands, "DISCORD_ATTACH_LIMIT", 10):
        result, sent = _publish(house, path=str(film), to="123456789012345678")
    assert result["sent_as"].startswith("link") and sent[0][1] == "discord_send_message"
    assert result["url"] in sent[0][2]["content"] and sent[0][2]["channel_id"] == "123456789012345678"


# ── publish: audio ──

MP3 = b"ID3" + b"\x00" * 2045


@pytest.fixture
def voice(house):
    folder = house / "data" / "voice"
    folder.mkdir(parents=True)
    with patch.object(hands, "_voice_dir", lambda: folder):
        yield folder


def test_audio_goes_out_by_the_voice_route_under_a_name_the_route_keeps(house, voice):
    mix = house / "work" / "rowan" / "drama" / "tide" / "tide_scene.mp3"
    mix.parent.mkdir(parents=True)
    mix.write_bytes(MP3)
    with patch("config.ALLOWED_DISCORD_USER_IDS", [42]):
        result, sent = _publish(house, path=str(mix), name="Tide Coming In")
    dest = Path(result["path"])
    assert dest.parent == voice and dest.suffix == ".mp3" and dest.read_bytes() == MP3
    assert dest.stem.startswith("rowan-") and dest.stem.endswith("-tide-coming-in")
    assert "_" not in dest.stem      # api/voice.py keeps only letters, digits and '-'
    assert result["url"] == "https://anam.example/api/voice/file/" + dest.stem and result["kind"] == "audio"
    assert sent[0][1] == "discord_send_dm_file" and sent[0][2]["file_name"] == dest.name
    assert "data/voice" in result["note"] and mix.read_bytes() == MP3


def test_a_wav_is_made_into_an_mp3_because_the_route_serves_mp3_only(house, voice):
    take = house / "take.wav"
    take.write_bytes(b"RIFF" + b"\x00" * 4 + b"WAVE" + b"\x00" * 100)
    made = []

    def convert(src, dest):
        made.append(src)
        dest.write_bytes(MP3)
    sent = []

    async def gateway(identity, tool, arguments):
        sent.append(tool)
        return {"content": [], "isError": False}

    async def ok(url):
        return 200
    result = asyncio.run(hands.studio_publish("rowan", str(take), _gateway=gateway, _check=ok, _convert=convert))
    assert made == [take] and Path(result["path"]).suffix == ".mp3" and "mp3 only" in result["note"]
    assert result["sent"] is False and sent == []


def test_the_owners_own_sound_and_the_ears_hints_are_never_published(house, voice):
    song = house / "Music" / "Paper Lanterns.mp3"
    song.write_bytes(MP3)
    stem = house / "songs" / "paper-abc" / "vocals.mp3"
    stem.parent.mkdir(parents=True)
    stem.write_bytes(MP3)
    heard = house / "work" / "song.heard.mp3"
    heard.parent.mkdir(parents=True, exist_ok=True)
    heard.write_bytes(MP3)
    secret = house / "private" / "memo.mp3"
    secret.write_bytes(MP3)
    for p in (song, stem, heard):
        with pytest.raises(hands.StudioRefused, match="the owner's, not yours"):
            hands.publish_plan("rowan", str(p))
    with pytest.raises(hands.StudioRefused, match="private doors"):
        hands.publish_plan("rowan", str(secret))
    memo_dir = house / "memos"
    memo_dir.mkdir()
    (memo_dir / "memo.mp3").write_bytes(MP3)
    with patch("config.AUDIO_DIR", memo_dir), pytest.raises(hands.StudioRefused, match="voice memos"):
        hands.publish_plan("rowan", str(memo_dir / "memo.mp3"))


def test_an_mp3_that_would_not_play_is_refused_before_anything_is_copied(house, voice):
    bad = house / "bad.mp3"
    bad.write_bytes(b"<html>" + b"x" * 2000)
    with pytest.raises(hands.StudioRefused, match="doesn't start like an mp3"):
        hands.publish_plan("rowan", str(bad))
    assert list(voice.iterdir()) == []


def test_audio_is_remembered_only_with_a_real_transcript(house, voice):
    take = house / "take.mp3"
    take.write_bytes(MP3)
    result, sent = _publish(house, path=str(take), to="", remember=True)
    assert result["remembered"].startswith("not stored") and sent == []
    result, sent = _publish(house, path=str(take), to="", remember=True, name="second",
                            transcript="Here is the second take.")
    assert result["remembered"] is True
    tool, arguments = sent[0][1], sent[0][2]
    assert tool == "mind_store_audio" and arguments["transcript"] == "Here is the second take."
    assert arguments["path"] == result["url"] and arguments["description"] == "for you"


def test_audio_too_big_to_attach_goes_as_its_link_and_never_overwrites(house, voice):
    take = house / "take.mp3"
    take.write_bytes(MP3)
    with patch("config.ALLOWED_DISCORD_USER_IDS", [42]), patch.object(hands, "DISCORD_ATTACH_LIMIT", 10):
        first, sent = _publish(house, path=str(take), name="same")
        second, _ = _publish(house, path=str(take), name="same")
    assert sent[0][1] == "discord_send_dm" and first["url"] in sent[0][2]["content"]
    assert first["path"] != second["path"] and Path(first["path"]).is_file() and Path(second["path"]).is_file()


# ── media_save ──

import httpx  # noqa: E402

SECRET = "ex=6a1b&is=6a19&hm=deadbeefcafe0123456789"
PUBLIC_IP = ["93.184.216.34"]


def _save(url, handler, **kw):
    resolve = kw.pop("resolve", lambda host: PUBLIC_IP)
    return asyncio.run(hands.media_save("rowan", url, _transport=httpx.MockTransport(handler),
                                        _resolve=resolve, **kw))


def _serves(body, ctype="audio/mpeg", status=200, headers=None):
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(status, content=body, headers={"content-type": ctype, **(headers or {})})
    return handler, seen


def test_media_save_keeps_a_worker_take_in_the_saved_folder(house, monkeypatch):
    handler, seen = _serves(MP3)
    worker = "tts.example.com"                    # a text-to-speech worker named in ANAM_TTS_WORKER_HOST
    monkeypatch.setenv("ANAM_TTS_WORKER_HOST", worker)
    assert worker in hands._save_hosts() and worker not in hands.SAVE_HOSTS
    result = _save(f"https://{worker}/audio/0f8a2c1e-7b3d-4e5f-9a6b-1c2d3e4f5a6b.mp3", handler,
                   name="table read part 1")
    dest = Path(result["path"])
    assert dest.parent == house / "work" / "rowan" / "saved" and dest.name == "table_read_part_1.mp3"
    assert dest.read_bytes() == MP3 and result["kind"] == "audio" and result["bytes"] == len(MP3)
    assert result["seconds"] == 30.0 and "drama_mix" in result["next_step"]
    assert "0f8a2c1e" not in json.dumps(result)      # the worker's key IS the capability
    assert not list(dest.parent.glob(".saving-*"))


def test_media_save_fetches_only_from_the_allowed_hosts(house):
    handler, seen = _serves(MP3)
    for bad in ("http://cdn.discordapp.com/a/x.mp3", "https://evil.example/x.mp3",
                "https://cdn.discordapp.com.evil.example/x.mp3", "https://evilcdn.discordapp.com/x.mp3",
                "https://cdn.discordapp.com@evil.example/x.mp3", "https://user:pw@cdn.discordapp.com/x.mp3",
                "https://127.0.0.1/x.mp3", "https://[::1]/x.mp3", "https://localhost/x.mp3",
                "https://cdn.discordapp.com:8443/x.mp3", "file:///C:/Windows/win.ini", ""):
        with pytest.raises(hands.StudioRefused):
            _save(bad, handler)
    assert seen == []
    with pytest.raises(hands.StudioRefused, match="cdn.discordapp.com"):
        _save("https://evil.example/x.mp3", handler)
    for good in ("https://cdn.discordapp.com/attachments/1/2/clip.mp3", "https://media.discordapp.net/a/b.mp3",
                 "https://anam.example/api/voice/file/x", "https://elevenlabsusercontent.com/database/x.mp3",
                 "https://CDN.DiscordApp.com./attachments/1/2/upper.mp3"):
        assert _save(good, handler)["ok"]


def test_a_redirect_off_the_list_is_refused_and_one_on_it_is_followed(house):
    def off(request):
        return httpx.Response(302, headers={"location": "https://evil.example/steal.mp3"})
    with pytest.raises(hands.StudioRefused, match="sent me on"):
        _save("https://cdn.discordapp.com/attachments/1/2/a.mp3", off)

    def to_local(request):
        return httpx.Response(302, headers={"location": "https://127.0.0.1/a.mp3"})
    with pytest.raises(hands.StudioRefused, match="IP address"):
        _save("https://cdn.discordapp.com/attachments/1/2/a.mp3", to_local)
    hops = []

    def on(request):
        hops.append(request.url.host)
        if request.url.host == "cdn.discordapp.com":
            return httpx.Response(301, headers={"location": "https://media.discordapp.net/a/b.mp3"})
        return httpx.Response(200, content=MP3)
    assert _save("https://cdn.discordapp.com/attachments/1/2/a.mp3", on)["ok"] and hops == [
        "cdn.discordapp.com", "media.discordapp.net"]

    def loop(request):
        return httpx.Response(302, headers={"location": str(request.url)})
    with pytest.raises(hands.StudioRefused, match="redirected more than"):
        _save("https://cdn.discordapp.com/attachments/1/2/a.mp3", loop)


def test_a_host_that_resolves_to_a_private_or_local_address_is_refused(house):
    handler, seen = _serves(MP3)
    for addr in ("127.0.0.1", "10.0.0.5", "192.168.1.20", "169.254.169.254", "::1", "fd00::1",
                 "::ffff:127.0.0.1", "100.64.0.1"):
        fake = [(None, None, None, "", (addr, 443))]
        with patch("socket.getaddrinfo", lambda *a, **k: fake), \
                pytest.raises(hands.StudioRefused, match="private or local"):
            _save("https://cdn.discordapp.com/attachments/1/2/a.mp3", handler, resolve=hands._resolve_public)
    assert seen == []


def test_the_size_cap_holds_by_header_and_while_streaming(house):
    big, _ = _serves(MP3, headers={"content-length": str(300 * 1024 * 1024)})
    with pytest.raises(hands.StudioRefused, match="up to 200 MB"):
        _save("https://cdn.discordapp.com/attachments/1/2/a.mp3", big)

    def stream(request):
        async def chunks():
            yield MP3
            for _ in range(10):
                yield b"\x00" * 4096
        return httpx.Response(200, content=chunks(), headers={"content-type": "audio/mpeg"})
    with patch.object(hands, "SAVE_MAX_BYTES", 8000), pytest.raises(hands.StudioRefused, match="ran past"):
        _save("https://cdn.discordapp.com/attachments/1/2/a.mp3", stream)
    assert not list((house / "work" / "rowan" / "saved").iterdir())


def test_only_real_media_is_kept_whatever_the_server_calls_it(house):
    for body, ctype in ((b"<!doctype html><html><body>login</body></html>", "audio/mpeg"),
                        (b"PK\x03\x04" + b"\x00" * 60, "application/octet-stream"),
                        (b"MZ\x90\x00" + b"\x00" * 60, "audio/mpeg"),
                        (b"#!/bin/sh\nrm -rf /\n" + b" " * 40, "audio/mpeg"),
                        (MP3, "text/html")):
        handler, _ = _serves(body, ctype)
        with pytest.raises(hands.StudioRefused, match="sound, film or picture"):
            _save("https://cdn.discordapp.com/attachments/1/2/a.mp3", handler)
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40
    handler, _ = _serves(png, "application/octet-stream")
    result = _save("https://cdn.discordapp.com/attachments/1/2/a_drawing.bin", handler)
    assert result["kind"] == "picture" and result["path"].endswith("a_drawing.png") and "seconds" not in result
    assert "look(" in result["next_step"]
    with pytest.raises(hands.StudioRefused, match="asked for audio"):
        _save("https://cdn.discordapp.com/attachments/1/2/a_drawing.bin", handler, kind="audio")
    mp4 = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 40
    handler, _ = _serves(mp4, "video/mp4")
    assert _save("https://cdn.discordapp.com/attachments/1/2/clip.mp4", handler)["kind"] == "video"


def test_the_query_string_never_shows_in_a_result_or_an_error(house):
    url = "https://cdn.discordapp.com/attachments/1/2/voice-message.ogg?" + SECRET
    ogg = b"OggS" + b"\x00" * 60
    handler, seen = _serves(ogg, "audio/ogg")
    result = _save(url, handler)
    assert seen and SECRET in seen[0]         # the signed link is still what was fetched
    assert "hm=" not in json.dumps(result) and result["path"].endswith("voice_message.ogg")
    assert result["from"] == "cdn.discordapp.com (voice-message.ogg)"
    for handler in (_serves(b"", status=404)[0], _serves(b"<html>" + b" " * 40, "audio/ogg")[0],
                    lambda r: httpx.Response(302, headers={"location": "https://evil.example/x?" + SECRET})):
        with pytest.raises(hands.StudioRefused) as caught:
            _save(url, handler)
        assert "hm=" not in str(caught.value) and "deadbeef" not in str(caught.value)

    def broken(request):
        raise httpx.ConnectError("boom " + str(request.url), request=request)
    with pytest.raises(hands.StudioRefused) as caught:
        _save(url, broken)
    assert "hm=" not in str(caught.value) and "ConnectError" in str(caught.value)


def test_media_save_never_overwrites(house):
    handler, _ = _serves(MP3)
    first = _save("https://cdn.discordapp.com/attachments/1/2/take.mp3", handler)
    Path(first["path"]).write_bytes(MP3 + b"mine")
    second = _save("https://cdn.discordapp.com/attachments/1/2/take.mp3", handler)
    assert first["path"] != second["path"] and second["path"].endswith("take_2.mp3")
    assert Path(first["path"]).read_bytes() == MP3 + b"mine"


# ── fixes from a usability pass ──

def _hf_project(house, name="hf-stroll"):
    proj = house / "data" / "films" / name
    proj.mkdir(parents=True)
    (proj / "hyperframes.json").write_text("{}", encoding="utf-8")
    (proj / "index.html").write_text(
        '<div data-composition-id="main" data-duration="10"></div>', encoding="utf-8")
    return proj


def _fake_snapshot(sheet_names, returncode=0, stderr=""):
    import subprocess
    from PIL import Image

    def run(cmd, timeout=120, cwd=None):
        snaps = Path(cwd) / "snapshots"
        snaps.mkdir(exist_ok=True)
        for i, n in enumerate(sheet_names):
            Image.new("RGB", (40, 20 + 10 * i), (200, 10 * i, 0)).save(snaps / n, "JPEG")
        return subprocess.CompletedProcess(cmd, returncode, stdout="", stderr=stderr)
    return run


def test_film_look_on_a_project_takes_numbered_contact_sheets(house):
    from PIL import Image
    import io as _io
    _hf_project(house)
    with patch.object(hands, "_run", _fake_snapshot(["contact-sheet-1.jpg", "contact-sheet-2.jpg"])):
        text, data, mime = hands.film_look("claude", "hf-stroll")
    im = Image.open(_io.BytesIO(data))
    assert mime == "image/jpeg" and im.size == (40, 20 + 30)     # both sheets, one under the other
    assert "2 contact sheets" in text


def test_film_look_never_lets_hyperframes_describe_frames_to_a_vision_api(house):
    _hf_project(house)
    seen = []
    fake = _fake_snapshot(["contact-sheet.jpg"])

    def run(cmd, timeout=120, cwd=None):
        seen.append(cmd)
        return fake(cmd, timeout, cwd)
    with patch.object(hands, "_run", run):
        hands.film_look("claude", "hf-stroll")
    cmd = seen[0]
    assert cmd[1] == "snapshot" and cmd[cmd.index("--describe") + 1] == "false"


def test_film_look_on_a_project_still_takes_a_single_sheet(house):
    _hf_project(house)
    with patch.object(hands, "_run", _fake_snapshot(["contact-sheet.jpg"])):
        text, data, mime = hands.film_look("claude", "hf-stroll")
    assert data[:2] == b"\xff\xd8" and "contact sheets" not in text


def test_film_look_failure_quotes_the_real_error_not_the_gpu_probe(house):
    _hf_project(house)
    # the log's last line can be the GPU probe, which says nothing about the failure
    err = "snapshot: composition main has no frames\n[hyperframes] browserGpuMode=software (probe)\n"
    with patch.object(hands, "_run", _fake_snapshot([], returncode=1, stderr=err)):
        with pytest.raises(hands.StudioRefused) as caught:
            hands.film_look("claude", "hf-stroll")
    assert "no frames" in str(caught.value) and "browserGpuMode" not in str(caught.value)


def test_film_look_ignores_a_stale_sheet_from_an_earlier_snapshot(house):
    import time as _time
    proj = _hf_project(house)
    (proj / "snapshots").mkdir()
    old = proj / "snapshots" / "contact-sheet.jpg"
    old.write_bytes(b"\xff\xd8old")
    os.utime(old, (_time.time() - 3600, _time.time() - 3600))
    with patch.object(hands, "_run", _fake_snapshot([], returncode=1, stderr="Error: boom")):
        with pytest.raises(hands.StudioRefused):
            hands.film_look("claude", "hf-stroll")


def test_key_frames_sharing_a_time_keep_the_later_one_and_say_which_was_dropped(house):
    v = _song_videos(house)
    (v / "Paper-Lanterns" / "key_frames" / "03_0-00_opening_title.png").write_bytes(b"k")   # also 0:00
    with patch.object(hands, "_seconds", lambda p: 200.0):
        got = hands.song_folder("rowan", "paper lanterns", shots=True)["key_frame_shots"]
    starts = [s["start"] for s in got["list"]]
    assert starts == [0, 42, 85] and got["list"][0]["clip"].endswith("03_0-00_opening_title.png")
    assert got["list"][0]["end"] == 42.0
    assert len(got["skipped"]) == 1 and got["skipped"][0]["clip"].endswith("00_0-00_establishing.png")
    assert "both stamped 0:00" in got["skipped"][0]["reason"]
    # spans take turns, so the assembler's overlap check has nothing to refuse
    for a, b in zip(got["list"], got["list"][1:]):
        assert a["end"] <= b["start"]


def test_a_title_that_matches_nothing_is_not_offered_a_folder_as_if_it_were_real(house):
    v = _song_videos(house)
    miss = hands.song_folder("claude", "paper lanterms")
    assert miss["found"] is False and "would_make" not in miss
    assert miss["says"].startswith("No song or song folder matches 'paper lanterms'.")
    assert "Paper Lanterns" in miss["did_you_mean"] and "Only for a NEW song" in miss["says"]
    assert not (v / "paper_lanterms").exists()


def test_the_timing_line_says_song_prepare_will_do_it_now_when_lyrics_are_there(house):
    _song_videos(house)
    piece = hands.song_folder("rowan", "paper lanterns")            # lyrics in the folder, not timed
    assert "the timing: song_prepare(song) will do it now" in piece["missing"]
    dream = hands.song_folder("rowan", "morning tide")
    assert dream["folder"] == ""                                        # no folder: no timing line to judge


def test_song_find_states_the_lyrics_order_once(house):
    _song_videos(house)
    step = hands.song_find("paper")["next_step"]
    assert "used first" not in step and "before anything else" not in step
    assert step.index("lyrics= passed in") < step.index("lyrics_in_folder") < step.index("lyrics_beside")         < step.index("last timed with") < step.index("shelf") < step.index("ask the owner")


# ── argument checks and forgiving option words ──

def test_publish_checks_every_argument_before_anything_is_copied(house):
    pic = house / "work.png"
    pic.write_bytes(b"png")
    images = house / "data" / "images"
    with patch("config.ALLOWED_DISCORD_USER_IDS", [42]):
        with pytest.raises(hands.StudioRefused, match="to should be.*Nothing was published"):
            _publish(house, path=str(pic), to="the neighbours")
        with patch.object(hands, "PUBLIC_BASE_URL", ""):
            with pytest.raises(hands.StudioRefused, match="ANAM_PUBLIC_URL"):
                _publish(house, path=str(pic), to="dm")
    with patch("config.ALLOWED_DISCORD_USER_IDS", []):
        with pytest.raises(hands.StudioRefused, match="Discord id isn't configured"):
            _publish(house, path=str(pic), to="dm")
    assert list(images.iterdir()) == []                 # not one copy reached the public folder
    with patch("config.ALLOWED_DISCORD_USER_IDS", [42]):
        result, sent = _publish(house, path=str(pic), to=" DM ")
    assert result["sent"] is True and len(list(images.iterdir())) == 1


def test_words_check_refuses_a_wrong_kind_before_it_makes_a_folder(house):
    scratch = house / "work" / "claude" / "words"
    with pytest.raises(hands.StudioRefused, match="kind should be"):
        hands.words_check("claude", "river shiver", "sing")
    with pytest.raises(hands.StudioRefused, match="exactly two words"):
        hands.words_check("claude", "river shiver quiver", "rhyme")
    assert not scratch.exists() and not (house / "work" / "claude").exists()


def test_option_words_forgive_case_and_stray_spaces_the_same_way_everywhere(house):
    from services import studio_picture as pic
    assert hands.plain_word(" Kinetic ") == "kinetic" and hands.plain_word("", "pills") == "pills"
    assert hands.check_look(" Kinetic ") == "kinetic" and hands.check_look(None) == "pills"
    with pytest.raises(hands.StudioRefused, match="look should be"):
        hands.check_look("sparkly")
    cmd = hands.cut_command("merge", [Path("a.mp4"), Path("b.mp4")], {"transition": " Dissolve "}, Path("o.mp4"))
    assert cmd[cmd.index("-t") + 1] == "dissolve"
    with pytest.raises(hands.StudioRefused, match="transition should be"):
        hands.cut_command("merge", [Path("a.mp4"), Path("b.mp4")], {"transition": "spin"}, Path("o.mp4"))
    _prepared(house)
    job = hands.lyric_video_plan("river", "morning tide", "Morning Tide", look="KINETIC", studio=" HyperFrames ",
                                 colors=" ", shape="Vertical", backdrop=" Bars")
    assert (job["look"], job["studio"], job["shape"], job["backdrop"]) == ("kinetic", "hyperframes", "vertical", "bars")

    def stop(*a, **k):
        raise RuntimeError("past the look check")
    with patch.object(hands, "_resolve_song", stop), pytest.raises(RuntimeError, match="past the look"):
        pic.music_video_assemble("claude", "song", "Title", [], look=" Pills ", _check=lambda p: None)


def test_a_hyphen_lyrics_sheet_beside_the_song_is_found_and_listed_once(house):
    song = house / "PackSongs" / "a-boat-named-maple.mp3"
    song.write_bytes(b"wake" * 60)
    sheet = house / "PackSongs" / "a-boat-named-maple-lyrics.md"
    sheet.write_text(SHEET, encoding="utf-8")
    assert hands.lyrics_beside(song) == sheet
    row = hands.song_find("a boat named maple")["songs"][0]
    assert row["lyrics_beside"] == str(sheet) and row["lyrics_files"].count(str(sheet)) == 1
    assert hands.prepare_plan("claude", "a boat named maple")["lyrics_from"] == str(sheet)


def _ear_cache(house, lines, voiced=((2.0, 8.0),), words=()):
    cache = hands.cache_dir(house / "Music" / "Morning Tide.mp3", "Morning Tide")
    (cache / "stems").mkdir(parents=True)
    vocal = _tiny_vocal(cache / "stems" / "voice.wav", list(voiced), seconds=30.0)
    (cache / "timing.json").write_text(json.dumps({"vocal": str(vocal), "word_timings": list(words)}), encoding="utf-8")
    (cache / "lyrics.txt").write_text(hands.clean_sheet(SHEET), encoding="utf-8")
    (cache / "song.lines.json").write_text(json.dumps(lines, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return cache


HELD = [_row("one two three four five six", 1.0, 3.0), _row("seven eight nine ten eleven twelve", 3.5, 5.5),
        _row("a b c d e f", 6.0, 8.0), _row("wait for me", 9.0, 25.0)]


def test_a_line_placed_by_ear_is_never_called_stretched_and_covers_its_span(house):
    words = [{"word": w, "start": 2.0 + i * 0.4, "end": 2.3 + i * 0.4} for i, w in enumerate("abcdefghijklmn")]
    cache = _ear_cache(house, HELD, voiced=[(2.0, 8.0), (9.0, 25.0)], words=words)
    report = hands.check_song(cache, fresh=True)
    assert [l["text"] for l in report["long_lines"]] == ["wait for me"]     # the aligner's guess: flagged
    assert report["unsheeted"] and report["unsheeted"][0]["from"] >= 7.5    # and its singing is bare
    placed = json.loads((cache / "song.lines.json").read_text(encoding="utf-8"))
    placed[3].pop("check", None)
    placed[3]["placed_by"] = "ear"                                          # the owner's ear placed it there
    (cache / "song.lines.json").write_text(json.dumps(placed, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    kept = (cache / "song.lines.json").read_bytes()
    report = hands.check_song(cache)
    assert report["long_lines"] == [] and report["unsheeted"] == [] and report["placed_by_ear"] == [4]
    assert report["lines_hand_tuned"] is True and (cache / "song.lines.json").read_bytes() == kept
    assert hands._hand_tuned(cache) is True
    summary = hands._prepared_summary(cache)
    assert "wait for me" not in summary["weak_lines"] and "ask" not in summary and summary["placed_by_ear"] == 1
    shown = hands.lines_for_props(placed, 30.0)[3]
    assert shown["end"] > 24.0                                              # shown as long as the ear placed it


def test_a_stretch_still_reported_carries_the_songs_own_note_about_it(house):
    cache = _ear_cache(house, HELD[:3], voiced=[(2.0, 8.0), (12.0, 26.0)],
                       words=[{"word": "a", "start": 2.0, "end": 7.9}])
    (cache / "song.tuned.md").write_text("# Notes on this take\n\nFrom the owner: 0:12 onward is quiet "
                                         "humming, no words. Leave it as it is.\n", encoding="utf-8")
    report = hands.check_song(cache, fresh=True)
    assert report["unsheeted"]                                             # the report stands
    ask = hands._prepared_summary(cache)["ask"]
    assert ask.startswith("There is singing from") and "quiet humming, no words" in ask
    (cache / "song.tuned.md").write_text("A note about 2:55 only.\n", encoding="utf-8")
    assert "already has a note" not in hands._prepared_summary(cache)["ask"]


# ── song_lines / song_line_set: place a line by ear ──

EAR_LINES = [_row("Lanterns swinging on the pier", 1.5, 3.4), _row("Carry me across the bay", 3.6, 5.2),
             _row("row on, row on, don't stop", 5.8, 8.6), _row("Every boat comes home tonight", 8.6, 21.0),
             _row("Carry me across the bay", 21.6, 25.0)]


def test_clock_times_are_read_the_ways_people_say_them():
    assert hands.parse_clock("3:03") == 183.0 and hands.parse_clock("3:03.5") == 183.5
    assert hands.parse_clock("03:03") == 183.0 and hands.parse_clock("183") == 183.0
    assert hands.parse_clock(183.5) == 183.5 and hands.parse_clock("1:02:03") == 3723.0
    assert hands.parse_clock("") is None and hands.clock_tenths(183.04) == "3:03.0"
    for bad in ("soon", "3:75", "-4"):
        with pytest.raises(hands.StudioRefused):
            hands.parse_clock(bad)


def test_song_lines_numbers_the_lines_and_narrows_by_time_or_words(house):
    _ear_cache(house, EAR_LINES)
    got = hands.song_lines("claude", "morning tide")
    assert got["count"] == 5 and [r["line"] for r in got["lines"]] == [1, 2, 3, 4, 5]
    assert got["lines"][3] == {"line": 4, "text": "Every boat comes home tonight", "section": "Verse",
                               "start": "0:08.6", "end": "0:21.0", "seconds": 12.4,
                               "flag": "runs 12.4 s for 5 words: the take may have more words than the sheet here"}
    assert [r["line"] for r in hands.song_lines("claude", "morning tide", around="0:04")["lines"]] == [1, 2, 3, 4]
    assert [r["line"] for r in hands.song_lines("claude", "morning tide", around="across the bay")["lines"]] == [2, 5]
    with pytest.raises(hands.StudioRefused, match="No line has"):
        hands.song_lines("claude", "morning tide", around="banana")


def test_song_line_set_places_one_line_by_ear_and_says_what_the_check_says_now(house):
    cache = _ear_cache(house, EAR_LINES)
    original = (cache / "song.lines.json").read_bytes()
    seen = []
    got = hands.song_line_set("claude", "morning tide", 4, end="0:13", note="boat lasts to 0:13",
                              _check=lambda c: seen.append(c) or {"unsheeted": [], "long_lines": []})
    assert got["before"]["end"] == "0:21.0" and got["after"] == {"line": 4, "text": "Every boat comes home tonight",
                                                                  "section": "Verse", "start": "0:08.6",
                                                                  "end": "0:13.0", "seconds": 4.4, "placed_by": "ear"}
    rows = json.loads((cache / "song.lines.json").read_text(encoding="utf-8"))
    assert rows[3]["placed_by"] == "ear" and rows[3]["aligner"] == {"start": 8.6, "end": 21.0}
    assert "check" not in rows[3] and [r["text"] for r in rows] == [r["text"] for r in EAR_LINES]
    assert (cache / "song.lines.json.bak").read_bytes() == original
    assert "[00:08.60]Every boat comes home tonight" in (cache / "song.lrc").read_text(encoding="utf-8")
    note = (cache / "song.tuned.md").read_text(encoding="utf-8")
    assert "Claude (song_line_set): line 4" in note and "was 0:08.6-0:21.0, now 0:08.6-0:13.0" in note
    assert "boat lasts to 0:13" in note and seen == [cache]
    assert got["check"]["this_line"] == "no flag: placed by ear" and "no singing without words" in got["check"]["says"]
    # A second edit: the one .bak becomes the newest step back, and the aligner's 8.6-21.0 stays on the line.
    after_first = (cache / "song.lines.json").read_bytes()
    hands.song_line_set("claude", "morning tide", "every boat", start="0:09.0",
                        _check=lambda c: {"unsheeted": [], "long_lines": []})
    rows = json.loads((cache / "song.lines.json").read_text(encoding="utf-8"))
    assert rows[3]["start"] == 9.0 and rows[3]["aligner"] == {"start": 8.6, "end": 21.0}
    assert (cache / "song.lines.json.bak").read_bytes() == after_first
    assert sorted(p.name for p in cache.glob("song.lines.json.bak*")) == ["song.lines.json.bak"]


def test_a_line_marked_by_hand_keeps_the_aligners_times_from_the_old_backup(house):
    cache = _ear_cache(house, EAR_LINES)
    (cache / "song.lines.json.bak").write_text(json.dumps(EAR_LINES, indent=1), encoding="utf-8")
    moved = [dict(r) for r in EAR_LINES]
    moved[2].update(start=5.8, end=9.4, placed_by="ear")       # placed by hand before the tool existed
    moved[3].update(start=9.4, end=15.0, placed_by="ear")
    (cache / "song.lines.json").write_text(json.dumps(moved, indent=1), encoding="utf-8")
    hands.song_line_set("claude", "morning tide", 4, end="0:14", _check=lambda c: {"unsheeted": [], "long_lines": []})
    rows = json.loads((cache / "song.lines.json").read_text(encoding="utf-8"))
    assert rows[2]["aligner"] == {"start": 5.8, "end": 8.6} and rows[3]["aligner"] == {"start": 8.6, "end": 21.0}


def test_song_line_set_refuses_guesses_overlaps_and_impossible_times_and_writes_nothing(house):
    cache = _ear_cache(house, EAR_LINES)
    original = (cache / "song.lines.json").read_bytes()
    with pytest.raises(hands.StudioRefused, match=r"is in 2 lines.*line 2 .*line 5 .*Pass line="):
        hands.song_line_set("claude", "morning tide", "Carry me across the bay", start="0:22")
    with pytest.raises(hands.StudioRefused, match=r'line 3 "row on, row on, don\'t stop" runs until 0:08.6: '
                                                  r"they would overlap by 1.0 s"):
        hands.song_line_set("claude", "morning tide", 4, start="0:07.6")
    with pytest.raises(hands.StudioRefused, match=r"line 5 .* starts at 0:21.6: they would overlap by 0.5 s"):
        hands.song_line_set("claude", "morning tide", 4, end="0:22.1")
    with pytest.raises(hands.StudioRefused, match="not after its start"):
        hands.song_line_set("claude", "morning tide", 4, start="0:10", end="0:09")
    with pytest.raises(hands.StudioRefused, match="past the end of the song"):
        hands.song_line_set("claude", "morning tide", 5, end="0:31")
    with pytest.raises(hands.StudioRefused, match="Give start= or end="):
        hands.song_line_set("claude", "morning tide", 4)
    with pytest.raises(hands.StudioRefused, match="line should be 1 to 5"):
        hands.song_line_set("claude", "morning tide", 9, start="0:01")
    assert (cache / "song.lines.json").read_bytes() == original
    assert not (cache / "song.lines.json.bak").exists() and not (cache / "song.tuned.md").exists()
    with pytest.raises(hands.StudioRefused, match="isn't timed yet"):
        hands.song_line_set("claude", "paper lanterns", 1, start="0:01")
