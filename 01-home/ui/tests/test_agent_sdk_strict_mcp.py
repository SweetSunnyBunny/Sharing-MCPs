"""The Agent SDK road only loads the servers Anam hands it.

-p and PTY start every identity with --strict-mcp-config, so user-scope servers in
~/.claude.json never load in Anam sessions. The SDK road must do the same.
"""

import asyncio

import pytest

# The Agent SDK is an optional provider; without it installed there is nothing to check.
claude_agent_sdk = pytest.importorskip("claude_agent_sdk")

from services import claude_agent_sdk_provider as sdk


def test_agent_sdk_turn_is_strict_about_mcp_servers(monkeypatch):
    seen = {}

    async def fake_query(*, prompt, options):
        seen["options"] = options
        if False:
            yield None

    monkeypatch.setattr(claude_agent_sdk, "query", fake_query)
    monkeypatch.setattr(sdk, "_load_mcp_servers", lambda *a, **k: {"anam-gateway": {"type": "http", "url": "http://127.0.0.1:1/mcp"}})
    monkeypatch.setattr(sdk, "build_system_identity_prompt", lambda identity: "system")
    monkeypatch.setattr(sdk, "_build_first_message", lambda **k: "hello")

    async def run():
        async for _ in sdk.stream_agent_sdk(
            "hi", "claude", "conv-test", db_messages=[{"role": "user", "content": "x"}],
        ):
            pass

    asyncio.run(run())

    opts = seen["options"]
    assert opts.strict_mcp_config is True
    assert opts.setting_sources == []
    assert list(opts.mcp_servers) == ["anam-gateway"]
