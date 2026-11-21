"""Reading a beat map: one timed line or table row per stretch of a song. The line shapes below
are the forms people write by hand (ranges with and without dashes, headings, quotes, a table)."""

import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from services import film_door as door
from services import studio_beats as beats
from services import studio_hands as hands

HILL = """0:00 - 0:12 wide shot of a hill road at dawn, a cart rolling down toward town
0:13 - 0:25 the cart stops beside the fountain in the square
0:26 - 0:37 close on one wheel of the cart, a single spoke painted red.
1:00 - 1:14 Tomas leaning on the cart and singing “Down the hill…roll-it-easy, down the hill we go.” Then a slow push in
3:30 - 3:52 he unhitches the pony
3:52 -4:10 the square empties and the frame fades to white
"""

KITE = """- 0:00 - 0:18 grey clouds sliding across an empty field.
- 0:19 - 0:31 a kite string tugging in a child's fist
- 0:36 - 0:44 the kite has a painted face that slowly mouths "Higher, higher still."
- 0:40 - 0:49 the child's grandmother waving from the gate

Refrain
- 0:52 - 0:57 the grandmother shading her eyes
- 1:50 - 1:54 the kite dipping low once more (like the shot at 0:36)

Refrain once more!

- 2:30 - 2:35 - the string snapping
- 03:05 - 03:11 - rain begins on the field
- 03:40 - 03:58 - Close on the kite caught high in a tree
"""

SALT = """0:00 - 0:14 Slow pan along a shelf of glass jars catching the light as a hand sets one down.

0:15 - 0:20 the hand drifts back to the table.

Bridge

1:10 - 1:18 cut between the two singers on either side of the window. "[Voice one] Salt on the sill and a lamp left on, [Voice two] we count the boats until the dark is gone."
"""

BRIDGE = """0:00 - 0:08 humming intro- a woman crossing a footbridge with a basket of pears, humming
0:08 - 0:21 pears tumbling onto the grass - she kneels to gather them

REFRAIN
0:44 - 0:50  pull back to show the whole bridge

LAST REFRAIN

2:05 - 2:16 close up of a dragonfly on the rail
"""

TABLE = """# Beat map: Hill Road

Copy this file into the song's folder and name it beat_map.md.
Fill one row for each part of the song; the bars and spaces can stay as they are.

| Start | End | Scene | Notes |
|---|---|---|---|
|  |  | OPENING |  |
| 0:00 | 0:09 | the road at dawn |  |
| 00:10 |  | the cart in the square | the fountain |
| 0.21 | 0:30 - | the red spoke |  |
| 31 | 0:40 |  |  |
|  |  |  |  |
|  |  | BRIDGE |  |
| 0:48 | 0:58.5 | Tomas singing "Down the hill" | heard: down the hill |
0:59 | 1:08 | the pony at the trough | no leading bar
| 1:09 | 1:20 | the cart turns for home
|  | 1:33 | an end with no start |  |
| later | 1:45 | a start that isn't a time |  |
| 1:50 |  | the last one runs to the end |  |
"""


@pytest.fixture
def videos(tmp_path):
    v = tmp_path / "Videos"
    v.mkdir()
    music = tmp_path / "Music"
    music.mkdir()
    pack = tmp_path / "PackSongs"
    pack.mkdir()
    with patch.object(hands, "SONG_FOLDERS", v), patch.object(hands, "MUSIC_HOME", music), \
            patch.object(hands, "PACK_SONGS", pack), patch.object(hands, "PACK_LYRICS_DIR", tmp_path / "Shelf"), \
            patch.object(hands, "SONGS", tmp_path / "songs"), patch.object(hands, "_seconds", lambda p: 250.0), \
            patch.object(hands, "_read_roots", lambda: [tmp_path]), patch.object(door, "STUDIO", tmp_path / "studio"):
        yield tmp_path


def _folder(videos, name, files: dict, frames=()):
    folder = videos / "Videos" / name
    folder.mkdir()
    for fname, text in files.items():
        (folder / fname).write_text(text, encoding="utf-8")
    if frames:
        (folder / "key_frames").mkdir()
        for f in frames:
            (folder / "key_frames" / f).write_bytes(b"k")
    return folder


