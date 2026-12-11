import httpx
import pytest
import respx
from fastmcp import Client
from fastmcp.exceptions import ToolError

from espn_mcp import fantasy_trends as ft
from espn_mcp import server
from espn_mcp.espn import EspnClient
from tests.conftest import LEAGUE_URL

SEASON, WEEK = 2026, 8
POS = {"QB": 1, "RB": 2, "WR": 3, "TE": 4, "K": 5}
SLOT = {"RB": 2, "WR": 4, "QB": 0, "BENCH": 20, "IR": 21}


def card(pid, pos, now=(), last=(), proj=None, injury="ACTIVE", name=None, pro_team=1, with_gp=True):
    def weekly(season, pts):
        return [
            {"seasonId": season, "scoringPeriodId": i + 1, "statSourceId": 0, "appliedTotal": p,
             **({"stats": {"210": 1}} if with_gp else {"stats": {"53": 1.0}})}
            for i, p in enumerate(pts)
        ]
    stats = weekly(SEASON, now) + weekly(SEASON - 1, last)
    if last:  # ESPN's season-total line, which carries games played for the whole season
        stats.append({"seasonId": SEASON - 1, "scoringPeriodId": 0, "statSourceId": 0,
                      "appliedTotal": float(sum(last)), "stats": {"210": len(last)}})
    if proj is not None:
        stats.append({"seasonId": SEASON, "scoringPeriodId": WEEK, "statSourceId": 1, "appliedTotal": proj})
    return {"id": pid, "onTeamId": 1, "status": "ONTEAM", "ratings": {},
            "player": {"fullName": name or f"P{pid}", "defaultPositionId": POS[pos], "proTeamId": pro_team,
                       "injuryStatus": injury, "stats": stats}}


def row(c, slot="BENCH"):
    return ft.build_row(c, slot_id=SLOT[slot], season=SEASON, week=WEEK, schedules={"settings": {"proTeams": []}})


def test_played_weeks_skips_weeks_without_games_played():
    c = card(1, "RB", now=[10, 12])
    c["player"]["stats"].append({"seasonId": SEASON, "scoringPeriodId": 3, "statSourceId": 0, "appliedTotal": 0.0, "stats": {}})
    assert ft.played_weeks(c["player"], SEASON) == [(1, 10.0), (2, 12.0)]


def test_played_weeks_falls_back_for_positions_without_games_played_stat():
    c = card(1, "K", now=[8, 9, 7], with_gp=False)
    assert [p for _, p in ft.played_weeks(c["player"], SEASON)] == [8.0, 9.0, 7.0]


def test_hot_player_and_year_over_year_signals():
    r = row(card(1, "WR", now=[8, 8, 8, 8, 16, 18, 20], last=[8] * 10))
    t = r["trend"]
    assert t["season_avg"] == 12.29 and t["last3_avg"] == 18.0 and t["trend_pct"] > 0.4
    assert any(s.startswith("hot") for s in t["signals"])
    assert any(s.startswith("up on last season") for s in t["signals"])
    assert t["last_season"] == {"games": 10, "avg": 8.0}


def test_cold_player_flagged():
    t = row(card(2, "RB", now=[20, 20, 20, 20, 8, 6, 7]))["trend"]
    assert any(s.startswith("cold") for s in t["signals"])


def test_boom_bust_vs_steady():
    volatile = row(card(3, "WR", now=[0.5, 30, 2, 28, 1, 25]))["trend"]
    steady = row(card(4, "WR", now=[12, 13, 12, 14, 13, 12]))["trend"]
    assert any(s.startswith("boom/bust") for s in volatile["signals"])
    assert any(s.startswith("steady") for s in steady["signals"])


def test_small_sample_withholds_trend_labels():
    t = row(card(5, "RB", now=[30, 2]))["trend"]
    assert t["small_sample"] is True and t["trend_pct"] is None and t["signals"] == []


