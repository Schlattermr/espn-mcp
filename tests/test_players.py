import pytest

from espn_mcp.espn import EspnError
from espn_mcp.players import is_id_like, needs_index, resolve_player, resolve_players


def test_exact_match(players_index):
    assert resolve_player("Jonathan Taylor", players_index) == 4242335


def test_casefold_and_punctuation_insensitive(players_index):
    assert resolve_player("a.j. brown", players_index) == 1001
    assert resolve_player("  AJ   BROWN ", players_index) == 1001


def test_unique_substring(players_index):
    assert resolve_player("kraft", players_index) == 4572680


def test_ambiguous_substring_lists_candidates_by_ownership(players_index):
    with pytest.raises(EspnError) as exc:
        resolve_player("tucker", players_index)
    msg = str(exc.value)
    assert "Tucker Kraft (TE, GB, id 4572680)" in msg
    assert "Justin Tucker (K, BAL, id 15683)" in msg
    assert "Tre Tucker (WR, LV, id 4362628)" in msg
    assert msg.index("Tucker Kraft") < msg.index("Justin Tucker") < msg.index("Tre Tucker")
    assert "player_id" in msg


def test_duplicate_exact_names_are_ambiguous(players_index):
    with pytest.raises(EspnError, match="id 2001") as exc:
        resolve_player("Sam Smith", players_index)
    assert "id 2002" in str(exc.value)


def test_no_match(players_index):
    with pytest.raises(EspnError, match="No active player matches 'Nobody Real'"):
        resolve_player("Nobody Real", players_index)


@pytest.mark.parametrize("blank", ["", "   ", ". '"])
def test_blank_name_is_rejected(players_index, blank):
    with pytest.raises(EspnError, match="name is required"):
        resolve_player(blank, players_index)


def test_resolve_players_mixed_inputs_preserve_order_and_collect_errors(players_index):
    ids, unresolved = resolve_players(["kraft", 4242335, "tucker", "Nobody Real", "4242335", "A.J. Brown"], players_index)
    assert ids == [4572680, 4242335, 1001]           # duplicates dropped, order kept
    assert [u["input"] for u in unresolved] == ["tucker", "Nobody Real"]
    assert "id 4572680" in unresolved[0]["error"]
    assert "No active player matches" in unresolved[1]["error"]


def test_resolve_players_empty_and_blank():
    ids, unresolved = resolve_players(["", " "], [])
    assert ids == [] and len(unresolved) == 2


def test_entry_without_name_does_not_crash(players_index):
    players_index.append({"id": 3001, "defaultPositionId": 2, "proTeamId": 11})
    players_index.append({"id": 3002, "fullName": "Sam Smithers", "defaultPositionId": 2, "proTeamId": 11})
    assert resolve_player("Jonathan Taylor", players_index) == 4242335
    with pytest.raises(EspnError) as exc:
        resolve_player("smith", players_index)
    assert "Sam Smithers" in str(exc.value)
    assert "None" not in str(exc.value)


def test_negative_dst_ids_and_index_need():
    assert is_id_like(-16033) and is_id_like("-16033") and not is_id_like("Ravens D/ST")
    ids, unresolved = resolve_players(["-16033", 4242335], [])
    assert ids == [-16033, 4242335] and unresolved == []
    assert needs_index(["-16033", 4242335]) is False
    assert needs_index(["-16033", "taylor"]) is True


def test_same_name_defensive_player_does_not_block_the_fantasy_player():
    index = [
        {"id": 1, "fullName": "Justin Jefferson", "defaultPositionId": 11, "proTeamId": 5},  # LB
        {"id": 2, "fullName": "Justin Jefferson", "defaultPositionId": 3, "proTeamId": 16},  # WR
    ]
    assert resolve_player("Justin Jefferson", index) == 2


def test_two_fantasy_players_with_one_name_still_ask():
    index = [
        {"id": 1, "fullName": "Mike Williams", "defaultPositionId": 3},
        {"id": 2, "fullName": "Mike Williams", "defaultPositionId": 3},
    ]
    with pytest.raises(EspnError, match="matches 2 players"):
        resolve_player("Mike Williams", index)


def test_misspelled_name_suggests_close_matches_with_ids():
    index = [
        {"id": 7, "fullName": "Tetairoa McMillan", "defaultPositionId": 3, "proTeamId": 29},
        {"id": 8, "fullName": "Travis Kelce", "defaultPositionId": 4, "proTeamId": 12},
    ]
    ids_, unresolved = resolve_players(["Tetaiora McMilan", 8], index)
    assert ids_ == [8]
    assert unresolved[0]["candidates"][0]["player_id"] == 7
    assert "Did you mean" in unresolved[0]["error"]
