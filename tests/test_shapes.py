import pytest

from espn_mcp import shapes
from espn_mcp.schedules import iso_utc
from espn_mcp.espn import EspnError


def test_shape_team_orders_starters_first_and_maps_ids(league_json):
    team = league_json["teams"][0]
    shaped = shapes.shape_team(team)

    assert shaped["team_id"] == 3
    assert shaped["name"] == "My Squad"
    assert shaped["abbrev"] == "MYS"
    assert shaped["record"] == {"wins": 1, "losses": 0, "ties": 0}
    assert shaped["points_for"] == 128.4
    assert shaped["points_against"] == 101.2

    names = [p["name"] for p in shaped["roster"]]
    assert names == ["Josh Allen", "Flex Player", "Bench Guy"]

    allen = shaped["roster"][0]
    assert allen == {
        "player_id": 102,
        "name": "Josh Allen",
        "position": "QB",
        "slot": "QB",
        "pro_team": "BUF",
        "injury_status": "ACTIVE",
    }
    assert shaped["roster"][1]["pro_team"] == "UNKNOWN_99"
    assert shaped["roster"][2]["slot"] == "BENCH"


def test_shape_team_tolerates_entry_without_player(league_json):
    team = league_json["teams"][0]
    team["roster"]["entries"].append({"lineupSlotId": 21})
    shaped = shapes.shape_team(team)
    ir_row = shaped["roster"][-1]
    assert ir_row["slot"] == "IR"
    assert ir_row["name"] is None
    assert ir_row["position"] == "UNKNOWN_-1"


def test_shape_whoami(league_json, settings):
    out = shapes.shape_whoami(league_json, team_id=3, settings=settings)
    assert out == {
        "league_id": 4242,
        "season": 2026,
        "league_name": "Test League",
        "team_id": 3,
        "team_name": "My Squad",
    }


def test_team_by_id_missing_raises(league_json):
    with pytest.raises(EspnError, match="Team id 42 is not in this league. Its team ids are"):
        shapes.team_by_id(league_json, 42)


def test_find_matchup_returns_game_containing_team(matchup_json):
    game = shapes.find_matchup(matchup_json, team_id=12, period=1)
    assert game["id"] == 6
    assert game["home"]["teamId"] == 12


def test_find_matchup_matches_away_side_too(matchup_json):
    game = shapes.find_matchup(matchup_json, team_id=11, period=1)
    assert game["id"] == 6


def test_find_matchup_bye_week_raises(matchup_json):
    with pytest.raises(EspnError, match="week 2"):
        shapes.find_matchup(matchup_json, team_id=12, period=2)


def test_shape_matchup_full_shape(matchup_json):
    game = matchup_json["schedule"][0]
    out = shapes.shape_matchup(game, matchup_json, my_team_id=12)

    assert out["week"] == 1
    assert out["status"] == "IN_PROGRESS"
    assert out["is_home"] is True

    me = out["my_team"]
    assert {k: me[k] for k in ("team_id", "name", "abbrev", "score", "projected", "win_probability")} == {
        "team_id": 12,
        "name": "My Matchup Team",
        "abbrev": "MMT",
        "score": 73.3,
        "projected": 136.59,
        "win_probability": 0.76,
    }
    # Starters first (by slot id), then bench, then IR — regardless of file order.
    assert [p["name"] for p in me["roster"]] == [
        "Home Starter One",
        "Home Starter NoStats",
        "Home Bench Guy",
        "Home IR Guy",
    ]
    assert me["roster"][0] == {
        "player_id": 202,
        "name": "Home Starter One",
        "position": "RB",
        "slot": "RB",
        "pro_team": "IND",
        "injury_status": "ACTIVE",
        "points": 18.5,
        "projected": 17.77,
    }
    # No stats[] on the player -> projected is None, points still present.
    assert me["roster"][1]["points"] == 7.0
    assert me["roster"][1]["projected"] is None
    assert me["roster"][3]["slot"] == "IR"
    assert me["roster"][3]["projected"] == 9.73

    opp = out["opponent"]
    assert opp["team_id"] == 11
    assert opp["name"] == "Opponent Team"
    assert opp["score"] == 58.52
    assert opp["projected"] == 106.41
    assert opp["win_probability"] == 0.24
    assert [p["name"] for p in opp["roster"]] == [
        "Away Starter One",
        "Away Starter NoStats",
        "Away Bench Guy",
        "Away IR Guy",
    ]
    assert opp["roster"][0]["projected"] == 18.52


def test_shape_matchup_from_away_perspective(matchup_json):
    game = matchup_json["schedule"][0]
    out = shapes.shape_matchup(game, matchup_json, my_team_id=11)
    assert out["is_home"] is False
    assert out["my_team"]["team_id"] == 11
    assert out["opponent"]["team_id"] == 12


def test_shape_matchup_final_status(matchup_json):
    game = matchup_json["schedule"][0]
    game["winner"] = "AWAY"
    out = shapes.shape_matchup(game, matchup_json, my_team_id=12)
    assert out["status"] == "FINAL"


def test_shape_matchup_upcoming_when_no_points(matchup_json):
    game = matchup_json["schedule"][0]
    for side in ("home", "away"):
        game[side]["totalPointsLive"] = 0.0
        game[side]["totalPoints"] = 0.0
    out = shapes.shape_matchup(game, matchup_json, my_team_id=12)
    assert out["status"] == "UPCOMING"


def test_shape_matchup_falls_back_to_total_points_and_null_projection(matchup_json):
    game = matchup_json["schedule"][0]
    for key in ("totalPointsLive", "totalProjectedPoints", "totalProjectedPointsLive", "winProbability"):
        game["home"].pop(key)
    game["home"]["totalPoints"] = 101.234
    out = shapes.shape_matchup(game, matchup_json, my_team_id=12)
    assert out["my_team"]["score"] == 101.23
    assert out["my_team"]["projected"] == 17.77  # falls back to the sum of starters' projections
    assert out["my_team"]["projected_source"] == "sum_of_starters"
    assert out["my_team"]["win_probability"] is None
    for entry in game["home"]["rosterForCurrentScoringPeriod"]["entries"]:
        entry["playerPoolEntry"]["player"].pop("stats", None)
    side = shapes.shape_matchup(game, matchup_json, my_team_id=12)["my_team"]
    assert side["projected"] is None and side["projected_source"] is None