def test_injury_and_bye_marked_inactive_for_recommendations():
    r = row(card(6, "RB", now=[10] * 5, injury="OUT"))
    assert r["_inactive"] and "injury status: OUT" in r["trend"]["signals"]


def test_outlook_score_renormalizes_missing_components():
    assert ft.outlook_score(None, None, None) is None
    assert ft.outlook_score(10.0, 10.0, 10.0) == 10.0
    assert ft.outlook_score(None, 20.0, 10.0) == 15.0          # 25/25 split
    assert ft.outlook_score(20.0, None, None) == 20.0


def test_bench_upgrades_only_same_position_and_skips_inactive():
    rows = [
        row(card(1, "RB", now=[6] * 6), "RB"),
        row(card(2, "RB", now=[14] * 6), "BENCH"),
        row(card(3, "WR", now=[9] * 6), "WR"),
        row(card(4, "WR", now=[30] * 6, injury="OUT"), "BENCH"),   # injured bench: never suggested
        row(card(5, "RB", now=[40] * 6), "IR"),                    # IR ignored
    ]
    swaps = ft.bench_upgrades(rows)
    assert len(swaps) == 1
    assert (swaps[0]["start"]["player_id"], swaps[0]["sit"]["player_id"], swaps[0]["outlook_gain"]) == (2, 1, 8.0)


def test_upgrade_candidates_compare_against_weakest_same_position():
    roster = [row(card(1, "RB", now=[10] * 6), "RB"), row(card(2, "RB", now=[5] * 6), "BENCH")]
    fas = [row(card(9, "RB", now=[12] * 6)), row(card(8, "RB", now=[3] * 6)), row(card(7, "RB", now=[99] * 6, injury="OUT"))]
    for r in fas:
        r["_status"] = "WAIVERS"
    out = ft.upgrade_candidates(fas, roster)
    assert [c["player_id"] for c in out] == [9, 8]               # injured skipped, best gain first
    assert out[0]["would_replace"]["player_id"] == 2 and out[0]["outlook_gain"] == 7.0
    assert out[1]["outlook_gain"] == -2.0 and out[0]["pickup_status"] == "WAIVERS"


def _team(name, players):
    return {"name": name, "rows": [row(c, slot) for c, slot in players]}


def test_trade_scan_finds_mutually_beneficial_swap():
    teams = {
        1: _team("Me", [(card(1, "RB", now=[5] * 6), "RB"), (card(2, "WR", now=[15] * 6), "WR"), (card(3, "WR", now=[14] * 6), "BENCH")]),
        2: _team("Them", [(card(11, "RB", now=[14] * 6), "RB"), (card(12, "RB", now=[13] * 6), "BENCH"), (card(13, "WR", now=[4] * 6), "WR")]),
    }
    out = ft.trade_scan(teams, my_id=1, starter_counts={"RB": 1, "WR": 1})
    assert set(out["your_needs"]) == {"RB"} and set(out["your_surplus"]) == {"WR"}
    idea = out["ideas"][0]
    assert idea["partner"]["name"] == "Them"
    assert (idea["you_get"]["player_id"], idea["you_give"]["player_id"]) == (12, 3)
    assert idea["your_outlook_gain"] == 8.0 and idea["their_outlook_gain"] == 10.0 and idea["mutual_benefit"] == 8.0


def test_trade_scan_returns_no_ideas_when_no_complementary_needs():
    same = lambda base: [(card(base, "RB", now=[10] * 6), "RB"), (card(base + 1, "WR", now=[10] * 6), "WR")]
    out = ft.trade_scan({1: _team("A", same(1)), 2: _team("B", same(11))}, 1, {"RB": 1, "WR": 1})
    assert out["ideas"] == []


# --- tools ------------------------------------------------------------------------------------


