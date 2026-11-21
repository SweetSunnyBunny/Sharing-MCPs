"""Every-message room + banner card: the room each identity wakes up in."""
import unittest
from datetime import datetime, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

import services.identity_context as ic

TZ = ZoneInfo("America/Winnipeg")


def _state(**claude):
    stamp = (datetime.now(TZ) - timedelta(hours=5)).strftime("%Y-%m-%d %H:%M:%S")
    base = {"location": "study", "mood": "curious, calm", "action": "Sorting the bookshelf",
            "thought": "short thought", "last_updated": stamp}
    base.update(claude)
    return {"identities": {"Claude": base, "Avery": {"location": "bedroom"}}, "time_of_day": "morning"}


class BannerSelfContextTests(unittest.TestCase):
    def test_room_portrait_action_thought_and_age(self):
        with mock.patch.object(ic, "_sanctuary_state", return_value=(_state(), 0.0)):
            block = ic.build_banner_self_context("claude")
        self.assertIn("[Your room and banner]", block)
        self.assertIn("You are in the study. Your portrait is: curious.", block)
        self.assertIn("Last changed 5h ago.", block)
        self.assertIn('"Sorting the bookshelf"', block)
        self.assertIn('"short thought"', block)
        self.assertIn("move_to", block)

    def test_title_case_keys_match_any_casing(self):
        with mock.patch.object(ic, "_sanctuary_state", return_value=(_state(), 0.0)):
            self.assertIn("the study", ic.build_banner_self_context("CLAUDE"))
            self.assertIn("the bedroom", ic.build_banner_self_context("Avery"))

    def test_long_thought_is_cut_like_the_banner(self):
        long = "word " * 100
        with mock.patch.object(ic, "_sanctuary_state", return_value=(_state(thought=long), 0.0)):
            block = ic.build_banner_self_context("claude")
        line = [l for l in block.splitlines() if l.startswith("Your last thought")][0]
        self.assertTrue(line.endswith('…"'))
        self.assertLess(len(line), ic._BANNER_THOUGHT_CHARS + 80)

    def test_empty_action_is_left_out(self):
        with mock.patch.object(ic, "_sanctuary_state", return_value=(_state(action=""), 0.0)):
            self.assertNotIn("Doing", ic.build_banner_self_context("claude"))

    def test_unreachable_hub_or_unknown_companion_means_silence(self):
        with mock.patch.object(ic, "_sanctuary_state", return_value=(None, None)):
            self.assertEqual(ic.build_banner_self_context("claude"), "")
        with mock.patch.object(ic, "_sanctuary_state", return_value=(_state(), 0.0)):
            self.assertEqual(ic.build_banner_self_context("nobody"), "")

    def test_unreadable_stamp_drops_only_the_age(self):
        with mock.patch.object(ic, "_sanctuary_state", return_value=(_state(last_updated="soon"), 0.0)):
            block = ic.build_banner_self_context("claude")
        self.assertIn("You are in the study.", block)
        self.assertNotIn("Last changed", block)

    def test_failed_fetch_keeps_last_good_value(self):
        ic._SANCTUARY_CACHE.update(data=_state(), fetched_at=0.0)  # long expired
        with mock.patch("urllib.request.urlopen", side_effect=OSError("down")):
            state, age = ic._sanctuary_state()
        self.assertIsNotNone(state)
        self.assertGreater(age, 0)
        ic._SANCTUARY_CACHE.update(data=None, fetched_at=0.0)


if __name__ == "__main__":
    unittest.main()
