"""A download that is counted as it arrives, not after it has landed.

Playwright hands over a finished file, so the byte limit used to bound what this
process kept, not what the far side sent: a hostile or merely careless server
could fill the disk before the check ran, and a lying `Content-Length` or a
chunked response made even a polite-looking cap meaningless. The file is
therefore fetched here, in Python, with the count applied to every chunk before
it is written, and the browser's own transfer is cancelled the moment its URL is
known so nothing is downloading in the background.

Three things this deliberately does not do:

* it does not follow redirects on its own. Each hop is judged by the caller and
  its cookies are asked for with that hop's own full URL, so a 302 cannot carry
  one site's cookies to another;
* it does not ask for compression. `Accept-Encoding: identity` is sent, and the
  cap is applied to the decoded bytes anyway, so a small gzip body cannot expand
  into a file over the limit;
* it does not replay a request. A download a POST produced, or one the browser
  made from a `blob:` or `data:` URL, is refused by name: re-sending a POST could
  submit a form twice, and a blob exists only inside the page.

The window this used to leave open, and no longer does: the hop check resolved
the hop's host, and httpx resolved it again when it connected, so a name that
answered one address for the check and another for the connection could point
the fetch somewhere the check refused. With ``pin`` supplied, the address the
caller validated is the address the request is sent to - the request URL carries
that address, the ``Host`` header carries the name, and httpcore's
``sni_hostname`` extension carries the name into the TLS handshake, so the
certificate is still verified against the hostname rather than the address. A
hop that cannot be pinned is refused, not fetched unpinned.
"""
from __future__ import annotations

import secrets
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

import httpx

from core.browser.transfers import sanitize_filename

#: How many redirects one download may take before it is refused.
MAX_REDIRECTS = 5
#: The statuses that carry a Location and no body worth keeping.
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


class DownloadTooLarge(RuntimeError):
    """A download exceeded the byte limit, so it was not kept."""


class DownloadRefused(RuntimeError):
    """A download this code will not fetch again, with the reason named."""


def _cookie_header(cookies: Sequence[Dict[str, Any]]) -> str:
    pairs = []
    for cookie in cookies:
        name = str(cookie.get("name") or "")
        value = str(cookie.get("value") or "")
        if name:
            pairs.append(f"{name}={value}")
    return "; ".join(pairs)


def _pinned_url(url: str, address: str) -> Tuple[str, str]:
    """The URL to send to ``address``, and the ``Host`` header that names the site.

    The name is kept for the header, for SNI and for the certificate; only the
    address the socket connects to changes.
    """
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if not host:
        raise DownloadRefused("a download URL with no host cannot be pinned")
    port = parts.port
    default_port = 443 if parts.scheme == "https" else 80
    literal = address
    if ":" in address and not address.startswith("["):
        literal = f"[{address}]"
    netloc = literal if port in (None, default_port) else f"{literal}:{port}"
    dial = urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, ""))
    host_header = host if port in (None, default_port) else f"{host}:{port}"
    return dial, host_header


