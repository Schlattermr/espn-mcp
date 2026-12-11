import json
from pathlib import Path

import pytest

from espn_mcp.config import Settings

FIXTURES = Path(__file__).parent / "fixtures"

LEAGUE_URL = (
    "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl"
    "/seasons/2026/segments/0/leagues/4242"
)

ACTIVITY_URL = LEAGUE_URL + "/communication/"

PLAYERS_URL = "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/2026/players"

SEASON_URL = "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/2026"


@pytest.fixture
def settings() -> Settings:
    return Settings(
        espn_s2="s2-cookie",
        swid="{ABCDEF12-3456-7890-ABCD-EF1234567890}",
        league_id=4242,
        season=2026,
        team_id=None,
    )


@pytest.fixture
def league_json() -> dict:
    return json.loads((FIXTURES / "mteam_mroster.json").read_text())


@pytest.fixture
def matchup_json() -> dict:
    return json.loads((FIXTURES / "matchup.json").read_text())


@pytest.fixture
def free_agents_json() -> dict:
    return json.loads((FIXTURES / "free_agents.json").read_text())


@pytest.fixture
def players_index() -> list:
    return json.loads((FIXTURES / "players_index.json").read_text())


@pytest.fixture
def player_card_json() -> dict:
    return json.loads((FIXTURES / "player_card.json").read_text())


@pytest.fixture
def league_settings_json() -> dict:
    return json.loads((FIXTURES / "league_settings.json").read_text())


@pytest.fixture
def roster_settings_json() -> dict:
    return json.loads((FIXTURES / "roster_settings.json").read_text())


@pytest.fixture
def projections_json() -> dict:
    return json.loads((FIXTURES / "projections.json").read_text())


@pytest.fixture
def pro_schedules_json() -> dict:
    return json.loads((FIXTURES / "pro_schedules.json").read_text())


@pytest.fixture
def standings_json() -> dict:
    return json.loads((FIXTURES / "standings.json").read_text())


@pytest.fixture
def compare_json() -> dict:
    return json.loads((FIXTURES / "compare.json").read_text())


@pytest.fixture
def transactions_json() -> dict:
    return json.loads((FIXTURES / "transactions.json").read_text())


@pytest.fixture(autouse=True)
def isolated_config_path(tmp_path, monkeypatch):
    """Every test gets its own settings file; never read or write the developer's real one."""
    from espn_mcp import settings_store

    monkeypatch.setattr(settings_store, "user_config_dir", lambda *a, **k: str(tmp_path / "espn-mcp"))
    return tmp_path / "espn-mcp" / "config.json"


@pytest.fixture(autouse=True)
def _fresh_http_and_secrets():
    """No cache, rate limit, or remembered secrets leaking between tests."""
    from espn_mcp import http, safety

    http.reset_for_tests()
    safety.clear_secrets_for_tests()
    yield
    http.reset_for_tests()
    safety.clear_secrets_for_tests()


@pytest.fixture(autouse=True)
def _no_real_sleep(monkeypatch):
    from espn_mcp import http

    monkeypatch.setattr(http, "_sleep", lambda _s: None)


class MemoryKeyring(__import__("keyring.backend", fromlist=["KeyringBackend"]).KeyringBackend):
    """In-memory credential store so tests never touch a real OS keychain."""

    priority = 1

    def __init__(self):
        super().__init__()
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        from keyring.errors import PasswordDeleteError

        if (service, username) not in self.store:
            raise PasswordDeleteError("not found")
        del self.store[(service, username)]


@pytest.fixture(autouse=True)
def memory_keyring(monkeypatch):
    import keyring

    monkeypatch.delenv("ESPN_MCP_STORAGE", raising=False)
    previous = keyring.get_keyring()
    backend = MemoryKeyring()
    keyring.set_keyring(backend)
    yield backend
    keyring.set_keyring(previous)