def test_shape_matchup_unknown_opponent_and_missing_roster(matchup_json):
    game = matchup_json["schedule"][0]
    game["away"]["teamId"] = 77
    del game["away"]["rosterForCurrentScoringPeriod"]
    out = shapes.shape_matchup(game, matchup_json, my_team_id=12)
    assert out["opponent"]["team_id"] == 77
    assert out["opponent"]["name"] is None
    assert out["opponent"]["abbrev"] is None
    assert out["opponent"]["roster"] == []


def test_shape_matchup_tolerates_explicit_null_scores(matchup_json):
    game = matchup_json["schedule"][0]
    game["home"]["totalPointsLive"] = None
    game["home"]["totalPoints"] = None
    game["home"]["totalProjectedPointsLive"] = None
    out = shapes.shape_matchup(game, matchup_json, my_team_id=12)
    assert out["my_team"]["score"] == 0.0
    assert out["my_team"]["projected"] == 113.76  # falls back to totalProjectedPoints
    assert out["status"] == "IN_PROGRESS"  # away side still has live points


def test_shape_matchup_player_points_null_becomes_zero(matchup_json):
    game = matchup_json["schedule"][0]
    game["home"]["rosterForCurrentScoringPeriod"]["entries"][1]["playerPoolEntry"]["appliedStatTotal"] = None
    out = shapes.shape_matchup(game, matchup_json, my_team_id=12)
    assert out["my_team"]["roster"][0]["points"] == 0.0


def test_shape_free_agent_full_entry(free_agents_json):
    entry = free_agents_json["players"][0]
    out = shapes.shape_free_agent(entry, scoring_period=1, season=2026)
    assert out == {
        "player_id": 301,
        "name": "Waiver Back",
        "position": "RB",
        "pro_team": "SF",
        "injury_status": "ACTIVE",
        "status": "WAIVERS",
        "percent_owned": 15.4,
        "percent_change": -0.03,
        "rest_of_season_projected": 113.78,
        "season_points": 8.0,
        "week_projected": 4.5,
        "week_points": 8.0,
        "positional_rank": 38,
    }


def test_shape_free_agent_sparse_entry_yields_nulls(free_agents_json):
    entry = free_agents_json["players"][1]
    out = shapes.shape_free_agent(entry, scoring_period=1, season=2026)
    assert out["name"] == "Sparse Receiver"
    assert out["position"] == "WR"
    assert out["pro_team"] == "ARI"
    assert out["injury_status"] == "QUESTIONABLE"
    assert out["status"] == "FREEAGENT"
    for key in (
        "percent_owned",
        "percent_change",
        "rest_of_season_projected",
        "season_points",
        "week_projected",
        "week_points",
        "positional_rank",
    ):
        assert out[key] is None, key


def test_shape_free_agent_rank_zero_is_null(free_agents_json):
    entry = free_agents_json["players"][0]
    entry["ratings"]["0"]["positionalRanking"] = 0
    out = shapes.shape_free_agent(entry, scoring_period=1, season=2026)
    assert out["positional_rank"] is None


def test_shape_free_agent_tolerates_missing_player():
    out = shapes.shape_free_agent({"status": "FREEAGENT"}, scoring_period=1, season=2026)
    assert out["name"] is None
    assert out["position"] == "UNKNOWN_-1"
    assert out["status"] == "FREEAGENT"
    assert out["rest_of_season_projected"] is None


def test_shape_player_id_falls_back_to_pool_entry_id():
    entry = {"lineupSlotId": 0, "playerPoolEntry": {"id": 555, "player": {"fullName": "X"}}}
    assert shapes._shape_player(entry)["player_id"] == 555


def test_stat_requires_exact_season_match():
    player = {"stats": [
        {"seasonId": 2025, "scoringPeriodId": 0, "statSourceId": 1, "appliedTotal": 999.0},
        {"scoringPeriodId": 0, "statSourceId": 1, "appliedTotal": 555.0},  # unlabeled: never matches
        {"seasonId": 2026, "scoringPeriodId": 0, "statSourceId": 1, "appliedTotal": 100.0},
    ]}
    assert shapes._stat(player, period=0, source=1, season=2026) == 100.0
    assert shapes._stat(player, period=0, source=1, season=2024) is None
    assert shapes._stat(player, period=0, source=0, season=2026) is None


def test_shape_player_card_full(player_card_json):
    entry = player_card_json["players"][0]
    out = shapes.shape_player_card(entry, player_card_json)

    assert {k: out[k] for k in ("player_id", "name", "position", "pro_team", "injury_status", "injured")} == {
        "player_id": 4242335,
        "name": "Card Back",
        "position": "RB",
        "pro_team": "IND",
        "injury_status": "ACTIVE",
        "injured": False,
    }
    assert out["eligible_slots"] == ["RB", "RB/WR", "FLEX", "OP"]
    assert out["league_status"] == "ONTEAM"
    assert out["owned_by"] == {"team_id": 12, "name": "My Matchup Team"}
    assert out["ownership"] == {
        "percent_owned": 99.9,
        "percent_started": 99.6,
        "percent_change": 0.0,
        "adp": 6.4,
    }
    assert out["season"] == {"year": 2026, "rest_of_season_projected": 315.58, "points": 25.1, "positional_rank": 4}
    assert out["last_season"] == {"year": 2025, "points": 362.3}
    assert out["outlook"] == "Placeholder outlook: workhorse back with elite volume."

    log = out["game_log"]
    assert [(g["season"], g["week"]) for g in log] == [(2026, 1), (2025, 18), (2025, 17)]
    assert log[0] == {
        "season": 2026,
        "week": 1,
        "points": 25.1,
        "projected": 17.75,
        "played": True,
        "stats": {
            "rush_att": 19,
            "rush_yds": 98,
            "rush_td": 2,
            "rec_yds": 23,
            "receptions": 3,
            "targets": 4,
            "fumbles": 1,
            "fumbles_lost": 1,
            "team_loss": 1,
            "games_played": 1,
        },
    }
    assert log[1]["projected"] is None
    assert log[1]["stats"]["rush_yds"] == 26
    assert "41" not in log[0]["stats"]  # unmapped raw id never leaks
    # 2024 rows (both the season total and the week-17 game) are outside season/season-1.
    assert all(g["season"] in (2026, 2025) for g in log)


def test_round_normalizes_negative_zero():
    assert str(shapes._round(-0.001, 1)) == "0.0"
    assert shapes._round(-0.04) == -0.04


def test_shape_player_card_unknown_owner_team_and_id_fallback(player_card_json):
    entry = player_card_json["players"][0]
    entry["onTeamId"] = 99
    del entry["id"]
    out = shapes.shape_player_card(entry, player_card_json)
    assert out["owned_by"] is None
    assert out["player_id"] == 4242335  # from player.id


