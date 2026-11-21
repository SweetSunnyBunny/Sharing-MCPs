"""The vocabulary tool reads every word list from the constant the tool itself checks, and every
listed word passes that tool's own check while an unlisted one is refused."""

from __future__ import annotations

import importlib
import unittest

from studio_test_base import TempHome

from studio import cuts, figures, tidy, vocabulary
from studio.common import StudioRefused


def _module(name):
    try:
        return importlib.import_module(f"studio.{name}")
    except ImportError:
        return None


class VocabularyTests(TempHome):
    def test_every_list_is_read_from_its_constant(self):
        rows = vocabulary.known()
        self.assertTrue(rows)
        for r in rows:
            module, constant = r["from"].split(".")
            value = getattr(_module(module), constant)
            value = value() if callable(value) else value
            expected = [str(w) for w in (value.keys() if isinstance(value, dict) else value)]
            self.assertEqual(r["words"], expected, r["from"])

    def test_our_own_lists_are_there(self):
        tools = vocabulary.studio_vocabulary()["tools"]
        self.assertEqual(tools["video_cut"]["verb"]["words"], list(cuts.CUT_VERBS))
        self.assertEqual(tools["video_cut"]["transition"]["words"], list(cuts.CUT_TRANSITIONS))
        self.assertEqual(tools["figure_clip"]["move"]["words"], list(figures.FIGURE_MOVES))
        self.assertEqual(tools["figure_clip"]["move"]["default"], "bounce")
        self.assertEqual(tools["studio_tidy"]["action"]["words"], list(tidy.TIDY_ACTIONS))
        self.assertEqual(tools["studio_tidy"]["action"]["default"], "list")
        self.assertEqual(tools["lyric_video_start"]["figure size"]["words"], list(figures.FIGURE_SIZES))

    def test_listed_words_pass_their_tool_and_others_are_refused(self):
        checks = {
            "figures.FIGURE_MOVES": figures.check_move,
            "figures.FIGURE_PLACES": figures._check_place,
            "figures.FIGURE_SIZES": figures._check_size,
        }
        hf = _module("hyperframes")
        if hf is not None:
            for const, fn in (("LOOKS", "check_look"), ("SHAPES", "check_shape"), ("BACKDROPS", "check_backdrop")):
                if hasattr(hf, fn):
                    checks[f"hyperframes.{const}"] = getattr(hf, fn)
        for r in vocabulary.known():
            fn = checks.get(r["from"])
            if fn is None:
                continue
            for word in r["words"]:
                self.assertTrue(fn(f"  {word.upper()} ") == word or fn(word) == word, (r["from"], word))
            with self.assertRaises(StudioRefused, msg=r["from"]):
                fn("not-a-word-anyone-uses")
        # cut verbs and transitions, through the cut's own door
        for verb in cuts.CUT_VERBS:
            try:
                cuts.video_cut("", verb, ["nowhere.mp4"])
            except StudioRefused as exc:
                self.assertNotIn("verb should be", str(exc))
        with self.assertRaises(StudioRefused) as cm:
            cuts.video_cut("", "chop", ["nowhere.mp4"])
        self.assertIn("verb should be", str(cm.exception))
        probes = [{"has_video": True, "has_audio": True, "seconds": 3.0, "width": 320, "height": 240, "fps": 25.0}] * 2
        from pathlib import Path
        for word in cuts.CUT_TRANSITIONS:
            cmd = cuts.cut_command("merge", [Path("a.mp4"), Path("b.mp4")], {"transition": word}, Path("o.mp4"), probes)
            self.assertIn("xfade", " ".join(cmd))
        for action in tidy.TIDY_ACTIONS:
            try:
                tidy.studio_tidy("", action)
            except StudioRefused as exc:
                self.assertNotIn("action should be", str(exc))
        with self.assertRaises(StudioRefused):
            tidy.studio_tidy("", "shred")

    def test_about_narrows_and_unknown_is_refused_with_what_it_knows(self):
        only = vocabulary.studio_vocabulary("transitions")["tools"]
        self.assertEqual(set(only), {"video_cut"})
        by_word = vocabulary.studio_vocabulary("dissolve")["tools"]
        self.assertIn("transition", by_word["video_cut"])
        by_tool = vocabulary.studio_vocabulary("figure_clip")["tools"]
        self.assertEqual(set(by_tool), {"figure_clip"})
        with self.assertRaises(StudioRefused) as cm:
            vocabulary.studio_vocabulary("wibble")
        self.assertIn("video_cut", str(cm.exception))

    def test_a_new_word_list_in_our_modules_must_be_listed_or_set_aside(self):
        known = {(e[2], e[3]) for e in vocabulary.OPTIONS}
        common = _module("common")
        for name in ("figures", "cuts", "dress", "beats", "tidy", "vocabulary"):
            mod = _module(name)
            for const, value in vars(mod).items():
                if const.startswith("_") or not const.isupper() or not isinstance(value, (tuple, list, set, dict)) \
                        or not value or getattr(common, const, None) is value:   # imported from common
                    continue
                keys = list(value.keys()) if isinstance(value, dict) else list(value)
                if not all(isinstance(k, str) for k in keys):
                    continue
                self.assertTrue((name, const) in known or const in vocabulary.NOT_WORDS.get(name, {}),
                                f"{name}.{const} is a word list the vocabulary neither lists nor sets aside")


if __name__ == "__main__":
    unittest.main()
