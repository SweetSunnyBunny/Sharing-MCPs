"""services/song_names.py: the one place that knows what a song's folder is in the Videos folder.

studio_hands asks leniently, media_tidy (where a swept video lands) strictly. Both must keep
agreeing on the normaliser and the not-a-song-folder list.
"""
import ast
from pathlib import Path

from services import media_tidy, song_names, studio_hands


def _videos(tmp_path):
    root = tmp_path / "Videos"
    # every not-a-song folder the module knows, written the way a folder browser shows it
    not_songs = tuple(name.title() for name in sorted(song_names.NOT_SONG_FOLDERS))
    for name in ("paper-CRANES", "Tin_Roof_Rain", "Blue_Hour", *not_songs,
                 "finished_music_videos", ".hidden", "_scratch", "Night Swim", "night_swim"):
        (root / name).mkdir(parents=True)
    (root / "loose.mp4").write_bytes(b"x")
    return root


def test_one_normaliser_for_both_readers():
    assert song_names.norm_title("paper-CRANES") == song_names.norm_title("Paper_Cranes") == "paper cranes"
    assert song_names.norm_title("Marlo’s Tune!") == song_names.norm_title("marlos tune") == "marlos tune"
    assert song_names.norm_title("") == song_names.norm_title(None) == ""
    assert studio_hands._norm_title is song_names.norm_title and media_tidy.norm_title is song_names.norm_title


def test_the_not_a_song_folder_list_is_shared():
    assert media_tidy.NOT_SONG_FOLDERS == set(song_names.NOT_SONG_FOLDERS)
    assert studio_hands.NOT_SONG_FOLDERS == set(song_names.NOT_SONG_FOLDERS) | {"finished music videos"}


def test_lenient_keeps_names_alike_and_strict_drops_them(tmp_path):
    root = _videos(tmp_path)
    lenient = [p.name for p in song_names.subfolders(root, skip_also=["finished_music_videos"])]
    assert sorted(lenient) == sorted(["Night Swim", "paper-CRANES", "Blue_Hour", "Tin_Roof_Rain",
                                      "_scratch", "night_swim"])
    strict = [p.name for p in song_names.subfolders(root, strict=True, skip_also=["finished_music_videos"])]
    assert sorted(strict) == ["Blue_Hour", "Tin_Roof_Rain", "paper-CRANES"]
    assert song_names.subfolders(tmp_path / "nowhere") == song_names.subfolders(tmp_path / "nowhere", strict=True) == []


def test_lenient_match_is_exact_and_first_in_order(tmp_path):
    folders = song_names.subfolders(_videos(tmp_path))
    assert song_names.folder_for(folders, ["Paper Cranes"]).name == "paper-CRANES"
    assert song_names.folder_for(folders, ["Rain"]) is None                       # never a subset
    assert song_names.folder_for(folders, ["", "night swim"]).name == "Night Swim"  # first of the two alike


def test_strict_match_takes_hf_projects_with_one_suffix_and_refuses_doubt(tmp_path):
    songs = song_names.by_name(song_names.subfolders(_videos(tmp_path), strict=True))
    assert song_names.folder_for(songs, project="hf-blue-hour-shot1", strict=True).name == "Blue_Hour"
    assert song_names.folder_for(songs, project="hf-blue-hour-shot1-v2", strict=True) is None
    assert song_names.folder_for(songs, project="hf-tin-roof-01", strict=True) is None
    assert song_names.folder_for(songs, titles=["Tin Roof Rain"], project="x", strict=True).name == "Tin_Roof_Rain"
    assert song_names.folder_for(songs, titles=["Paper Cranes"], project="hf-blue-hour", strict=True) is None
    assert song_names.folder_for(songs, titles=["Night Swim"], strict=True) is None  # its two folders cancel out


def test_it_imports_nothing_from_the_studio():
    tree = ast.parse(Path(song_names.__file__).read_text(encoding="utf-8"))
    imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    imported |= {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert imported <= {"__future__", "os", "re", "collections", "pathlib", "typing"}
