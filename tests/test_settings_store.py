import json
import os
import stat
import sys

import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.backends import fail

from espn_mcp import server, settings_store
from tests.conftest import MemoryKeyring

SECRETS = {"ESPN_S2": "s2-cookie-value", "ESPN_SWID": "{AAAA-BBBB}"}


def file_json(path):
    return json.loads(path.read_text())


def kr(memory_keyring, key):
    return memory_keyring.store.get((settings_store.SERVICE, key))


# --- keychain is the default home for secrets --------------------------------------------------


def test_load_missing_file_is_empty(isolated_config_path):
    assert settings_store.load() == {}


def test_secrets_go_to_keychain_and_never_to_the_file(isolated_config_path, memory_keyring):
    res = settings_store.save({**SECRETS, "ESPN_LEAGUE_ID": "42"})
    assert res.storage == "keychain" and res.path == isolated_config_path
    assert kr(memory_keyring, "ESPN_S2") == SECRETS["ESPN_S2"] and kr(memory_keyring, "ESPN_SWID") == SECRETS["ESPN_SWID"]
    assert file_json(isolated_config_path) == {"ESPN_LEAGUE_ID": "42"}
    assert SECRETS["ESPN_S2"] not in isolated_config_path.read_text()
    assert settings_store.load() == {**SECRETS, "ESPN_LEAGUE_ID": "42"}


def test_non_secret_only_save_reports_none_and_leaves_keychain_alone(isolated_config_path, memory_keyring):
    res = settings_store.save({"ESPN_SEASON": "2025"})
    assert res.storage == "none" and memory_keyring.store == {}
    assert settings_store.load() == {"ESPN_SEASON": "2025"}


def test_save_drops_unknown_and_empty_values(isolated_config_path):
    settings_store.save({"ESPN_S2": "abc", "ESPN_SWID": "", "ESPN_TEAM_ID": None, "OTHER": "x"})
    assert settings_store.load() == {"ESPN_S2": "abc"}


def test_save_merges_over_previous_values(isolated_config_path):
    settings_store.save({"ESPN_S2": "old", "ESPN_SEASON": "2025"})
    settings_store.save({"ESPN_S2": "new"})
    assert settings_store.load() == {"ESPN_S2": "new", "ESPN_SEASON": "2025"}


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_config_file_is_owner_only(isolated_config_path):
    settings_store.save({"ESPN_LEAGUE_ID": "1"})
    assert stat.S_IMODE(os.stat(isolated_config_path).st_mode) == 0o600


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_save_tightens_a_pre_existing_loose_file(isolated_config_path):
    isolated_config_path.parent.mkdir(parents=True)
    isolated_config_path.write_text("{}")
    os.chmod(isolated_config_path, 0o644)
    settings_store.save({"ESPN_LEAGUE_ID": "1"})
    assert stat.S_IMODE(os.stat(isolated_config_path).st_mode) == 0o600


# --- fallback when there is no usable keychain -------------------------------------------------


class RaisingKeyring(KeyringBackend):
    priority = 1

    def get_password(self, service, username):
        raise RuntimeError("secret-service exploded: " + SECRETS["ESPN_S2"])

    set_password = delete_password = lambda self, *a: (_ for _ in ()).throw(RuntimeError("boom " + SECRETS["ESPN_S2"]))


class NullKeyring(KeyringBackend):
    """Accepts writes and silently forgets them (what keyring's null backend does)."""

    priority = 1
    get_password = lambda self, s, u: None
    set_password = lambda self, s, u, p: None
    delete_password = lambda self, s, u: None


class CorruptingKeyring(MemoryKeyring):
    def set_password(self, service, username, password):
        super().set_password(service, username, password + "-mangled")


class FailsOnSecondKey(MemoryKeyring):
    def set_password(self, service, username, password):
        if username == "ESPN_SWID":
            raise RuntimeError("quota")
        super().set_password(service, username, password)


@pytest.mark.parametrize("backend", [fail.Keyring, RaisingKeyring, NullKeyring, CorruptingKeyring])
def test_unusable_keychain_falls_back_to_owner_only_file(isolated_config_path, backend):
    keyring.set_keyring(backend())
    res = settings_store.save({**SECRETS, "ESPN_LEAGUE_ID": "42"})
    assert res.storage == "file"
    assert file_json(isolated_config_path) == {**SECRETS, "ESPN_LEAGUE_ID": "42"}
    assert settings_store.load() == {**SECRETS, "ESPN_LEAGUE_ID": "42"}
    if sys.platform != "win32":
        assert stat.S_IMODE(os.stat(isolated_config_path).st_mode) == 0o600


