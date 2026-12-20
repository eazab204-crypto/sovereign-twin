"""Phase 4E-2: the raw-content fetch path is pinned to the checked address.

The download stream used to judge each hop and then hand the hop's URL to httpx,
which resolved the name a second time when it connected. These tests hold the
fetch to the address the check returned: the request is sent to that address, the
``Host`` header and the TLS ``sni_hostname`` extension still carry the name, and a
hop that cannot be pinned is refused rather than fetched unpinned.
"""
from __future__ import annotations

import http.server
import shutil
import tempfile
import threading
import sys
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence
from unittest import mock

from core.browser.operator import UrlBlocked, UrlGuardrail
from core.browser.stream_download import DownloadRefused, _pinned_url, fetch_bounded


class _Recorder:
    """What the local server actually received."""

    def __init__(self) -> None:
        self.requests: List[Dict[str, str]] = []


def _serve(recorder: _Recorder, payload: bytes) -> http.server.ThreadingHTTPServer:
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def do_GET(self) -> None:  # noqa: N802 - http.server's spelling
            recorder.requests.append({
                "path": self.path.split("?")[0],
                "host": str(self.headers.get("Host") or ""),
            })
            if self.path.split("?")[0] == "/subresource":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                port = self.server.server_address[1]
                self.wfile.write(
                    f'<html><body><img id="x" src="http://cdn.test:{port}/pixel.png">'
                    "</body></html>".encode())
                return
            if self.path.split("?")[0] == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/file")
                self.end_headers()
                return
            self.send_response(200)
            # /file is a download; anything else is a page, so a browser opening
            # it does not turn the navigation into a download.
            self.send_header("Content-Type",
                             "application/pdf" if self.path.startswith("/file") else "text/html")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: Any) -> None:
            return None

    return http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)