def _league():
    def entries(spec):
        return [{"playerId": pid, "lineupSlotId": slot} for pid, slot in spec]
    return {
        "scoringPeriodId": WEEK, "seasonId": SEASON,
        "settings": {"rosterSettings": {"lineupSlotCounts": {"2": 1, "4": 1, "20": 3, "21": 1}}},
        "teams": [
            {"id": 1, "name": "Me", "abbrev": "ME", "owners": ["{ABCDEF12-3456-7890-ABCD-EF1234567890}"], "roster": {"entries": entries([(1, 2), (2, 4), (3, 20)])}},
            {"id": 2, "name": "Them", "abbrev": "THM", "owners": ["{OTHER}"], "roster": {"entries": entries([(11, 2), (12, 20), (13, 4)])}},
        ],
    }


CARDS = [
    card(1, "RB", now=[5] * 6, last=[5] * 10), card(2, "WR", now=[15] * 6), card(3, "WR", now=[14] * 6),
    card(11, "RB", now=[14] * 6), card(12, "RB", now=[13] * 6), card(13, "WR", now=[4] * 6),
    card(21, "RB", now=[12] * 6, last=[6] * 10, name="Waiver Wonder"), card(22, "RB", now=[2] * 6),
]


def _handler(request):
    views = request.url.params.get_list("view")
    if "kona_playercard" in views:
        wanted = __import__("json").loads(request.headers["x-fantasy-filter"])["players"]["filterIds"]["value"]
        return httpx.Response(200, json={"players": [c for c in CARDS if c["id"] in wanted]})
    if "kona_player_info" in views:
        return httpx.Response(200, json={"players": [{"id": 21, "status": "WAIVERS"}, {"id": 22, "status": "FREEAGENT"}]})
    return httpx.Response(200, json=_league())


@pytest.fixture
def client(settings):
    espn = EspnClient(settings)
    server.set_client_for_tests(espn)
    server.set_pro_schedules_for_tests({"settings": {"proTeams": []}})
    yield espn
    server.set_client_for_tests(None)
    server.set_pro_schedules_for_tests(None)


@respx.mock
async def test_analyze_roster_tool(client):
    route = respx.get(LEAGUE_URL).mock(side_effect=_handler)
    async with Client(server.mcp) as c:
        res = await c.call_tool("fantasy_analyze_roster", {})
    d = res.data
    assert d["week"] == WEEK and d["team"] == "Me" and len(d["players"]) == 3
    assert {p["name"] for p in d["players"]} == {"P1", "P2", "P3"}
    assert d["players"][0]["trend"]["last_season"] == {"games": 10, "avg": 5.0}
    assert "heuristics" in d["method"]
    assert all(call.request.method == "GET" for call in route.calls)


@respx.mock
async def test_find_upgrades_tool_ranks_against_weakest_at_position(client):
    respx.get(LEAGUE_URL).mock(side_effect=_handler)
    async with Client(server.mcp) as c:
        res = await c.call_tool("fantasy_find_upgrades", {"position": "RB", "limit": 5})
    top = res.data["candidates"][0]
    assert top["name"] == "Waiver Wonder" and top["pickup_status"] == "WAIVERS"
    assert top["would_replace"]["name"] == "P1" and top["outlook_gain"] == 7.0


@respx.mock
async def test_trade_targets_tool(client):
    respx.get(LEAGUE_URL).mock(side_effect=_handler)
    async with Client(server.mcp) as c:
        res = await c.call_tool("fantasy_trade_targets", {})
        only = await c.call_tool("fantasy_trade_targets", {"team": "Them"})
    idea = res.data["ideas"][0]
    assert idea["you_get"]["name"] == "P12" and idea["you_give"]["name"] == "P3"
    assert res.data["starter_slots_modeled"] == {"RB": 1, "WR": 1}
    assert only.data["ideas"][0]["partner"]["name"] == "Them"


@pytest.mark.parametrize(
    "tool,args,msg",
    [("fantasy_analyze_roster", {"week": 40}, "week must be"), ("fantasy_find_upgrades", {"limit": 99}, "limit must be"),
     ("fantasy_trade_targets", {"limit": 0}, "limit must be")],
)
async def test_bad_arguments_rejected(client, tool, args, msg):
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError, match=msg):
            await c.call_tool(tool, args)


