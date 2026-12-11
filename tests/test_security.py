"""Server-level safety properties."""

import json

import httpx
import pytest
import respx
from fastmcp import Client
from fastmcp.exceptions import ToolError

from espn_mcp import server
from espn_mcp.espn import EspnClient
from tests.conftest import LEAGUE_URL


@pytest.fixture
def client(settings):
    espn = EspnClient(settings)
    server.set_client_for_tests(espn)
    yield espn
    server.set_client_for_tests(None)


async def test_every_tool_is_read_only_except_the_app_only_settings_saver():
    async with Client(server.mcp) as c:
        tools = await c.list_tools()
    for t in tools:
        if t.name == "fantasy_save_settings":
            continue
        assert t.annotations is not None and t.annotations.read_only_hint is True, t.name
        assert not t.annotations.destructive_hint, t.name


async def test_cookie_saving_tool_is_hidden_from_the_model():
    async with Client(server.mcp) as c:
        tool = next(t for t in await c.list_tools() if t.name == "fantasy_save_settings")
    assert tool.meta["ui"]["visibility"] == ["app"]


def test_instructions_forbid_cookies_in_chat_and_flag_untrusted_text():
    text = server.INSTRUCTIONS
    assert "untrusted" in text and "Never ask the user to paste" in text
    assert "you may call it directly" not in text


@respx.mock
async def test_malicious_team_name_is_stripped_of_hidden_characters(client, league_json):
    league_json["teams"][0]["name"] = "Evil​‮ Team\U000e0049 " + "A" * 10_000
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=league_json))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_standings", {})
    blob = json.dumps(result.data, ensure_ascii=False)
    assert "​" not in blob and "‮" not in blob and "\U000e0049" not in blob
    assert max(len(t["name"]) for t in result.data["teams"]) <= 4000


@respx.mock
async def test_cookie_values_in_upstream_error_bodies_are_redacted(client, settings):
    from espn_mcp import safety

    safety.register_secrets(settings.espn_s2, settings.swid)
    respx.get(LEAGUE_URL).mock(
        return_value=httpx.Response(500, text=f"debug: espn_s2={settings.espn_s2} swid={settings.swid}")
    )
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError) as exc:
            await c.call_tool("fantasy_whoami", {})
    msg = str(exc.value)
    assert settings.espn_s2 not in msg and settings.swid not in msg and "[redacted]" in msg


@respx.mock
async def test_fantasy_cookies_only_sent_to_fantasy_host(client, league_json):
    route = respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=league_json))
    async with Client(server.mcp) as c:
        await c.call_tool("fantasy_whoami", {})
    assert route.calls.last.request.url.host == "lm-api-reads.fantasy.espn.com"


def test_middleware_redacts_secrets_inside_json_results():
    import json as _json

    from mcp.types import TextContent
    from fastmcp.tools import ToolResult

    from espn_mcp import safety
    from espn_mcp.middleware import _clean_result

    safety.register_secrets("SECRETCOOKIEVALUE123")
    payload = {"ok": False, "error": "ESPN returned HTTP 500: echo SECRETCOOKIEVALUE123"}
    result = _clean_result(ToolResult(content=[TextContent(type="text", text=_json.dumps(payload))],
                                      structured_content=payload))
    assert "SECRETCOOKIEVALUE123" not in result.content[0].text
    assert _json.loads(result.content[0].text)["error"].endswith("[redacted]")
    assert "SECRETCOOKIEVALUE123" not in _json.dumps(result.structured_content)
