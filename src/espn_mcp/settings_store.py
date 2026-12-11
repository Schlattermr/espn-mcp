"""Per-user saved ESPN settings, with the login cookies kept in the OS keychain.

Where things live
-----------------
* ``ESPN_S2`` / ``ESPN_SWID`` (the secrets) -> the operating system's credential store via
  ``keyring``: macOS Keychain, Windows Credential Locker, or a Linux Secret Service
  (GNOME Keyring / KWallet). Service name ``espn-mcp``.
* Everything else (league id, season, team id) -> ``config.json`` in the platform config dir,
  e.g. ``~/Library/Application Support/espn-mcp/`` (macOS), ``~/.config/espn-mcp/`` (Linux),
  ``%LOCALAPPDATA%\\espn-mcp\\`` (Windows).

Fallback: if no usable keychain exists (e.g. a headless Linux box) the secrets are written to the
same ``config.json`` with owner-only permissions, and callers are told so (``SaveResult.storage``).
On Windows the 0600 mode only affects the read-only attribute; confidentiality there comes from the
per-user %LOCALAPPDATA% ACL.

``ESPN_MCP_STORAGE`` overrides the choice: ``auto`` (default), ``file`` (never touch the keychain) or
``keychain`` (refuse to save secrets anywhere else).

Safety rules enforced here
--------------------------
* A secret is never removed from the file until it has been written to the keychain *and read back
  identically*; a keychain that silently discards writes (null backend) is therefore treated as unusable.
* The file is replaced atomically (temp file created 0600, fsync, rename), so a crash can't truncate it.
* If a secret exists in both places, the file copy wins: the file only holds a secret when it is the
  newest one (legacy install, or the keychain was failing at the last save).
* Exceptions from keychain backends are swallowed without being formatted, so no secret can leak into
  an error message.
"""

from __future__ import annotations

import errno
import json
import os
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import keyring
from keyring import errors as kr_errors
from platformdirs import user_config_dir

KEYS = ("ESPN_S2", "ESPN_SWID", "ESPN_LEAGUE_ID", "ESPN_SEASON", "ESPN_TEAM_ID")
SECRET_KEYS = ("ESPN_S2", "ESPN_SWID")
SERVICE = "espn-mcp"


class StorageError(Exception):
    """Credentials could not be stored where the user required (ESPN_MCP_STORAGE=keychain)."""


@dataclass(frozen=True)
class SaveResult:
    path: Path
    storage: str  # "keychain" | "file" | "none" (no secrets in this save)


def config_path() -> Path:
    return Path(user_config_dir("espn-mcp", appauthor=False)) / "config.json"


def _mode() -> str:
    mode = os.environ.get("ESPN_MCP_STORAGE", "auto").strip().lower()
    return mode if mode in ("auto", "file", "keychain") else "auto"


# --- keychain ------------------------------------------------------------------------------------


def _kr_get(key: str) -> str | None:
    if _mode() == "file":
        return None
    try:
        value = keyring.get_password(SERVICE, key)
    except Exception:  # noqa: BLE001 - any backend failure means "not available"; never format it
        return None
    return value or None


def _kr_peek(key: str) -> bool:
    """Is a value present in the keychain (regardless of ESPN_MCP_STORAGE)?"""
    try:
        return bool(keyring.get_password(SERVICE, key))
    except Exception:  # noqa: BLE001
        return False


def _kr_set(key: str, value: str) -> bool:
    """Store and verify by reading back. False means the keychain can't be relied on."""
    if _mode() == "file":
        return False
    try:
        keyring.set_password(SERVICE, key, value)
        return keyring.get_password(SERVICE, key) == value
    except Exception:  # noqa: BLE001
        return False


def _kr_delete(key: str, *, force: bool = False) -> bool:
    """True if the key is now absent (deleted, or never there). ``force`` ignores ESPN_MCP_STORAGE=file."""
    if _mode() == "file" and not force:
        return True
    try:
        keyring.delete_password(SERVICE, key)
    except kr_errors.PasswordDeleteError:
        return not _kr_peek(key)  # "not found" is fine; anything still present is not
    except kr_errors.NoKeyringError:
        return True  # there is no keychain on this machine, so nothing can be stored in one
    except Exception:  # noqa: BLE001 - locked/broken keychain: we can't confirm it's gone
        return False
    return True


# --- file ----------------------------------------------------------------------------------------


def _read_file() -> dict[str, str]:
    try:
        raw = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {
        k: str(v)
        for k, v in raw.items()
        if k in KEYS and (isinstance(v, str) or (isinstance(v, int) and not isinstance(v, bool)))
    }


REPLACE_ATTEMPTS = 6
_sleep = time.sleep  # patched in tests


def _replace_with_retry(src: str, dst: Path) -> None:
    """os.replace, retrying briefly on PermissionError.

    On Windows, antivirus/indexing often holds a just-written file open for a moment, which makes the
    rename fail with "Access is denied" even though nothing is wrong with the folder.
    """
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == REPLACE_ATTEMPTS - 1:
                raise
            _sleep(0.05 * 2**attempt)  # 0.05 .. 0.8 s, ~1.5 s in total
        except OSError as e:
            if not _is_cross_device(e):
                raise
            _copy_into_place(src, dst)
            return