def test_shape_player_card_unrostered_and_sparse(player_card_json):
    entry = player_card_json["players"][0]
    entry["onTeamId"] = 0
    entry["status"] = "WAIVERS"
    entry["ratings"]["0"]["positionalRanking"] = 0
    entry["player"]["seasonOutlook"] = ""
    del entry["player"]["ownership"]
    out = shapes.shape_player_card(entry, player_card_json)
    assert out["owned_by"] is None
    assert out["league_status"] == "WAIVERS"
    assert out["season"]["positional_rank"] is None
    assert out["outlook"] is None
    assert out["ownership"] == {
        "percent_owned": None,
        "percent_started": None,
        "percent_change": None,
        "adp": None,
    }


def test_shape_player_card_no_last_season():
    league = {"seasonId": 2026, "scoringPeriodId": 1, "teams": []}
    entry = {"id": 9, "onTeamId": 0, "status": "FREEAGENT", "player": {"fullName": "Rookie", "stats": []}}
    out = shapes.shape_player_card(entry, league)
    assert out["last_season"] is None
    assert out["season"] == {"year": 2026, "rest_of_season_projected": None, "points": None, "positional_rank": None}
    assert out["game_log"] == []
    assert out["eligible_slots"] == []


def test_headshot_url_for_player_and_dst():
    assert shapes.headshot_url(4242335, "RB", "IND") == (
        "https://a.espncdn.com/combiner/i?img=/i/headshots/nfl/players/full/4242335.png&w=350&h=254"
    )
    assert shapes.headshot_url(-16033, "D/ST", "BAL") == "https://a.espncdn.com/i/teamlogos/nfl/500/bal.png"


def test_headshot_url_missing_cases():
    assert shapes.headshot_url(-1, "D/ST", "UNKNOWN_99") is None
    assert shapes.headshot_url(-1, "D/ST", "FA") is None
    assert shapes.headshot_url(None, "WR", "ARI") is None


def test_shape_player_card_includes_headshot_url(player_card_json):
    out = shapes.shape_player_card(player_card_json["players"][0], player_card_json)
    assert out["headshot_url"].endswith("/4242335.png&w=350&h=254")
    assert list(out)[:2] == ["player_id", "headshot_url"]


def test_shape_league_settings_from_fixture(league_settings_json):
    out = shapes.shape_league_settings(league_settings_json)
    assert out["league_name"] == "Test League"
    assert out["size"] == 12
    assert out["is_public"] is False

    scoring = out["scoring"]
    assert scoring["type"] == "H2H_POINTS"
    assert scoring["ppr"] == 1
    rules = scoring["rules"]
    assert rules["pass_yds"] == 0.04 and rules["pass_td"] == 4 and rules["pass_int"] == -2
    assert rules["rush_yds"] == 0.1 and rules["rec_yds"] == 0.1 and rules["receptions"] == 1
    assert rules["fg_made_50_59"] == 5 and rules["fg_made_60_plus"] == 6 and rules["fg_missed"] == -1
    assert rules["dst_sacks"] == 1 and rules["dst_int"] == 2          # from pointsOverrides["16"]
    assert rules["dst_yards_allowed_200_299"] == 2 and rules["dst_yards_allowed_550_plus"] == -7
    assert rules["fumble_recovered_td"] == 6
    assert "team_win" not in rules                                     # zero-point items dropped
    assert scoring["summary"] == (
        "Full PPR · 25 pass yds/pt · 10 rush/rec yds/pt · 4-pt pass TD · 6-pt rush/rec TD · -2 INT · -2 fumble lost"
    )

    roster = out["roster"]
    assert roster["lineup"] == {"QB": 1, "RB": 2, "WR": 2, "TE": 1, "D/ST": 1, "K": 1, "BENCH": 7, "IR": 1, "FLEX": 1}
    assert list(roster["lineup"]) == ["QB", "RB", "WR", "TE", "D/ST", "K", "BENCH", "IR", "FLEX"]  # slot-id order
    assert roster["position_limits"] == {"QB": 4, "RB": 8, "WR": 8, "TE": 3, "K": 3, "D/ST": 3}
    assert roster["move_limit"] is None
    assert roster["lineup_lock"] == "INDIVIDUAL_GAME"

    assert out["schedule"] == {
        "regular_season_weeks": 14, "matchup_weeks_per_period": 1, "playoff_teams": 6,
        "playoff_seeding_tiebreaker": "TOTAL_POINTS_SCORED", "current_week": 1, "final_week": 17,
    }
    assert out["waivers"] == {
        "type": "WAIVERS_TRADITIONAL", "uses_faab": False, "budget": None, "min_bid": None, "waiver_hours": 24,
        "order_resets": True,
        "process_days": ["MONDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"],
    }
    assert out["trades"] == {"deadline": "2026-12-02", "review_hours": 24, "veto_votes_required": 5}


def test_shape_league_settings_sparse():
    out = shapes.shape_league_settings({})
    assert out["league_name"] is None and out["size"] is None
    assert out["scoring"] == {"type": None, "ppr": 0, "rules": {}, "summary": "Standard (no PPR)"}
    assert out["roster"] == {"lineup": {}, "position_limits": {}, "move_limit": None, "lineup_lock": None}
    assert out["trades"]["deadline"] is None


def test_scoring_summary_half_ppr_and_split_rules():
    league = {"settings": {"scoringSettings": {"scoringItems": [
        {"statId": 53, "points": 0.5}, {"statId": 24, "points": 0.1}, {"statId": 42, "points": 0.2},
        {"statId": 25, "points": 6}, {"statId": 43, "points": 4}, {"statId": 20, "points": -1},
    ]}}}
    summary = shapes.shape_league_settings(league)["scoring"]["summary"]
    assert summary == "Half PPR · 10 rush yds/pt · 5 rec yds/pt · 6-pt rush TD · 4-pt rec TD · -1 INT"


def test_scoring_summary_flags_non_points_leagues():
    league = {"settings": {"scoringSettings": {"scoringType": "H2H_CATEGORY", "scoringItems": []}}}
    summary = shapes.shape_league_settings(league)["scoring"]["summary"]
    assert summary.startswith("H2H_CATEGORY (not points-based")


