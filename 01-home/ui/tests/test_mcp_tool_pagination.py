"""tools/list pagination: a tool on page two must exist.

fastmcp's Client.list_tools() stops at page one. A server that pages its tools, with
page one made up entirely of disabled tools, would show 0 tools despite a healthy
sign-in. list_all_tools follows every cursor."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastmcp import Client

from services import anam_tool_gateway
from services.mcp_bridge import MCPBridge, list_all_tools


def _tool(name):
    return SimpleNamespace(name=name, description=name, inputSchema={"type": "object"}, annotations=None)


class _Session:
    def __init__(self, pages):
        self.pages = pages
        self.cursors = []

    async def list_tools(self, cursor=None, *, params=None):
        got = params.cursor if params else None
        self.cursors.append(got)
        names, next_cursor = self.pages[got]
        return SimpleNamespace(tools=[_tool(n) for n in names], nextCursor=next_cursor)


class _PagedClient(Client):
    """A real Client type whose session we control."""

    def __init__(self, pages):  # deliberately skips Client.__init__ (no transport)
        self._fake_session = _Session(pages)

    @property
    def session(self):
        return self._fake_session


class ListAllToolsTests(unittest.IsolatedAsyncioTestCase):
    async def test_follows_every_page(self):
        client = _PagedClient({None: (["a"], "p2"), "p2": (["b"], "p3"), "p3": (["c"], None)})
        self.assertEqual([t.name for t in await list_all_tools(client)], ["a", "b", "c"])
        self.assertEqual(client.session.cursors, [None, "p2", "p3"])

    async def test_single_page_is_one_request(self):
        client = _PagedClient({None: (["a"], None)})
        self.assertEqual([t.name for t in await list_all_tools(client)], ["a"])
        self.assertEqual(client.session.cursors, [None])

    async def test_repeating_cursor_cannot_spin_forever(self):
        client = _PagedClient({None: (["a"], "p2"), "p2": (["b"], "p2")})
        self.assertEqual([t.name for t in await list_all_tools(client)], ["a", "b"])
        self.assertEqual(len(client.session.cursors), 2)

    async def test_endless_new_cursors_stop_at_the_cap(self):
        class Endless(_Session):
            async def list_tools(self, cursor=None, *, params=None):
                self.cursors.append(params.cursor if params else None)
                return SimpleNamespace(tools=[_tool("x")], nextCursor=f"c{len(self.cursors)}")

        client = _PagedClient({})
        client._fake_session = Endless({})
        with patch("services.mcp_bridge.MAX_TOOL_LIST_PAGES", 4):
            self.assertEqual(len(await list_all_tools(client)), 4)

    async def test_test_doubles_and_other_clients_still_use_list_tools(self):
        client = SimpleNamespace(list_tools=AsyncMock(return_value=[_tool("a")]))
        self.assertEqual([t.name for t in await list_all_tools(client)], ["a"])
        client.list_tools.assert_awaited_once()

    async def test_session_failure_still_raises_for_the_gateways_retry(self):
        class Broken(_Session):
            async def list_tools(self, cursor=None, *, params=None):
                raise RuntimeError("Client session closed")

        client = _PagedClient({})
        client._fake_session = Broken({})
        with self.assertRaises(RuntimeError):
            await list_all_tools(client)


class DrawerRegressionTests(unittest.IsolatedAsyncioTestCase):
    """The real shape of the bug: page one hidden, the wanted tools on later pages."""

    PAGES = {
        None: (["agents_a", "agents_b"], "p2"),
        "p2": (["creative_generate_speech"], "p3"),
        "p3": (["creative_list_voices"], None),
    }

    async def test_bridge_discovers_tools_past_a_hidden_first_page(self):
        bridge = MCPBridge()
        bridge._clients = {"paged-server": _PagedClient(self.PAGES)}
        bridge._disabled_tools_by_server = {("paged-server", "agents_*")}
        bridge._disabled_tools_global = set()
        await bridge._discover_tools()
        self.assertEqual(sorted(bridge._tool_server_map), ["creative_generate_speech", "creative_list_voices"])

    async def test_gateway_catalog_sees_later_pages(self):
        client = _PagedClient(self.PAGES)
        with patch.object(anam_tool_gateway, "_configured", return_value={"paged-server": {"url": "https://x"}}), \
                patch.dict(anam_tool_gateway.mcp_bridge._clients, {"paged-server": client}):
            async with anam_tool_gateway._catalog_client("paged-server") as (_c, catalog):
                names = [t.name for t in catalog]
        self.assertIn("creative_generate_speech", names)
        self.assertIn("creative_list_voices", names)


if __name__ == "__main__":
    unittest.main()