def _snapshot(folder: Path):
    return {str(p): (p.stat().st_size, p.stat().st_mtime_ns) for p in folder.rglob("*")}


def test_every_line_form_is_read_with_the_words_exactly_as_written():
    for text, count in ((HILL, 6), (KITE, 9), (SALT, 3), (BRIDGE, 4)):
        read = beats.parse_beat_map(text)
        assert len(read["beats"]) == count and read["unread"] == [], text[:30]
    look = beats.read_beats(HILL)["beats"]
    assert look[-1]["start"] == "3:52" and look[-1]["end"] == "4:10"
    assert look[3]["words"] == ("Tomas leaning on the cart and singing “Down the hill…roll-it-easy, down the hill "
                                "we go.” Then a slow push in")
    nine = beats.read_beats(KITE)["beats"]
    assert nine[7]["start"] == "3:05" and nine[7]["words"] == "rain begins on the field"       # "- 03:05 - 03:11 - "
    assert nine[2]["words"] == 'the kite has a painted face that slowly mouths "Higher, higher still."'
    assert nine[5]["words"] == "the kite dipping low once more (like the shot at 0:36)"
    assert [b.get("heading", "") for b in nine] == ["", "", "", "", "Refrain", "Refrain", "Refrain once more!",
                                                    "Refrain once more!", "Refrain once more!"]
    walk = beats.read_beats(BRIDGE)["beats"]
    assert walk[0]["words"] == "humming intro- a woman crossing a footbridge with a basket of pears, humming"
    assert walk[2]["heading"] == "REFRAIN" and walk[3]["heading"] == "LAST REFRAIN"
    duet = beats.read_beats(SALT)["beats"]
    assert duet[2]["words"].endswith('[Voice two] we count the boats until the dark is gone."')


def test_overlaps_are_reported_not_fixed_and_gaps_are_found():
    read = beats.read_beats(KITE, total=245.0)
    assert read["overlaps"] == [{"beats": [3, 4], "from": "0:40", "to": "0:44", "seconds": 4.0}]
    assert read["beats"][2]["end"] == "0:44" and read["beats"][3]["start"] == "0:40"     # both left as written
    gaps = {(g["from"], g["to"]) for g in read["gaps"]}
    assert ("0:31", "0:36") in gaps and ("0:57", "1:50") in gaps and ("3:58", "4:05") in gaps
    assert ("0:18", "0:19") not in gaps          # the whole-second way of writing "the next one"
    assert beats.read_beats(HILL)["overlaps"] == []           # 3:30-3:52 then 3:52-4:10 only touch


def test_the_table_is_read_with_every_promise_of_the_template():
    read = beats.read_beats(TABLE, total=200.0)
    got = {b["n"]: b for b in read["beats"]}
    assert read["title"] == "Beat map: Hill Road" and read["template_text"] == 2
    assert got[1]["heading"] == "OPENING" and got[1]["words"] == "the road at dawn"
    assert got[2]["start"] == "0:10" and got[2]["end"] == "0:21" and got[2]["end_assumed"] == "from the next row's start"
    assert got[2]["notes"] == {"notes": "the fountain"}
    assert got[3]["start"] == "0:21" and got[3]["end"] == "0:30" and got[3]["read_as"] == ["read 0.21 as 0:21"]
    assert got[4]["start"] == "0:31" and got[4]["not_written"] is True and got[4]["words"] == ""
    assert got[5]["heading"] == "BRIDGE" and got[5]["end"] == "0:58.5" and got[5]["notes"] == {"notes": "heard: down the hill"}
    assert got[6]["words"] == "the pony at the trough" and got[7]["words"] == "the cart turns for home"
    assert got[8]["start"] == "1:50" and got[8]["end"] == "3:20" and got[8]["end_assumed"] == "runs to the end of the song"
    assert read["not_written"] == [4] and read["end_assumed"] == [2, 8] and read["empty_rows"] == 1
    unread = {u["text"]: u["why"] for u in read["unread"]}
    assert unread == {"|  | 1:33 | an end with no start |  |": "it has an End but no Start",
                      "| later | 1:45 | a start that isn't a time |  |": "the Start 'later' isn't a time"}