def _is_cross_device(e: OSError) -> bool:
    """True for "cannot move the file to a different disk drive".

    Windows' packaged-app (MSIX) file virtualization can put a new file in the app's private copy
    of %LOCALAPPDATA% while the destination resolves to the real folder, so a rename within one
    folder fails as if it crossed drives (ERROR_NOT_SAME_DEVICE = 17, errno EXDEV).
    """
    return getattr(e, "winerror", None) == 17 or e.errno == errno.EXDEV


def _copy_into_place(src: str, dst: Path) -> None:
    """Fallback for a refused rename: write the bytes into ``dst`` directly, then drop ``src``."""
    data = Path(src).read_bytes()
    fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    try:
        os.unlink(src)
    except OSError:
        pass  # a stray temp file holds no secret that isn't also in dst


def _write_file(values: dict[str, str]) -> Path:
    """Atomically replace the config file; the temp file is owner-only from the moment it exists."""
    path = config_path()
    # Owner-only folder on POSIX. On Windows the mode is skipped: newer Pythons turn 0o700 into an
    # ACL, which can lock out a packaged (MSIX) Claude Desktop; %LOCALAPPDATA% is per-user anyway.
    path.parent.mkdir(**({} if os.name == "nt" else {"mode": 0o700}), parents=True, exist_ok=True)
    payload = json.dumps(values, indent=2)  # serialize first so a bad value can't corrupt anything
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".config-", suffix=".tmp")  # mkstemp => mode 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        _replace_with_retry(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    os.chmod(path, 0o600)
    return path


def _migrate_legacy_secrets(file_vals: dict[str, str]) -> dict[str, str]:
    """Move secrets out of the file into the keychain (verified) and return the file's new contents.

    Leaves the file untouched unless every secret in it was stored and read back successfully.
    """
    in_file = {k: file_vals[k] for k in SECRET_KEYS if k in file_vals}
    if not in_file or _mode() == "file":
        return file_vals
    if not all(_kr_set(k, v) for k, v in in_file.items()):
        return file_vals
    cleaned = {k: v for k, v in file_vals.items() if k not in SECRET_KEYS}
    try:
        _write_file(cleaned)
    except OSError:
        return file_vals  # keychain now has them too; harmless, and we'll retry next time
    return cleaned


# --- public API ----------------------------------------------------------------------------------


def load() -> dict[str, str]:
    """All saved values. Secrets come from the file if present there (newest), else the keychain."""
    file_vals = _migrate_legacy_secrets(_read_file())
    out = {k: v for k, v in file_vals.items() if k not in SECRET_KEYS}
    for key in SECRET_KEYS:
        value = file_vals.get(key) or _kr_get(key)
        if value:
            out[key] = value
    return out


def save(values: dict[str, str | None]) -> SaveResult:
    """Merge known, non-empty values into storage. Secrets go to the keychain when it works."""
    clean = {k: str(v) for k, v in values.items() if k in KEYS and v}
    secrets = {k: v for k, v in clean.items() if k in SECRET_KEYS}
    file_vals = _read_file()
    storage = "none"

    if secrets:
        stored = [k for k, v in secrets.items() if _kr_set(k, v)]
        if len(stored) == len(secrets):
            storage = "keychain"
            for k in secrets:
                file_vals.pop(k, None)
        else:
            if _mode() == "keychain":
                for k in stored:  # don't leave a half-saved pair behind
                    _kr_delete(k)
                raise StorageError(
                    "ESPN_MCP_STORAGE=keychain is set but the system keychain isn't available or "
                    "didn't accept the credentials. Nothing was saved."
                )
            storage = "file"
            for k, v in secrets.items():
                file_vals[k] = v
                _kr_delete(k)  # best effort; the file copy wins on load either way

    file_vals.update({k: v for k, v in clean.items() if k not in SECRET_KEYS})
    try:
        path = _write_file(file_vals)
    except OSError:
        if storage == "keychain":  # keep state consistent: don't leave new secrets next to a stale file
            for k in secrets:
                _kr_delete(k)
        raise
    return SaveResult(path=path, storage=storage)


def storage_status() -> dict[str, str]:
    """Where the secrets currently are; never includes their values."""
    file_vals = _read_file()
    in_file = [k for k in SECRET_KEYS if k in file_vals]
    in_kr = [k for k in SECRET_KEYS if _kr_get(k)]
    if in_file:
        where = "file"
    elif in_kr:
        where = "keychain"
    else:
        where = "none"
    return {"secrets": where, "config_file": str(config_path()), "mode": _mode()}


def clear_secrets() -> dict[str, bool]:
    """Remove the saved cookies from the keychain and the file. Returns key -> fully removed."""
    file_vals = _read_file()
    result = {}
    for key in SECRET_KEYS:
        result[key] = _kr_delete(key, force=True)
    if any(k in file_vals for k in SECRET_KEYS):
        _write_file({k: v for k, v in file_vals.items() if k not in SECRET_KEYS})
    return result
