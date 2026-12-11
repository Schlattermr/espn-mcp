"""ESPN fantasy response shaping: players."""

from __future__ import annotations

from espn_mcp import ids
from espn_mcp.schedules import game_context
from espn_mcp.stats import shape_stat_line
from typing import Any
from espn_mcp.shapes.common import ACTUAL_SOURCE_ID, BENCH_SLOT, HEADSHOT_URL, IR_SLOT, PROJECTION_SOURCE_ID, SEASON_PERIOD, TEAM_LOGO_URL, _find_team, _round, _stat

def shape_free_agent(entry: dict[str, Any], scoring_period: int, season: int) -> dict[str, Any]:
    """Shape one kona_player_info players[] entry for the free-agent list."""
    player = entry.get("player") or {}
    ownership = player.get("ownership") or {}
    season_rating = (entry.get("ratings") or {}).get("0") or {}
    return {
        "player_id": entry.get("id"),
        "name": player.get("fullName"),
        "position": ids.name(ids.POSITIONS, player.get("defaultPositionId", -1)),
        "pro_team": ids.name(ids.PRO_TEAMS, player.get("proTeamId", -1)),
        "injury_status": player.get("injuryStatus"),
        "status": entry.get("status"),
        "percent_owned": _round(ownership.get("percentOwned"), ndigits=1),
        "percent_change": _round(ownership.get("percentChange")),
        "rest_of_season_projected": _stat(
            player, period=SEASON_PERIOD, source=PROJECTION_SOURCE_ID, season=season
        ),
        "season_points": _stat(
            player, period=SEASON_PERIOD, source=ACTUAL_SOURCE_ID, season=season
        ),
        "week_projected": _stat(
            player, period=scoring_period, source=PROJECTION_SOURCE_ID, season=season
        ),
        "week_points": _stat(
            player, period=scoring_period, source=ACTUAL_SOURCE_ID, season=season
        ),
        # ESPN reports 0 for unranked players; surface that as null, not "rank 0".
        "positional_rank": season_rating.get("positionalRanking") or None,
    }


_NON_STARTING_SLOTS = {BENCH_SLOT, IR_SLOT}

# ESPN reports 170.0 for every player once the draft season is over: a placeholder, not an ADP.
ADP_PLACEHOLDER = 170.0


def _adp(ownership: dict[str, Any]) -> float | None:
    adp = _round(ownership.get("averageDraftPosition"), ndigits=1)
    return None if adp is None or adp == ADP_PLACEHOLDER or adp <= 0 else adp


def _game_log(player: dict[str, Any], season: int) -> list[dict[str, Any]]:
    seasons = {season, season - 1}
    projections = {
        (s.get("seasonId"), s.get("scoringPeriodId")): _round(s.get("appliedTotal"))
        for s in player.get("stats") or []
        if s.get("statSourceId") == PROJECTION_SOURCE_ID and (s.get("scoringPeriodId") or 0) > 0
    }
    rows = []
    for s in player.get("stats") or []:
        year, week = s.get("seasonId"), s.get("scoringPeriodId") or 0
        if s.get("statSourceId") != ACTUAL_SOURCE_ID or week <= 0 or year not in seasons:
            continue
        rows.append(
            {
                "season": year,
                "week": week,
                "points": _round(s.get("appliedTotal")),
                "projected": projections.get((year, week)),
                "stats": shape_stat_line(s.get("stats")),
            }
        )
    rows.sort(key=lambda r: (r["season"], r["week"]), reverse=True)
    return rows


def headshot_url(player_id: int | None, position: str | None, pro_team: str | None) -> str | None:
    """ESPN CDN image for a player (headshot) or a D/ST (team logo); None if unknown."""
    if position == "D/ST":
        if pro_team and pro_team != "FA" and not pro_team.startswith("UNKNOWN_"):
            return TEAM_LOGO_URL.format(team=pro_team.lower())
        return None
    if not isinstance(player_id, int) or isinstance(player_id, bool):
        return None  # only ever build a CDN URL from a numeric id
    return HEADSHOT_URL.format(player_id=player_id)


def shape_player_card(entry: dict[str, Any], league: dict[str, Any]) -> dict[str, Any]:
    """Shape one kona_playercard players[] entry into a full player profile."""
    season = league.get("seasonId", -1)
    player = entry.get("player") or {}
    ownership = player.get("ownership") or {}
    rank = ((entry.get("ratings") or {}).get("0") or {}).get("positionalRanking") or None
    team = _find_team(league, entry.get("onTeamId")) if entry.get("onTeamId") else None
    last_points = _stat(player, period=SEASON_PERIOD, source=ACTUAL_SOURCE_ID, season=season - 1)
    player_id = entry.get("id", player.get("id"))
    position = ids.name(ids.POSITIONS, player.get("defaultPositionId", -1))
    pro_team = ids.name(ids.PRO_TEAMS, player.get("proTeamId", -1))
    return {
        "player_id": player_id,
        "headshot_url": headshot_url(player_id, position, pro_team),
        "name": player.get("fullName"),
        "position": position,
        "pro_team": pro_team,
        "injury_status": player.get("injuryStatus"),
        "injured": player.get("injured"),
        "eligible_slots": [
            ids.name(ids.LINEUP_SLOTS, slot)
            for slot in player.get("eligibleSlots") or []
            if slot not in _NON_STARTING_SLOTS
        ],
        "league_status": entry.get("status"),
        "owned_by": {"team_id": team.get("id"), "name": team.get("name")} if team else None,
        "ownership": {
            "percent_owned": _round(ownership.get("percentOwned"), ndigits=1),
            "percent_started": _round(ownership.get("percentStarted"), ndigits=1),
            "percent_change": _round(ownership.get("percentChange"), ndigits=1),
            "adp": _adp(ownership),
        },
        "season": {
            "year": season,
            "rest_of_season_projected": _stat(player, period=SEASON_PERIOD, source=PROJECTION_SOURCE_ID, season=season),
            "points": _stat(player, period=SEASON_PERIOD, source=ACTUAL_SOURCE_ID, season=season),
            "positional_rank": rank,
        },
        "last_season": {"year": season - 1, "points": last_points} if last_points is not None else None,
        "outlook": player.get("seasonOutlook") or None,
        "game_log": _game_log(player, season),
    }


