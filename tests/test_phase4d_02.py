"""Phase 4D-2 tests: the connector guards, offline.

No network, no API keys and no DNS: every transport here is a fake opener and
every resolver is a dictionary, so a test that passes proves the guard and not
the machine it ran on.
"""

from __future__ import annotations

import io
import json
import socket
import tempfile
import unittest
import urllib.error
from unittest import mock
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

import core.connectors as connectors
from core.approval import ActionBinding
from core.connectors import (
    BLOCKED_NETWORKS,
    ConnectorError,
    ConnectorAmbiguousWriteError,
    ConnectorPermanentError,
    ConnectorTransientError,
    FileDeliveryAdapter,
    GmailAdapter,
    GitHubAdapter,
    LocalCliApprovalChannel,
    SERVICE_HOSTS,
    TelegramAdapter,
    TelegramOwnerApprovalChannel,
    Transport,
    UrlGuard,
    classify_exception,
    classify_status,
)
from core.secrets import SecretRedactor


class FakeResponse:
    def __init__(self, body: bytes = b"{}", status: int = 200) -> None:
        self._body = body
        self.status = status

    def read(self, size: int = -1) -> bytes:
        return self._body if size < 0 else self._body[:size]

    def getcode(self) -> int:
        return self.status

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        return None


class FakeOpener:
    """Records the request it was given and answers with what the test set."""

    def __init__(self, *, body: bytes = b"{}", status: int = 200,
                 raises: Optional[BaseException] = None) -> None:
        self.body = body
        self.status = status
        self.raises = raises
        self.requests: List[Any] = []

    def open(self, request: Any, timeout: float = 0) -> FakeResponse:
        self.requests.append((request, timeout))
        if self.raises is not None:
            raise self.raises
        return FakeResponse(self.body, self.status)


def resolver_for(mapping: Mapping[str, List[str]]):
    def resolve(host: str) -> List[str]:
        return list(mapping.get(host, ["93.184.216.34"]))
    return resolve


class TestTheUrlGuard(unittest.TestCase):
    def guard(self, mapping: Optional[Mapping[str, List[str]]] = None) -> UrlGuard:
        return UrlGuard(resolver=resolver_for(mapping or {}))

    def test_https_only(self):
        with self.assertRaises(ConnectorPermanentError) as caught:
            self.guard().check("http://api.github.com/repos")
        self.assertIn("https only", str(caught.exception))

    def test_the_host_must_be_the_registered_one(self):
        with self.assertRaises(ConnectorPermanentError):
            self.guard().check("https://evil.test/repos")

    def test_a_host_that_merely_ends_with_an_allowed_name_is_refused(self):
        with self.assertRaises(ConnectorPermanentError):
            self.guard().check("https://api.github.com.evil.test/repos")

    def test_a_private_address_is_refused(self):
        with self.assertRaises(ConnectorPermanentError) as caught:
            self.guard({"api.github.com": ["10.0.0.7"]}).check("https://api.github.com/x")
        self.assertIn("may never reach", str(caught.exception))

    def test_the_metadata_address_is_refused(self):
        with self.assertRaises(ConnectorPermanentError):
            self.guard({"api.github.com": ["169.254.169.254"]}).check("https://api.github.com/x")

    def test_loopback_and_ipv6_loopback_are_refused(self):
        for address in ("127.0.0.1", "::1", "192.168.1.5", "fd00::1"):
            with self.assertRaises(ConnectorPermanentError, msg=address):
                self.guard({"api.github.com": [address]}).check("https://api.github.com/x")

    def test_a_public_address_passes(self):
        url = "https://api.github.com/repos"
        self.assertEqual(self.guard().check(url), url)

    def test_a_service_scoped_check_only_allows_its_own_host(self):
        with self.assertRaises(ConnectorPermanentError):
            self.guard().check("https://api.telegram.org/bot123/getMe", service="github")


