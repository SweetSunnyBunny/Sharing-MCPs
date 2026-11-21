"""What counts as a song's home folder, and how a title matches a folder name.

The convention: one folder per song, inside one of the configured ``song_folders_dirs``,
named like the song (spaces, underscores or hyphens, any case): ``Paper_Boats``,
``paper-boats`` and ``Paper Boats`` are all the home of a song called "Paper Boats".

Matching is EXACT after normalising, never a subset: a song called "Boats" never claims the
folder ``Paper_Boats``. Stdlib only, so anything may import it.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

# Sub-folders that are never a song's home (what phones and operating systems tend to put in a
# videos folder), compared after normalising.
NOT_SONG_FOLDERS = frozenset({"captures", "phone", "screen recordings", "clips"})


def norm_title(text: str) -> str:
    """'Paper_Boats' == 'Paper Boats' == 'paper-boats': case, _ - and punctuation don't count."""
    t = str(text or "").lower().replace("’", "").replace("'", "")
    return " ".join(re.findall(r"[a-z0-9]+", t))


def subfolders(root, *, skip_also: Iterable[str] = ()) -> list[Path]:
    """The direct sub-folders of `root` that may be a song's home, sorted by path.

    Never a hidden one ("."), never one named in NOT_SONG_FOLDERS or `skip_also`."""
    root = Path(root)
    skip = set(NOT_SONG_FOLDERS) | {norm_title(n) for n in skip_also or () if n}
    if not root.is_dir():
        return []
    try:
        return [p for p in sorted(root.iterdir())
                if p.is_dir() and not p.name.startswith(".") and norm_title(p.name) not in skip]
    except OSError:
        return []


def folder_for(folders: Iterable[Path], titles: Iterable[str] = ()) -> Path | None:
    """The first folder, in the order given, whose name equals one of the titles after
    normalising. Exact, never a subset."""
    names = {norm_title(t) for t in titles} - {""}
    for d in folders:
        if norm_title(Path(d).name) in names:
            return Path(d)
    return None


def folder_name_for(title: str) -> str:
    """A folder name for a new song: the title's words joined by underscores ('Paper_Boats')."""
    name = "_".join(re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", str(title or "")).split()).strip("._ ")
    return name[:80]