def test_backend_errors_never_leak_secrets_into_exceptions_or_status(isolated_config_path):
    keyring.set_keyring(RaisingKeyring())
    settings_store.save(SECRETS)  # must not raise
    status = json.dumps(settings_store.storage_status())
    assert SECRETS["ESPN_S2"] not in status


def test_partial_keychain_failure_stores_both_in_file_and_cleans_the_keychain(isolated_config_path):
    backend = FailsOnSecondKey()
    keyring.set_keyring(backend)
    res = settings_store.save(SECRETS)
    assert res.storage == "file" and backend.store == {}
    assert settings_store.load() == SECRETS


def test_forced_file_mode_never_touches_the_keychain(isolated_config_path, memory_keyring, monkeypatch):
    monkeypatch.setenv("ESPN_MCP_STORAGE", "file")
    memory_keyring.store[(settings_store.SERVICE, "ESPN_S2")] = "stale-keychain-value"
    assert settings_store.save(SECRETS).storage == "file"
    assert settings_store.load()["ESPN_S2"] == SECRETS["ESPN_S2"]
    assert memory_keyring.store == {(settings_store.SERVICE, "ESPN_S2"): "stale-keychain-value"}


def test_strict_keychain_mode_refuses_to_fall_back(isolated_config_path, monkeypatch):
    monkeypatch.setenv("ESPN_MCP_STORAGE", "keychain")
    keyring.set_keyring(fail.Keyring())
    with pytest.raises(settings_store.StorageError):
        settings_store.save({**SECRETS, "ESPN_LEAGUE_ID": "42"})
    assert not isolated_config_path.exists()


def test_strict_mode_rolls_back_a_half_saved_pair(isolated_config_path, monkeypatch):
    monkeypatch.setenv("ESPN_MCP_STORAGE", "keychain")
    backend = FailsOnSecondKey()
    keyring.set_keyring(backend)
    with pytest.raises(settings_store.StorageError):
        settings_store.save(SECRETS)
    assert backend.store == {}


def test_invalid_storage_mode_value_means_auto(isolated_config_path, monkeypatch):
    monkeypatch.setenv("ESPN_MCP_STORAGE", "nonsense")
    assert settings_store.save(SECRETS).storage == "keychain"


# --- migration of old plaintext installs -------------------------------------------------------


def write_legacy(path, **extra):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**SECRETS, "ESPN_LEAGUE_ID": "42", **extra}))


def test_legacy_secrets_move_to_keychain_on_first_load(isolated_config_path, memory_keyring):
    write_legacy(isolated_config_path)
    assert settings_store.load() == {**SECRETS, "ESPN_LEAGUE_ID": "42"}
    assert kr(memory_keyring, "ESPN_S2") == SECRETS["ESPN_S2"]
    assert file_json(isolated_config_path) == {"ESPN_LEAGUE_ID": "42"}
    assert settings_store.load() == {**SECRETS, "ESPN_LEAGUE_ID": "42"}  # idempotent


@pytest.mark.parametrize("backend", [fail.Keyring, NullKeyring, CorruptingKeyring])
def test_migration_never_removes_secrets_unless_keychain_verified(isolated_config_path, backend):
    keyring.set_keyring(backend())
    write_legacy(isolated_config_path)
    before = isolated_config_path.read_text()
    assert settings_store.load() == {**SECRETS, "ESPN_LEAGUE_ID": "42"}
    assert isolated_config_path.read_text() == before


def test_file_secret_wins_over_a_stale_keychain_entry(isolated_config_path, memory_keyring):
    memory_keyring.store[(settings_store.SERVICE, "ESPN_S2")] = "stale"
    write_legacy(isolated_config_path)
    assert settings_store.load()["ESPN_S2"] == SECRETS["ESPN_S2"]
    assert kr(memory_keyring, "ESPN_S2") == SECRETS["ESPN_S2"]


