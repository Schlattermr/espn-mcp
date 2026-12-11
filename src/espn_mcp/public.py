"""Credential-free ESPN endpoints (scores, standings, teams, news, rankings, box scores).

No cookies are ever sent from here. All inputs are validated before they touch a URL.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any
from urllib.parse import quote

from espn_mcp import http
from espn_mcp.catalog import League

SITE = "https://site.api.espn.com/apis/site/v2/sports"
SITE_V2 = "https://site.api.espn.com/apis/v2/sports"

# Cache lifetimes (seconds): live scores stay fresh, slow-moving data is reused.
TTL_LIVE = 20.0
TTL_SLOW = 300.0

MAX_RANGE_DAYS = 120


class PublicError(Exception):
    """Bad input or an ESPN failure, with a message safe to show the user."""


_TEAM_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
_EVENT_RE = re.compile(r"^\d{1,20}$")
_DATE_RE = re.compile(r"^(\d{8})(?:-(\d{8}))?$")


def validate_date(value: str | None) -> str | None:
    """``YYYYMMDD`` or ``YYYYMMDD-YYYYMMDD`` (also accepts ``YYYY-MM-DD``); returns ESPN's form."""
    if value is None or not str(value).strip():
        return None
    raw = str(value).strip().replace("-", "") if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(value).strip()) else str(value).strip()
    m = _DATE_RE.match(raw)
    if not m:
        raise PublicError("date must be YYYYMMDD, YYYY-MM-DD, or a range YYYYMMDD-YYYYMMDD.")
    try:
        start = dt.datetime.strptime(m.group(1), "%Y%m%d").date()
        end = dt.datetime.strptime(m.group(2), "%Y%m%d").date() if m.group(2) else start
    except ValueError as e:
        raise PublicError("date is not a real calendar date.") from e
    if end < start:
        raise PublicError("date range ends before it starts.")
    if (end - start).days > MAX_RANGE_DAYS:
        raise PublicError(f"date range is limited to {MAX_RANGE_DAYS} days.")
    return raw


def validate_team(value: str | int) -> str:
    raw = str(value).strip()
    if not _TEAM_RE.match(raw):
        raise PublicError("team must be an ESPN team id or abbreviation (letters, digits, '.', '-').")
    return raw


def validate_event_id(value: str | int) -> str:
    raw = str(value).strip()
    if not _EVENT_RE.match(raw):
        raise PublicError("event_id must be a numeric ESPN event id (from espn_scoreboard).")
    return raw


def validate_limit(value: int, maximum: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= maximum:
        raise PublicError(f"limit must be between 1 and {maximum} (got {value!r}).")
    return value


def validate_season(value: int | None) -> int | None:
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or not 1900 <= value <= 2100:
        raise PublicError(f"season must be a year like 2026 (got {value!r}).")
    return value


def validate_group(value: int | None) -> int | None:
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 999:
        raise PublicError(f"group must be a small positive ESPN group id (got {value!r}).")
    return value


def _base(league: League) -> str:
    return f"{SITE}/{quote(league.sport, safe='')}/{quote(league.slug, safe='')}"


def _fetch(url: str, params: list[tuple[str, str]], ttl: float) -> dict[str, Any]:
    try:
        data = http.get_json(url, params, cache_ttl=ttl)
    except http.HttpStatusError as e:
        if e.status == 404:
            raise PublicError("ESPN has no data for that request (404). Check the league, id, date, or season.") from e
        raise PublicError(f"ESPN returned HTTP {e.status}.") from e
    except http.HttpError as e:
        raise PublicError(str(e)) from e
    if not isinstance(data, dict):
        raise PublicError("Unexpected response from ESPN (not an object).")
    return data


def scoreboard(league: League, *, date: str | None, group: int | None, limit: int) -> dict[str, Any]:
    params = [("limit", str(limit))]
    if date:
        params.append(("dates", date))
    if group is not None:
        params.append(("groups", str(group)))
    return _fetch(f"{_base(league)}/scoreboard", params, TTL_LIVE)


def teams(league: League, *, limit: int) -> dict[str, Any]:
    return _fetch(f"{_base(league)}/teams", [("limit", str(limit))], TTL_SLOW)


def team(league: League, team_id: str) -> dict[str, Any]:
    return _fetch(f"{_base(league)}/teams/{quote(team_id, safe='')}", [], TTL_SLOW)


def team_schedule(league: League, team_id: str, season: int | None) -> dict[str, Any]:
    params = [("season", str(season))] if season else []
    return _fetch(f"{_base(league)}/teams/{quote(team_id, safe='')}/schedule", params, TTL_SLOW)


def standings(league: League, season: int | None) -> dict[str, Any]:
    params = [("season", str(season))] if season else []
    return _fetch(f"{SITE_V2}/{quote(league.sport, safe='')}/{quote(league.slug, safe='')}/standings", params, TTL_SLOW)


def summary(league: League, event_id: str) -> dict[str, Any]:
    return _fetch(f"{_base(league)}/summary", [("event", event_id)], TTL_LIVE)


def news(league: League, *, limit: int) -> dict[str, Any]:
    return _fetch(f"{_base(league)}/news", [("limit", str(limit))], TTL_SLOW)


def rankings(league: League) -> dict[str, Any]:
    return _fetch(f"{_base(league)}/rankings", [], TTL_SLOW)
