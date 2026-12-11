"""Shape ESPN fantasy payloads into compact tool results, split by feature."""

from espn_mcp.shapes.common import (  # noqa: F401
    ACTUAL_SOURCE_ID,
    BENCH_SLOT,
    HEADSHOT_URL,
    IR_SLOT,
    PROJECTION_SOURCE_ID,
    SEASON_PERIOD,
    TEAM_LOGO_URL,
    _find_team,
    _num,
    _owner_name,
    _projected_points,
    _round,
    _stat,
    team_by_id,
)
from espn_mcp.shapes.league import (  # noqa: F401
    DST_POSITION_ID,
    _epoch_ms_date,
    _per_point,
    _scoring_rules,
    _scoring_summary,
    _standings_row,
    _streak,
    _unlimited_to_none,
    shape_league_settings,
    shape_standings,
)
from espn_mcp.shapes.matchup import (  # noqa: F401
    _matchup_status,
    _shape_matchup_player,
    _shape_side,
    _side_score,
    scoring_period_for_matchup,
    shape_matchup,
)
from espn_mcp.shapes.players import (  # noqa: F401
    GAMES_PLAYED_STAT,
    _NON_STARTING_SLOTS,
    _game_log,
    _games_played,
    season_line,
    _weekly_actual_entries,
    _weekly_actuals,
    headshot_url,
    shape_comparison,
    shape_free_agent,
    shape_player_card,
)
from espn_mcp.shapes.projections import (  # noqa: F401
    _lineup_row,
    _projection_for,
    shape_projections,
)
from espn_mcp.shapes.team import (  # noqa: F401
    _describe_team,
    _shape_player,
    _slot_sort_key,
    find_matchup,
    find_team_by_name,
    shape_team,
    shape_whoami,
)
from espn_mcp.shapes.transactions import (  # noqa: F401
    TRADE_STATUS_BY_TYPE,
    TRANSACTION_TYPE_LABELS,
    _is_lineup_only,
    _item_display_name,
    _lineup_summary,
    _normalize_transaction_type_status,
    _shape_transaction,
    _shape_transaction_item,
    _trade_summary,
    _transaction_matches_team,
    _transaction_slot_name,
    _transaction_summary,
    _transaction_team_name,
    shape_transactions,
    matching_transactions,
    merge_trades,
    drop_resolved_pending,
)
