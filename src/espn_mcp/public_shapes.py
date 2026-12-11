"""Turn ESPN's verbose public payloads into compact, defensive summaries.

Every accessor tolerates missing keys: ESPN's shapes differ between sports and
seasons, and a missing field must never crash a tool.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

_STAT_WHITELIST = (
    "wins", "losses", "ties", "otLosses", "winPercent", "gamesBehind", "pointsFor", "pointsAgainst",
    "pointDifferential", "differential", "streak", "overall", "home", "road", "playoffSeed",
    "divisionWinPercent", "leagueWinPercent", "points", "gamesPlayed", "rank",
)


def _d(x: Any) -> dict[str, Any]:
    return x if isinstance(x, dict) else {}


def _l(x: Any) -> list[Any]:
    return x if isinstance(x, list) else []


_URL_CHARS = re.compile(r"[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")
_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


def safe_url(url: Any) -> str | None:
    """Only pass through plain https links on ESPN domains.

    Strict on purpose: browsers "repair" URLs that Python parses differently (a backslash becomes a
    slash, so ``https://evil.com\\.espn.com`` opens evil.com), so anything outside plain URL
    characters, any userinfo and any non-default port is refused rather than interpreted.
    """
    if not isinstance(url, str) or len(url) > 2048 or not _URL_CHARS.fullmatch(url):
        return None
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    host = parts.hostname or ""
    if parts.scheme != "https" or parts.username or parts.password or port not in (None, 443):
        return None
    if not _HOST.fullmatch(host) or parts.netloc.lower() not in (host, f"{host}:443"):
        return None
    if host == "espn.com" or host.endswith((".espn.com", ".espncdn.com")):
        return url
    return None


def _score(raw: Any) -> str | None:
    """Scores arrive as "72", 72, or {"value": 72.0, "displayValue": "72"}."""
    if isinstance(raw, dict):
        raw = raw.get("displayValue", raw.get("value"))
    if raw is None or isinstance(raw, bool):
        return None
    return str(raw)


def _record(competitor: dict[str, Any]) -> str | None:
    # The scoreboard calls the list "records"; the game summary's header calls it "record".
    records = _l(competitor.get("records")) or _l(competitor.get("record"))
    def text(r: Any) -> Any:  # scoreboards say "summary", team schedules "displayValue"
        return _d(r).get("summary") or _d(r).get("displayValue")

    for r in records:
        if _d(r).get("type") == "total" or _d(r).get("name") == "overall":
            return text(r)
    return text(records[0]) if records else None


def shape_competitor(c: dict[str, Any], *, tournament: bool = False) -> dict[str, Any]:
    c = _d(c)
    team = _d(c.get("team"))
    rank = _d(c.get("curatedRank")).get("current")
    if isinstance(rank, int) and rank >= 99:  # ESPN uses 99 for "unranked"
        rank = None
    out: dict[str, Any] = {
        "team_id": team.get("id"),
        "abbrev": team.get("abbreviation"),
        "name": team.get("displayName") or team.get("name"),
        "home_away": c.get("homeAway"),
        "score": _score(c.get("score")),
        "winner": c.get("winner"),
        "record": _record(c),
    }
    out["seed" if tournament else "rank"] = rank
    return out


def _status(raw: Any) -> dict[str, Any]:
    st = _d(raw)
    t = _d(st.get("type"))
    return {
        "state": t.get("state"),  # pre | in | post
        "detail": t.get("detail") or t.get("shortDetail"),
        "completed": t.get("completed"),
        "period": st.get("period"),
        "clock": st.get("displayClock"),
    }


def shape_event(event: dict[str, Any], *, tournament: bool = False) -> dict[str, Any]:
    event = _d(event)
    comp = _d(_l(event.get("competitions"))[0]) if _l(event.get("competitions")) else {}
    notes = [_d(n).get("headline") for n in _l(comp.get("notes")) if _d(n).get("headline")]
    venue = _d(comp.get("venue"))
    addr = _d(venue.get("address"))
    broadcasts = [
        name
        for b in _l(comp.get("broadcasts"))
        for name in (_l(_d(b).get("names")) or [_d(_d(b).get("media")).get("shortName")])  # summary uses media
        if isinstance(name, str) and name
    ]
    status = _status(comp.get("status") or event.get("status"))
    if status["state"] == "pre":
        # Not started: ESPN fills in a placeholder "0.0" clock and period 0.
        status["clock"] = None
        status["period"] = None
    elif status["state"] == "post":
        # A finished game has no running clock (ESPN leaves a stale "12:00" or "0:00" behind); its
        # period count comes from the line score when ESPN's status omits it (game summaries).
        status["clock"] = None
        if status["period"] is None:
            periods = [len(_l(_d(c).get("linescores"))) for c in _l(comp.get("competitors"))]
            status["period"] = max(periods) if periods and max(periods) > 0 else None
    out: dict[str, Any] = {
        "event_id": event.get("id"),
        "name": _neutral_name(event.get("name"), comp.get("neutralSite")),
        "date": event.get("date") or comp.get("date"),
        "status": status,
        "teams": [shape_competitor(c, tournament=tournament) for c in _l(comp.get("competitors"))],
        "headline": notes[0] if notes else None,
        "venue": venue.get("fullName"),
        "location": ", ".join(x for x in (addr.get("city"), addr.get("state")) if x) or None,
        "neutral_site": comp.get("neutralSite"),
        "broadcasts": broadcasts or None,
    }
    odds = _d(_l(comp.get("odds"))[0]) if _l(comp.get("odds")) else {}
    if odds:
        out["odds"] = {"details": odds.get("details"), "over_under": odds.get("overUnder")}
    return out


def _neutral_name(name: Any, neutral: Any) -> Any:
    """ESPN names every game "Away at Home"; at a neutral site neither team is home."""
    if neutral and isinstance(name, str):
        return name.replace(" at ", " vs. ", 1)
    return name


def shape_scoreboard(data: dict[str, Any], league_key: str) -> dict[str, Any]:
    day = _d(_l(data.get("leagues"))[0]) if _l(data.get("leagues")) else {}
    events = [shape_event(e) for e in _l(data.get("events"))]
    return {
        "league": league_key,
        "season": _d(day.get("season")).get("year") or _d(data.get("season")).get("year"),
        "count": len(events),
        "games": events,
    }


# --- tournament ---------------------------------------------------------------------------------


def split_headline(headline: str | None) -> tuple[str | None, str | None]:
    """"NCAA Men's Basketball Championship - East Region - 1st Round" -> ("East Region", "1st Round")."""
    if not headline:
        return None, None
    parts = [p.strip() for p in headline.split(" - ") if p.strip()]
    if len(parts) >= 3:
        return parts[-2], parts[-1]
    if len(parts) == 2:
        return None, parts[-1]
    return None, parts[0] if parts else None


def shape_tournament(data: dict[str, Any], gender: str, season: int) -> dict[str, Any]:
    rounds: dict[str, dict[str, Any]] = {}
    for event in _l(data.get("events")):
        game = shape_event(event, tournament=True)
        region, rnd = split_headline(game["headline"])
        if rnd is None:
            continue  # not labelled as a tournament round (e.g. a stray non-tournament game)
        game["region"] = region
        bucket = rounds.setdefault(rnd, {"round": rnd, "first_date": game["date"], "games": []})
        if game["date"] and (bucket["first_date"] is None or game["date"] < bucket["first_date"]):
            bucket["first_date"] = game["date"]
        bucket["games"].append(game)
    ordered = sorted(rounds.values(), key=lambda r: r["first_date"] or "")
    for r in ordered:
        r["games"].sort(key=lambda g: g["date"] or "")
    total = sum(len(r["games"]) for r in ordered)
    return {
        "tournament": f"NCAA {gender.title()}'s Basketball Tournament",
        "season": season,
        "game_count": total,
        "rounds": ordered,
    }


# --- standings ----------------------------------------------------------------------------------


def _stats(stats: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    by_name = {_d(s).get("name"): _d(s) for s in _l(stats)}
    for name in _STAT_WHITELIST:
        s = by_name.get(name)
        if s is not None:
            val = s.get("displayValue", s.get("value"))
            if val is not None:
                out[name] = _as_number(val)
                if name == "gamesBehind" and val in ("-", "--"):
                    out[name] = 0  # ESPN shows the leader as "-"
    return out


_NUMBER = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)$")


def _as_number(value: Any) -> Any:
    """ "10" -> 10, ".615" -> 0.615, "+12" -> 12; anything else ("W3", "10-3", "-") unchanged."""
    if isinstance(value, str) and _NUMBER.match(value.strip()):
        text = value.strip().lstrip("+")
        return float(text) if "." in text else int(text)
    return value


def _num_or(value: Any, default: float) -> float:
    try:
        return float(str(value).lstrip("+"))
    except (TypeError, ValueError):
        return default


def _standing_order(team: dict[str, Any]) -> tuple[float, float]:
    """Best first: by playoff seed when ESPN gives one, else by win percentage."""
    seed = _num_or(team.get("playoffSeed"), 0.0)
    return (seed if seed > 0 else 999.0, -_num_or(team.get("winPercent"), 0.0))


def _standing_group(node: dict[str, Any]) -> list[dict[str, Any]]:
    groups: list[dict[str, Any]] = []
    entries = _l(_d(node.get("standings")).get("entries"))
    if entries:
        groups.append(
            {
                "group": node.get("name") or node.get("abbreviation"),
                "teams": [
                    {
                        "team_id": _d(_d(e).get("team")).get("id"),
                        "abbrev": _d(_d(e).get("team")).get("abbreviation"),
                        "name": _d(_d(e).get("team")).get("displayName"),
                        **_stats(_d(e).get("stats")),
                    }
                    for e in entries
                ],
            }
        )
        groups[-1]["teams"].sort(key=_standing_order)
    for child in _l(node.get("children")):
        groups.extend(_standing_group(_d(child)))
    return groups


def shape_standings(data: dict[str, Any], league_key: str) -> dict[str, Any]:
    groups = _standing_group(data)
    from espn_mcp.catalog import LEAGUES

    sport = getattr(LEAGUES.get(league_key), "sport", None)
    if sport not in (None, "hockey", "soccer"):
        # "points" is a standings stat only in hockey and soccer; elsewhere ESPN fills it with noise.
        for group in groups:
            for team in group.get("teams") or []:
                team.pop("points", None)
    # "season" is the season returned; "seasons" lists ESPN's current one whatever was asked for.
    season = _d(data.get("season")).get("year") or _d(_l(data.get("seasons"))[0] if _l(data.get("seasons")) else {}).get("year")
    return {"league": league_key, "season": season, "groups": groups}


# --- teams --------------------------------------------------------------------------------------


def shape_team_ref(t: dict[str, Any]) -> dict[str, Any]:
    t = _d(t)
    return {
        "team_id": t.get("id"),
        "abbrev": t.get("abbreviation"),
        "name": t.get("displayName"),
        "location": t.get("location"),
        "nickname": t.get("name"),
    }


def shape_teams(data: dict[str, Any], league_key: str) -> dict[str, Any]:
    leagues = _l(_d(_l(data.get("sports"))[0] if _l(data.get("sports")) else {}).get("leagues"))
    raw = _l(_d(leagues[0] if leagues else {}).get("teams"))
    teams = [shape_team_ref(_d(t).get("team")) for t in raw]
    return {"league": league_key, "count": len(teams), "teams": teams}


def shape_team_detail(data: dict[str, Any], league_key: str) -> dict[str, Any]:
    t = _d(data.get("team"))
    record = None
    total_stats: dict[str, Any] = {}
    for item in _l(_d(t.get("record")).get("items")):
        if _d(item).get("type") == "total":
            record = _d(item).get("summary")
            total_stats = {_d(st).get("name"): _d(st).get("value") for st in _l(_d(item).get("stats"))}
    standing = t.get("standingSummary")
    if not standing:
        # ESPN leaves standingSummary out for some leagues (NFL); the record still carries the seed.
        seed = total_stats.get("playoffSeed")
        if isinstance(seed, (int, float)) and seed > 0:
            standing = f"Playoff seed {int(seed)} in its conference"
    out = {"league": league_key, **shape_team_ref(t), "record": record, "standing": standing}
    out["next_games"] = [shape_event(e) for e in _l(t.get("nextEvent"))]
    return out


def team_exists(data: dict[str, Any]) -> bool:
    """ESPN answers an unknown but well-formed team id/abbreviation with an empty object, not a 404."""
    return bool(_d(data.get("team")).get("id"))


def upcoming_games(schedule: dict[str, Any], count: int = 1) -> list[dict[str, Any]]:
    """The next ``count`` games from a team schedule that haven't finished, soonest first."""
    games = [shape_event(e) for e in _l(schedule.get("events"))]
    pending = [g for g in games if (g.get("status") or {}).get("state") in ("pre", "in")]
    return sorted(pending, key=lambda g: g.get("date") or "")[:count]


def shape_team_schedule(data: dict[str, Any], league_key: str) -> dict[str, Any]:
    games = [shape_event(e) for e in _l(data.get("events"))]
    team = _d(data.get("team"))
    return {
        "league": league_key,
        "team": shape_team_ref(team),
        "record": team.get("recordSummary"),
        "standing": team.get("standingSummary"),
        "count": len(games),
        "games": games,
    }


# --- game summary -------------------------------------------------------------------------------

MAX_PLAYS = 40
MAX_TEAM_STATS = 25


def shape_summary(data: dict[str, Any], league_key: str) -> dict[str, Any]:
    header = _d(data.get("header"))
    game = shape_event({"id": header.get("id"), "competitions": header.get("competitions"), "name": None})
    comp = _d(_l(header.get("competitions"))[0]) if _l(header.get("competitions")) else {}
    game["date"] = comp.get("date")
    names = [c["name"] for c in game["teams"] if c.get("name")]
    game["name"] = (" vs. " if game.get("neutral_site") else " at ").join(reversed(names)) if len(names) == 2 else None  # "away at home"
    game["headline"] = header.get("gameNote") or game["headline"]
    venue = _d(_d(data.get("gameInfo")).get("venue"))
    game["venue"] = venue.get("fullName")
    addr = _d(venue.get("address"))
    game["location"] = ", ".join(x for x in (addr.get("city"), addr.get("state")) if x) or None
    team_stats = []
    for t in _l(_d(data.get("boxscore")).get("teams")):
        t = _d(t)
        team_stats.append(
            {
                "team": _d(t.get("team")).get("displayName"),
                "stats": {
                    _d(s).get("label") or _d(s).get("name"): _d(s).get("displayValue")
                    for s in _l(t.get("statistics"))[:MAX_TEAM_STATS]
                },
            }
        )
    leaders = []
    for tl in _l(data.get("leaders")):
        tl = _d(tl)
        cats = []
        for cat in _l(tl.get("leaders")):
            cat = _d(cat)
            top = _d(_l(cat.get("leaders"))[0]) if _l(cat.get("leaders")) else {}
            if top:
                cats.append(
                    {
                        "category": cat.get("displayName") or cat.get("name"),
                        "player": _d(top.get("athlete")).get("displayName"),
                        "value": top.get("displayValue"),
                    }
                )
        leaders.append({"team": _d(tl.get("team")).get("displayName"), "leaders": cats})
    plays = [
        {
            "period": _d(p.get("period")).get("number"),
            "clock": _d(p.get("clock")).get("displayValue"),
            "team": _d(p.get("team")).get("displayName"),
            "text": p.get("text"),
            "away_score": p.get("awayScore"),
            "home_score": p.get("homeScore"),
        }
        for p in (_d(x) for x in _l(data.get("scoringPlays"))[:MAX_PLAYS])
    ]
    return {
        "league": league_key,
        "game": game,
        "team_stats": team_stats,
        "leaders": leaders,
        "scoring_plays": plays,
        "scoring_plays_truncated": len(_l(data.get("scoringPlays"))) > MAX_PLAYS,
    }


# --- news / rankings ----------------------------------------------------------------------------


def shape_news(data: dict[str, Any], league_key: str) -> dict[str, Any]:
    articles = []
    for a in _l(data.get("articles")):
        a = _d(a)
        articles.append(
            {
                "headline": a.get("headline"),
                "description": a.get("description"),
                "published": a.get("published"),
                "type": a.get("type"),
                "url": safe_url(_d(_d(a.get("links")).get("web")).get("href")),
            }
        )
    return {"league": league_key, "count": len(articles), "articles": articles}


def _ranked_team_name(t: dict[str, Any]) -> str | None:
    if t.get("location") and t.get("name"):
        return f"{t['location']} {t['name']}"
    return t.get("displayName") or t.get("name")


def shape_rankings(data: dict[str, Any], league_key: str) -> dict[str, Any]:
    polls = []
    for r in _l(data.get("rankings")):
        r = _d(r)
        polls.append(
            {
                "poll": r.get("name"),
                "headline": r.get("headline"),
                "date": r.get("date"),
                "ranks": [
                    {
                        "rank": _d(x).get("current"),
                        "previous": _d(x).get("previous") or None,  # ESPN sends 0 for "not ranked last week"
                        "team_id": _d(_d(x).get("team")).get("id"),
                        "team": _ranked_team_name(_d(_d(x).get("team"))),
                        "record": _d(x).get("recordSummary") or _d(_d(x).get("record")).get("summary"),
                        "points": _d(x).get("points"),
                        "first_place_votes": _d(x).get("firstPlaceVotes"),
                    }
                    for x in _l(r.get("ranks"))
                ],
            }
        )
    return {"league": league_key, "polls": polls}




# --- team season statistics ---------------------------------------------------------------------

_TEAM_STAT_WHITELIST = (
    "gamesPlayed", "avgPoints", "fieldGoalPct", "threePointFieldGoalPct", "freeThrowPct",
    "avgRebounds", "avgAssists", "avgTurnovers", "assistTurnoverRatio", "avgSteals", "avgBlocks",
    # Football (these names don't occur in basketball's feed). "sacks"/"interceptions" are left out:
    # ESPN uses each name both for the offense (allowed/thrown) and the defense (made).
    "totalPointsPerGame", "yardsPerGame", "netPassingYardsPerGame", "rushingYardsPerGame",
    "completionPct", "QBRating", "yardsPerPassAttempt", "yardsPerRushAttempt", "thirdDownConvPct",
    "redzoneScoringPct", "totalTakeaways", "totalGiveaways", "turnOverDifferential",
)


def shape_team_season_stats(data: dict[str, Any]) -> dict[str, Any]:
    """Flatten ESPN's category lists into one {stat: value} map (whitelisted; numbers where parseable)."""
    flat: dict[str, Any] = {}
    for cat in _l(_d(_d(_d(data).get("results")).get("stats")).get("categories")):
        for st in _l(_d(cat).get("stats")):
            st = _d(st)
            if st.get("name") in _TEAM_STAT_WHITELIST:
                raw = st.get("displayValue")
                try:
                    flat[st["name"]] = float(str(raw).replace(",", ""))
                except (TypeError, ValueError):
                    flat[st["name"]] = raw
    return {"season": data.get("season") if isinstance(data.get("season"), (int, str)) else None, "stats": flat}