class TestTheTransportRefusesRedirects(unittest.TestCase):
    def transport(self, opener: Any) -> Transport:
        return Transport(opener=opener, guard=UrlGuard(resolver=resolver_for({})))

    def test_a_301_to_an_allowed_host_is_refused(self):
        opener = FakeOpener(raises=urllib.error.HTTPError(
            "https://api.github.com/x", 301, "Moved", {}, io.BytesIO(b"")))
        with self.assertRaises(ConnectorPermanentError) as caught:
            self.transport(opener).send("GET", "https://api.github.com/x")
        self.assertIn("redirects are refused", str(caught.exception))

    def test_a_302_to_http_is_refused(self):
        opener = FakeOpener(raises=urllib.error.HTTPError(
            "https://api.github.com/x", 302, "Found", {}, io.BytesIO(b"")))
        with self.assertRaises(ConnectorPermanentError):
            self.transport(opener).send("GET", "https://api.github.com/x")

    def test_the_default_opener_refuses_a_redirect_rather_than_following_it(self):
        from core.connectors import _RefuseRedirects
        handler = _RefuseRedirects()
        self.assertIsNone(handler.redirect_request(
            None, None, 302, "Found", {}, "https://api.github.com/elsewhere"))

    def test_the_guard_runs_before_the_request_is_made(self):
        opener = FakeOpener()
        with self.assertRaises(ConnectorPermanentError):
            self.transport(opener).send("GET", "https://evil.test/x")
        self.assertEqual(opener.requests, [], "the request was sent before the guard refused it")


class TestTheTransportScrubsItsErrors(unittest.TestCase):
    def test_an_error_carrying_the_bot_token_url_is_scrubbed(self):
        token = "123456:secret-token-value"
        redactor = SecretRedactor({})
        redactor.add(token, "telegram_bot_token")
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        opener = FakeOpener(raises=urllib.error.URLError(f"failed to reach {url}"))
        transport = Transport(opener=opener, redactor=redactor,
                              guard=UrlGuard(resolver=resolver_for({})))
        with self.assertRaises(ConnectorError) as caught:
            transport.send("POST", url, service="telegram")
        self.assertNotIn(token, str(caught.exception))
        self.assertIn("REDACTED", str(caught.exception))

    def test_a_status_error_is_scrubbed_too(self):
        token = "123456:secret-token-value"
        redactor = SecretRedactor({})
        redactor.add(token, "telegram_bot_token")
        opener = FakeOpener(status=503)
        transport = Transport(opener=opener, redactor=redactor,
                              guard=UrlGuard(resolver=resolver_for({})))
        with self.assertRaises(ConnectorTransientError):
            transport.send("POST", f"https://api.telegram.org/bot{token}/sendMessage",
                           service="telegram")


class TestTheTransportCapsAndRedacts(unittest.TestCase):
    def test_a_response_over_the_cap_is_refused(self):
        opener = FakeOpener(body=b"x" * 200)
        transport = Transport(opener=opener, max_bytes=100, guard=UrlGuard(resolver=resolver_for({})))
        with self.assertRaises(ConnectorPermanentError) as caught:
            transport.send("GET", "https://api.github.com/x")
        self.assertIn("byte cap", str(caught.exception))

    def test_a_response_inside_the_cap_is_returned(self):
        opener = FakeOpener(body=b'{"ok":true}')
        transport = Transport(opener=opener, max_bytes=100, guard=UrlGuard(resolver=resolver_for({})))
        status, body = transport.send("GET", "https://api.github.com/x")
        self.assertEqual(status, 200)
        self.assertEqual(body, b'{"ok":true}')

    def test_a_timeout_value_that_cannot_work_is_refused(self):
        for timeout in (0, -1, 10_000):
            with self.assertRaises(ConnectorPermanentError, msg=timeout):
                Transport(timeout=timeout, guard=UrlGuard(resolver=resolver_for({})))