GAMES_PLAYED_STAT = "210"  # raw stat present only on weeks the player actually played


def _weekly_actual_entries(player: dict[str, Any], season: int) -> list[dict[str, Any]]:
    entries = [
        s
        for s in player.get("stats") or []
        if s.get("seasonId") == season
        and s.get("statSourceId") == ACTUAL_SOURCE_ID
        and (s.get("scoringPeriodId") or 0) > 0
    ]
    return sorted(entries, key=lambda s: -(s.get("scoringPeriodId") or 0))


def _weekly_actuals(player: dict[str, Any], season: int) -> list[tuple[int, float]]:
    """(week, points) for this season's weekly actual entries, newest first."""
    return [
        (int(s.get("scoringPeriodId") or 0), float(s.get("appliedTotal") or 0.0))
        for s in _weekly_actual_entries(player, season)
    ]


def _games_played(player: dict[str, Any], season: int) -> int:
    """Weeks with a games-played stat line; ESPN also emits 0-point entries for weeks not played."""
    return sum(
        1 for s in _weekly_actual_entries(player, season) if (s.get("stats") or {}).get(GAMES_PLAYED_STAT)
    )


def _season_total_games(player: dict[str, Any], season: int) -> int | None:
    """Games played according to the season-total stat line, or None if ESPN didn't include it."""
    for s in player.get("stats") or []:
        if (
            s.get("seasonId") == season
            and s.get("statSourceId") == ACTUAL_SOURCE_ID
            and s.get("scoringPeriodId") == SEASON_PERIOD
        ):
            value = (s.get("stats") or {}).get(GAMES_PLAYED_STAT)
            return int(value) if value else None
    return None


def season_line(player: dict[str, Any], season: int, *, full_log: bool) -> tuple[float | None, int | None, float | None]:
    """(points, games, average) for one season.

    The games count comes from ESPN's season-total line when it has one. Otherwise it is
    counted from the weekly game log, but only when ``full_log`` says the log covers the whole
    season: ESPN returns just the last few weeks of a past season, so counting those would pair
    a full-season total with a few games and inflate the average.
    """
    points = _stat(player, period=SEASON_PERIOD, source=ACTUAL_SOURCE_ID, season=season)
    games = _season_total_games(player, season)
    if games is None and full_log:
        games = _games_played(player, season)
    avg = _round(points / games) if points is not None and games else None
    return points, games, avg


def shape_comparison(
    entries: list[dict[str, Any]], league: dict[str, Any], week: int, schedules: dict[str, Any]
) -> list[dict[str, Any]]:
    """Compact side-by-side rows for compare_players; entries with an ``error`` key pass through."""

    season = league.get("seasonId", -1)
    rows: list[dict[str, Any]] = []
    for entry in entries:
        if "error" in entry:
            rows.append({"player_id": entry.get("player_id", entry.get("id")), "error": entry["error"]})
            continue
        player = entry.get("player") or {}
        ownership = player.get("ownership") or {}
        player_id = entry.get("id", player.get("id"))
        position = ids.name(ids.POSITIONS, player.get("defaultPositionId", -1))
        pro_team = ids.name(ids.PRO_TEAMS, player.get("proTeamId", -1))
        team = _find_team(league, entry.get("onTeamId")) if entry.get("onTeamId") else None
        rank = ((entry.get("ratings") or {}).get("0") or {}).get("positionalRanking") or None
        context = game_context(schedules, player.get("proTeamId"), week)
        points, games, avg = season_line(player, season, full_log=True)
        last_points, last_games, last_avg = season_line(player, season - 1, full_log=False)
        rows.append(
            {
                "player_id": player_id,
                "name": player.get("fullName"),
                "position": position,
                "pro_team": pro_team,
                "injury_status": player.get("injuryStatus"),
                "league_status": entry.get("status"),
                "owned_by": team.get("name") if team else None,
                "headshot_url": headshot_url(player_id, position, pro_team),
                "week": {
                    "projected": _stat(player, period=week, source=PROJECTION_SOURCE_ID, season=season),
                    "opponent": context["opponent"],
                    "kickoff": context["kickoff"],
                },
                "season": {
                    "rest_of_season_projected": _stat(player, period=SEASON_PERIOD, source=PROJECTION_SOURCE_ID, season=season),
                    "points": points,
                    "positional_rank": rank,
                    "games": games,
                    "avg": avg,
                },
                "last_3": [_round(p) for _, p in _weekly_actuals(player, season)[:3]],
                "last_season": (
                    {"points": last_points, "games": last_games, "avg": last_avg}
                    if last_points is not None
                    else None
                ),
                "percent_owned": _round(ownership.get("percentOwned"), ndigits=1),
                "percent_change": _round(ownership.get("percentChange"), ndigits=1),
            }
        )
    return rows
