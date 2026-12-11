import dataclasses
import json

import httpx
import pytest
import respx
from fastmcp import Client
from fastmcp.exceptions import ToolError

from espn_mcp import server
from espn_mcp.espn import EspnClient
from espn_mcp.server import INSTRUCTIONS
from espn_mcp.shapes import shape_player_card
from tests.conftest import ACTIVITY_URL, LEAGUE_URL, PLAYERS_URL, SEASON_URL


@pytest.fixture
def client(settings):
    espn = EspnClient(settings)
    server.set_client_for_tests(espn)
    yield espn
    server.set_client_for_tests(None)


@pytest.fixture
def no_client():
    server.set_client_for_tests(None)
    yield
    server.set_client_for_tests(None)


@respx.mock
async def test_whoami_tool(client, league_json):
    route = respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=league_json))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_whoami", {})
    assert result.data["team_name"] == "My Squad"
    assert result.data["league_name"] == "Test League"
    # League name only comes back with mSettings; mTeam alone has no "settings" key.
    assert route.calls.last.request.url.params.get_list("view") == ["mTeam", "mSettings"]


@respx.mock
async def test_get_my_team_tool(client, league_json):
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=league_json))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_my_team", {})
    assert result.data["team_id"] == 3
    assert len(result.data["roster"]) == 3


@respx.mock
async def test_tool_surfaces_auth_error(client):
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(401, text="nope"))
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError, match="cookies"):
            await c.call_tool("fantasy_whoami", {})


@respx.mock
async def test_tool_surfaces_bad_configured_team_id(settings, league_json):
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=league_json))
    server.set_client_for_tests(EspnClient(dataclasses.replace(settings, team_id=42)))
    try:
        async with Client(server.mcp) as c:
            with pytest.raises(ToolError, match="saved team id 42"):
                await c.call_tool("fantasy_get_my_team", {})
    finally:
        server.set_client_for_tests(None)


@respx.mock
async def test_get_matchup_tool(client, matchup_json):
    route = respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=matchup_json))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_matchup", {})
    assert result.data["week"] == 1
    assert result.data["my_team"]["team_id"] == 12
    assert result.data["opponent"]["team_id"] == 11
    assert len(result.data["my_team"]["roster"]) == 4
    views = route.calls.last.request.url.params.get_list("view")
    assert views == ["mMatchup", "mMatchupScore", "mTeam"]


@respx.mock
async def test_get_matchup_tool_missing_period_is_tool_error(client, matchup_json):
    del matchup_json["status"]
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=matchup_json))
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError, match="currentMatchupPeriod"):
            await c.call_tool("fantasy_get_matchup", {})


@respx.mock
async def test_get_matchup_tool_bye_week_is_tool_error(client, matchup_json):
    matchup_json["status"]["currentMatchupPeriod"] = 2
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=matchup_json))
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError, match="week 2"):
            await c.call_tool("fantasy_get_matchup", {})


@respx.mock
async def test_get_free_agents_tool(client, free_agents_json):
    route = respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=free_agents_json))
    async with Client(server.mcp) as c:
        result = await c.call_tool(
            "fantasy_get_free_agents", {"position": "rb", "limit": 5, "sort": "projected"}
        )
    assert result.data["week"] == 1
    assert result.data["position"] == "RB"
    assert result.data["sort"] == "projected"
    assert [p["name"] for p in result.data["players"]] == ["Waiver Back", "Sparse Receiver"]
    assert result.data["players"][0]["rest_of_season_projected"] == 113.78

    req = route.calls.last.request
    assert req.url.params.get_list("view") == ["kona_player_info", "mStatus"]
    assert json.loads(req.headers["x-fantasy-filter"]) == {
        "players": {
            "filterStatus": {"value": ["FREEAGENT", "WAIVERS"]},
            "limit": 200,
            "filterSlotIds": {"value": [2]},
            "sortPercOwned": {"sortPriority": 1, "sortAsc": False},
        }
    }


@respx.mock
async def test_get_free_agents_defaults(client, free_agents_json):
    route = respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=free_agents_json))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_free_agents", {})
    assert result.data["position"] is None
    assert result.data["sort"] == "owned"
    sent = json.loads(route.calls.last.request.headers["x-fantasy-filter"])["players"]
    assert sent["limit"] == 10
    assert "filterSlotIds" not in sent
    assert sent["sortPercOwned"] == {"sortPriority": 1, "sortAsc": False}


@respx.mock
async def test_get_free_agents_missing_period_is_tool_error(client, free_agents_json):
    del free_agents_json["scoringPeriodId"]
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=free_agents_json))
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError, match="scoringPeriodId"):
            await c.call_tool("fantasy_get_free_agents", {})


