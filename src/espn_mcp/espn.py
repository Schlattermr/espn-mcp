"""Minimal ESPN fantasy football v3 API client."""

from __future__ import annotations

import json
from typing import Any

from espn_mcp import http
from espn_mcp.config import Settings

BASE = "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl"


class EspnError(Exception):
    """Base error for ESPN API failures."""


class EspnAuthError(EspnError):
    """Cookies missing, invalid, or expired."""


# kona_league_communication message type for a player moved in a completed trade.
TRADED_MESSAGE_TYPE = 244


class EspnNotFoundError(EspnError):
    """League/season not found."""


class EspnClient:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.league_url = (
            f"{BASE}/seasons/{settings.season}/segments/0/leagues/{settings.league_id}"
        )
        self._cookies = {"espn_s2": settings.espn_s2, "SWID": settings.swid}

    def get(
        self,
        *views: str,
        fantasy_filter: dict[str, Any] | None = None,
        scoring_period: int | None = None,
    ) -> dict[str, Any]:
        """GET the league endpoint with one or more ``view`` params.

        ``scoring_period`` selects which NFL week's per-player stats/projections
        ESPN includes (defaults to the current week).
        """
        headers = {"Accept": "application/json"}
        if fantasy_filter is not None:
            headers["X-Fantasy-Filter"] = json.dumps(fantasy_filter)
        params: list[tuple[str, str]] = [("view", v) for v in views]
        if scoring_period is not None:
            params.append(("scoringPeriodId", str(scoring_period)))
        s = self.settings
        data = self._request(
            self.league_url,
            params,
            headers,
            not_found=f"league {s.league_id}, season {s.season}. Check ESPN_LEAGUE_ID and ESPN_SEASON",
        )
        if not isinstance(data, dict):
            raise EspnError("Unexpected league response from ESPN (not an object).")
        for team in data.get("teams") or []:
            # Managers' names often carry stray spaces ("Kadarius Foundation "); trim them once here.
            for key in ("name", "abbrev", "location", "nickname"):
                if isinstance(team, dict) and isinstance(team.get(key), str):
                    team[key] = team[key].strip()
        return data

    def get_trade_activity(self, *, page_size: int = 50, max_pages: int = 4) -> list[dict[str, Any]]:
        """The league activity feed's completed trades ("TRADED" messages), newest first.

        ESPN's transaction log often leaves out the players in other teams' trades; this feed
        lists every completed trade with each player's from and to team. A league without a
        message board has no feed (404); that, or any other error, reads as no trades.
        """
        topics: list[dict[str, Any]] = []
        for page in range(max_pages):
            fantasy_filter = {
                "topics": {
                    "filterType": {"value": ["ACTIVITY_TRANSACTIONS"]},
                    "limit": page_size,
                    "limitPerMessageSet": {"value": 25},
                    "offset": page * page_size,
                    "sortMessageDate": {"sortPriority": 1, "sortAsc": False},
                    "sortFor": {"sortPriority": 2, "sortAsc": False},
                    "filterIncludeMessageTypeIds": {"value": [TRADED_MESSAGE_TYPE]},
                }
            }
            headers = {"Accept": "application/json", "X-Fantasy-Filter": json.dumps(fantasy_filter)}
            try:
                data = self._request(
                    f"{self.league_url}/communication/",
                    [("view", "kona_league_communication")],
                    headers,
                    not_found="the league activity feed",
                )
            except EspnError:
                # The feed only adds detail to the transaction log; without it the log still works.
                break
            batch = (data or {}).get("topics") if isinstance(data, dict) else None
            if not isinstance(batch, list):
                break
            topics.extend(t for t in batch if isinstance(t, dict))
            if len(batch) < page_size:
                break
        return topics

    def get_pro_schedules(self) -> dict[str, Any]:
        """NFL teams with bye weeks and per-week games (league-independent)."""
        url = f"{BASE}/seasons/{self.settings.season}"
        data = self._request(
            url,
            [("view", "proTeamSchedules_wl")],
            {"Accept": "application/json"},
            not_found=f"the season {self.settings.season} pro schedules. Check ESPN_SEASON",
        )
        if not isinstance(data, dict):
            raise EspnError("Unexpected pro schedules response from ESPN (not an object).")
        return data

    def get_players_index(self) -> list[dict[str, Any]]:
        """Active players for the season (league-independent); ~2.6k entries."""
        url = f"{BASE}/seasons/{self.settings.season}/players"
        headers = {
            "Accept": "application/json",
            "X-Fantasy-Filter": json.dumps({"filterActive": {"value": True}}),
        }
        data = self._request(
            url,
            [("scoringPeriodId", "0"), ("view", "players_wl")],
            headers,
            not_found=f"the season {self.settings.season} player index. Check ESPN_SEASON",
        )
        if not isinstance(data, list):
            raise EspnError("Unexpected players index response from ESPN (not a list).")
        return data

    def find_my_team_id(self, league: dict[str, Any] | None = None) -> int:
        """Return the configured team id, or the team whose owners include our SWID.

        ``league`` may be passed to reuse an already-fetched ``mTeam`` payload.
        """
        if self.settings.team_id is not None:
            teams = (league or {}).get("teams") or []
            if teams and not any(t.get("id") == self.settings.team_id for t in teams):
                raise EspnError(
                    f"The saved team id {self.settings.team_id} isn't in this league. "
                    "Run fantasy_setup to update the league settings."
                )
            return self.settings.team_id

        if league is None:
            league = self.get("mTeam")

        swid = self.settings.swid.lower()
        for team in league.get("teams", []):
            owners = [o.lower() for o in team.get("owners", [])]
            if swid in owners:
                return int(team["id"])

        if not any(t.get("owners") for t in league.get("teams", [])):
            raise EspnError(
                "ESPN response has no team owner data (the mTeam view was not requested), "
                "so the user's team can't be identified from ESPN_SWID."
            )

        raise EspnError(
            f"No team in league {self.settings.league_id} is owned by the configured "
            "ESPN_SWID. Check ESPN_SWID or set ESPN_TEAM_ID explicitly."
        )

    def _request(
        self, url: str, params: list[tuple[str, str]], headers: dict[str, str], *, not_found: str
    ) -> Any:
        """GET ``url`` through the hardened transport; ``not_found`` says what a 404 means here."""
        try:
            return http.get_json(url, params, headers, cookies=self._cookies)
        except http.NotJsonError as e:
            raise EspnAuthError(
                "ESPN returned a non-JSON response (likely a login page). "
                "Your espn_s2/SWID cookies are probably expired."
            ) from e
        except http.HttpStatusError as e:
            status = e.status
            if status in (401, 403):
                raise EspnAuthError(
                    f"ESPN returned {status}. Your espn_s2/SWID cookies are missing, "
                    "invalid, or expired — refresh them from your browser."
                ) from e
            if status == 404:
                raise EspnNotFoundError(f"ESPN returned 404 for {not_found}.") from e
            raise EspnError(f"ESPN returned HTTP {status}: {e.body}") from e
        except http.HttpError as e:
            raise EspnError(str(e)) from e
