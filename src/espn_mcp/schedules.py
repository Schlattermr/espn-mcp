"""Opponent / bye / kickoff lookup from ESPN's pro team schedules."""

from __future__ import annotations

import datetime as dt
from typing import Any


def iso_utc(epoch_ms: Any) -> str | None:
    """UTC ISO-8601 timestamp (whole seconds) for an ESPN epoch-ms value, or None."""
    if not epoch_ms:
        return None
    return (
        dt.datetime.fromtimestamp(int(epoch_ms) / 1000, dt.timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def _teams(schedules: dict[str, Any]) -> dict[int, dict[str, Any]]:
    teams = (schedules.get("settings") or {}).get("proTeams") or []
    return {t["id"]: t for t in teams if isinstance(t, dict) and "id" in t}


# An NFL game is over well within this long after kickoff (ESPN's statsOfficial flag can lag a day).
GAME_LENGTH_MS = 4.5 * 3600 * 1000


def _now_ms() -> float:
    import time

    return time.time() * 1000


def game_state(game: dict[str, Any], now_ms: float | None = None) -> str:
    """"not_started", "in_progress" or "final" for a pro-schedule game."""
    now = _now_ms() if now_ms is None else now_ms
    kickoff = game.get("date")
    if game.get("statsOfficial") or (isinstance(kickoff, (int, float)) and now >= kickoff + GAME_LENGTH_MS):
        return "final"
    if isinstance(kickoff, (int, float)) and now >= kickoff:
        return "in_progress"
    return "not_started"


def game_context(
    schedules: dict[str, Any], pro_team_id: int | None, week: int, now_ms: float | None = None
) -> dict[str, Any]:
    """``{"opponent": "@KC" | "vs BUF" | "BYE" | "NO TEAM" | None, "kickoff": ISO-8601 UTC | None,
    "game_state": "not_started" | "in_progress" | "final" | None}`` (None when there is no game).

    "NO TEAM" is a player no NFL team employs (ESPN pro team id 0), e.g. an unsigned veteran:
    he has no game, but it isn't a bye either.
    """
    if pro_team_id == 0:
        return {"opponent": "NO TEAM", "kickoff": None, "game_state": None}
    teams = _teams(schedules)
    team = teams.get(pro_team_id) if pro_team_id is not None else None
    if team is None:
        return {"opponent": None, "kickoff": None, "game_state": None}
    games = (team.get("proGamesByScoringPeriod") or {}).get(str(week)) or []
    if team.get("byeWeek") == week or not games:
        return {"opponent": "BYE", "kickoff": None, "game_state": None}
    game = games[0]
    home = game.get("homeProTeamId") == pro_team_id
    other_id = game.get("awayProTeamId") if home else game.get("homeProTeamId")
    other = (teams.get(other_id) or {}).get("abbrev") or "?"
    prefix = "vs " if home else "@"
    return {
        "opponent": f"{prefix}{other.upper()}",
        "kickoff": iso_utc(game.get("date")),
        "game_state": game_state(game, now_ms),
    }


def bye_week(schedules: dict[str, Any], pro_team_id: int | None) -> int | None:
    """An NFL team's bye week, or None (unknown team, or no NFL team)."""
    team = _teams(schedules).get(pro_team_id) if pro_team_id else None
    week = (team or {}).get("byeWeek")
    return week if isinstance(week, int) and week > 0 else None