async def fetch_bounded(
    url: str,
    *,
    max_bytes: int,
    destination: Path,
    name: Optional[str],
    method: str = "GET",
    cookies_for: Optional[Callable[[str], Awaitable[Sequence[Dict[str, Any]]]]] = None,
    hop_check: Optional[Callable[[str], Awaitable[Any]]] = None,
    pin: Optional[Callable[[str], Awaitable[Optional[str]]]] = None,
    client_factory: Optional[Callable[..., Any]] = None,
) -> Dict[str, Any]:
    """Fetch one download into ``destination``, counting every byte first."""
    scheme = str(url).split(":", 1)[0].lower()
    if scheme in ("blob", "data"):
        raise DownloadRefused(
            f"a {scheme}: download exists only inside the page and cannot be fetched "
            "again; it is refused rather than saved by the browser unbounded")
    if str(method).upper() != "GET":
        raise DownloadRefused(
            f"a download a {str(method).upper()} produced is refused: fetching it again "
            "could submit the request twice")
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    limit = int(max_bytes)
    chain: List[Tuple[str, int, str]] = []
    current = str(url)
    factory = client_factory or httpx.AsyncClient

    for hop in range(MAX_REDIRECTS + 1):
        # Judged for every hop, not just the first: a 302 to file:// or to
        # javascript: used to be caught only when the caller passed a hop check,
        # so a direct caller followed the redirect and handed the scheme to httpx.
        hop_text = str(current)
        hop_scheme = urlsplit(hop_text).scheme.lower()
        # A scheme only counts when it is one this code can name, or when the URL
        # carries "://". urlsplit alone is not enough in either direction:
        # "example.com:8080/x" parses with the scheme "example.com" - a host and a
        # port, echoed back as though they were a scheme - while httpx normalises
        # "file:///etc/passwd" to "file:/etc/passwd", a real scheme with no "://".
        known = ("http", "https", "file", "blob", "data", "javascript", "ftp", "mailto")
        if not hop_scheme or (hop_scheme not in known and "://" not in hop_text):
            raise DownloadRefused(
                "a download URL with no scheme before '://' is refused: the scheme is "
                "what decides whether it may be fetched"
                + (" (a redirect led there)" if hop else ""))
        if hop_scheme not in ("http", "https"):
            raise DownloadRefused(
                f"a {hop_scheme}: URL is not a download this code can fetch"
                + (" (a redirect led there)" if hop else ""))
        judged: Any = None
        if hop_check is not None:
            judged = await hop_check(current)
        address: Optional[str] = None
        if pin is not None:
            address = await pin(current)
            if not address:
                # Fail closed: an unpinned fetch is the window this exists to close.
                raise DownloadRefused(
                    "the hop could not be pinned to a checked address, so it is not "
                    "fetched at all")
        headers = {"Accept-Encoding": "identity", "Accept": "*/*"}
        if cookies_for is not None:
            # Awaited, and asked for with the hop's own URL rather than a bare
            # origin: the Playwright context's cookies() is a coroutine, and a
            # sync call to it used to raise inside a broad except and send every
            # download out with no cookies at all.
            jar = _cookie_header(await cookies_for(current))
            if jar:
                headers["Cookie"] = jar
        request_url = current
        extensions: Dict[str, Any] = {}
        if address:
            request_url, host_header = _pinned_url(current, address)
            headers["Host"] = host_header
            extensions["sni_hostname"] = (urlsplit(current).hostname or "").lower()
        async with factory(follow_redirects=False, timeout=30.0) as client:
            async with client.stream("GET", request_url, headers=headers,
                                     extensions=extensions) as response:
                content_type = str(response.headers.get("content-type") or "")
                chain.append((current, int(response.status_code), content_type))
                if response.status_code in REDIRECT_STATUSES:
                    location = response.headers.get("location")
                    if not location:
                        raise DownloadRefused("a redirect carried no Location")
                    current = str(httpx.URL(current).join(location))
                    continue
                if response.status_code != 200:
                    raise DownloadRefused(
                        f"the download answered {response.status_code}, which is not a file")
                declared = response.headers.get("content-length")
                if declared is not None:
                    try:
                        if int(declared) > limit:
                            raise DownloadTooLarge(
                                f"the server declared {int(declared)} bytes, over the "
                                f"{limit} byte limit; nothing was downloaded")
                    except ValueError:
                        pass
                temp = destination / f".part-{secrets.token_hex(6)}"
                total = 0
                try:
                    with temp.open("wb") as handle:
                        async for chunk in response.aiter_bytes():
                            # aiter_bytes() yields decoded bytes, so the cap is on
                            # what would land on disk, not on what crossed the wire.
                            total += len(chunk)
                            if total > limit:
                                raise DownloadTooLarge(
                                    f"the download passed the {limit} byte limit after "
                                    f"{total} bytes; it was cut off mid-stream")
                            handle.write(chunk)
                    final = destination / f"{secrets.token_hex(4)}-{sanitize_filename(name or 'download')}"
                    temp.replace(final)
                except BaseException:
                    temp.unlink(missing_ok=True)
                    raise
                return {
                    "pinned_address": address,
                    "path": str(final),
                    "byte_size": total,
                    "chain": chain,
                    "content_type": content_type,
                    "final_url": current,
                }
    raise DownloadRefused(f"the download took more than {MAX_REDIRECTS} redirects")
