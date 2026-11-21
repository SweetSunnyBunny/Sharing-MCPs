import asyncio
import json
from functools import wraps
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import FastAPI
from mcp.types import CallToolResult, ImageContent, TextContent

from api.tool_gateway import router
from services import anam_tool_gateway as gateway


def async_test(fn):
    @wraps(fn)
    def run(*args, **kwargs):
        return asyncio.run(fn(*args, **kwargs))
    return run


@pytest.fixture(autouse=True)
def isolate_gateway(tmp_path):
    with patch.object(gateway.tool_result_store, "DB_PATH", tmp_path / "jobs.db"), patch.object(gateway, "_JOBS", {}), patch.object(gateway, "_STALE_CLIENTS", {}), patch.object(gateway, "_BROWSER_LEASES", {}), patch.object(gateway, "_BROWSER_IDLE_TASKS", {}), patch.object(gateway, "_WAIT_SECONDS", .2), patch.object(
        gateway, "_configured", return_value={"test": {"url": "https://secret.invalid/private"}}
    ), patch.object(gateway.mcp_bridge, "_is_tool_disabled", return_value=False):
        yield


def fake_client(call=None):
    client = SimpleNamespace(
        list_tools=AsyncMock(return_value=[SimpleNamespace(name="read", inputSchema={
            "type": "object", "properties": {"identity": {"type": "string"}, "value": {"type": "integer"}},
            "required": ["identity", "value"], "additionalProperties": False,
        }, description="Read a value")]),
        call_tool=call or AsyncMock(return_value=CallToolResult(content=[TextContent(type="text", text="ok")]))
    )
    @asynccontextmanager
    async def context(server):
        yield client
    return client, context


@async_test
async def test_fresh_catalog_includes_schemas_without_credentials():
    client, context = fake_client()
    with patch.object(gateway, "_client", context):
        result = await gateway.discover(server="test", limit=1)
    assert result["tools"][0]["inputSchema"]["required"] == ["identity", "value"]
    assert "private" not in str(result)
    assert "anam-context" in result["servers"]


@async_test
async def test_schema_rejection_never_executes_or_echoes_argument():
    client, context = fake_client()
    with patch.object(gateway, "_client", context):
        result = await gateway.invoke("test", "read", {"value": "SECRET"}, "river")
    assert result["isError"]
    assert "SECRET" not in str(result)
    client.call_tool.assert_not_called()


@async_test
async def test_native_image_and_error_flags_survive():
    result = CallToolResult(content=[ImageContent(type="image", data="YWJj", mimeType="image/png")],
                            structuredContent={"value": 3}, isError=True)
    client, context = fake_client(AsyncMock(return_value=result))
    with patch.object(gateway, "_client", context):
        output = await gateway.invoke("test", "read", {"value": 3}, "river")
    assert output["content"][0] == {"type": "image", "data": "YWJj", "mimeType": "image/png"}
    assert output["isError"] and output["structuredContent"] == {"value": 3}
    assert client.call_tool.call_args.args[1]["identity"] == "River"


@async_test
async def test_inner_identity_cannot_override_bound_active_identity():
    client, context = fake_client()
    with patch.object(gateway, "_client", context):
        output = await gateway.invoke(
            "test", "read", {"identity": "Sage", "value": 3}, "Claude"
        )
    assert not output["isError"]
    assert client.call_tool.call_args.args[1]["identity"] == "Claude"


@async_test
async def test_shared_pack_identity_remains_available():
    client, context = fake_client()
    with patch.object(gateway, "_client", context):
        output = await gateway.invoke(
            "test", "read", {"identity": "Pack", "value": 3}, "Claude"
        )
    assert not output["isError"]
    assert client.call_tool.call_args.args[1]["identity"] == "Pack"


@async_test
async def test_unknown_identity_like_owner_is_replaced_by_bound_identity():
    client, context = fake_client()
    with patch.object(gateway, "_client", context):
        output = await gateway.invoke(
            "test", "read", {"identity": "owner", "value": 3}, "Claude"
        )
    assert not output["isError"]
    assert client.call_tool.call_args.args[1]["identity"] == "Claude"


def test_from_identity_is_forced_to_bound_identity_but_targets_are_untouched():
    schema = {"type": "object", "properties": {
        "text": {"type": "string"},
        "from_identity": {"type": "string"},
        "to_identity": {"type": "string"},
    }, "required": ["text", "from_identity"]}
    for claimed in ("Sage", "owner", ""):
        args = gateway._arguments(
            schema, {"text": "hi", "from_identity": claimed, "to_identity": "Sage"}, "Claude"
        )
        assert args["from_identity"] == "Claude"
        assert args["to_identity"] == "Sage"
    injected = gateway._arguments(schema, {"text": "hi"}, "Claude")
    assert injected["from_identity"] == "Claude"
    assert "to_identity" not in injected


@async_test
async def test_discovery_hides_sibling_profiles_and_vox_until_explicitly_chosen():
    configured = {
        "shared": {"url": "https://example.com/shared"},
        "playwright-claude": {"url": "https://example.com/claude"},
        "playwright-sage": {"url": "https://example.com/sage"},
        "vox-claude": {"url": "https://example.com/vox-claude"},
    }
    with patch.object(gateway, "_configured", return_value=configured), patch.object(
        gateway.mcp_bridge, "get_tools", return_value=[]
    ), patch.object(gateway, "_local_tools", AsyncMock(return_value={})):
        result = await gateway.discover(identity="Claude")
    assert "shared" in result["servers"]
    assert "playwright-claude" in result["servers"]
    assert "playwright-sage" not in result["servers"]
    assert "vox-claude" not in result["servers"]

    client, context = fake_client()
    with patch.object(gateway, "_configured", return_value=configured), patch.object(
        gateway.mcp_bridge, "get_tools", return_value=[]
    ), patch.object(gateway, "_local_tools", AsyncMock(return_value={})), patch.object(
        gateway, "_client", context
    ):
        specialist = await gateway.discover(query="vox", identity="Claude")
    assert "vox-claude" in specialist["servers"]
    assert "playwright-sage" not in specialist["servers"]


