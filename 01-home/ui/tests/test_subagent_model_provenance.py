"""A subagent's model must never be recorded as the identity's own.

Event shapes follow `claude -p --output-format stream-json`: a tool-using
subagent's assistant event has parent_tool_use_id set.
"""
import asyncio
from types import SimpleNamespace

from services.claude_subprocess import _parse_event


def _models(event):
    async def run():
        session = SimpleNamespace(session_id="s")
        return [e async for e in _parse_event(event, session, "River", [])]

    return [e["actual_model"] for e in asyncio.run(run()) if "actual_model" in e]


def _assistant(model, parent=None):
    return {
        "type": "assistant",
        "parent_tool_use_id": parent,
        "message": {"model": model, "content": []},
    }


def test_own_model_is_recorded():
    assert _models(_assistant("claude-opus-5-5")) == ["claude-opus-5-5"]


def test_subagent_model_is_not_recorded():
    assert _models(_assistant("claude-haiku-5-5", parent="toolu_1")) == []
