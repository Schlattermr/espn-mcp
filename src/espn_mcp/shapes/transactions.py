"""ESPN fantasy response shaping: transactions."""

from __future__ import annotations

from espn_mcp import ids
from espn_mcp.schedules import iso_utc
from typing import Any
from espn_mcp.shapes.common import _find_team

TRANSACTION_TYPE_LABELS = {
    "WAIVER": "Waiver claim",
    "FREEAGENT": "Free agent move",
    "DRAFT": "Draft pick",
}

# ESPN's own `status` on a trade transaction is "EXECUTED" for every TRADE_* type
# except the one that actually completed it (TRADE_ACCEPT, where "EXECUTED" is
# already the right word) -- so the real outcome has to come from the type suffix.
TRADE_STATUS_BY_TYPE = {
    "TRADE_DECLINE": "DECLINED",
    "TRADE_VETO": "VETOED",
    "TRADE_PROPOSAL": "PROPOSED",
}
# Used only when ESPN sends no status of its own for these types.
TRADE_FALLBACK_STATUS = {"TRADE_ACCEPT": "ACCEPTED", "TRADE_UPHOLD": "EXECUTED"}


def _normalize_transaction_type_status(
    espn_type: str | None, raw_status: str | None, items: list[dict[str, Any]]
) -> tuple[str | None, str | None]:
    if espn_type and espn_type.startswith("TRADE_"):
        return "TRADE", TRADE_STATUS_BY_TYPE.get(espn_type, raw_status or TRADE_FALLBACK_STATUS.get(espn_type))
    if espn_type == "ROSTER":
        only_lineup = bool(items) and all(i.get("type") == "LINEUP" for i in items)
        return ("LINEUP" if only_lineup else "FREEAGENT"), raw_status
    return espn_type, raw_status


def _transaction_team_name(league: dict[str, Any], team_id: Any) -> str | None:
    if not team_id:
        return None
    team = _find_team(league, team_id)
    return team.get("name") if team else None


def _transaction_slot_name(slot_id: Any) -> str | None:
    if slot_id is None or slot_id == -1:
        return None
    return ids.name(ids.LINEUP_SLOTS, slot_id)


def _shape_transaction_item(
    item: dict[str, Any], league: dict[str, Any], index_by_id: dict[Any, dict[str, Any]]
) -> dict[str, Any]:
    player_id = item.get("playerId")
    player = index_by_id.get(player_id) if player_id is not None else None
    if player is not None:
        name = player.get("fullName")
        position = ids.name(ids.POSITIONS, player.get("defaultPositionId", -1))
        pro_team = ids.name(ids.PRO_TEAMS, player.get("proTeamId", -1))
    else:
        name, position, pro_team = None, "UNKNOWN_-1", "UNKNOWN_-1"
    return {
        "action": item.get("type"),
        "player_id": player_id,
        "name": name,
        "position": position,
        "pro_team": pro_team,
        "from_team": _transaction_team_name(league, item.get("fromTeamId")),
        "to_team": _transaction_team_name(league, item.get("toTeamId")),
        "from_slot": _transaction_slot_name(item.get("fromLineupSlotId")),
        "to_slot": _transaction_slot_name(item.get("toLineupSlotId")),
    }


def _item_display_name(item: dict[str, Any]) -> str:
    """Item's player name, falling back to ``player <id>`` when unresolved (unknown id)."""
    return item["name"] or f"player {item['player_id']}"


def _trade_summary(status: str | None, items: list[dict[str, Any]]) -> str:
    sides: dict[str, list[str]] = {}
    order: list[str] = []
    for item in items:
        if item["action"] != "TRADE":
            continue  # players dropped to make roster room are not part of what a team sends
        sender = item["from_team"] or "Unknown"
        if sender not in sides:
            sides[sender] = []
            order.append(sender)
        sides[sender].append(_item_display_name(item))
    parts = [f"{team} sends {', '.join(sides[team])}" for team in order]
    drops = [f"{i['from_team'] or 'Unknown'} drops {_item_display_name(i)}" for i in items if i["action"] == "DROP"]
    body = "; ".join(parts + drops)
    status_word = (status or "").lower()
    return f"Trade {status_word}: {body}" if body else f"Trade {status_word}"


def _lineup_summary(items: list[dict[str, Any]]) -> str:
    moves = ", ".join(f"{_item_display_name(i)} to {i['to_slot']}" for i in items)
    return f"Lineup change: {moves}" if moves else "Lineup change"