@async_test
async def test_everyday_qualia_discovery_hides_mind_maintenance_tools():
    client, context = fake_client()
    client.list_tools.return_value = [
        SimpleNamespace(
            name="mind_store", inputSchema={}, description="Remember something"
        ),
        SimpleNamespace(
            name="mind_consolidate", inputSchema={},
            description="Review consolidation candidates"
        ),
        SimpleNamespace(
            name="mind_delete", inputSchema={}, description="Archive an observation"
        ),
    ]
    configured = {"qualia-backend": {"url": "https://example.com/qualia"}}
    with patch.object(gateway, "_configured", return_value=configured), patch.object(
        gateway, "_client", context
    ), patch.object(gateway, "_local_tools", AsyncMock(return_value={})):
        result = await gateway.discover(
            server="qualia-backend", identity="Claude", limit=20
        )

    assert [tool["name"] for tool in result["tools"]] == ["mind_store"]
    assert "everyday toolbox" in result["hint"]


def test_resolve_and_recall_feedback_stay_in_everyday_qualia():
    # Both are everyday continuity, not admin upkeep.
    assert gateway._tool_visible_in_drawer(
        "qualia-backend", "mind_resolve", mind_maintenance=False
    )
    assert gateway._tool_visible_in_drawer(
        "qualia-backend", "mind_recall_feedback", mind_maintenance=False
    )
    assert not gateway._tool_visible_in_drawer(
        "qualia-backend", "mind_put_away", mind_maintenance=False
    )


def test_correction_words_open_mind_maintenance_but_everyday_words_do_not():
    assert gateway._mind_maintenance_requested("correct a wrong memory")
    # An upkeep verb alone does not open the drawer; it needs a memory word
    # ("undo that memory change"), so a bare undo can still reach other undo
    # tools such as krita_undo or undo_pack_change.
    assert not gateway._mind_maintenance_requested("undo that change")
    assert gateway._mind_maintenance_requested("undo that memory change")
    assert gateway._mind_maintenance_requested("rollback mutation")
    assert not gateway._mind_maintenance_requested("remember this moment")
    assert not gateway._mind_maintenance_requested("don't forget to tap her")
    assert not gateway._mind_maintenance_requested("she's away from home")


@async_test
async def test_systems_mind_maintenance_drawer_excludes_everyday_tools():
    client, context = fake_client()
    client.list_tools.return_value = [
        SimpleNamespace(
            name="mind_store", inputSchema={}, description="Remember something"
        ),
        SimpleNamespace(
            name="mind_consolidate", inputSchema={},
            description="Review consolidation candidates"
        ),
        SimpleNamespace(
            name="mind_delete", inputSchema={}, description="Archive an observation"
        ),
    ]
    configured = {"qualia-backend": {"url": "https://example.com/qualia"}}
    with patch.object(gateway, "_configured", return_value=configured), patch.object(
        gateway, "_client", context
    ), patch.object(gateway, "_local_tools", AsyncMock(return_value={})):
        result = await gateway.discover(
            query="nightly consolidation", identity="Claude", limit=20
        )

    assert {tool["name"] for tool in result["tools"]} == {
        "mind_consolidate", "mind_delete"
    }
    assert "Systems > Mind maintenance" in result["hint"]


@async_test
async def test_browse_intention_opens_current_profile_and_returns_its_catalog():
    configured = {
        "playwright-claude": {"url": "https://example.com/claude"},
        "playwright-sage": {"url": "https://example.com/sage"},
    }
    client, context = fake_client()
    client.list_tools.return_value[0].name = "browser_snapshot"
    client.list_tools.return_value[0].description = "Inspect the browser page"
    with patch.object(gateway, "_configured", return_value=configured), patch.object(
        gateway, "_client", context
    ), patch.object(
        gateway, "_ensure_identity_browser", AsyncMock()
    ) as ensure:
        result = await gateway.discover(
            query="browse", identity="Claude", conversation_id="conversation-1"
        )

    ensure.assert_awaited_once_with(
        "playwright-claude", "Claude", "conversation-1"
    )
    assert result["tools"][0]["server"] == "playwright-claude"


@async_test
async def test_gateway_rejects_sibling_profile_even_when_named_directly():
    with patch.object(
        gateway,
        "_configured",
        return_value={"playwright-sage": {"url": "https://example.com/sage"}},
    ):
        with pytest.raises(ValueError, match="active identity"):
            await gateway.invoke(
                "playwright-sage", "browser_snapshot", {}, "Claude"
            )


@async_test
async def test_playwright_leaf_lazily_opens_identity_browser_and_touches_lease():
    with patch.object(gateway, "_playwright_port", return_value=9303), patch.object(
        gateway, "_port_open", side_effect=[False, True]
    ), patch.object(
        gateway, "_browser_control", AsyncMock(return_value={"isError": False})
    ) as control, patch.object(gateway, "_touch_browser_lease") as touch:
        await gateway._ensure_identity_browser(
            "playwright-claude", "Claude", "conversation-1"
        )

    control.assert_awaited_once_with("browser_open", "Claude")
    touch.assert_called_once_with("Claude", "conversation-1")


@async_test
async def test_turn_release_closes_only_after_last_identity_lease():
    gateway._BROWSER_LEASES.update({
        ("claude", "conversation-1"): "one",
        ("claude", "conversation-2"): "two",
    })
    with patch.object(
        gateway, "_browser_control", AsyncMock(return_value={"isError": False})
    ) as control:
        assert not await gateway.close_browsers_for_turn("Claude", "conversation-1")
        control.assert_not_awaited()
        assert await gateway.close_browsers_for_turn("Claude", "conversation-2")
    control.assert_awaited_once_with("browser_close", "Claude")


@async_test
async def test_running_job_and_idempotent_retry_execute_only_once():
    release = asyncio.Event()
    async def slow(*args, **kwargs):
        await release.wait()
        return CallToolResult(content=[TextContent(type="text", text="finished")])
    client, context = fake_client(AsyncMock(side_effect=slow))
    with patch.object(gateway, "_client", context):
        first = await gateway.invoke("test", "read", {"value": 3}, "river", request_id="same")
        assert first["status"] == "running"
        second = await gateway.invoke("test", "read", {"value": 3}, "river", request_id="same")
        assert second["job_id"] == first["job_id"]
        release.set()
        done = await gateway.job_result(first["job_id"])
    assert done["status"] == "completed"
    assert client.call_tool.await_count == 1
    with pytest.raises(ValueError, match="different call"):
        await gateway.invoke("test", "read", {"value": 9}, "river", request_id="same")


