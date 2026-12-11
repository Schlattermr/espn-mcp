import pytest

from espn_mcp.filters import (
    MAX_LIMIT,
    PROJECTION_POOL,
    FilterError,
    POSITION_SLOTS,
    SORTS,
    free_agent_filter,
    normalize_position,
    player_card_filter,
    player_ids_filter,
    sort_by_projection,
)

STATUS = {"value": ["FREEAGENT", "WAIVERS"]}


def test_default_filter_sorts_by_percent_owned_with_no_position():
    out = free_agent_filter(season=2026, position=None, limit=10, sort="owned")
    assert out == {
        "players": {
            "filterStatus": STATUS,
            "limit": 10,
            "sortPercOwned": {"sortPriority": 1, "sortAsc": False},
        }
    }


def test_position_is_case_insensitive_and_maps_to_slot():
    out = free_agent_filter(season=2026, position="rb", limit=5, sort="owned")
    assert out["players"]["filterSlotIds"] == {"value": [2]}
    assert out["players"]["limit"] == 5


def test_defense_position_maps_to_slot_16():
    out = free_agent_filter(season=2026, position="D_ST", limit=5, sort="owned")
    assert out["players"]["filterSlotIds"] == {"value": [16]}


def test_defense_accepts_slash_spelling_from_other_tools():
    out = free_agent_filter(season=2026, position="d/st", limit=5, sort="owned")
    assert out["players"]["filterSlotIds"] == {"value": [16]}


def test_projected_sort_pulls_the_most_rostered_pool():
    out = free_agent_filter(season=2026, position=None, limit=10, sort="projected")
    assert out["players"]["limit"] == PROJECTION_POOL
    assert out["players"]["sortPercOwned"] == {"sortPriority": 1, "sortAsc": False}
    assert "sortAppliedStatTotal" not in out["players"]


def test_sort_by_projection_orders_highest_first_and_missing_last():
    def e(pid, proj):
        stats = [] if proj is None else [{"seasonId": 2026, "statSourceId": 1, "scoringPeriodId": 0, "appliedTotal": proj}]
        return {"id": pid, "player": {"stats": stats}}
    ordered = sort_by_projection([e(1, 80.0), e(2, None), e(3, 230.0), e(4, 120.5)], 2026)
    assert [x["id"] for x in ordered] == [3, 4, 1, 2]


def test_invalid_position_lists_valid_values():
    with pytest.raises(FilterError, match="position must be one of") as exc:
        free_agent_filter(season=2026, position="FLEX", limit=10, sort="owned")
    for name in POSITION_SLOTS:
        assert name in str(exc.value)
    assert "FLEX" in str(exc.value)


def test_invalid_sort_lists_valid_values():
    with pytest.raises(FilterError, match="sort must be one of") as exc:
        free_agent_filter(season=2026, position=None, limit=10, sort="points")
    for name in SORTS:
        assert name in str(exc.value)


@pytest.mark.parametrize("limit", [0, MAX_LIMIT + 1, -3])
def test_limit_out_of_range(limit):
    with pytest.raises(FilterError, match=f"limit must be between 1 and {MAX_LIMIT}"):
        free_agent_filter(season=2026, position=None, limit=limit, sort="owned")


def test_each_call_returns_independent_dicts():
    a = free_agent_filter(season=2026, position=None, limit=10, sort="owned")
    b = free_agent_filter(season=2026, position=None, limit=10, sort="owned")
    a["players"]["filterStatus"]["value"].append("ONTEAM")
    assert b["players"]["filterStatus"]["value"] == ["FREEAGENT", "WAIVERS"]


@pytest.mark.parametrize("limit", [1, MAX_LIMIT])
def test_limit_boundaries_are_valid(limit):
    out = free_agent_filter(season=2026, position=None, limit=limit, sort="owned")
    assert out["players"]["limit"] == limit


@pytest.mark.parametrize("raw, expected", [("rb", "RB"), ("d/st", "D_ST"), ("D_ST", "D_ST")])
def test_normalize_position(raw, expected):
    assert normalize_position(raw) == expected


def test_player_card_filter_requests_totals_and_all_weekly_projections():
    out = player_card_filter(4242335, season=2026)
    players = out["players"]
    assert players["filterIds"] == {"value": [4242335]}
    top = players["filterStatsForTopScoringPeriodIds"]
    assert top["value"] == 40  # reaches all of last season
    assert top["additionalValue"][:3] == ["002026", "102026", "002025"]
    assert top["additionalValue"][3:] == [f"112026{w}" for w in range(1, 19)]
    assert len(top["additionalValue"]) == 21
    assert set(players) == {"filterIds", "filterStatsForTopScoringPeriodIds"}


def test_player_card_filter_accepts_a_list_of_ids():
    out = player_card_filter([4242335, 4361370], season=2026)
    assert out["players"]["filterIds"] == {"value": [4242335, 4361370]}
    assert player_card_filter(4242335, season=2026)["players"]["filterIds"] == {"value": [4242335]}


def test_player_ids_filter():
    out = player_ids_filter([3, 1, 2])
    assert out == {"players": {"filterIds": {"value": [3, 1, 2]}}}
    out["players"]["filterIds"]["value"].append(9)
    assert player_ids_filter([3, 1, 2])["players"]["filterIds"]["value"] == [3, 1, 2]


def test_dst_aliases_normalize():
    from espn_mcp.filters import normalize_position

    for raw in ("D/ST", "d_st", "DST", "def", " Dst "):
        assert normalize_position(raw) == "D_ST"
    assert normalize_position("rb") == "RB"


def test_free_agent_filter_reports_every_bad_argument():
    import pytest
    from espn_mcp.filters import FilterError, free_agent_filter

    with pytest.raises(FilterError) as e:
        free_agent_filter(season=2026, position="XX", limit=10, sort="bogus")
    assert "sort must be" in str(e.value) and "position must be" in str(e.value)