def test_cells_forgive_what_a_phone_does_to_them():
    assert beats.cell_time("0:37") == (37.0, "") and beats.cell_time("00:37") == (37.0, "")
    assert beats.cell_time("0.37") == (37.0, "read 0.37 as 0:37") and beats.cell_time("37")[0] == 37.0
    assert beats.cell_time("1:05.5") == (65.5, "") and beats.cell_time(" 0:37 -") == (37.0, "")
    assert beats.cell_time("0:37 ") == (37.0, "") and beats.cell_time("later") is None
    assert beats.cell_time("0:75") is None
    nbsp = "| 0:37 | 0:43 | a door opens |\n0:43 | 0:48 | no bars at all\n"
    read = beats.read_beats("| Start | End | Scene |\n" + nbsp)
    assert [(b["start"], b["end"], b["words"]) for b in read["beats"]] == [("0:37", "0:43", "a door opens"),
                                                                           ("0:43", "0:48", "no bars at all")]
    no_header = beats.read_beats("| 0:00 | 0:05 | first |\n| 0:05 | 0:09 | second |\n")
    assert [b["words"] for b in no_header["beats"]] == ["first", "second"]


def test_lines_and_a_table_mixed_in_one_file_are_both_read():
    mixed = "0:00 - 0:10 by the line\n\n| Start | End | Scene |\n|---|---|---|\n| 0:10 | 0:20 | by the table |\n"
    read = beats.read_beats(mixed)
    assert [b["words"] for b in read["beats"]] == ["by the line", "by the table"] and read["gaps"] == []


def test_the_map_is_found_by_content_never_the_lyrics_story_beats_or_template(videos):
    folder = _folder(videos, "Hill_Road", {"lyrics.md": "[Verse 1] The wheels go round\n[Chorus] Down the hill\n",
                                           "story_beats.md": "# Hill Road: story beats\n\n## 1. Verse 1 (0:00 to 0:28)\n- Morning fog.\n",
                                           "beat_map.md": HILL})
    assert beats.find_beat_map(folder).name == "beat_map.md"
    (folder / "beat_map.md").unlink()
    assert beats.find_beat_map(folder) is None
    kite = _folder(videos, "Tin_Kite", {"Tin_Kite.md": KITE})
    assert beats.find_beat_map(kite).name == "Tin_Kite.md"
    # a beat map named for the song is never taken as the song's lyrics
    assert hands.lyrics_in_folder(kite, "Tin Kite") is None
    (videos / "Videos" / "beat_map_template.md").write_text(TABLE, encoding="utf-8")
    assert all(d.name != "beat_map_template.md" for d in hands.song_folders())
    copy = _folder(videos, "New_Song", {"beat_map_template.md": TABLE})
    assert beats.find_beat_map(copy) is None