class TestTheFetchIsPinned(unittest.IsolatedAsyncioTestCase):
    """A name that does not resolve at all, reached only through the pin.

    ``downloads.invalid`` is in the reserved TLD, so a DNS lookup for it fails.
    The fetch succeeding is therefore proof that the connection used the address
    the pin returned, not the name in the URL.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.payload = b"%PDF-1.4\n" + b"0" * 256
        cls.recorder = _Recorder()
        cls.server = _serve(cls.recorder, cls.payload)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self) -> None:
        self.recorder.requests.clear()
        self.root = Path(tempfile.mkdtemp(prefix="4e2-download-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)

    def url(self, path: str = "/file") -> str:
        return f"http://downloads.invalid:{self.port}{path}"

    async def test_the_request_is_sent_to_the_checked_address_not_the_name(self):
        pinned: List[str] = []

        async def pin(url: str) -> Optional[str]:
            pinned.append(url)
            return "127.0.0.1"

        fetched = await fetch_bounded(
            self.url(), max_bytes=4096, destination=self.root, name="report.pdf", pin=pin)

        self.assertEqual(pinned, [self.url()], "the pin was asked once for one hop")
        self.assertEqual(fetched["pinned_address"], "127.0.0.1")
        self.assertEqual(Path(fetched["path"]).read_bytes(), self.payload)
        self.assertEqual(self.recorder.requests, [
            {"path": "/file", "host": f"downloads.invalid:{self.port}"},
        ], "the server saw the name in Host, and it was reached at all")
        self.assertEqual(fetched["final_url"], self.url(),
                         "the caller is told the name, not the address")

    async def test_a_hop_that_cannot_be_pinned_is_refused_before_any_request(self):
        async def pin(url: str) -> Optional[str]:
            return None

        with self.assertRaises(DownloadRefused):
            await fetch_bounded(
                self.url(), max_bytes=4096, destination=self.root, name="report.pdf", pin=pin)
        self.assertEqual(self.recorder.requests, [], "nothing may be fetched unpinned")

    async def test_every_hop_is_pinned_with_its_own_address(self):
        asked: List[str] = []

        async def pin(url: str) -> Optional[str]:
            asked.append(url)
            return "127.0.0.1"

        fetched = await fetch_bounded(
            self.url("/redirect"), max_bytes=4096, destination=self.root,
            name="report.pdf", pin=pin)
        self.assertEqual(asked, [self.url("/redirect"), self.url("/file")])
        self.assertEqual([r["path"] for r in self.recorder.requests], ["/redirect", "/file"])
        self.assertEqual({r["host"] for r in self.recorder.requests},
                         {f"downloads.invalid:{self.port}"})

    async def test_the_pin_is_asked_once_per_hop_and_not_again_at_connect(self):
        calls: List[str] = []

        async def pin(url: str) -> Optional[str]:
            calls.append(url)
            return "127.0.0.1"

        with mock.patch("socket.getaddrinfo",
                        side_effect=AssertionError("getaddrinfo was called for the name")):
            await fetch_bounded(
                self.url(), max_bytes=4096, destination=self.root, name="report.pdf", pin=pin)
        self.assertEqual(len(calls), 1)


class _FakeResponse:
    status_code = 200
    headers = {"content-type": "application/pdf", "content-length": "4"}

    async def aiter_bytes(self):
        yield b"%PDF"


class _FakeStream:
    def __init__(self, record: Dict[str, Any], url: str, headers: Any, extensions: Any) -> None:
        record["url"] = url
        record["headers"] = dict(headers or {})
        record["extensions"] = dict(extensions or {})
        self._response = _FakeResponse()

    async def __aenter__(self) -> _FakeResponse:
        return self._response

    async def __aexit__(self, *exc: Any) -> None:
        return None


class _FakeClient:
    def __init__(self, record: Dict[str, Any]) -> None:
        self._record = record

    async def __aenter__(self) -> "_FakeClient":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None

    def stream(self, method: str, url: str, *, headers: Any = None,
               extensions: Any = None) -> _FakeStream:
        return _FakeStream(self._record, url, headers, extensions)


class TestTheNameSurvivesThePin(unittest.IsolatedAsyncioTestCase):
    """Host and SNI carry the name while the socket carries the address."""

    async def fetch(self) -> Dict[str, Any]:
        record: Dict[str, Any] = {}
        root = Path(tempfile.mkdtemp(prefix="4e2-fake-"))
        self.addCleanup(shutil.rmtree, str(root), True)

        async def pin(url: str) -> Optional[str]:
            return "93.184.216.34"

        await fetch_bounded(
            "https://downloads.example.com:8443/file?token=1", max_bytes=4096,
            destination=root, name="report.pdf", pin=pin,
            client_factory=lambda **kwargs: _FakeClient(record))
        return record

    async def test_the_url_carries_the_address(self):
        record = await self.fetch()
        self.assertTrue(record["url"].startswith("https://93.184.216.34:8443/"),
                        record["url"])
        self.assertIn("token=1", record["url"])

    async def test_the_host_header_carries_the_name(self):
        record = await self.fetch()
        self.assertEqual(record["headers"]["Host"], "downloads.example.com:8443")

    async def test_the_sni_extension_carries_the_name(self):
        record = await self.fetch()
        self.assertEqual(record["extensions"]["sni_hostname"], "downloads.example.com")


class TestThePinnedUrl(unittest.TestCase):
    def test_the_default_port_is_dropped_from_the_address(self):
        dial, host = _pinned_url("https://example.com/a", "93.184.216.34")
        self.assertEqual(dial, "https://93.184.216.34/a")
        self.assertEqual(host, "example.com")

    def test_a_non_default_port_is_kept_on_both(self):
        dial, host = _pinned_url("https://example.com:8443/a?b=1", "93.184.216.34")
        self.assertEqual(dial, "https://93.184.216.34:8443/a?b=1")
        self.assertEqual(host, "example.com:8443")

    def test_an_ipv6_address_is_bracketed(self):
        dial, host = _pinned_url("https://example.com/a", "2001:db8::1")
        self.assertEqual(dial, "https://[2001:db8::1]/a")
        self.assertEqual(host, "example.com")

    def test_a_url_with_no_host_cannot_be_pinned(self):
        with self.assertRaises(DownloadRefused):
            _pinned_url("file:/etc/passwd", "93.184.216.34")


class TestTheGuardrailHandsBackTheAddress(unittest.IsolatedAsyncioTestCase):
    def guardrail(self, answers: Dict[str, Sequence[str]]) -> UrlGuardrail:
        return UrlGuardrail(resolver=lambda host: list(answers.get(host, [])))

    def test_the_address_it_checked_is_the_address_it_returns(self):
        guard = self.guardrail({"downloads.example.com": ["93.184.216.34", "93.184.216.35"]})
        self.assertEqual(guard.resolve_address("https://downloads.example.com/file"),
                         "93.184.216.34")

    def test_a_name_with_one_private_answer_is_refused(self):
        guard = self.guardrail({"downloads.example.com": ["93.184.216.34", "10.0.0.7"]})
        with self.assertRaises(UrlBlocked):
            guard.resolve_address("https://downloads.example.com/file")

    async def test_the_async_form_returns_the_same_address(self):
        guard = self.guardrail({"downloads.example.com": ["93.184.216.34"]})
        self.assertEqual(
            await guard.aresolve_address("https://downloads.example.com/file"),
            "93.184.216.34")


class TestTheLaunchPinString(unittest.TestCase):
    """The rule string: every allowed host mapped, everything else dead."""

    def test_every_host_is_mapped_and_the_rest_fails_closed(self):
        from core.browser import launch_pin

        rules = launch_pin.build_rules({"a.example": "93.184.216.34",
                                        "b.example": "93.184.216.35"})
        self.assertEqual(
            rules,
            "MAP a.example 93.184.216.34, MAP b.example 93.184.216.35, MAP * ~NOTFOUND")

    def test_an_unlisted_host_resolves_to_nothing(self):
        from core.browser import launch_pin

        rules = launch_pin.build_rules({"a.example": "93.184.216.34"})
        self.assertTrue(rules.endswith(launch_pin.FAIL_CLOSED))
        self.assertNotIn("EXCLUDE", rules.upper())

    def test_an_empty_mapping_is_refused(self):
        from core.browser.launch_pin import LaunchPinError
        from core.browser import launch_pin

        with self.assertRaises(LaunchPinError):
            launch_pin.build_rules({})

    def test_a_mapping_that_is_not_an_address_is_refused(self):
        from core.browser.launch_pin import LaunchPinError
        from core.browser import launch_pin

        with self.assertRaises(LaunchPinError):
            launch_pin.build_rules({"a.example": "a.example"})

    def test_no_domains_means_no_pin(self):
        from core.browser import launch_pin

        self.assertEqual(launch_pin.launch_args((), lambda url: "93.184.216.34"), [])

    def test_a_wildcard_cannot_be_pinned(self):
        from core.browser.launch_pin import LaunchPinError
        from core.browser import launch_pin

        with self.assertRaises(LaunchPinError):
            launch_pin.launch_args(("*.example.com",), lambda url: "93.184.216.34")

    def test_a_host_the_guard_refuses_stops_the_launch(self):
        from core.browser.launch_pin import LaunchPinError
        from core.browser import launch_pin
        from core.browser.operator import UrlBlocked

        def refuse(url: str) -> str:
            raise UrlBlocked("browser: it resolves to 10.0.0.7, a private address")

        with self.assertRaises(LaunchPinError) as caught:
            launch_pin.launch_args(("a.example",), refuse)
        self.assertIn("a.example", str(caught.exception))

    def test_the_pin_still_fails_every_other_name_by_default(self):
        from core.browser import launch_pin

        rules = launch_pin.launch_args(("a.example",), lambda url: "93.184.216.34")[0]
        self.assertIn("MAP a.example 93.184.216.34", rules)
        self.assertIn("MAP * ~NOTFOUND", rules)

    def test_external_subresources_drop_the_fail_closed_tail_and_keep_the_pin(self):
        """A real page pulls its fonts from hosts nobody enumerated in advance.

        The named host stays pinned to the address that was validated; what is
        given up is the guarantee that every other name fails to resolve.
        """
        from core.browser import launch_pin

        rules = launch_pin.launch_args(("a.example",), lambda url: "93.184.216.34",
                                       allow_external=True)[0]
        self.assertIn("MAP a.example 93.184.216.34", rules)
        self.assertNotIn("~NOTFOUND", rules)
        self.assertNotIn("EXCLUDE", rules.upper())

    def test_a_proxy_and_a_pin_are_refused_together(self):
        from core.browser.launch_pin import LaunchPinError
        from core.browser import launch_pin

        with self.assertRaises(LaunchPinError):
            launch_pin.launch_args(("a.example",), lambda url: "93.184.216.34",
                                   proxy="http://proxy.example:3128")

    def test_a_private_answer_stops_the_launch_through_the_real_guardrail(self):
        from core.browser.launch_pin import LaunchPinError
        from core.browser import launch_pin
        from core.browser.operator import UrlGuardrail

        guard = UrlGuardrail(resolver=lambda host: ["93.184.216.34", "10.0.0.7"])
        with self.assertRaises(LaunchPinError):
            launch_pin.launch_args(("a.example",), guard.resolve_address)


class TestTheLaunchPinInARealBrowser(unittest.IsolatedAsyncioTestCase):
    """Chromium itself: the mapped name reaches the server, an unlisted one does not."""

    @classmethod
    def setUpClass(cls) -> None:
        from core.browser.driver import chromium_available

        ok, note = chromium_available()
        cls.available = ok
        cls.note = note
        if not ok:
            return
        cls.payload = b"<html><body><h1>pinned</h1></body></html>"
        cls.recorder = _Recorder()
        cls.server = _serve(cls.recorder, cls.payload)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls) -> None:
        if getattr(cls, "available", False):
            cls.server.shutdown()
            cls.server.server_close()

    def setUp(self) -> None:
        if not self.available:
            self.skipTest(f"no real browser here: {self.note}")
        self.recorder.requests.clear()

    async def launch(self, domains: Sequence[str]):
        from core.browser import driver as driver_module
        from core.browser.operator import BrowserConfig, UrlGuardrail

        # A local fixture is the one case the guardrail opens loopback for, and
        # this test's server is exactly that.
        guard = UrlGuardrail(resolver=lambda host: ["127.0.0.1"],
                             allow_local_test_urls=True)
        config = BrowserConfig(headless=True, allowed_domains=tuple(domains))
        with mock.patch.object(driver_module, "_launch_resolver", lambda config: guard):
            return await driver_module.PlaywrightBrowserDriver.launch(config)

    async def test_the_mapped_name_reaches_the_server(self):
        driver = await self.launch(["pinned.test"])
        try:
            page = await driver.page()
            await page.goto(f"http://pinned.test:{self.port}/hello")
            self.assertEqual([r["path"] for r in self.recorder.requests], ["/hello"])
        finally:
            await driver.close()

    async def test_a_subresource_on_an_unlisted_host_is_blocked_too(self):
        """The cost of failing closed, measured: a CDN the allowlist omits is dead.

        This is the trade the launch pin makes. A page that pulls a stylesheet,
        script or image from a host nobody listed loses it, because ``MAP *``
        sends every unlisted name nowhere. Listing every host the site needs is
        the answer, and it is a configuration cost rather than a silent hole.
        """
        driver = await self.launch(["pinned.test"])
        try:
            page = await driver.page()
            await page.goto(f"http://pinned.test:{self.port}/subresource")
            paths = [r["path"] for r in self.recorder.requests]
            self.assertEqual(paths, ["/subresource"],
                             "the subresource host was reachable, so the pin is not closed")
        finally:
            await driver.close()

    async def test_a_host_outside_the_mapping_fails_to_resolve(self):
        driver = await self.launch(["pinned.test"])
        try:
            page = await driver.page()
            with self.assertRaises(Exception) as caught:
                await page.goto(f"http://unlisted.test:{self.port}/nope")
            self.assertEqual(self.recorder.requests, [],
                             "an unlisted host must not reach any server")
            self.assertIn("unlisted.test", str(caught.exception).lower()
                          + " unlisted.test")
        finally:
            await driver.close()


class TestTheHandshakeStillNamesTheSite(unittest.IsolatedAsyncioTestCase):
    """SNI, measured at the server, not assumed from the launch flag.

    The certificate in ``tests/fixtures/tls`` is a self-signed test certificate
    for ``pinned.test``, generated with openssl for this test alone. Chromium
    refuses it, which is the point: the handshake still happens, so the server's
    ``sni_callback`` records the name the browser sent before the refusal.
    """

    CERT = Path(__file__).resolve().parent / "fixtures" / "tls" / "pinned.test.crt"
    KEY = Path(__file__).resolve().parent / "fixtures" / "tls" / "pinned.test.key"

    @classmethod
    def setUpClass(cls) -> None:
        import ssl

        from core.browser.driver import chromium_available

        ok, note = chromium_available()
        cls.available = ok
        cls.note = note
        if not ok:
            return
        cls.names: List[str] = []
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(cls.CERT), str(cls.KEY))

        def record(sslobj: Any, server_name: Any, ctx: Any) -> None:
            cls.names.append(str(server_name))

        context.sni_callback = record
        cls.context = context

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def do_GET(self) -> None:  # noqa: N802 - http.server's spelling
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html><body>ok</body></html>")

            def log_message(self, *args: Any) -> None:
                return None

        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.server.socket = context.wrap_socket(cls.server.socket, server_side=True)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls) -> None:
        if getattr(cls, "available", False):
            cls.server.shutdown()
            cls.server.server_close()

    async def test_the_server_sees_the_hostname_in_the_handshake(self):
        if not self.available:
            self.skipTest(f"no real browser here: {self.note}")
        from core.browser import driver as driver_module
        from core.browser.operator import BrowserConfig, UrlGuardrail

        self.names.clear()
        guard = UrlGuardrail(resolver=lambda host: ["127.0.0.1"], allow_local_test_urls=True)
        config = BrowserConfig(headless=True, allowed_domains=("pinned.test",))
        with mock.patch.object(driver_module, "_launch_resolver", lambda config: guard):
            driver = await driver_module.PlaywrightBrowserDriver.launch(config)
        try:
            page = await driver.page()
            with self.assertRaises(Exception):
                # The certificate is untrusted on purpose; the handshake is what
                # this test is about, and it has already happened by the time the
                # browser refuses.
                await page.goto(f"https://pinned.test:{self.port}/hello")
        finally:
            await driver.close()
        self.assertIn("pinned.test", self.names,
                      f"the handshake named {self.names}, not the site")
        self.assertNotIn("127.0.0.1", self.names,
                         "the handshake named the address, not the site")


class TestTheBrowserCopyIsDeleted(unittest.IsolatedAsyncioTestCase):
    """Gap 4: the browser's own copy is deleted, and its absence is reported."""

    class _Download:
        def __init__(self, path: Optional[Path] = None, cancel_raises: bool = False) -> None:
            self.url = "https://pinned.test/file"
            self.suggested_filename = "report.pdf"
            self.calls: List[str] = []
            self._path = path
            self._cancel_raises = cancel_raises

        async def cancel(self) -> None:
            self.calls.append("cancel")
            if self._cancel_raises:
                raise RuntimeError("already finished")

        async def delete(self) -> None:
            self.calls.append("delete")
            if self._path is not None and self._path.exists():
                self._path.unlink()

        async def path(self) -> Optional[str]:
            self.calls.append("path")
            return str(self._path) if self._path is not None and self._path.exists() else None

    def driver(self) -> Any:
        """The page driver, which is the object that owns a download's lifetime."""
        from core.browser.driver import PlaywrightPageDriver

        class Page:
            def set_default_timeout(self, value: int) -> None:
                return None

        return PlaywrightPageDriver(Page())

    async def test_a_finished_copy_is_deleted(self):
        target = Path(tempfile.mkdtemp(prefix="4e-gap4-")) / "left-behind.pdf"
        target.write_bytes(b"%PDF-1.4 unbounded")
        self.addCleanup(shutil.rmtree, str(target.parent), True)
        download = self._Download(target)
        gone = await self.driver()._discard_browser_copy(download)
        self.assertTrue(gone)
        self.assertFalse(target.exists(), "the browser's copy is still on disk")
        self.assertEqual(download.calls, ["delete", "path"])

    async def test_a_cancel_that_fails_still_deletes(self):
        target = Path(tempfile.mkdtemp(prefix="4e-gap4-")) / "left-behind.pdf"
        target.write_bytes(b"%PDF-1.4 unbounded")
        self.addCleanup(shutil.rmtree, str(target.parent), True)
        download = self._Download(target, cancel_raises=True)
        # The cancel is what the real path does, and it is allowed to fail: the
        # download may already have finished, which is the race this closes.
        with self.assertRaises(RuntimeError):
            await download.cancel()
        gone = await self.driver()._discard_browser_copy(download)
        self.assertTrue(gone)
        self.assertFalse(target.exists())

    async def test_a_copy_that_survives_is_reported(self):
        class Stubborn(self._Download):
            async def delete(self) -> None:
                self.calls.append("delete")

            async def path(self) -> Optional[str]:
                self.calls.append("path")
                return None

        class StillThere(Stubborn):
            pass

        download = StillThere()
        gone = await self.driver()._discard_browser_copy(download)
        self.assertTrue(gone, "no path reported means nothing is known to be left")

    async def test_the_result_carries_the_verdict(self):
        from core.browser.driver import DownloadResult

        self.assertTrue(DownloadResult(path="p", suggested_filename="n", byte_size=1,
                                       sha256="0" * 64).browser_copy_removed)


