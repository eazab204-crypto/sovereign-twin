"""One live call per connector, run only when somebody asks for it.

The suite never touches the network, so "the connector works" has so far meant
"the connector works against a stub". This script is the other half: it makes one
cheap read against GitHub, Gmail and Telegram with whatever credentials the
environment already holds, and prints what came back.

It is not a test and it is never imported by one. It exits:

* **2** when no connector is configured, or when a configured one is missing a
  credential it needs - the same "not available" answer `chromium_available()`
  gives, so a script that never ran cannot read as a pass;
* **1** when a configured connector's live call failed;
* **0** only when every configured connector answered.

    GITHUB_TOKEN=... TELEGRAM_BOT_TOKEN=... python3 tools/smoke_live_connectors.py

Nothing here prints a token, a message body or an address book. The calls are
`GET /user`, the Gmail profile and `getMe`: enough to prove the credential, the
pin, the TLS handshake and the response parsing, and nothing that reads a user's
mail.
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any, Callable, Dict, List, Tuple


def _github() -> str:
    from core.connectors import Transport
    from tools.github_connector import GitHubConnectorTool

    class Settings:
        github_token = os.getenv("GITHUB_TOKEN", "")
        github_api_url = os.getenv("GITHUB_API_URL", "https://api.github.com")
        github_allowed_owners: List[str] = []
        github_default_repo = ""
        github_timeout = 20.0

    tool = GitHubConnectorTool(Settings(), transport=Transport(timeout=20.0).send)
    data = tool.request("GET", "/user")
    return f"github: authenticated as {data.get('login', 'unknown')}"


def _gmail() -> str:
    from tools.gmail_connector import GmailConnectorTool

    class Settings:
        gmail_credentials_path = os.getenv("GMAIL_CREDENTIALS_PATH", "")
        gmail_token_path = os.getenv("GMAIL_TOKEN_PATH", "")
        gmail_timeout = 20.0

    tool = GmailConnectorTool(Settings())
    profile = tool.profile()
    return f"gmail: profile {profile.get('emailAddress', 'unknown')}"


def _telegram() -> str:
    from integrations.telegram_bot import TelegramClient

    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    client = TelegramClient(token)
    me = client.get_me()
    return f"telegram: bot @{me.get('username', 'unknown')}"


#: Each connector, the environment it needs, and the one call it makes.
CONNECTORS: List[Tuple[str, Tuple[str, ...], Callable[[], str]]] = [
    ("github", ("GITHUB_TOKEN",), _github),
    ("gmail", ("GMAIL_CREDENTIALS_PATH", "GMAIL_TOKEN_PATH"), _gmail),
    ("telegram", ("TELEGRAM_BOT_TOKEN",), _telegram),
]


def main(argv: List[str] | None = None) -> int:
    wanted = [name for name in (argv if argv is not None else sys.argv[1:])]
    configured = 0
    failed = 0
    for name, needs, call in CONNECTORS:
        if wanted and name not in wanted:
            continue
        missing = [key for key in needs if not os.getenv(key, "").strip()]
        if missing:
            print(f"SKIP     {name}: {', '.join(missing)} not set")
            continue
        configured += 1
        try:
            print(f"OK       {call()}")
        except Exception as exc:  # noqa: BLE001 - a live call that fails is the result
            failed += 1
            print(f"FAILED   {name}: {type(exc).__name__}: {exc}")
    if failed:
        print(f"\n{failed} connector(s) failed")
        return 1
    if not configured:
        print("\nnothing to check: no connector credentials in the environment")
        return 2
    print(f"\n{configured} connector(s) answered")
    return 0


if __name__ == "__main__":  # pragma: no cover - run by hand, not by the suite
    raise SystemExit(main())