class TestTheErrorTaxonomy(unittest.TestCase):
    def test_429_and_the_gateway_family_are_transient(self):
        for status in (429, 502, 503, 504):
            self.assertIsInstance(classify_status(status), ConnectorTransientError, status)

    def test_a_client_error_is_permanent(self):
        for status in (400, 401, 403, 404, 422):
            self.assertIsInstance(classify_status(status), ConnectorPermanentError, status)

    def test_a_redirect_is_permanent_and_never_followed(self):
        for status in (301, 302, 307, 308):
            error = classify_status(status)
            self.assertIsInstance(error, ConnectorPermanentError, status)
            self.assertIn("redirects are refused", str(error))

    def test_a_read_timeout_on_a_write_is_ambiguous(self):
        error = classify_exception(socket.timeout("timed out"), method="POST")
        self.assertIsInstance(error, ConnectorAmbiguousWriteError)

    def test_a_read_timeout_on_a_read_is_transient(self):
        error = classify_exception(socket.timeout("timed out"), method="GET")
        self.assertIsInstance(error, ConnectorTransientError)

    def test_a_refused_connection_is_transient(self):
        error = classify_exception(urllib.error.URLError(ConnectionRefusedError("no")))
        self.assertIsInstance(error, ConnectorTransientError)

    def test_every_mutating_method_times_out_ambiguously(self):
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            self.assertIsInstance(classify_exception(TimeoutError("late"), method=method),
                                  ConnectorAmbiguousWriteError, method)


class FakeGmail:
    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []
        self.refreshed = 0
        self.stale = True

    def load_token(self) -> Dict[str, Any]:
        return {"access_token": "old", "expires_at": 0}

    def token_is_stale(self, token: Mapping[str, Any]) -> bool:
        return self.stale

    def refresh_token(self, token: Mapping[str, Any]) -> Dict[str, Any]:
        self.refreshed += 1
        return {"access_token": "new", "expires_at": 10 ** 12}

    def save_token(self, token: Mapping[str, Any]) -> None:
        self.token = dict(token)

    def access_token(self, force_refresh: bool = False) -> str:
        return "new"

    def api(self, method: str, path: str, payload: Any = None, params: Any = None,
            retry_auth: bool = True) -> Dict[str, Any]:
        self.calls.append({"method": method, "path": path, "payload": payload,
                           "retry_auth": retry_auth})
        return {"data": {"id": "x"}}


class TestTheGmailAdapter(unittest.TestCase):
    def test_every_mutating_call_turns_the_internal_retry_off(self):
        client = FakeGmail()
        adapter = GmailAdapter(client)
        adapter.create_draft("raw")
        adapter.send_draft("raw")
        adapter.delete_draft("draft-1")
        self.assertEqual([call["retry_auth"] for call in client.calls], [False, False, False])
        self.assertEqual([call["method"] for call in client.calls], ["POST", "POST", "DELETE"])

    def test_a_write_never_refreshes_the_token(self):
        client = FakeGmail()
        adapter = GmailAdapter(client)
        adapter.send_draft("raw")
        self.assertEqual(client.refreshed, 0, "a write refreshed the token and could re-send")

    def test_the_preflight_refreshes_before_any_write(self):
        client = FakeGmail()
        adapter = GmailAdapter(client)
        self.assertEqual(adapter.preflight_token(), "new")
        self.assertEqual(client.refreshed, 1)
        self.assertEqual(client.calls, [])


class FakeTelegram:
    def __init__(self, token: str = "123456:secret-token-value") -> None:
        self.token = token
        self.sent: List[Dict[str, Any]] = []

    def send_message(self, chat_id: Any, text: str) -> Dict[str, Any]:
        self.sent.append({"chat_id": chat_id, "text": text})
        return {"ok": True, "result": {"message_id": 1}}

    def url_for(self, method: str) -> str:
        return f"https://api.telegram.org/bot{self.token}/{method}"


