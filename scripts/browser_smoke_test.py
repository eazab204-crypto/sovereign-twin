"""A real browser, for real: the check the offline suite cannot make for you.

The unit suite proves the logic with a fake page, and it also drives a real
Chromium when one is installed. This script is the version you run once on the
machine that will actually browse, because it answers a different question:
does this machine's browser launch, load a page, mark it, mask a password,
download a file and reopen an encrypted session - end to end, with the real
Playwright driver and the real delivery engine.

It never touches the network: every page is served by a route handler from a
string in this file.

    python scripts/browser_smoke_test.py              # everything
    python scripts/browser_smoke_test.py --check som  # one step
    python scripts/browser_smoke_test.py --json

Exit codes, the same convention the other smoke scripts use:

    0  every requested check passed against a real browser
    1  a check ran and failed
    2  nothing could be verified: Playwright or Chromium is not installed
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.approval import AllowAllGate  # noqa: E402
from core.browser.credentials import CredentialBridge, EncryptedSessionStore  # noqa: E402
from core.browser.driver import PlaywrightBrowserDriver, chromium_available  # noqa: E402
from core.browser.operator import BrowserConfig, BrowserOperator  # noqa: E402
from core.browser.policy import BrowserPolicy  # noqa: E402
from core.browser.som import SOM_CLEAR_JS, SOM_MARK_JS, SoMGrounder  # noqa: E402
from core.files.delivery import FileDeliveryEngine  # noqa: E402
from core.secrets import SecretRedactor  # noqa: E402
from core.vault import EncryptedCredentialVault, generate_master_key  # noqa: E402

FIXTURE = """
<html><head><title>Smoke fixture</title></head><body>
  <h1>Sign in</h1>
  <form onsubmit="return false">
    <label for="email">Email address</label>
    <input id="email" name="email" type="email">
    <label for="pw">Password</label>
    <input id="pw" name="password" type="password">
    <button id="login" type="submit">Sign in</button>
  </form>
  <button id="pay">Pay now</button>
  <button id="dl">Download invoice</button>
  <a id="help" href="/help">Need help?</a>
  <script>
    document.getElementById('dl').addEventListener('click', () => {
      const blob = new Blob(['id,total\\n1,42\\n'], {type: 'text/csv'});
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = 'invoice.csv';
      document.body.appendChild(link);
      link.click();
    });
  </script>