@async_test
async def test_disconnect_is_not_replayed_and_details_are_redacted():
    client, context = fake_client(AsyncMock(side_effect=RuntimeError("https://private/SECRET")))
    with patch.object(gateway, "_client", context):
        result = await gateway.invoke("test", "read", {"value": 3}, "river")
    assert result["isError"] and "not retried" in str(result)
    assert "SECRET" not in str(result)
    assert client.call_tool.await_count == 1


def test_safe_connector_detail_keeps_http_reason_but_not_credentials():
    response = SimpleNamespace(
        status_code=500,
        json=lambda: {
            "error": "D1 constraint failed",
            "message": "Authorization: Bearer secret-token",
            "token": "must-never-be-returned",
        },
    )
    exc = type("HTTPStatusError", (Exception,), {})()
    exc.response = response
    detail = gateway._safe_connector_error_detail(exc)
    assert "HTTP 500" in detail
    assert "D1 constraint failed" in detail
    assert "secret-token" not in detail
    assert "must-never-be-returned" not in detail


def test_safe_connector_detail_names_timeout_without_echoing_exception():
    exc = type("ReadTimeout", (Exception,), {})("https://private/SECRET")
    assert gateway._safe_connector_error_detail(exc) == "request timed out"


@async_test
async def test_stale_cached_catalog_uses_fresh_connection_before_execution():
    stale, _ = fake_client()
    stale.list_tools.side_effect = RuntimeError("Client session closed")
    fresh, _ = fake_client()
    @asynccontextmanager
    async def fresh_connection(*args, **kwargs):
        yield fresh
    with patch.object(gateway.mcp_bridge, "_clients", {"test": stale}), patch.object(gateway, "Client", fresh_connection):
        result = await gateway.invoke("test", "read", {"value": 3}, "river")
        assert not result["isError"]
        # Subsequent discovery avoids the same known-dead cached client.
        assert (await gateway.discover(server="test"))["total"] == 1
    stale.list_tools.assert_awaited_once()
    stale.call_tool.assert_not_called()
    fresh.call_tool.assert_awaited_once()


@async_test
async def test_failure_after_dispatch_never_uses_fresh_connection():
    cached, _ = fake_client(AsyncMock(side_effect=RuntimeError("Client session closed")))
    with patch.object(gateway.mcp_bridge, "_clients", {"test": cached}), patch.object(gateway, "Client") as fresh:
        result = await gateway.invoke("test", "read", {"value": 3}, "river")
    assert result["isError"]
    assert "not retried" in str(result)
    cached.call_tool.assert_awaited_once()
    fresh.assert_not_called()


@async_test
async def test_eviction_does_not_replay_a_completed_write():
    client, context = fake_client()
    with patch.object(gateway, "_client", context):
        await gateway.invoke("test", "read", {"value": 3}, "river", request_id="evicted")
        gateway._JOBS.clear()  # Simulate losing the entire in-memory job index.
        result = await gateway.invoke("test", "read", {"value": 3}, "river", request_id="evicted")
        assert result['status'] == 'completed'
    assert client.call_tool.await_count == 1


@async_test
async def test_disabled_unknown_and_recursive_targets_rejected():
    with pytest.raises(ValueError):
        await gateway.invoke("https://evil.invalid", "read", {}, "river")
    with pytest.raises(ValueError):
        await gateway.invoke("test", "anam_invoke", {}, "river")
    with patch.object(gateway.mcp_bridge, "_is_tool_disabled", return_value=True):
        with pytest.raises(ValueError):
            await gateway.invoke("test", "read", {}, "river")


@async_test
async def test_gateway_requires_bearer_even_without_app_middleware(monkeypatch):
    app = FastAPI()
    app.include_router(router)
    monkeypatch.setenv("ANAM_API_KEY", "test-only-secret")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        for headers in ({}, {"Authorization": "Bearer wrong"}, {"Cookie": "anam_session=anything"}):
            response = await client.post("/api/tool-gateway", headers=headers, json={"operation": "discover"})
            assert response.status_code == 401
        headers = {"Authorization": "Bearer test-only-secret"}
        assert (await client.post("/api/tool-gateway", headers=headers, json={"operation": "bad"})).status_code == 400
        assert (await client.post("/api/tool-gateway", headers=headers, json={"operation": "discover", "limit": 10000})).status_code == 400
        assert (await client.post("/api/tool-gateway", headers=headers, content=b"x" * 1_000_001)).status_code == 413
        monkeypatch.delenv("ANAM_API_KEY")
        assert (await client.post("/api/tool-gateway", headers=headers, json={"operation": "discover"})).status_code == 401


@async_test
async def test_stdio_mcp_preserves_native_image():
    from fastmcp import Client
    from scripts import anam_gateway_mcp as adapter
    payload = {"status": "completed", "isError": False,
               "content": [{"type": "image", "mimeType": "image/png", "data": "YWJj"}]}
    with patch.object(adapter, "_request", AsyncMock(return_value=payload)), \
            patch.object(adapter, "BOUND_IDENTITY", "River"), \
            patch.object(adapter, "BOUND_CONVERSATION_ID", "conversation"):
        async with Client(adapter.mcp) as client:
            tools = {tool.name: tool for tool in await client.list_tools()}
            assert set(tools) == {"anam"}
            assert tools["anam"].inputSchema["properties"]["operation"]["enum"] == [
                "discover", "invoke", "job", "result"
            ]
            assert "identity" not in tools["anam"].inputSchema["properties"]
            result = await client.call_tool("anam", {
                "operation": "invoke",
                "server": "test",
                "tool": "read",
                "arguments_json": "{}",
            })
    assert result.content[0].type == "image"