class TestTheTelegramAdapter(unittest.TestCase):
    def test_the_bot_token_is_registered_and_scrubbed_from_a_url(self):
        redactor = SecretRedactor({})
        client = FakeTelegram()
        TelegramAdapter(client, redactor=redactor)
        self.assertNotIn("secret-token-value", redactor.redact(client.url_for("getMe")))

    def test_the_adapter_cannot_start_a_second_poller(self):
        adapter = TelegramAdapter(FakeTelegram(), redactor=SecretRedactor({}))
        for name in ("run", "poll_once", "get_updates"):
            self.assertFalse(hasattr(adapter, name), name)

    def test_a_client_without_a_token_is_refused(self):
        with self.assertRaises(ConnectorPermanentError):
            TelegramAdapter(FakeTelegram(token=""), redactor=SecretRedactor({}))

    def test_an_outbound_timeout_at_or_above_the_long_poll_is_refused(self):
        with self.assertRaises(ConnectorPermanentError):
            TelegramAdapter(FakeTelegram(), timeout=45.0, long_poll_timeout=30.0)


class FakeAudit:
    def __init__(self) -> None:
        self.entries: List[Dict[str, Any]] = []

    def append(self, event: str, **kwargs: Any) -> None:
        self.entries.append({"event": event, **kwargs})


class FakeGate:
    def __init__(self) -> None:
        self.granted: List[str] = []
        self.denied: List[str] = []

    def grant(self, token: str) -> bool:
        self.granted.append(token)
        return True

    def deny(self, token: str, reason: str = "") -> bool:
        self.denied.append(token)
        return True


