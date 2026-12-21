"""Risk classification and the SHA-256 approval challenge for browser actions.

Every browser action passes through :class:`BrowserPolicy` before it touches a
page. The policy answers one question, in three grades:

* ``SAFE`` - reading the page. It cannot change anything on the far side, so it
  runs without asking.
* ``GUARDED`` - an ordinary interaction: navigating somewhere new, clicking a
  plain link, typing into a field. It is allowed, but the origin is checked
  first so a page cannot walk the session onto a host the caller never named.
* ``CRITICAL`` - money, deletion, publishing, uploading a file, submitting a
  form, or handing a stored password to a page nobody has marked as safe for
  automatic login. Nothing here runs on a name alone: the caller has to present
  a token whose SHA-256 digest covers exactly what is about to happen.

Why a digest and not a yes/no flag. A boolean approval says "the user approved
something"; it does not say what. Between the approval and the click, the URL,
the target or the arguments can change - a page can swap a button's label, a
caller can pass different arguments on a retry - and a boolean would still say
yes. The token binds the approval to a canonical JSON document containing the
action, the domain, the SHA-256 of the URL, the target selector and label, the
SHA-256 of the arguments, a nonce and an expiry. Anything that changes changes
the digest, and a changed digest is refused.

Tokens are single use. A replayed token is refused even when it is otherwise
valid, because a replay means either a bug or an attacker holding an old
approval.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import urllib.parse
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Pattern, Sequence, Tuple

from core.approval import ApprovalDenied, ApprovalGate

#: Risk grades, low to high.
SAFE = "safe"
GUARDED = "guarded"
CRITICAL = "critical"

RISK_ORDER = {SAFE: 0, GUARDED: 1, CRITICAL: 2}

#: Actions that only read. They cannot change the page or the far side.
SAFE_ACTIONS = frozenset({
    "observe", "scroll", "extract", "wait_for", "tabs_list", "tabs_switch", "locate_visual",
})

#: Actions that interact but do not, on their own, commit anything.
GUARDED_ACTIONS = frozenset({
    "navigate", "click", "type_text", "select_option", "tabs_new", "tabs_close", "download",
    # Phase 4C-1: answering a dialog, a key press, a hover, a drag and a coordinate
    # click all reach the page, so all of them run the domain check first.
    "handle_dialog", "press_key", "hover", "drag_and_drop", "click_at", "click_visual",
})

#: Actions that are always critical, whatever the page says.
CRITICAL_ACTIONS = frozenset({"upload_file", "fill_secret", "submit"})

#: Arabic commitment nouns carry their grammar glued to the front: the article
#: (ال), a conjunction (و/ف), a preposition (ب/ك), or the ل of purpose doubled
#: into the article's ل (لل). Each noun below is three letters or longer, so a
#: prefix cannot turn it into an ordinary word, and it still has an Arabic-letter
#: boundary on both sides.
AR_ATTACHED = r"(?:[وبفك]?(?:ال)?|لل|ل)?"

#: The two-letter root رد is the one exception. و + رد is ورد ("a rose") and ب +
#: رد is برد ("cold"), so it keeps the article-only prefix: a bare conjunction in
#: front of it must not fire.
AR_ARTICLE_ONLY = r"(?:ال)?"

#: Labels that mark a control as destructive, financial or a commitment. Both
#: languages, because a page can say "Pay now" or "ادفع الآن" and the risk is the
#: same. Word boundaries where the script allows them; Arabic is matched as a
#: substring because Arabic words carry prefixes and suffixes.
DESTRUCTIVE_PATTERNS: Tuple[Tuple[str, Pattern[str]], ...] = tuple(
    (label, re.compile(pattern, re.IGNORECASE))
    for label, pattern in (
        ("pay", r"\bpay\b"),
        ("purchase", r"\bpurchase\b"),
        ("checkout", r"\bcheck\s?out\b"),
        ("order", r"\border\b"),
        ("buy", r"\bbuy\b"),
        ("transfer", r"\btransfer\b"),
        ("withdraw", r"\bwithdraw\b"),
        ("send", r"\bsend\b"),
        ("submit", r"\bsubmit\b"),
        ("publish", r"\bpublish\b"),
        ("post", r"\bpost\b"),
        ("delete", r"\bdelete\b"),
        ("remove", r"\bremove\b"),
        ("destroy", r"\bdestroy\b"),
        ("confirm", r"\bconfirm\b"),
        ("authorize", r"\bauthori[sz]e\b"),
        ("grant", r"\bgrant\b"),
        ("approve", r"\bapprove\b"),
        ("subscribe", r"\bsubscribe\b"),
        ("donate", r"\bdonate\b"),
        # Commitments a person would want to be asked about, beyond money: a
        # booking, a reply sent as them, a listing, an account closed.
        ("book", r"\bbook\b"),
        ("reserve", r"\breserve\b"),
        ("reservation", r"\breservation\b"),
        ("reply", r"\breply\b"),
        ("respond", r"\brespond\b"),
        ("sell", r"\bsell\b"),
        ("bid", r"\bbid\b"),
        ("cancel", r"\bcancel\b"),
        ("refund", r"\brefund\b"),
        ("unsubscribe", r"\bunsubscribe\b"),
        ("deactivate", r"\bdeactivate\b"),
        ("terminate", r"\bterminate\b"),
        # "Sign in", "sign-in", "sign up", "sign out" and "sign into" are how a
        # page gets you into an account; signing a contract or signing off is a
        # commitment. The lookahead is what tells them apart.
        # "Sign in", "sign-in", "sign up", "sign out" and "sign into" are how a
        # page gets you into an account, and "Sign-on", "Single sign on" and
        # "Single sign-on" are the same thing by another name. Everything else -
        # "Sign contract", "Sign off", "Sign on behalf of Acme", "Sign on the
        # dotted line" - is a signature and stays destructive.
        ("sign", r"\bsign\b(?![\s-]+(?:in|into|up|out)\b|-on\b|(?<=\bsingle[\s-]sign)[\s-]+on\b)"),
        ("deploy", r"\bdeploy\b"),
        ("merge", r"\bmerge\b"),
        ("erase", r"\berase\b"),
        ("wipe", r"\bwipe\b"),
        ("reset", r"\breset\b"),
        ("place_order", r"\bplace\s+order\b"),
        ("place_bid", r"\bplace\s+bid\b"),
        ("list_for_sale", r"\blist\s+for\s+sale\b"),
        ("close_account", r"\bclose\s+account\b"),
        ("send_message", r"\bsend\s+message\b"),
        ("checkout_ar", "الدفع|دفع"),
        ("purchase_ar", "شراء"),
        ("transfer_ar", "تحويل"),
        ("withdraw_ar", "سحب"),
        ("send_ar", "إرسال|ارسال"),
        ("publish_ar", "نشر"),
        ("delete_ar", "حذف"),
        ("confirm_ar", "تأكيد|تاكيد"),
        ("approve_ar", "موافقة|موافقه"),
        # The same commitments in Arabic. These are short roots, so each one is
        # fenced by an Arabic-letter boundary on both sides: the guard stops
        # "حجز" from firing inside "حجوزاتي", and "بيع" from firing inside
        # "طبيعي", "ربيع" or "مبيعات". A boundary is a lookaround, not a \b,
        # because \b treats every Arabic letter as a word character and would
        # match the middle of a word.
        ("book_ar", r"(?<![\u0621-\u064A])" + AR_ATTACHED + r"(?:حجز|احجز|أحجز)(?![\u0621-\u064A])"),
        ("cancel_ar", r"(?<![\u0621-\u064A])" + AR_ATTACHED + r"(?:إلغاء|الغاء|إلغي|الغي|ألغي)(?![\u0621-\u064A])"),
        ("sell_ar", r"(?<![\u0621-\u064A])" + AR_ATTACHED + r"(?:بيع|أبيع|ابيع)(?![\u0621-\u064A])"),
        ("list_for_sale_ar", r"(?:اعرض|أعرض)\s+للبيع"),
        ("bid_ar", r"(?<![\u0621-\u064A])" + AR_ATTACHED + r"(?:مزايدة|مزايده)(?![\u0621-\u064A])"),
        ("settle_ar", r"(?<![\u0621-\u064A])" + AR_ATTACHED + r"سداد(?![\u0621-\u064A])"),
        ("refund_ar", r"(?<![\u0621-\u064A])" + AR_ATTACHED + r"استرداد(?![\u0621-\u064A])"),
        ("subscribe_ar", r"(?<![\u0621-\u064A])" + AR_ATTACHED + r"اشتراك(?![\u0621-\u064A])"),
        ("donate_ar", r"(?<![\u0621-\u064A])" + AR_ATTACHED + r"تبرع(?![\u0621-\u064A])"),
        ("authorize_ar", r"(?<![\u0621-\u064A])" + AR_ATTACHED + r"اعتماد(?![\u0621-\u064A])"),
        ("sign_ar", r"(?<![\u0621-\u064A])" + AR_ATTACHED + r"توقيع(?![\u0621-\u064A])"),
        ("deactivate_ar", r"(?<![\u0621-\u064A])" + AR_ATTACHED + r"تعطيل(?![\u0621-\u064A])"),
        ("reply_ar", r"(?<![\u0621-\u064A])(?:رد|الرد|إضافة\s+رد|اضافة\s+رد|أضف\s+رد|اضف\s+رد)(?![\u0621-\u064A])"),
    )
)


#: Keys that send what a field holds, and the keypad spelling of one of them.
SEND_BASES = frozenset({"Enter", "NumpadEnter"})

#: Keys that commit something when pressed on a control, or inside a form.
COMMIT_BASES = frozenset({"Enter", "NumpadEnter", "Space", "Delete", "Backspace"})

#: Modifiers that turn a plain Enter into "send it now".
SENDING_MODIFIERS = frozenset({"Control", "Meta"})


def split_key(key: str) -> Tuple[str, Tuple[str, ...]]:
    """A key expression split into its base key and its modifiers.

    The base key is what decides the risk: ``Shift+Delete`` is Delete with a
    modifier, and ``NumpadEnter`` is Enter with a different name, so comparing
    whole strings would miss both.
    """
    parts = str(key or "").split("+")
    return parts[-1], tuple(parts[:-1])


#: Keys a page can be sent, by name, before the modifier grammar is applied.
NAMED_KEYS = frozenset({
    "Enter", "Escape", "Tab", "Backspace", "Delete", "Space", "Home", "End",
    "PageUp", "PageDown", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Insert",
    # The keypad's Enter is the same commitment as the main one, and a model that
    # names it must not be refused for the spelling.
    "NumpadEnter",
} | {f"F{index}" for index in range(1, 13)})

MODIFIER_KEYS = frozenset({"Control", "Shift", "Alt", "Meta"})


def validate_key(key: str) -> str:
    """A Playwright key expression, or a refusal.

    The value ends up in ``keyboard.press``, which accepts a small grammar: a
    named key, one printable character, or modifiers joined to either with ``+``.
    Anything else - an empty string, a NUL, a newline, a bare ``+`` - is refused
    here rather than handed to the browser, because a malformed key is a silent
    no-op at best and a page-side surprise at worst.
    """
    raw = str(key or "")
    if not raw:
        raise BrowserPolicyError("browser: a key press needs a key")
    if any(character in raw for character in ("\x00", "\n", "\r", "\t")):
        raise BrowserPolicyError("browser: a key cannot contain a control character")
    if len(raw) > 64:
        raise BrowserPolicyError("browser: a key expression is too long")
    parts = raw.split("+")
    if any(part == "" for part in parts):
        raise BrowserPolicyError(f"browser: {raw!r} is not a key expression")
    modifiers, base = parts[:-1], parts[-1]
    for modifier in modifiers:
        if modifier not in MODIFIER_KEYS:
            raise BrowserPolicyError(
                f"browser: {modifier!r} is not a modifier; use Control, Shift, Alt or Meta"
            )
    if base == " ":
        # A literal space is the Space key. Without this, press_key(" ") passed
        # validation as "a single printable character" and then missed every
        # rule that keys off the named key, so Space on a destructive control
        # stayed guarded.
        return "+".join(list(modifiers) + ["Space"]) if modifiers else "Space"
    if base in NAMED_KEYS or base in MODIFIER_KEYS:
        return raw
    if len(base) == 1 and base.isprintable():
        return raw
    raise BrowserPolicyError(
        f"browser: {base!r} is not a key; use a named key ({', '.join(sorted(NAMED_KEYS)[:6])}...), "
        "a single printable character, or modifiers joined with +"
    )


class BrowserPolicyError(RuntimeError):
    """The action is refused before it reaches the page."""


class ApprovalRequiredError(BrowserPolicyError):
    """A critical action arrived without a usable approval token.

    ``challenge`` carries the public half of the challenge that was issued -
    what the action is, where it points, the digest and the expiry. It never
    carries the token or the nonce: the caller of an action is the model, and a
    model that could read its own approval token could approve itself. The
    privileged half goes to an out-of-band sink instead (``on_challenge``).
    """

    def __init__(self, message: str, *, challenge: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.challenge: Optional[Dict[str, Any]] = challenge


class ApprovalTamperError(BrowserPolicyError):
    """A token arrived, but it does not describe this action."""


class DomainNotAllowed(BrowserPolicyError):
    """The target origin is not one the policy permits."""


def _sha256(text: str) -> str:
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def destination_host(value: str) -> str:
    """The host an action is declared to go to, or "" when it is not a hop.

    A relative href, a bare fragment and an in-page query resolve against the
    page's own origin, so they stay where they are and this returns nothing. A
    script URL (``javascript:``, ``data:``) has no host at all: it cannot be
    resolved here, so it is left to the caller to grade on the scheme rather
    than being mistaken for the site the owner named.
    """
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        parts = urllib.parse.urlsplit(raw)
        if parts.scheme in ("http", "https"):
            return (parts.hostname or "").lower()
    except ValueError:  # a URL too malformed to parse is not a host we trust
        return ""
    if parts.scheme:
        return ""
    if raw.startswith(("/", "#", "?")):
        return ""
    return (raw.split("/")[0].split("?")[0]).lower().strip(".")


#: The words that mean "show me more of this page". A control that is not a link
#: is free only when its own text is one of these: a banner's dismiss, a pager's
#: next, a table's sort, a panel's expand. Short on purpose - every word added is
#: a commit that can be talked past, and the cost of a missing one is a single
#: question, which is the right side to err on for the owner's rule.
READING_WORDS = frozenset({
    "accept", "reject", "allow all", "reject all", "allow", "got it", "close",
    "dismiss", "no thanks", "ok", "okay", "read more", "show more", "load more",
    "see more", "next", "previous", "back", "expand", "collapse", "filter",
    "sort", "view", "search", "skip",
})

#: The same words in Arabic, because a page in Arabic dismisses its banner in
#: Arabic and the risk is the same. The consent chooser already reads both.
AR_READING_WORDS = frozenset({
    "موافق", "قبول", "أوافق", "رفض", "أرفض", "غير موافق", "السماح", "السماح للكل",
    "رفض الكل", "فهمت", "إغلاق", "اغلاق", "حسنا", "حسناً", "حسنًا", "اقرأ المزيد",
    "عرض المزيد", "المزيد", "التالي", "السابق", "رجوع", "توسيع", "طي", "تصفية",
    "ترتيب", "عرض", "بحث", "تخطي", "تخطى", "لا شكرا", "لا شكراً",
})


def reading_control(label: str) -> bool:
    """Whether a control's own words are one of the reading ones.

    The whole label, or a reading word leading a benign tail: "Load more
    comments" and "Close this banner" are the same gesture as "Load more" and
    "Close". A tail that says it commits is not benign - "Next: place order" and
    "Close account" ask - and a reading word at the *end* of a label is not
    enough, because "Pay and close" ends with a reading word and is a payment.
    """
    text = str(label or "").lower()
    text = re.sub(r"[^\w\s\u0600-\u06ff]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text or looks_destructive(text):
        return False
    for word in READING_WORDS | AR_READING_WORDS:
        if text == word:
            return True
        if text.startswith(word + " "):
            tail = text[len(word) + 1:]
            if not looks_destructive(tail):
                return True
    return False


def web_href(value: str) -> bool:
    """Whether a link's own href is a plain web address.

    Anything else - ``javascript:``, ``data:``, an empty string - is a control
    the page runs rather than a page it goes to, and a control can commit.
    """
    try:
        return urllib.parse.urlsplit(str(value or "").strip()).scheme.lower() in ("http", "https")
    except ValueError:
        return False


def canonical_json(payload: Dict[str, Any]) -> str:
    """Deterministic JSON: sorted keys, no incidental whitespace.

    The digest is computed over this, so two calls that mean the same thing
    produce the same string, and a call that means something else cannot.
    """
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


@dataclass(frozen=True)
class ActionContext:
    """Everything about an action that a person would need to approve it."""

    action: str
    url: str
    domain: str = ""
    target_selector: str = ""
    target_label: str = ""
    args: Dict[str, Any] = field(default_factory=dict)
    risk: str = GUARDED

    def binding(self, nonce: str, expires_at: float) -> Dict[str, Any]:
        """The canonical document a token is a digest of."""
        return {
            "action": self.action,
            "domain": self.domain,
            "url_sha256": _sha256(self.url),
            "target_selector": self.target_selector,
            "target_label": self.target_label,
            "args_sha256": _sha256(canonical_json(self.args or {})),
            "nonce": nonce,
            "expires_at": round(float(expires_at), 3),
        }

    def describe(self) -> str:
        where = self.domain or self.url
        target = self.target_label or self.target_selector or "-"
        return f"{self.action} on {where} targeting {target}"


@dataclass(frozen=True)
class ApprovalChallenge:
    """A request for approval, and the token that satisfies it once."""

    action: str
    domain: str
    url: str
    target_selector: str
    target_label: str
    digest: str
    nonce: str
    expires_at: float
    risk: str = CRITICAL

    @property
    def token(self) -> str:
        return f"sha256:{self.digest}:{self.nonce}"

    def public_dict(self) -> Dict[str, Any]:
        """The half that is safe to show a person or a model.

        Everything a human needs to decide - what, where, on what target, the
        digest and the deadline - and neither the token nor the nonce. This is
        what an error message, an ``approve()`` result and a receipt carry.
        """
        return {
            "action": self.action,
            "domain": self.domain,
            "url": self.url,
            "target_selector": self.target_selector,
            "target_label": self.target_label,
            "risk": self.risk,
            "digest": self.digest,
            "expires_at": self.expires_at,
        }

    def approval_dict(self) -> Dict[str, Any]:
        """The privileged half: for an out-of-band approval sink only.

        Anything that reaches a model-facing string, a log line or a receipt
        uses :meth:`public_dict`. This method exists so a human channel - a
        console, a phone prompt, a test - can hold the token that satisfies the
        challenge, and it is named so that using it is a visible decision.
        """
        payload = self.public_dict()
        payload["token"] = self.token
        payload["nonce"] = self.nonce
        return payload

    def as_dict(self, include_token: bool = False) -> Dict[str, Any]:
        """Safe to show a person or a model: no secret, no arguments.

        ``include_token=True`` is the explicit opt-in for a trusted sink and is
        the same payload as :meth:`approval_dict`.
        """
        return self.approval_dict() if include_token else self.public_dict()


def looks_destructive(*labels: str) -> Optional[str]:
    """The first destructive pattern any of these labels matches, if any.

    A button's accessible name is not the only place a risk hides: the text
    around it ("Delete account") and its ``value`` both count, so the caller
    passes every string it has.
    """
    for label in labels:
        text = str(label or "")
        if not text:
            continue
        for name, pattern in DESTRUCTIVE_PATTERNS:
            if pattern.search(text):
                return name
    return None


class ApprovalTokenStore:
    """Issues and verifies single-use SHA-256 approval tokens."""

    def __init__(self, ttl_seconds: float = 300.0, clock: Any = None) -> None:
        self.ttl_seconds = float(ttl_seconds)
        self.clock = clock or time.time
        #: Nonces already spent, with the moment each expired. A set that only
        #: grows is a slow leak in a long-lived browser session, and a nonce that
        #: has expired can never be verified again, so its record is dead weight
        #: from the moment it expires.
        self._used: Dict[str, float] = {}
        self._issued: Dict[str, float] = {}

    def issue(self, context: ActionContext, ttl_seconds: Optional[float] = None) -> ApprovalChallenge:
        nonce = secrets.token_urlsafe(12)
        expires_at = self.clock() + float(ttl_seconds or self.ttl_seconds)
        binding = context.binding(nonce, expires_at)
        digest = _sha256(canonical_json(binding))
        self._prune()
        self._issued[nonce] = expires_at
        return ApprovalChallenge(
            action=context.action,
            domain=context.domain,
            url=context.url,
            target_selector=context.target_selector,
            target_label=context.target_label,
            digest=digest,
            nonce=nonce,
            expires_at=expires_at,
            risk=context.risk,
        )

    def _prune(self) -> None:
        """Forget the approvals that can no longer be verified either way.

        An expired nonce cannot be spent (verify checks the clock) and cannot be
        issued again (the nonce is random), so keeping it only grows the store.
        Pruning on issue keeps the cost proportional to the live window rather
        than to the lifetime of the process.
        """
        now = self.clock()
        self._issued = {nonce: expiry for nonce, expiry in self._issued.items()
                        if expiry >= now}
        self._used = {nonce: expiry for nonce, expiry in self._used.items()
                      if expiry >= now}

    def verify(self, token: str, context: ActionContext) -> ApprovalChallenge:
        """Check a token against the action that is about to run.

        Order matters: shape, then replay, then expiry, then the digest. A
        tampered token fails on the digest, which is the check that means
        something; the others give a clearer error.
        """
        raw = str(token or "").strip()
        parts = raw.split(":")
        if len(parts) != 3 or parts[0] != "sha256":
            raise ApprovalTamperError(
                "approval token is not a sha256:<digest>:<nonce> token; "
                "request approval again with the browser_approve action"
            )
        _scheme, digest, nonce = parts
        if nonce in self._used:
            raise ApprovalTamperError("this approval token has already been used; approvals are single use")
        expires_at = self._issued.get(nonce)
        if expires_at is None:
            raise ApprovalTamperError("this approval token was not issued here")
        if self.clock() > expires_at:
            raise ApprovalRequiredError("the approval token has expired; request approval again")
        expected = _sha256(canonical_json(context.binding(nonce, expires_at)))
        if not secrets.compare_digest(expected, digest):
            raise ApprovalTamperError(
                "the approval token does not match this action: the url, the target or the "
                "arguments changed after it was issued"
            )
        self._used[nonce] = expires_at
        return ApprovalChallenge(
            action=context.action,
            domain=context.domain,
            url=context.url,
            target_selector=context.target_selector,
            target_label=context.target_label,
            digest=digest,
            nonce=nonce,
            expires_at=expires_at,
            risk=context.risk,
        )


class BrowserPolicy:
    """Decide the risk of an action, and hold the line on critical ones."""

    def __init__(
        self,
        *,
        allowed_domains: Optional[Iterable[str]] = None,
        auto_login_domains: Optional[Iterable[str]] = None,
        gate: Optional[ApprovalGate] = None,
        tokens: Optional[ApprovalTokenStore] = None,
        clock: Any = None,
        on_challenge: Optional[Callable[[ApprovalChallenge], None]] = None,
    ) -> None:
        self.allowed_domains = {str(domain).lower().strip(".") for domain in (allowed_domains or [])}
        self.auto_login_domains = {str(domain).lower().strip(".") for domain in (auto_login_domains or [])}
        #: The host the owner named when he asked for this work. Reading and
        #: searching inside it is what he asked for; leaving it is not.
        self.scope_host = ""
        self.gate = gate
        self.tokens = tokens or ApprovalTokenStore(clock=clock)
        self.clock = clock or time.time
        # An out-of-band approval sink: a console prompt, a phone notification, a
        # test. It receives the whole challenge, token included, so the model's
        # side of the exchange can stay token-free.
        self.on_challenge = on_challenge

    # ------------------------------------------------------------ domain
    def domain_allowed(self, domain: str) -> bool:
        """An empty allowlist means "any public host", not "every host"."""
        host = str(domain or "").lower().strip(".")
        if not host:
            return False
        if not self.allowed_domains:
            return True
        return any(host == allowed or host.endswith("." + allowed) for allowed in self.allowed_domains)

    def auto_login_allowed(self, domain: str) -> bool:
        host = str(domain or "").lower().strip(".")
        return any(host == allowed or host.endswith("." + allowed) for allowed in self.auto_login_domains)

    # -------------------------------------------------------------- risk
    def set_scope(self, url_or_host: str) -> str:
        """Name the site this work is about: the host the owner pointed at."""
        host = str(url_or_host or "").strip().lower()
        if "//" in host:
            host = urllib.parse.urlsplit(host).hostname or ""
        self.scope_host = host.strip(".")
        return self.scope_host

    def within_scope(self, host: str) -> bool:
        """Whether this host is the site he named, or under it.

        A subdomain of the named site is the same site, and a parent of it is
        too - a link from ``www.example.com`` to ``example.com`` never leaves.
        The parent only counts when it has a dot of its own: ``org`` is a suffix,
        not a site, and a link to it is a departure.
        """
        wanted = self.scope_host
        host = str(host or "").lower().strip(".")
        if not wanted or not host:
            return False
        if host == wanted or host.endswith("." + wanted):
            return True
        return "." in host and wanted.endswith("." + host)

    def classify(self, context: ActionContext) -> str:
        """The risk grade of one action. Never returns a lower grade by accident."""
        action = str(context.action or "").lower()
        # Leaving the site the owner named is not reading, so it is never free.
        # It is checked first, because every rule below is about work inside one
        # site and none of them should be able to downgrade a departure. What
        # counts as the destination differs by action: a navigation names it, a
        # click carries the link's own href, and a search carries the form it
        # would submit - a site's search box that posts somewhere else is a
        # search that leaves the site, whatever the box is called.
        if self.scope_host and action in ("navigate", "click", "search"):
            args = context.args or {}
            if action == "navigate":
                destination = str(context.domain or "")
            elif action == "click":
                destination = str(args.get("href") or "")
            else:
                destination = str(args.get("form_action") or "")
            host = destination_host(destination)
            if host and not self.within_scope(host):
                return CRITICAL
        if action == "search":
            # The owner's request to search a site he named is the permission to
            # search it - but only the site's own search box is a search, and only
            # inside the site he named. A comment box, a form that happens to
            # submit on Enter, or a box used before any site was named is not.
            args = context.args or {}
            if (args.get("search_box") and self.scope_host
                    and self.within_scope(context.domain)):
                # And the page it is on has to be the site he named: a box on a
                # page outside the scope is a search somewhere he did not ask for.
                return SAFE
            return CRITICAL
        labels = (context.target_label, str((context.args or {}).get("text", "")))
        if action in CRITICAL_ACTIONS:
            if action == "fill_secret" and self.auto_login_allowed(context.domain):
                return GUARDED
            return CRITICAL
        if action == "type_text":
            # Typing is ordinary; typing and pressing Enter inside a form submits
            # it, which is a commitment and needs approval. Typing a commitment
            # and pressing Enter commits it wherever it lands, so that is critical
            # too - "buy now" into a search box is a search, "buy now" plus Enter
            # is a purchase.
            args = context.args or {}
            if args.get("press_enter") and args.get("in_form"):
                return CRITICAL
            if args.get("press_enter") and args.get("text_destructive"):
                return CRITICAL
            if args.get("press_enter"):
                # Enter outside a <form> is the same gesture as a bare Enter: a
                # comment box built as contenteditable posts its comment with it,
                # and the policy cannot tell that page from a search box.
                return CRITICAL
        if action == "click":
            # A click is graded on what the element is, not on what it says. The
            # default for anything that is not a link is to ask: "Add to cart",
            # "Log in", "Comment", "Follow", "Save" and "Register" are ordinary
            # commits, and a list of commit words can never be complete. A short
            # list of *reading* words is the only thing that makes a control free,
            # because a missing reading word costs one question and a missing
            # commit word costs a commitment.
            args = context.args or {}
            # ``role`` is not read here on purpose: every <button> reports
            # role="button" from the scanner, so a rule on it would gate the
            # banner's dismiss and the pager's next. What separates a commit from a
            # reading gesture is the link shape and the words, below.
            role = str(args.get("role") or "").lower()
            tag = str(args.get("tag") or "").lower()
            href = str(args.get("href") or "")
            label = str(context.target_label or "")
            if looks_destructive(label):
                # A commitment is a commitment whatever else the label says and
                # whatever the element is: "Close account", "Next: place order",
                # "Pay and close" and a tab that deletes all ask.
                return CRITICAL
            if args.get("in_form"):
                # Anything inside a form can submit it.
                return CRITICAL
            if str(args.get("element_type") or "").lower() in ("submit", "image"):
                # A submit control is what the form is for, wherever it sits.
                return CRITICAL
            if tag == "a" and args.get("has_href") and web_href(href):
                # A real web link on the site he named: reading. Where it points
                # has already been checked for leaving the site, above, and a link
                # that says it commits was caught before this.
                return GUARDED
            if args.get("in_tablist"):
                # Inside a tablist, a control shows another part of the same page.
                # The claim has to be structural: a lone role="tab" is a word the
                # page writes on anything, and a destructive label and a form
                # control were already stopped above, so a "Subscribe" button in a
                # tablist still asks.
                return GUARDED
            if reading_control(label):
                return GUARDED
            return CRITICAL
        if action == "press_key":
            # A key is not a label, so the generic destructive-label rule below is
            # the wrong question here: "Delete" on an ordinary field is an editing
            # key, and the risk is the key plus where it lands. The rules are
            # therefore decided entirely here, and the action is never downgraded
            # by a label that happens to look calm.
            args = context.args or {}
            key = str(args.get("key") or "")
            label = str(context.target_label or "")
            base, modifiers = split_key(key)
            if base in SEND_BASES and SENDING_MODIFIERS.intersection(modifiers):
                # A modifier-plus-Enter sends the message, the comment or the post
                # on almost every site, in a form or out of one.
                return CRITICAL
            if base in SEND_BASES and args.get("in_form"):
                return CRITICAL
            if base in SEND_BASES and args.get("bare"):
                # No element named: the key goes to whatever has focus, and a site
                # whose commit control sits outside a form is not a rare shape.
                return CRITICAL
            if args.get("focus_cross_origin"):
                # The focused element is inside a frame nobody can read, so its
                # label is unknown and the key press is treated as committing.
                return CRITICAL
            if base in COMMIT_BASES and looks_destructive(label):
                # Covers Shift+Delete and Control+Backspace too: the base key is
                # what does the damage, the modifier only changes how.
                return CRITICAL
            return GUARDED
        if action == "handle_dialog":
            # Answering a dialog is what the page asked for; accepting one is what
            # commits. A dismissal, and any answer to an alert, still runs the
            # domain check, so the grade is guarded rather than safe.
            args = context.args or {}
            decision = str(args.get("decision") or "dismiss").lower()
            dialog_type = str(args.get("dialog_type") or "confirm").lower()
            if decision == "accept":
                # Accepting is the only thing a dialog can do that commits. An
                # alert says something and accepting it commits nothing, but a
                # confirm asks "do it?", a prompt supplies an answer and a
                # beforeunload throws away unsaved work, so all three are critical
                # whatever the message says: a model that can choose
                # the text of message_pattern can always choose a neutral one,
                # and "Delete this account?" would then be accepted on a name
                # alone. DialogController already flags every accept on confirm
                # and prompt as requiring approval; this is the same rule, in the
                # place that can actually refuse.
                if dialog_type in ("confirm", "prompt", "beforeunload"):
                    return CRITICAL
            return GUARDED
        if action == "drag_and_drop":
            # A drag onto a destructive target is a commitment: a kanban card into
            # "Completed", a file into "Delete", a slider to the maximum bid.
            args = context.args or {}
            if looks_destructive(str(args.get("source_label") or ""), str(args.get("target_label") or "")):
                return CRITICAL
            return GUARDED
        if action == "click_at":
            # A coordinate click is blind by nature, so the grade comes from what
            # the hit test found: a cross-origin frame cannot be inspected at all
            # and is treated as destructive rather than assumed harmless.
            args = context.args or {}
            if args.get("hit_cross_origin") or args.get("strict_blind_clicks"):
                return CRITICAL
            if looks_destructive(str(context.target_label or "")):
                return CRITICAL
            return GUARDED
        if action == "hover":
            return GUARDED
        if action in SAFE_ACTIONS:
            return SAFE
        if action in ("tabs", "tabs_list", "tabs_switch"):
            return SAFE
        destructive = looks_destructive(*labels)
        if destructive:
            return CRITICAL
        if action in GUARDED_ACTIONS:
            return GUARDED
        # An action this policy has never heard of is not automatically safe.
        return CRITICAL

    def check_domain(self, domain: str, *, risk: str) -> None:
        if risk == SAFE:
            return
        if not self.domain_allowed(domain):
            raise DomainNotAllowed(
                f"browser policy: {domain or '(no domain)'} is not in BROWSER_ALLOWED_DOMAINS"
            )

    # ---------------------------------------------------------- approval
    def challenge(self, context: ActionContext) -> ApprovalChallenge:
        """Issue a challenge for an action, without running it."""
        context = ActionContext(
            action=context.action,
            url=context.url,
            domain=context.domain,
            target_selector=context.target_selector,
            target_label=context.target_label,
            args=context.args,
            risk=self.classify(context),
        )
        challenge = self.tokens.issue(context)
        if self.on_challenge is not None:
            # The sink gets the full challenge; the caller that follows only ever
            # sees public_dict(). One notification per issued challenge.
            self.on_challenge(challenge)
        return challenge

    def authorize(self, context: ActionContext, token: Optional[str]) -> Tuple[str, Optional[ApprovalChallenge]]:
        """Classify, check the domain, and verify a token when one is needed.

        Returns the risk grade and the verified challenge (``None`` when the
        action needed no approval). Raises rather than returning a maybe.
        """
        risk = self.classify(context)
        self.check_domain(context.domain, risk=risk)
        if risk != CRITICAL:
            return risk, None
        if not token:
            challenge = self.challenge(context)
            public = challenge.public_dict()
            raise ApprovalRequiredError(
                "browser policy: this action needs approval. "
                f"{context.describe()} is {risk}. "
                f"Approve it with this challenge: {json.dumps(public, ensure_ascii=False)}",
                challenge=public,
            )
        if self.gate is not None:
            # The Phase 4A gate still decides whether this process may act at
            # all; the token decides whether it may act *this*.
            try:
                self.gate.require(context.action, purpose=context.domain or "browser", requester="browser")
            except ApprovalDenied as exc:
                raise ApprovalRequiredError(f"browser policy: {exc}") from exc
        return risk, self.tokens.verify(token, context)


def policy_from_settings(
    settings: Any,
    gate: Optional[ApprovalGate] = None,
    on_challenge: Optional[Callable[[ApprovalChallenge], None]] = None,
) -> BrowserPolicy:
    """Build a policy from Settings, so configuration lives in one place."""
    allowed = getattr(settings, "browser_allowed_domains", []) or []
    auto_login = getattr(settings, "browser_auto_login_domains", []) or []
    ttl = float(getattr(settings, "browser_approval_ttl_seconds", 300.0) or 300.0)
    return BrowserPolicy(
        allowed_domains=allowed,
        auto_login_domains=auto_login,
        gate=gate,
        tokens=ApprovalTokenStore(ttl_seconds=ttl),
        on_challenge=on_challenge,
    )
