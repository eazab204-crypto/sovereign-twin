"""Phase 4D-2: hardened adapters around the modules that already exist.

Nothing here speaks HTTP on its own account. Each adapter wraps a client the
repository already has - ``tools/github_connector.py``, ``tools/gmail_connector.py``,
``integrations/telegram_bot.py``, the 4C browser operator and the file delivery
engine - and adds the four rules a saga needs from a connector:

* **one attempt per write.** A saga retries only idempotent steps, so an adapter
  that retries a POST behind its back makes the saga's retry accounting a lie.
  Gmail's own 401 re-send is switched off at every mutating call site.
* **a closed set of hosts over https**, checked on the URL actually requested,
  with redirects refused rather than followed, and loopback/private/link-local/
  metadata addresses rejected.
* **a typed failure**: transient (retryable), permanent (never), or ambiguous
  (the bytes may have arrived - never retried automatically).
* **redaction and a byte cap** before anything reaches a saga step.

The transports are injectable, so every test in ``tests/test_phase4d_02.py`` runs
offline with no network and no API keys.
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import os
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Protocol, Tuple

from core.approval import ActionBinding
from core.secrets import SecretRedactor


# --------------------------------------------------------------------- errors
class ConnectorError(RuntimeError):
    """Base class for everything an adapter raises on purpose."""


class ConnectorTransientError(ConnectorError):
    """Worth another attempt, and only by a saga step that is idempotent."""


class ConnectorPermanentError(ConnectorError):
    """Never retried: the request itself is wrong, or the door is shut."""


class ConnectorAmbiguousWriteError(ConnectorError):
    """The bytes may have reached the other side. Never retried automatically.

    A read timeout after a mutating request was sent is the case this exists for:
    the server may have acted. Retrying it is how one issue becomes two.
    """


TRANSIENT_STATUSES = frozenset({429, 502, 503, 504})
PERMANENT_STATUSES = frozenset({400, 401, 403, 404, 405, 409, 410, 422})
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def classify_status(status: int, *, method: str = "GET") -> Optional[ConnectorError]:
    """Map an HTTP status to the taxonomy, or to None when it is a success.

    A redirect is permanent and never followed: ``urlopen`` would follow it by
    default, including from https to http, and the host allowlist would then be
    describing a URL nobody requested.
    """
    if 200 <= status < 300:
        return None
    if 300 <= status < 400:
        return ConnectorPermanentError(
            f"the server answered {status} and redirects are refused: the host"
            " allowlist only covers the URL that was requested")
    if status in TRANSIENT_STATUSES:
        return ConnectorTransientError(f"the server answered {status}")
    if status in PERMANENT_STATUSES:
        return ConnectorPermanentError(f"the server answered {status}")
    return ConnectorPermanentError(f"the server answered {status}")


def classify_exception(exc: BaseException, *, method: str = "GET") -> ConnectorError:
    """Map a transport exception to the taxonomy.

    ``URLError`` carries a reason: a refused connection never sent anything and is
    transient; a timeout on a mutating request is ambiguous, because the request
    may have been sent and the answer lost.
    """
    reason = getattr(exc, "reason", exc)
    timeout = isinstance(reason, (socket.timeout, TimeoutError)) or isinstance(
        exc, (socket.timeout, TimeoutError))
    if timeout:
        if method.upper() in MUTATING_METHODS:
            return ConnectorAmbiguousWriteError(
                f"the {method.upper()} timed out after it was sent: whether it happened is unknown")
        return ConnectorTransientError("the request timed out before a response")
    if isinstance(reason, (ConnectionRefusedError, ConnectionResetError)):
        return ConnectorTransientError(f"the connection failed: {reason}")
    if isinstance(exc, urllib.error.HTTPError):
        return classify_status(int(exc.code), method=method) or ConnectorPermanentError(str(exc))
    return ConnectorPermanentError(str(reason) or type(exc).__name__)


# ---------------------------------------------------------------------- guard
#: The only hosts a service connector may reach. A fixed set, not a suffix match:
#: ``api.github.com.evil.test`` ends with nothing here.
SERVICE_HOSTS = {
    "github": "api.github.com",
    "gmail": "gmail.googleapis.com",
    "telegram": "api.telegram.org",
}

#: Addresses no connector may ever reach, whatever a DNS answer says.
BLOCKED_NETWORKS = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),   # link-local, including 169.254.169.254
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)

METADATA_ADDRESSES = frozenset({"169.254.169.254", "fd00:ec2::254"})


class UrlGuard:
    """https only, a fixed host, and no address that belongs to the machine.

    ``resolver`` is injectable so a test can answer with a private address
    without a DNS server, and so a deployment can pin resolution.
    """

    def __init__(self, *, resolver: Optional[Callable[[str], List[str]]] = None,
                 hosts: Optional[Mapping[str, str]] = None) -> None:
        self.resolver = resolver if resolver is not None else _system_resolver
        self.hosts = dict(hosts if hosts is not None else SERVICE_HOSTS)

    def resolve(self, url: str, *, service: Optional[str] = None) -> str:
        """The address the URL may be connected to, chosen and validated once.

        Every answer is checked; the one returned is the address the connection
        must use. Returning it rather than the URL is the whole point: a caller
        that resolves the name again at connect time reopens the window this
        exists to close. Exactly one lookup happens here, which is what the test
        for this asserts.
        """
        host = self._check_strings(url, service)
        return self._validated_addresses(host)[0]

    def _validated_addresses(self, host: str) -> List[str]:
        """Resolve once and return every answer, refusing if any is internal."""
        answers = list(self.resolver(host))
        if not answers:
            raise ConnectorPermanentError(f"refusing {host}: the resolver answered nothing")
        validated: List[str] = []
        for address in answers:
            try:
                parsed = ipaddress.ip_address(str(address))
            except ValueError:
                raise ConnectorPermanentError(
                    f"the resolver answered {address!r} for {host}, which is not an address")
            if str(parsed) in METADATA_ADDRESSES or any(
                    parsed in network for network in BLOCKED_NETWORKS):
                raise ConnectorPermanentError(
                    f"refusing {host}: it resolves to {parsed}, an address this connector"
                    " may never reach")
            validated.append(str(parsed))
        return validated

    def check(self, url: str, *, service: Optional[str] = None) -> str:
        self._validated_addresses(self._check_strings(url, service))
        return url

    def _check_strings(self, url: str, service: Optional[str]) -> str:
        """Everything that can be decided without asking a resolver."""
        parts = urllib.parse.urlsplit(str(url))
        if parts.scheme != "https":
            raise ConnectorPermanentError(
                f"refusing {parts.scheme or 'a scheme-less'} URL: connectors speak https only")
        host = (parts.hostname or "").lower()
        if not host:
            raise ConnectorPermanentError("the URL has no host")
        allowed = {self.hosts[service]} if service in self.hosts else set(self.hosts.values())
        if host not in allowed:
            raise ConnectorPermanentError(
                f"refusing host {host!r}: it is not one of {sorted(allowed)}")
        return host


def _system_resolver(host: str) -> List[str]:
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    return sorted({str(info[4][0]) for info in infos})


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """Turn every redirect into an error instead of a follow.

    Returning ``None`` from ``redirect_request`` makes ``urlopen`` raise
    ``HTTPError`` for the 3xx, which is the only way to fail closed here: a check
    after the fact would run on the URL the redirect went to, after the request
    had already been made to a host nobody allowed.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    """An https connection to an address that was checked, not to a name.

    ``HTTPSConnection(host)`` is given the *name*, so the ``Host`` header, the
    SNI and the certificate check are all about the name - while ``connect()``
    goes to the address the guard validated. There is no second lookup: the
    socket is created from an IP literal, so ``getaddrinfo`` is never called on
    the connect path.
    """

    def __init__(self, host: str, pinned_ip: str, **kwargs: Any) -> None:
        super().__init__(host, **kwargs)
        self._pinned_ip = str(pinned_ip)

    def connect(self) -> None:
        self.sock = socket.create_connection((self._pinned_ip, self.port), self.timeout)
        if self._tunnel_host:  # pragma: no cover - this transport never tunnels
            self._tunnel()
        context = self._context if getattr(self, "_context", None) is not None else \
            ssl.create_default_context()
        self.sock = context.wrap_socket(self.sock, server_hostname=self.host)