class TestTheOwnerChannel(unittest.TestCase):
    def channel(self, **kwargs: Any) -> TelegramOwnerApprovalChannel:
        self.api = FakeTelegram()
        self.gate = FakeGate()
        self.audit = FakeAudit()
        options = {"owner_chat_id": 7, "owner_user_id": 11, "gate": self.gate,
                   "audit": self.audit}
        options.update(kwargs)
        return TelegramOwnerApprovalChannel(self.api, **options)

    def deliver(self, channel: TelegramOwnerApprovalChannel) -> None:
        channel.deliver_request(workflow_id="wf", step_name="send",
                                binding=ActionBinding(operation="send", target="owner"),
                                expires_at=1234.0, token_ref="ref-1", raw_token="raw-token-value")

    def test_it_fails_closed_without_an_integer_owner(self):
        for kwargs in ({"owner_chat_id": None}, {"owner_user_id": "11"},
                       {"owner_chat_id": True}, {"owner_user_id": 11.5}):
            with self.assertRaises(ConnectorPermanentError, msg=kwargs):
                self.channel(**kwargs)

    def test_the_token_is_never_in_the_message(self):
        channel = self.channel()
        self.deliver(channel)
        self.assertEqual(len(self.api.sent), 1)
        self.assertNotIn("raw-token-value", json.dumps(self.api.sent[0]))

    def test_a_foreign_actor_is_refused_and_audited(self):
        channel = self.channel()
        self.deliver(channel)
        update = {"callback_query": {"data": "approve:ref-1",
                                     "from": {"id": 999}, "chat": {"id": 7}}}
        self.assertIsNone(channel.handle_update(update))
        self.assertEqual(self.gate.granted, [])
        self.assertEqual(len(self.audit.entries), 1)
        self.assertEqual(self.audit.entries[0]["decision"], "deny")
        # The id, not an empty subject: a refusal that names nobody is not an audit.
        self.assertEqual(self.audit.entries[0]["subject"], "999")

    def test_a_foreign_actor_in_a_message_update_is_audited_with_its_id(self):
        channel = self.channel()
        self.deliver(channel)
        update = {"message": {"text": "approve", "from": {"id": 888}, "chat": {"id": 7}}}
        self.assertIsNone(channel.handle_update(update))
        self.assertEqual(self.audit.entries[0]["subject"], "888")

    def test_a_secret_in_the_target_is_redacted_in_the_message(self):
        secret = "ghp-abcdefghijklmnopqrstuvwxyz0123456789"
        redactor = SecretRedactor({})
        redactor.add(secret, "github_token")
        channel = self.channel(redactor=redactor)
        channel.deliver_request(workflow_id="wf", step_name="send",
                                binding=ActionBinding(operation="send", target=secret),
                                expires_at=1.0, token_ref="ref-1", raw_token="raw-token")
        self.assertNotIn(secret, json.dumps(self.api.sent[0]))

    def test_the_owner_approves_by_reference(self):
        channel = self.channel()
        self.deliver(channel)
        update = {"callback_query": {"data": "approve:ref-1",
                                     "from": {"id": 11}, "chat": {"id": 7}}}
        self.assertTrue(channel.handle_update(update))
        self.assertEqual(self.gate.granted, ["raw-token-value"])
        self.assertEqual(channel.pending, {}, "the token stayed in memory after the answer")

    def test_a_typed_reply_approves_the_only_pending_request(self):
        """The delivered question has no button, so a phone sends text, not a callback."""
        channel = self.channel()
        self.deliver(channel)
        update = {"message": {"text": "Approve", "from": {"id": 11}, "chat": {"id": 7}}}
        self.assertTrue(channel.handle_update(update))
        self.assertEqual(self.gate.granted, ["raw-token-value"])
        self.assertEqual(channel.pending, {})

    def test_a_typed_deny_refuses_it(self):
        channel = self.channel()
        self.deliver(channel)
        update = {"message": {"text": "deny", "from": {"id": 11}, "chat": {"id": 7}}}
        self.assertTrue(channel.handle_update(update))
        self.assertEqual(self.gate.denied, ["raw-token-value"])
        self.assertEqual(self.gate.granted, [])

    def test_the_arabic_words_are_answers_too(self):
        for word, attribute in (("موافق", "granted"), ("ارفض", "denied")):
            channel = self.channel()
            self.deliver(channel)
            update = {"message": {"text": word, "from": {"id": 11}, "chat": {"id": 7}}}
            self.assertTrue(channel.handle_update(update), msg=word)
            self.assertEqual(getattr(self.gate, attribute), ["raw-token-value"], msg=word)

    def test_chatter_is_not_an_approval(self):
        channel = self.channel()
        self.deliver(channel)
        update = {"message": {"text": "thanks, later", "from": {"id": 11}, "chat": {"id": 7}}}
        self.assertIsNone(channel.handle_update(update))
        self.assertEqual(self.gate.granted, [])
        self.assertEqual(self.gate.denied, [])

    def test_a_bare_reply_with_two_pending_approvals_is_refused(self):
        """A bare "approve" with two questions out would spend the wrong token."""
        channel = self.channel()
        self.deliver(channel)
        channel.deliver_request(workflow_id="wf2", step_name="send",
                                binding=ActionBinding(operation="send", target="owner"),
                                expires_at=1234.0, token_ref="ref-2", raw_token="raw-token-2")
        update = {"message": {"text": "approve", "from": {"id": 11}, "chat": {"id": 7}}}
        with self.assertRaises(ConnectorPermanentError):
            channel.handle_update(update)
        self.assertEqual(self.gate.granted, [])
        # Naming the reference resolves it.
        update = {"message": {"text": "approve ref-2", "from": {"id": 11}, "chat": {"id": 7}}}
        self.assertTrue(channel.handle_update(update))
        self.assertEqual(self.gate.granted, ["raw-token-2"])

    def test_the_owner_gets_a_confirmation_after_deciding(self):
        channel = self.channel()
        self.deliver(channel)
        update = {"message": {"text": "approve", "from": {"id": 11}, "chat": {"id": 7}}}
        channel.handle_update(update)
        self.assertEqual(len(self.api.sent), 2, "the question and then the answer")
        self.assertIn("approved", self.api.sent[1]["text"])
        self.assertNotIn("raw-token-value", json.dumps(self.api.sent))

    def test_an_unknown_reference_is_refused(self):
        channel = self.channel()
        update = {"callback_query": {"data": "approve:nope",
                                     "from": {"id": 11}, "chat": {"id": 7}}}
        with self.assertRaises(ConnectorPermanentError):
            channel.handle_update(update)


