"""Fixed catalog of supported public ESPN leagues.

Tool arguments never become URL paths directly: a user/model-supplied league name is
looked up here, and only the (sport, league) slugs stored below are ever used to build a
URL. Adding a league is a one-line change.
"""

from __future__ import annotations

from dataclasses import dataclass


class CatalogError(ValueError):
    """Unknown league name."""


@dataclass(frozen=True)
class League:
    key: str
    name: str
    sport: str
    slug: str
    college: bool = False


_LEAGUES = (
    League("nfl", "NFL", "football", "nfl"),
    League("college-football", "NCAA Football (FBS)", "football", "college-football", college=True),
    League("nba", "NBA", "basketball", "nba"),
    League("wnba", "WNBA", "basketball", "wnba"),
    League("mens-college-basketball", "NCAA Men's Basketball", "basketball", "mens-college-basketball", college=True),
    League("womens-college-basketball", "NCAA Women's Basketball", "basketball", "womens-college-basketball", college=True),
    League("mlb", "MLB", "baseball", "mlb"),
    League("nhl", "NHL", "hockey", "nhl"),
    League("mls", "MLS", "soccer", "usa.1"),
    League("premier-league", "English Premier League", "soccer", "eng.1"),
    League("la-liga", "La Liga", "soccer", "esp.1"),
    League("bundesliga", "Bundesliga", "soccer", "ger.1"),
    League("serie-a", "Serie A", "soccer", "ita.1"),
    League("champions-league", "UEFA Champions League", "soccer", "uefa.champions"),
)

LEAGUES: dict[str, League] = {lg.key: lg for lg in _LEAGUES}

_ALIASES = {
    "ncaaf": "college-football", "cfb": "college-football",
    "ncaam": "mens-college-basketball", "mcb": "mens-college-basketball", "mens-ncaa-basketball": "mens-college-basketball",
    "ncaaw": "womens-college-basketball", "wcb": "womens-college-basketball",
    "epl": "premier-league", "ucl": "champions-league",
}


def resolve_league(name: str) -> League:
    key = str(name or "").strip().lower().replace("_", "-").replace(" ", "-")
    key = _ALIASES.get(key, key)
    try:
        return LEAGUES[key]
    except KeyError:
        raise CatalogError(
            f"Unknown league {name!r}. Supported: {', '.join(sorted(LEAGUES))} "
            f"(aliases: {', '.join(sorted(_ALIASES))})."
        ) from None
