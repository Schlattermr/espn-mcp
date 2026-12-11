"""ESPN fantasy response shaping: league."""

from __future__ import annotations

from espn_mcp import ids
from espn_mcp.stats import scoring_name
from typing import Any
import datetime as dt
from espn_mcp.shapes.common import _num, _owner_name, _round

DST_POSITION_ID = 16


def _scoring_rules(items: list[dict[str, Any]]) -> dict[str, int | float]:
    rules: dict[str, int | float] = {}
    for item in items or []:
        points = item.get("points") or 0
        if not points:
            points = (item.get("pointsOverrides") or {}).get(str(DST_POSITION_ID)) or 0
        if points and item.get("statId") is not None:
            rules[scoring_name(int(item["statId"]))] = _num(points)
    return rules


def _per_point(points: int | float) -> int | float:
    return _num(round(1 / points)) if points else 0


def _scoring_summary(rules: dict[str, int | float], scoring_type: str | None = None) -> str:
    parts: list[str] = []
    if scoring_type and "POINTS" not in scoring_type:
        parts.append(f"{scoring_type} (not points-based; rules below may not apply)")
    ppr = rules.get("receptions", 0)
    parts.append(
        "Full PPR" if ppr == 1 else "Half PPR" if ppr == 0.5 else f"{ppr} PPR" if ppr else "Standard (no PPR)"
    )
    if rules.get("pass_yds"):
        parts.append(f"{_per_point(rules['pass_yds'])} pass yds/pt")
    rush_y, rec_y = rules.get("rush_yds"), rules.get("rec_yds")
    if rush_y and rush_y == rec_y:
        parts.append(f"{_per_point(rush_y)} rush/rec yds/pt")
    else:
        if rush_y:
            parts.append(f"{_per_point(rush_y)} rush yds/pt")
        if rec_y:
            parts.append(f"{_per_point(rec_y)} rec yds/pt")
    if rules.get("pass_td"):
        parts.append(f"{rules['pass_td']}-pt pass TD")
    rush_td, rec_td = rules.get("rush_td"), rules.get("rec_td")
    if rush_td and rush_td == rec_td:
        parts.append(f"{rush_td}-pt rush/rec TD")
    else:
        if rush_td:
            parts.append(f"{rush_td}-pt rush TD")
        if rec_td:
            parts.append(f"{rec_td}-pt rec TD")
    if rules.get("pass_int"):
        parts.append(f"{rules['pass_int']} INT")
    if rules.get("fumbles_lost"):
        parts.append(f"{rules['fumbles_lost']} fumble lost")
    return " · ".join(parts)


def _epoch_ms_date(value: Any) -> str | None:
    if not value:
        return None
    return dt.datetime.fromtimestamp(int(value) / 1000, dt.timezone.utc).date().isoformat()


def _unlimited_to_none(value: Any) -> Any:
    return None if value is None or value == -1 else value