def _proj_args(roster_settings_json, projections_json, pro_schedules_json):
    team = roster_settings_json["teams"][0]
    counts = {int(k): v for k, v in roster_settings_json["settings"]["rosterSettings"]["lineupSlotCounts"].items()}
    return 2, team["roster"]["entries"], projections_json["players"], pro_schedules_json, counts


def test_shape_projections_rows_and_lineup(roster_settings_json, projections_json, pro_schedules_json):
    out = shapes.shape_projections(*_proj_args(roster_settings_json, projections_json, pro_schedules_json), season=2026, current_week=1, now_ms=0)
    assert out["week"] == 2 and out["current_week"] == 1
    names = [p["name"] for p in out["players"]]
    assert names == ["QB One", "RB One", "WR One", "WR Two", "TE One", "Def One", "Kicker One", "WR Bench"]
    rb = out["players"][1]
    assert rb == {
        "player_id": 4242335, "name": "RB One", "position": "RB", "pro_team": "IND",
        "injury_status": "ACTIVE", "slot": "RB", "opponent": "@KC",
        "kickoff": "2026-09-21T00:20:00Z", "game_state": "not_started", "points": None,
        "espn_projection": 17.68, "projected": 17.68,
    }
    assert out["players"][5]["opponent"] == "vs NO"
    assert out["current_total"] == 92.76
    assert out["suggested_total"] == 102.78
    assert [(r["slot"], r["name"]) for r in out["suggested_lineup"]] == [
        ("QB", "QB One"), ("RB", "RB One"), ("WR", "WR One"), ("WR", "WR Two"), ("TE", "TE One"),
        ("D/ST", "Def One"), ("K", "Kicker One"), ("FLEX", "WR Bench"),
    ]
    assert out["changes"] == {
        "start": [{"slot": "FLEX", "player_id": 3916433, "name": "WR Bench", "projected": 10.02, "game_state": "not_started"}],
        "sit": [],
        "gain": 10.02,
    }


def test_shape_projections_bye_and_missing_projection(roster_settings_json, projections_json, pro_schedules_json):
    for team in pro_schedules_json["settings"]["proTeams"]:
        if team["id"] == 11:
            team["byeWeek"] = 2
    projections_json["players"] = [p for p in projections_json["players"] if p["id"] != 4361050]  # drop TE
    out = shapes.shape_projections(*_proj_args(roster_settings_json, projections_json, pro_schedules_json), season=2026, current_week=1, now_ms=0)
    rb = next(p for p in out["players"] if p["name"] == "RB One")
    assert rb["opponent"] == "BYE" and rb["kickoff"] is None
    te = next(p for p in out["players"] if p["name"] == "TE One")
    assert te["projected"] is None
    assert out["current_total"] == round(92.76 - 9.96, 2)


def test_shape_projections_empty_inputs():
    out = shapes.shape_projections(1, [], [], {}, {}, season=2026)
    assert out == {"week": 1, "current_week": None, "players": [], "current_total": 0,
                   "suggested_lineup": [], "suggested_total": 0,
                   "changes": {"start": [], "sit": [], "gain": 0}}


def test_shape_projections_ignores_prior_season_stats_listed_first(
    roster_settings_json, projections_json, pro_schedules_json
):
    for p in projections_json["players"]:
        p["player"]["stats"].insert(0, {"seasonId": 2025, "scoringPeriodId": 2, "statSourceId": 1, "appliedTotal": 99.9})
    out = shapes.shape_projections(
        *_proj_args(roster_settings_json, projections_json, pro_schedules_json), season=2026, now_ms=0
    )
    assert next(p for p in out["players"] if p["name"] == "RB One")["projected"] == 17.68


def test_shape_standings_rows_and_order(standings_json):
    out = shapes.shape_standings(standings_json, my_team_id=12)
    assert {k: out[k] for k in ("season", "week", "playoff_teams", "playoff_seeding_tiebreaker")} == {
        "season": 2026, "week": 1, "playoff_teams": 6, "playoff_seeding_tiebreaker": "TOTAL_POINTS_SCORED",
    }
    assert [t["rank"] for t in out["teams"]] == [1, 2, 3, 4]
    assert [t["team_id"] for t in out["teams"]] == [12, 5, 7, 3]
    assert out["teams"][0] == {
        "rank": 1, "team_id": 12, "name": "My Standings Team", "abbrev": "MST", "owner": "Alex Owner",
        "is_me": True, "record": {"wins": 2, "losses": 0, "ties": 0},
        "points_for": 231.5, "points_against": 190.2, "streak": "W2", "games_back": 0.0,
        "projected_rank": 3, "waiver_priority": 5,
        "transactions": {"acquisitions": 1, "drops": 1, "trades": 0, "faab_spent": 12},
        "clinched": None,
    }
    by_id = {t["team_id"]: t for t in out["teams"]}
    assert by_id[5]["owner"] == "espnfan2" and by_id[5]["clinched"] == "CLINCHED_PLAYOFFS"
    assert by_id[7]["owner"] == "Casey" and by_id[7]["streak"] == "L1"
    assert by_id[3]["owner"] is None and by_id[3]["streak"] == "L2" and by_id[3]["games_back"] == 2.0
    assert [t["is_me"] for t in out["teams"]] == [True, False, False, False]


def test_shape_standings_unseeded_teams_sort_by_record_and_ranks_are_gapless(standings_json):
    for t in standings_json["teams"]:
        t["playoffSeed"] = 0
    out = shapes.shape_standings(standings_json, my_team_id=None)
    assert [t["team_id"] for t in out["teams"]] == [12, 5, 7, 3]   # 2-0 231.5, 2-0 220.0, 1-1, 0-2
    assert [t["rank"] for t in out["teams"]] == [1, 2, 3, 4]
    assert not any(t["is_me"] for t in out["teams"])


def test_shape_standings_zero_rank_fields_become_null(standings_json):
    standings_json["teams"][0]["currentProjectedRank"] = 0
    standings_json["teams"][0]["waiverRank"] = 0
    standings_json["teams"][0]["record"]["overall"]["streakType"] = "NONE"
    standings_json["teams"][0]["record"]["overall"]["streakLength"] = 0
    row = shapes.shape_standings(standings_json, my_team_id=12)["teams"][0]
    assert row["projected_rank"] is None and row["waiver_priority"] is None and row["streak"] is None


def test_shape_standings_sparse():
    assert shapes.shape_standings({}, my_team_id=1) == {
        "season": None, "week": None, "playoff_teams": None, "playoff_seeding_tiebreaker": None, "teams": [],
    }
    row = shapes.shape_standings({"teams": [{"id": 9}]}, my_team_id=9)["teams"][0]
    assert row["rank"] == 1 and row["is_me"] is True and row["record"] == {"wins": 0, "losses": 0, "ties": 0}
    assert row["owner"] is None and row["transactions"] == {"acquisitions": 0, "drops": 0, "trades": 0, "faab_spent": 0}