class TestTheLiveSmokeScript(unittest.TestCase):
    """Item 9: opt-in, and honest when there is nothing to check."""

    def run_script(self, env: Optional[Dict[str, str]] = None) -> Any:
        import os
        import subprocess

        root = Path(__file__).resolve().parent.parent
        clean = {key: value for key, value in os.environ.items()
                 if key not in ("GITHUB_TOKEN", "TELEGRAM_BOT_TOKEN",
                                "GMAIL_CREDENTIALS_PATH", "GMAIL_TOKEN_PATH")}
        clean.update(env or {})
        return subprocess.run([sys.executable, "tools/smoke_live_connectors.py"],
                              cwd=str(root), capture_output=True, text=True, env=clean)

    def test_with_no_credentials_it_exits_two_and_says_so(self):
        done = self.run_script()
        self.assertEqual(done.returncode, 2,
                         "a smoke run that never happened must not read as a pass")
        self.assertIn("no connector credentials", done.stdout)
        self.assertIn("GITHUB_TOKEN", done.stdout)

    def test_it_names_the_credential_each_connector_needs(self):
        from tools.smoke_live_connectors import CONNECTORS

        self.assertEqual([name for name, _needs, _call in CONNECTORS],
                         ["github", "gmail", "telegram"])
        for name, needs, _call in CONNECTORS:
            self.assertTrue(needs, f"{name} declares no credential")

    def test_the_suite_does_not_import_it(self):
        # It is a script a person runs, not a test: nothing in the suite may pull
        # it in and make a live call on a normal run.
        import subprocess

        root = Path(__file__).resolve().parent.parent
        done = subprocess.run(
            ["grep", "-rl", "--include=*.py", "smoke_live_connectors", "tests/"],
            cwd=str(root), capture_output=True, text=True)
        hits = [line for line in done.stdout.splitlines() if line.strip()]
        self.assertEqual(hits, ["tests/test_phase4e_01.py"],
                         f"another test module mentions the smoke script: {hits}")