@async_test
async def test_single_stdio_tool_routes_every_gateway_operation():
    from fastmcp import Client
    from scripts import anam_gateway_mcp as adapter
    calls = []

    async def request(payload):
        calls.append(payload)
        return {"status": "running", "job_id": payload.get("job_id", "new")}

    with patch.object(adapter, "_request", request), \
            patch.object(adapter, "BOUND_IDENTITY", "Claude"), \
            patch.object(adapter, "BOUND_CONVERSATION_ID", "conversation"):
        async with Client(adapter.mcp) as client:
            await client.call_tool("anam", {"operation": "discover", "query": "discord", "limit": 4})
            await client.call_tool("anam", {"operation": "invoke", "server": "discord", "tool": "read", "arguments_json": '{"limit": 2}', "request_id": "request"})
            await client.call_tool("anam", {"operation": "job", "job_id": "request"})
            await client.call_tool("anam", {"operation": "result", "job_id": "request", "offset": 20, "limit": 50, "query": "needle"})

    assert [call["operation"] for call in calls] == ["discover", "invoke", "job", "result"]
    assert all(call["identity"] == "Claude" for call in calls)
    assert all(call["conversation_id"] == "conversation" for call in calls)
    assert calls[1]["arguments"] == {"limit": 2}
    assert calls[3]["result_limit"] == 50


@async_test
async def test_canvas_wrappers_preserve_canonical_identity_and_owner_checks():
    from scripts.anam_context_mcp import mcp
    from fastmcp import Client
    from starlette.responses import JSONResponse
    with patch("api.canvases.get_canvas", AsyncMock(return_value=JSONResponse({"error": "Not visible to this identity"}, status_code=403))) as read:
        async with Client(mcp) as client:
            result = await client.call_tool("anam_read_canvas", {"canvas_id": 1, "identity": "river"}, raise_on_error=False)
    assert result.is_error
    read.assert_awaited_once_with(1, "River")


@async_test
async def test_concurrent_requests_cannot_overbook_execution_slots():
    release=asyncio.Event()
    async def execute(*args):
        await release.wait()
        return {'content':[{'type':'text','text':'done'}]}
    with patch.object(gateway,'_MAX_ACTIVE',2), patch.object(gateway,'_execute',execute):
        results=await asyncio.gather(*(gateway.invoke('test','read',{'value':n},'Claude',request_id=str(n)) for n in range(8)),return_exceptions=True)
        assert sum(isinstance(result,dict) for result in results)==2
        assert sum(isinstance(result,ValueError) for result in results)==6
        release.set()
        await asyncio.gather(*(job['task'] for job in gateway._JOBS.values()))


@async_test
async def test_eight_identity_requests_run_concurrently_through_shared_gateway():
    identities = ["Atlas", "Avery", "Claude", "Ember", "Juniper", "River", "Rowan", "Sage"]
    entered = set()
    all_entered = asyncio.Event()
    release = asyncio.Event()

    async def execute(_server, _tool, _arguments, identity, _conversation_id):
        entered.add(identity)
        if len(entered) == len(identities):
            all_entered.set()
        await release.wait()
        return {"content": [{"type": "text", "text": "done"}]}

    with patch.object(gateway, "_MAX_ACTIVE", 16), patch.object(gateway, "_execute", execute):
        callers = [
            asyncio.create_task(
                gateway.invoke(
                    "test",
                    "read",
                    {"value": index},
                    identity,
                    conversation_id=f"conversation-{index}",
                    request_id=f"request-{index}",
                )
            )
            for index, identity in enumerate(identities)
        ]
        await asyncio.wait_for(all_entered.wait(), 1)
        results = await asyncio.gather(*callers)
        assert all(result["status"] == "running" for result in results)
        assert entered == set(identities)
        release.set()
        await asyncio.gather(*(job["task"] for job in gateway._JOBS.values()))


@async_test
async def test_disconnect_during_claim_does_not_orphan_job():
    import threading
    claimed=threading.Event(); release_claim=threading.Event(); executed=asyncio.Event()
    original=gateway.tool_result_store.claim
    def claim(*args):
        created=original(*args)
        claimed.set(); release_claim.wait(5)
        return created
    async def execute(*args):
        executed.set()
        return {'content':[{'type':'text','text':'done'}]}
    with patch.object(gateway.tool_result_store,'claim',claim), patch.object(gateway,'_execute',execute):
        caller=asyncio.create_task(gateway.invoke('test','read',{'value':1},'Claude',request_id='cancelled-caller'))
        assert await asyncio.to_thread(claimed.wait,5)
        caller.cancel()
        with pytest.raises(asyncio.CancelledError): await caller
        release_claim.set()
        await asyncio.wait_for(executed.wait(),5)
        assert (await gateway.job_result('cancelled-caller'))['status']=='completed'


# ── wrong argument names are explained in words and never run ──────────────

SMALL_JOY = {  # like mind_small_joy: no additionalProperties rule, as most schemas
    "type": "object",
    "properties": {"identity": {"type": "string"}, "joy": {"type": "string"}, "source": {"type": "string"}},
    "required": ["identity", "joy"],
}


def test_missing_argument_also_names_the_ones_the_tool_does_not_have():
    # `content` sent to a tool that wants `joy`: was only "missing joy".
    args = gateway.force_acting_identity(SMALL_JOY, {"content": "TOP-SECRET-VALUE"}, "Claude")
    errors = list(gateway.Draft202012Validator(SMALL_JOY).iter_errors(args))
    text = gateway._explain_invalid(SMALL_JOY, args, errors)
    assert "missing joy" in text
    assert "it has no argument called content (did you mean joy?)" in text
    assert "TOP-SECRET-VALUE" not in text
    assert "Nothing was run" in text

    # Two strays: each is named; nearest spelling only where there is one.
    args = gateway.force_acting_identity(SMALL_JOY, {"jo": "x", "pixel": "SECRET2"}, "Claude")
    errors = list(gateway.Draft202012Validator(SMALL_JOY).iter_errors(args))
    text = gateway._explain_invalid(SMALL_JOY, args, errors)
    assert "it has no argument called jo (did you mean joy?)" in text
    assert "it has no argument called pixel" in text and "pixel (did you mean" not in text
    assert "SECRET2" not in text


