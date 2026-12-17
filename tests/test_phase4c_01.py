"""Phase 4C-0: the security and correctness fixes, tested offline.

Every test here drives the fake page from ``tests/test_phase4b.py``: no browser,
no network, no name server, no keys. The one exception is the class at the end,
which uses a real Chromium and skips when there is none, exactly like its 4B
counterpart.

One class per finding, in the order the findings were numbered:

1.1 the approval token and nonce never reach a model-facing string;
1.2 a new tab is checked against the host it opens, and a tab id is never
    guessed;
1.3 a redirect, a sub-frame request and a subresource are judged where they
    happen, not only where ``goto`` was called;
1.4 an upload cannot probe the host's filesystem and cannot be swapped after
    approval;
1.5 ``parse_domains`` reads every form a note can take;
1.6 a download is hashed in chunks and its file name is made safe;
1.7 an extraction honours both its mode and its selector;
1.8 the page digest covers the whole page;
1.9 the destructive list covers commitments in both languages, and typing one
    into a field is visible to the policy.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.approval import AllowAllGate  # noqa: E402
from core.browser.credentials import parse_domains  # noqa: E402
from core.browser.driver import (  # noqa: E402
    DriverError,
    PlaywrightBrowserDriver,
    PlaywrightPageDriver,
    RequestCheck,
    safe_download_name,
    sha256_file,
)
from core.browser.operator import (  # noqa: E402
    BrowserConfig,
    BrowserOperator,
    UrlBlocked,
    UrlGuardrail,
    build_extract_js,
)
from core.browser.policy import (  # noqa: E402
    CRITICAL,
    GUARDED,
    SAFE,
    ApprovalRequiredError,
    ApprovalTamperError,
    BrowserPolicy,
    looks_destructive,
)
from core.browser.som import SOM_JS_DEFS  # noqa: E402

try:  # `python -m unittest discover -s tests` puts tests/ itself on the path
    from test_phase4b import FakePage, FakeSession, Phase4BMixin  # noqa: E402
except ImportError:  # `python -m unittest tests.test_phase4c_01`
    from tests.test_phase4b import FakePage, FakeSession, Phase4BMixin  # noqa: E402


# ---------------------------------------------------------------------------
# Shared fixtures for this file
# ---------------------------------------------------------------------------
class Phase4C0Mixin(Phase4BMixin):
    """The 4B fixtures, plus a resolver that answers every host used here."""

    HOSTS = {
        "example.com": ["93.184.216.34"],
        "www.example.com": ["93.184.216.34"],
        "other.test": ["93.184.216.34"],
        "blocked.example": ["93.184.216.34"],
        "cdn.test": ["93.184.216.34"],
        "rebind.test": ["127.0.0.1"],
        "metadata.test": ["169.254.169.254"],
    }

    def operator_with(
        self,
        page: Optional[FakePage] = None,
        *,
        allowed_domains: Optional[List[str]] = None,
        session: Any = None,
        delivery: Any = None,
        on_challenge: Any = None,
        auto_login: Optional[List[str]] = None,
        vault: Any = None,
    ) -> BrowserOperator:
        policy = BrowserPolicy(
            gate=AllowAllGate(),
            allowed_domains=allowed_domains or [],
            auto_login_domains=auto_login or [],
            on_challenge=on_challenge,
        )
        return self.operator(
            page,
            policy=policy,
            session=session,
            delivery=delivery,
            vault=vault,
            resolver=self.fake_resolver(dict(self.HOSTS)),
        )


class GuardRecordingSession(FakeSession):
    """A session that remembers the guard the operator put on it."""

    def __init__(self, page: Optional[FakePage] = None) -> None:
        super().__init__(page)
        self.guards: List[Any] = []

    async def set_request_guard(self, guard: Any) -> None:
        self.guards.append(guard)


class RedirectingPage(FakePage):
    """A page that lands somewhere other than the URL it was sent to."""

    def __init__(self, url: str, lands_on: str) -> None:
        super().__init__(url=url)
        self.lands_on = lands_on

    async def goto(self, url: str) -> None:
        self.gotos.append(url)
        self.navigate_to(self.lands_on)


# ---------------------------------------------------------------------------
# 1.1 The approval token and nonce never reach the model
# ---------------------------------------------------------------------------
class TestApprovalTokenStaysOutOfModelFacingStrings(Phase4C0Mixin, unittest.IsolatedAsyncioTestCase):
    async def test_the_error_text_carries_the_challenge_but_not_the_token(self):
        page = self.page()
        operator = self.operator_with(page)
        await operator.observe(include_screenshot=False)
        with self.assertRaises(ApprovalRequiredError) as caught:
            await operator.click(mark_id=4)
        message = str(caught.exception)
        self.assertIn("needs approval", message)
        self.assertIn("#pay", message)
        self.assertNotIn("sha256:", message)
        challenge = caught.exception.challenge
        self.assertIsNotNone(challenge)
        for key in ("action", "domain", "url", "target_selector", "target_label", "risk", "digest", "expires_at"):
            self.assertIn(key, challenge)
        self.assertNotIn("token", challenge)
        self.assertNotIn("nonce", challenge)
        # Nothing anywhere in the text is a token: a digest alone does not open
        # the action, because the store also needs the nonce it issued.
        self.assertNotIn(challenge["digest"] + ":", message)
        self.assertEqual(page.clicks, [])

    async def test_approve_returns_only_the_public_half(self):
        operator = self.operator_with()
        await operator.observe(include_screenshot=False)
        challenge = await operator.approve("click", mark_id=4)
        self.assertEqual(
            sorted(challenge),
            ["action", "digest", "domain", "expires_at", "risk", "target_label", "target_selector", "url"],
        )
        self.assertNotIn("sha256:", json.dumps(challenge))
        self.assertNotIn("nonce", challenge)

    async def test_a_challenge_hides_the_token_unless_it_is_asked_for(self):
        operator = self.operator_with()
        await operator.observe(include_screenshot=False)
        challenge = await operator.issue_approval_challenge("click", mark_id=4)
        self.assertTrue(challenge.token.startswith("sha256:"))
        public = challenge.as_dict()
        self.assertNotIn("token", public)
        self.assertNotIn("nonce", public)
        self.assertNotIn(challenge.token, json.dumps(public))
        self.assertNotIn(challenge.nonce, json.dumps(public))
        privileged = challenge.as_dict(include_token=True)
        self.assertEqual(privileged["token"], challenge.token)
        self.assertEqual(privileged["nonce"], challenge.nonce)
        self.assertEqual(challenge.approval_dict()["token"], challenge.token)
        self.assertEqual(challenge.public_dict(), public)

    async def test_a_receipt_carries_the_digest_and_no_nonce(self):
        page = self.page()
        operator = self.operator_with(page)
        await operator.observe(include_screenshot=False)
        challenge = await operator.issue_approval_challenge("click", mark_id=4)
        result = await operator.click(mark_id=4, approval_token=challenge.token)
        self.assertEqual(result["risk"], CRITICAL)
        self.assertEqual(sorted(result["approval"]), ["digest", "expires_at"])
        self.assertEqual(result["approval"]["digest"], challenge.digest)
        self.assertNotIn(challenge.nonce, json.dumps(result))
        self.assertNotIn("sha256:", json.dumps(result))
        self.assertEqual(page.clicks, ["#pay"])

    async def test_the_privileged_token_still_works_once_and_only_once(self):
        page = self.page()
        operator = self.operator_with(page)
        await operator.observe(include_screenshot=False)
        challenge = await operator.issue_approval_challenge("click", mark_id=4)
        await operator.click(mark_id=4, approval_token=challenge.token)
        with self.assertRaises(ApprovalTamperError):
            await operator.click(mark_id=4, approval_token=challenge.token)
        self.assertEqual(page.clicks, ["#pay"])

    async def test_an_out_of_band_sink_receives_the_whole_challenge(self):
        seen: List[Any] = []
        operator = self.operator_with(on_challenge=seen.append)
        await operator.observe(include_screenshot=False)
        with self.assertRaises(ApprovalRequiredError) as caught:
            await operator.click(mark_id=4)
        self.assertEqual(len(seen), 1)
        delivered = seen[0]
        self.assertTrue(delivered.token.startswith("sha256:"))
        self.assertNotIn(delivered.token, str(caught.exception))
        # The token the sink holds is the one that satisfies the action.
        await operator.click(mark_id=4, approval_token=delivered.token)


# ---------------------------------------------------------------------------
# 1.2 A new tab is checked against the host it opens
# ---------------------------------------------------------------------------
class TestTabDomainCheck(Phase4C0Mixin, unittest.IsolatedAsyncioTestCase):
    async def test_a_new_tab_to_a_blocked_domain_is_refused(self):
        page = self.page("https://example.com/login")
        session = FakeSession(page)
        operator = self.operator_with(page, session=session, allowed_domains=["example.com"])
        await operator.observe(include_screenshot=False)
        # The old tab's host is allowed, which is exactly the bug: the check used
        # to be made against it instead of against the URL being opened.
        from core.browser.policy import DomainNotAllowed

        with self.assertRaises(DomainNotAllowed):
            await operator.tabs("new", url="https://blocked.example/landing")
        self.assertEqual(session.tab_calls, [])

    async def test_a_new_tab_to_an_allowed_domain_opens_the_url_it_was_given(self):
        page = self.page("https://example.com/login")
        session = FakeSession(page)
        operator = self.operator_with(page, session=session, allowed_domains=["example.com"])
        await operator.observe(include_screenshot=False)
        await operator.tabs("new", url="https://www.example.com/reports")
        self.assertEqual(session.tab_calls, [("new", None, "https://www.example.com/reports")])

    async def test_a_new_tab_to_a_private_address_is_refused(self):
        page = self.page("https://example.com/login")
        operator = self.operator_with(page)
        await operator.observe(include_screenshot=False)
        with self.assertRaises(UrlBlocked):
            await operator.tabs("new", url="http://127.0.0.1/admin")
        with self.assertRaises(UrlBlocked):
            await operator.tabs("new", url="http://169.254.169.254/latest/meta-data/")

    async def test_list_and_switch_stay_safe_and_close_is_guarded(self):
        operator = self.operator_with()
        await operator.observe(include_screenshot=False)
        self.assertEqual((await operator.tabs("list"))["risk"], SAFE)
        self.assertEqual((await operator.tabs("switch", tab_id="0"))["risk"], SAFE)
        self.assertEqual((await operator.tabs("close", tab_id="0"))["risk"], GUARDED)

    async def test_an_unknown_tab_sub_action_is_critical(self):
        operator = self.operator_with()
        await operator.observe(include_screenshot=False)
        with self.assertRaises(ApprovalRequiredError):
            await operator.tabs("explode")

    async def test_the_digest_for_a_new_tab_covers_the_target_host(self):
        operator = self.operator_with()
        await operator.observe(include_screenshot=False)
        challenge = await operator.approve("tabs", tabs_action="new", url="https://www.example.com/x")
        self.assertEqual(challenge["domain"], "www.example.com")


# ---------------------------------------------------------------------------
# 1.2 (continued) A tab id is never guessed
# ---------------------------------------------------------------------------
class StubPage:
    def __init__(self, url: str) -> None:
        self.url = url
        self.closed = False
        self.front = False

    async def close(self) -> None:
        self.closed = True

    async def bring_to_front(self) -> None:
        self.front = True


class StubContext:
    def __init__(self) -> None:
        self.routes: List[Tuple[str, Any]] = []
        self.closed = False
        self.pages: List[Any] = []

    async def route(self, pattern: str, handler: Any) -> None:
        self.routes.append((pattern, handler))

    async def new_page(self) -> Any:
        page = StubPage("about:blank")
        self.pages.append(page)
        return page

    async def close(self) -> None:
        self.closed = True


class StubBrowser:
    def __init__(self) -> None:
        self.contexts: List[StubContext] = []

    async def new_context(self, **kwargs: Any) -> StubContext:
        context = StubContext()
        self.contexts.append(context)
        return context


class TestTabIdIsRefusedRatherThanGuessed(unittest.TestCase):
    def driver(self) -> PlaywrightBrowserDriver:
        driver = PlaywrightBrowserDriver(None, StubBrowser(), StubContext(), BrowserConfig())
        driver._pages = [StubPage("https://example.com/one"), StubPage("https://example.com/two")]
        driver._current = 0
        return driver

    def test_a_negative_tab_id_does_not_close_the_last_tab(self):
        async def scenario() -> None:
            driver = self.driver()
            with self.assertRaises(DriverError):
                await driver.tabs("close", tab_id="-1")
            self.assertEqual(len(driver._pages), 2)
            self.assertFalse(any(page.closed for page in driver._pages))

        asyncio.run(scenario())

    def test_a_tab_id_that_is_not_a_number_is_refused(self):
        async def scenario() -> None:
            driver = self.driver()
            for action in ("switch", "close"):
                with self.assertRaises(DriverError):
                    await driver.tabs(action, tab_id="abc")

        asyncio.run(scenario())

    def test_a_tab_id_past_the_end_is_refused(self):
        async def scenario() -> None:
            driver = self.driver()
            with self.assertRaises(DriverError):
                await driver.tabs("switch", tab_id="7")
            with self.assertRaises(DriverError):
                await driver.tabs("close", tab_id="7")
            self.assertEqual(len(driver._pages), 2)

        asyncio.run(scenario())

    def test_closing_a_named_tab_closes_that_tab(self):
        async def scenario() -> None:
            driver = self.driver()
            result = await driver.tabs("close", tab_id="0")
            self.assertEqual(result["tabs"], 1)
            self.assertTrue(driver._pages[0].url.endswith("/two"))

        asyncio.run(scenario())


# ---------------------------------------------------------------------------
# 1.3 Redirects, sub-frames and subresources are judged where they happen
# ---------------------------------------------------------------------------
class TestRequestGuard(Phase4C0Mixin, unittest.IsolatedAsyncioTestCase):
    async def check(self, operator: BrowserOperator, url: str, **kwargs: Any) -> bool:
        return await operator._check_request(RequestCheck(url=url, **kwargs))

    async def test_a_main_frame_navigation_to_a_private_address_is_aborted(self):
        operator = self.operator_with()
        await operator.page()
        self.assertFalse(await self.check(operator, "http://127.0.0.1/admin", is_navigation=True, is_main_frame=True, resource_type="document"))
        self.assertFalse(await self.check(operator, "http://169.254.169.254/latest/meta-data", is_navigation=True, is_main_frame=True, resource_type="document"))

    async def test_a_name_that_resolves_to_a_private_address_is_aborted(self):
        operator = self.operator_with()
        await operator.page()
        self.assertFalse(await self.check(operator, "https://rebind.test/x", is_navigation=True, is_main_frame=True, resource_type="document"))
        self.assertFalse(await self.check(operator, "https://metadata.test/latest", is_navigation=True, is_main_frame=True, resource_type="document"))

    async def test_a_subresource_on_a_private_address_is_aborted(self):
        operator = self.operator_with()
        await operator.page()
        # An <img src="http://169.254.169.254/..."> never goes through goto.
        self.assertFalse(await self.check(operator, "http://169.254.169.254/latest/meta-data/iam", resource_type="image"))

    async def test_a_redirect_to_a_disallowed_domain_is_aborted(self):
        operator = self.operator_with(allowed_domains=["example.com"])
        await operator.page()
        self.assertFalse(await self.check(operator, "https://other.test/page", is_navigation=True, is_main_frame=True, resource_type="document"))
        self.assertTrue(await self.check(operator, "https://www.example.com/page", is_navigation=True, is_main_frame=True, resource_type="document"))

    async def test_a_third_party_subresource_on_an_allowed_page_passes(self):
        operator = self.operator_with(allowed_domains=["example.com"])
        await operator.page()
        self.assertTrue(await self.check(operator, "https://cdn.test/app.js", resource_type="script"))
        self.assertTrue(await self.check(operator, "https://cdn.test/api/data", is_navigation=True, is_main_frame=False, resource_type="document"))

    async def test_the_empty_tab_bootstrap_is_allowed_and_an_about_navigation_is_not(self):
        operator = self.operator_with()
        await operator.page()
        self.assertTrue(await self.check(operator, "about:blank", is_navigation=True, is_main_frame=True, resource_type="document"))
        # An empty <iframe> starts on about:blank, so a sub-frame is allowed the
        # same way: there is no content there and nothing to walk to.
        self.assertTrue(await self.check(operator, "about:blank", is_navigation=True, is_main_frame=False, resource_type="document"))
        # The model path is closed somewhere else, and that is the point: the
        # guardrail refuses an about: url outright, so allowing the browser's own
        # empty tab cannot be reached by asking for one.
        with self.assertRaises(UrlBlocked):
            operator.guardrail.check("about:blank")
        self.assertFalse(await self.check(operator, "about:srcdoc", is_navigation=True, is_main_frame=True, resource_type="document"))

    async def test_data_and_blob_are_allowed_as_a_subresource_and_refused_as_a_navigation(self):
        operator = self.operator_with()
        await operator.page()
        self.assertTrue(await self.check(operator, "data:image/png;base64,AAAA", resource_type="image"))
        self.assertFalse(await self.check(operator, "data:text/html,<h1>hi</h1>", is_navigation=True, is_main_frame=True, resource_type="document"))

    async def test_a_file_url_is_aborted(self):
        operator = self.operator_with()
        await operator.page()
        self.assertFalse(await self.check(operator, "file:///etc/passwd", resource_type="document"))

    async def test_the_guard_is_installed_on_the_session(self):
        page = self.page()
        session = GuardRecordingSession(page)
        operator = self.operator_with(page, session=session)
        await operator.page()
        self.assertEqual(len(session.guards), 1)
        self.assertTrue(callable(session.guards[0]))
        # A second page call must not install it twice.
        await operator.page()
        self.assertEqual(len(session.guards), 1)

    async def test_a_redirect_after_navigation_is_caught_without_a_route_layer(self):
        page = RedirectingPage("https://example.com/start", "http://127.0.0.1/admin")
        operator = self.operator_with(page)
        with self.assertRaises(UrlBlocked):
            await operator.navigate("https://example.com/start")
        self.assertEqual(page.gotos, ["https://example.com/start"])

    async def test_a_redirect_to_a_disallowed_domain_is_caught_after_navigation(self):
        from core.browser.policy import DomainNotAllowed

        page = RedirectingPage("https://example.com/start", "https://other.test/page")
        operator = self.operator_with(page, allowed_domains=["example.com"])
        with self.assertRaises(DomainNotAllowed):
            await operator.navigate("https://example.com/start")

    async def test_a_new_tab_that_lands_on_a_blocked_host_is_caught(self):
        class LandingSession(FakeSession):
            async def tabs(self, action: str, tab_id: Optional[str] = None, url: Optional[str] = None) -> Dict[str, Any]:
                self.tab_calls.append((action, tab_id, url))
                return {"tabs": 2, "url": "http://169.254.169.254/latest/meta-data"}

        page = self.page()
        operator = self.operator_with(page, session=LandingSession(page))
        await operator.observe(include_screenshot=False)
        with self.assertRaises(UrlBlocked):
            await operator.tabs("new", url="https://www.example.com/x")


class TestRouteGuardReattach(unittest.IsolatedAsyncioTestCase):
    async def test_restoring_a_session_puts_the_guard_back(self):
        browser = StubBrowser()
        context = StubContext()
        driver = PlaywrightBrowserDriver(None, browser, context, BrowserConfig())

        async def guard(request: RequestCheck) -> bool:
            return True

        await driver.set_request_guard(guard)
        self.assertEqual(len(context.routes), 1)
        self.assertEqual(context.routes[0][0], "**/*")

        await driver.set_storage_state({"cookies": [], "origins": []})
        # A new context has no routes of its own: the guard has to be re-attached
        # or a restored login silently loses it.
        self.assertEqual(len(browser.contexts), 1)
        self.assertEqual(len(browser.contexts[0].routes), 1)


# ---------------------------------------------------------------------------
# 1.4 An upload cannot probe the filesystem and cannot be swapped
# ---------------------------------------------------------------------------
class TestUploadHardening(Phase4C0Mixin, unittest.IsolatedAsyncioTestCase):
    def outside_file(self, name: str = "secret.txt", write: bool = True) -> Path:
        path = self.root / name
        if write:
            path.write_bytes(b"a file the workspace does not contain")
        return path

    async def test_an_outside_path_is_refused_before_it_is_checked_for_existence(self):
        from core.files.delivery import PathEscapeError

        page = self.page()
        operator = self.operator_with(page, delivery=self.engine())
        await operator.observe(include_screenshot=False)
        # A file that does not exist is the sharpest form of the probe: the old
        # code answered "is not a file", which tells a caller whether a path it
        # guessed exists. Containment runs first, so the answer is the same for
        # every path outside the workspace.
        missing = self.outside_file("never-written.txt", write=False)
        with self.assertRaises(PathEscapeError):
            await operator.upload_file(str(missing), selector="#email")
        with self.assertRaises(PathEscapeError):
            await operator.approve("upload_file", file_path=str(missing), selector="#email")
        self.assertEqual(page.uploads, [])

    async def test_an_inside_file_still_uploads_and_its_digest_is_in_the_context(self):
        page = self.page()
        operator = self.operator_with(page, delivery=self.engine())
        target = self.workspace / "report.pdf"
        target.write_bytes(b"%PDF-1.4 test")
        await operator.observe(include_screenshot=False)
        context = await operator._context_for("upload_file", file_path=str(target), selector="#email")
        self.assertEqual(context.args["file_sha256"], hashlib.sha256(b"%PDF-1.4 test").hexdigest())
        self.assertEqual(context.args["byte_size"], len(b"%PDF-1.4 test"))
        challenge = await operator.issue_approval_challenge("upload_file", file_path=str(target), selector="#email")
        await operator.upload_file(str(target), selector="#email", approval_token=challenge.token)
        self.assertEqual(page.uploads[0][1], str(target))

    async def test_swapping_the_file_after_approval_invalidates_the_token(self):
        page = self.page()
        operator = self.operator_with(page, delivery=self.engine())
        target = self.workspace / "invoice.pdf"
        target.write_bytes(b"%PDF-1.4 original")
        await operator.observe(include_screenshot=False)
        challenge = await operator.issue_approval_challenge("upload_file", file_path=str(target), selector="#email")
        # Same name, same byte count, different bytes: a digest that covered only
        # the name and the size would let this through.
        target.write_bytes(b"%PDF-1.4 swapped!")
        with self.assertRaises(ApprovalTamperError):
            await operator.upload_file(str(target), selector="#email", approval_token=challenge.token)
        self.assertEqual(page.uploads, [])

    async def test_a_file_that_changes_between_the_digest_and_the_page_call_is_refused(self):
        page = self.page()
        operator = self.operator_with(page, delivery=self.engine())
        target = self.workspace / "statement.pdf"
        target.write_bytes(b"%PDF-1.4 first")
        await operator.observe(include_screenshot=False)
        challenge = await operator.issue_approval_challenge("upload_file", file_path=str(target), selector="#email")
        original_authorize = operator.policy.authorize

        def authorize_then_swap(context: Any, token: Optional[str]) -> Any:
            result = original_authorize(context, token)
            # The window the second hash closes: the token verified, the file
            # changed, and the page call has not happened yet.
            target.write_bytes(b"%PDF-1.4 second")
            return result

        operator.policy.authorize = authorize_then_swap  # type: ignore[assignment]
        with self.assertRaises(Exception) as caught:
            await operator.upload_file(str(target), selector="#email", approval_token=challenge.token)
        self.assertIn("changed", str(caught.exception))
        self.assertEqual(page.uploads, [])


# ---------------------------------------------------------------------------
# 1.5 parse_domains reads every form a note can take
# ---------------------------------------------------------------------------
class TestParseDomains(unittest.TestCase):
    def test_the_documented_comma_form_keeps_every_domain(self):
        self.assertEqual(parse_domains("domain=a.com,b.com"), ["a.com", "b.com"])

    def test_a_space_after_the_comma_is_the_same_list(self):
        self.assertEqual(parse_domains("domain=a.com, b.com; env=prod"), ["a.com", "b.com"])

    def test_the_pipe_form_still_works(self):
        self.assertEqual(parse_domains("domain=a.com|b.com"), ["a.com", "b.com"])

    def test_a_following_key_value_pair_stops_the_list(self):
        self.assertEqual(parse_domains("owner=ops, domain=a.com, b.com, env=prod"), ["a.com", "b.com"])

    def test_a_leading_note_does_not_hide_the_domain_clause(self):
        self.assertEqual(parse_domains("note=login; domain=a.com,b.com"), ["a.com", "b.com"])
        self.assertEqual(parse_domains("note=login\ndomain=a.com"), ["a.com"])

    def test_case_trailing_dots_and_duplicates_are_normalised(self):
        self.assertEqual(
            parse_domains("domain=A.com.,b.com,a.com"),
            ["a.com", "b.com"],
        )

    def test_a_note_with_no_domain_clause_declares_nothing(self):
        self.assertEqual(parse_domains(""), [])
        self.assertEqual(parse_domains("owner=ops; env=prod"), [])
        self.assertEqual(parse_domains("domain="), [])


# ---------------------------------------------------------------------------
# 1.6 A download is hashed in chunks and named safely
# ---------------------------------------------------------------------------
class StubLocator:
    @property
    def first(self) -> "StubLocator":
        return self

    async def click(self) -> None:
        return None


class StubDownload:
    def __init__(self, path: Path, name: str) -> None:
        self._path = path
        self.suggested_filename = name

    async def path(self) -> str:
        return str(self._path)


class StubDownloadContext:
    def __init__(self, download: StubDownload) -> None:
        self._download = download

    async def __aenter__(self) -> "StubDownloadContext":
        return self

    async def __aexit__(self, *exc: Any) -> bool:
        return False

    @property
    async def value(self) -> StubDownload:
        return self._download


class StubDownloadPage:
    def __init__(self, source: Path, name: str) -> None:
        self._source = source
        self._name = name
        self._locator = StubLocator()

    def set_default_timeout(self, value: int) -> None:
        return None

    def locator(self, selector: str) -> StubLocator:
        return self._locator

    def expect_download(self) -> StubDownloadContext:
        return StubDownloadContext(StubDownload(self._source, self._name))


class TestDownloadHardening(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def source(self, data: bytes) -> Path:
        path = self.root / "incoming.bin"
        path.write_bytes(data)
        return path

    async def download(self, data: bytes, name: str) -> Any:
        driver = PlaywrightPageDriver(StubDownloadPage(self.source(data), name), action_timeout_ms=1000)
        return await driver.download("#go", max_bytes=10 * 1024 * 1024, destination=str(self.root / "out"))

    def test_a_chunked_digest_matches_the_whole_file_digest(self):
        data = bytes(range(256)) * (3 * 4096)  # 3 MiB: three full 1 MiB chunks
        path = self.source(data)
        self.assertEqual(sha256_file(path), hashlib.sha256(data).hexdigest())
        self.assertEqual(sha256_file(path, chunk_size=4096), hashlib.sha256(data).hexdigest())

    def test_the_download_digest_is_the_file_digest(self):
        data = bytes(range(256)) * (5 * 4096)
        result = asyncio.run(self.download(data, "invoice.csv"))
        self.assertEqual(result.sha256, hashlib.sha256(data).hexdigest())
        self.assertEqual(result.byte_size, len(data))
        self.assertEqual(Path(result.path).read_bytes(), data)

    def test_two_downloads_in_the_same_second_get_different_paths(self):
        first = asyncio.run(self.download(b"one", "report.csv"))
        second = asyncio.run(self.download(b"two", "report.csv"))
        self.assertNotEqual(first.path, second.path)
        self.assertEqual(Path(first.path).read_bytes(), b"one")
        self.assertEqual(Path(second.path).read_bytes(), b"two")
        self.assertTrue(Path(first.path).name.endswith("-report.csv"))

    def test_a_dangerous_suggested_name_is_made_safe(self):
        self.assertEqual(safe_download_name(""), "download.bin")
        self.assertEqual(safe_download_name("."), "download.bin")
        self.assertEqual(safe_download_name(".."), "download.bin")
        self.assertEqual(safe_download_name("../../etc/passwd"), "passwd")
        self.assertEqual(safe_download_name("a\x00b\x1f.txt"), "ab.txt")
        self.assertEqual(safe_download_name("..\\..\\windows\\system32"), "system32")
        self.assertEqual(len(safe_download_name("x" * 400)), 180)

    def test_a_dot_only_name_lands_on_a_real_file(self):
        result = asyncio.run(self.download(b"data", ".."))
        self.assertTrue(Path(result.path).exists())
        self.assertEqual(result.suggested_filename, "download.bin")


# ---------------------------------------------------------------------------
# 1.7 An extraction honours its mode and its selector
# ---------------------------------------------------------------------------
class TestExtractModeAndSelector(Phase4C0Mixin, unittest.IsolatedAsyncioTestCase):
    def test_every_mode_scopes_to_the_selector_it_is_given(self):
        for mode in ("text", "links", "table", "markdown"):
            expression = build_extract_js(mode, "#box")
            self.assertIn('document.querySelector("#box")', expression, mode)
            self.assertNotIn("document.body", expression, mode)

    def test_every_mode_uses_the_body_when_no_selector_is_given(self):
        for mode in ("text", "links", "table", "markdown"):
            self.assertIn("document.body", build_extract_js(mode), mode)

    def test_the_mode_survives_the_selector(self):
        # The old code replaced the mode with innerText as soon as a selector
        # arrived, so a links extraction of one element was a blob of text.
        links = build_extract_js("links", "#results")
        self.assertIn("a[href]", links)
        self.assertIn("root.querySelectorAll", links)
        table = build_extract_js("table", "#grid")
        self.assertIn("root.querySelectorAll('table')", table)
        self.assertIn("rows", table)
        markdown = build_extract_js("markdown", "#main")
        self.assertIn("h1,h2,h3,h4", markdown)

    def test_an_unmatched_selector_returns_nothing_rather_than_the_whole_page(self):
        for mode in ("text", "links", "table", "markdown"):
            expression = build_extract_js(mode, "#missing")
            self.assertIn("if (!root) return '';", expression, mode)

    def test_an_unknown_mode_is_refused(self):
        from core.browser.policy import BrowserPolicyError

        with self.assertRaises(BrowserPolicyError):
            build_extract_js("pdf", "#box")

    async def test_the_operator_sends_the_scoped_expression_to_the_page(self):
        page = self.page()
        operator = self.operator_with(page)
        await operator.extract("links", selector="#help")
        self.assertIn('document.querySelector("#help")', page.evaluations[-1])
        self.assertIn("a[href]", page.evaluations[-1])
        self.assertNotIn("document.createElement", page.evaluations[-1])

    async def test_the_unscoped_expression_still_reads_the_body(self):
        page = self.page()
        page.text = "the whole page"
        operator = self.operator_with(page)
        result = await operator.extract("text")
        self.assertEqual(result["content"], "the whole page")


# ---------------------------------------------------------------------------
# 1.8 The page digest covers the whole page
# ---------------------------------------------------------------------------
class TestDomHashV2(unittest.TestCase):
    def test_the_scanner_version_is_bumped_so_live_pages_reinstall_it(self):
        self.assertIn("const VERSION = 2;", SOM_JS_DEFS)

    def test_the_hash_no_longer_stops_at_four_thousand_characters(self):
        self.assertNotIn(".slice(0, 4000)", SOM_JS_DEFS)
        self.assertIn("HASH_TEXT_CAP = 250000", SOM_JS_DEFS)
        # Head, middle and tail, so a change in a very long page still moves it.
        self.assertIn("text.slice(0, HASH_TEXT_HEAD)", SOM_JS_DEFS)
        self.assertIn("text.slice(middleStart, middleStart + HASH_TEXT_MIDDLE)", SOM_JS_DEFS)
        self.assertIn("text.slice(fullLength - HASH_TEXT_TAIL)", SOM_JS_DEFS)
        self.assertIn("'|' + fullLength + '|'", SOM_JS_DEFS)

    def test_the_digest_is_two_independent_hashes_and_the_length(self):
        self.assertIn("const fnv1a", SOM_JS_DEFS)
        self.assertIn("const djb2", SOM_JS_DEFS)
        self.assertIn("Math.imul", SOM_JS_DEFS)
        self.assertIn("'h' + djb2(source).toString(16) + '_' + fnv1a(source).toString(16)", SOM_JS_DEFS)

    def test_the_structural_counts_and_the_title_are_in_the_source(self):
        self.assertIn("clone.querySelectorAll('input,textarea,select').length", SOM_JS_DEFS)
        self.assertIn("clone.querySelectorAll('table').length", SOM_JS_DEFS)
        self.assertIn("clone.querySelectorAll('iframe').length", SOM_JS_DEFS)
        self.assertIn("(document.title || '')", SOM_JS_DEFS)

    def test_badges_and_masks_are_still_stripped_before_hashing(self):
        self.assertIn("const clone = body.cloneNode(true);", SOM_JS_DEFS)
        self.assertIn("'.' + BADGE_CLASS + ',.' + MASK_CLASS", SOM_JS_DEFS)

    def test_a_typed_value_is_never_hashed(self):
        # textContent is text nodes only: an input's current value is a property,
        # so a password typed into a field is not in the string that gets hashed.
        self.assertIn("clone.textContent", SOM_JS_DEFS)
        self.assertNotIn("clone.querySelectorAll('input').forEach((el) => el.value", SOM_JS_DEFS)


# ---------------------------------------------------------------------------
# 1.9 Commitments in both languages, and typed text the policy can see
# ---------------------------------------------------------------------------
class TestDestructivePatterns(unittest.TestCase):
    ENGLISH = (
        "Book a table",
        "Reserve now",
        "Reply",
        "Sell item",
        "Place bid",
        "Cancel",
        "Refund",
        "Sign contract",
        "Unsubscribe",
        "Deactivate account",
        "Terminate plan",
        "Deploy to production",
        "Merge pull request",
        "Erase data",
        "Wipe device",
        "Reset password",
        "Place order",
        "List for sale",
        "Close account",
        "Send message",
        "Respond",
        "Reservation details",
        "Bid now",
    )

    ARABIC_POSITIVE = (
        "احجز الآن",
        "حجز غرفة",
        "إلغاء الطلب",
        "الغاء الاشتراك",
        "رد",
        "الرد على الرسالة",
        "بيع الآن",
        "اعرض للبيع",
        "مزايدة",
        "سداد الفاتورة",
        "تبرع",
        "اشتراك",
        "اعتماد",
        "استرداد",
        "توقيع",
        "تعطيل",
        "إضافة رد",
        "أضف رد",
        "مزايده",
        "إلغي",
        "الغي",
        "أبيع",
        "ابيع",
        "بيع",
    )

    ARABIC_NEGATIVE = (
        "تردد",
        "طبيعي",
        "ربيع",
        "مورد",
        "برد",
        "ورد",
        "حجوزاتي",
        "صفحة الردود",
        "مبيعات",
        "فرد",
        "رداء",
    )

    def test_english_commitments_are_destructive(self):
        for label in self.ENGLISH:
            self.assertIsNotNone(looks_destructive(label), label)

    def test_arabic_commitments_are_destructive(self):
        for label in self.ARABIC_POSITIVE:
            self.assertIsNotNone(looks_destructive(label), label)

    def test_ordinary_arabic_words_are_not_destructive(self):
        for label in self.ARABIC_NEGATIVE:
            self.assertIsNone(looks_destructive(label), label)

    def test_a_benign_label_is_still_benign(self):
        for label in ("Need help?", "Email", "Sign in to continue", "Next page", ""):
            if label == "Sign in to continue":
                # "sign" is on the list deliberately: signing is a commitment.
                self.assertIsNotNone(looks_destructive(label))
                continue
            self.assertIsNone(looks_destructive(label), label)

    def test_the_existing_twenty_english_and_nine_arabic_patterns_are_intact(self):
        from core.browser.policy import DESTRUCTIVE_PATTERNS

        labels = [name for name, _pattern in DESTRUCTIVE_PATTERNS]
        for required in (
            "pay", "purchase", "checkout", "order", "buy", "transfer", "withdraw", "send",
            "submit", "publish", "post", "delete", "remove", "destroy", "confirm",
            "authorize", "grant", "approve", "subscribe", "donate",
            "checkout_ar", "purchase_ar", "transfer_ar", "withdraw_ar", "send_ar",
            "publish_ar", "delete_ar", "confirm_ar", "approve_ar",
        ):
            self.assertIn(required, labels)


class TestTypeTextDestructiveSignal(Phase4C0Mixin, unittest.IsolatedAsyncioTestCase):
    async def test_typing_a_commitment_without_enter_stays_guarded(self):
        page = self.page()
        operator = self.operator_with(page)
        await operator.observe(include_screenshot=False)
        result = await operator.type_text("buy now", selector="#email")
        self.assertEqual(result["risk"], GUARDED)

    async def test_typing_a_commitment_and_pressing_enter_is_critical_even_outside_a_form(self):
        page = self.page()
        operator = self.operator_with(page)
        await operator.observe(include_screenshot=False)
        with self.assertRaises(ApprovalRequiredError):
            await operator.type_text("delete account", selector="#help", press_enter=True)

    async def test_pressing_enter_in_a_form_is_still_critical(self):
        page = self.page()
        operator = self.operator_with(page)
        await operator.observe(include_screenshot=False)
        with self.assertRaises(ApprovalRequiredError):
            await operator.type_text("hello", selector="#email", press_enter=True)

    async def test_the_typed_text_never_enters_the_context(self):
        page = self.page()
        operator = self.operator_with(page)
        await operator.observe(include_screenshot=False)
        context = await operator._context_for(
            "type_text", text="delete account", selector="#help", press_enter=True
        )
        self.assertNotIn("delete account", json.dumps(context.args))
        self.assertTrue(context.args["text_destructive"])
        self.assertEqual(context.args["text_sha256"], hashlib.sha256(b"delete account").hexdigest())

    async def test_the_policy_still_reads_a_raw_text_argument_for_direct_callers(self):
        from core.browser.policy import ActionContext

        policy = BrowserPolicy(gate=AllowAllGate())
        context = ActionContext(
            action="type_text",
            url="https://example.com/x",
            domain="example.com",
            args={"text": "delete account", "press_enter": False},
        )
        self.assertEqual(policy.classify(context), CRITICAL)


if __name__ == "__main__":
    unittest.main()
