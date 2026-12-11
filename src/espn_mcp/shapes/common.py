"""ESPN fantasy response shaping: common."""

from __future__ import annotations

from espn_mcp.espn import EspnError
from typing import Any

# player.stats[] items are keyed by scoringPeriodId (0 = season total, N = week N)
# and statSourceId (0 = actual, 1 = projected).
SEASON_PERIOD = 0
ACTUAL_SOURCE_ID = 0
PROJECTION_SOURCE_ID = 1

BENCH_SLOT = 20
IR_SLOT = 21

HEADSHOT_URL = (
    "https://a.espncdn.com/combiner/i?img=/i/headshots/nfl/players/full/{player_id}.png&w=350&h=254"
)
TEAM_LOGO_URL = "https://a.espncdn.com/i/teamlogos/nfl/500/{team}.png"


def _find_team(league: dict[str, Any], team_id: int | None) -> dict[str, Any] | None:
    for team in league.get("teams", []):
        if team.get("id") == team_id:
            return team
    return None


def team_by_id(league: dict[str, Any], team_id: int) -> dict[str, Any]:
    team = _find_team(league, team_id)
    if team is not None:
        return team
    known = sorted(t.get("id") for t in league.get("teams") or [] if isinstance(t.get("id"), int))
    listed = f" Its team ids are {', '.join(map(str, known))}." if known else ""
    raise EspnError(f"Team id {team_id} is not in this league.{listed} fantasy_get_standings lists every team.")


def _round(value: Any, ndigits: int = 2) -> float | None:
    if value is None:
        return None
    result = round(float(value), ndigits)
    return 0.0 if result == 0 else result  # normalize -0.0


def _stat(player: dict[str, Any], *, period: int, source: int, season: int) -> float | None:
    """appliedTotal of the stats[] item for ``period``/``source``/``season``, rounded.

    ESPN includes prior-season totals under the same period/source keys, so the
    ``seasonId`` must match exactly. For the season line (period 0) ESPN also sends other
    split types beside the real total (split 2 is always 0), so only split 0 counts there.
    Returns None if no such item exists.
    """
    for stat in player.get("stats") or []:
        if (
            stat.get("scoringPeriodId") == period
            and stat.get("statSourceId") == source
            and stat.get("seasonId") == season
            and (period != SEASON_PERIOD or stat.get("statSplitTypeId") in (None, 0))
        ):
            return _round(stat.get("appliedTotal"))
    return None


def _projected_points(player: dict[str, Any], scoring_period: int, season: int) -> float | None:
    return _stat(player, period=scoring_period, source=PROJECTION_SOURCE_ID, season=season)


def _num(value: Any) -> int | float:
    number = float(value)
    return int(number) if number.is_integer() else number


def _owner_name(league: dict[str, Any], team: dict[str, Any]) -> str | None:
    owners = team.get("owners") or []
    if not owners:
        return None
    swid = str(owners[0]).lower()
    member = next((m for m in league.get("members") or [] if str(m.get("id", "")).lower() == swid), None)
    if not member:
        return None
    first, last = (member.get("firstName") or "").strip(), (member.get("lastName") or "").strip()
    if first and last:
        return f"{first} {last}"
    return first or member.get("displayName") or None