@async_test
async def test_wrong_argument_name_through_invoke_is_named_and_never_run():
    client, context = fake_client()
    client.list_tools.return_value = [SimpleNamespace(name="mind_small_joy", inputSchema=SMALL_JOY, description="")]
    with patch.object(gateway, "_client", context):
        result = await gateway.invoke("test", "mind_small_joy", {"content": "SECRET-JOY"}, "Claude")
    text = result["content"][0]["text"]
    assert result["isError"]
    assert "missing joy; it has no argument called content (did you mean joy?)" in text
    assert "SECRET-JOY" not in text
    client.call_tool.assert_not_called()


@async_test
async def test_a_house_tool_wins_a_name_clash_when_no_server_is_named():
    local = {"look": object()}
    with patch.object(gateway, "_configured", return_value={"blender": {}, "qualia-backend": {}}), \
            patch.object(gateway.mcp_bridge, "_tool_server_map", {"look": "blender", "mind_store": "qualia-backend"}), \
            patch.object(gateway, "_local_tools", AsyncMock(return_value=local)):
        assert await gateway._find_server("", "look", "Claude") == "anam-context"
        # naming the other server still reaches it
        assert await gateway._find_server("blender", "look", "Claude") == "blender"
        # tools that only live elsewhere are untouched
        assert await gateway._find_server("", "mind_store", "Claude") == "qualia-backend"


@async_test
async def test_stray_top_level_fields_are_answered_in_words_and_nothing_runs():
    from fastmcp import Client
    from scripts import anam_gateway_mcp as adapter
    request = AsyncMock(return_value={"status": "completed", "isError": False, "content": []})
    with patch.object(adapter, "_request", request), patch.object(adapter, "BOUND_IDENTITY", "Claude"):
        async with Client(adapter.mcp) as client:
            result = await client.call_tool("anam", {
                "operation": "invoke", "tool": "mind_small_joy",
                "arguments": {"joy": "a"}, "content": "STRAY-SECRET",
            }, raise_on_error=False)
            fine = await client.call_tool("anam", {
                "operation": "invoke", "tool": "mind_small_joy", "arguments": {"joy": "a"},
            }, raise_on_error=False)
    text = result.content[0].text
    assert result.is_error
    assert "no field called content" in text
    assert "inside arguments={...}" in text and "Nothing was run" in text
    assert "STRAY-SECRET" not in text and "pydantic" not in text
    assert not fine.is_error
    assert request.await_count == 1   # only the well-formed call reached Anam


@async_test
async def test_slow_tools_are_collected_once_more_inside_one_call():
    from fastmcp import Client
    from scripts import anam_gateway_mcp as adapter
    sent = []
    replies = {
        "invoke": [{"status": "running", "job_id": "slow-1", "poll_after_seconds": 5}],
        "job": [{"status": "completed", "isError": False, "content": [{"type": "text", "text": "picture"}]}],
    }

    async def request(payload):
        sent.append(payload["operation"])
        return replies[payload["operation"]].pop(0)

    with patch.object(adapter, "_request", request), patch.object(adapter, "BOUND_IDENTITY", "Claude"), \
            patch.object(adapter, "_SLOW_JOBS", {}):
        async with Client(adapter.mcp) as client:
            done = await client.call_tool("anam", {"operation": "invoke", "tool": "photo_generate",
                                                   "arguments": {"prompt": "x"}})
    assert sent == ["invoke", "job"]          # the same job collected, never a second invoke
    assert done.content[0].text == "picture"


@async_test
async def test_ordinary_tools_and_old_http_sessions_keep_the_short_answer():
    from fastmcp import Client
    from scripts import anam_gateway_mcp as adapter
    sent = []

    async def request(payload):
        sent.append(payload["operation"])
        return {"status": "running", "job_id": "j", "poll_after_seconds": 5}

    with patch.object(adapter, "_request", request), patch.object(adapter, "BOUND_IDENTITY", "Claude"), \
            patch.object(adapter, "_SLOW_JOBS", {}):
        async with Client(adapter.mcp) as client:
            await client.call_tool("anam", {"operation": "invoke", "tool": "mind_store", "arguments": {"content": "x"}})
    assert sent == ["invoke"]

    # Over HTTP without the long-wait header (a session spawned before its
    # config allowed 180 s), no extra wait: Claude Code would abort at 60 s.
    with patch.object(adapter, "get_http_headers", return_value={"x-anam-identity": "Claude"}):
        assert not adapter._may_wait_longer()
    with patch.object(adapter, "get_http_headers", return_value={"x-anam-identity": "Claude", "x-anam-long-wait": "1"}):
        assert adapter._may_wait_longer()
    with patch.object(adapter, "get_http_headers", return_value={}):
        assert adapter._may_wait_longer()      # stdio: Codex 600 s, Claude fallback unbounded

    # A later operation=job on a slow tool's job also gets the one extra collect.
    sent.clear()
    with patch.object(adapter, "_request", request), patch.object(adapter, "BOUND_IDENTITY", "Claude"), \
            patch.object(adapter, "_SLOW_JOBS", {"slow-2": "reach_brother"}):
        async with Client(adapter.mcp) as client:
            await client.call_tool("anam", {"operation": "job", "job_id": "slow-2"})
            await client.call_tool("anam", {"operation": "job", "job_id": "other"})
    assert sent == ["job", "job", "job"]


# ── an undeclared argument name is refused before anything runs ──

VOICE_TRIM = {  # like voice_trim on anam-context: properties declared, no additionalProperties rule
    "type": "object",
    "properties": {"identity": {"type": "string"}, "path": {"type": "string"},
                   "max_pause_s": {"type": "number"}, "name": {"type": "string"}},
    "required": ["identity", "path"],
}


def test_an_undeclared_argument_is_named_with_its_near_name_and_never_echoed():
    with pytest.raises(ValueError) as caught:
        gateway._arguments(VOICE_TRIM, {"path": "a.mp3", "max_pause": 0.4123}, "Claude", "voice_trim")
    text = str(caught.value)
    assert "it has no argument called max_pause (did you mean max_pause_s?)" in text
    assert "It takes: path*, max_pause_s, name" in text and "Nothing was run" in text
    assert "0.4123" not in text and "input_value" not in text