def _transaction_summary(
    norm_type: str | None, status: str | None, bid: int, items: list[dict[str, Any]]
) -> str:
    if norm_type == "LINEUP":
        return _lineup_summary(items)
    if norm_type == "TRADE":
        return _trade_summary(status, items)
    label = TRANSACTION_TYPE_LABELS.get(norm_type, norm_type.title() if norm_type else "Transaction")
    status_word = (status or "").lower()
    bid_part = f" (${bid})" if bid else ""
    moves = [f"add {_item_display_name(i)}" for i in items if i["action"] == "ADD"]
    moves += [f"drop {_item_display_name(i)}" for i in items if i["action"] == "DROP"]
    moves += [f"draft {_item_display_name(i)}" for i in items if i["action"] == "DRAFT"]
    body = f": {', '.join(moves)}" if moves else ""
    return f"{label} {status_word}{bid_part}{body}".strip()


def _shape_transaction(
    t: dict[str, Any], league: dict[str, Any], index_by_id: dict[Any, dict[str, Any]]
) -> dict[str, Any]:
    espn_type = t.get("type")
    raw_items = t.get("items") or []
    norm_type, status = _normalize_transaction_type_status(espn_type, t.get("status"), raw_items)
    if t.get("_outcome"):
        status = t["_outcome"]
    items = [_shape_transaction_item(i, league, index_by_id) for i in raw_items]
    bid = t.get("bidAmount") or 0
    out = {
        "id": t.get("id"),
        "type": norm_type,
        "espn_type": espn_type,
        "status": status,
        "week": t.get("scoringPeriodId"),
        "team": {"team_id": t.get("teamId"), "name": _transaction_team_name(league, t.get("teamId"))},
        "proposed": iso_utc(t.get("proposedDate")),
        "processed": iso_utc(t.get("processDate")),
        "bid": bid,
        "items": items,
        "summary": _transaction_summary(norm_type, status, bid, items),
    }
    if t.get("_steps"):
        out["trade_steps"] = t["_steps"]
    return out


def _transaction_matches_team(t: dict[str, Any], team_id: int) -> bool:
    if t.get("teamId") == team_id:
        return True
    return any(i.get("fromTeamId") == team_id or i.get("toTeamId") == team_id for i in t.get("items") or [])


def _is_lineup_only(t: dict[str, Any]) -> bool:
    items = t.get("items") or []
    return bool(items) and all(i.get("type") == "LINEUP" for i in items)


def _trade_chains(transactions: list[dict[str, Any]]) -> dict[Any, list[dict[str, Any]]]:
    """Group trade rows into one list per trade, keyed by the root (proposal) id.

    ESPN records one trade as several rows: TRADE_PROPOSAL (with the players), then
    TRADE_ACCEPT / TRADE_UPHOLD / TRADE_DECLINE / TRADE_VETO rows that point back at it
    through ``relatedTransactionId`` and usually carry no players.
    """
    trades = [t for t in transactions if str(t.get("type") or "").startswith("TRADE_")]
    parent = {t.get("id"): t.get("relatedTransactionId") for t in trades}

    def root(tid: Any) -> Any:
        seen = set()
        while parent.get(tid) is not None and tid not in seen:
            seen.add(tid)
            tid = parent[tid]  # may be a row outside this fetch; it still names the trade
        return tid

    chains: dict[Any, list[dict[str, Any]]] = {}
    for t in trades:
        chains.setdefault(root(t.get("id")), []).append(t)
    return chains


def _past(ms: Any, now_ms: float) -> bool:
    return isinstance(ms, (int, float)) and 0 < ms <= now_ms


def _trade_outcome(rows: list[dict[str, Any]], deadline_ms: Any, now_ms: float) -> str | None:
    by_type = {r.get("type"): r for r in rows}
    if "TRADE_VETO" in by_type:
        return "VETOED"
    if "TRADE_DECLINE" in by_type:
        return "DECLINED"
    if "TRADE_UPHOLD" in by_type:
        return "EXECUTED"
    accept = by_type.get("TRADE_ACCEPT")
    if accept is not None:
        # Accepted trades run once any review period ends; ESPN marks that with EXECUTED or a past process date.
        if accept.get("status") == "EXECUTED" or _past(accept.get("processDate"), now_ms):
            return "EXECUTED"
        return "ACCEPTED"
    proposal = by_type.get("TRADE_PROPOSAL") or rows[0]
    raw = proposal.get("status")
    if raw in ("CANCELED", "CANCELLED", "FAILED", "VETOED", "DECLINED"):
        return "CANCELED" if raw == "CANCELLED" else raw
    if _past(proposal.get("expirationDate"), now_ms) or _past(deadline_ms, now_ms):
        return "EXPIRED"  # never answered, and it can no longer go through
    return "PROPOSED"


