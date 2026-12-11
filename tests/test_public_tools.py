import json
from pathlib import Path

import httpx
import pytest
import respx
from fastmcp import Client
from fastmcp.exceptions import ToolError

from espn_mcp import catalog, public, server

FIX = Path(__file__).parent / "fixtures"
SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard"


def _scoreboard_json():
    return json.loads((FIX / "public_scoreboard.json").read_text())


@respx.mock
async def test_scoreboard_shapes_games_and_sanitizes_text():
    route = respx.get(SCOREBOARD).mock(return_value=httpx.Response(200, json=_scoreboard_json()))
    async with Client(server.mcp) as c:
        res = await c.call_tool("espn_scoreboard", {"league": "ncaam", "date": "2026-03-20", "group": 100})
    params = route.calls.last.request.url.params
    assert params["dates"] == "20260320" and params["groups"] == "100"
    assert "cookie" not in route.calls.last.request.headers
    g = res.data["games"][0]
    assert g["event_id"] == "401800001" and g["status"]["state"] == "post"
    duke, hou = g["teams"]
    assert (duke["score"], duke["rank"], duke["record"]) == ("74", 1, "30-4")
    assert hou["score"] == "70" and hou["rank"] is None  # 99 == unranked
    assert "​" not in json.dumps(res.data)  # hidden characters stripped by the middleware


@respx.mock
async def test_ncaa_tournament_groups_by_round_and_orders_by_date():
    route = respx.get(SCOREBOARD).mock(return_value=httpx.Response(200, json=_scoreboard_json()))
    async with Client(server.mcp) as c:
        res = await c.call_tool("espn_ncaa_tournament", {"gender": "men", "season": 2026})
    params = route.calls.last.request.url.params
    assert params["groups"] == "100" and params["dates"] == "2026" and params["limit"] == "400"
    assert [r["round"] for r in res.data["rounds"]] == ["1st Round", "Sweet 16"]
    first = res.data["rounds"][0]["games"][0]
    assert first["region"] == "East Region" and first["teams"][0]["seed"] == 1
    assert res.data["game_count"] == 2  # the unlabelled non-tournament game is skipped


@respx.mock
async def test_womens_tournament_uses_womens_league():
    route = respx.get(SCOREBOARD.replace("mens-", "womens-")).mock(return_value=httpx.Response(200, json={"events": []}))
    async with Client(server.mcp) as c:
        res = await c.call_tool("espn_ncaa_tournament", {"gender": "women", "season": 2026})
    assert route.called and res.data["game_count"] == 0


@pytest.mark.parametrize(
    "tool,args,msg",
    [
        ("espn_scoreboard", {"league": "../../etc/passwd"}, "Unknown league"),
        ("espn_scoreboard", {"league": "nfl", "date": "2026-13-45"}, "real calendar date"),
        ("espn_scoreboard", {"league": "nfl", "date": "20260101-20260107"}, "single day"),
        ("espn_scoreboard", {"league": "nfl", "limit": 5000}, "limit must be"),
        ("espn_scoreboard", {"league": "nfl", "group": 0}, "group"),
        ("espn_team", {"league": "nfl", "team": "../../admin"}, "team must be"),
        ("espn_game", {"league": "nfl", "event_id": "123/../456"}, "numeric"),
        ("espn_news", {"league": "nfl", "limit": 0}, "limit must be"),
        ("espn_standings", {"league": "nfl", "season": 99999}, "season must be"),
        ("espn_ncaa_tournament", {"gender": "robots"}, "gender"),
    ],
)
async def test_bad_input_is_rejected_before_any_request(tool, args, msg):
    with respx.mock(assert_all_called=False) as router:
        any_call = router.route().mock(return_value=httpx.Response(200, json={}))
        async with Client(server.mcp) as c:
            with pytest.raises(ToolError, match=msg):
                await c.call_tool(tool, args)
        assert not any_call.called


@respx.mock
async def test_espn_errors_become_tool_errors():
    respx.get(SCOREBOARD).mock(return_value=httpx.Response(500, text="boom"))
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError, match="HTTP 500"):
            await c.call_tool("espn_scoreboard", {"league": "mens-college-basketball"})


@respx.mock
async def test_news_only_passes_espn_links():
    data = {"articles": [
        {"headline": "Good", "links": {"web": {"href": "https://www.espn.com/story/1"}}},
        {"headline": "Bad", "links": {"web": {"href": "https://evil.example.com/phish"}}},
        {"headline": "Script", "links": {"web": {"href": "javascript:alert(1)"}}},
    ]}
    respx.get("https://site.api.espn.com/apis/site/v2/sports/football/nfl/news").mock(
        return_value=httpx.Response(200, json=data)
    )
    async with Client(server.mcp) as c:
        res = await c.call_tool("espn_news", {"league": "nfl"})
    assert [a["url"] for a in res.data["articles"]] == ["https://www.espn.com/story/1", None, None]