def test_shape_comparison_rows(compare_json, pro_schedules_json):
    ordered = [next(p for p in compare_json["players"] if p["id"] == pid) for pid in (4242335, 4361370)]
    rows = shapes.shape_comparison(ordered, compare_json, 2, pro_schedules_json)
    assert [r["name"] for r in rows] == ["Compare Back", "Compare Receiver"]
    back = rows[0]
    assert back == {
        "player_id": 4242335, "name": "Compare Back", "position": "RB", "pro_team": "IND",
        "injury_status": "ACTIVE", "league_status": "ONTEAM", "owned_by": "My Matchup Team",
        "headshot_url": "https://a.espncdn.com/combiner/i?img=/i/headshots/nfl/players/full/4242335.png&w=350&h=254",
        "week": {"projected": 17.68, "opponent": "@KC", "kickoff": "2026-09-21T00:20:00Z"},
        "season": {"rest_of_season_projected": 315.58, "points": 25.1, "positional_rank": 4, "games": 1, "avg": 25.1},
        "last_3": [25.1],
        # The fixture's season-total line has no games-played stat, and last season's weekly log
        # is partial, so no average is invented.
        "last_season": {"points": 362.3, "games": None, "avg": None},
        "percent_owned": 99.9, "percent_change": 0.0,
    }
    rec = rows[1]
    assert rec["league_status"] == "FREEAGENT" and rec["owned_by"] is None
    assert rec["week"] == {"projected": 15.55, "opponent": "@BAL", "kickoff": "2026-09-20T17:00:00Z"}
    assert rec["last_season"] == {"points": 268.0, "games": None, "avg": None}
    assert rec["last_3"] == [28.2]


def test_shape_comparison_unknown_id_and_no_last_season(compare_json, pro_schedules_json):
    entry = next(p for p in compare_json["players"] if p["id"] == 4242335)
    entry["player"]["stats"] = [s for s in entry["player"]["stats"] if s["seasonId"] == 2026]
    rows = shapes.shape_comparison([entry, {"id": 99, "error": "ESPN returned no player with id 99."}], compare_json, 2, {})
    assert rows[0]["last_season"] is None and rows[0]["week"]["opponent"] is None
    assert rows[1] == {"player_id": 99, "error": "ESPN returned no player with id 99."}


def test_shape_matchup_projected_falls_back_to_sum_of_starter_projections(matchup_json):
    game = matchup_json["schedule"][0]
    for key in ("totalProjectedPoints", "totalProjectedPointsLive"):
        game["home"].pop(key, None)
    out = shapes.shape_matchup(game, matchup_json, my_team_id=12)
    # Home starters with projections: Starter One 17.77 (NoStats has none); bench/IR excluded.
    assert out["my_team"]["projected"] == 17.77


def test_shape_matchup_final_past_week_uses_final_totals(matchup_json):
    game = matchup_json["schedule"][0]
    game["winner"] = "HOME"
    for side in ("home", "away"):
        game[side].pop("totalPointsLive", None)
        game[side].pop("totalProjectedPointsLive", None)
    game["home"]["totalPoints"], game["away"]["totalPoints"] = 120.5, 99.25
    out = shapes.shape_matchup(game, matchup_json, my_team_id=12)
    assert out["status"] == "FINAL"
    assert out["my_team"]["score"] == 120.5 and out["opponent"]["score"] == 99.25
    assert out["my_team"]["projected_source"] == "espn"  # totalProjectedPoints still present


def test_find_team_by_name_matches_abbrev_name_and_contains(league_json):
    assert shapes.find_team_by_name(league_json, "mys")["id"] == 3
    assert shapes.find_team_by_name(league_json, "rival team")["id"] == 5
    assert shapes.find_team_by_name(league_json, "RIVAL")["id"] == 5


def test_find_team_by_name_errors_list_teams(league_json):
    with pytest.raises(EspnError, match=r"No team matches 'nobody'") as exc:
        shapes.find_team_by_name(league_json, "nobody")
    assert "My Squad (MYS, id 3)" in str(exc.value) and "Rival Team (RIV, id 5)" in str(exc.value)
    league_json["teams"].append({"id": 9, "name": "Rival Two", "abbrev": "RV2"})
    with pytest.raises(EspnError, match="matches 2 teams") as exc:
        shapes.find_team_by_name(league_json, "rival")
    assert "id 9" in str(exc.value)


def test_shape_team_with_league_adds_owner_and_projection(league_json):
    team = league_json["teams"][0]
    out = shapes.shape_team(team, league=league_json, scoring_period=1, season=2026)
    assert out["owner"] == "Alex Owner"
    allen = next(p for p in out["roster"] if p["name"] == "Josh Allen")
    assert allen["projected"] == 22.4
    assert next(p for p in out["roster"] if p["name"] == "Bench Guy")["projected"] is None
    plain = shapes.shape_team(team)
    assert "owner" not in plain and "projected" not in plain["roster"][0]


# --- _iso_utc -----------------------------------------------------------------


def test_iso_utc_seconds_precision():
    # 1789470515522 ms has a fractional second (.522); the helper truncates it.
    assert iso_utc(1789470515522) == "2026-09-15T11:08:35Z"
    assert iso_utc(1789542000000) == "2026-09-16T07:00:00Z"


def test_iso_utc_none_or_zero_is_none():
    assert iso_utc(None) is None
    assert iso_utc(0) is None


# --- shape_transactions ---------------------------------------------------------


def test_shape_transactions_empty_input():
    assert shapes.shape_transactions({}, {}) == {"week": None, "transactions": []}


def test_shape_transactions_default_hides_lineup_moves_and_sorts_newest_first(
    transactions_json, players_index
):
    index_by_id = {p["id"]: p for p in players_index}
    out = shapes.shape_transactions(transactions_json, index_by_id)
    assert out["week"] == 2
    assert [t["id"] for t in out["transactions"]] == ["t-waiver", "t-fa", "t-trade"]