def merge_trades(transactions: list[dict[str, Any]], *, deadline_ms: Any = None, now_ms: float | None = None) -> list[dict[str, Any]]:
    """Replace each trade's several ESPN rows with one row carrying its players and final outcome."""
    import time

    now = time.time() * 1000 if now_ms is None else now_ms
    chains = _trade_chains(transactions)
    out = [t for t in transactions if not str(t.get("type") or "").startswith("TRADE_")]
    for rows in chains.values():
        rows = sorted(rows, key=lambda r: r.get("proposedDate") or 0)
        with_items = next((r for r in rows if r.get("items")), None)
        first, last = rows[0], rows[-1]
        merged = {
            **first,
            "items": (with_items or first).get("items") or [],
            "_outcome": _trade_outcome(rows, deadline_ms, now),
            "processDate": last.get("processDate") or first.get("processDate"),
            "_steps": [r.get("type") for r in rows],
        }
        out.append(merged)
    return out


def _claimed_players(t: dict[str, Any]) -> frozenset[Any]:
    return frozenset(i.get("playerId") for i in t.get("items") or [] if i.get("type") == "ADD")


def drop_resolved_pending(transactions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Hide a PENDING waiver claim once ESPN lists the same claim again with its result.

    ESPN keeps the original PENDING row after the claim runs and adds a second row with the
    outcome (EXECUTED or FAILED_*), so without this every processed claim shows up twice.
    """
    # Latest time each (team, players) claim was resolved; an older result must not hide a
    # newer pending claim for the same player (claimed, dropped, then claimed again).
    resolved: dict[tuple[Any, frozenset[Any]], float] = {}
    for t in transactions:
        if t.get("type") == "WAIVER" and t.get("status") != "PENDING" and _claimed_players(t):
            key = (t.get("teamId"), _claimed_players(t))
            when = t.get("processDate") or t.get("proposedDate") or 0
            resolved[key] = max(resolved.get(key, 0), when)

    def superseded(t: dict[str, Any]) -> bool:
        if t.get("type") != "WAIVER" or t.get("status") != "PENDING":
            return False
        when = resolved.get((t.get("teamId"), _claimed_players(t)))
        return when is not None and when >= (t.get("proposedDate") or 0)

    return [t for t in transactions if not superseded(t)]


def matching_transactions(
    transactions: list[dict[str, Any]],
    *,
    team_id: int | None,
    include_lineup_moves: bool,
    deadline_ms: Any = None,
    now_ms: float | None = None,
) -> list[dict[str, Any]]:
    """The transactions the log would show for these filters, newest first."""
    transactions = drop_resolved_pending(merge_trades(transactions, deadline_ms=deadline_ms, now_ms=now_ms))
    if team_id is not None:
        transactions = [t for t in transactions if _transaction_matches_team(t, team_id)]
    if not include_lineup_moves:
        transactions = [t for t in transactions if not _is_lineup_only(t)]
    return sorted(transactions, key=lambda t: t.get("proposedDate") or 0, reverse=True)


def shape_transactions(
    league: dict[str, Any],
    index_by_id: dict[Any, dict[str, Any]],
    *,
    team_id: int | None = None,
    limit: int = 25,
    include_lineup_moves: bool = False,
    now_ms: float | None = None,
) -> dict[str, Any]:
    """Shape ``mTransactions2`` (+ ``mTeam``, ``mSettings``) into the transaction log, newest first."""
    deadline_ms = (((league.get("settings") or {}).get("tradeSettings")) or {}).get("deadlineDate")
    transactions = matching_transactions(
        league.get("transactions") or [],
        team_id=team_id,
        include_lineup_moves=include_lineup_moves,
        deadline_ms=deadline_ms,
        now_ms=now_ms,
    )[:limit]
    return {
        "week": league.get("scoringPeriodId"),
        "transactions": [_shape_transaction(t, league, index_by_id) for t in transactions],
    }
