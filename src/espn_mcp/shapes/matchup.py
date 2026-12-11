"""ESPN fantasy response shaping: matchup."""

from __future__ import annotations

from espn_mcp.lineup import NON_STARTING_SLOTS
from typing import Any

from espn_mcp.espn import EspnError
from espn_mcp.shapes.common import _find_team, _projected_points, _round
from espn_mcp.shapes.team import _shape_player, _slot_sort_key

def _shape_matchup_player(entry: dict[str, Any], scoring_period: int, season: int) -> dict[str, Any]:
    pool_entry = entry.get("playerPoolEntry", {})
    row = _shape_player(entry)
    points = pool_entry.get("appliedStatTotal")
    row["points"] = _round(points) if points is not None else 0.0
    row["projected"] = _projected_points(pool_entry.get("player", {}), scoring_period, season)
    return row


def _side_score(side: dict[str, Any]) -> float:
    live = side.get("totalPointsLive")
    value = live if live is not None else side.get("totalPoints")
    return _round(value) if value is not None else 0.0


def _shape_side(side: dict[str, Any], league: dict[str, Any]) -> dict[str, Any]:
    team_id = side.get("teamId")
    team = _find_team(league, team_id) or {}
    projected = side.get("totalProjectedPointsLive")
    if projected is None:
        projected = side.get("totalProjectedPoints")
    entries = sorted(
        side.get("rosterForCurrentScoringPeriod", {}).get("entries", []), key=_slot_sort_key
    )
    scoring_period = league.get("scoringPeriodId", -1)
    season = league.get("seasonId", -1)  # -1: no stat can match; never guess a year
    roster = [_shape_matchup_player(e, scoring_period, season) for e in entries]
    projected_source = "espn" if projected is not None else None
    if projected is None:
        # Future weeks: ESPN has no team projection yet, but per-player ones exist.
        starter_projections = [
            r["projected"]
            for r, e in zip(roster, entries)
            if e.get("lineupSlotId") not in NON_STARTING_SLOTS and r["projected"] is not None
        ]
        if starter_projections:
            projected, projected_source = sum(starter_projections), "sum_of_starters"
    return {
        "team_id": team_id,
        "name": team.get("name"),
        "abbrev": team.get("abbrev"),
        "score": _side_score(side),
        "projected": _round(projected),
        "projected_source": projected_source,
        "win_probability": side.get("winProbability"),
        "roster": roster,
    }


def scoring_period_for_matchup(league: dict[str, Any], matchup_period: int) -> int:
    """The NFL week (scoring period) to show for fantasy ``matchup_period``.

    Matchup periods and NFL weeks differ once a league has a multi-week matchup (commonly
    two-week playoff rounds), so ESPN's ``scheduleSettings.matchupPeriods`` map is used:
    the league's current NFL week if it falls inside the matchup, else the matchup's last
    week (past matchup) or first week (future matchup). Without the map, the two are equal.
    """
    periods_map = ((league.get("settings") or {}).get("scheduleSettings") or {}).get("matchupPeriods") or {}
    keys = [int(k) for k in periods_map if str(k).isdigit()]
    if keys and matchup_period > max(keys):
        last_weeks = [int(w) for w in periods_map.get(str(max(keys))) or [] if str(w).isdigit()]
        last_week = max(last_weeks) if last_weeks else max(keys)
        raise EspnError(f"This league's season ends at week {last_week} (got week {matchup_period}).")
    weeks = sorted(int(w) for w in periods_map.get(str(matchup_period)) or [] if str(w).lstrip("-").isdigit())
    if not weeks:
        return matchup_period
    current = league.get("scoringPeriodId")
    if current in weeks:
        return current
    if isinstance(current, int) and weeks[-1] < current:
        return weeks[-1]
    return weeks[0]


def _matchup_status(game: dict[str, Any]) -> str:
    if game.get("winner") in ("HOME", "AWAY", "TIE"):
        return "FINAL"
    if _side_score(game.get("home", {})) > 0 or _side_score(game.get("away", {})) > 0:
        return "IN_PROGRESS"
    return "UPCOMING"


def shape_matchup(game: dict[str, Any], league: dict[str, Any], my_team_id: int) -> dict[str, Any]:
    """Shape one schedule game from the perspective of ``my_team_id``.

    Side-level ``score``/``projected`` are ESPN's matchup-period totals; roster
    rows come from ``rosterForCurrentScoringPeriod`` and cover one NFL week only
    (``scoring_period``; identical to the matchup for 1-week matchup periods).
    """
    home, away = game.get("home", {}), game.get("away", {})
    is_home = home.get("teamId") == my_team_id
    mine, theirs = (home, away) if is_home else (away, home)
    return {
        "week": game.get("matchupPeriodId"),
        "scoring_period": league.get("scoringPeriodId"),
        "status": _matchup_status(game),
        "is_home": is_home,
        "my_team": _shape_side(mine, league),
        "opponent": _shape_side(theirs, league),
    }
