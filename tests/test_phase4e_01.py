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
            if self.path.split("?")[0] == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/file")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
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