@respx.mock
async def test_standings_flattens_nested_groups():
    data = {"children": [{"name": "East", "children": [{"name": "Atlantic", "standings": {"entries": [
        {"team": {"id": "1", "displayName": "Celtics", "abbreviation": "BOS"},
         "stats": [{"name": "wins", "displayValue": "50"}, {"name": "losses", "displayValue": "10"},
                   {"name": "internalJunk", "displayValue": "x"}]}]}}]}]}
    respx.get("https://site.api.espn.com/apis/v2/sports/basketball/nba/standings").mock(
        return_value=httpx.Response(200, json=data)
    )
    async with Client(server.mcp) as c:
        res = await c.call_tool("espn_standings", {"league": "nba"})
    assert res.data["groups"][0]["group"] == "Atlantic"
    assert res.data["groups"][0]["teams"][0] == {"team_id": "1", "abbrev": "BOS", "name": "Celtics", "wins": 50, "losses": 10}


def test_every_catalog_league_resolves_and_aliases_work():
    for key in catalog.LEAGUES:
        assert catalog.resolve_league(key).key == key
    assert catalog.resolve_league("NCAAM").key == "mens-college-basketball"
    assert catalog.resolve_league("nba ").key == "nba"


def test_validate_date_is_single_day_only():
    assert public.validate_date("2026-03-19") == "20260319"
    assert public.validate_date(None) is None
    with pytest.raises(public.PublicError):
        public.validate_date("20260301-20260415")


def test_summary_fills_name_venue_and_headline_from_live_shape():
    from espn_mcp import public_shapes

    comp = {"date": "2026-03-19T19:00Z", "competitors": [
        {"homeAway": "home", "team": {"id": "150", "displayName": "Duke Blue Devils"}, "score": "71"},
        {"homeAway": "away", "team": {"id": "2561", "displayName": "Siena Saints"}, "score": "65"}],
        "status": {"type": {"state": "post", "completed": True}}}
    data = {"header": {"id": "1", "gameNote": "East Region - 1st Round", "competitions": [comp]},
            "gameInfo": {"venue": {"fullName": "Arena", "address": {"city": "Greenville", "state": "SC"}}}}
    g = public_shapes.shape_summary(data, "x")["game"]
    assert g["name"] == "Siena Saints at Duke Blue Devils"
    assert (g["venue"], g["location"], g["headline"]) == ("Arena", "Greenville, SC", "East Region - 1st Round")


def test_rankings_names_use_location_and_mascot():
    from espn_mcp import public_shapes

    data = {"rankings": [{"name": "AP", "ranks": [{"current": 4, "team": {"id": "127", "location": "Michigan State", "name": "Spartans", "nickname": "Michigan St"}}]}]}
    assert public_shapes.shape_rankings(data, "x")["polls"][0]["ranks"][0]["team"] == "Michigan State Spartans"


NFL = "https://site.api.espn.com/apis/site/v2/sports/football/nfl"


@respx.mock
async def test_team_unknown_abbreviation_is_an_error_not_empty_data():
    respx.get(f"{NFL}/teams/zzz").mock(return_value=httpx.Response(200, json={}))
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError, match="No nfl team matches 'zzz'"):
            await c.call_tool("espn_team", {"league": "nfl", "team": "zzz"})


@respx.mock
async def test_team_replaces_a_finished_next_event_with_the_schedules_next_game():
    def ev(eid, date, state):
        return {"id": eid, "date": date, "competitions": [{"status": {"type": {"state": state}}, "competitors": []}]}
    team = {"team": {"id": "16", "abbreviation": "MIN", "displayName": "Minnesota Vikings",
                     "nextEvent": [ev("1", "2026-12-11T01:15Z", "post")],
                     "record": {"items": [{"type": "total", "summary": "10-3",
                                           "stats": [{"name": "playoffSeed", "value": 1.0}]}]}}}
    schedule = {"events": [ev("1", "2026-12-11T01:15Z", "post"), ev("3", "2026-12-27T18:00Z", "pre"),
                           ev("2", "2026-12-21T01:20Z", "pre")]}
    respx.get(f"{NFL}/teams/min").mock(return_value=httpx.Response(200, json=team))
    respx.get(f"{NFL}/teams/16/schedule").mock(return_value=httpx.Response(200, json=schedule))
    async with Client(server.mcp) as c:
        res = await c.call_tool("espn_team", {"league": "nfl", "team": "min"})
    assert [g["event_id"] for g in res.data["next_games"]] == ["2"]
    assert res.data["standing"] == "Playoff seed 1 in its conference"