def test_beat_map_read_reads_the_folder_and_never_writes_to_it(videos):
    frames = ("00_reference_sheet.png", "01_0-00_hill_road.png", "02_0-13_fountain.png", "05_1-00_CHORUS_sings.png",
              "19_3-52_fade_to_white.png", "27_4-20_after_the_end.png")
    folder = _folder(videos, "Hill_Road", {"beat_map.md": HILL, "lyrics.md": "[Verse]\nwords\n[Chorus]\nmore\n"},
                     frames)
    (folder / "Hill Road.mp3").write_bytes(b"song" * 40)
    cache = hands.cache_dir(folder / "Hill Road.mp3", "Hill Road")
    cache.mkdir(parents=True)
    (cache / "song.lines.json").write_text(json.dumps([
        {"section": "Verse 1", "text": "The wheels go round", "start": 2.0, "end": 10.0},
        {"section": "Chorus", "text": "Down the hill", "start": 62.0, "end": 70.0}]), encoding="utf-8")
    before = _snapshot(folder)
    got = beats.beat_map_read("claude", "hill road")
    assert _snapshot(folder) == before
    assert got["count"] == 6 and got["beat_map"].endswith("beat_map.md") and got["song_seconds"] == 250.0
    b = {x["n"]: x for x in got["beats"]}
    assert b[1]["key_frames"] == ["01_0-00_hill_road.png"] and b[2]["key_frames"] == ["02_0-13_fountain.png"]
    assert b[4]["key_frames"] == ["05_1-00_CHORUS_sings.png"] and b[6]["key_frames"] == ["19_3-52_fade_to_white.png"]
    assert b[1]["in_song"] == ["Verse 1"] and b[4]["in_song"] == ["Chorus"]
    assert got["without_key_frame"] == [3, 5] and got["key_frames_outside"] == ["27_4-20_after_the_end.png"]
    assert {"from": "1:14", "to": "3:30", "seconds": 136.0} in got["gaps"]
    assert not any(g.get("at") for g in got["gaps"])            # 4:10 is the song's end (250 s)
    assert "6 beats in beat_map.md" in got["says"]
    # quoted words in a beat map are notes: nothing in the reply asks for words on screen
    blob = json.dumps({k: v for k, v in got.items() if k != "note"}).lower()
    assert "on screen" not in blob and "lyric video" not in blob and "lyrics=" not in blob
    assert "not a request to show those words on screen" in got["note"]


def test_song_folder_mentions_the_beat_map_in_one_line(videos):
    folder = _folder(videos, "Foot_Bridge", {"Foot_bridge.md": BRIDGE})
    (folder / "Foot Bridge.mp3").write_bytes(b"leaf" * 40)
    got = hands.song_folder("claude", "foot bridge")
    assert got["beat_map"] == {"file": "Foot_bridge.md", "beats": 4}
    assert "beat map (Foot_bridge.md, 4 beats: beat_map_read reads it)" in got["says"]
    assert "lyrics" in got["missing"]                   # a beat map is not the lyrics


def test_no_folder_or_no_map_is_said_plainly(videos):
    with pytest.raises(hands.StudioRefused, match="No song folder"):
        beats.beat_map_read("claude", "a song that is not there")
    _folder(videos, "Quiet_Song", {"notes.md": "just a thought\n"})
    with pytest.raises(hands.StudioRefused, match="has no beat map yet"):
        beats.beat_map_read("claude", "quiet song")


def test_shot_map_takes_the_beats_as_its_blocks_and_refuses_while_two_overlap(videos):
    from services import studio_picture as pic
    folder = _folder(videos, "Foot_Bridge", {"Foot_bridge.md": BRIDGE})
    (folder / "Foot Bridge.mp3").write_bytes(b"leaf" * 40)
    spans = beats.beat_spans("claude", "foot bridge", 250.0)
    assert [(s["start"], s["end"]) for s in spans] == [(0.0, 8.0), (8.0, 21.0), (44.0, 50.0), (125.0, 136.0)]
    assert spans[0]["name"].startswith("1. humming intro- a woman")
    kite = _folder(videos, "Tin_Kite", {"Tin_Kite.md": KITE})
    (kite / "Tin Kite.mp3").write_bytes(b"kite" * 40)
    with pytest.raises(hands.StudioRefused, match="beats 3 and 4 share 0:40 to 0:44"):
        beats.beat_spans("claude", "tin kite", 250.0)
    with pytest.raises(hands.StudioRefused, match="shots should be"):
        pic.shot_map("claude", "foot bridge", shots="my beats")


def test_the_template_in_the_videos_root_is_never_tidied_away(videos):
    from services import studio_tidy as tidy
    template = videos / "Videos" / "beat_map_template.md"
    template.write_text(TABLE, encoding="utf-8")
    with patch.object(tidy, "VIDEOS", videos / "Videos"), patch.object(tidy, "FINISHED", videos / "Videos" / "finished"):
        assert "lyrics or notes file in the Videos folder" in tidy._never(template, None)
