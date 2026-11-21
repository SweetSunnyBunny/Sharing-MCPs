"""How a song title meets a folder name: normalised, exact, never a subset."""

import tempfile
import unittest
from pathlib import Path

import studio_test_base  # noqa: F401  (puts the package on the path)
from studio import song_names


class NormTitleTest(unittest.TestCase):
    def test_case_and_separators_do_not_count(self):
        for name in ("Paper_Boats", "paper-boats", "PAPER BOATS", "Paper  Boats!", "paper_boats"):
            self.assertEqual(song_names.norm_title(name), "paper boats")

    def test_apostrophes_vanish(self):
        self.assertEqual(song_names.norm_title("Lighthouse’s Song"), "lighthouses song")
        self.assertEqual(song_names.norm_title("Lighthouse's Song"), "lighthouses song")

    def test_folder_name_for(self):
        self.assertEqual(song_names.folder_name_for("Paper Boats"), "Paper_Boats")
        self.assertEqual(song_names.folder_name_for('What: "now"?'), "What_now")
        self.assertEqual(song_names.folder_name_for("  "), "")


class FolderForTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        for name in ("Paper_Boats", "Small_Boats", "Captures", ".hidden", "Lantern-Light"):
            (self.root / name).mkdir()

    def test_subfolders_skip_system_and_hidden(self):
        names = [p.name for p in song_names.subfolders(self.root)]
        self.assertEqual(names, ["Lantern-Light", "Paper_Boats", "Small_Boats"])
        names = [p.name for p in song_names.subfolders(self.root, skip_also=["small boats"])]
        self.assertNotIn("Small_Boats", names)

    def test_exact_never_subset(self):
        folders = song_names.subfolders(self.root)
        self.assertEqual(song_names.folder_for(folders, ["paper boats"]).name, "Paper_Boats")
        self.assertIsNone(song_names.folder_for(folders, ["Boats"]))
        self.assertEqual(song_names.folder_for(folders, ["", "lantern light"]).name, "Lantern-Light")

    def test_missing_root(self):
        self.assertEqual(song_names.subfolders(self.root / "nope"), [])


if __name__ == "__main__":
    unittest.main()