# ------------------------------------------------------------------ transport
@dataclass
class Transport:
    """A guarded one-shot request. Never retries; the saga owns retries."""

    guard: UrlGuard = field(default_factory=UrlGuard)
    timeout: float = 15.0
    max_bytes: int = 2 * 1024 * 1024
    redactor: Optional[SecretRedactor] = None
    opener: Optional[Any] = None
    clock: Callable[[], float] = time.time
    tls_context: Optional[ssl.SSLContext] = None

    def __post_init__(self) -> None:
        if not (0 < float(self.timeout) <= 300):
            raise ConnectorPermanentError(f"a timeout of {self.timeout!r}s is not usable")
        if int(self.max_bytes) <= 0:
            raise ConnectorPermanentError("a byte cap of zero would read nothing")
        if self.tls_context is None:
            # Certificate checking and hostname checking stay on: the pin changes
            # where the bytes go, not what the certificate has to prove.
            self.tls_context = ssl.create_default_context()
            self.tls_context.check_hostname = True
            self.tls_context.verify_mode = ssl.CERT_REQUIRED

    def url_for(self, service: str, path: str) -> str:
        host = SERVICE_HOSTS.get(service)
        if host is None:
            raise ConnectorPermanentError(f"no host is registered for {service!r}")
        if not str(path).startswith("/"):
            raise ConnectorPermanentError(f"a connector path must start with '/': {path!r}")
        return f"https://{host}{path}"

    def send(self, method: str, url: str, *, payload: Optional[Any] = None,
             headers: Optional[Mapping[str, str]] = None,
             service: Optional[str] = None) -> Tuple[int, bytes]:
        pinned = self.guard.resolve(url, service=service)
        method = method.upper()
        parts = urllib.parse.urlsplit(url)
        path = parts.path or "/"
        if parts.query:
            path = f"{path}?{parts.query}"
        body = None
        request_headers = {"Accept": "application/json"}
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        if headers:
            request_headers.update({str(k): str(v) for k, v in headers.items()})
        try:
            if self.opener is not None:
                # An injected opener is the offline test path: it stands in for
                # the network and is given the request it would have sent.
                request = urllib.request.Request(url, data=body, method=method,
                                                 headers=request_headers)
                with self.opener.open(request, timeout=float(self.timeout)) as response:
                    status = int(getattr(response, "status", 0) or response.getcode() or 0)
                    raw = response.read(int(self.max_bytes) + 1)
            else:
                connection = PinnedHTTPSConnection(
                    parts.hostname or "", pinned, timeout=float(self.timeout),
                    context=self.tls_context)
                try:
                    connection.request(method, path, body=body, headers=request_headers)
                    response = connection.getresponse()
                    status = int(response.status)
                    raw = response.read(int(self.max_bytes) + 1)
                finally:
                    connection.close()
        except urllib.error.HTTPError as exc:
            raise self._typed(exc, method) from exc
        except Exception as exc:  # noqa: BLE001 - every transport failure is typed here
            raise self._typed(exc, method) from exc
        if len(raw) > int(self.max_bytes):
            raise ConnectorPermanentError(
                f"the response is larger than the {self.max_bytes} byte cap")
        error = classify_status(status, method=method)
        if error is not None:
            raise self._scrubbed(error)
        return status, raw

    def _typed(self, exc: BaseException, method: str) -> ConnectorError:
        return self._scrubbed(classify_exception(exc, method=method))

    def _scrubbed(self, error: ConnectorError) -> ConnectorError:
        """Every error leaving this transport has its message redacted.

        A transport failure carries the URL, and a Telegram URL carries the bot
        token in its path: ``HTTPError`` and ``URLError`` both put it in ``str()``.
        The redactor was stored on this object and never called, so the token went
        into the exception text that a saga then writes to its own error column.
        """
        if self.redactor is None:
            return error
        message = self.redactor.redact(str(error))
        if message == str(error):
            return error
        return type(error)(message)


