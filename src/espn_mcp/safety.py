"""Output hygiene and secret redaction.

ESPN data is *untrusted text*: team names, owner names, news headlines and player
outlooks are written by other people (league-mates can name their team anything).
Everything returned to the model passes through :func:`sanitize` so that hidden
characters can't smuggle instructions and one field can't flood the context.
This cannot stop a plain-English "ignore previous instructions" in a team name --
the server instructions tell the model to treat such text as data -- but it removes
the invisible / oversized vectors.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

MAX_STR = 4000
MAX_KEY = 200
MAX_DEPTH = 24

# Format characters (zero-width, bidi overrides, Unicode "tag" characters used for ASCII
# smuggling, ...) and control characters other than newline/tab.
_DROP_CATEGORIES = {"Cc", "Cf", "Co", "Cs", "Cn"}
_KEEP = {"\n", "\t"}
_BLANK_RUN = re.compile(r"\n{3,}")
_SPACE_RUN = re.compile(r"[ \t]{3,}")


def clean_text(value: str, max_len: int = MAX_STR) -> str:
    """Strip invisible/control characters, collapse blank runs, cap the length."""
    out = "".join(ch for ch in value if ch in _KEEP or unicodedata.category(ch) not in _DROP_CATEGORIES)
    out = _SPACE_RUN.sub("  ", _BLANK_RUN.sub("\n\n", out)).strip()
    if len(out) > max_len:
        out = out[: max_len - 1].rstrip() + "…"
    return out


def sanitize(obj: Any, *, max_len: int = MAX_STR, _depth: int = 0) -> Any:
    """Recursively clean every string, keys included (some keys are ESPN labels, e.g. box-score stats)."""
    if _depth > MAX_DEPTH:
        return None
    if isinstance(obj, str):
        return clean_text(obj, max_len)
    if isinstance(obj, dict):
        return {
            (clean_text(k, MAX_KEY) if isinstance(k, str) else k): sanitize(v, max_len=max_len, _depth=_depth + 1)
            for k, v in obj.items()
        }
    if isinstance(obj, (list, tuple)):
        return [sanitize(v, max_len=max_len, _depth=_depth + 1) for v in obj]
    return obj


def no_template(value: Any) -> Any:
    """Make third-party text inert in Prefab cards, which evaluate ``{{ ... }}`` in any string."""
    if isinstance(value, str):
        return value.replace("{{", "{ {").replace("}}", "} }")
    if isinstance(value, dict):
        return {k: no_template(v) for k, v in value.items()}
    if isinstance(value, list):
        return [no_template(v) for v in value]
    return value


# --- secrets -------------------------------------------------------------------

_COOKIE_PATTERNS = (
    re.compile(r"(?i)(espn_s2\s*[=:]\s*)[^\s;,\"']+"),
    re.compile(r"(?i)(swid\s*[=:]\s*)\{?[0-9a-f-]{8,}\}?"),
    re.compile(r"(?i)(cookie\s*[:=]\s*)[^\r\n]+"),
)
_known_secrets: set[str] = set()


def register_secrets(*values: str | None) -> None:
    """Remember credential values so :func:`redact` can scrub them from any text."""
    for v in values:
        if v and len(v) >= 6:
            _known_secrets.add(v)


def redact(text: str) -> str:
    """Remove known credential values and cookie-looking fragments from ``text``."""
    for secret in sorted(_known_secrets, key=len, reverse=True):
        text = text.replace(secret, "[redacted]")
    for pat in _COOKIE_PATTERNS:
        text = pat.sub(r"\1[redacted]", text)
    return text


def clear_secrets_for_tests() -> None:
    _known_secrets.clear()
