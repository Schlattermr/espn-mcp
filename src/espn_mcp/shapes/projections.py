"""ESPN fantasy response shaping: projections."""

from __future__ import annotations

from espn_mcp import ids
from espn_mcp.lineup import NON_STARTING_SLOTS
from espn_mcp.lineup import optimal_lineup
from espn_mcp.schedules import game_context
from typing import Any
from espn_mcp.shapes.common import ACTUAL_SOURCE_ID, PROJECTION_SOURCE_ID, _stat
from espn_mcp.shapes.team import _shape_player

# Slots that take more than one position (flex, superflex/OP).
FLEX_SLOTS = {3, 5, 7, 23, 25}


def _projection_for(player: dict[str, Any], week: int, season: int) -> float | None:
    return _stat(player, period=week, source=PROJECTION_SOURCE_ID, season=season)


def _lineup_row(slot_id: int, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "slot": ids.name(ids.LINEUP_SLOTS, slot_id),
        "player_id": row["player_id"],
        "name": row["name"],
        "projected": row["projected"],
        "game_state": row.get("game_state"),
    }


def _expected(projected: float | None, points: float | None, state: str | None) -> float | None:
    """What a player is worth this week: his actual points once his game is final, else the projection."""
    if state == "final":
        return points if points is not None else 0.0
    return projected


def shape_projections(
    week: int,
    roster_entries: list[dict[str, Any]],
    projections_players: list[dict[str, Any]],
    schedules: dict[str, Any],
    slot_counts: dict[int, int],
    *,
    season: int,
    current_week: int | None = None,
    now_ms: float | None = None,
    keep_out_of_flex: set[str] | None = None,
) -> dict[str, Any]:
    """Weekly projections for a roster plus a suggested optimal lineup and the changes to reach it."""
    by_id = {p.get("id"): p.get("player") or {} for p in projections_players or []}

    rows: list[dict[str, Any]] = []
    for entry in roster_entries or []:
        base = _shape_player(entry)
        player = by_id.get(base["player_id"]) or (entry.get("playerPoolEntry") or {}).get("player") or {}
        pro_team_id = player.get("proTeamId")
        context = game_context(schedules, pro_team_id, week, now_ms)
        state = context.get("game_state")
        espn_projection = _projection_for(player, week, season)
        points = _stat(player, period=week, source=ACTUAL_SOURCE_ID, season=season) if state != "not_started" else None
        rows.append(
            {
                **{k: base[k] for k in ("player_id", "name", "position", "pro_team", "injury_status", "slot")},
                "opponent": context["opponent"],
                "kickoff": context["kickoff"],
                "game_state": state,
                "points": points,
                "espn_projection": espn_projection,
                "projected": _expected(espn_projection, points, state),
                "_slot_id": entry.get("lineupSlotId", 99),
                "_eligible": [
                    slot for slot in player.get("eligibleSlots") or []
                    if not (slot in FLEX_SLOTS and base["position"] in (keep_out_of_flex or set()))
                ],
                # Once a player's game kicks off ESPN locks him in (or out of) the lineup.
                "_locked": state in ("in_progress", "final"),
            }
        )

    starters = [r for r in rows if r["_slot_id"] not in NON_STARTING_SLOTS]
    others = [r for r in rows if r["_slot_id"] in NON_STARTING_SLOTS]
    starters.sort(key=lambda r: r["_slot_id"])
    others.sort(key=lambda r: -(r["projected"] or 0))
    ordered = starters + others

    # Players whose game has started can't be moved: locked starters keep their slots, and locked
    # bench players can't come in. Only the remaining slots and players are optimized.
    locked_starters = [r for r in starters if r["_locked"]]
    open_counts = dict(slot_counts or {})
    for r in locked_starters:
        if open_counts.get(r["_slot_id"]):
            open_counts[r["_slot_id"]] -= 1
    lineup_input = [
        {"player_id": r["player_id"], "name": r["name"], "projected": r["projected"],
         "eligible_slots": r["_eligible"], "slot_id": r["_slot_id"], "game_state": r["game_state"],
         "injury_status": r["injury_status"], "no_game": r["opponent"] in ("BYE", "NO TEAM")}
        for r in ordered
        if not r["_locked"]
    ]
    assigned = optimal_lineup(lineup_input, open_counts)
    for r in locked_starters:
        assigned.setdefault(r["_slot_id"], []).append(
            {"player_id": r["player_id"], "name": r["name"], "projected": r["projected"], "game_state": r["game_state"]}
        )
    suggested = [_lineup_row(slot, row) for slot in sorted(assigned) for row in assigned[slot]]

    current_ids = {r["player_id"] for r in starters}
    suggested_ids = {r["player_id"] for r in suggested}
    current_total = round(sum(r["projected"] or 0 for r in starters), 2)
    suggested_total = round(sum(r["projected"] or 0 for r in suggested), 2)
    sit = [
        {"slot": r["slot"], "player_id": r["player_id"], "name": r["name"], "projected": r["projected"],
         "game_state": r["game_state"]}
        for r in starters if r["player_id"] not in suggested_ids
    ]
    start = [r for r in suggested if r["player_id"] not in current_ids]

    public_rows = [{k: v for k, v in r.items() if not k.startswith("_")} for r in ordered]
    return {
        "week": week,
        "current_week": current_week,
        "players": public_rows,
        "current_total": current_total,
        "suggested_lineup": suggested,
        "suggested_total": suggested_total,
        "changes": {"start": start, "sit": sit, "gain": round(suggested_total - current_total, 2)},
    }
