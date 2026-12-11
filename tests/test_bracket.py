import httpx
import pytest
import respx
from fastmcp import Client
from fastmcp.exceptions import ToolError

from espn_mcp import bracket, server

MENS = "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard"
STATS = "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/teams/{}/statistics"


def _game(day, a, b, winner_is_a, headline="X - 1st Round", ids=(1, 2)):
    def comp(seed, tid, win):
        return {"homeAway": "home", "winner": win, "score": "70", "curatedRank": {"current": seed},
                "team": {"id": str(tid), "displayName": f"T{tid}"}}
    return {"id": str(day), "date": f"2026-03-{day:02d}T12:00Z",
            "competitions": [{"notes": [{"headline": headline}], "status": {"type": {"state": "post", "completed": True}},
                              "competitors": [comp(a, ids[0], winner_is_a), comp(b, ids[1], not winner_is_a)]}]}


def _tournament(first_four=4, r64_upset=True):
    """A complete synthetic field: 5v12 upset in the first R64 game, chalk elsewhere."""
    events, day, tid = [], 1, 100
    for _ in range(first_four):
        events.append(_game(day, 16, 16, True, ids=(tid, tid + 1))); tid += 2
        day += 0
    for rnd_size in (32, 16, 8, 4, 2, 1):
        day += 1
        for i in range(rnd_size):
            if rnd_size == 32 and i == 0 and r64_upset:
                events.append(_game(day, 5, 12, False, ids=(tid, tid + 1)))
            else:
                events.append(_game(day, 1, 16 if rnd_size == 32 else 4, True, ids=(tid, tid + 1)))
            tid += 2
    return {"events": events}


def test_classify_buckets_by_structure_not_labels():
    games = bracket.classify_completed(_tournament())
    counts = {}
    for g in games:
        counts[g["round"]] = counts.get(g["round"], 0) + 1
    assert counts == {"First Four": 4, "Round of 64": 32, "Round of 32": 16, "Sweet 16": 8, "Elite 8": 4, "Final Four": 2, "Championship": 1}


def test_classify_handles_older_one_game_opening_round_and_rejects_partial_years():
    assert len(bracket.classify_completed(_tournament(first_four=1))) == 64
    assert bracket.classify_completed({"events": _tournament()["events"][:30]}) is None
    assert bracket.classify_completed({}) is None


def test_aggregate_counts_upsets_and_matchups():
    agg = bracket.aggregate({2025: bracket.classify_completed(_tournament())})
    r64 = agg["by_round"]["Round of 64"]
    assert (r64["games"], r64["upsets"]) == (32, 1)
    assert "5v12" not in agg["seed_matchups"]  # one game is below the 3-game reporting floor
    assert agg["by_year"][0]["champion"]["seed"] == 1
    assert agg["seed_win_rates"]["12"]["Round of 64"] == {"played": 1, "won": 1, "win_pct": 100.0}


def test_matchup_table_requires_three_games():
    hist = {y: bracket.classify_completed(_tournament()) for y in (2023, 2024, 2025)}
    m = bracket.aggregate(hist)["seed_matchups"]["5v12"]
    assert m == {"games": 3, "favorite_wins": 0, "upset_pct": 100.0}


@respx.mock
async def test_bracket_analysis_tool_combines_history_and_current_field():
    def respond(request):
        year = request.url.params["dates"]
        events = _tournament()["events"] if year != "2026" else _tournament()["events"][4:36]  # R64 only, no First Four
        return httpx.Response(200, json={"events": events})

    route = respx.get(MENS).mock(side_effect=respond)
    respx.get(url__regex=r".*/teams/\d+/statistics").mock(
        return_value=httpx.Response(200, json={"results": {"stats": {"categories": [
            {"name": "offensive", "stats": [{"name": "avgPoints", "displayValue": "82.3"}, {"name": "junk", "displayValue": "1"}]}]}}})
    )
    async with Client(server.mcp) as c:
        res = await c.call_tool("espn_bracket_analysis", {"season": 2026, "history_years": 3})
    d = res.data
    assert d["history"]["years_analyzed"] == [2025, 2024, 2023] and d["field_set"] is True
    first = d["current"]["rounds"][0]["games"][0]
    assert first["seed_matchup_history"]["matchup"] == "5v12" and first["seed_matchup_history"]["games"] == 3
    assert first["teams"][0]["season_stats"] == {"avgPoints": 82.3}
    assert {call.request.url.params["dates"] for call in route.calls} == {"2026", "2025", "2024", "2023"}


@respx.mock
async def test_bracket_analysis_before_field_is_set_still_returns_history():
    respx.get(MENS).mock(side_effect=lambda r: httpx.Response(200, json=_tournament() if r.url.params["dates"] != "2027" else {"events": []}))
    async with Client(server.mcp) as c:
        res = await c.call_tool("espn_bracket_analysis", {"season": 2027, "history_years": 2, "include_team_stats": False})
    assert res.data["field_set"] is False and res.data["history"]["years_analyzed"] == [2026, 2025]


@pytest.mark.parametrize("args,msg", [({"gender": "x"}, "gender"), ({"history_years": 0}, "history_years"), ({"history_years": 99}, "history_years")])
async def test_bracket_analysis_validates_input(args, msg):
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError, match=msg):
            await c.call_tool("espn_bracket_analysis", args)


def test_history_window_starts_at_each_genders_first_year(monkeypatch):
    seen = []
    monkeypatch.setattr(bracket, "_fetch_year", lambda lg, y: (seen.append(y), (y, None))[1])
    bracket.load_history(None, "men", 2026, 25)
    assert min(seen) == 2009 and 2020 not in seen
    seen.clear()
    bracket.load_history(None, "women", 2026, 25)
    assert min(seen) == 2003 and len(seen) == 22


def test_compact_game_tolerates_unfilled_game():
    from espn_mcp.bracket import _compact_game

    for teams in ([], [{"team_id": "1", "seed": 1}]):
        out = _compact_game({"event_id": "9", "teams": teams}, {}, {})
        assert "seed_matchup_history" not in out


@respx.mock
async def test_bracket_analysis_ignores_tbd_placeholder_games():
    placeholder = {"events": [_game(16, 99, 99, True, headline="X - Opening Round", ids=(-1, -2)),
                              _game(17, 99, 99, True, headline="X - 1st Round", ids=(-1, -2))]}
    respx.get(MENS).mock(side_effect=lambda r: httpx.Response(200, json=placeholder if r.url.params["dates"] == "2027" else _tournament()))
    async with Client(server.mcp) as c:
        res = await c.call_tool("espn_bracket_analysis", {"season": 2027, "history_years": 1, "include_team_stats": False})
    assert res.data["field_set"] is False and res.data["current"]["rounds"] == []