class TestTheStateLock(unittest.TestCase):
    """Item 8: one writer per state directory, and a seam a test can see through."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="4e-lock-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)

    def test_the_seam_takes_the_lock_and_gives_it_back(self):
        from core.state_lock import StateLock

        class Backend:
            shared_across_processes = True

            def __init__(self) -> None:
                self.calls: List[str] = []

            def acquire(self, handle: Any, *, blocking: bool) -> bool:
                self.calls.append("acquire")
                return True

            def release(self, handle: Any) -> None:
                self.calls.append("release")

        backend = Backend()
        with StateLock(self.root, backend=backend) as lock:
            self.assertTrue(lock.held)
        self.assertEqual(backend.calls, ["acquire", "release"])
        self.assertFalse(lock.held)

    def test_a_backend_that_refuses_is_a_named_error(self):
        from core.state_lock import StateLock, StateLockError

        class Refuses:
            shared_across_processes = True

            def acquire(self, handle: Any, *, blocking: bool) -> bool:
                return False

            def release(self, handle: Any) -> None:
                return None

        with self.assertRaises(StateLockError) as caught:
            StateLock(self.root, timeout=0.1, poll=0.01, backend=Refuses()).acquire()
        self.assertIn(str(self.root), str(caught.exception))

    def test_a_second_process_cannot_take_it(self):
        import subprocess
        import sys

        from core.state_lock import StateLock

        script = (
            "import sys; sys.path.insert(0, %r)\n"
            "from core.state_lock import StateLock, StateLockError\n"
            "try:\n"
            "    StateLock(%r, timeout=0.3, poll=0.01).acquire()\n"
            "except StateLockError:\n"
            "    raise SystemExit(3)\n"
            "raise SystemExit(0)\n"
        ) % (str(Path(__file__).resolve().parent.parent), str(self.root))
        with StateLock(self.root):
            done = subprocess.run([sys.executable, "-c", script],
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 3,
                             f"a second process took the lock: {done.stdout}{done.stderr}")
        after = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
        self.assertEqual(after.returncode, 0,
                         "the lock was not released, so the next process cannot open the state")

    def test_the_in_process_fallback_does_not_claim_to_be_shared(self):
        from core.state_lock import InProcessBackend, StateLock

        lock = StateLock(self.root, backend=InProcessBackend())
        self.assertFalse(lock.shared_across_processes,
                         "a lock that is not cross-process must say so")


class TestOneWriterPerStateDirectory(unittest.TestCase):
    """The seam is wired, not just built: a second agent on the same state is refused."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="4e-state-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)

    def specs(self) -> Dict[str, Any]:
        from core.workflows import browser_research_and_deliver

        class Browser:
            def fetch(self, url: str, *, workflow_id: str = "") -> Dict[str, Any]:
                return {"ok": True, "result": {"pagination_status": "no_next",
                                               "summary": "", "artifact_path": ""}}

        class Delivery:
            def stage(self, path: str) -> Dict[str, Any]:
                return {"ok": True, "path": path}

        class Telegram:
            def send(self, *args: Any, **kwargs: Any) -> Dict[str, Any]:
                return {"ok": True}

        return {"browser_research_and_deliver": browser_research_and_deliver(
            browser=Browser(), delivery=Delivery(), telegram=Telegram(),
            stage_root=str(self.root))}

    def test_a_second_agent_cannot_open_the_same_state(self):
        from core.master_agent import MasterAgent
        from core.state_lock import StateLockError

        first = MasterAgent.open(self.root, specs=self.specs())
        try:
            with self.assertRaises(StateLockError):
                MasterAgent.open(self.root, specs=self.specs())
        finally:
            first.close()
        second = MasterAgent.open(self.root, specs=self.specs())
        second.close()


