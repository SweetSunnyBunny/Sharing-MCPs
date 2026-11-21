"""Folders and pins for the sidebar (services/conversation_folders.py).

Folders group conversations by topic (a garden plan, a coding project), and a
pinned conversation stays in the app instead of being archived.

Holds: folders live on the server; a chat opened in a folder is session_type
'folder' with metadata.folder set; moving a chat in or out works; deleting a
folder un-files its chats; the archive pass leaves folder'd chats alone; the
HTTP routes answer the way the sidebar expects.
"""

import asyncio
import json
import time
import unittest
import unittest.mock

import aiosqlite
from fastapi import FastAPI
from fastapi.testclient import TestClient

from db.schema import init_db
from services import autowake, conversation_folders as cf
from services.session_manager import get_conversations, new_conversation


def _db_patches(module, db):
    async def fake_get_db():
        return db

    async def fake_release(_db):
        return None

    return [
        unittest.mock.patch.object(module, "get_db", fake_get_db),
        unittest.mock.patch.object(module, "release_db", fake_release),
    ]


class FolderServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = await aiosqlite.connect(":memory:")
        await asyncio.wait_for(init_db(self.db), timeout=5)

    async def asyncTearDown(self):
        await self.db.close()

    async def test_create_list_update_delete(self):
        self.assertEqual(await cf.list_folders(self.db), [])
        garden = await cf.create_folder(self.db, "  Garden   plans ", "#A8D8D0")
        code = await cf.create_folder(self.db, "Code", "not-a-color")
        folders = await cf.list_folders(self.db)
        self.assertEqual([f["name"] for f in folders], ["Garden plans", "Code"])
        self.assertEqual(folders[0]["color"], "#A8D8D0")
        self.assertEqual(folders[1]["color"], cf.DEFAULT_COLOR)

        renamed = await cf.update_folder(self.db, code["id"], name="Code stuff", color="#F0DFA0")
        self.assertEqual(renamed["name"], "Code stuff")
        self.assertEqual(renamed["color"], "#F0DFA0")
        self.assertIsNone(await cf.update_folder(self.db, "nope", name="x"))

        self.assertTrue(await cf.delete_folder(self.db, garden["id"]))
        self.assertFalse(await cf.delete_folder(self.db, garden["id"]))
        self.assertEqual([f["name"] for f in await cf.list_folders(self.db)], ["Code stuff"])

    async def test_blank_name_is_refused(self):
        with self.assertRaises(ValueError):
            await cf.create_folder(self.db, "   ")

    async def test_new_folder_conversation_is_filed_and_not_a_daily_chat(self):
        folder = await cf.create_folder(self.db, "Garden plans")
        cid = await cf.new_folder_conversation(self.db, "Claude", folder["id"])
        rows = await self.db.execute_fetchall(
            "SELECT session_type, title, metadata FROM conversations WHERE id = ?", (cid,)
        )
        session_type, title, meta = rows[0]
        self.assertEqual(session_type, "folder")
        self.assertTrue(title.startswith("Garden plans"))
        self.assertEqual(json.loads(meta)["folder"], folder["id"])
        self.assertIsNone(await cf.new_folder_conversation(self.db, "Claude", "ghost"))

        listed = {c["id"]: c for c in await get_conversations(self.db)}
        self.assertEqual(listed[cid]["folder"], folder["id"])
        self.assertFalse(listed[cid]["pinned"])

    async def test_move_in_and_out_keeps_other_metadata(self):
        folder = await cf.create_folder(self.db, "Code")
        cid = await new_conversation(self.db, "Claude")
        await self.db.execute(
            "UPDATE conversations SET metadata = ? WHERE id = ?",
            (json.dumps({"pinned": True}), cid),
        )
        await self.db.commit()

        meta = await cf.set_conversation_folder(self.db, cid, folder["id"])
        self.assertEqual(meta, {"pinned": True, "folder": folder["id"]})
        meta = await cf.set_conversation_folder(self.db, cid, None)
        self.assertEqual(meta, {"pinned": True})
        self.assertIsNone(await cf.set_conversation_folder(self.db, cid, "ghost"))
        self.assertIsNone(await cf.set_conversation_folder(self.db, "ghost", folder["id"]))

    async def test_deleting_a_folder_unfiles_its_chats(self):
        folder = await cf.create_folder(self.db, "Code")
        cid = await cf.new_folder_conversation(self.db, "Claude", folder["id"])
        await cf.delete_folder(self.db, folder["id"])
        rows = await self.db.execute_fetchall(
            "SELECT is_active, metadata FROM conversations WHERE id = ?", (cid,)
        )
        self.assertEqual(rows[0][0], 1)
        self.assertNotIn("folder", json.loads(rows[0][1]))

    async def test_create_conversation_opens_in_folder_or_falls_back(self):
        from services import chat_session_ops

        folder = await cf.create_folder(self.db, "Garden plans")
        patches = _db_patches(chat_session_ops, self.db)
        for p in patches:
            p.start()
        try:
            cid, st = await chat_session_ops.create_conversation("Claude", "chat", folder_id=folder["id"])
            self.assertEqual(st, "folder")
            self.assertEqual(cf.folder_id_from_metadata(
                (await self.db.execute_fetchall(
                    "SELECT metadata FROM conversations WHERE id = ?", (cid,)))[0][0]
            ), folder["id"])
            cid2, st2 = await chat_session_ops.create_conversation("Claude", "chat", folder_id="ghost")
            self.assertEqual(st2, "chat")
            self.assertIsNotNone(cid2)
            # The old browser "projects" sent made-up session types; still a daily chat.
            _cid3, st3 = await chat_session_ops.create_conversation("Claude", "made_up_type")
            self.assertEqual(st3, "chat")
        finally:
            for p in patches:
                p.stop()


class FolderedNeverArchivedTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = await aiosqlite.connect(":memory:")
        await asyncio.wait_for(init_db(self.db), timeout=5)
        old = int(time.time()) - 8 * 24 * 3600
        rows = [
            ("in-folder", "Claude", "chat", json.dumps({"folder": "abc123"})),
            ("plain", "Claude", "chat", None),
        ]
        for conv_id, identity, session_type, meta in rows:
            await self.db.execute(
                "INSERT INTO conversations (id, identity, title, created_at, "
                "created_at_epoch, updated_at, updated_at_epoch, is_active, "
                "session_type, metadata) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
                (conv_id, identity, conv_id, "2026-10-01T00:00:00+00:00", old,
                 "2026-10-01T00:00:00+00:00", old, session_type, meta),
            )
        await self.db.commit()

    async def asyncTearDown(self):
        await self.db.close()

    async def test_foldered_chat_is_kept(self):
        async def fake_export(*_a, **_k):
            return None

        patches = _db_patches(autowake, self.db) + [
            unittest.mock.patch.object(autowake, "_export_conversation_to_vault", fake_export)
        ]
        for p in patches:
            p.start()
        try:
            await autowake.archive_stale_conversations(stale_days=7)
        finally:
            for p in patches:
                p.stop()
        rows = dict(await self.db.execute_fetchall("SELECT id, is_active FROM conversations"))
        self.assertEqual(rows["in-folder"], 1)
        self.assertEqual(rows["plain"], 0)


class FolderRoutesTests(unittest.TestCase):
    """The HTTP shape the sidebar leans on."""

    def setUp(self):
        from api import messages as messages_api
        from services import chat_session_ops

        self.loop = asyncio.new_event_loop()
        self.db = self.loop.run_until_complete(aiosqlite.connect(":memory:"))
        self.loop.run_until_complete(init_db(self.db))
        self.patches = _db_patches(messages_api, self.db) + _db_patches(chat_session_ops, self.db)
        for p in self.patches:
            p.start()
        app = FastAPI()
        app.include_router(messages_api.router)
        self.client = TestClient(app)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.loop.run_until_complete(self.db.close())
        self.loop.close()

    def test_folder_lifecycle_over_http(self):
        r = self.client.post("/api/messages/folders", json={"name": "Garden plans", "color": "#A8D8D0"})
        self.assertEqual(r.status_code, 200, r.text)
        folder = r.json()["folder"]

        r = self.client.post("/api/messages/folders", json={"name": "   "})
        self.assertEqual(r.status_code, 400)

        r = self.client.get("/api/messages/folders")
        self.assertEqual([f["id"] for f in r.json()["folders"]], [folder["id"]])

        r = self.client.put(f"/api/messages/folders/{folder['id']}", json={"name": "Spring garden"})
        self.assertEqual(r.json()["folder"]["name"], "Spring garden")

        cid = self.loop.run_until_complete(new_conversation(self.db, "Claude"))
        r = self.client.put(f"/api/messages/conversations/{cid}/folder", json={"folder_id": folder["id"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["folder"], folder["id"])

        r = self.client.put(f"/api/messages/conversations/{cid}/folder", json={"folder_id": "ghost"})
        self.assertEqual(r.status_code, 404)

        r = self.client.get("/api/messages/conversations")
        convo = next(c for c in r.json()["conversations"] if c["id"] == cid)
        self.assertEqual(convo["folder"], folder["id"])

        r = self.client.put(f"/api/messages/conversations/{cid}/folder", json={"folder_id": None})
        self.assertEqual(r.json()["folder"], None)

        r = self.client.delete(f"/api/messages/folders/{folder['id']}")
        self.assertEqual(r.status_code, 200)
        r = self.client.delete(f"/api/messages/folders/{folder['id']}")
        self.assertEqual(r.status_code, 404)

    def test_pin_over_http_answers_and_persists(self):
        cid = self.loop.run_until_complete(new_conversation(self.db, "Claude"))
        r = self.client.put(f"/api/messages/conversations/{cid}/pin", json={"pinned": True})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["pinned"])
        r = self.client.get("/api/messages/conversations")
        convo = next(c for c in r.json()["conversations"] if c["id"] == cid)
        self.assertTrue(convo["pinned"])

        r = self.client.put(f"/api/messages/conversations/{cid}/pin", json={"pinned": False})
        self.assertFalse(r.json()["pinned"])
        r = self.client.put("/api/messages/conversations/ghost/pin", json={"pinned": True})
        self.assertEqual(r.status_code, 404)


if __name__ == "__main__":
    unittest.main()
