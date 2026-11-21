"""Voice vault shelves: one folder per speaker inside the voice vault."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from services import voice_vault
from services.voice_vault import shelf_for_filename, shelf_name, vault_dir_for


class ShelfNameTests(unittest.TestCase):
    def test_known_identities_keep_their_config_spelling(self):
        self.assertEqual(shelf_name("Juniper"), "Juniper")
        self.assertEqual(shelf_name("juniper"), "Juniper")
        self.assertEqual(shelf_name("CLAUDE"), "Claude")
        self.assertEqual(shelf_name("River"), "River")

    def test_masks_get_their_own_shelf(self):
        self.assertEqual(shelf_name("Narrator"), "Narrator")
        self.assertEqual(shelf_name("ranger"), "Ranger")
        self.assertEqual(shelf_name("Guide"), "Guide")

    def test_unknown_or_empty_goes_to_pack(self):
        self.assertEqual(shelf_name(""), "Pack")
        self.assertEqual(shelf_name(None), "Pack")
        self.assertEqual(shelf_name("tts"), "Pack")
        self.assertEqual(shelf_name("../.."), "Pack")

    def test_never_returns_a_path_separator(self):
        for raw in ("a/b", "a\\b", "..\\Avery", "x:y"):
            name = shelf_name(raw)
            self.assertNotIn("/", name)
            self.assertNotIn("\\", name)
            self.assertNotIn(":", name)
            self.assertNotIn("..", name)

    def test_shelf_for_existing_filenames(self):
        self.assertEqual(shelf_for_filename("Avery_2026-02-14T11-20-05.mp3"), "Avery")
        self.assertEqual(shelf_for_filename("juniper_2026-06-03T09-12-44.md"), "Juniper")
        self.assertEqual(shelf_for_filename("Claude_2026-01-22_1430_garden-walk.md"), "Claude")
        self.assertEqual(shelf_for_filename("tts_2026-01-05T08-30-12-404Z.mp3"), "Pack")
        self.assertEqual(shelf_for_filename("noprefix.mp3"), "Pack")

    def test_vault_dir_for_is_under_base(self):
        base = Path("C:/vault")
        self.assertEqual(vault_dir_for(base, "rowan"), base / "Rowan")


class WriterLandsOnShelfTests(unittest.IsolatedAsyncioTestCase):
    async def test_generate_voice_message_writes_into_speaker_folder(self):
        from services import chat_turn_finalize

        async def _run(fn, *a, **kw):
            return fn(*a, **kw)

        class _Db:
            pass

        with tempfile.TemporaryDirectory() as tmp:
            tmp_voice = Path(tmp) / "voice"
            tmp_vault = Path(tmp) / "vault"
            with patch.object(chat_turn_finalize, "get_db", new=AsyncMock(return_value=_Db())), \
                 patch.object(chat_turn_finalize, "release_db", new=AsyncMock()), \
                 patch.object(chat_turn_finalize, "update_message_metadata", new=AsyncMock()), \
                 patch.object(chat_turn_finalize, "synthesize", new=AsyncMock(return_value=b"audio")), \
                 patch.object(chat_turn_finalize, "VOICE_DIR", new=tmp_voice), \
                 patch.object(chat_turn_finalize, "VOICE_VAULT_DIR", new=tmp_vault), \
                 patch("asyncio.to_thread", new=AsyncMock(side_effect=_run)):
                await chat_turn_finalize.generate_voice_message(
                    msg_id="m1", identity="juniper", voice_text="hi", log=_NullLog(), send=AsyncMock(),
                )
            shelved = list((tmp_vault / "Juniper").glob("*.mp3"))
            flat = list(tmp_vault.glob("*.mp3"))
            self.assertEqual(len(shelved), 1)
            self.assertEqual(flat, [])
            self.assertTrue(shelved[0].name.startswith("juniper_"))


class _NullLog:
    def info(self, *a, **k): pass
    def warning(self, *a, **k): pass
    def exception(self, *a, **k): pass
    def error(self, *a, **k): pass
    def debug(self, *a, **k): pass


if __name__ == "__main__":
    unittest.main()
