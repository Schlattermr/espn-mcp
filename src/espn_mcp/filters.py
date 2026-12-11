"""Builders for ESPN's X-Fantasy-Filter request header."""

from __future__ import annotations

from typing import Any

# Fantasy position name -> lineupSlotId used by ESPN's filterSlotIds.
POSITION_SLOTS: dict[str, int] = {
    "QB": 0,
    "RB": 2,
    "WR": 4,
    "TE": 6,
    "K": 17,
    "D_ST": 16,
}
SORTS = ("owned", "projected")
MAX_LIMIT = 50


class FilterError(ValueError):
    """A tool argument could not be turned into a valid ESPN filter."""


_POSITION_ALIASES = {"DST": "D_ST", "DEF": "D_ST", "D": "D_ST", "PK": "K"}


def normalize_position(position: str) -> str:
    """Canonical position key: upper-case, with ``D/ST`` (also DST/DEF) accepted as ``D_ST``."""
    key = position.strip().upper().replace("/", "_")
    return _POSITION_ALIASES.get(key, key)


# How many of the most-rostered available players to pull when ranking by projection. ESPN's
# server-side projection sort proved unreliable (unsorted, one position only), so projection
# ranking is done here over this pool instead.
PROJECTION_POOL = 200


def free_agent_filter(
    *, season: int, position: str | None, limit: int, sort: str
) -> dict[str, Any]:
    """Filter for available players, optionally by position, most-rostered first.

    For ``sort="projected"`` this asks for the PROJECTION_POOL most-rostered players instead of
    ``limit``; the caller sorts them by rest-of-season projection (see :func:`sort_by_projection`).
    """
    problems = []
    if not 1 <= limit <= MAX_LIMIT:
        problems.append(f"limit must be between 1 and {MAX_LIMIT} (got {limit}).")
    if sort not in SORTS:
        problems.append(f"sort must be one of {', '.join(SORTS)} (got {sort!r}).")
    slot = None
    if position is not None:
        slot = POSITION_SLOTS.get(normalize_position(position))
        if slot is None:
            problems.append(f"position must be one of {', '.join(POSITION_SLOTS)} (got {position!r}).")
    if problems:  # report every bad argument at once
        raise FilterError(" ".join(problems))

    players: dict[str, Any] = {
        "filterStatus": {"value": ["FREEAGENT", "WAIVERS"]},
        "limit": PROJECTION_POOL if sort == "projected" else limit,
    }

    if slot is not None:
        players["filterSlotIds"] = {"value": [slot]}

    players["sortPercOwned"] = {"sortPriority": 1, "sortAsc": False}
    return {"players": players}


def season_projection(entry: dict[str, Any], season: int) -> float:
    """A kona_player_info entry's rest-of-season projected points (0.0 when ESPN has none).

    Only the split-0 season line counts: ESPN also sends a split-2 line that is always 0.
    """
    for s in (entry.get("player") or {}).get("stats") or []:
        if (
            s.get("seasonId") == season
            and s.get("statSourceId") == 1
            and s.get("scoringPeriodId") == 0
            and s.get("statSplitTypeId") in (None, 0)
        ):
            return float(s.get("appliedTotal") or 0.0)
    return 0.0


def sort_by_projection(entries: list[dict[str, Any]], season: int) -> list[dict[str, Any]]:
    """Entries ordered by rest-of-season projection, highest first (stable for ties)."""
    return sorted(entries, key=lambda e: -season_projection(e, season))


WEEKS_IN_SEASON = 18
TOP_SCORING_PERIODS = 40


def player_card_filter(player_ids: int | list[int], *, season: int) -> dict[str, Any]:
    """Filter for player cards: season totals, last season, and weekly projections."""
    ids = [player_ids] if isinstance(player_ids, int) else list(player_ids)
    stat_ids = [f"00{season}", f"10{season}", f"00{season - 1}"]
    stat_ids += [f"11{season}{week}" for week in range(1, WEEKS_IN_SEASON + 1)]
    return {
        "players": {
            "filterIds": {"value": ids},
            # 40 recent scoring periods reach back over all of last season; 17 only covered its last few weeks.
            "filterStatsForTopScoringPeriodIds": {"value": TOP_SCORING_PERIODS, "additionalValue": stat_ids},
        }
    }


def player_ids_filter(player_ids: list[int]) -> dict[str, Any]:
    """Filter restricting a player view to specific ESPN player ids."""
    return {"players": {"filterIds": {"value": list(player_ids)}}}
