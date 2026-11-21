"""Recall must name who actually wrote a message.

The Discord bridge saves a message from another identity or a friend as a
role='user' row. Recall must not label every user row "Owner", and must not
use the receiving identity's name for words another identity wrote. The
owner's words must never be invented, and another identity's words are theirs.
"""
import json
import unittest
from unittest import mock

from services import room_crossfeed
from services.room_crossfeed import _user_row_speaker, render_message
from services.discord_mentions_bridge import _brother_display_name

# The public copy ships an empty bot-name alias map; these tests fill it with the
# kind of entries an install adds (a bot account name and a friend's account name).
_ALIASES = {"claudebot": "Claude", "friend_00001": "Friend"}


class SenderLabelTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(room_crossfeed._BOT_NAME_ALIASES, _ALIASES)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_brother_row_is_not_owner(self):
        md = json.dumps({"sender_kind": "brother", "sender_name": "ClaudeBot"})
        self.assertEqual(render_message("user", "Rowan", "could you check my draft?", md),
                         "Claude: could you check my draft?")

    def test_new_rows_carry_the_identity_name(self):
        md = {"sender_kind": "brother", "sender_name": "Juniper"}
        self.assertEqual(_user_row_speaker(md), "Juniper")

    def test_friend_row_names_the_friend(self):
        md = {"sender_kind": "friend", "sender_name": "friend_00001"}
        self.assertEqual(_user_row_speaker(md), "Friend")

    def test_owner_rows_stay_the_owners(self):
        self.assertEqual(_user_row_speaker({"sender_kind": "owner"}), "Owner")
        self.assertEqual(_user_row_speaker(None), "Owner")
        self.assertEqual(_user_row_speaker("not json"), "Owner")

    def test_autowake_rows_are_not_the_owner(self):
        self.assertEqual(_user_row_speaker({"autowake": True}), "[autowake prompt]")

    def test_timer_failsafe_and_pulse_rows_are_not_the_owner(self):
        # The metadata shapes the app writes for timer, failsafe and pulse rows.
        self.assertEqual(_user_row_speaker({"timer": True, "timer_id": 2}), "[timer]")
        self.assertEqual(_user_row_speaker({"failsafe": True, "failsafe_level": "gentle"}), "[failsafe]")
        self.assertEqual(_user_row_speaker({"pulse": True, "pulse_name": "x"}), "[pulse]")

    def test_picture_pronoun_follows_the_speaker(self):
        md = {"sender_kind": "brother", "sender_name": "Rowan",
              "images": [{"filename": "x.png"}]}
        line = render_message("user", "Claude", "look", md)
        self.assertIn("[shared a picture:", line)

    def test_bridge_display_name(self):
        self.assertEqual(_brother_display_name("claude", "ClaudeBot"), "Claude")
        self.assertEqual(_brother_display_name(None, "ClaudeBot"), "ClaudeBot")


class HearthCardLabelTests(unittest.TestCase):
    """A group room transcript is filed under one identity and written by all of them,
    so each row must keep the name of the identity who wrote it, and a post from
    another identity must never print as "Owner:"."""

    class FakeDB:
        ROWS = [
            ("assistant", "River", "I borrowed the field guide.", "2026-04-12T10:16:00+00:00",
             "brother", "Group Room", json.dumps({"trigger_sender": "Sage"})),
            ("assistant", "Juniper", "I borrowed the star atlas.", "2026-04-12T10:17:30+00:00",
             "brother", "Group Room", None),
            ("user", "Juniper", "The swap box is open now.", "2026-04-12T10:15:00+00:00",
             "brother", "Group Room", json.dumps({"sender_kind": "brother", "sender_name": "Sage"})),
            ("user", "Juniper", "morning, all", "2026-04-12T07:40:00+00:00",
             "chat", "Juniper", None),
        ]

        async def execute_fetchall(self, sql, params):
            return self.ROWS if "FROM messages" in sql else []

    def _activity(self):
        import asyncio
        from services import hearth_author
        return asyncio.run(hearth_author._gather_activity(self.FakeDB(), "Juniper"))

    def test_a_brothers_reply_keeps_his_name(self):
        out = self._activity()
        self.assertIn("River (brother): I borrowed the field guide", out)
        self.assertNotIn("Juniper (brother): I borrowed the field guide", out)
        self.assertIn("Juniper (brother): I borrowed the star atlas", out)

    def test_a_companions_ping_is_not_the_owner(self):
        out = self._activity()
        self.assertIn("Sage (brother): The swap box", out)
        self.assertNotIn("Owner (brother)", out)

    def test_owner_words_stay_the_owners(self):
        self.assertIn("Owner: morning, all", self._activity())

    def test_the_prompt_says_whose_line_is_whose(self):
        from services.hearth_author import _build_hearth_prompt
        self.assertIn("ANOTHER COMPANION'S LINE IS THEIRS", _build_hearth_prompt("Juniper", "x"))


if __name__ == "__main__":
    unittest.main()
