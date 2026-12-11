"""ESPN fantasy response shaping: team."""

from __future__ import annotations

from espn_mcp import ids
from espn_mcp.config import Settings
from espn_mcp.espn import EspnError
from typing import Any
from espn_mcp.shapes.common import BENCH_SLOT, IR_SLOT, PROJECTION_SOURCE_ID, _owner_name, _round, _stat, team_by_id

def shape_whoami(league: dict[str, Any], team_id: int, settings: Settings) -> dict[str, Any]:
    team = team_by_id(league, team_id)
    return {
        "league_id": settings.league_id,
        "season": settings.season,
        "league_name": league.get("settings", {}).get("name"),
        "team_id": team_id,
        "team_name": team.get("name"),
    }


def _shape_player(entry: dict[str, Any]) -> dict[str, Any]:
    pool_entry = entry.get("playerPoolEntry") or {}
    player = pool_entry.get("player") or {}
    return {
        "player_id": entry.get("playerId", pool_entry.get("id")),
        "name": player.get("fullName"),
        "position": ids.name(ids.POSITIONS, player.get("defaultPositionId", -1)),
        "slot": ids.name(ids.LINEUP_SLOTS, entry.get("lineupSlotId", -1)),
        "pro_team": ids.name(ids.PRO_TEAMS, player.get("proTeamId", -1)),
        "injury_status": player.get("injuryStatus"),
    }


def _slot_sort_key(entry: dict[str, Any]) -> tuple[int, int]:
    slot = entry.get("lineupSlotId", 99)
    # Starters (anything not bench/IR) first, then bench, then IR.
    bucket = {BENCH_SLOT: 1, IR_SLOT: 2}.get(slot, 0)
    return (bucket, slot)


def shape_team(
    team: dict[str, Any],
    *,
    league: dict[str, Any] | None = None,
    scoring_period: int | None = None,
    season: int | None = None,
) -> dict[str, Any]:
    """Shape one team. With ``league`` given, adds ``owner`` and per-row ``projected``."""
    overall = team.get("record", {}).get("overall", {})
    entries = sorted(team.get("roster", {}).get("entries", []), key=_slot_sort_key)
    roster = [_shape_player(e) for e in entries]
    if league is not None:
        for row, entry in zip(roster, entries):
            player = (entry.get("playerPoolEntry") or {}).get("player") or {}
            row["projected"] = (
                _stat(player, period=scoring_period, source=PROJECTION_SOURCE_ID, season=season)
                if scoring_period is not None and season is not None
                else None
            )
    shaped = {
        "team_id": team["id"],
        "name": team.get("name"),
        "abbrev": team.get("abbrev"),
        "record": {
            "wins": overall.get("wins", 0),
            "losses": overall.get("losses", 0),
            "ties": overall.get("ties", 0),
        },
        "points_for": _round(overall.get("pointsFor", 0.0)),
        "points_against": _round(overall.get("pointsAgainst", 0.0)),
        "roster": roster,
    }
    if league is not None:
        shaped["owner"] = _owner_name(league, team)
    return shaped


def _describe_team(team: dict[str, Any]) -> str:
    return f"{team.get('name')} ({team.get('abbrev')}, id {team.get('id')})"


def find_team_by_name(league: dict[str, Any], query: str) -> dict[str, Any]:
    """Resolve a team by abbreviation (exact), name (exact), then name-contains; else raise."""
    teams = league.get("teams") or []
    q = query.strip().casefold()
    for matcher in (
        lambda t: (t.get("abbrev") or "").casefold() == q,
        lambda t: (t.get("name") or "").casefold() == q,
        lambda t: q in (t.get("name") or "").casefold(),
    ):
        hits = [t for t in teams if matcher(t)]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            listed = "; ".join(_describe_team(t) for t in hits)
            raise EspnError(f"{query!r} matches {len(hits)} teams: {listed}. Pass the team id.")
    listed = "; ".join(_describe_team(t) for t in teams)
    raise EspnError(f"No team matches {query!r}. Teams: {listed}.")


def find_matchup(league: dict[str, Any], team_id: int, period: int) -> dict[str, Any]:
    """Return the schedule entry for ``period`` in which ``team_id`` plays."""
    for game in league.get("schedule", []):
        if game.get("matchupPeriodId") != period:
            continue
        sides = (game.get("home", {}).get("teamId"), game.get("away", {}).get("teamId"))
        if team_id in sides:
            return game
    periods = [g.get("matchupPeriodId") for g in league.get("schedule", []) if g.get("matchupPeriodId")]
    if periods and period > max(periods):
        raise EspnError(
            f"ESPN has no matchups for week {period} yet; the latest it lists is week {max(periods)}. "
            "Playoff matchups appear once the previous round is final, and a team that missed the playoffs "
            "gets none (check fantasy_get_standings for the playoff picture)."
        )
    if period in periods:
        raise EspnError(
            f"Your team has no matchup in week {period}. Other teams play that week, so your team is either "
            "out of the playoffs or has a playoff bye."
        )
    raise EspnError(f"No matchup for your team in week {period}.")