class TestTheCliChannel(unittest.TestCase):
    def test_the_summary_names_the_action_and_hides_the_token(self):
        handed: List[str] = []
        channel = LocalCliApprovalChannel(handed.append)
        channel.deliver_request(workflow_id="wf", step_name="send",
                                binding=ActionBinding(operation="send", target="owner"),
                                expires_at=99.0, token_ref="ref-1", raw_token="raw-token-value")
        summary = channel.delivered[0]["summary"]
        self.assertIn("workflow wf", summary)
        self.assertIn("send owner", summary)
        self.assertIn("ref-1", summary)
        self.assertNotIn("raw-token-value", summary)
        self.assertEqual(handed, ["raw-token-value"], "the token never reached the callback")

    def test_a_secret_in_the_target_is_redacted_in_the_summary(self):
        secret = "ghp-abcdefghijklmnopqrstuvwxyz0123456789"
        redactor = SecretRedactor({})
        redactor.add(secret, "github_token")
        channel = LocalCliApprovalChannel(lambda token: None, redactor=redactor)
        channel.deliver_request(workflow_id="wf", step_name="send",
                                binding=ActionBinding(operation="send", target=secret),
                                expires_at=1.0, token_ref="ref-1", raw_token="raw")
        self.assertNotIn(secret, channel.delivered[0]["summary"])


class FakeGitHub:
    timeout = 30.0

    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []

    def request(self, method: str, path: str, payload: Any = None) -> Dict[str, Any]:
        self.calls.append({"method": method, "path": path})
        return {"data": {"number": 1}}


class TestTheWrappingAdapters(unittest.TestCase):
    def test_the_github_adapter_calls_the_existing_client_once(self):
        client = FakeGitHub()
        adapter = GitHubAdapter(client)
        result = adapter.request("POST", "/repos/o/r/issues", payload={"title": "x"})
        self.assertEqual(len(client.calls), 1)
        self.assertTrue(result["ok"])

    def test_a_client_whose_timeout_is_unusable_is_refused(self):
        class Bad(FakeGitHub):
            timeout = 0.0
        with self.assertRaises(ConnectorPermanentError):
            GitHubAdapter(Bad())

    def test_the_browser_adapter_refuses_a_host_outside_the_list(self):
        class Operator:
            def navigate(self, url: str, workflow_id: str = "") -> Dict[str, Any]:
                return {"url": url}

        adapter = FileDeliveryAdapter.__mro__  # keep flake quiet about unused import
        from core.connectors import BrowserAdapter
        browser = BrowserAdapter(Operator(), allowed_domains=["example.com"])
        self.assertTrue(browser.fetch("https://example.com/page")["ok"])
        with self.assertRaises(ConnectorPermanentError):
            browser.fetch("https://evil.test/page")

    def test_the_delivery_adapter_uses_the_engines_own_root_check(self):
        class Delivery:
            def resolve_within(self, path: str) -> Path:
                if ".." in path:
                    raise ValueError("outside the root")
                return Path("/root") / path

        adapter = FileDeliveryAdapter(Delivery())
        self.assertEqual(adapter.stage("a.txt")["path"], "/root/a.txt")
        with self.assertRaises(ValueError):
            adapter.stage("../escape.txt")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()