def test_shape_transactions_waiver_row_shape_and_summary(transactions_json, players_index):
    index_by_id = {p["id"]: p for p in players_index}
    out = shapes.shape_transactions(transactions_json, index_by_id)
    row = out["transactions"][0]
    assert row["id"] == "t-waiver"
    assert row["type"] == "WAIVER"
    assert row["status"] == "PENDING"
    assert row["week"] == 2
    assert row["team"] == {"team_id": 12, "name": "My Matchup Team"}
    assert row["proposed"] == "2026-09-15T11:08:35Z"
    assert row["processed"] == "2026-09-16T07:00:00Z"
    assert row["bid"] == 7
    assert row["items"] == [
        {
            "action": "ADD",
            "player_id": 4696044,
            "name": None,
            "position": "UNKNOWN_-1",
            "pro_team": "UNKNOWN_-1",
            "from_team": None,
            "to_team": "My Matchup Team",
            "from_slot": None,
            "to_slot": None,
        },
        {
            "action": "DROP",
            "player_id": 103,
            "name": None,
            "position": "UNKNOWN_-1",
            "pro_team": "UNKNOWN_-1",
            "from_team": "My Matchup Team",
            "to_team": None,
            "from_slot": None,
            "to_slot": None,
        },
    ]
    assert row["summary"] == "Waiver claim pending ($7): add player 4696044, drop player 103"


def test_shape_transactions_trade_summary(transactions_json, players_index):
    index_by_id = {p["id"]: p for p in players_index}
    out = shapes.shape_transactions(transactions_json, index_by_id)
    trade = out["transactions"][-1]
    assert trade["id"] == "t-trade"
    assert trade["type"] == "TRADE"
    assert trade["status"] == "EXECUTED"
    assert trade["espn_type"] == "TRADE_ACCEPT"
    assert trade["items"][0]["name"] == "Jonathan Taylor"
    assert trade["items"][1]["name"] == "A.J. Brown"
    assert (
        trade["summary"]
        == "Trade executed: My Matchup Team sends Jonathan Taylor; Rival Team sends A.J. Brown"
    )


def test_shape_transactions_include_lineup_moves(transactions_json, players_index):
    index_by_id = {p["id"]: p for p in players_index}
    out = shapes.shape_transactions(transactions_json, index_by_id, include_lineup_moves=True)
    assert [t["id"] for t in out["transactions"]] == ["t-waiver", "t-lineup", "t-fa", "t-trade"]


def test_shape_transactions_lineup_summary(transactions_json, players_index):
    index_by_id = {p["id"]: p for p in players_index}
    out = shapes.shape_transactions(transactions_json, index_by_id, include_lineup_moves=True)
    lineup = next(t for t in out["transactions"] if t["id"] == "t-lineup")
    assert lineup["type"] == "LINEUP"
    assert lineup["espn_type"] == "ROSTER"
    assert lineup["summary"] == "Lineup change: player 101 to FLEX, player 102 to RB"


def test_shape_transactions_team_id_filter_includes_trade_counterparty(transactions_json, players_index):
    index_by_id = {p["id"]: p for p in players_index}
    out = shapes.shape_transactions(
        transactions_json, index_by_id, team_id=5, include_lineup_moves=True
    )
    assert [t["id"] for t in out["transactions"]] == ["t-lineup", "t-fa", "t-trade"]


def test_shape_transactions_team_id_filter_hides_lineup_by_default(transactions_json, players_index):
    index_by_id = {p["id"]: p for p in players_index}
    out = shapes.shape_transactions(transactions_json, index_by_id, team_id=5)
    assert [t["id"] for t in out["transactions"]] == ["t-fa", "t-trade"]


def test_shape_transactions_limit(transactions_json, players_index):
    index_by_id = {p["id"]: p for p in players_index}
    out = shapes.shape_transactions(transactions_json, index_by_id, limit=1)
    assert [t["id"] for t in out["transactions"]] == ["t-waiver"]


def test_shape_transactions_sparse_transaction_tolerated():
    league = {"transactions": [{"id": "t-sparse"}]}
    out = shapes.shape_transactions(league, {})
    assert out["week"] is None
    row = out["transactions"][0]
    assert row["id"] == "t-sparse"
    assert row["type"] is None
    assert row["status"] is None
    assert row["week"] is None
    assert row["team"] == {"team_id": None, "name": None}
    assert row["proposed"] is None
    assert row["processed"] is None
    assert row["bid"] == 0
    assert row["items"] == []
    assert row["summary"] == "Transaction"


def test_shape_transactions_trade_decline_and_draft(transactions_json, players_index):
    transactions_json["transactions"] += [
        {"id": "t-decl", "type": "TRADE_DECLINE", "status": "EXECUTED", "teamId": 5, "scoringPeriodId": 2,
         "bidAmount": 0, "proposedDate": 1789480000000, "processDate": None,
         "items": [{"type": "TRADE", "playerId": 4242335, "fromTeamId": 12, "toTeamId": 5}]},
        {"id": "t-draft", "type": "DRAFT", "status": "EXECUTED", "teamId": 12, "scoringPeriodId": 0,
         "bidAmount": 0, "proposedDate": 1789490000000, "processDate": None,
         "items": [{"type": "DRAFT", "playerId": 1001, "fromTeamId": 0, "toTeamId": 12}]},
    ]
    index = {p["id"]: p for p in players_index}
    rows = {r["id"]: r for r in shapes.shape_transactions(transactions_json, index, limit=50)["transactions"]}
    assert rows["t-decl"]["type"] == "TRADE" and rows["t-decl"]["status"] == "DECLINED"
    assert rows["t-decl"]["espn_type"] == "TRADE_DECLINE"
    assert rows["t-draft"]["type"] == "DRAFT"
    assert "A.J. Brown" in rows["t-draft"]["summary"]


def test_shape_comparison_last_season_average_uses_season_total_games(compare_json, pro_schedules_json):
    entry = next(p for p in compare_json["players"] if p["id"] == 4242335)
    for st in entry["player"]["stats"]:
        if st.get("seasonId") == 2025 and st.get("scoringPeriodId") == 0 and st.get("statSourceId") == 0:
            st.setdefault("stats", {})["210"] = 17
    row = shapes.shape_comparison([entry], compare_json, 2, pro_schedules_json)[0]
    assert row["last_season"] == {"points": 362.3, "games": 17, "avg": 21.31}


NOW = 1_800_000_000_000  # fixed "now" for trade outcome tests


def _trade(id_, type_, *, related=None, items=(), status=None, proposed=1, processed=None, **extra):
    return {"id": id_, "type": type_, "status": status, "proposedDate": proposed, "processDate": processed,
            "relatedTransactionId": related, "teamId": 1, "items": list(items), **extra}


