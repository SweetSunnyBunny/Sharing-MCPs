"""The public room tap route records only the rooms on its allowlist.

A slug that is only shape-checked would let a GET of /api/room/tap/x write "x" onto the
context card and the room trail. record_room is mocked: nothing here touches live data.
"""

import asyncio
import unittest
from unittest import mock

from api import room


class TapAllowlistTests(unittest.TestCase):
    def _tap(self, slug):
        with mock.patch.object(room, "record_room", new=mock.AsyncMock()) as rec:
            resp = asyncio.run(room.tap_room(slug))
        return resp.status_code, rec.await_count

    def test_known_rooms_are_recorded(self):
        for slug in ("living_room", "kitchen", "office", "bedroom", "Kitchen"):
            self.assertEqual(self._tap(slug), (200, 1), slug)

    def test_unknown_words_are_refused_and_never_written(self):
        for slug in ("x", "hello", "living-room", "kitchen2", "<b>"):
            self.assertEqual(self._tap(slug), (404, 0), slug)


if __name__ == "__main__":
    unittest.main()