class TestTheConnectionIsPinned(unittest.TestCase):
    """The address that was checked is the address that is connected to."""

    def transport(self, mapping: Mapping[str, List[str]]) -> Transport:
        return Transport(guard=UrlGuard(resolver=resolver_for(mapping)), timeout=5.0)

    def test_the_connection_goes_to_the_checked_address_and_nowhere_else(self):
        seen: List[Any] = []

        def fake_connect(address: Any, timeout: Any = None) -> Any:
            seen.append(address)
            raise OSError("refused by the test")

        with mock.patch.object(connectors.socket, "create_connection", fake_connect):
            with self.assertRaises(ConnectorError):
                self.transport({"api.github.com": ["93.184.216.34"]}).send(
                    "GET", "https://api.github.com/repos")
        self.assertEqual(seen, [("93.184.216.34", 443)])

    def test_no_second_lookup_happens_on_the_connect_path(self):
        calls: List[str] = []

        def counting_resolver(host: str) -> List[str]:
            calls.append(host)
            return ["93.184.216.34"]

        def fake_connect(address: Any, timeout: Any = None) -> Any:
            raise OSError("refused by the test")

        transport = Transport(guard=UrlGuard(resolver=counting_resolver), timeout=5.0)
        with mock.patch.object(connectors.socket, "create_connection", fake_connect):
            with mock.patch.object(connectors.socket, "getaddrinfo",
                                   side_effect=AssertionError("getaddrinfo was called")):
                with self.assertRaises(ConnectorError):
                    transport.send("GET", "https://api.github.com/repos")
        self.assertEqual(calls, ["api.github.com"], "the name was resolved more than once")

    def test_a_resolver_that_switches_answers_cannot_move_the_connection(self):
        answers = iter([["93.184.216.34"], ["10.0.0.7"], ["10.0.0.7"]])
        seen: List[Any] = []

        def switching(host: str) -> List[str]:
            return next(answers)

        def fake_connect(address: Any, timeout: Any = None) -> Any:
            seen.append(address)
            raise OSError("refused by the test")

        transport = Transport(guard=UrlGuard(resolver=switching), timeout=5.0)
        with mock.patch.object(connectors.socket, "create_connection", fake_connect):
            with self.assertRaises(ConnectorError):
                transport.send("GET", "https://api.github.com/repos")
        self.assertEqual(seen[0], ("93.184.216.34", 443),
                         "the connection moved to the second answer")

    def test_the_hostname_is_kept_for_sni(self):
        recorded: Dict[str, Any] = {}

        class FakeSocket:
            pass

        def fake_connect(address: Any, timeout: Any = None) -> Any:
            recorded["address"] = address
            return FakeSocket()

        def fake_wrap(self: Any, sock: Any, server_hostname: Any = None, **kwargs: Any) -> Any:
            recorded["server_hostname"] = server_hostname
            raise OSError("the handshake is not part of this test")

        with mock.patch.object(connectors.socket, "create_connection", fake_connect):
            with mock.patch.object(connectors.ssl.SSLContext, "wrap_socket", fake_wrap):
                with self.assertRaises(ConnectorError):
                    self.transport({"api.github.com": ["93.184.216.34"]}).send(
                        "GET", "https://api.github.com/repos")
        self.assertEqual(recorded["address"], ("93.184.216.34", 443))
        self.assertEqual(recorded["server_hostname"], "api.github.com",
                         "SNI must carry the name, not the address")

    def test_the_host_header_is_the_name(self):
        connection = connectors.PinnedHTTPSConnection("api.github.com", "93.184.216.34")
        self.assertEqual(connection.host, "api.github.com")
        self.assertEqual(connection._pinned_ip, "93.184.216.34")

    def test_a_resolution_with_no_usable_answer_is_refused(self):
        transport = Transport(guard=UrlGuard(resolver=resolver_for(
            {"api.github.com": ["10.0.0.7", "169.254.169.254"]})), timeout=5.0)
        with self.assertRaises(ConnectorPermanentError):
            transport.send("GET", "https://api.github.com/repos")

    def test_the_tls_context_still_checks_the_certificate(self):
        transport = Transport(guard=UrlGuard(resolver=resolver_for({})), timeout=5.0)
        self.assertTrue(transport.tls_context.check_hostname)
        self.assertEqual(transport.tls_context.verify_mode, connectors.ssl.CERT_REQUIRED)