# ------------------------------------------------------------------- adapters
class Adapter:
    """Shared behaviour: one attempt, redacted output, a typed failure."""

    service = ""

    def __init__(self, client: Any, *, transport: Optional[Transport] = None,
                 redactor: Optional[SecretRedactor] = None,
                 timeout: float = 15.0) -> None:
        if client is None:
            raise ConnectorPermanentError("an adapter needs the module it wraps")
        self.client = client
        self.transport = transport if transport is not None else Transport(
            timeout=timeout, redactor=redactor)
        self.redactor = redactor

    def _clean(self, value: Any) -> Any:
        if self.redactor is None:
            return value
        return self.redactor.redact_obj(value)


class GitHubAdapter(Adapter):
    """``tools/github_connector.py`` — its ``request()``, one attempt at a time."""

    service = "github"

    def __init__(self, client: Any, **kwargs: Any) -> None:
        super().__init__(client, **kwargs)
        self.timeout = float(getattr(client, "timeout", 30.0))
        if not (0 < self.timeout <= 300):
            raise ConnectorPermanentError("the GitHub client's timeout is not usable")

    def request(self, method: str, path: str, *, payload: Optional[Any] = None) -> Dict[str, Any]:
        result = self.client.request(method, path, payload=payload)
        return {"ok": True, "action": str(method).upper(), "result": self._clean(result)}


