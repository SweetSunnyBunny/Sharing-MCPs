"""What counts as a song's folder in the media folder: the one place that knows.

The convention: one folder per song straight inside the media (Videos) folder, holding the song,
its references and its lyrics, named like the song with underscores (My_Song, Song_Title).
Two readers use it, and if the convention changes they must move together, so the shared part
lives here:

- services/studio_hands.py (the studio's hands: song_find, song_folder, the lyrics it reads) asks
  LENIENTLY: every direct sub-folder that is not known to be for something else, and a song's
  folder is the first whose name equals the song's title after normalising.
- services/media_tidy.py (the scheduled sweep: where a swept video lands) asks STRICTLY: it may
  only move a file into a folder it is sure of, so names starting with "_" and symlinks are left
  out, two folders that normalise alike are both ignored, and a HyperFrames project may also be
  named hf-<folder> plus at most one -<suffix> (hf-my-song-shot1 -> My_Song).

Stdlib only, on purpose: studio_tidy deliberately does not import studio_hands, and media_tidy is a
scheduled job, so neither should break because a studio module did. Never import a studio module,
or the coloring / sticker modules, from here.
"""
from __future__ import annotations

import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Iterable

# Sub-folders of the media folder that are never a song's: ones that Windows and phone
# photo-sync apps commonly create there.
NOT_SONG_FOLDERS = frozenset({"captures", "phone", "screen recordings"})
# Where finished lyric and music videos go (media_tidy.FINISHED_VIDEOS_DIR's default name).
FINISHED_FOLDER_NAME = "finished_music_videos"


def norm_title(text: str) -> str:
    """'My_Song' == 'My Song' == 'my-song': case, _ - and punctuation don't count."""
    t = str(text or "").lower().replace("’", "").replace("'", "")
    return " ".join(re.findall(r"[a-z0-9]+", t))


def _skip(skip_also: Iterable[str]) -> set[str]:
    return set(NOT_SONG_FOLDERS) | {norm_title(name) for name in skip_also or () if name}


def subfolders(root, *, strict: bool = False, skip_also: Iterable[str] = ()) -> list[Path]:
    """The direct sub-folders of `root` that may be a song's, sorted by path.

    Never one named in NOT_SONG_FOLDERS or `skip_also` (compared after normalising), never a
    hidden one (".").
    strict=False (studio_hands): follows links; folders that normalise alike are all kept.
    strict=True (media_tidy): no symlinked folders, no "_" names, no name that normalises to
    nothing, and two or more folders that normalise alike are all dropped (never guessed at).
    """
    root = Path(root)
    skip = _skip(skip_also)
    if not strict:
        if not root.is_dir():
            return []
        try:
            return [p for p in sorted(root.iterdir())
                    if p.is_dir() and norm_title(p.name) not in skip and not p.name.startswith(".")]
        except OSError:
            return []
    found: dict[str, list[Path]] = defaultdict(list)
    try:
        entries = list(os.scandir(root))
    except OSError:
        return []
    for entry in entries:
        if entry.name.startswith((".", "_")):
            continue
        try:
            if not entry.is_dir(follow_symlinks=False):
                continue
        except OSError:
            continue
        key = norm_title(entry.name)
        if key and key not in skip:
            found[key].append(Path(entry.path))
    return sorted(v[0] for v in found.values() if len(v) == 1)


def by_name(folders: Iterable[Path]) -> dict[str, Path]:
    """{normalised name: folder}. Give it a strict list: a lenient one may hold names alike."""
    return {norm_title(Path(p).name): Path(p) for p in folders}


def folder_for(folders, titles: Iterable[str] = (), project: str = "", *, strict: bool = False) -> Path | None:
    """Which of `folders` is the home of a song called one of `titles` (or of `project`).

    strict=False (studio_hands): the first folder, in the order given, whose name equals one of
      the titles after normalising. Exact, never a subset: "Rain" never claims Song_Of_Rain.
      `project` is not used.
    strict=True (media_tidy): `folders` is the strict list (or its by_name dict). A folder counts
      when a title or the project's name normalises exactly to its name, or the project is
      hf-<folder> with at most one -<suffix>. Only one folder may count; otherwise None.
    """
    if not strict:
        names = {norm_title(t) for t in titles} - {""}
        for d in folders:
            if norm_title(Path(d).name) in names:
                return Path(d)
        return None
    songs = folders if isinstance(folders, dict) else by_name(folders)
    homes = set()
    for title in titles:
        key = norm_title(title)
        if key in songs:
            homes.add(songs[key])
    if project:
        if norm_title(project) in songs:
            homes.add(songs[norm_title(project)])
        lower = str(project).lower()
        for key, folder in songs.items():
            if re.fullmatch(r"hf-" + re.escape(key.replace(" ", "-")) + r"(-[a-z0-9]+)?", lower):
                homes.add(folder)
    return homes.pop() if len(homes) == 1 else None
