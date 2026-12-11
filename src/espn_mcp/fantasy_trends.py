"""Season-stat and year-over-year trend analysis for fantasy football (pure functions).

Everything here is a transparent heuristic over numbers ESPN already provides: weekly points
this season and last, ESPN's weekly projection, and injury status. Thresholds are constants
so the reasoning can be explained to the user; nothing here predicts the future.
"""

from __future__ import annotations

import statistics
from typing import Any

from espn_mcp import ids
from espn_mcp.schedules import game_context
from espn_mcp.shapes.common import ACTUAL_SOURCE_ID, BENCH_SLOT, IR_SLOT, PROJECTION_SOURCE_ID, _round, _stat
from espn_mcp.shapes.players import GAMES_PLAYED_STAT, _weekly_actual_entries, season_line

MIN_TREND_GAMES = 4          # fewer games than this and trend/consistency labels are withheld
HOT_COLD_PCT = 0.20          # last-3 average this far above/below the season average => hot/cold
HOT_COLD_MIN_POINTS = 2.0    # ... and by at least this many points (ignore noise on tiny averages)
VOLATILE_CV = 0.60           # stdev / mean at or above this => boom/bust
STEADY_CV = 0.35             # at or below this (with enough games) => steady
YOY_PCT = 0.20               # season-over-season change worth flagging
MIN_YOY_GAMES = 6            # games needed in *both* seasons for the year-over-year comparison
MIN_YOY_BASE = 3.0           # last season's average must be at least this (no "+9050%" from 0.1 ppg)
OUTLOOK_WEIGHTS = {"projection": 0.5, "last3": 0.25, "season_avg": 0.25}
SWAP_MIN_GAIN = 1.5          # bench-vs-starter outlook gap worth mentioning (points)
STARTABLE_SLACK = 1.0        # within this of the league's median starter => "startable"
INACTIVE_STATUSES = {"OUT", "INJURY_RESERVE", "SUSPENSION"}
NON_STARTING = {BENCH_SLOT, IR_SLOT}


def played_weeks(player: dict[str, Any], season: int) -> list[tuple[int, float]]:
    """(week, points) for weeks the player actually played, oldest first.

    ESPN also emits 0-point entries for weeks not played. Kickers/defenses may lack the
    games-played stat entirely, so if no entry carries it we fall back to entries with any stats.
    """
    entries = _weekly_actual_entries(player, season)
    with_gp = [s for s in entries if (s.get("stats") or {}).get(GAMES_PLAYED_STAT)]
    chosen = with_gp or [s for s in entries if s.get("stats")]
    weeks = [(int(s.get("scoringPeriodId") or 0), float(s.get("appliedTotal") or 0.0)) for s in chosen]
    return sorted(weeks)


def _avg(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 2) if values else None


def outlook_score(projection: float | None, last3: float | None, season_avg: float | None) -> float | None:
    """Blend of ESPN's weekly projection (50%), last-3 average (25%) and season average (25%).

    Missing components are dropped and the remaining weights renormalized.
    """
    parts = {"projection": projection, "last3": last3, "season_avg": season_avg}
    present = {k: v for k, v in parts.items() if v is not None}
    if not present:
        return None
    total = sum(OUTLOOK_WEIGHTS[k] for k in present)
    return round(sum(OUTLOOK_WEIGHTS[k] * v for k, v in present.items()) / total, 2)