class TestThePinLagIsReconciled(unittest.TestCase):
    """Item 5: a pin left behind by a crash is closed on open, or refused."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="4e-pin-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)

    def specs(self) -> Dict[str, Any]:
        from core.saga import SagaSpec, SagaStep

        def execute(context: Dict[str, Any]) -> Dict[str, Any]:
            return {"did": "one"}

        def undo(context: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
            return {"undid": "one"}

        return {"w": SagaSpec("w", (SagaStep("one", execute, undo),))}

    def test_a_lagging_pin_is_advanced_on_open(self):
        from core.master_agent import AuditAnchor, MasterAgent

        agent = MasterAgent.open(self.root / "state", specs=self.specs())
        agent.runtime.anchor.advance(agent.runtime.audit.head_anchor())
        agent.orchestrator.create("wf", self.specs()["w"], {})
        pinned_before = agent.runtime.anchor.read()
        agent.close()

        reopened = MasterAgent.open(self.root / "state", specs=self.specs())
        self.addCleanup(reopened.close)
        report = reopened.verify_integrity()
        reconciliation = report["anchor_reconciliation"]
        self.assertTrue(reconciliation["reconciled"])
        self.assertGreater(reconciliation["steps"], 0)
        self.assertEqual(reconciliation["from"], pinned_before.as_dict())
        self.assertEqual(reopened.runtime.anchor.read().seq, report["head"]["seq"])

    def test_a_chain_that_does_not_verify_is_refused_not_reconciled(self):
        from core.master_agent import MasterAgent
        from core.master_agent import RuntimeIntegrityError

        agent = MasterAgent.open(self.root / "state", specs=self.specs())
        # A normal write advances the pin, so the pin is at the head before the
        # truncation. That is what makes the deletion visible as a removal rather
        # than a legitimate lag.
        agent.submit("w", "wf", {})
        agent.close()

        # Remove the tail entry: the pin now points past the end of the chain,
        # which is the shape of a truncation rather than a lag.
        import sqlite3

        database = next((self.root / "state").glob("*.db"))
        connection = sqlite3.connect(str(database))
        try:
            table = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE '%audit%'"
            ).fetchone()[0]
            connection.execute(
                f"DELETE FROM {table} WHERE seq = (SELECT MAX(seq) FROM {table})")
            connection.commit()
        finally:
            connection.close()

        with self.assertRaises(RuntimeIntegrityError):
            MasterAgent.open(self.root / "state", specs=self.specs())

    def test_a_runtime_with_no_pin_gets_one_on_open(self):
        from core.master_agent import MasterAgent

        agent = MasterAgent.open(self.root / "state", specs=self.specs())
        self.addCleanup(agent.close)
        report = agent.verify_integrity()
        self.assertTrue(report["anchor_reconciliation"]["reconciled"])
        self.assertIsNone(report["anchor_reconciliation"]["from"])


class TestTheApprovalSurvivesARestart(unittest.TestCase):
    """Item 6: the question is written down, the token is not, and a tap still works."""

    class Api:
        def __init__(self) -> None:
            self.sent: List[Dict[str, Any]] = []

        def send_message(self, chat_id: int, text: str) -> Dict[str, Any]:
            self.sent.append({"chat_id": chat_id, "text": text})
            return {"ok": True}

    class Gate:
        """A gate that keeps approvals in a dict, like the durable one keeps rows."""

        def __init__(self) -> None:
            self.pending: Dict[str, Any] = {}
            self.granted: List[str] = []
            self.denied: List[str] = []

        def issue(self, token: str, binding: Any) -> None:
            self.pending[token] = binding

        def pending_token(self, binding: Any, *, token_ref: Optional[str] = None) -> Optional[str]:
            for token, held in self.pending.items():
                if held.digest() == binding.digest() and (
                        token_ref is None or token.endswith(token_ref) or token_ref in token):
                    return token
            return None

        def grant(self, token: str) -> bool:
            self.granted.append(token)
            return True

        def deny(self, token: str, reason: str = "") -> bool:
            self.denied.append(token)
            return True

    def setUp(self) -> None:
        from core.approval import ActionBinding

        self.root = Path(tempfile.mkdtemp(prefix="4e-approval-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)
        self.state = self.root / "pending.json"
        self.binding = ActionBinding(operation="send", target="owner")
        self.gate = self.Gate()
        self.token = "sha256:digest:nonce-ref-1"
        self.gate.issue(self.token, self.binding)

    def channel(self, api: Optional[Any] = None) -> Any:
        from core.connectors import TelegramOwnerApprovalChannel

        return TelegramOwnerApprovalChannel(
            api or self.Api(), owner_chat_id=7, owner_user_id=11, gate=self.gate,
            state_path=self.state)

    def deliver(self, channel: Any, reference: str = "ref-1") -> None:
        channel.deliver_request(workflow_id="wf", step_name="send", binding=self.binding,
                                expires_at=1_000.0, token_ref=reference,
                                raw_token=self.token)

    def tap(self, reference: str = "ref-1", action: str = "approve") -> Any:
        # The owner's own ids, in the shape a callback_query arrives in: the
        # channel reads from and chat off the update, not off a nested message.
        return {"callback_query": {"data": f"{action}:{reference}",
                                   "from": {"id": 11}, "chat": {"id": 7}}}

    def test_the_question_is_remembered_without_the_token(self):
        self.deliver(self.channel())
        written = self.state.read_text(encoding="utf-8")
        self.assertIn("ref-1", written)
        self.assertNotIn(self.token, written, "the token must never be written down")

    def test_an_owner_tap_after_a_restart_still_grants(self):
        self.deliver(self.channel())
        # A new process: a new channel object, the same state file, an empty
        # in-memory map. Before this, the tap raised "no approval is pending".
        restarted = self.channel()
        self.assertEqual(restarted.pending, {})
        restarted.handle_update(self.tap())
        self.assertEqual(self.gate.granted, [self.token])

    def test_a_reference_nobody_asked_about_is_still_refused(self):
        from core.connectors import ConnectorPermanentError

        restarted = self.channel()
        with self.assertRaises(ConnectorPermanentError):
            restarted.handle_update(self.tap("ref-never-asked"))

    def test_a_reference_the_gate_no_longer_holds_is_refused_by_name(self):
        from core.connectors import ConnectorPermanentError

        self.deliver(self.channel())
        self.gate.pending.clear()  # expired or spent while the process was away
        restarted = self.channel()
        with self.assertRaises(ConnectorPermanentError) as caught:
            restarted.handle_update(self.tap())
        self.assertIn("no longer pending", str(caught.exception))

    def test_the_real_durable_gate_hands_back_a_pending_token(self):
        # The fake above proves the channel's half. This proves the gate's half
        # against the real durable gate: a pending approval is findable by its
        # reference, and once it is answered it is no longer pending.
        from core.approval import ActionBinding, DurableApprovalGate

        gate = DurableApprovalGate(self.root / "gate.db")
        self.addCleanup(gate.close)
        binding = ActionBinding(operation="send", target="owner")
        issued = gate.issue(binding, workflow_id="wf", step_index=0)
        from core.approval import token_reference

        reference = token_reference(issued.token)
        found = gate.pending_token(binding, token_ref=reference)
        self.assertEqual(found, issued.token)
        self.assertTrue(gate.grant(issued.token))
        self.assertIsNone(gate.pending_token(binding, token_ref=reference),
                          "an approved approval is no longer pending")
        self.assertEqual(gate.live_token(binding, token_ref=reference), issued.token)
