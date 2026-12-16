#!/usr/bin/env python3
"""Live smoke test for the Stage 3 connectors.

The unit suite proves the connectors against stub servers and a fake docker
binary. This script is the other half: it talks to the real thing, and it is
deliberately loud about the difference.

    python scripts/stage3_smoke_test.py --check all
    python scripts/stage3_smoke_test.py --check docker --json
    python scripts/stage3_smoke_test.py --check github

Exit codes
    0  every requested check passed against the live service
    1  at least one check ran and failed
    2  nothing could be verified (a credential or the daemon is absent)

Exit 2 is not a pass. It means "not verified here", and the report says the same.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from config.settings import Settings  # noqa: E402

CHECKS = ("docker", "github", "gmail", "telegram")
PASS, FAIL, SKIP = "pass", "fail", "skipped"


def result(name: str, status: str, detail: str, **extra: Any) -> Dict[str, Any]:
    record = {"check": name, "status": status, "detail": detail}
    record.update(extra)
    return record


def http_json(
    method: str, url: str, headers: Optional[Dict[str, str]] = None,
    payload: Optional[bytes] = None, timeout: float = 20.0,
) -> Tuple[int, Any]:
    request = urllib.request.Request(url, data=payload, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
            status = response.status
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        status = exc.code
    except (urllib.error.URLError, OSError) as exc:
        return 0, {"error": str(exc)}
    try:
        return status, json.loads(body) if body else {}
    except json.JSONDecodeError:
        return status, {"raw": body[:500]}


# ------------------------------------------------------------------- docker
def check_docker(settings: Settings) -> Dict[str, Any]:
    docker = str(getattr(settings, "docker_path", "docker") or "docker")
    image = str(getattr(settings, "sandbox_docker_image", "sovereign-twin-sandbox:latest"))
    try:
        info = subprocess.run(
            [docker, "info", "--format", "{{.ServerVersion}}"],
            capture_output=True, text=True, timeout=20,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return result("docker", SKIP, f"no usable docker CLI ({docker}): {exc}")
    if info.returncode != 0:
        return result(
            "docker", SKIP,
            "docker daemon unreachable: " + (info.stderr or info.stdout).strip()[:200],
        )
    version = (info.stdout or "").strip()
    try:
        inspect = subprocess.run(
            [docker, "image", "inspect", image], capture_output=True, text=True, timeout=20
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return result("docker", FAIL, f"daemon is up but image inspect failed: {exc}")
    if inspect.returncode != 0:
        return result(
            "docker", SKIP,
            f"daemon {version} is up but image {image} is not built: "
            f"docker build --target sandbox -t {image} .",
        )
    started = time.time()
    try:
        run = subprocess.run(
            [
                docker, "run", "--rm", "--network", "none", "--read-only",
                "--tmpfs", "/tmp:rw,noexec,nosuid,size=16m",
                "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                "--user", "65534:65534", "--memory", "128m", "--pids-limit", "32",
                image, "python", "-c", "print('sandbox-ok')",
            ],
            capture_output=True, text=True, timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return result("docker", FAIL, f"container run failed to start: {exc}")
    elapsed = round(time.time() - started, 1)
    if run.returncode != 0:
        return result(
            "docker", FAIL,
            f"hardened run exited {run.returncode}: "
            + (run.stderr or run.stdout).strip()[:300],
            seconds=elapsed,
        )
    if "sandbox-ok" not in (run.stdout or ""):
        return result("docker", FAIL, f"container produced no marker: {run.stdout!r}", seconds=elapsed)
    orphans = subprocess.run(
        [docker, "ps", "-a", "--filter", "name=sovereign-sandbox-", "--format", "{{.Names}}"],
        capture_output=True, text=True, timeout=20,
    )
    leftover = [line for line in (orphans.stdout or "").splitlines() if line.strip()]
    if leftover:
        return result(
            "docker", FAIL, f"containers left behind: {', '.join(leftover)}", seconds=elapsed
        )
    return result(
        "docker", PASS,
        f"daemon {version}, image {image}, hardened run ok, no orphan containers",
        seconds=elapsed,
    )


# ------------------------------------------------------------------- github
def check_github(settings: Settings) -> Dict[str, Any]:
    token = str(getattr(settings, "github_token", "") or "")
    if not token:
        return result("github", SKIP, "GITHUB_TOKEN is not set")
    api = str(getattr(settings, "github_api_url", "https://api.github.com")).rstrip("/")
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "sovereign-twin-smoke",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    status, body = http_json("GET", f"{api}/user", headers=headers)
    if status == 0:
        return result("github", FAIL, f"cannot reach {api}: {body.get('error')}")
    if status == 401:
        return result("github", FAIL, "the token was rejected (401)")
    if status != 200:
        return result("github", FAIL, f"HTTP {status} from {api}/user")
    login = body.get("login")
    allowed = [str(owner) for owner in (getattr(settings, "github_allowed_owners", None) or [])]
    default_repo = str(getattr(settings, "github_default_repo", "") or "")
    detail = f"authenticated as {login}"
    if allowed:
        detail += f", allowed owners: {', '.join(allowed)}"
    else:
        detail += ", GITHUB_ALLOWED_OWNERS is empty so no mutation is permitted"
    if default_repo:
        repo_status, _repo = http_json("GET", f"{api}/repos/{default_repo}", headers=headers)
        if repo_status != 200:
            return result(
                "github", FAIL,
                f"{detail}; but {default_repo} is not readable (HTTP {repo_status})",
            )
        detail += f", default repo {default_repo} readable"
    return result("github", PASS, detail)


# -------------------------------------------------------------------- gmail
def check_gmail(settings: Settings) -> Dict[str, Any]:
    credentials = str(getattr(settings, "gmail_credentials_path", "") or "")
    token_path = str(getattr(settings, "gmail_token_path", "") or "")
    if not credentials or not token_path:
        return result("gmail", SKIP, "GMAIL_CREDENTIALS_PATH and GMAIL_TOKEN_PATH are not both set")
    if not Path(credentials).is_file() or not Path(token_path).is_file():
        return result("gmail", SKIP, "a credentials or token file is missing on disk")
    from tools.gmail_connector import GmailConnectorTool

    tool = GmailConnectorTool(settings)
    try:
        token = tool.access_token()
    except Exception as exc:  # noqa: BLE001 - any auth failure is the check failing
        return result("gmail", FAIL, f"token refresh failed: {exc}")
    api = str(getattr(settings, "gmail_api_url", "https://gmail.googleapis.com")).rstrip("/")
    status, body = http_json(
        "GET", f"{api}/gmail/v1/users/me/profile",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    if status == 0:
        return result("gmail", FAIL, f"cannot reach {api}: {body.get('error')}")
    if status != 200:
        return result("gmail", FAIL, f"profile request returned HTTP {status}")
    detail = f"authenticated as {body.get('emailAddress')}"
    guard = bool(getattr(settings, "gmail_require_draft_approval", True))
    allowed = len(getattr(settings, "gmail_allowed_recipients", None) or [])
    detail += (
        f", draft approval {'on' if guard else 'OFF'} "
        f"({allowed} allowlisted recipient(s))"
    )
    return result("gmail", PASS, detail)


# ----------------------------------------------------------------- telegram
def check_telegram(settings: Settings) -> Dict[str, Any]:
    token = str(getattr(settings, "telegram_bot_token", "") or "")
    allowed = list(getattr(settings, "telegram_allowed_user_ids", None) or [])
    if not token:
        return result("telegram", SKIP, "TELEGRAM_BOT_TOKEN is not set")
    if not allowed:
        return result(
            "telegram", FAIL,
            "TELEGRAM_ALLOWED_USER_IDS is empty: the daemon refuses to run with an open allowlist",
        )
    api = str(getattr(settings, "telegram_api_url", "https://api.telegram.org")).rstrip("/")
    status, body = http_json("POST", f"{api}/bot{token}/getMe", payload=b"{}")
    if status == 0:
        return result("telegram", FAIL, f"cannot reach {api}: {body.get('error')}")
    if status != 200 or not body.get("ok"):
        return result("telegram", FAIL, f"getMe failed: {body.get('description') or status}")
    me = body.get("result") or {}
    return result(
        "telegram", PASS,
        f"bot @{me.get('username')} reachable, {len(allowed)} allowlisted user id(s)",
    )


RUNNERS = {
    "docker": check_docker,
    "github": check_github,
    "gmail": check_gmail,
    "telegram": check_telegram,
}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--check", default="all", choices=list(CHECKS) + ["all"])
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)

    settings = Settings.load()
    selected = list(CHECKS) if args.check == "all" else [args.check]
    results = []
    for name in selected:
        try:
            results.append(RUNNERS[name](settings))
        except Exception as exc:  # noqa: BLE001 - a check never crashes the script
            results.append(result(name, FAIL, f"unexpected error: {type(exc).__name__}: {exc}"))

    if args.json:
        print(json.dumps({"checks": results}, indent=2))
    else:
        print("Stage 3 live smoke test")
        for record in results:
            mark = {"pass": "PASS", "fail": "FAIL", "skipped": "SKIP"}[record["status"]]
            print(f"  [{mark:4}] {record['check']:<9} {record['detail']}")
        passed = sum(1 for r in results if r["status"] == PASS)
        failed = sum(1 for r in results if r["status"] == FAIL)
        skipped = sum(1 for r in results if r["status"] == SKIP)
        print(f"\n{passed} passed, {failed} failed, {skipped} skipped")
        if skipped and not failed:
            print("Skipped means NOT VERIFIED: the credential or the daemon is absent here.")

    if any(record["status"] == FAIL for record in results):
        return 1
    if all(record["status"] == SKIP for record in results):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
