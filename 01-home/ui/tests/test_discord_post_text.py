"""What a Discord-mention reply posts, from the turn's text stretches.

The short progress lines an identity writes between tool calls must not be glued
on top of the real post. They are dropped; the post, anything after it, and any
tags in a dropped line are kept.
"""

import unittest

from services.discord_mentions_bridge import _post_text_from_segments

POST = (
    "I went through the whole draft and marked each place where the timeline slips, "
    "then left a note at the top with the three I would fix first. " * 4
).strip()


class PostTextTests(unittest.TestCase):
    def test_progress_lines_before_the_post_are_dropped(self):
        out = _post_text_from_segments([
            "Opening the draft first.",
            "Draft read. Checking the earlier chapters too.",
            POST,
        ])
        self.assertEqual(out, POST)

    def test_a_closing_line_after_the_post_is_kept(self):
        out = _post_text_from_segments(["Reading it now.", POST, "Saved it to memory. ✅"])
        self.assertEqual(out, POST + "\n\nSaved it to memory. ✅")

    def test_a_real_post_before_a_last_tool_call_is_never_lost(self):
        out = _post_text_from_segments([POST, "Done."])
        self.assertEqual(out, POST + "\n\nDone.")

    def test_all_short_keeps_the_last_stretch(self):
        out = _post_text_from_segments(["Checking.", "Looks right to me."])
        self.assertEqual(out, "Looks right to me.")

    def test_single_stretch_is_unchanged(self):
        self.assertEqual(_post_text_from_segments(["  Hello there.  "]), "Hello there.")

    def test_empty(self):
        self.assertEqual(_post_text_from_segments([]), "")
        self.assertEqual(_post_text_from_segments(["", "  "]), "")

    def test_tags_in_a_dropped_line_still_work(self):
        out = _post_text_from_segments([
            "<react>😂</react> Reading the diff first.",
            POST,
        ])
        self.assertTrue(out.startswith(POST))
        self.assertIn("<react>😂</react>", out)
        self.assertNotIn("Reading the diff first", out)


if __name__ == "__main__":
    unittest.main()