class GmailAdapter(Adapter):
    """``tools/gmail_connector.py`` — the write never re-authenticates itself.

    ``api()`` retries once on a 401 by default, which for a POST means a second
    send. The adapter turns that off at every mutating call site and refreshes the
    token as a separate step, before the write is attempted: sharing a code path
    would let a failed write trigger a refresh that retries the write.
    """

    service = "gmail"

    def preflight_token(self) -> str:
        """Make the access token fresh. Deliberately not part of any write."""
        token = self.client.load_token()
        if self.client.token_is_stale(token):
            token = self.client.refresh_token(token)
            self.client.save_token(token)
        return self.client.access_token()

    def create_draft(self, raw: str) -> Dict[str, Any]:
        result = self.client.api("POST", "/gmail/v1/users/me/drafts",
                                 payload={"message": {"raw": raw}}, retry_auth=False)
        return {"ok": True, "action": "create_draft", "result": self._clean(result)}

    def send_draft(self, raw: str, thread_id: str = "") -> Dict[str, Any]:
        payload: Dict[str, Any] = {"raw": raw}
        if thread_id:
            payload["threadId"] = thread_id
        result = self.client.api("POST", "/gmail/v1/users/me/messages/send",
                                 payload=payload, retry_auth=False)
        return {"ok": True, "action": "send_draft", "result": self._clean(result)}

    def commit_draft(self, draft_id: str) -> Dict[str, Any]:
        """Send the draft that already exists, and remove it from Drafts.

        ``POST /drafts/send`` with the draft's id is the only call that sends the
        message the person saw in Drafts; ``/messages/send`` with the raw payload
        would send a second message and leave the draft where it was.
        """
        result = self.client.api("POST", "/gmail/v1/users/me/drafts/send",
                                 payload={"id": str(draft_id)}, retry_auth=False)
        return {"ok": True, "action": "commit_draft", "result": self._clean(result)}

    def delete_draft(self, draft_id: str) -> Dict[str, Any]:
        result = self.client.api("DELETE",
                                 f"/gmail/v1/users/me/drafts/{urllib.parse.quote(str(draft_id))}",
                                 retry_auth=False)
        return {"ok": True, "action": "delete_draft", "result": self._clean(result)}


class TelegramAdapter(Adapter):
    """``integrations/telegram_bot.py`` — outbound calls only.

    The bot object also runs a long-poll loop. This adapter never calls ``run()``
    or ``poll_once()``: a second poller competes for ``getUpdates`` with the
    daemon and steals its updates. Outbound timeouts are separate from the
    long-poll timeout, which the client already pads by fifteen seconds.
    """

    service = "telegram"

    def __init__(self, client: Any, *, redactor: Optional[SecretRedactor] = None,
                 timeout: float = 15.0, transport: Optional[Transport] = None,
                 long_poll_timeout: float = 30.0) -> None:
        super().__init__(client, transport=transport, redactor=redactor, timeout=timeout)
        token = str(getattr(client, "token", "") or "")
        if not token:
            raise ConnectorPermanentError("the Telegram client has no bot token")
        if redactor is not None:
            # The token lives in the URL path (``/bot<token>/method``), so it
            # reaches log lines and exception text by default. Teach the redactor
            # before the first request, not after the first leak.
            redactor.add(token, "telegram_bot_token")
        if float(timeout) >= float(long_poll_timeout) + 15.0:
            raise ConnectorPermanentError(
                "an outbound timeout must stay below the long-poll timeout, or a"
                " long poll and an outbound call share one deadline")
        self.long_poll_timeout = float(long_poll_timeout)

    def send_message(self, chat_id: Any, text: str) -> Dict[str, Any]:
        result = self.client.send_message(chat_id, text)
        return {"ok": True, "action": "send_message", "result": self._clean(result)}


