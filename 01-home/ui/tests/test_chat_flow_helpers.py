import asyncio
import json
import unittest
from collections import deque

from services.chat_flow import (
    StreamAccumulator,
    StreamWebSocketBridge,
    build_assistant_message_metadata,
    build_user_message_metadata,
    merge_tool_result_entry,
    normalize_incoming_message,
)


class _FakeLogger:
    def __init__(self):
        self.messages = []

    def info(self, message, *args):
        self.messages.append(message % args if args else message)


class _FakeWebSocket:
    def __init__(self, incoming):
        self.incoming = deque(incoming)
        self.sent = []

    async def send_json(self, data):
        self.sent.append(data)

    async def receive_text(self):
        if not self.incoming:
            raise RuntimeError("socket closed")
        item = self.incoming.popleft()
        if isinstance(item, Exception):
            raise item
        return item


class ChatFlowHelperTests(unittest.IsolatedAsyncioTestCase):
    def test_normalize_incoming_message_supports_legacy_fields(self):
        text, images, documents, audio = normalize_incoming_message({
            "content": " hello ",
            "image": {"filename": "a.png"},
            "document": {"filename": "b.txt"},
            "documents": [{"filename": "valid.md"}, {"bad": True}],
        })

        self.assertEqual(text, "hello")
        self.assertEqual(images, [{"filename": "a.png"}])
        self.assertEqual(documents, [{"filename": "valid.md"}])
        self.assertEqual(audio, [])

    def test_normalize_incoming_message_accepts_audio(self):
        text, images, documents, audio = normalize_incoming_message({
            "content": "hi",
            "audio": [{"filename": "abc.mp3", "transcript": "hello"}],
        })
        self.assertEqual(text, "hi")
        self.assertEqual(audio, [{"filename": "abc.mp3", "transcript": "hello"}])

    def test_build_user_message_metadata(self):
        self.assertIsNone(build_user_message_metadata([], []))
        self.assertEqual(
            build_user_message_metadata(
                [{"filename": "image.png"}],
                [{"filename": "doc.txt"}],
            ),
            {
                "images": [{"filename": "image.png"}],
                "documents": [{"filename": "doc.txt"}],
                "document": {"filename": "doc.txt"},
            },
        )

    def test_build_user_message_metadata_with_audio(self):
        self.assertEqual(
            build_user_message_metadata(
                [],
                [],
                [{"filename": "voicememo.mp3", "transcript": "hey there"}],
            ),
            {
                "audio": [{"filename": "voicememo.mp3", "transcript": "hey there"}],
            },
        )

    def test_build_assistant_message_metadata(self):
        metadata = build_assistant_message_metadata(
            response_images=[{"url": "/api/images/file/x.png"}],
            response_documents=[{"filename": "doc.txt"}],
            thinking_blocks=["internal note"],
            tool_events=[{"tool_name": "bash", "tool_id": "tool-1"}],
            tool_results_map={
                "tool-1": {
                    "status": "completed",
                    "input": {"command": "dir"},
                    "content": "file-a\nfile-b",
                }
            },
            context_notice={"title": "Compaction in progress"},
        )

        self.assertEqual(metadata["images"][0]["url"], "/api/images/file/x.png")
        self.assertEqual(metadata["document"]["filename"], "doc.txt")
        self.assertEqual(metadata["thinking"], ["internal note"])
        self.assertEqual(metadata["tools"][0]["input"], {"command": "dir"})
        self.assertEqual(metadata["tools"][0]["content"], "file-a\nfile-b")
        self.assertEqual(metadata["context_notice"]["title"], "Compaction in progress")

    def test_merge_tool_result_entry_accumulates_details(self):
        tool_results_map = {}

        merge_tool_result_entry(
            tool_results_map,
            tool_id="tool-1",
            tool_name="shell",
            tool_input={"command": "dir"},
        )
        merge_tool_result_entry(
            tool_results_map,
            tool_id="tool-1",
            status="completed",
            content="file-a\nfile-b",
        )

        self.assertEqual(
            tool_results_map["tool-1"],
            {
                "tool_name": "shell",
                "input": {"command": "dir"},
                "status": "completed",
                "content": "file-a\nfile-b",
            },
        )

    def test_a_viewed_picture_is_kept_as_one_line_not_as_base64(self):
        # A Read of an image arrives as a LIST of blocks, which skipped the
        # string-only 500 character cap and stored whole base64 pictures.
        from services.chat_flow import tool_result_preview

        picture = [
            {"type": "text", "text": "Here is the sketch."},
            {"type": "image", "source": {
                "type": "base64", "media_type": "image/png", "data": "A" * 400_000,
            }},
        ]
        tool_results_map = {}
        merge_tool_result_entry(tool_results_map, tool_id="tool-1", content=picture)
        kept = tool_results_map["tool-1"]["content"]

        self.assertIsInstance(kept, str)
        self.assertIn("Here is the sketch.", kept)
        self.assertIn("image seen: image/png, about 292 KB", kept)
        self.assertNotIn("AAAA", kept)
        self.assertLess(len(kept), 300)
        # and it still fits when it is saved with the message
        metadata = build_assistant_message_metadata(
            [], [], [], [{"tool_name": "Read", "tool_id": "tool-1"}], tool_results_map,
        )
        self.assertLess(len(json.dumps(metadata)), 600)

        self.assertEqual(tool_result_preview("plain words"), "plain words")
        self.assertIsNone(tool_result_preview(None))
        long = tool_result_preview("x" * 9000)
        self.assertTrue(long.startswith("x" * 4000))
        self.assertIn("5000 more characters not kept", long)
        # a preview of a preview is the same preview (a second pass changes nothing)
        self.assertEqual(tool_result_preview(long), long)
        self.assertEqual(tool_result_preview(tool_result_preview(picture)), tool_result_preview(picture))
        # an odd block shape is bounded too, never passed through whole
        self.assertLess(len(tool_result_preview([{"type": "resource", "blob": "B" * 50_000}])), 600)
        self.assertLess(len(tool_result_preview({"type": "resource", "blob": "B" * 50_000})), 600)

    def test_cli_tool_result_events_carry_a_preview_not_the_picture(self):
        # The websocket frame a client receives mid-turn from the CLI provider.
        import asyncio
        from services import claude_subprocess

        event = {"type": "user", "message": {"content": [{
            "type": "tool_result", "tool_use_id": "t1",
            "content": [{"type": "image", "source": {
                "type": "base64", "media_type": "image/jpeg", "data": "Q" * 200_000,
            }}],
        }]}}

        async def collect():
            session = type("S", (), {"injected_uuids": set()})()
            return [e async for e in claude_subprocess._parse_event(event, session, "Claude", [])]

        results = [e for e in asyncio.run(collect()) if e.get("type") == "tool_result"]
        self.assertEqual(len(results), 1)
        self.assertIn("image seen: image/jpeg", results[0]["content"])
        self.assertLess(len(json.dumps(results[0])), 700)

    def test_model_provenance_tracks_fable_handoff(self):
        acc = StreamAccumulator()
        acc.observe({
            "type": "meta",
            "provider": "claude-code",
            "requested_model": "claude-fable-5",
        })
        acc.observe({"type": "meta", "actual_model": "claude-fable-5"})
        acc.observe({"type": "meta", "actual_model": "claude-opus-4-8"})
        acc.observe({"type": "meta", "actual_model": "claude-opus-4-8"})

        self.assertEqual(
            acc.model_provenance(),
            {
                "provider": "claude-code",
                "requested_model": "claude-fable-5",
                "models_used": ["claude-fable-5", "claude-opus-4-8"],
                "actual_model": "claude-opus-4-8",
                "switched": True,
            },
        )

    async def test_stream_bridge_handles_ping_and_queues_other_messages(self):
        ws = _FakeWebSocket([
            json.dumps({"type": "ping"}),
            json.dumps({"type": "switch_identity", "identity": "Claude"}),
            RuntimeError("socket closed"),
        ])
        bridge = StreamWebSocketBridge(ws, _FakeLogger())

        await bridge.listen_during_stream()

        self.assertEqual(ws.sent, [{"type": "pong"}])
        self.assertEqual(
            list(bridge.queued_messages),
            [{"type": "switch_identity", "identity": "Claude"}],
        )
        self.assertFalse(bridge.ws_alive)

    async def test_stream_bridge_stops_on_stop_streaming(self):
        ws = _FakeWebSocket([json.dumps({"type": "stop_streaming"})])
        logger = _FakeLogger()
        bridge = StreamWebSocketBridge(ws, logger)

        await bridge.listen_during_stream()

        self.assertTrue(bridge.cancel_event.is_set())
        self.assertIn("Stop streaming requested by user", logger.messages)

    async def test_stop_listener_returns_cancelled_state(self):
        ws = _FakeWebSocket([])
        bridge = StreamWebSocketBridge(ws, _FakeLogger())
        bridge.cancel_event.set()
        listener = asyncio.create_task(asyncio.sleep(10))

        was_cancelled = await bridge.stop_listener(listener)

        self.assertTrue(was_cancelled)
