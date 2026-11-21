"""A tool that works longer than the client's short timeout must still answer.

fastmcp makes the Client's 30s/45s timeout the httpx READ timeout, so any tool
on a json_response tool host that takes >30s would die silently inside the
transport, and the call would wait out its full 600s pin even though the tool
had already finished.
"""
import inspect

import httpx

from services import anam_tool_gateway, mcp_bridge
from services.mcp_bridge import HTTP_READ_CEILING_SECONDS, long_read_http_client


def test_read_wait_outlasts_the_longest_pinned_call():
    # anam_tool_gateway pins 600s on invoke; the read wait must outlast it.
    assert HTTP_READ_CEILING_SECONDS > 600


def test_factory_lifts_only_the_read_wait():
    client = long_read_http_client(timeout=30.0, headers={"x": "y"}, follow_redirects=True)
    try:
        t = client.timeout
        assert t.read == HTTP_READ_CEILING_SECONDS
        assert t.connect == 30.0 and t.write == 30.0 and t.pool == 30.0
        assert client.headers["x"] == "y"
    finally:
        import asyncio
        asyncio.run(client.aclose())


def test_factory_accepts_an_httpx_timeout_and_none():
    import asyncio
    for given, short in ((httpx.Timeout(12.0), 12.0), (None, 30.0)):
        client = long_read_http_client(timeout=given)
        try:
            assert client.timeout.connect == short
            assert client.timeout.read == HTTP_READ_CEILING_SECONDS
        finally:
            asyncio.run(client.aclose())


def test_every_http_transport_uses_the_long_read_client():
    # Each StreamableHttpTransport built for a live tool call must pass the
    # factory, or the 30s/45s read trap comes back on that road.
    for module in (mcp_bridge, anam_tool_gateway):
        src = inspect.getsource(module)
        built = src.count("StreamableHttpTransport(")
        assert built, module.__name__
        assert src.count("httpx_client_factory=long_read_http_client") == built, module.__name__
