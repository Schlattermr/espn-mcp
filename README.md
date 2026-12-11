# espn-mcp

A **read-only, safety-first** MCP server that gives Claude ESPN data:

- **Public sports data — no login, any sport:** live scores, box scores, schedules,
  standings, news, polls (AP/Coaches), and **March Madness** brackets for NFL, NBA, WNBA,
  MLB, NHL, college football/basketball (men's and women's), MLS and major soccer leagues.
- **Your private ESPN fantasy football league:** roster, matchup, free agents, projections,
  standings, transactions, player profiles.

Nothing in this server can change anything on ESPN, and credentials are only needed
(and only ever used) for the fantasy tools. See [SECURITY.md](SECURITY.md) for the threat
model and exactly what is enforced.

> Forked from [jolfr/fantasy-football-mcp](https://github.com/jolfr/fantasy-football-mcp)
> (GPL-2.0). Tool names changed: fantasy tools are now `fantasy_*`, public tools `espn_*`.

## Install in Claude Desktop

1. Download `espn-mcp.mcpb` (under **Assets**) from the
   [latest release](https://github.com/schlattermr/espn-mcp/releases/latest).
2. Double-click the file (or in Claude Desktop: **Settings → Extensions →
   Advanced settings → Install Extension…** and pick it).
3. Claude Desktop will warn that the extension isn't signed by Anthropic —
   that's expected for this project; choose Install.
4. Skip the settings form (leave it empty and click Save) — you'll do setup in chat.
5. For public scores/brackets you're done — just ask. For your fantasy league, start a chat and say **set up my fantasy league**. A card walks you
   through copying two cookies from your browser and your league ID, then
   tests the connection.
6. Ask "who's playing in the Sweet 16?" or "how's my fantasy team doing?"

The first launch takes a minute while Claude Desktop downloads Python and the
server's dependencies. Nothing else needs to be installed.

## Get your ESPN cookies and league ID

ESPN has no public API, so the server signs in with the same two cookies
your browser uses. They are private — do not share them.

### Chrome (or Edge, Brave)

1. Go to [fantasy.espn.com](https://fantasy.espn.com/football/) and make sure
   you're logged in.
2. Open DevTools: right-click anywhere on the page and choose **Inspect**,
   or press `Cmd+Option+I` (Mac) / `F12` or `Ctrl+Shift+I` (Windows).
3. Click the **Application** tab. In the left sidebar, under **Storage**,
   expand **Cookies** and click `https://fantasy.espn.com`.
4. Find the rows named `espn_s2` and `SWID`. Click a row, then copy its
   **Value** from the box below the table. Leave **Show URL-decoded**
   unchecked — the decoded value won't work. Paste each into the matching
   box in the setup card (or the settings form), keeping the curly braces
   on `SWID`.

### Safari (Mac)

1. Enable the Develop menu once: **Safari → Settings → Advanced → Show
   features for web developers**.
2. Go to [fantasy.espn.com](https://fantasy.espn.com/football/), logged in.
3. **Develop → Show Web Inspector**, then the **Storage** tab → **Cookies**
   → `fantasy.espn.com`.
4. Click the `espn_s2` row and copy its **Value**; then do the same for
   `SWID`.

### League ID

Open your league on fantasy.espn.com. The number after `leagueId=` in the
address bar is your League ID.

### Where your cookies are stored

When you use the in-chat setup card, the cookies go from the card straight to this server (never
through the model) and are verified against ESPN **before** anything is saved. They are then stored in
your operating system's credential vault — macOS Keychain, Windows Credential Locker, or a Linux
Secret Service (GNOME Keyring / KWallet) — and only non-secret settings (league ID, season) go in the
config file. macOS may ask you to allow access to the keychain the first time.

If your machine has no usable keychain (for example a headless Linux box), the cookies are saved in an
owner-only config file instead, and the card tells you which one was used. Existing plaintext installs
are migrated into the keychain automatically on the next launch (only after the keychain copy has been
read back and verified).

Advanced: set `ESPN_MCP_STORAGE=file` to never touch the keychain, or `ESPN_MCP_STORAGE=keychain` to
refuse any fallback. Two maintenance commands (they never print your cookies):

```bash
uv run espn-mcp status               # where the cookies are stored
uv run espn-mcp forget-credentials   # delete them from the keychain and the file
```

You can also enter them in **Settings → Extensions → ESPN Sports & Fantasy** instead; Claude Desktop keeps
those in your keychain too. Values saved from the chat card take precedence over the settings form.

### When cookies expire

ESPN cookies expire every few weeks. When they do, tools fail with a message
mentioning "cookies". Say **update my ESPN cookies** and fill in the card
again (or update the settings form if you used that).

### Optional settings

- **Season (optional)** — defaults to the current calendar year. Set it
  explicitly from January to July if you want to keep looking at last season.
- **Team ID (optional)** — normally auto-detected from your SWID. Set it only
  if the server reports it can't find your team; it's the `teamId=` number in
  your team's URL.
- **Keep out of flex (optional)** — positions your league doesn't allow in FLEX
  or OP slots, comma-separated (e.g. `QB`). Lineup suggestions follow it. Other
  MCP clients can set the `ESPN_KEEP_OUT_OF_FLEX` environment variable instead.

## Use with Claude Code or other MCP clients

Install [uv](https://docs.astral.sh/uv/) (Python 3.12+), then:

```bash
git clone https://github.com/schlattermr/espn-mcp espn-mcp
cd espn-mcp
cp .env.example .env   # fill in the same values as above
uv sync
```

`.mcp.json` in this repo registers the server automatically when you run
`claude` here. For other projects or clients, add:

```json
{"mcpServers": {"espn": {"command": "uv",
  "args": ["run", "--directory", "/path/to/espn-mcp", "espn-mcp"]}}}
```

If you also use Claude Desktop, values saved from the in-chat setup card
(non-secret settings only, e.g. `~/Library/Application Support/espn-mcp/config.json` on macOS,
`~/.config/espn-mcp/config.json` on Linux, `%LOCALAPPDATA%\espn-mcp\config.json`
on Windows) take precedence over `.env`.

## Tools

### Public (no credentials) — `espn_*`

Every tool takes a `league` key (see `espn_list_leagues`): `nfl`, `college-football`,
`nba`, `wnba`, `mens-college-basketball`, `womens-college-basketball`, `mlb`, `nhl`, `mls`,
`premier-league`, `la-liga`, `bundesliga`, `serie-a`, `champions-league` (aliases such as
`ncaam`, `ncaaw`, `cfb`, `epl` work too).

- `espn_list_leagues` — supported leagues.
- `espn_scoreboard` — games and scores for a day (`YYYYMMDD`; ESPN rejects ranges), optional
  ESPN group (e.g. 100 = NCAA tournament).
- `espn_game` — one game: score, team stats, statistical leaders, scoring plays.
- `espn_standings` — standings by conference (or by division with `divisions: true`), best first.
- `espn_teams` / `espn_team` / `espn_team_schedule` — team directory, overview, schedule/results (`limit` for the last N results, `upcoming_only` for the next games).
- `espn_news` — recent headlines.
- `espn_rankings` — AP Top 25 / Coaches Poll and similar (college leagues).
- `espn_bracket_analysis` — **bracket research (read-only, never picks for you)**: every prior
  tournament since 2009 (men) / 2003 (women) boiled down to upset rates by round, per-seed win
  rates, seed-vs-seed matchup records, champions and Final Four seeds, plus this season's field with
  records and season averages. Takes ~15 s on first run (results are cached).
- `espn_team_stats` — a team's season averages (points, shooting %, rebounds, assists, ...).
- `espn_ncaa_tournament` — **March Madness**: every game of the men's or women's tournament
  for a season, grouped by round and region, with seeds, scores and status.

### Private fantasy football — `fantasy_*` (needs your ESPN cookies)

- `fantasy_whoami` — confirms auth; returns league name, season, your team.
- `fantasy_setup` — shows the in-chat setup card (the card saves your cookies itself; the
  saving tool is hidden from the model).
- `fantasy_get_league_settings` — scoring rules, lineup slots, position limits, playoff format, waiver and trade rules.
- `fantasy_get_standings` — rank, record, points, streak, ESPN projected finish, waiver priority, playoff clinch status.
- `fantasy_get_my_team` — your record, points, and roster with lineup slots.
- `fantasy_get_team` — any other team's roster by id, name, or abbreviation.
- `fantasy_get_matchup` — head-to-head for the current (or any) week with per-player points.
- `fantasy_get_projections` — projections for your roster plus a suggested optimal lineup and the start/sit changes. Players whose game is over count their actual points, players whose game has started stay where they are, and `keep_out_of_flex` (e.g. `["QB"]`, or the "Keep out of flex" setting) honors league rules ESPN doesn't enforce.
- `fantasy_get_free_agents` — available players by position, sorted by % rostered or projection.
- `fantasy_get_transactions` — the season's adds, drops, trades and waiver claims, newest first: one row per trade with its outcome, and pending claims shown until they run.
- `fantasy_analyze_roster` — **trend analysis**: every player on your roster with season avg, median,
  floor/ceiling, last-3/last-5 form, hot/cold and boom/bust signals, year-over-year change vs last
  season, ESPN's weekly projection, and bench-vs-starter swap suggestions.
- `fantasy_find_upgrades` — free agents/waivers who would improve on your weakest player at their
  position (the best few at every position are checked; downgrades are left out), with pickup status.
- `fantasy_trade_targets` — mutually beneficial 1-for-1 trade ideas from league-wide positional needs
  and surplus (ranked by projected outlook, not market value; a FLEX starter is never "surplus"; no
  ideas once the league's trade deadline has passed).
- `fantasy_get_player` — one player's full profile (interactive card in clients that support MCP Apps).
- `fantasy_compare_players` — 2–6 players side by side.

Nothing here can change your team or any ESPN account; it is read-only.

### Not (yet) supported

Other fantasy sports (basketball/baseball/hockey use the same ESPN API family but different
position/slot tables) and your personal Tournament Challenge bracket picks (a separate,
authenticated ESPN API). Public March Madness results and seeds are covered by
`espn_ncaa_tournament`.

## Security at a glance

- GET-only, https-only, exact-hostname allowlist; no tool accepts a URL or host.
- Cookies are sent only to ESPN's fantasy API host, never followed across redirects, never cached, and scrubbed from errors.
- Cookies entered in the setup card go card → server, never through the model.
- ESPN-supplied text (team names, headlines, outlooks) is sanitized (invisible/control characters removed, length capped) and flagged to the model as untrusted data.
- Response size caps, timeouts, rate limiting and short-lived caching protect both you and ESPN.

## Develop

```bash
uv sync
uv run pytest
```

Build a local extension bundle to test in Claude Desktop:

```bash
npx -y @anthropic-ai/mcpb@2.1.2 pack . espn-mcp.mcpb
```

## Release

1. Bump `version` in both `pyproject.toml` and `manifest.json` (they must
   match — `tests/test_manifest.py` checks this).
2. Commit, then `git tag vX.Y.Z && git push origin main --tags`.
3. The `Release` workflow tests, packs, and attaches `espn-mcp.mcpb` to a
   GitHub Release for the tag.