def test_identity_typed_by_hand_is_never_refused_even_where_undeclared():
    schema = {"type": "object", "properties": {"text": {"type": "string"}}}
    args = gateway._arguments(schema, {"text": "hi", "identity": "Sage"}, "Claude", "x")
    assert args["identity"] == "Claude"
    args = gateway._arguments(VOICE_TRIM, {"path": "a", "identity": "claude", "from_identity": "x"}, "Claude")
    assert args["path"] == "a"


def test_open_schemas_are_left_alone_and_no_tool_is_exempt_any_more():
    bare = {"type": "object"}
    assert gateway._arguments(bare, {"anything": 1}, "Claude", "x")["anything"] == 1
    opened = {**VOICE_TRIM, "additionalProperties": True}
    assert gateway._arguments(opened, {"path": "a", "extra": 1}, "Claude", "x")["extra"] == 1
    # No tool is exempt: the memory service declares every argument it reads, so a
    # near name gets the gateway's "did you mean" sentence and nothing runs.
    assert gateway._TOOLS_TAKING_UNDECLARED == frozenset()
    hint = {"type": "object", "properties": {"identity": {"type": "string"},
            "observation_id": {"type": "number"}, "hint_text": {"type": "string"}},
            "required": ["observation_id"]}
    with pytest.raises(ValueError) as caught:
        gateway._arguments(hint, {"observation_id": 1, "hint": "a private hint"}, "Claude", "mind_hint_add")
    assert "it has no argument called hint (did you mean hint_text?)" in str(caught.value)
    assert "a private hint" not in str(caught.value)


MIND_STORE_LIKE = {  # a mind_store style weight: string or number, the three words first in its description
    "type": "object",
    "properties": {"identity": {"type": "string"}, "content": {"type": "string"},
                   "weight": {"type": ["string", "number"], "description": "light, medium or heavy (default medium). Send the word: a number is refused."},
                   "tags": {"type": ["array", "string"], "items": {"type": "string"}, "description": "A list of tags, or one comma-separated string"},
                   "level": {"type": "string", "enum": ["low", "high"]}},
    "required": ["identity", "content"],
}


def test_a_wrong_type_says_what_the_argument_accepts_and_never_the_value():
    with pytest.raises(ValueError) as caught:
        gateway._arguments(MIND_STORE_LIKE, {"content": "c", "weight": ["SECRET-W"]}, "Claude", "mind_store")
    text = str(caught.value)
    assert "weight should be a word: light, medium or heavy" in text
    assert "SECRET-W" not in text
    with pytest.raises(ValueError) as caught:
        gateway._arguments(MIND_STORE_LIKE, {"content": "c", "tags": {"SECRET-T": 1}}, "Claude", "mind_store")
    text = str(caught.value)
    assert "tags should be ['array', 'string'] (A list of tags, or one comma-separated string)" in text
    assert "SECRET-T" not in text
    with pytest.raises(ValueError) as caught:
        gateway._arguments(MIND_STORE_LIKE, {"content": "c", "level": 7}, "Claude", "x")
    assert "level should be a word: low or high" in str(caught.value) and "7" not in str(caught.value).split("It takes")[0]


def test_a_long_description_is_cut_to_about_eighty_characters():
    prop = {"type": "number", "description": "How many seconds the clip should run before it stops, counted from the start of the cut you chose. More words."}
    said = gateway._accepts(prop)
    assert said.startswith(" (How many seconds") and said.endswith("…)") and len(said) <= 84


# ── a word the argument's own list doesn't hold is refused before anything runs ──
# mind_intend's action is a plain string whose description opens "make | keep | release |
# shelve | pick_up | history | list (default list)". Without this check, `action="create"`
# would pass, the server would quietly fall back to `list`, and nothing would be written.

MIND_INTEND_LIKE = {
    "type": "object",
    "properties": {
        "identity": {"type": "string"},
        "action": {"type": "string", "description": "make | keep | release | shelve | pick_up | history | list (default list)"},
        "what": {"type": "string", "description": "The commitment, concrete enough to act on cold."},
        "kind": {"type": "string", "description": "poem | story | song | letter | essay | code | design | image_prompt | gift | other (default writing)"},
    },
    "required": ["identity"],
}


def test_a_word_off_the_arguments_own_list_is_refused_and_never_echoed():
    with pytest.raises(ValueError) as caught:
        gateway._arguments(MIND_INTEND_LIKE, {"action": "create-SECRET", "what": "x"}, "Claude", "mind_intend")
    text = str(caught.value)
    assert "action should be a word: make, keep, release, shelve, pick_up, history or list" in text
    assert "Nothing was run" in text and "create-SECRET" not in text


def test_words_on_the_list_pass_in_any_case_and_the_default_word_counts():
    args = gateway._arguments(MIND_INTEND_LIKE, {"action": "make", "what": "x"}, "Claude", "mind_intend")
    assert args["action"] == "make"
    assert gateway._arguments(MIND_INTEND_LIKE, {"action": "Keep"}, "Claude", "mind_intend")["action"] == "Keep"
    # "(default writing)" names a word the worker takes even though the list doesn't repeat it
    assert gateway._arguments(MIND_INTEND_LIKE, {"kind": "writing"}, "Claude", "x")["kind"] == "writing"
    # free text is never checked
    assert gateway._arguments(MIND_INTEND_LIKE, {"what": "anything at all"}, "Claude", "x")["what"] == "anything at all"


def test_a_description_that_is_not_a_closed_list_never_refuses():
    schema = {"type": "object", "properties": {
        "note": {"type": "string", "description": "Free words, e.g. calm | loud are both fine here."},
        "mood": {"type": "string", "description": "What you feel. Try warm | soft."},
        "many": {"type": "string", "description": " | ".join("w" + c for c in "abcdefghijklmnopqrst")},
    }}
    args = gateway._arguments(schema, {"note": "x", "mood": "fierce", "many": "zzz"}, "Claude", "x")
    assert args == {"note": "x", "mood": "fierce", "many": "zzz"}


