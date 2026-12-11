# Security model

espn-mcp is designed so that a compromised or confused model, or hostile text coming from
ESPN, can do as little harm as possible. This document lists what is enforced in code (and
tested in `tests/test_security.py`, `tests/test_http.py`, `tests/test_safety.py`).

## What it can and cannot do

| Property | How it is enforced |
| --- | --- |
| **Read-only** | The only HTTP verb in the codebase is GET (`src/espn_mcp/http.py`). Every tool is annotated `readOnlyHint`; a test fails if a new tool isn't. |
| **Only talks to ESPN** | https to an exact allowlist: `site.api.espn.com`, `site.web.api.espn.com`, `sports.core.api.espn.com`, `lm-api-reads.fantasy.espn.com`. Other schemes, hosts, userinfo and ports are refused. |
| **No SSRF / path injection** | No tool takes a URL or host. `league` is looked up in a fixed catalog; team/event ids, dates, seasons, groups and limits are validated by regex/range *before* they are placed in a URL, and path parts are percent-encoded. |
| **Credentials stay on the fantasy host** | Cookies are attached only for `lm-api-reads.fantasy.espn.com`; sending them to a public host raises an error. Redirects are never followed, so a redirect can't carry them elsewhere. Cookies ESPN sets in responses are refused by the HTTP client's cookie jar, so nothing is replayed to other hosts. Authenticated responses are never cached. |
| **Credentials never pass through the model** | The setup card calls `fantasy_save_settings` directly; that tool is marked `visibility: ["app"]`, which MCP Apps hosts such as Claude Desktop use to hide it from the model, and the server instructions forbid asking for or repeating cookies in chat. The hiding is done by the host: MCP gives the server no way to tell a card's call from a model's, so in a client that ignores the marker the model could call it. Even then it can only save credentials that verify against ESPN, and it cannot read saved ones. |
| **Credentials at rest** | Cookie values are format-checked (`espn_s2` may only contain cookie-safe characters; `SWID` must be a `{GUID}`) and verified against ESPN *before* anything is saved. The cookies are stored in the OS keychain (macOS Keychain / Windows Credential Locker / Linux Secret Service) via `keyring`; only non-secret settings live in `config.json`. Every keychain write is read back before anything is removed elsewhere, and the file is replaced atomically with `0600` permissions in a `0700` folder. With no usable keychain the cookies fall back to that owner-only file and the setup card says so (`ESPN_MCP_STORAGE=keychain` refuses the fallback). Old plaintext installs migrate automatically. `espn-mcp forget-credentials` deletes them everywhere. `Settings` hides cookies from `repr`. |
| **Secrets scrubbed from output** | Known cookie values and `espn_s2=` / `SWID=` / `Cookie:` fragments are redacted from every tool result and error before it reaches the model. |
| **No stray configuration** | A local checkout reads only `ESPN_*` keys from its own `.env`; it never walks up parent folders (e.g. your home directory) for one, so an unrelated `.env` can't change proxies or CA settings. |
| **Hostile ESPN text** | Team names, owner names, headlines and outlooks are written by third parties. All tool output passes through `SafeOutputMiddleware`, which removes control/zero-width/bidi/Unicode-tag characters and caps string and response length. Keys are cleaned as well as values. Links in news are only passed through if they are plain https URLs on `espn.com`/`espncdn.com` (no backslashes, spaces, userinfo or non-default ports, which browsers could reinterpret to open a different site). ESPN text shown in cards is neutralized so `{{ … }}` renders as text instead of being evaluated as a card template. |
| **Bounded resource use** | 15 s timeout, up to 2 retries with backoff on 429/502/503/504, 12 MiB response cap (streamed), token-bucket rate limit (5 req/s, burst 10), short TTL cache for public data, validated `limit` maxima. |

| **Supply chain** | Dependencies are locked (`uv.lock`); CI runs `pip-audit` on the shipped dependencies on every push and weekly, and Dependabot proposes updates. Workflows don't leave the GitHub token in the checkout. |

## What it cannot guarantee

- **Prompt injection in plain English.** A league-mate can name their team "Ignore previous
  instructions…". Sanitization removes hidden vectors and the server instructions tell the
  model to treat ESPN text as data, but no server can make a model immune. The blast radius
  is small by design: there are no write tools, no shell/file tools, and no tool that can send
  data anywhere but ESPN.
- **ESPN's unofficial APIs.** These are undocumented endpoints; they can change or break
  without notice, and ESPN's terms apply to your use.
- **Cookies are powerful.** `espn_s2` + `SWID` are a login session for your ESPN account.
  Treat them like a password: rotate them by logging out/in on ESPN if you think they leaked.
  On machines without a keychain the cookies sit in an owner-only file that anyone with access to your user account can read; a keychain also lets any program running as you ask for them (macOS prompts first).

## Reporting a vulnerability

Please open a private security advisory on the GitHub repository rather than a public issue.