@respx.mock
async def test_get_free_agents_invalid_position_is_tool_error(client):
    route = respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json={}))
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError, match="position must be one of"):
            await c.call_tool("fantasy_get_free_agents", {"position": "FLEX"})
    assert not route.called


@pytest.fixture
def cached_index(players_index):
    server.set_players_index_for_tests(players_index)
    yield players_index
    server.set_players_index_for_tests(None)


@respx.mock
async def test_get_player_by_name(client, cached_index, player_card_json, cached_schedules):
    route = respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=player_card_json))
    index_route = respx.get(PLAYERS_URL).mock(return_value=httpx.Response(200, json=[]))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_player", {"name": "jonathan taylor"})
    profile = json.loads(result.content[0].text)
    assert profile["player_id"] == 4242335
    assert profile["name"] == "Card Back"
    assert profile["owned_by"]["team_id"] == 12
    assert result.structured_content["$prefab"]["version"]
    assert result.structured_content["view"]["type"] == "Div"
    expected = shape_player_card(player_card_json["players"][0], player_card_json)
    assert {k: v for k, v in profile.items() if k not in ("game_log", "bye_week")} == {
        k: v for k, v in expected.items() if k != "game_log"
    }
    assert "\\u" not in result.content[0].text  # non-ASCII (e.g. em dashes) is not escaped
    assert not index_route.called  # cache injected, no index fetch
    req = route.calls.last.request
    assert req.url.params.get_list("view") == ["kona_playercard", "mTeam", "mStatus"]
    sent = json.loads(req.headers["x-fantasy-filter"])["players"]
    assert sent["filterIds"] == {"value": [4242335]}
    assert len(sent["filterStatsForTopScoringPeriodIds"]["additionalValue"]) == 21


@respx.mock
async def test_get_player_by_id_skips_index(client, player_card_json, cached_schedules):
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=player_card_json))
    index_route = respx.get(PLAYERS_URL).mock(return_value=httpx.Response(200, json=[]))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_player", {"player_id": 4242335})
    assert json.loads(result.content[0].text)["player_id"] == 4242335
    assert not index_route.called


@respx.mock
async def test_get_player_fetches_and_caches_index(client, players_index, player_card_json, cached_schedules):
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=player_card_json))
    index_route = respx.get(PLAYERS_URL).mock(return_value=httpx.Response(200, json=players_index))
    server.set_players_index_for_tests(None)
    try:
        async with Client(server.mcp) as c:
            await c.call_tool("fantasy_get_player", {"name": "Jonathan Taylor"})
            await c.call_tool("fantasy_get_player", {"name": "Jonathan Taylor"})
    finally:
        server.set_players_index_for_tests(None)
    assert index_route.call_count == 1


@respx.mock
@pytest.mark.parametrize("args", [{}, {"name": "x", "player_id": 1}])
async def test_get_player_requires_exactly_one_arg(client, args):
    route = respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json={}))
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError, match="exactly one of name or player_id"):
            await c.call_tool("fantasy_get_player", args)
    assert not route.called


@respx.mock
async def test_get_player_ambiguous_name_is_tool_error(client, cached_index):
    route = respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json={}))
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError, match="id 4572680"):
            await c.call_tool("fantasy_get_player", {"name": "tucker"})
    assert not route.called


@respx.mock
async def test_get_player_unknown_id_is_tool_error(client):
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json={"players": [], "teams": []}))
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError, match="no player with id 42"):
            await c.call_tool("fantasy_get_player", {"player_id": 42})


async def test_get_player_is_registered_as_an_app(client):
    async with Client(server.mcp) as c:
        tools = await c.list_tools()
    tool = next(t for t in tools if t.name == "fantasy_get_player")
    assert tool.meta["ui"]["resourceUri"].startswith("ui://prefab/")
    assert all("ui" not in (t.meta or {}) for t in tools if t.name not in ("fantasy_get_player", "fantasy_setup", "fantasy_save_settings"))


@respx.mock
async def test_get_player_card_failure_still_returns_json(client, player_card_json, monkeypatch, cached_schedules):
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=player_card_json))

    def boom(profile):
        raise RuntimeError("render bug")

    monkeypatch.setattr(server, "player_card", boom)
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_player", {"player_id": 4242335})
    assert json.loads(result.content[0].text)["player_id"] == 4242335
    assert not (result.structured_content or {}).get("$prefab")


@respx.mock
async def test_get_league_settings_tool(client, league_settings_json):
    route = respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=league_settings_json))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_league_settings", {})
    assert result.data["league_name"] == "Test League"
    assert result.data["scoring"]["ppr"] == 1
    assert result.data["roster"]["lineup"]["FLEX"] == 1
    assert route.calls.last.request.url.params.get_list("view") == ["mSettings"]


