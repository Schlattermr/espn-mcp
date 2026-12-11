"""Read-only fantasy football analysis tools: roster trends, pickup upgrades, trade ideas."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Callable

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations

from espn_mcp import fantasy_trends as ft
from espn_mcp.config import ConfigError
from espn_mcp.espn import EspnClient, EspnError
from espn_mcp.filters import FilterError, free_agent_filter, player_card_filter, sort_by_projection
from espn_mcp.players import is_id_like
from espn_mcp.shapes import find_team_by_name, team_by_id

_READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True)
MAX_WEEK = 18
CARD_CHUNK = 60
PER_POSITION = 5  # candidates evaluated per position when no position is given
# lineupSlotId -> position name for the base starting slots (FLEX variants are not modeled).
BASE_SLOTS = {0: "QB", 2: "RB", 4: "WR", 6: "TE", 16: "D/ST", 17: "K"}
METHOD = (
    "outlook_score = 50% ESPN's projection for the week + 25% last-3-games average + 25% season average "
    "(missing parts dropped). Signals use fixed thresholds: hot/cold = last-3 avg differs from season avg by "
    f">={ft.HOT_COLD_PCT:.0%} and >={ft.HOT_COLD_MIN_POINTS} pts; boom/bust = std dev/mean >={ft.VOLATILE_CV}; "
    f"year-over-year needs >={ft.MIN_YOY_GAMES} games in both seasons and a last-season average of >={ft.MIN_YOY_BASE} pts. Fewer than {ft.MIN_TREND_GAMES} games = small sample. "
    "These are descriptive heuristics over past results, not predictions."
)


def register(mcp: FastMCP, get_client: Callable[[], EspnClient], get_schedules: Callable[[EspnClient], dict[str, Any]]) -> None:
    def cards(client: EspnClient, player_ids: list[int], week: int) -> dict[int, dict[str, Any]]:
        """player_id -> kona_playercard entry (season + last-season weekly stats and projections)."""
        out: dict[int, dict[str, Any]] = {}
        unique = list(dict.fromkeys(player_ids))
        for i in range(0, len(unique), CARD_CHUNK):
            league = client.get(
                "kona_playercard", "mStatus",
                fantasy_filter=player_card_filter(unique[i : i + CARD_CHUNK], season=client.settings.season),
                scoring_period=week,
            )
            for e in league.get("players") or []:
                if e.get("id") is not None:
                    out[e["id"]] = e
        return out

    def roster_rows(
        client: EspnClient, team: dict[str, Any], card_map: dict[int, dict[str, Any]], season: int, week: int
    ) -> list[dict[str, Any]]:
        schedules = get_schedules(client)
        rows = []
        for e in (team.get("roster") or {}).get("entries") or []:
            card = card_map.get(e.get("playerId"))
            if card is None:
                continue
            rows.append(ft.build_row(card, slot_id=e.get("lineupSlotId"), season=season, week=week, schedules=schedules))
        return rows

    def league_context(client: EspnClient, week: int | None) -> tuple[dict[str, Any], int, int]:
        if week is not None and not 1 <= week <= MAX_WEEK:
            raise ToolError(f"week must be between 1 and {MAX_WEEK} (got {week}).")
        league = client.get("mTeam", "mRoster", "mSettings")
        current = league.get("scoringPeriodId")
        if current is None:
            raise EspnError("ESPN response is missing scoringPeriodId.")
        return league, week or current, league.get("seasonId") or client.settings.season

    @mcp.tool(name="fantasy_analyze_roster", annotations=_READ_ONLY)
    def analyze_roster(week: int | None = None) -> dict[str, Any]:
        """Your roster with season-stat and year-over-year trends, plus bench-vs-starter swap suggestions.

        Use this for "who should I start?", "who's hot/cold?" or "is anyone on my team declining?".
        week defaults to the current NFL week. Each player: slot, starter flag, injury, opponent,
        and trend {games, season_avg, median, floor, ceiling, std_dev, last3_avg, last5_avg,
        trend_pct, last_season {games, avg}, yoy_change_pct, week_projection, outlook_score,
        signals, small_sample}. bench_swaps lists same-position bench players whose outlook_score
        beats a starter's by 1.5+ points. For FLEX/superflex slot logic use fantasy_get_projections.
        Read-only: describe changes to the user; they make them on ESPN.
        """
        try:
            client = get_client()
            league, wk, season = league_context(client, week)
            team = team_by_id(league, client.find_my_team_id(league))
            player_ids = [e["playerId"] for e in (team.get("roster") or {}).get("entries") or [] if "playerId" in e]
            rows = roster_rows(client, team, cards(client, player_ids, wk), season, wk)
            return {
                "week": wk,
                "season": season,
                "team": team.get("name"),
                "players": [ft.public_row(r) for r in rows],
                "bench_swaps": ft.bench_upgrades(rows),
                "method": METHOD,
            }
        except (FilterError, EspnError, ConfigError) as e:
            raise ToolError(str(e)) from e

    @mcp.tool(name="fantasy_find_upgrades", annotations=_READ_ONLY)
    def find_upgrades(position: str | None = None, limit: int = 10, sort: str = "projected") -> dict[str, Any]:
        """Free agents/waiver players who would improve on your weakest player at their position.

        position -- QB, RB, WR, TE, K or D_ST (omit for all: the top few at every position are checked).
        limit -- 1 to 25 results. sort -- how candidates are chosen before scoring: "projected" = best
        rest-of-season projection, "owned" = most rostered. Only players with a positive outlook_gain are returned
        (plus any at a position you don't roster, with outlook_gain null), best first, so an empty list means
        nobody available beats your roster. Each candidate has the same trend numbers as
        fantasy_analyze_roster, would_replace (your weakest same-position player), outlook_gain, and
        pickup_status (FREEAGENT = add now, WAIVERS = needs a claim). Players who are out/on bye are skipped.
        """
        if not 1 <= limit <= 25:
            raise ToolError(f"limit must be between 1 and 25 (got {limit}).")
        if sort not in ("projected", "owned"):
            raise ToolError(f"sort must be projected or owned (got {sort!r}).")
        try:
            client = get_client()
            league, wk, season = league_context(client, None)
            team = team_by_id(league, client.find_my_team_id(league))
            # Always pull the big most-rostered pool, then choose candidates per position, so one
            # high-scoring position (QBs) can't crowd out the others.
            fa_view = client.get(
                "kona_player_info", "mStatus",
                fantasy_filter=free_agent_filter(season=season, position=position, limit=limit, sort="projected"),
            )
            pool = fa_view.get("players") or []
            if sort == "projected":
                pool = sort_by_projection(pool, season)
            per_position = limit if position else PER_POSITION
            taken: dict[Any, int] = {}
            fa_entries = []
            for e in pool:
                pos = (e.get("player") or {}).get("defaultPositionId")
                if taken.get(pos, 0) < per_position:
                    taken[pos] = taken.get(pos, 0) + 1
                    fa_entries.append(e)
            mine = [e["playerId"] for e in (team.get("roster") or {}).get("entries") or [] if "playerId" in e]
            card_map = cards(client, mine + [e["id"] for e in fa_entries if e.get("id") is not None], wk)
            schedules = get_schedules(client)
            fas = []
            for e in fa_entries:
                card = card_map.get(e.get("id"))
                if card is None:
                    continue
                row = ft.build_row(card, slot_id=None, season=season, week=wk, schedules=schedules)
                row["_status"] = e.get("status")
                fas.append(row)
            roster = roster_rows(client, team, card_map, season, wk)
            return {
                "week": wk,
                "position": position,
                "candidates": [
                    c for c in ft.upgrade_candidates(fas, roster) if c["outlook_gain"] is None or c["outlook_gain"] > 0
                ][:limit],
                "candidates_checked": len(fas),
                "method": METHOD,
            }
        except (FilterError, EspnError, ConfigError) as e:
            raise ToolError(str(e)) from e

    @mcp.tool(name="fantasy_trade_targets", annotations=_READ_ONLY)
    def trade_targets(team: str | int | None = None, limit: int = 5) -> dict[str, Any]:
        """Mutually beneficial 1-for-1 trade ideas based on positional needs and surplus across the league.

        "Need" = one of your starting slots is weaker than the league's median starter at that position.
        "Surplus" = a benched player who would start for an average team. An idea pairs a player you'd get
        (their surplus at your need) with one you'd give (your surplus at their need), ranked by the smaller of
        the two sides' outlook gains so the other manager has a reason to say yes. team -- restrict to one
        manager (id, name or abbreviation); omit to scan the league. limit -- 1 to 15.
        Ranks by projected outlook, NOT by ESPN or market trade value. Players in any starting slot (FLEX
        included) never count as surplus; FLEX is otherwise not scored as a separate need. Once the league's
        trade deadline has passed, returns trade_deadline_passed: true and no ideas. Read-only.
        """
        if not 1 <= limit <= 15:
            raise ToolError(f"limit must be between 1 and 15 (got {limit}).")
        try:
            client = get_client()
            league, wk, season = league_context(client, None)
            only = None
            if team is not None:  # check the team first, so a bad name is reported even after the deadline
                found = team_by_id(league, int(str(team).strip())) if is_id_like(team) else find_team_by_name(league, str(team))
                only = found["id"]
            deadline_ms = ((league.get("settings") or {}).get("tradeSettings") or {}).get("deadlineDate")
            if deadline_ms and time.time() * 1000 > deadline_ms:
                deadline = datetime.fromtimestamp(deadline_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
                return {
                    "week": wk,
                    "trade_deadline": deadline,
                    "trade_deadline_passed": True,
                    "ideas": [],
                    "note": f"This league's trade deadline ({deadline}) has passed, so no trades can be made.",
                }
            my_id = client.find_my_team_id(league)
            counts = {
                BASE_SLOTS[int(slot)]: n
                for slot, n in (((league.get("settings") or {}).get("rosterSettings") or {}).get("lineupSlotCounts") or {}).items()
                if int(slot) in BASE_SLOTS
            }
            all_ids = [
                e["playerId"] for t in league.get("teams") or [] for e in (t.get("roster") or {}).get("entries") or [] if "playerId" in e
            ]
            card_map = cards(client, all_ids, wk)
            teams = {
                t["id"]: {"name": t.get("name"), "rows": roster_rows(client, t, card_map, season, wk)}
                for t in league.get("teams") or []
            }
            result = ft.trade_scan(teams, my_id, counts, only_team=only, limit=limit)
            return {"week": wk, **result, "method": METHOD, "starter_slots_modeled": counts}
        except (FilterError, EspnError, ConfigError) as e:
            raise ToolError(str(e)) from e