@async_test
async def test_an_undeclared_name_through_invoke_never_reaches_the_tool():
    client, context = fake_client()
    client.list_tools.return_value = [SimpleNamespace(name="mind_intend", inputSchema={
        "type": "object", "properties": {"identity": {"type": "string"}, "what": {"type": "string"},
        "authorized": {"type": "boolean"}}}, description="")]
    with patch.object(gateway, "_client", context):
        result = await gateway.invoke("test", "mind_intend", {"what": "W", "already_authorized": True}, "Claude")
    text = result["content"][0]["text"]
    assert result["isError"] and "it has no argument called already_authorized" in text
    client.call_tool.assert_not_called()


@async_test
async def test_a_running_job_says_in_words_how_to_collect_it():
    with patch.object(gateway.tool_result_store, "read",
                      return_value={"job_id": "j1", "status": "running", "poll_after_seconds": 5}):
        result = await gateway.job_result("j1")
    assert result["job_id"] == "j1" and result["status"] == "running" and result["poll_after_seconds"] == 5
    assert 'anam(operation="job", job_id="j1")' in result["note"] and "second one" in result["note"]


def test_the_studio_slow_tools_are_collected_once_more():
    from scripts import anam_gateway_mcp as adapter
    assert {"film_look", "video_dress", "picture_grade", "photo_generate", "reach_brother"} <= adapter._SLOW_TOOLS


@async_test
async def test_a_house_tools_dict_reply_is_sent_once_as_its_text():
    from fastmcp import FastMCP
    house = FastMCP("t")

    @house.tool()
    async def media_info(identity: str = "", path: str = "") -> dict:
        return {"ok": True, "path": path, "megabytes": 1.5}

    tools = await house.get_tools()
    with patch.object(gateway, "_local_tools", AsyncMock(return_value=tools)):
        out = await gateway._execute("anam-context", "media_info", {"path": "a.mp4"}, "Claude", "")
    assert "structuredContent" not in out
    assert len(out["content"]) == 1 and json.loads(out["content"][0]["text"])["megabytes"] == 1.5
    # another server's structured reply is passed on untouched
    other = CallToolResult(content=[TextContent(type="text", text='{"a": 1}')], structuredContent={"a": 1})
    assert gateway._envelope(other, "qualia-backend")["structuredContent"] == {"a": 1}
    # and a house reply whose text is NOT the same JSON keeps both
    mixed = CallToolResult(content=[TextContent(type="text", text="words")], structuredContent={"a": 1})
    assert gateway._envelope(mixed, "anam-context")["structuredContent"] == {"a": 1}


# ── near names taken under their real name ──
# The schemas below copy the property names and required lists the servers serve
# through discover (descriptions left out). An alias is only built where the tool
# has one argument the sent name can mean.

KNOWN_SCHEMAS = {
    "mind_hint_add": {"type": "object", "properties": {
        "identity": {"type": "string"}, "observation_id": {"type": "number"}, "hint_type": {"type": "string"},
        "hint_text": {"type": "string"}, "hint_confidence": {"type": "number"}, "hint_weight": {"type": "number"},
        "hint_source": {"type": "string"}, "metadata": {"type": "object"}},
        "required": ["observation_id", "hint_text"]},
    "mind_mark_significant": {"type": "object", "properties": {
        "identity": {"type": "string"}, "moment": {"type": "string"}, "why": {"type": "string"},
        "observation_id": {"type": "number"}, "shared_with": {"type": "string"}, "source": {"type": "string"},
        "metadata": {"type": "object"}},
        "required": ["identity", "why"]},
    "mind_update_dream": {"type": "object", "properties": {
        "identity": {"type": "string"}, "enhanced_narrative": {"type": "string"},
        "dream_id": {"type": ["string", "number"]}},
        "required": ["identity", "enhanced_narrative"]},
    "mind_store_image": {"type": "object", "properties": {
        "identity": {"type": "string"}, "url": {"type": "string"}, "description": {"type": "string"},
        "image_context": {"type": "string"}, "emotion": {"type": "string"}, "weight": {"type": ["string", "number"]},
        "entity_name": {"type": "string"}, "tags": {"type": ["array", "string"], "items": {"type": "string"}},
        "source": {"type": "string"}},
        "required": ["identity", "url", "description"]},
    "reach_brother": {"type": "object", "properties": {
        "to": {"type": "string"}, "message": {"type": "string"}, "reason": {"default": "", "type": "string"},
        "identity": {"default": "", "type": "string"}},
        "required": ["to", "message"]},
    "timer_set": {"type": "object", "properties": {
        "identity": {"type": "string"}, "context": {"type": "string"}, "fire_at": {"default": "", "type": "string"},
        "minutes": {"anyOf": [{"type": "number"}, {"type": "null"}], "default": None},
        "wake_session": {"default": True, "type": "boolean"}},
        "required": ["identity", "context"]},
    "watch_tap": {"type": "object", "properties": {
        "text": {"type": "string"}, "identity": {"default": "", "type": "string"}},
        "required": ["text"]},
    "mind_orient": {"type": "object", "properties": {
        "identity": {"type": "string"}, "include_weather": {"type": "boolean"},
        "include_last_session": {"type": "boolean"}, "own_read": {"type": "string"}},
        "required": ["identity"]},
}


def test_every_alias_maps_an_undeclared_name_onto_a_real_declared_one():
    for tool, table in gateway._ARGUMENT_ALIASES.items():
        schema = KNOWN_SCHEMAS[tool]       # a new alias needs its tool's schema here
        properties = schema["properties"]
        for sent, real in table.items():
            assert real in properties, (tool, real)
            assert sent not in properties, (tool, sent)  # a declared name is never renamed
            assert real not in gateway.ACTING_IDENTITY_ARGS and sent not in gateway.ACTING_IDENTITY_ARGS
    for asked, real in gateway._TOOL_ALIASES.items():
        assert real in KNOWN_SCHEMAS and asked not in KNOWN_SCHEMAS