</body></html>
"""

CHECKS = ("som", "mask", "download", "session")


class Checker:
    def __init__(self) -> None:
        self.results: List[Dict[str, Any]] = []

    def record(self, name: str, ok: bool, detail: str) -> None:
        self.results.append({"check": name, "ok": bool(ok), "detail": detail})

    @property
    def failed(self) -> int:
        return sum(1 for result in self.results if not result["ok"])


async def run(checks: Tuple[str, ...]) -> Checker:
    checker = Checker()
    redactor = SecretRedactor()
    temporary = tempfile.TemporaryDirectory()
    root = Path(temporary.name)
    workspace = root / "workspace"
    (workspace / "outputs").mkdir(parents=True, exist_ok=True)

    driver = await PlaywrightBrowserDriver.launch(BrowserConfig(headless=True))

    async def fulfil(route: Any) -> None:
        await route.fulfill(status=200, content_type="text/html", body=FIXTURE)

    await driver._context.route("**/*", fulfil)
    page = await driver.page()
    await page.goto("https://example.com/login")
    som = SoMGrounder(budget=4000)

    try:
        if "som" in checks:
            elements = await som.scan(page)
            marked = await page.evaluate(SOM_MARK_JS)
            overlaps = await page.evaluate(
                """(() => {
                    const boxes = Array.from(document.querySelectorAll('.__sovereign-som-badge'))
                      .map((node) => node.getBoundingClientRect());
                    let hits = 0;
                    for (let i = 0; i < boxes.length; i += 1) {
                      for (let j = i + 1; j < boxes.length; j += 1) {
                        const a = boxes[i], b = boxes[j];
                        if (!(a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top)) hits += 1;
                      }
                    }
                    return hits;
                })()"""
            )
            cleaned = await page.evaluate(SOM_CLEAR_JS)
            ok = (
                len(elements) >= 6
                and marked["count"] == len(elements)
                and overlaps == 0
                and cleaned == len(elements)
            )
            checker.record(
                "som",
                ok,
                f"{len(elements)} interactive elements, {marked['count']} badges, "
                f"{overlaps} overlapping, {cleaned} removed",
            )

        if "mask" in checks:
            secret = "zq" + uuid.uuid4().hex + "Wm"
            vault = EncryptedCredentialVault(
                root / "credentials.vault", master_key=generate_master_key(), iterations=1000
            )
            vault.put("example.com.password", secret, note="domain=example.com")
            bridge = CredentialBridge(vault, redactor=redactor, gate=AllowAllGate())
            operator = BrowserOperator(
                driver,
                config=BrowserConfig(headless=True),
                policy=BrowserPolicy(gate=AllowAllGate(), auto_login_domains=["example.com"]),
                bridge=bridge,
                redactor=redactor,
            )
            await operator.observe(include_screenshot=False)
            # This script is the out-of-band approver here, so it uses the
            # privileged challenge: approve() returns only the public half, and
            # a planner that could read the token could approve itself.
            challenge = await operator.issue_approval_challenge(
                "fill_secret", vault_key="vault://example.com/password", selector="#pw"
            )
            await operator.fill_secret(
                "vault://example.com/password", selector="#pw", approval_token=challenge.token
            )
            typed = await page.evaluate("document.querySelector('#pw').value")
            observation = await operator.observe(include_screenshot=True)
            screenshot = observation["screenshot_png"] or b""
            ok = (
                typed == secret
                and secret not in observation["text"]
                and secret.encode() not in screenshot
            )
            checker.record(
                "mask",
                ok,
                "the password reached the field, and neither the observation nor the "
                f"screenshot contains it ({len(screenshot)} screenshot bytes)",
            )

        if "download" in checks:
            engine = FileDeliveryEngine(
                workspace,
                staging_dir=workspace / "staging",
                artifact_store=workspace / "artifacts",
            )
            operator = BrowserOperator(
                driver,
                config=BrowserConfig(headless=True, download_dir=str(root / "downloads")),
                policy=BrowserPolicy(gate=AllowAllGate()),
                redactor=redactor,
                delivery=engine,
            )
            await operator.observe(include_screenshot=False)
            selector = "#dl"
            result = await operator.download(selector=selector)
            delivery = result.get("delivery") or {}
            ok = (
                result.get("file_name") == "invoice.csv"
                and delivery.get("strategy") == "direct"
                and delivery.get("mime_type") == "text/csv"
                and Path(delivery.get("artifacts", [{}])[0].get("path", "")).is_file()
            )
            checker.record(
                "download",
                ok,
                f"downloaded {result.get('file_name')} ({result.get('byte_size')} bytes), "
                f"delivered {delivery.get('strategy')} as {delivery.get('mime_type')}",
            )

        if "session" in checks:
            state = await driver.storage_state()
            state["cookies"].append({
                "name": "session", "value": "smoke-" + uuid.uuid4().hex, "domain": ".example.com",
                "path": "/", "expires": -1, "httpOnly": True, "secure": True, "sameSite": "Lax",
            })
            key = generate_master_key()
            store = EncryptedSessionStore(root / "browser_state.enc", master_key=key, iterations=1000)
            report = store.save(state)
            raw = (root / "browser_state.enc").read_bytes()
            restored = store.load()
            cookie_value = state["cookies"][-1]["value"]
            ok = (
                report["cookies"] >= 1
                and cookie_value.encode() not in raw
                and any(cookie["name"] == "session" for cookie in restored["cookies"])
            )
            checker.record(
                "session",
                ok,
                f"{report['cookies']} cookie(s) written encrypted, reopened with the same key, "
                "no plaintext on disk",
            )
    finally:
        await driver.close()
        temporary.cleanup()
    return checker


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description="Run the browser operator against a real Chromium.")
    parser.add_argument("--check", default="all", choices=("all",) + CHECKS)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    available, note = chromium_available()
    if not available:
        print(f"browser: NOT VERIFIED - {note}")
        print("browser: install it with `pip install playwright` and `playwright install chromium`")
        return 2

    checks = CHECKS if args.check == "all" else (args.check,)
    try:
        checker = asyncio.run(run(checks))
    except Exception as exc:  # noqa: BLE001 - a crash here is a failed check, not a pass
        print(f"browser: FAILED - {type(exc).__name__}: {exc}")
        return 1

    if args.json:
        print(json.dumps({"results": checker.results, "failed": checker.failed}, indent=2))
    else:
        for result in checker.results:
            status = "ok  " if result["ok"] else "FAIL"
            print(f"  [{status}] {result['check']:<9} {result['detail']}")
        print(f"browser: {len(checker.results) - checker.failed}/{len(checker.results)} checks passed "
              f"against a real Chromium")
    return 0 if checker.failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