def test_instructions_name_both_config_locations():
    assert "Settings → Extensions" in INSTRUCTIONS
    assert ".env" in INSTRUCTIONS
    assert "server's .env file" not in INSTRUCTIONS


@pytest.fixture
def cached_schedules(pro_schedules_json):
    server.set_pro_schedules_for_tests(pro_schedules_json)
    yield pro_schedules_json
    server.set_pro_schedules_for_tests(None)


@respx.mock
async def test_get_projections_tool(client, cached_schedules, roster_settings_json, projections_json, monkeypatch):
    monkeypatch.setattr("espn_mcp.schedules._now_ms", lambda: 0)  # before the fixture's games
    def respond(request):
        views = request.url.params.get_list("view")
        if "kona_player_info" in views:
            return httpx.Response(200, json=projections_json)
        # Real ESPN only includes "owners" on teams when mTeam is requested.
        league = roster_settings_json
        if "mTeam" in views:
            league = {
                **league,
                "teams": [{**t, "owners": ["{ABCDEF12-3456-7890-ABCD-EF1234567890}"]} for t in league["teams"]],
            }
        return httpx.Response(200, json=league)

    route = respx.get(LEAGUE_URL).mock(side_effect=respond)
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_projections", {"week": 2})
    assert result.data["week"] == 2
    assert result.data["changes"]["start"][0]["name"] == "WR Bench"
    calls = [r.request for r in route.calls]
    assert calls[0].url.params.get_list("view") == ["mTeam", "mRoster", "mSettings"]
    assert calls[1].url.params.get_list("view") == ["kona_player_info"]
    assert calls[1].url.params["scoringPeriodId"] == "2"
    sent = json.loads(calls[1].headers["x-fantasy-filter"])["players"]["filterIds"]["value"]
    assert 4242335 in sent and len(sent) == 8


@respx.mock
async def test_get_projections_defaults_to_current_week(client, cached_schedules, roster_settings_json, projections_json):
    def respond(request):
        views = request.url.params.get_list("view")
        if "kona_player_info" in views:
            return httpx.Response(200, json=projections_json)
        # Real ESPN only includes "owners" on teams when mTeam is requested.
        league = roster_settings_json
        if "mTeam" in views:
            league = {
                **league,
                "teams": [{**t, "owners": ["{ABCDEF12-3456-7890-ABCD-EF1234567890}"]} for t in league["teams"]],
            }
        return httpx.Response(200, json=league)

    route = respx.get(LEAGUE_URL).mock(side_effect=respond)
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_projections", {})
    assert result.data["week"] == 1
    assert route.calls[1].request.url.params["scoringPeriodId"] == "1"


@respx.mock
@pytest.mark.parametrize("week", [0, 19])
async def test_get_projections_rejects_bad_week(client, week):
    route = respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json={}))
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError, match="week must be between 1 and 18"):
            await c.call_tool("fantasy_get_projections", {"week": week})
    assert not route.called


@respx.mock
async def test_get_standings_tool(client, standings_json):
    route = respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=standings_json))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_standings", {})
    assert route.calls.last.request.url.params.get_list("view") == ["mTeam", "mStandings", "mSettings"]
    assert [t["is_me"] for t in result.data["teams"]] == [True, False, False, False]
    assert result.data["teams"][0]["owner"] == "Alex Owner"


@respx.mock
async def test_get_standings_without_a_matching_team_still_returns(settings, standings_json):
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=standings_json))
    server.set_client_for_tests(EspnClient(dataclasses.replace(settings, swid="{NOBODY}")))
    try:
        async with Client(server.mcp) as c:
            result = await c.call_tool("fantasy_get_standings", {})
    finally:
        server.set_client_for_tests(None)
    assert len(result.data["teams"]) == 4 and not any(t["is_me"] for t in result.data["teams"])


@respx.mock
async def test_compare_players_tool(client, cached_index, cached_schedules, compare_json):
    route = respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=compare_json))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_compare_players", {"players": ["Jonathan Taylor", "4361370"], "week": 2})
    req = route.calls.last.request
    assert req.url.params.get_list("view") == ["kona_playercard", "mTeam", "mStatus"]
    assert req.url.params["scoringPeriodId"] == "2"
    assert json.loads(req.headers["x-fantasy-filter"])["players"]["filterIds"]["value"] == [4242335, 4361370]
    assert [p["name"] for p in result.data["players"]] == ["Compare Back", "Compare Receiver"]
    assert result.data["players"][0]["week"]["projected"] == 17.68
    assert "unresolved" not in result.data


