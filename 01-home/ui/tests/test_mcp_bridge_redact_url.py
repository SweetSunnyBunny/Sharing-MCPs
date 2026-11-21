"""The bridge must never write a server's key-bearing URL into a log."""

import logging

import services.mcp_bridge as bridge
from services.mcp_bridge import _redact_url

TOKEN = "sometoken1234567890abcdefXYZ"


def test_mcp_path_token_is_masked():
    out = _redact_url(f"https://worker.example.dev/mcp/{TOKEN}")
    assert out == "https://worker.example.dev/mcp/<redacted>"
    assert TOKEN not in out


def test_query_string_token_is_masked():
    out = _redact_url(f"https://worker.example.dev/mcp?key={TOKEN}")
    assert out == "https://worker.example.dev/mcp?<redacted>"
    assert TOKEN not in out


def test_plain_host_url_is_unchanged():
    for url in ("https://worker.example.dev", "https://worker.example.dev/", "http://127.0.0.1:8000/mcp"):
        assert _redact_url(url) == url


def test_url_inside_an_error_message_is_masked():
    msg = f"Client error '401 Unauthorized' for url 'https://worker.example.dev/mcp/{TOKEN}/x'"
    out = _redact_url(msg)
    assert TOKEN not in out
    assert "'https://worker.example.dev/mcp/<redacted>'" in out


def test_logger_filter_masks_message_and_traceback(caplog):
    caplog.set_level(logging.INFO, logger=bridge.log.name)
    bridge.log.info("Connected MCP server (HTTP): %s -> %s", "x", f"https://h.example/mcp/{TOKEN}")
    try:
        raise RuntimeError(f"failed for url https://h.example/mcp/{TOKEN}")
    except RuntimeError:
        bridge.log.exception("connect failed")
    assert TOKEN not in caplog.text
    assert "https://h.example/mcp/<redacted>" in caplog.text