TRADE_ITEMS = [{"type": "TRADE", "playerId": 7, "fromTeamId": 1, "toTeamId": 2},
               {"type": "TRADE", "playerId": 8, "fromTeamId": 2, "toTeamId": 1},
               {"type": "DROP", "playerId": 9, "fromTeamId": 2, "toTeamId": 0}]
TEAMS = [{"id": 1, "name": "Mine"}, {"id": 2, "name": "Alex"}]


def test_accepted_and_upheld_trade_is_one_executed_row_with_players():
    rows = [_trade("p1", "TRADE_PROPOSAL", items=TRADE_ITEMS, status="EXECUTED", proposed=1),
            _trade("a1", "TRADE_ACCEPT", related="p1", status="PENDING", proposed=2),
            _trade("u1", "TRADE_UPHOLD", related="p1", status="EXECUTED", proposed=3, processed=4)]
    out = shapes.shape_transactions({"transactions": rows, "teams": TEAMS}, {}, now_ms=NOW)["transactions"]
    assert len(out) == 1
    t = out[0]
    assert t["id"] == "p1" and t["status"] == "EXECUTED" and t["trade_steps"] == ["TRADE_PROPOSAL", "TRADE_ACCEPT", "TRADE_UPHOLD"]
    assert [i["player_id"] for i in t["items"]] == [7, 8, 9]
    assert t["summary"] == "Trade executed: Mine sends player 7; Alex sends player 8; Alex drops player 9"


def test_unanswered_proposal_expires_after_the_trade_deadline():
    rows = [_trade("p1", "TRADE_PROPOSAL", items=TRADE_ITEMS, status="PENDING")]
    league = {"transactions": rows, "teams": TEAMS, "settings": {"tradeSettings": {"deadlineDate": NOW - 1}}}
    assert shapes.shape_transactions(league, {}, now_ms=NOW)["transactions"][0]["status"] == "EXPIRED"
    league["settings"]["tradeSettings"]["deadlineDate"] = NOW + 1
    assert shapes.shape_transactions(league, {}, now_ms=NOW)["transactions"][0]["status"] == "PROPOSED"


def test_declined_and_vetoed_trades():
    for step, outcome in (("TRADE_DECLINE", "DECLINED"), ("TRADE_VETO", "VETOED")):
        rows = [_trade("p1", "TRADE_PROPOSAL", items=TRADE_ITEMS), _trade("x", step, related="p1", proposed=2)]
        assert shapes.shape_transactions({"transactions": rows, "teams": TEAMS}, {}, now_ms=NOW)["transactions"][0]["status"] == outcome


def test_accepted_trade_waiting_for_review_then_executed_once_processed():
    rows = [_trade("p1", "TRADE_PROPOSAL", items=TRADE_ITEMS), _trade("a1", "TRADE_ACCEPT", related="p1", proposed=2, processed=NOW + 5)]
    league = {"transactions": rows, "teams": TEAMS}
    assert shapes.shape_transactions(league, {}, now_ms=NOW)["transactions"][0]["status"] == "ACCEPTED"
    assert shapes.shape_transactions(league, {}, now_ms=NOW + 10)["transactions"][0]["status"] == "EXECUTED"


def test_processed_waiver_claim_hides_its_old_pending_row():
    add = [{"type": "ADD", "playerId": 5, "fromTeamId": 0, "toTeamId": 1}]
    rows = [{"id": "w1", "type": "WAIVER", "status": "PENDING", "teamId": 1, "proposedDate": 1, "items": add},
            {"id": "w2", "type": "WAIVER", "status": "EXECUTED", "teamId": 1, "proposedDate": 2, "items": add},
            {"id": "w3", "type": "WAIVER", "status": "PENDING", "teamId": 1, "proposedDate": 3,
             "items": [{"type": "ADD", "playerId": 6, "fromTeamId": 0, "toTeamId": 1}]}]
    out = shapes.shape_transactions({"transactions": rows, "teams": TEAMS}, {}, now_ms=NOW)["transactions"]
    assert [(t["id"], t["status"]) for t in out] == [("w3", "PENDING"), ("w2", "EXECUTED")]


def test_new_pending_claim_for_a_player_claimed_before_stays_visible():
    add = [{"type": "ADD", "playerId": 5, "fromTeamId": 0, "toTeamId": 1}]
    rows = [{"id": "old", "type": "WAIVER", "status": "EXECUTED", "teamId": 1, "proposedDate": 1, "processDate": 2, "items": add},
            {"id": "new", "type": "WAIVER", "status": "PENDING", "teamId": 1, "proposedDate": 10, "items": add}]
    out = shapes.shape_transactions({"transactions": rows, "teams": TEAMS}, {}, now_ms=NOW)["transactions"]
    assert [t["id"] for t in out] == ["new", "old"]


def test_find_matchup_explains_a_season_that_is_over():
    league = {"schedule": [{"matchupPeriodId": 14, "home": {"teamId": 1}, "away": {"teamId": 2}},
                           {"matchupPeriodId": 15, "home": {"teamId": 3}, "away": {"teamId": 4}}]}
    with pytest.raises(EspnError, match="out of the playoffs or has a playoff bye"):
        shapes.find_matchup(league, 1, 15)


def test_game_summary_reads_record_and_broadcast_from_the_header():
    from espn_mcp import public_shapes
    header = {"id": "9", "competitions": [{"date": "2026-12-11T01:15Z", "status": {"type": {"state": "post"}},
              "broadcasts": [{"media": {"shortName": "Prime Video"}}],
              "competitors": [{"homeAway": "home", "team": {"id": "17", "displayName": "Patriots"},
                               "record": [{"type": "total", "summary": "7-6"}]}]}]}
    game = public_shapes.shape_summary({"header": header}, "nfl")["game"]
    assert game["teams"][0]["record"] == "7-6" and game["broadcasts"] == ["Prime Video"]


def test_season_line_ignores_espns_always_zero_split_2_entry():
    # Real ESPN data: a split-2 season projection of 0 can come before the real split-0 one.
    player = {"stats": [
        {"seasonId": 2026, "scoringPeriodId": 0, "statSourceId": 1, "statSplitTypeId": 2, "appliedTotal": 0},
        {"seasonId": 2026, "scoringPeriodId": 0, "statSourceId": 1, "statSplitTypeId": 0, "appliedTotal": 45.09},
    ]}
    entry = {"id": 1, "status": "FREEAGENT", "player": player}
    assert shapes.shape_free_agent(entry, 14, 2026)["rest_of_season_projected"] == 45.09