class BrowserAdapter(Adapter):
    """The 4C browser operator: its own URL guard stays the authority."""

    service = "browser"

    def __init__(self, client: Any, *, allowed_domains: Optional[List[str]] = None,
                 **kwargs: Any) -> None:
        super().__init__(client, **kwargs)
        self.allowed_domains = [str(d).lower() for d in (allowed_domains or [])]

    def fetch(self, url: str, *, workflow_id: str = "") -> Dict[str, Any]:
        parts = urllib.parse.urlsplit(str(url))
        if parts.scheme not in ("http", "https"):
            raise ConnectorPermanentError(f"refusing {parts.scheme or 'a scheme-less'} URL")
        host = (parts.hostname or "").lower()
        if self.allowed_domains and not any(
                host == domain or host.endswith("." + domain) for domain in self.allowed_domains):
            raise ConnectorPermanentError(
                f"refusing host {host!r}: it is not under {self.allowed_domains}")
        result = self.client.navigate(url, workflow_id=workflow_id)
        return {"ok": True, "action": "fetch", "result": self._clean(result)}


class FileDeliveryAdapter(Adapter):
    """The file delivery engine: the root allowlist is its own ``resolve_within``."""

    service = "files"

    def stage(self, path: str) -> Dict[str, Any]:
        resolved = self.client.resolve_within(path)
        # as_posix: the staged path is handed to another step as data, so it
        # reads the same on Windows as on Linux.
        return {"ok": True, "action": "stage", "path": resolved.as_posix()}


# ------------------------------------------------------------ approval channels
class LocalCliApprovalChannel:
    """Prints a redacted request and hands the token to a terminal callback.

    The token never goes into the printed summary: a terminal scrollback is a log.
    """

    def __init__(self, callback: Callable[[str], None],
                 redactor: Optional[SecretRedactor] = None) -> None:
        self.callback = callback
        self.redactor = redactor
        self.delivered: List[Dict[str, Any]] = []

    def summary(self, *, workflow_id: str, step_name: str, binding: ActionBinding,
                expires_at: Optional[float], token_ref: str) -> str:
        target = binding.target
        if self.redactor is not None:
            target = self.redactor.redact(target)
        return (f"approval needed: workflow {workflow_id}, step {step_name},"
                f" action {binding.operation} {target}, reference {token_ref},"
                f" expires {expires_at}")

    def deliver_request(self, *, workflow_id: str, step_name: str, binding: ActionBinding,
                        expires_at: Optional[float], token_ref: str, raw_token: str) -> None:
        line = self.summary(workflow_id=workflow_id, step_name=step_name, binding=binding,
                            expires_at=expires_at, token_ref=token_ref)
        self.delivered.append({"workflow_id": workflow_id, "step_name": step_name,
                               "token_ref": token_ref, "summary": line})
        print(line)
        self.callback(raw_token)