def test_fallback_secret_is_newer_than_a_stale_keychain_entry(isolated_config_path):
    good = MemoryKeyring()
    keyring.set_keyring(good)
    settings_store.save({"ESPN_S2": "first", "ESPN_SWID": "{1}"})
    keyring.set_keyring(fail.Keyring())  # keychain breaks later
    settings_store.save({"ESPN_S2": "second", "ESPN_SWID": "{2}"})
    keyring.set_keyring(good)           # ...and comes back holding the stale pair
    assert settings_store.load()["ESPN_S2"] == "second"  # file copy wins and is then migrated
    assert good.store[(settings_store.SERVICE, "ESPN_S2")] == "second"


# --- file robustness ---------------------------------------------------------------------------


def test_load_corrupt_file_is_empty(isolated_config_path):
    isolated_config_path.parent.mkdir(parents=True)
    isolated_config_path.write_text("{not json")
    assert settings_store.load() == {}


def test_load_ignores_non_string_and_unknown_entries(isolated_config_path):
    isolated_config_path.parent.mkdir(parents=True)
    isolated_config_path.write_text(json.dumps({"ESPN_LEAGUE_ID": 42, "junk": "x", "ESPN_TEAM_ID": True}))
    assert settings_store.load() == {"ESPN_LEAGUE_ID": "42"}


def test_load_top_level_list_is_empty(isolated_config_path):
    isolated_config_path.parent.mkdir(parents=True)
    isolated_config_path.write_text("[1, 2]")
    assert settings_store.load() == {}


def test_config_path_is_under_the_app_config_dir(isolated_config_path):
    assert settings_store.config_path() == isolated_config_path
    assert settings_store.config_path().parts[-2:] == ("espn-mcp", "config.json")


def test_write_is_atomic_and_leaves_no_temp_files(isolated_config_path):
    settings_store.save({"ESPN_LEAGUE_ID": "1"})
    settings_store.save({"ESPN_LEAGUE_ID": "2"})
    assert [p.name for p in isolated_config_path.parent.iterdir()] == ["config.json"]


def test_failed_replace_keeps_the_old_file_and_cleans_up(isolated_config_path, monkeypatch):
    settings_store.save({"ESPN_LEAGUE_ID": "1"})

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(settings_store.os, "replace", boom)
    with pytest.raises(OSError):
        settings_store.save({"ESPN_LEAGUE_ID": "2"})
    monkeypatch.undo()
    assert file_json(isolated_config_path) == {"ESPN_LEAGUE_ID": "1"}
    assert [p.name for p in isolated_config_path.parent.iterdir()] == ["config.json"]


def test_file_write_failure_after_keychain_write_rolls_the_keychain_back(isolated_config_path, memory_keyring, monkeypatch):
    def boom(values):
        raise OSError("read-only disk")

    monkeypatch.setattr(settings_store, "_write_file", boom)
    with pytest.raises(OSError):
        settings_store.save(SECRETS)
    assert memory_keyring.store == {}


# --- status / forget ---------------------------------------------------------------------------


def test_storage_status_reports_location_without_values(isolated_config_path):
    assert settings_store.storage_status()["secrets"] == "none"
    settings_store.save(SECRETS)
    status = settings_store.storage_status()
    assert status["secrets"] == "keychain" and SECRETS["ESPN_S2"] not in json.dumps(status)
    keyring.set_keyring(fail.Keyring())
    settings_store.save(SECRETS)
    assert settings_store.storage_status()["secrets"] == "file"


def test_clear_secrets_removes_keychain_and_file_copies_but_keeps_other_settings(isolated_config_path, memory_keyring):
    settings_store.save({**SECRETS, "ESPN_LEAGUE_ID": "42"})
    write = json.loads(isolated_config_path.read_text())
    write.update(SECRETS)  # also simulate a stray file copy
    isolated_config_path.write_text(json.dumps(write))
    result = settings_store.clear_secrets()
    assert result == {"ESPN_S2": True, "ESPN_SWID": True}
    assert memory_keyring.store == {}
    assert file_json(isolated_config_path) == {"ESPN_LEAGUE_ID": "42"}
    assert settings_store.load() == {"ESPN_LEAGUE_ID": "42"}


def test_clear_secrets_is_safe_when_nothing_is_saved(isolated_config_path):
    assert settings_store.clear_secrets() == {"ESPN_S2": True, "ESPN_SWID": True}