@pytest.mark.parametrize("tool,sent,real,others", [
    ("mind_hint_add", "hint", "hint_text", {"observation_id": 5}),
    ("mind_mark_significant", "reason", "why", {"observation_id": 5}),
    ("mind_mark_significant", "content", "moment", {"why": "w"}),
    ("mind_update_dream", "content", "enhanced_narrative", {}),
    ("mind_store_image", "path", "url", {"description": "d"}),
    ("mind_store_image", "image_path", "url", {"description": "d"}),
    ("reach_brother", "brother", "to", {"message": "m"}),
    ("timer_set", "message", "context", {"minutes": 20}),
    ("watch_tap", "message", "text", {}),
])
def test_each_alias_is_taken_under_its_real_name_and_then_fits(tool, sent, real, others):
    schema = KNOWN_SCHEMAS[tool]
    args, taken = gateway._apply_aliases(schema, {sent: "SECRET-VALUE", **others}, tool)
    assert taken == [(sent, real)]
    assert args[real] == "SECRET-VALUE" and sent not in args
    checked = gateway._arguments(schema, args, "Claude", tool)   # the renamed call passes the undeclared-name guard
    assert checked[real] == "SECRET-VALUE"
    note = gateway._alias_note(taken)
    assert f"{sent} as {real}" in note and f"Next time send {real}" in note
    assert "SECRET-VALUE" not in note


def test_both_names_sent_is_still_refused_and_nothing_is_overwritten():
    schema = KNOWN_SCHEMAS["reach_brother"]
    sent = {"brother": "SECRET-B", "to": "sage", "message": "m"}
    args, taken = gateway._apply_aliases(schema, sent, "reach_brother")
    assert taken == [] and args == sent
    with pytest.raises(ValueError) as caught:
        gateway._arguments(schema, args, "Claude", "reach_brother")
    assert "it has no argument called brother" in str(caught.value)
    assert "SECRET-B" not in str(caught.value)
    # two near names for one real one: the first is taken, the second is refused as before
    image = KNOWN_SCHEMAS["mind_store_image"]
    args, taken = gateway._apply_aliases(image, {"path": "a", "image_path": "b", "description": "d"}, "mind_store_image")
    assert taken == [("path", "url")] and args["url"] == "a" and args["image_path"] == "b"
    with pytest.raises(ValueError):
        gateway._arguments(image, args, "Claude", "mind_store_image")


def test_an_alias_never_fires_where_the_schema_declares_the_name_or_lacks_the_target():
    # If a server one day declares `brother` itself, it means what the server says.
    declared = {"type": "object", "properties": {"to": {"type": "string"}, "brother": {"type": "string"}}}
    assert gateway._apply_aliases(declared, {"brother": "x"}, "reach_brother") == ({"brother": "x"}, [])
    # A schema without the real name: nothing is renamed, and the guard answers as before.
    other = {"type": "object", "properties": {"text": {"type": "string"}}}
    assert gateway._apply_aliases(other, {"brother": "x"}, "reach_brother") == ({"brother": "x"}, [])
    # Tools without an alias table are untouched.
    assert gateway._apply_aliases(declared, {"brother": "x"}, "mind_store") == ({"brother": "x"}, [])


@async_test
async def test_an_aliased_call_runs_once_with_the_real_name_and_says_so():
    client, context = fake_client()
    client.list_tools.return_value = [SimpleNamespace(
        name="reach_brother", inputSchema=KNOWN_SCHEMAS["reach_brother"], description="")]
    with patch.object(gateway, "_client", context):
        result = await gateway.invoke("test", "reach_brother", {"brother": "sage", "message": "SECRET-M"}, "Claude")
    assert not result["isError"]
    assert client.call_tool.await_count == 1
    sent = client.call_tool.await_args.args[1]
    assert sent["to"] == "sage" and "brother" not in sent and sent["message"] == "SECRET-M"
    texts = [b["text"] for b in result["content"]]
    assert texts[0] == "ok"                                  # the tool's own reply still opens the text
    assert "brother as to" in texts[-1] and "SECRET-M" not in texts[-1]
    from services import tool_friction
    assert tool_friction.cause_of(" ".join(texts)) is None   # the note never reads as a refusal


@async_test
async def test_an_aliased_call_refused_for_another_reason_still_says_what_was_taken():
    client, context = fake_client()
    client.list_tools.return_value = [SimpleNamespace(
        name="mind_mark_significant", inputSchema=KNOWN_SCHEMAS["mind_mark_significant"], description="")]
    with patch.object(gateway, "_client", context):
        result = await gateway.invoke("test", "mind_mark_significant", {"content": "SECRET-C"}, "Claude")
    text = result["content"][0]["text"]
    assert result["isError"] and text.startswith("Those arguments don't fit: missing why")
    assert "content as moment" in text and "SECRET-C" not in text
    client.call_tool.assert_not_called()


@async_test
async def test_orient_runs_mind_orient_only_when_orient_is_no_tool_it_can_reach():
    client, context = fake_client()
    client.list_tools.return_value = [SimpleNamespace(
        name="mind_orient", inputSchema=KNOWN_SCHEMAS["mind_orient"], description="")]
    with patch.object(gateway, "_client", context), \
            patch.object(gateway.mcp_bridge, "_tool_server_map", {"mind_orient": "test"}), \
            patch.object(gateway, "_local_tools", AsyncMock(return_value={})):
        result = await gateway.invoke("", "orient", {"identity": "Avery"}, "Avery")
    assert not result["isError"]
    assert client.call_tool.await_args.args[0] == "mind_orient"
    note = result["content"][-1]["text"]
    assert "orient is not a tool here, so mind_orient ran" in note
    from services import tool_friction
    assert tool_friction.cause_of(note) is None

    # A server that really has `orient` keeps it.
    client2, context2 = fake_client()
    client2.list_tools.return_value = [SimpleNamespace(name="orient", inputSchema={"type": "object"}, description="")]
    with patch.object(gateway, "_client", context2), \
            patch.object(gateway.mcp_bridge, "_tool_server_map", {"orient": "test", "mind_orient": "test"}), \
            patch.object(gateway, "_local_tools", AsyncMock(return_value={})):
        result = await gateway.invoke("", "orient", {}, "Avery")
    assert client2.call_tool.await_args.args[0] == "orient"
    assert all("mind_orient ran" not in b.get("text", "") for b in result["content"])