class TelegramOwnerApprovalChannel:
    """One owner, one DM, and the token never in the message or the button.

    Known limitation, stated rather than hidden: the state file is written whole
    by whichever channel asks last, so two processes holding two outstanding
    questions can lose each other's entries. A tap for a lost entry is refused
    even though the gate still holds the approval - a lost question, never a
    wrong grant, because the grant itself is the gate's single UPDATE.

    Fail closed: no allowlisted integer ``owner_chat_id`` and ``owner_user_id``
    means no channel at all. Every incoming update is checked against both before
    it can approve or deny anything, and a foreign actor is audited as a denial.
    """

    def __init__(self, api: Any, *, owner_chat_id: Any, owner_user_id: Any,
                 gate: Any, audit: Any = None,
                 redactor: Optional[SecretRedactor] = None,
                 state_path: Optional[Any] = None,
                 memory: Any = None) -> None:
        if not isinstance(owner_chat_id, int) or isinstance(owner_chat_id, bool):
            raise ConnectorPermanentError("owner_chat_id must be an allowlisted integer")
        if not isinstance(owner_user_id, int) or isinstance(owner_user_id, bool):
            raise ConnectorPermanentError("owner_user_id must be an allowlisted integer")
        self.api = api
        self.owner_chat_id = owner_chat_id
        self.owner_user_id = owner_user_id
        self.gate = gate
        self.audit = audit
        self.redactor = redactor
        self.pending: Dict[str, Dict[str, Any]] = {}
        #: Where the *question* is remembered across a restart: the reference, the
        #: action and the expiry, never the token. A restarted process recovers the
        #: token from the gate by that reference instead of losing the approval.
        self.state_path = Path(state_path) if state_path is not None else None
        #: The decision is the one event in this class worth remembering later: an
        #: approval that was granted and never recorded cannot be told apart from
        #: one that was never asked for. Optional, and a write failure is ignored.
        self.memory = memory
        self.awaiting: Dict[str, Dict[str, Any]] = self._load_state()

    def deliver_request(self, *, workflow_id: str, step_name: str, binding: ActionBinding,
                        expires_at: Optional[float], token_ref: str, raw_token: str) -> None:
        # The token is kept in memory under its reference and nowhere else: not in
        # the message, not in callback_data, not in a second file. It is dropped
        # as soon as the owner answers.
        self.pending[token_ref] = {"workflow_id": workflow_id, "step_name": step_name,
                                   "binding": binding, "expires_at": expires_at,
                                   "token": raw_token}
        self.awaiting[token_ref] = {"workflow_id": workflow_id, "step_name": step_name,
                                    "binding": binding.as_dict(), "expires_at": expires_at}
        self._save_state()
        target = (self.redactor.redact(binding.target)
                  if self.redactor is not None else binding.target)
        text = (f"approval needed: workflow {workflow_id}\n"
                f"step {step_name}\n"
                f"action {binding.operation} {target}\n"
                f"reference {token_ref}\nexpires {expires_at}\n\n"
                f'reply "approve" to allow this once, or "deny" to refuse.\n'
                f"للموافقة اكتب approve، وللرفض اكتب deny")
        # callback_data carries the reference, never the token: Telegram caps it at
        # 64 bytes and it is echoed back through the client's own metadata.
        self.api.send_message(self.owner_chat_id, text)

    #: The words a person types on a phone, in the language he is thinking in.
    APPROVE_WORDS = frozenset({"approve", "approved", "yes", "y", "ok", "okay", "allow",
                               "موافق", "وافق", "تمام", "ايوه", "أيوه", "اوك", "أوك"})
    DENY_WORDS = frozenset({"deny", "denied", "no", "n", "refuse", "reject",
                            "ارفض", "أرفض", "رفض", "لا", "لأ"})

    def _reply_action(self, text: str) -> Tuple[Optional[str], str]:
        """A typed reply, as ``(action, reference)``; a bare word needs no reference."""
        words = str(text or "").strip().split()
        if not words:
            return None, ""
        head = words[0].strip().lower().strip("!.,،؟?")
        reference = words[1].strip() if len(words) > 1 else ""
        if head in self.APPROVE_WORDS:
            return "approve", reference
        if head in self.DENY_WORDS:
            return "deny", reference
        return None, ""

    def _only_pending_reference(self) -> str:
        """The reference a bare word answers, or a refusal.

        With two questions outstanding a bare "approve" would spend a token on an
        action nobody was asked about, which is worse than asking again.
        """
        if len(self.awaiting) == 1:
            return str(next(iter(self.awaiting)))
        if not self.awaiting:
            raise ConnectorPermanentError(
                "no approval is pending, so there is nothing for this reply to answer")
        raise ConnectorPermanentError(
            f"{len(self.awaiting)} approvals are pending: name the reference in the reply")

    def _authorized(self, update: Mapping[str, Any]) -> bool:
        message = update.get("message") or update.get("callback_query") or {}
        sender = message.get("from") or {}
        chat = message.get("chat") or {}
        return (sender.get("id") == self.owner_user_id
                and chat.get("id") == self.owner_chat_id)

    def handle_update(self, update: Mapping[str, Any]) -> Optional[bool]:
        """Handle one update from the daemon's single poller. Never polls itself."""
        if not self._authorized(update):
            if self.audit is not None:
                # The id is read from whichever shape the update arrived in. An
                # approval comes back as a callback_query, and reading only
                # "message" audited a refusal that named nobody.
                message = update.get("message") or update.get("callback_query") or {}
                sender = message.get("from") or {}
                self.audit.append("telegram_approval_foreign_actor", decision="deny",
                                  subject=str(sender.get("id", "")),
                                  detail="an update from outside the owner allowlist was refused")
            return None
        data = str(((update.get("callback_query") or {}).get("data")) or "").strip()
        if data:
            action, _, reference = data.partition(":")
        else:
            # A typed reply. The delivered question is a plain message with no
            # button, so a callback_query never arrives from a phone: reading only
            # callback_query left the owner with no way to answer at all.
            action, reference = self._reply_action(
                str(((update.get("message") or {}).get("text")) or ""))
            if action is not None and not reference:
                reference = self._only_pending_reference()
        if action not in ("approve", "deny") or not reference:
            return None
        try:
            token = self._token_for(reference)
        except ConnectorPermanentError as exc:
            # A tap on a question this process no longer holds - expired, spent,
            # or asked by a run that has since ended. Telling him so is the point:
            # silence after a tap reads as a message that never arrived, and the
            # fix is to ask again.
            try:
                self.api.send_message(
                    self.owner_chat_id,
                    "that question expired, ask me again")
            except Exception:  # noqa: BLE001 - a failed reply must not raise
                pass
            # The caller still sees the refusal: the tap answered nothing, and a
            # caller that thinks it did would spend the wrong approval.
            raise
        if action == "approve":
            decided = self.gate.grant(token)
        else:
            decided = self.gate.deny(token, "denied by the owner")
        self._remember("approval", str(reference),
                       ("granted" if action == "approve" else "denied") if decided
                       else "refused",
                       detail="telegram")
        # The answer goes back to the person who gave it, because a decision that
        # produced no visible reply reads as a message that was never received.
        try:
            self.api.send_message(
                self.owner_chat_id,
                (f"approved: reference {reference} is now allowed once" if decided else
                 f"refused: reference {reference} was not approved, nothing was written"))
        except Exception:  # noqa: BLE001 - a failed confirmation must not undo a decision
            pass
        return decided

    def _remember(self, kind: str, subject: str, status: str, *,
                  detail: str = "") -> None:
        writer = getattr(self.memory, "record_run", None)
        if not callable(writer):
            return
        try:
            writer(kind, subject, status, detail=detail)
        except Exception:  # noqa: BLE001 - the decision already happened
            pass

    def _token_for(self, reference: str) -> str:
        # The gate's tokens are opaque; the reference maps to the approval the
        # channel was asked to deliver, and the token itself never left the process.
        entry = self.pending.pop(reference, None)
        if entry is not None:
            self.awaiting.pop(reference, None)
            self._save_state()
            return str(entry["token"])
        # A reference this process does not hold: either the owner tapped twice, or
        # the process restarted between the question and the answer. The gate still
        # knows the approval, so the token is recovered by the reference the owner
        # tapped - which is the whole reason the question is written down.
        remembered = self.awaiting.get(reference)
        if remembered is None:
            # The question may have been asked by another process after this one
            # started - the shell asks, the daemon answers - and this channel read
            # its state file once, at construction. Re-read before refusing, or a
            # 24/7 daemon receives the tap and does nothing with it.
            self.awaiting = self._load_state()
            remembered = self.awaiting.get(reference)
        if remembered is None:
            raise ConnectorPermanentError(
                f"no approval is pending under the reference {reference!r}")
        binding = ActionBinding(**dict(remembered["binding"]))
        token = None
        finder = getattr(self.gate, "pending_token", None)
        if callable(finder):
            token = finder(binding, token_ref=reference)
        if token is None:
            raise ConnectorPermanentError(
                f"the approval under the reference {reference!r} is no longer pending: it "
                "expired, was spent, or was withdrawn while this process was away")
        return str(token)

    # ---------------------------------------------------------- remembered state
    def _load_state(self) -> Dict[str, Dict[str, Any]]:
        if self.state_path is None or not self.state_path.exists():
            return {}
        try:
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            # A state file that cannot be read is not a reason to refuse every
            # approval; it is a reason to start with none remembered.
            return {}
        return {str(key): dict(value) for key, value in (payload or {}).items()
                if isinstance(value, dict)}

    def _save_state(self) -> None:
        if self.state_path is None:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        temporary.write_text(json.dumps(self.awaiting, sort_keys=True), encoding="utf-8")
        os.replace(temporary, self.state_path)