def shape_league_settings(league: dict[str, Any]) -> dict[str, Any]:
    """Shape an ``mSettings`` payload into scoring, roster, schedule, waiver, and trade rules."""
    settings = league.get("settings") or {}
    roster = settings.get("rosterSettings") or {}
    scoring = settings.get("scoringSettings") or {}
    schedule = settings.get("scheduleSettings") or {}
    waivers = settings.get("acquisitionSettings") or {}
    uses_faab = waivers.get("isUsingAcquisitionBudget")
    if uses_faab is None:  # older payloads: traditional (rolling/reverse-order) waivers have no bidding
        uses_faab = "TRADITIONAL" not in str(waivers.get("acquisitionType") or "")
    trades = settings.get("tradeSettings") or {}
    status = league.get("status") or {}

    rules = _scoring_rules(scoring.get("scoringItems") or [])
    lineup = {
        ids.name(ids.LINEUP_SLOTS, int(slot)): count
        for slot, count in sorted((roster.get("lineupSlotCounts") or {}).items(), key=lambda kv: int(kv[0]))
        if count
    }
    limits = {
        ids.name(ids.POSITIONS, int(pos)): limit
        for pos, limit in sorted((roster.get("positionLimits") or {}).items(), key=lambda kv: int(kv[0]))
        if limit is not None and limit > 0
    }
    return {
        "league_name": settings.get("name"),
        "size": settings.get("size"),
        "is_public": settings.get("isPublic"),
        "scoring": {
            "type": scoring.get("scoringType"),
            "ppr": rules.get("receptions", 0),
            "rules": rules,
            "summary": _scoring_summary(rules, scoring.get("scoringType")),
        },
        "roster": {
            "lineup": lineup,
            "position_limits": limits,
            "move_limit": _unlimited_to_none(roster.get("moveLimit")),
            "lineup_lock": roster.get("lineupLocktimeType"),
        },
        "schedule": {
            "regular_season_weeks": schedule.get("matchupPeriodCount"),
            "matchup_weeks_per_period": schedule.get("matchupPeriodLength"),
            "playoff_teams": schedule.get("playoffTeamCount"),
            "playoff_seeding_tiebreaker": schedule.get("playoffSeedingRule"),  # ESPN: tiebreaker for equal records, not the seeding order
            "current_week": status.get("currentMatchupPeriod"),
            "final_week": status.get("finalScoringPeriod"),
        },
        "waivers": {
            "type": waivers.get("acquisitionType"),
            # ESPN keeps a $100 budget on file even for leagues that don't bid; show it only when used.
            "uses_faab": uses_faab,
            "budget": waivers.get("acquisitionBudget") if uses_faab else None,
            "min_bid": waivers.get("minimumBid") if uses_faab else None,
            "waiver_hours": waivers.get("waiverHours"),
            "order_resets": waivers.get("waiverOrderReset"),
            "process_days": waivers.get("waiverProcessDays") or [],
        },
        "trades": {
            "deadline": _epoch_ms_date(trades.get("deadlineDate")),
            "review_hours": trades.get("revisionHours"),
            "veto_votes_required": trades.get("vetoVotesRequired"),
        },
    }


def _streak(overall: dict[str, Any]) -> str | None:
    kind, length = overall.get("streakType"), overall.get("streakLength") or 0
    if kind not in ("WIN", "LOSS") or not length:
        return None
    return f"{'W' if kind == 'WIN' else 'L'}{int(length)}"


def _standings_row(league: dict[str, Any], team: dict[str, Any], my_team_id: int | None) -> dict[str, Any]:
    overall = (team.get("record") or {}).get("overall") or {}
    counter = team.get("transactionCounter") or {}
    clinch = team.get("playoffClinchType")
    return {
        "rank": team.get("playoffSeed") or 0,  # re-numbered after sorting
        "team_id": team.get("id"),
        "name": team.get("name"),
        "abbrev": team.get("abbrev"),
        "owner": _owner_name(league, team),
        "is_me": team.get("id") == my_team_id,
        "record": {
            "wins": overall.get("wins", 0),
            "losses": overall.get("losses", 0),
            "ties": overall.get("ties", 0),
        },
        "points_for": _round(overall.get("pointsFor", 0.0)),
        "points_against": _round(overall.get("pointsAgainst", 0.0)),
        "streak": _streak(overall),
        "games_back": _round(overall.get("gamesBack", 0.0)),
        "projected_rank": team.get("currentProjectedRank") or None,
        "waiver_priority": team.get("waiverRank") or None,
        "transactions": {
            "acquisitions": counter.get("acquisitions", 0),
            "drops": counter.get("drops", 0),
            "trades": counter.get("trades", 0),
            "faab_spent": counter.get("acquisitionBudgetSpent", 0),
        },
        "clinched": clinch if clinch and clinch != "NONE" else None,
    }


def shape_standings(league: dict[str, Any], my_team_id: int | None) -> dict[str, Any]:
    """League standings ordered by playoff seed (then record), with the user's team flagged."""
    rows = [_standings_row(league, t, my_team_id) for t in league.get("teams") or []]
    rows.sort(
        key=lambda r: (
            r["rank"] == 0,  # seeded teams first
            r["rank"],
            -r["record"]["wins"],
            -(r["points_for"] or 0),
        )
    )
    for position, row in enumerate(rows, start=1):
        row["rank"] = position
    schedule = (league.get("settings") or {}).get("scheduleSettings") or {}
    return {
        "season": league.get("seasonId"),
        "week": (league.get("status") or {}).get("currentMatchupPeriod"),
        "playoff_teams": schedule.get("playoffTeamCount"),
        "playoff_seeding_tiebreaker": schedule.get("playoffSeedingRule"),  # ESPN: tiebreaker for equal records, not the seeding order
        "teams": rows,
    }
