"""Pin the browser's DNS at launch, so a name cannot answer twice.

Every other guard in this package judges a URL and then lets Chromium resolve the
name for itself. Between the judgment and the connection a name can answer a
public address to the guard and an internal one to the browser - the same window
the connector transport and the download fetch had.

Chromium's ``--host-resolver-rules`` closes it at launch: ``MAP host address``
makes the browser resolve that name to that address and to nothing else. Three
things this module refuses to leave half-done:

* the mapping covers every allowed domain, and every address in it was validated
  before launch. One bad answer refuses the launch rather than starting a browser
  with a mapping that points somewhere internal;
* the rule string ends with ``MAP * ~NOTFOUND``, so a host that is not in the
  mapping fails to resolve instead of resolving normally. ``MAP`` alone pins the
  names it lists and leaves every other name free, which is a half-pin;
* nothing here emits ``EXCLUDE``, which reopens resolution for a pattern, and a
  built string that somehow contained one is refused rather than launched.

Two limits, stated rather than discovered later:

* changing the allowed domains needs a new browser. The mapping is a launch
  argument, so a page already open keeps the old one;
* a proxy resolves the name itself and never asks this browser, so a configured
  proxy and a pin cannot both be in force. That combination is refused instead of
  silently pinning nothing.
"""
from __future__ import annotations

import ipaddress
from typing import Callable, Iterable, List, Mapping, Sequence, Tuple

#: The address a name that is not in the mapping resolves to: nowhere.
FAIL_CLOSED = "MAP * ~NOTFOUND"


class LaunchPinError(RuntimeError):
    """The browser will not be launched with the mapping that was asked for."""


def _is_wildcard(domain: str) -> bool:
    return "*" in domain


def build_rules(mapping: Mapping[str, str], *, fail_closed: bool = True) -> str:
    """The ``--host-resolver-rules`` string for one mapping.

    Refuses an empty mapping (a string of only ``MAP * ~NOTFOUND`` would brick
    every name in the browser, which is not what an empty allowlist means) and
    refuses any ``EXCLUDE`` that reached it.
    """
    if not mapping:
        raise LaunchPinError(
            "no hosts to pin: an empty mapping would resolve every name to nothing")
    parts: List[str] = []
    for host, address in mapping.items():
        name = str(host).strip().lower()
        if not name:
            raise LaunchPinError("a mapping entry has no host name")
        try:
            literal = ipaddress.ip_address(str(address).strip())
        except ValueError as exc:
            raise LaunchPinError(
                f"the mapping for {name} carries {address!r}, which is not an address") from exc
        parts.append(f"MAP {name} {literal}")
    if fail_closed:
        parts.append(FAIL_CLOSED)
    rules = ", ".join(parts)
    if "EXCLUDE" in rules.upper():
        raise LaunchPinError(
            "the rules contain EXCLUDE, which reopens resolution for a pattern; "
            "this browser is not launched with a rule that undoes the pin")
    return rules


def pinned_mapping(
    domains: Iterable[str],
    resolve: Callable[[str], str],
) -> Tuple[Mapping[str, str], List[str]]:
    """Resolve every allowed domain once, and refuse the launch if one is bad.

    ``resolve`` is the guardrail's own ``resolve_address``: it validates every
    answer a name gives and returns the address the connection may use, so the
    address mapped here is the address that was checked.
    """
    mapping: dict = {}
    for raw in domains:
        domain = str(raw).strip().lower().strip(".")
        if not domain:
            continue
        if _is_wildcard(domain):
            raise LaunchPinError(
                f"{domain} is a wildcard, and a wildcard cannot be enumerated at launch; "
                "pin the concrete hosts instead of launching with a mapping that covers "
                "only some of them")
        try:
            mapping[domain] = resolve(f"https://{domain}/")
        except Exception as exc:  # noqa: BLE001 - every failure refuses the launch
            raise LaunchPinError(
                f"{domain} could not be pinned ({type(exc).__name__}: {exc}); the browser "
                "is not launched with a mapping that points somewhere the guard refused"
            ) from exc
    return mapping, sorted(mapping)


def launch_args(
    domains: Sequence[str],
    resolve: Callable[[str], str],
    *,
    proxy: str = "",
    allow_external: bool = False,
) -> List[str]:
    """The launch arguments that pin the browser, or an empty list for no pin.

    An empty ``domains`` means this browser was configured with no allowlist, and
    a mapping built from nothing would resolve every name to nothing; the caller
    keeps the old behaviour and the operator's URL guard remains the boundary.
    """
    if not list(domains):
        return []
    if str(proxy or "").strip():
        raise LaunchPinError(
            "a proxy is configured: it resolves the name itself, so the launch pin "
            "would not apply; run this browser with one or the other")
    mapping, _hosts = pinned_mapping(domains, resolve)
    # ``allow_external`` keeps the pin on the names that were validated and drops
    # the fail-closed tail, so a page can pull its styles, scripts and fonts from
    # hosts nobody enumerated in advance. It gives up the guarantee that an
    # unnamed host cannot resolve, and the request guard - which still refuses
    # every private, loopback and metadata destination - is what remains.
    return [f"--host-resolver-rules={build_rules(mapping, fail_closed=not allow_external)}"]