@respx.mock
async def test_standings_sorted_best_first_and_divisions_option():
    def entry(tid, seed, pct):
        return {"team": {"id": tid, "displayName": tid, "abbreviation": tid},
                "stats": [{"name": "playoffSeed", "displayValue": str(seed)}, {"name": "winPercent", "displayValue": pct}]}
    data = {"children": [{"name": "AFC", "standings": {"entries": [entry("TEN", 16, ".167"), entry("BUF", 2, ".750"), entry("NE", 7, ".538")]}}]}
    route = respx.get("https://site.api.espn.com/apis/v2/sports/football/nfl/standings").mock(
        return_value=httpx.Response(200, json=data)
    )
    async with Client(server.mcp) as c:
        res = await c.call_tool("espn_standings", {"league": "nfl"})
        await c.call_tool("espn_standings", {"league": "nfl", "divisions": True})
    assert [t["abbrev"] for t in res.data["groups"][0]["teams"]] == ["BUF", "NE", "TEN"]
    assert "level" not in route.calls[0].request.url.params and route.calls[1].request.url.params["level"] == "3"


@respx.mock
async def test_team_schedule_limit_and_upcoming_only():
    def ev(eid, date, state):
        return {"id": eid, "date": date, "competitions": [{"status": {"type": {"state": state}, "displayClock": "12:00"}, "competitors": [
            {"team": {"id": "1"}, "linescores": [{}, {}, {}, {}]}, {"team": {"id": "2"}, "linescores": [{}, {}, {}, {}, {}]}]}]}
    data = {"team": {"id": "16"}, "events": [ev("1", "2026-12-01", "post"), ev("2", "2026-12-08", "post"),
                                             ev("3", "2026-12-15", "pre"), ev("4", "2026-12-22", "pre")]}
    respx.get(f"{NFL}/teams/min/schedule").mock(return_value=httpx.Response(200, json=data))
    async with Client(server.mcp) as c:
        recent = await c.call_tool("espn_team_schedule", {"league": "nfl", "team": "min", "limit": 1})
        nxt = await c.call_tool("espn_team_schedule", {"league": "nfl", "team": "min", "upcoming_only": True, "limit": 1})
    assert [g["event_id"] for g in recent.data["games"]] == ["2"] and recent.data["count"] == 1
    assert [g["event_id"] for g in nxt.data["games"]] == ["3"]
    finished = recent.data["games"][0]["status"]
    assert finished["clock"] is None and finished["period"] == 5  # overtime, from the line score


def test_pregame_status_has_no_placeholder_clock():
    from espn_mcp.public_shapes import shape_event

    ev = {"id": "1", "competitions": [{"status": {"displayClock": "0.0", "period": 0, "type": {"state": "pre"}}, "competitors": []}]}
    st = shape_event(ev)["status"]
    assert st["clock"] is None and st["period"] is None


def test_tournament_default_years():
    import datetime as dt
    from espn_mcp.public_tools import latest_tournament_year, next_tournament_year

    assert latest_tournament_year(dt.date(2026, 12, 11)) == 2026
    assert latest_tournament_year(dt.date(2027, 2, 1)) == 2026
    assert next_tournament_year(dt.date(2026, 12, 11)) == 2027
    assert next_tournament_year(dt.date(2027, 3, 20)) == 2027


def test_standings_numbers_are_numbers_and_text_stays_text():
    from espn_mcp.public_shapes import _as_number

    assert [_as_number(v) for v in ["10", ".615", "+12", "-3", "W3", "10-3", "-", "2.5"]] == [
        10, 0.615, 12, -3, "W3", "10-3", "-", 2.5
    ]


def test_standings_season_is_the_one_returned_not_espns_current_one():
    from espn_mcp.public_shapes import shape_standings

    data = {"season": {"year": 2025}, "seasons": [{"year": 2026}], "children": []}
    assert shape_standings(data, "nfl")["season"] == 2025


def test_schedule_records_neutral_names_and_leader_games_behind():
    from espn_mcp.public_shapes import _record, _stats, shape_event

    assert _record({"record": [{"type": "total", "displayValue": "7-6"}]}) == "7-6"
    ev = {"id": "1", "name": "Duke Blue Devils at Houston Cougars",
          "competitions": [{"neutralSite": True, "status": {"type": {"state": "pre"}}, "competitors": []}]}
    assert shape_event(ev)["name"] == "Duke Blue Devils vs. Houston Cougars"
    assert _stats([{"name": "gamesBehind", "displayValue": "-"}]) == {"gamesBehind": 0}


@respx.mock
async def test_rankings_for_a_league_without_polls_is_empty():
    respx.get("https://site.api.espn.com/apis/site/v2/sports/football/nfl/rankings").mock(
        return_value=httpx.Response(404, json={})
    )
    async with Client(server.mcp) as c:
        res = await c.call_tool("espn_rankings", {"league": "nfl"})
    assert res.data["polls"] == []