def test_placeholder_adp_is_null():
    entry = {"id": 1, "player": {"ownership": {"averageDraftPosition": 170.0}}}
    assert shapes.shape_player_card(entry, {"seasonId": 2026})["ownership"]["adp"] is None


def test_find_matchup_beyond_the_listed_schedule_does_not_claim_the_season_ended():
    league = {"schedule": [{"matchupPeriodId": 14, "home": {"teamId": 1}, "away": {"teamId": 2}}]}
    with pytest.raises(EspnError, match="no matchups for week 15 yet") as e:
        shapes.find_matchup(league, 1, 15)
    assert "ends" not in str(e.value)


def test_projections_use_actual_points_once_a_game_is_final_and_lock_started_players(
    roster_settings_json, projections_json, pro_schedules_json
):
    # RB One's week 2 game is over: he scored 3.0, not his 17.68 projection, and can't be benched.
    for p in projections_json["players"]:
        if p["player"]["fullName"] == "RB One":
            p["player"]["stats"].append({"seasonId": 2026, "scoringPeriodId": 2, "statSourceId": 0, "appliedTotal": 3.0})
    out = shapes.shape_projections(
        *_proj_args(roster_settings_json, projections_json, pro_schedules_json), season=2026, now_ms=4_000_000_000_000
    )
    rb = next(p for p in out["players"] if p["name"] == "RB One")
    assert (rb["game_state"], rb["points"], rb["espn_projection"], rb["projected"]) == ("final", 3.0, 17.68, 3.0)
    # Every game in the fixture is over, so nobody can be moved and nothing is suggested.
    assert out["changes"]["start"] == [] and out["changes"]["sit"] == []
    assert out["current_total"] == out["suggested_total"]


def test_accepted_trade_executes_once_the_review_period_ends():
    rows = [{"id": "p", "type": "TRADE_PROPOSAL", "teamId": 1, "proposedDate": 1,
             "items": [{"type": "TRADE", "playerId": 5, "fromTeamId": 1, "toTeamId": 2}]},
            {"id": "a", "type": "TRADE_ACCEPT", "status": "ACCEPTED", "teamId": 2, "proposedDate": 1000,
             "relatedTransactionId": "p", "items": []}]
    league = {"transactions": rows, "teams": TEAMS, "settings": {"tradeSettings": {"revisionHours": 24}}}
    day = 24 * 3600 * 1000
    before = shapes.shape_transactions(league, {}, now_ms=1000 + day - 1)["transactions"][0]["status"]
    after = shapes.shape_transactions(league, {}, now_ms=1000 + day + 1)["transactions"][0]["status"]
    assert (before, after) == ("ACCEPTED", "EXECUTED")


def test_feed_trade_missing_from_the_log_gets_its_own_row():
    feed = [{"id": "t9", "date": 5000, "messages": [
        {"messageTypeId": 244, "targetId": 5, "from": 1, "to": 2},
        {"messageTypeId": 244, "targetId": 6, "from": 2, "to": 1}]}]
    out = shapes.shape_transactions({"transactions": [], "teams": TEAMS}, {}, now_ms=NOW, trade_activity=feed)
    (row,) = out["transactions"]
    assert row["id"] == "activity-t9" and row["type"] == "TRADE" and row["status"] == "EXECUTED"
    assert {i["player_id"] for i in row["items"]} == {5, 6}


def test_trade_with_players_matches_its_feed_entry_and_adds_no_duplicate():
    rows = [{"id": "p", "type": "TRADE_PROPOSAL", "teamId": 1, "proposedDate": 1,
             "items": [{"type": "TRADE", "playerId": 5, "fromTeamId": 1, "toTeamId": 2}]},
            {"id": "a", "type": "TRADE_ACCEPT", "status": "EXECUTED", "teamId": 2, "proposedDate": 10,
             "relatedTransactionId": "p", "items": []}]
    feed = [{"id": "t1", "date": 20, "messages": [{"messageTypeId": 244, "targetId": 5, "from": 1, "to": 2}]}]
    out = shapes.shape_transactions({"transactions": rows, "teams": TEAMS}, {}, now_ms=NOW, trade_activity=feed)
    assert [t["id"] for t in out["transactions"]] == ["p"]


def test_failed_claim_gives_a_plain_reason():
    rows = [{"id": "w", "type": "WAIVER", "status": "FAILED_INVALIDPLAYERSOURCE", "teamId": 1, "proposedDate": 1,
             "items": [{"type": "ADD", "playerId": 5, "fromTeamId": 0, "toTeamId": 1}]}]
    (t,) = shapes.shape_transactions({"transactions": rows, "teams": TEAMS}, {}, now_ms=NOW)["transactions"]
    assert t["failure_reason"].startswith("the player was no longer available")
    assert (t["status"], t["espn_status"]) == ("FAILED", "FAILED_INVALIDPLAYERSOURCE")
    assert t["summary"] == "Waiver claim failed: add player 5 — the player was no longer available, usually because another team claimed him first"


def test_projections_can_keep_a_position_out_of_flex_slots(roster_settings_json, projections_json, pro_schedules_json):
    args = _proj_args(roster_settings_json, projections_json, pro_schedules_json)
    allowed = shapes.shape_projections(*args, season=2026, now_ms=0)
    assert ("FLEX", "WR Bench") in [(r["slot"], r["name"]) for r in allowed["suggested_lineup"]]
    kept_out = shapes.shape_projections(*args, season=2026, now_ms=0, keep_out_of_flex={"WR"})
    assert all(not (r["slot"] == "FLEX" and r["name"].startswith("WR")) for r in kept_out["suggested_lineup"])


def test_matchup_week_past_the_season_says_when_the_season_ends():
    league = {"settings": {"scheduleSettings": {"matchupPeriods": {"1": [1], "14": [14], "15": [15, 16], "16": [17]}}}}
    with pytest.raises(EspnError, match="season ends at week 17"):
        shapes.scoring_period_for_matchup(league, 18)


def test_missed_weeks_are_labeled_bye_or_did_not_play():
    profile = {"season": {"year": 2026}, "game_log": [
        {"season": 2026, "week": 1, "points": 10.0}, {"season": 2026, "week": 3, "points": 0.0}]}
    shapes.mark_missed_weeks(profile, bye_week=2, current_week=5)
    rows = {r["week"]: r.get("missed") for r in profile["game_log"]}
    assert rows == {4: "no game recorded (did not play)", 3: None, 2: "bye week", 1: None}
    assert profile["bye_week"] == 2