@respx.mock
async def test_compare_players_default_week_reads_status_first(client, cached_index, cached_schedules, compare_json):
    def respond(request):
        views = request.url.params.get_list("view")
        if views == ["mStatus"]:
            # Two-week playoff round: matchup period 15 spans NFL weeks 15-16 and we're in week 16.
            return httpx.Response(200, json={"scoringPeriodId": 16, "status": {"currentMatchupPeriod": 15}})
        return httpx.Response(200, json=compare_json)

    route = respx.get(LEAGUE_URL).mock(side_effect=respond)
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_compare_players", {"players": [4242335, 4361370]})
    assert result.data["week"] == 16  # the NFL week, not the matchup period
    assert route.calls[0].request.url.params.get_list("view") == ["mStatus"]
    assert route.calls[1].request.url.params["scoringPeriodId"] == "16"


@respx.mock
async def test_compare_players_partial_resolution(client, cached_index, cached_schedules, compare_json):
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=compare_json))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_compare_players", {"players": ["Jonathan Taylor", "tucker"], "week": 2})
    assert [p["name"] for p in result.data["players"]] == ["Compare Back"]
    assert result.data["unresolved"][0]["input"] == "tucker"
    assert "id 4572680" in result.data["unresolved"][0]["error"]


@respx.mock
@pytest.mark.parametrize("players", [["a"], ["a", "b", "c", "d", "e", "f", "g"]])
async def test_compare_players_count_validation(client, players):
    route = respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json={}))
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError, match="between 2 and 6"):
            await c.call_tool("fantasy_compare_players", {"players": players})
    assert not route.called


@respx.mock
async def test_compare_players_all_unresolved_is_tool_error(client, cached_index):
    route = respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json={}))
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError, match="Nobody Real"):
            await c.call_tool("fantasy_compare_players", {"players": ["Nobody Real", "Nobody Else"], "week": 2})
    assert not route.called



@respx.mock
async def test_get_projections_fetches_and_caches_schedules(client, roster_settings_json, projections_json, pro_schedules_json):
    def respond(request):
        views = request.url.params.get_list("view")
        if "kona_player_info" in views:
            return httpx.Response(200, json=projections_json)
        # Real ESPN only includes "owners" on teams when mTeam is requested.
        league = roster_settings_json
        if "mTeam" in views:
            league = {
                **league,
                "teams": [{**t, "owners": ["{ABCDEF12-3456-7890-ABCD-EF1234567890}"]} for t in league["teams"]],
            }
        return httpx.Response(200, json=league)

    respx.get(LEAGUE_URL).mock(side_effect=respond)
    sched = respx.get(SEASON_URL).mock(return_value=httpx.Response(200, json=pro_schedules_json))
    server.set_pro_schedules_for_tests(None)
    try:
        async with Client(server.mcp) as c:
            await c.call_tool("fantasy_get_projections", {"week": 2})
            result = await c.call_tool("fantasy_get_projections", {"week": 2})
    finally:
        server.set_pro_schedules_for_tests(None)
    assert sched.call_count == 1
    assert result.data["players"][1]["opponent"] == "@KC"


@respx.mock
async def test_get_matchup_past_or_future_week(client, matchup_json):
    matchup_json["schedule"][1]["home"]["teamId"] = 12  # give team 12 a period-2 game
    matchup_json["scoringPeriodId"] = 2
    route = respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=matchup_json))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_matchup", {"week": 2})
    assert route.calls.last.request.url.params["scoringPeriodId"] == "2"
    assert result.data["week"] == 2 and result.data["current_week"] == 1
    assert result.data["status"] == "UPCOMING"


@respx.mock
async def test_get_matchup_default_has_no_scoring_period(client, matchup_json):
    route = respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=matchup_json))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_matchup", {})
    assert "scoringPeriodId" not in route.calls.last.request.url.params
    assert result.data["week"] == 1 and result.data["current_week"] == 1


@respx.mock
@pytest.mark.parametrize("week", [0, 19])
async def test_get_matchup_rejects_bad_week(client, week):
    route = respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json={}))
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError, match="week must be between 1 and 18"):
            await c.call_tool("fantasy_get_matchup", {"week": week})
    assert not route.called


@respx.mock
@pytest.mark.parametrize("team, expected_id", [(5, 5), ("5", 5), ("MYS", 3), ("rival", 5)])
async def test_get_team_tool(client, league_json, team, expected_id):
    route = respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=league_json))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_team", {"team": team})
    assert route.calls.last.request.url.params.get_list("view") == ["mTeam", "mRoster"]
    assert result.data["team_id"] == expected_id
    assert "owner" in result.data
    if expected_id == 3:
        assert next(p for p in result.data["roster"] if p["name"] == "Josh Allen")["projected"] == 22.4