def test_last_season_uses_season_total_not_the_partial_weekly_log():
    # ESPN returns only last season's final weeks: 3 weekly rows here, but 16 games in the total.
    c = card(1, "WR", now=[10] * 7, last=[30, 30, 30])
    c["player"]["stats"] = [s for s in c["player"]["stats"] if not (s["seasonId"] == SEASON - 1 and s["scoringPeriodId"] == 0)]
    c["player"]["stats"].append({"seasonId": SEASON - 1, "scoringPeriodId": 0, "statSourceId": 0,
                                 "appliedTotal": 192.0, "stats": {"210": 16}})
    t = row(c)["trend"]
    assert t["last_season"] == {"games": 16, "avg": 12.0}


def test_last_season_without_games_played_total_has_no_average():
    c = card(1, "WR", now=[10] * 7)
    c["player"]["stats"].append({"seasonId": SEASON - 1, "scoringPeriodId": 0, "statSourceId": 0, "appliedTotal": 200.0, "stats": {}})
    c["player"]["stats"].append({"seasonId": SEASON - 1, "scoringPeriodId": 17, "statSourceId": 0, "appliedTotal": 20.0, "stats": {"210": 1}})
    assert row(c)["trend"]["last_season"] is None


def test_trade_scan_never_offers_a_flex_starter_as_surplus():
    def r(pid, pos, score, starter):
        return {"player_id": pid, "name": f"P{pid}", "position": pos, "starter": starter, "_ir": False,
                "_inactive": False, "trend": {"outlook_score": score, "season_avg": score, "last3_avg": score,
                                              "week_projection": score, "signals": [], "games": 8}}
    counts = {"RB": 1, "WR": 1}
    teams = {
        1: {"name": "Me", "rows": [r(1, "RB", 5, True), r(2, "WR", 20, True), r(3, "WR", 18, True)]},  # 3 starts at FLEX
        2: {"name": "Them", "rows": [r(4, "RB", 20, True), r(5, "RB", 18, False), r(6, "WR", 5, True)]},
    }
    out = ft.trade_scan(teams, 1, counts)
    assert "WR" not in out["your_surplus"] and out["ideas"] == []


@respx.mock
async def test_find_upgrades_drops_players_who_would_make_you_worse(client):
    respx.get(LEAGUE_URL).mock(side_effect=_handler)
    async with Client(server.mcp) as c:
        res = await c.call_tool("fantasy_find_upgrades", {"position": "RB", "limit": 5})
    # Card 22 averages 2 points against your weakest RB's 5, so it must not be suggested.
    assert [x["name"] for x in res.data["candidates"]] == ["Waiver Wonder"]
    assert all(x["outlook_gain"] > 0 for x in res.data["candidates"])


@respx.mock
async def test_trade_targets_stops_after_the_trade_deadline(client):
    def handler(request):
        if "kona_playercard" in request.url.params.get_list("view"):
            return _handler(request)
        league = _league()
        league["settings"]["tradeSettings"] = {"deadlineDate": 1765238400000}  # 2025-12-09, in the past
        return httpx.Response(200, json=league)

    respx.get(LEAGUE_URL).mock(side_effect=handler)
    async with Client(server.mcp) as c:
        res = await c.call_tool("fantasy_trade_targets", {})
    assert res.data["trade_deadline_passed"] is True and res.data["ideas"] == []
    assert res.data["trade_deadline"] == "2025-12-09"


def test_year_over_year_needs_a_real_baseline():
    t = row(card(1, "RB", now=[9] * 7, last=[0.1] * 10))["trend"]
    assert t["yoy_change_pct"] is None and not any("last season" in s for s in t["signals"])


def test_player_without_an_nfl_team_is_not_on_bye():
    r = row(card(1, "WR", now=[10] * 7, pro_team=0))
    assert r["opponent"] == "NO TEAM" and "not on an NFL team" in r["trend"]["signals"] and r["_inactive"]
