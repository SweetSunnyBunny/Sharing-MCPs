"""Pictures on a Discord ping reach the identity that was pinged.

Image attachments become '[Owner shared an image: <path>' lines, a failed
download says so honestly, audio stays with the voice road, and an
@everyone ping downloads each picture once however many identities it wakes.
"""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import services.discord_mentions_bridge as bridge


class _FakeResp:
    def __init__(self, status=200, content=b"\x89PNGfake"):
        self.status_code = status
        self.content = content


class _FakeClient:
    calls = 0

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url):
        type(self).calls += 1
        if "broken" in url:
            return _FakeResp(status=404, content=b"")
        return _FakeResp()


class MentionImageTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        bridge._saved_image_paths.clear()
        _FakeClient.calls = 0
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.images = Path(self.tmp.name)

    def test_is_image_attachment(self):
        self.assertTrue(bridge._is_image_attachment({"content_type": "image/jpeg"}))
        self.assertTrue(bridge._is_image_attachment({"filename": "photo.JPG"}))
        self.assertFalse(bridge._is_image_attachment({"content_type": "audio/ogg", "filename": "v.ogg"}))
        self.assertFalse(bridge._is_image_attachment({"content_type": "video/mp4", "filename": "a.png"}))

    async def test_picture_becomes_read_line_and_downloads_once(self):
        msg = {"attachments": [{
            "id": "100000000000000001",
            "filename": "IMG_0001.jpg",
            "content_type": "image/jpeg",
            "url": "https://cdn.example/photo.jpg",
        }]}
        with patch.object(bridge.httpx, "AsyncClient", _FakeClient), \
                patch("config.IMAGES_DIR", self.images):
            first = await bridge._image_lines_for(msg, "Avery")
            second = await bridge._image_lines_for(msg, "Rowan")
        self.assertEqual(len(first), 1)
        self.assertIn("[Owner shared an image: ", first[0])
        self.assertIn("Use the Read tool to view it.]", first[0])
        path = first[0].split(": ", 1)[1].split("\n", 1)[0]
        self.assertTrue(Path(path).exists())
        self.assertTrue(path.endswith(".jpg"))
        self.assertEqual(first, second)
        self.assertEqual(_FakeClient.calls, 1)

    async def test_failed_download_says_so(self):
        msg = {"attachments": [{"id": "9", "filename": "x.png",
                                "content_type": "image/png",
                                "url": "https://cdn.example/broken.png"}]}
        with patch.object(bridge.httpx, "AsyncClient", _FakeClient), \
                patch("config.IMAGES_DIR", self.images):
            lines = await bridge._image_lines_for(msg, "Avery")
        self.assertEqual(len(lines), 1)
        self.assertIn("could not be downloaded", lines[0])
        self.assertIn("broken.png", lines[0])

    async def test_audio_and_text_only_give_no_lines(self):
        msg = {"attachments": [{"id": "1", "filename": "v.ogg", "content_type": "audio/ogg",
                                "url": "https://cdn.example/v.ogg"}]}
        self.assertEqual(await bridge._image_lines_for(msg, "Avery"), [])
        self.assertEqual(await bridge._image_lines_for({}, "Avery"), [])


if __name__ == "__main__":
    unittest.main()