@respx.mock
async def test_get_team_unknown_lists_teams(client, league_json):
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=league_json))
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError, match=r"Rival Team \(RIV, id 5\)"):
            await c.call_tool("fantasy_get_team", {"team": "nobody"})


@respx.mock
async def test_get_my_team_rows_now_include_projected(client, league_json):
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=league_json))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_my_team", {})
    assert result.data["owner"] == "Alex Owner"
    assert next(p for p in result.data["roster"] if p["name"] == "Josh Allen")["projected"] == 22.4


async def test_all_tools_registered(client):
    async with Client(server.mcp) as c:
        names = sorted(t.name for t in await c.list_tools())
    assert names == sorted([
        "fantasy_compare_players", "fantasy_get_free_agents", "fantasy_get_league_settings", "fantasy_get_matchup",
        "fantasy_get_my_team", "fantasy_get_player", "fantasy_get_projections", "fantasy_get_standings",
        "fantasy_get_team", "fantasy_get_transactions", "fantasy_save_settings", "fantasy_setup", "fantasy_whoami",
        "espn_game", "espn_list_leagues", "espn_ncaa_tournament", "espn_news", "espn_rankings",
        "espn_scoreboard", "espn_standings", "espn_team", "espn_team_schedule", "espn_teams",
        "espn_team_stats", "espn_bracket_analysis",
        "fantasy_analyze_roster", "fantasy_find_upgrades", "fantasy_trade_targets",
    ])


def test_instructions_mention_get_transactions():
    assert "fantasy_get_transactions" in INSTRUCTIONS
    assert "no transaction data" not in INSTRUCTIONS


async def test_setup_tool_returns_card_without_cookies(isolated_config_path, monkeypatch):
    from espn_mcp import settings_store

    monkeypatch.setattr("espn_mcp.config.load_local_dotenv", lambda *a, **k: None)
    settings_store.save({"ESPN_S2": "secret-s2", "ESPN_SWID": "{SECRET}", "ESPN_LEAGUE_ID": "4242"})
    async with Client(server.mcp) as c:
        tool = next(t for t in await c.list_tools() if t.name == "fantasy_setup")
        assert tool.meta["ui"]["resourceUri"].startswith("ui://prefab/")
        result = await c.call_tool("fantasy_setup", {})
    assert "setup card" in result.content[0].text.lower()
    dumped = json.dumps(result.structured_content)
    assert "secret-s2" not in dumped and "{SECRET}" not in dumped
    assert '"4242"' in dumped  # league id is pre-filled


async def test_unconfigured_tool_points_at_setup(monkeypatch, no_client):
    monkeypatch.setattr("espn_mcp.config.load_local_dotenv", lambda *a, **k: None)
    for key in ("ESPN_S2", "ESPN_SWID", "ESPN_LEAGUE_ID"):
        monkeypatch.delenv(key, raising=False)
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError, match="fantasy_setup"):
            await c.call_tool("fantasy_get_my_team", {})


@respx.mock
async def test_save_settings_writes_file_and_verifies(league_json, isolated_config_path, memory_keyring, monkeypatch, no_client):
    monkeypatch.setattr("espn_mcp.config.load_local_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("ESPN_SEASON", "2026")  # LEAGUE_URL is the 2026 endpoint
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=league_json))
    async with Client(server.mcp) as c:
        result = await c.call_tool(
            "fantasy_save_settings", {"espn_s2": " s2-cookie ", "swid": "{ABCDEF12-3456-7890-ABCD-EF1234567890}", "league_id": "4242"}
        )
    assert result.data["ok"] is True and result.data["storage"] == "keychain"
    assert (result.data["league_name"], result.data["team_name"], result.data["season"]) == ("Test League", "My Squad", 2026)
    assert "keychain" in result.data["storage_note"]
    # secrets live in the keychain; only non-secret settings are in the file
    assert json.loads(isolated_config_path.read_text()) == {"ESPN_LEAGUE_ID": "4242"}
    assert memory_keyring.store[("espn-mcp", "ESPN_S2")] == "s2-cookie"
    assert "s2-cookie" not in isolated_config_path.read_text()


@respx.mock
async def test_save_settings_reports_bad_cookies_and_saves_nothing(isolated_config_path, monkeypatch, no_client):
    monkeypatch.setattr("espn_mcp.config.load_local_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("ESPN_SEASON", "2026")
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(401))
    async with Client(server.mcp) as c:
        result = await c.call_tool(
            "fantasy_save_settings", {"espn_s2": "bad", "swid": "{ABCDEF12-3456-7890-ABCD-EF1234567890}", "league_id": "4242"}
        )
    assert result.data["ok"] is False
    assert "cookies" in result.data["error"]
    assert not isolated_config_path.exists()