def trend_metrics(player: dict[str, Any], season: int, week: int) -> dict[str, Any]:
    """Season, recent-form and year-over-year numbers plus plain-English signals for one player."""
    weeks = played_weeks(player, season)
    pts = [p for _, p in weeks]
    n = len(pts)
    avg = _avg(pts)
    last3 = _avg(pts[-3:]) if n else None
    last5 = _avg(pts[-5:]) if n else None
    stdev = round(statistics.pstdev(pts), 2) if n >= 2 else None
    cv = round(stdev / avg, 2) if stdev is not None and avg and avg > 0 else None

    # Last season comes from ESPN's season-total line: the weekly log only has its final few weeks.
    _, prev_games, prev_avg = season_line(player, season - 1, full_log=False)
    yoy = round((avg - prev_avg) / prev_avg, 3) if avg is not None and prev_avg and prev_avg >= MIN_YOY_BASE and n >= MIN_YOY_GAMES and (prev_games or 0) >= MIN_YOY_GAMES else None
    trend = round((last3 - avg) / avg, 3) if last3 is not None and avg and avg > 0 and n >= MIN_TREND_GAMES else None

    projection = _stat(player, period=week, source=PROJECTION_SOURCE_ID, season=season)
    signals: list[str] = []
    if trend is not None and last3 is not None and avg is not None:
        if trend >= HOT_COLD_PCT and last3 - avg >= HOT_COLD_MIN_POINTS:
            signals.append(f"hot: last 3 games avg {last3} vs season avg {avg} ({trend:+.0%})")
        elif trend <= -HOT_COLD_PCT and avg - last3 >= HOT_COLD_MIN_POINTS:
            signals.append(f"cold: last 3 games avg {last3} vs season avg {avg} ({trend:+.0%})")
    if cv is not None and n >= MIN_TREND_GAMES:
        if cv >= VOLATILE_CV:
            signals.append(f"boom/bust: weekly range {min(pts)}-{max(pts)}, std dev {stdev}")
        elif cv <= STEADY_CV and n >= 5:
            signals.append(f"steady: weekly range {min(pts)}-{max(pts)}, std dev {stdev}")
    if yoy is not None:
        if yoy >= YOY_PCT:
            signals.append(f"up on last season: {avg} vs {prev_avg} ppg ({yoy:+.0%})")
        elif yoy <= -YOY_PCT:
            signals.append(f"down on last season: {avg} vs {prev_avg} ppg ({yoy:+.0%})")
    if projection is not None and avg is not None and projection - avg >= 3.0:
        signals.append(f"ESPN projects {projection} this week, above his {avg} average")

    return {
        "games": n,
        "season_avg": avg,
        "median": round(statistics.median(pts), 2) if pts else None,
        "floor": round(min(pts), 2) if pts else None,
        "ceiling": round(max(pts), 2) if pts else None,
        "std_dev": stdev,
        "last3_avg": last3,
        "last5_avg": last5,
        "trend_pct": trend,
        "last_season": {"games": prev_games, "avg": prev_avg} if prev_avg is not None else None,
        "yoy_change_pct": yoy,
        "week_projection": projection,
        "outlook_score": outlook_score(projection, last3, avg),
        "signals": signals,
        "small_sample": n < MIN_TREND_GAMES,
    }


def build_row(
    card: dict[str, Any], *, slot_id: int | None, season: int, week: int, schedules: dict[str, Any]
) -> dict[str, Any]:
    """One analyzable player: identity, lineup slot, status, opponent and trend metrics."""
    player = card.get("player") or {}
    pro_team_id = player.get("proTeamId")
    context = game_context(schedules, pro_team_id, week)
    trend = trend_metrics(player, season, week)
    injury = player.get("injuryStatus")
    row = {
        "player_id": card.get("id", player.get("id")),
        "name": player.get("fullName"),
        "position": ids.name(ids.POSITIONS, player.get("defaultPositionId", -1)),
        "pro_team": ids.name(ids.PRO_TEAMS, pro_team_id if pro_team_id is not None else -1),
        "slot": ids.name(ids.LINEUP_SLOTS, slot_id) if slot_id is not None else None,
        "starter": slot_id is not None and slot_id not in NON_STARTING,
        "injury_status": injury,
        "opponent": context["opponent"],
        "trend": trend,
    }
    if context.get("game_state") in ("in_progress", "final"):
        # This week's projection no longer says anything once his game has kicked off.
        trend["signals"] = [x for x in trend["signals"] if not x.startswith("ESPN projects")]
        trend["signals"].append("this week's game " + ("is over" if context["game_state"] == "final" else "is under way"))
    if context["opponent"] == "BYE":
        trend["signals"].append("bye week")
    elif context["opponent"] == "NO TEAM":
        trend["signals"].append("not on an NFL team")
    if injury and injury not in ("ACTIVE", "NONE"):
        trend["signals"].append(f"injury status: {injury}")
    row["_inactive"] = injury in INACTIVE_STATUSES or context["opponent"] in ("BYE", "NO TEAM")
    row["_ir"] = slot_id == IR_SLOT
    return row


def outlook(row: dict[str, Any]) -> float | None:
    return row["trend"]["outlook_score"]


def public_row(row: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in row.items() if not k.startswith("_")}