def test_cli_status_and_forget(isolated_config_path, capsys):
    settings_store.save(SECRETS)
    assert server._cli(["espn-mcp", "status"]) is True
    out = capsys.readouterr().out
    assert "keychain" in out and SECRETS["ESPN_S2"] not in out
    assert server._cli(["espn-mcp", "forget-credentials"]) is True
    assert "Removed" in capsys.readouterr().out
    assert settings_store.load() == {}


@pytest.mark.parametrize("argv", [["espn-mcp"], ["espn-mcp", "--stdio"], ["espn-mcp", "status", "extra"]])
def test_cli_ignores_everything_else_so_the_server_still_starts(argv):
    assert server._cli(argv) is False


def test_forget_removes_keychain_entries_even_in_forced_file_mode(isolated_config_path, memory_keyring, monkeypatch):
    settings_store.save(SECRETS)  # saved to the keychain earlier
    monkeypatch.setenv("ESPN_MCP_STORAGE", "file")
    assert settings_store.clear_secrets() == {"ESPN_S2": True, "ESPN_SWID": True}
    assert memory_keyring.store == {}


def test_forget_with_no_keychain_at_all_is_a_success(isolated_config_path):
    keyring.set_keyring(fail.Keyring())
    settings_store.save(SECRETS)  # lands in the file
    assert settings_store.clear_secrets() == {"ESPN_S2": True, "ESPN_SWID": True}
    assert settings_store.load() == {}


def test_forget_reports_failure_when_a_broken_keychain_cant_be_confirmed_clean(isolated_config_path):
    keyring.set_keyring(RaisingKeyring())
    assert settings_store.clear_secrets() == {"ESPN_S2": False, "ESPN_SWID": False}


def test_write_retries_transient_permission_error_on_replace(isolated_config_path, monkeypatch):
    """Windows antivirus briefly locking the new file must not fail the save."""
    import os as _os

    real_replace, calls = _os.replace, []

    def flaky(src, dst):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError(13, "Access is denied")
        real_replace(src, dst)

    monkeypatch.setattr(settings_store.os, "replace", flaky)
    monkeypatch.setattr(settings_store, "_sleep", lambda s: None)
    settings_store._write_file({"ESPN_LEAGUE_ID": "42"})
    assert len(calls) == 3 and isolated_config_path.exists()


def test_write_gives_up_after_retries_and_leaves_no_temp_file(isolated_config_path, monkeypatch):
    def locked(src, dst):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(settings_store.os, "replace", locked)
    monkeypatch.setattr(settings_store, "_sleep", lambda s: None)
    with pytest.raises(PermissionError):
        settings_store._write_file({"ESPN_LEAGUE_ID": "42"})
    assert not list(isolated_config_path.parent.glob(".config-*.tmp"))


@pytest.mark.parametrize("make_error", [
    lambda: OSError(18, "Invalid cross-device link"),  # POSIX EXDEV
    lambda: _winerror_17(),                             # Windows packaged-app virtualization
])
def test_write_falls_back_to_copy_when_rename_crosses_devices(isolated_config_path, monkeypatch, make_error):
    import errno as _errno

    def refused(src, dst):
        raise make_error()

    monkeypatch.setattr(settings_store.os, "replace", refused)
    settings_store._write_file({"ESPN_LEAGUE_ID": "42"})
    assert json.loads(isolated_config_path.read_text())["ESPN_LEAGUE_ID"] == "42"
    assert not list(isolated_config_path.parent.glob(".config-*.tmp"))
    settings_store._write_file({"ESPN_LEAGUE_ID": "43"})  # overwriting an existing file works too
    assert json.loads(isolated_config_path.read_text())["ESPN_LEAGUE_ID"] == "43"


def _winerror_17():
    e = OSError(0, "The system cannot move the file to a different disk drive")
    e.winerror = 17
    return e


def test_write_still_raises_other_os_errors(isolated_config_path, monkeypatch):
    def broken(src, dst):
        raise OSError(5, "I/O error")

    monkeypatch.setattr(settings_store.os, "replace", broken)
    with pytest.raises(OSError):
        settings_store._write_file({"ESPN_LEAGUE_ID": "42"})
