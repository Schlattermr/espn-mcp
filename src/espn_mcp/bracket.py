"""March Madness research: historical tournament trends + this season's field.

Pure analysis over ESPN's public scoreboard data. It never picks or submits anything.
"""

from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from espn_mcp import public, public_shapes as shapes
from espn_mcp.catalog import League

NCAA_TOURNAMENT_GROUP = 100
# Earliest season with a complete, seeded tournament in ESPN's feed (verified live); older men's
# games aren't tagged or seeded at all.
FIRST_YEAR = {"men": 2009, "women": 2003}
SKIPPED_YEARS = {2020}  # cancelled
ROUND_NAMES = ["Round of 64", "Round of 32", "Sweet 16", "Elite 8", "Final Four", "Championship"]
_ROUND_SIZES = [32, 16, 8, 4, 2, 1]
FIRST_FOUR = "First Four"
MAX_WORKERS = 4

# ESPN's round labels changed over the years ("2ND ROUND" meant different things), so completed
# tournaments are bucketed by structure: 63 main-bracket games in date order (32/16/8/4/2/1),
# with whatever games come before them being the First Four.


def classify_completed(data: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Games with a ``round`` field, or None if this payload isn't a complete tournament."""
    games = [shapes.shape_event(e, tournament=True) for e in data.get("events") or [] if isinstance(e, dict)]
    n = len(games)
    first_four = n - 63
    if not 0 <= first_four <= 4:
        return None
    games.sort(key=lambda g: g.get("date") or "")
    out, i = [], 0
    for _ in range(first_four):
        out.append({**games[i], "round": FIRST_FOUR})
        i += 1
    for name, size in zip(ROUND_NAMES, _ROUND_SIZES):
        for g in games[i : i + size]:
            out.append({**g, "round": name})
        i += size
    return out


def _decided(game: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """(winner, loser) team dicts with integer seeds, or None."""
    teams = game.get("teams") or []
    if len(teams) != 2:
        return None
    win = [t for t in teams if t.get("winner")]
    lose = [t for t in teams if t.get("winner") is False]
    if len(win) != 1 or len(lose) != 1:
        return None
    if not all(isinstance(t.get("seed"), int) for t in (win[0], lose[0])):
        return None
    return win[0], lose[0]


def _pct(num: int, den: int) -> float | None:
    return round(100 * num / den, 1) if den else None


def aggregate(history: dict[int, list[dict[str, Any]]]) -> dict[str, Any]:
    """Trend tables from classified tournaments (year -> games)."""
    by_round: dict[str, list[int]] = {r: [0, 0] for r in ROUND_NAMES}  # [games, upsets]
    by_seed: dict[int, dict[str, list[int]]] = defaultdict(lambda: {r: [0, 0] for r in ROUND_NAMES})  # [played, won]
    matchups: dict[str, list[int]] = defaultdict(lambda: [0, 0])  # [games, favorite wins]
    years = []
    s16_double_digit = []

    for year in sorted(history, reverse=True):
        games = history[year]
        champion, ff_seeds, s16_teams = None, [], {}
        for g in games:
            rnd = g["round"]
            if rnd == FIRST_FOUR:
                continue
            d = _decided(g)
            if d is None:
                continue
            w, l = d
            by_round[rnd][0] += 1
            if w["seed"] > l["seed"]:
                by_round[rnd][1] += 1
            by_seed[w["seed"]][rnd][0] += 1
            by_seed[w["seed"]][rnd][1] += 1
            by_seed[l["seed"]][rnd][0] += 1
            if w["seed"] != l["seed"]:
                fav, dog = sorted((w["seed"], l["seed"]))
                key = f"{fav}v{dog}"
                matchups[key][0] += 1
                matchups[key][1] += 1 if w["seed"] == fav else 0
            if rnd == "Sweet 16":
                for t in (w, l):
                    s16_teams[t["team_id"]] = t["seed"]
            if rnd == "Final Four":
                ff_seeds += [w["seed"], l["seed"]]
            if rnd == "Championship":
                champion = {"team": w["name"], "seed": w["seed"]}
        years.append(
            {
                "year": year,
                "champion": champion,
                "final_four_seeds": sorted(ff_seeds),
                "round_of_64_upsets": sum(
                    1 for g in games if g["round"] == "Round of 64" and (d := _decided(g)) and d[0]["seed"] > d[1]["seed"]
                ),
            }
        )
        s16_double_digit.append(sum(1 for seed in s16_teams.values() if seed >= 10))

    n = len(history)
    return {
        "years_analyzed": sorted(history, reverse=True),
        "by_round": {
            r: {"games": g, "upsets": u, "upset_pct": _pct(u, g)} for r, (g, u) in by_round.items() if g
        },
        "seed_win_rates": {
            str(seed): {
                r: {"played": p, "won": w, "win_pct": _pct(w, p)} for r, (p, w) in rounds.items() if p
            }
            for seed, rounds in sorted(by_seed.items())
        },
        "seed_matchups": {
            k: {"games": g, "favorite_wins": f, "upset_pct": _pct(g - f, g)}
            for k, (g, f) in sorted(matchups.items(), key=lambda kv: (-kv[1][0], kv[0]))
            if g >= 3
        },
        "avg_double_digit_seeds_in_sweet_16": round(sum(s16_double_digit) / n, 2) if n else None,
        "by_year": years,
        "caveat": "Seeds are ESPN's per-game seed; upset = higher seed number beats lower. Same-seed games excluded from matchups.",
    }


def _fetch_year(league: League, year: int) -> tuple[int, list[dict[str, Any]] | None]:
    try:
        data = public.tournament_scoreboard(league, year=year, group=NCAA_TOURNAMENT_GROUP, ttl=public.TTL_HISTORY)
    except public.PublicError:
        return year, None
    return year, classify_completed(data)


def load_history(league: League, gender: str, season: int, count: int) -> dict[int, list[dict[str, Any]]]:
    candidates = [y for y in range(season - 1, FIRST_YEAR[gender] - 1, -1) if y not in SKIPPED_YEARS][:count]
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        results = list(pool.map(lambda y: _fetch_year(league, y), candidates))
    return {y: games for y, games in results if games}


def _team_stats(league: League, team_id: str, season: int) -> dict[str, Any] | None:
    try:
        return shapes.shape_team_season_stats(public.team_statistics(league, team_id, season))["stats"] or None
    except public.PublicError:
        return None


def _compact_game(g: dict[str, Any], matchups: dict[str, Any], stats: dict[str, dict[str, Any] | None]) -> dict[str, Any]:
    """Bracket-sized game record: drops venue/broadcast chatter, adds seed-matchup history and team stats."""
    teams = []
    for t in g["teams"]:
        row = {k: t.get(k) for k in ("team_id", "name", "seed", "record", "score", "winner")}
        if stats:
            row["season_stats"] = stats.get(str(t.get("team_id")))
        teams.append(row)
    out = {
        "event_id": g.get("event_id"),
        "date": g.get("date"),
        "region": g.get("region"),
        "state": (g.get("status") or {}).get("state"),
        "teams": teams,
    }
    seeds = [t.get("seed") for t in g["teams"]]
    # A not-yet-filled game can list fewer than two competitors; only a real pairing has a matchup.
    if len(seeds) == 2 and all(isinstance(x, int) for x in seeds) and seeds[0] != seeds[1]:
        fav, dog = sorted(seeds)
        out["seed_matchup_history"] = {"matchup": f"{fav}v{dog}", **(matchups.get(f"{fav}v{dog}") or {"games": 0})}
    return out


def _real_team(t: dict[str, Any]) -> bool:
    tid = str(t.get("team_id") or "")
    return tid.isdigit() and int(tid) > 0


def field_is_set(current: dict[str, Any]) -> bool:
    """True once any game has two real teams (not ESPN's "TBD" placeholders)."""
    return any(
        len(g.get("teams") or []) == 2 and all(_real_team(t) for t in g["teams"])
        for r in current.get("rounds") or []
        for g in r.get("games") or []
    )


def analyze(league: League, gender: str, season: int, history_years: int, include_team_stats: bool) -> dict[str, Any]:
    history = load_history(league, gender, season, history_years)
    trends = aggregate(history)

    current_raw = public.tournament_scoreboard(league, year=season, group=NCAA_TOURNAMENT_GROUP)
    current = shapes.shape_tournament(current_raw, gender, season)
    if not field_is_set(current):
        # Before Selection Sunday ESPN lists the bracket as "TBD vs TBD" placeholder games (team id
        # -1/-2); those are not a field, so return none rather than analyzing placeholders.
        current = {**current, "game_count": 0, "rounds": []}

    stats: dict[str, dict[str, Any] | None] = {}
    if include_team_stats and current["rounds"]:
        ids = sorted(
            {
                t["team_id"]
                for r in current["rounds"][:2]  # First Four + first round cover the whole field
                for g in r["games"]
                for t in g["teams"]
                if t.get("team_id")
            }
        )
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            for tid, st in zip(ids, pool.map(lambda i: _team_stats(league, str(i), season), ids)):
                stats[str(tid)] = st

    matchups = trends["seed_matchups"]
    field_rounds = {r["round"] for r in current["rounds"][:2]}  # First Four + first round carry the whole field
    for r in current["rounds"]:
        r["games"] = [_compact_game(g, matchups, stats if r["round"] in field_rounds else {}) for g in r["games"]]
        r.pop("first_date", None)

    return {
        "gender": gender,
        "season": season,
        "history": trends,
        "current": current,
        "field_set": bool(current["rounds"]),
    }