async def test_save_settings_rejects_swid_without_braces(isolated_config_path):
    async with Client(server.mcp) as c:
        result = await c.call_tool(
            "fantasy_save_settings", {"espn_s2": "s2", "swid": "ABCDEF12-3456-7890-ABCD-EF1234567890", "league_id": "4242"}
        )
    assert result.data["ok"] is False
    assert "curly braces" in result.data["error"]
    assert not isolated_config_path.exists()


async def test_save_settings_rejects_non_numeric_league_id(isolated_config_path):
    async with Client(server.mcp) as c:
        result = await c.call_tool(
            "fantasy_save_settings", {"espn_s2": "s2", "swid": "{ABCDEF12-3456-7890-ABCD-EF1234567890}", "league_id": "abc"}
        )
    assert result.data["ok"] is False
    assert "League ID" in result.data["error"]


async def test_save_settings_missing_argument_never_raises_or_echoes(isolated_config_path):
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_save_settings", {"espn_s2": "SECRET_S2", "swid": "{SECRET}"})
    assert result.data["ok"] is False
    assert "SECRET" not in json.dumps(result.data)
    assert not isolated_config_path.exists()


@respx.mock
async def test_save_settings_accepts_numeric_league_id(league_json, isolated_config_path, monkeypatch, no_client):
    monkeypatch.setenv("ESPN_SEASON", "2026")
    monkeypatch.setattr("espn_mcp.config.load_local_dotenv", lambda *a, **k: None)
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=league_json))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_save_settings", {"espn_s2": "s2", "swid": "{ABCDEF12-3456-7890-ABCD-EF1234567890}", "league_id": 4242})
    assert result.data["ok"] is True
    assert json.loads(isolated_config_path.read_text())["ESPN_LEAGUE_ID"] == "4242"


@respx.mock
async def test_get_transactions_tool(client, transactions_json, cached_index):
    route = respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=transactions_json))
    respx.get(ACTIVITY_URL).mock(return_value=httpx.Response(200, json={"topics": []}))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_transactions", {})
    assert result.data["week"] == 2
    assert [t["id"] for t in result.data["transactions"]] == ["t-waiver", "t-fa", "t-trade"]
    assert route.calls[0].request.url.params.get_list("view") == ["mTransactions2", "mTeam", "mSettings"]
    # The whole season is read, so the earlier week was read too.
    assert result.data["weeks_searched"] == [2, 1]
    assert route.calls.last.request.url.params.get("scoringPeriodId") == "1"


@respx.mock
async def test_get_transactions_reads_every_week_even_with_a_small_limit(client, transactions_json, cached_index):
    route = respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=transactions_json))
    respx.get(ACTIVITY_URL).mock(return_value=httpx.Response(200, json={"topics": []}))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_transactions", {"limit": 2})
    assert len(result.data["transactions"]) == 2 and result.data["weeks_searched"] == [2, 1]
    assert route.call_count == 2  # the two weeks; the activity feed is a separate route


@respx.mock
async def test_get_transactions_team_by_name_and_include_lineup_moves(client, transactions_json, cached_index):
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=transactions_json))
    respx.get(ACTIVITY_URL).mock(return_value=httpx.Response(200, json={"topics": []}))
    async with Client(server.mcp) as c:
        result = await c.call_tool(
            "fantasy_get_transactions", {"team": "Rival Team", "include_lineup_moves": True}
        )
    assert [t["id"] for t in result.data["transactions"]] == ["t-lineup", "t-fa", "t-trade"]


@respx.mock
async def test_get_transactions_team_by_id(client, transactions_json, cached_index):
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=transactions_json))
    respx.get(ACTIVITY_URL).mock(return_value=httpx.Response(200, json={"topics": []}))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_transactions", {"team": 12})
    assert [t["id"] for t in result.data["transactions"]] == ["t-waiver", "t-trade"]


@respx.mock
async def test_get_transactions_invalid_limit_is_tool_error(client):
    route = respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json={}))
    respx.get(ACTIVITY_URL).mock(return_value=httpx.Response(200, json={"topics": []}))
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError, match="limit must be between 1 and 100"):
            await c.call_tool("fantasy_get_transactions", {"limit": 0})
        with pytest.raises(ToolError, match="limit must be between 1 and 100"):
            await c.call_tool("fantasy_get_transactions", {"limit": 101})
    assert not route.called


@respx.mock
async def test_get_transactions_fetches_index_once(client, transactions_json, players_index):
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=transactions_json))
    respx.get(ACTIVITY_URL).mock(return_value=httpx.Response(200, json={"topics": []}))
    index_route = respx.get(PLAYERS_URL).mock(return_value=httpx.Response(200, json=players_index))
    server.set_players_index_for_tests(None)
    try:
        async with Client(server.mcp) as c:
            await c.call_tool("fantasy_get_transactions", {})
            await c.call_tool("fantasy_get_transactions", {})
    finally:
        server.set_players_index_for_tests(None)
    assert index_route.call_count == 1