def bench_upgrades(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Same-position swaps where a bench player's outlook beats a starter's by SWAP_MIN_GAIN+."""
    swaps = []
    by_pos: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        if not r["_ir"]:
            by_pos.setdefault(r["position"], []).append(r)
    for pos, group in by_pos.items():
        starters = sorted((r for r in group if r["starter"] and outlook(r) is not None), key=outlook)
        bench = sorted(
            (r for r in group if not r["starter"] and outlook(r) is not None and not r["_inactive"]),
            key=outlook, reverse=True,
        )
        used: set[Any] = set()
        for b in bench:
            for s in starters:
                if s["player_id"] in used:
                    continue
                gain = round(outlook(b) - outlook(s), 2)
                if gain >= SWAP_MIN_GAIN:
                    swaps.append(
                        {
                            "position": pos,
                            "start": _brief(b),
                            "sit": _brief(s),
                            "outlook_gain": gain,
                        }
                    )
                    used.add(s["player_id"])
                    break
    return sorted(swaps, key=lambda x: -x["outlook_gain"])


def _brief(r: dict[str, Any]) -> dict[str, Any]:
    t = r["trend"]
    return {
        "player_id": r["player_id"], "name": r["name"], "position": r["position"], "outlook_score": outlook(r),
        "season_avg": t["season_avg"], "last3_avg": t["last3_avg"], "week_projection": t["week_projection"],
        "signals": t["signals"], "games": t["games"],
    }


def upgrade_candidates(free_agents: list[dict[str, Any]], roster: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Free agents ranked by how much they'd improve on the weakest same-position player you roster."""
    out = []
    for fa in free_agents:
        if outlook(fa) is None or fa["_inactive"]:
            continue
        same = [r for r in roster if r["position"] == fa["position"] and not r["_ir"] and outlook(r) is not None]
        weakest = min(same, key=outlook) if same else None
        gain = round(outlook(fa) - outlook(weakest), 2) if weakest else None
        out.append({**_brief(fa), "would_replace": _brief(weakest) if weakest else None, "outlook_gain": gain,
                    "pickup_status": fa.get("_status")})
    out.sort(key=lambda x: (x["outlook_gain"] is None, -(x["outlook_gain"] or 0)))
    return out


# --- trades -----------------------------------------------------------------------------------


def trade_scan(
    teams: dict[int, dict[str, Any]],
    my_id: int,
    starter_counts: dict[str, int],
    *,
    only_team: int | None = None,
    limit: int = 5,
) -> dict[str, Any]:
    """Find mutually beneficial 1-for-1 ideas: you give surplus at their need, they give surplus at yours.

    ``teams`` maps team id -> {"name": str, "rows": [analyzable rows]}. "Need" = a starter slot weaker
    than the league's median starter at that position; "surplus" = a benched player who would start
    for an average team. This ranks fit by *projected outlook*, not by ESPN or market trade value.
    """
    positions = [p for p in starter_counts if starter_counts[p] > 0]
    starters_by_team: dict[int, dict[str, list[dict[str, Any]]]] = {}
    league_scores: dict[str, list[float]] = {p: [] for p in positions}
    for tid, info in teams.items():
        starters_by_team[tid] = {}
        for pos in positions:
            ranked = sorted(
                (r for r in info["rows"] if r["position"] == pos and not r["_ir"] and outlook(r) is not None),
                key=outlook, reverse=True,
            )
            starters_by_team[tid][pos] = ranked
            league_scores[pos] += [outlook(r) for r in ranked[: starter_counts[pos]]]
    median = {p: round(statistics.median(v), 2) for p, v in league_scores.items() if v}

    def needs(tid: int) -> dict[str, float]:
        out = {}
        for pos in median:
            ranked = starters_by_team[tid][pos]
            k = starter_counts[pos]
            weakest = outlook(ranked[k - 1]) if len(ranked) >= k else 0.0
            if weakest < median[pos] - STARTABLE_SLACK:
                out[pos] = round(median[pos] - weakest, 2)
        return out

    def surplus(tid: int) -> dict[str, dict[str, Any]]:
        out = {}
        for pos in median:
            ranked = starters_by_team[tid][pos]
            # Someone the manager actually starts (e.g. at FLEX) isn't spare, even if ranked below the
            # position's base slots.
            bench = [r for r in ranked[starter_counts[pos]:] if not r["starter"]]
            if bench and outlook(bench[0]) >= median[pos] - STARTABLE_SLACK:
                out[pos] = bench[0]
        return out

    def weakest_starter(tid: int, pos: str) -> dict[str, Any] | None:
        ranked = starters_by_team[tid][pos]
        k = starter_counts[pos]
        return ranked[k - 1] if len(ranked) >= k else (ranked[-1] if ranked else None)

    my_needs, my_surplus = needs(my_id), surplus(my_id)
    ideas = []
    for tid, info in teams.items():
        if tid == my_id or (only_team is not None and tid != only_team):
            continue
        their_needs, their_surplus = needs(tid), surplus(tid)
        for want_pos in my_needs:
            target = their_surplus.get(want_pos)
            if target is None:
                continue
            for give_pos in their_needs:
                offer = my_surplus.get(give_pos)
                if offer is None or give_pos == want_pos:
                    continue
                mine_weak = weakest_starter(my_id, want_pos)
                theirs_weak = weakest_starter(tid, give_pos)
                my_gain = round(outlook(target) - (outlook(mine_weak) if mine_weak else 0.0), 2)
                their_gain = round(outlook(offer) - (outlook(theirs_weak) if theirs_weak else 0.0), 2)
                if my_gain <= 0 or their_gain <= 0:
                    continue
                ideas.append(
                    {
                        "partner": {"team_id": tid, "name": info["name"]},
                        "you_get": _brief(target),
                        "you_give": _brief(offer),
                        "your_outlook_gain": my_gain,
                        "their_outlook_gain": their_gain,
                        "mutual_benefit": round(min(my_gain, their_gain), 2),
                    }
                )
    ideas.sort(key=lambda x: (-x["mutual_benefit"], -x["your_outlook_gain"]))
    return {
        "your_needs": my_needs,
        "your_surplus": {p: _brief(r) for p, r in my_surplus.items()},
        "league_median_starter_outlook": median,
        "ideas": ideas[:limit],
    }