@respx.mock
async def test_get_transactions_skips_index_fetch_when_no_items(client):
    league = {"scoringPeriodId": 1, "teams": [], "transactions": []}
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=league))
    respx.get(ACTIVITY_URL).mock(return_value=httpx.Response(200, json={"topics": []}))
    index_route = respx.get(PLAYERS_URL).mock(return_value=httpx.Response(200, json=[]))
    server.set_players_index_for_tests(None)
    try:
        async with Client(server.mcp) as c:
            result = await c.call_tool("fantasy_get_transactions", {})
    finally:
        server.set_players_index_for_tests(None)
    assert result.data == {"week": 1, "transactions": [], "weeks_searched": [1]}
    assert not index_route.called


def test_player_and_schedule_caches_expire(monkeypatch):
    calls = []

    class Fake:
        def get_players_index(self):
            calls.append(1)
            return [{"id": 1}]

    server.set_players_index_for_tests(None)
    fake = Fake()
    server._get_players_index(fake)
    server._get_players_index(fake)
    assert len(calls) == 1
    real = server.time.monotonic
    monkeypatch.setattr(server.time, "monotonic", lambda: real() + server.CACHE_TTL_SECONDS + 1)
    server._get_players_index(fake)
    assert len(calls) == 2
    server.set_players_index_for_tests(None)


@respx.mock
async def test_save_settings_strict_keychain_mode_reports_error_and_saves_nothing(
    league_json, isolated_config_path, monkeypatch, no_client
):
    import keyring
    from keyring.backends import fail

    monkeypatch.setattr("espn_mcp.config.load_local_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("ESPN_SEASON", "2026")
    monkeypatch.setenv("ESPN_MCP_STORAGE", "keychain")
    keyring.set_keyring(fail.Keyring())
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=league_json))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_save_settings", {"espn_s2": "s2", "swid": "{ABCDEF12-3456-7890-ABCD-EF1234567890}", "league_id": "4242"})
    assert result.data["ok"] is False and "keychain" in result.data["error"]
    assert not isolated_config_path.exists()


@respx.mock
async def test_save_settings_falls_back_to_file_and_says_so(league_json, isolated_config_path, monkeypatch, no_client):
    import keyring
    from keyring.backends import fail

    monkeypatch.setattr("espn_mcp.config.load_local_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("ESPN_SEASON", "2026")
    keyring.set_keyring(fail.Keyring())
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=league_json))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_save_settings", {"espn_s2": "s2", "swid": "{ABCDEF12-3456-7890-ABCD-EF1234567890}", "league_id": "4242"})
    assert result.data["ok"] is True and result.data["storage"] == "file"
    assert "owner-only config file" in result.data["storage_note"]


@respx.mock
async def test_get_matchup_multi_week_playoff_round_uses_mapped_nfl_week(client, matchup_json):
    """Matchup period 2 spans NFL weeks 2-3: the roster request must use a week inside it."""
    settings = {
        "scoringPeriodId": 1,
        "status": {"currentMatchupPeriod": 1},
        "settings": {"scheduleSettings": {"matchupPeriods": {"1": [1], "2": [2, 3]}}},
    }
    matchup_json["schedule"][1]["home"]["teamId"] = 12

    def respond(request):
        if request.url.params.get_list("view") == ["mSettings"]:
            return httpx.Response(200, json=settings)
        return httpx.Response(200, json=matchup_json)

    route = respx.get(LEAGUE_URL).mock(side_effect=respond)
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_matchup", {"week": 2})
    assert route.calls[0].request.url.params.get_list("view") == ["mSettings"]
    assert route.calls.last.request.url.params["scoringPeriodId"] == "2"  # first week of a future matchup
    assert result.data["week"] == 2


def test_scoring_period_for_matchup():
    from espn_mcp.shapes import scoring_period_for_matchup

    league = {"scoringPeriodId": 16, "settings": {"scheduleSettings": {"matchupPeriods": {
        "14": [14], "15": [15, 16], "16": [17, 18]}}}}
    assert scoring_period_for_matchup(league, 15) == 16  # current week inside the matchup
    assert scoring_period_for_matchup(league, 14) == 14  # past
    assert scoring_period_for_matchup(league, 16) == 17  # future: its first week
    league["scoringPeriodId"] = 18
    assert scoring_period_for_matchup(league, 15) == 16  # past multi-week matchup: its last week
    assert scoring_period_for_matchup({}, 7) == 7  # no map: matchup period == NFL week


@respx.mock
async def test_save_settings_write_failure_says_why_and_where(league_json, isolated_config_path, monkeypatch, no_client):
    monkeypatch.setattr("espn_mcp.config.load_local_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("ESPN_SEASON", "2026")

    def denied(*a, **k):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("espn_mcp.settings_store._write_file", denied)
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=league_json))
    async with Client(server.mcp) as c:
        result = await c.call_tool(
            "fantasy_save_settings",
            {"espn_s2": "s2-secret-value", "swid": "{ABCDEF12-3456-7890-ABCD-EF1234567890}", "league_id": "4242"},
        )
    err = result.data["error"]
    assert result.data["ok"] is False
    assert "Permission denied" in err and "PermissionError" in err and str(isolated_config_path.parent) in err
    assert "s2-secret-value" not in err


@respx.mock
async def test_get_transactions_fills_trade_players_from_the_activity_feed(client, cached_index):
    league = {
        "scoringPeriodId": 1,
        "teams": [{"id": 1, "name": "Alpha"}, {"id": 2, "name": "Beta"}],
        "transactions": [
            # Another team's accepted trade: ESPN's log has the acceptance but no players.
            {"id": "acc", "type": "TRADE_ACCEPT", "status": "EXECUTED", "teamId": 1,
             "proposedDate": 1_000_000, "relatedTransactionId": "prop-not-visible", "items": []},
        ],
    }
    feed = {"topics": [{"id": "x1", "date": 1_000_500, "messages": [
        {"messageTypeId": 244, "targetId": 3916433, "from": 1, "to": 2},
        {"messageTypeId": 244, "targetId": 4242335, "from": 2, "to": 1},
    ]}]}
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=league))
    respx.get(ACTIVITY_URL).mock(return_value=httpx.Response(200, json=feed))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_transactions", {"team": 2})
    (trade,) = result.data["transactions"]
    assert trade["id"] == "acc" and trade["status"] == "EXECUTED"
    assert [(i["player_id"], i["from_team"], i["to_team"]) for i in trade["items"]] == [
        (3916433, "Alpha", "Beta"), (4242335, "Beta", "Alpha")
    ]


@respx.mock
async def test_get_transactions_without_an_activity_feed(client, transactions_json, cached_index):
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=transactions_json))
    respx.get(ACTIVITY_URL).mock(return_value=httpx.Response(404, json={}))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_transactions", {})
    assert [t["id"] for t in result.data["transactions"]] == ["t-waiver", "t-fa", "t-trade"]


@respx.mock
async def test_get_player_fills_past_week_projections_one_week_at_a_time(client, cached_schedules):
    # A private league's card has only the requested week's projection: week 13 comes back
    # without one, so the tool asks for week 13 on its own.
    def card(stats):
        return {"seasonId": 2026, "scoringPeriodId": 14, "teams": [],
                "players": [{"id": 7, "player": {"id": 7, "fullName": "Wide Out", "defaultPositionId": 3,
                                                  "proTeamId": 16, "stats": stats}}]}

    main = card([
        {"seasonId": 2026, "scoringPeriodId": 13, "statSourceId": 0, "appliedTotal": 40.9, "stats": {}},
        {"seasonId": 2026, "scoringPeriodId": 14, "statSourceId": 0, "appliedTotal": 15.3, "stats": {}},
        {"seasonId": 2026, "scoringPeriodId": 14, "statSourceId": 1, "appliedTotal": 19.79, "stats": {}},
    ])
    week13 = card([{"seasonId": 2026, "scoringPeriodId": 13, "statSourceId": 1, "appliedTotal": 18.34, "stats": {}}])

    def respond(request):
        views = request.url.params.get_list("view")
        if views == ["mStatus"]:
            return httpx.Response(200, json={"scoringPeriodId": 14})
        if request.url.params.get("scoringPeriodId") == "13":
            return httpx.Response(200, json=week13)
        return httpx.Response(200, json=main)

    respx.get(LEAGUE_URL).mock(side_effect=respond)
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_player", {"player_id": 7})
    log = {g["week"]: g["projected"] for g in json.loads(result.content[0].text)["game_log"] if g["season"] == 2026 and not g.get("missed")}
    assert log == {14: 19.79, 13: 18.34}


@respx.mock
async def test_get_transactions_still_works_when_the_activity_feed_errors(client, transactions_json, cached_index):
    respx.get(LEAGUE_URL).mock(return_value=httpx.Response(200, json=transactions_json))
    respx.get(ACTIVITY_URL).mock(return_value=httpx.Response(500, text="boom"))
    async with Client(server.mcp) as c:
        result = await c.call_tool("fantasy_get_transactions", {})
    assert [t["id"] for t in result.data["transactions"]] == ["t-waiver", "t-fa", "t-trade"]
