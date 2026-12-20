"""The browser driver: a thin, typed seam between the operator and Playwright.

Everything above this file talks to a :class:`BrowserSession` and a
:class:`PageDriver`, never to Playwright directly. That is what lets the whole
offline suite drive the operator with a fake page, and it is also why Playwright
is imported inside :meth:`PlaywrightBrowserDriver.launch` rather than at module
import: a machine that has never installed a browser can still run the tests,
import the package and read the code.

The driver does nothing clever on purpose. It maps one method to one Playwright
call, so the security decisions stay in one place - the operator and the policy -
and can be read without knowing Playwright.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import secrets
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import (
    Any, Awaitable, Callable, Dict, List, Optional, Protocol, Sequence, Tuple, runtime_checkable,
)
from urllib.parse import urlsplit

from core.browser.dialogs import DialogPrompt
from core.browser import launch_pin
from core.browser.stream_download import DownloadRefused, DownloadTooLarge, fetch_bounded
from core.browser.transfers import check_download, install, sanitize_filename


class DriverError(RuntimeError):
    """The driver could not do what it was asked."""


class PlaywrightNotInstalled(DriverError):
    """Playwright or its browser is missing on this machine."""



@dataclass(frozen=True)
class DownloadResult:
    """A download that was saved into the staging directory."""

    path: str
    suggested_filename: str
    byte_size: int
    sha256: str
    #: Every hop the counted stream took, as ``(url, status, content-type)``.
    #: The chain is the record of what was actually fetched: without it a
    #: two-hop download that changed host or type leaves no trace behind.
    chain: Tuple[Tuple[str, int, str], ...] = ()
    #: Whether the browser's own copy of the download is gone (Gap 4). ``False``
    #: means a file the byte cap never saw may still be on disk, and the caller is
    #: told rather than left to find it.
    browser_copy_removed: bool = True


@dataclass(frozen=True)
class RequestCheck:
    """One request the browser is about to make, for the route guard.

    Playwright hands the guard a request; this is the part of it a decision
    needs. ``resource_type`` is Playwright's own word (``document``, ``script``,
    ``image``, ``xhr``, ``fetch``...), which is how the bootstrap tab is told
    apart from a page the model asked for.
    """

    url: str
    is_navigation: bool = False
    is_main_frame: bool = False
    resource_type: str = ""


#: A route guard: return True to let the request through, False to abort it.
RequestGuard = Callable[[RequestCheck], Awaitable[bool]]

#: A dialog handler: decide now, return ("accept"|"dismiss", prompt_text or None).
DialogHandler = Callable[[DialogPrompt], Awaitable[Tuple[str, Optional[str]]]]


def _origin(url: str) -> str:
    """scheme://host:port, the part that decides what a frame may read."""
    try:
        parts = urlsplit(str(url or ""))
    except ValueError:
        return ""
    if not parts.scheme or not parts.hostname:
        return ""
    port = parts.port or (443 if parts.scheme == "https" else 80 if parts.scheme == "http" else 0)
    return f"{parts.scheme}://{parts.hostname.lower()}:{port}"


@dataclass(frozen=True)
class FrameInfo:
    """One frame on the page, as Python sees it.

    Frames have to be enumerated here rather than in page script: the Same
    Origin Policy means script inside the top document cannot read a
    cross-origin iframe's ``contentDocument`` at all. Playwright drives each
    frame through its own handle, which is the only way to reach one.
    """

    frame_id: str
    parent_frame_id: Optional[str]
    url: str
    name: str
    is_main: bool
    is_cross_origin: bool
    bbox: Tuple[int, int, int, int] = (0, 0, 0, 0)
    accessible: bool = True


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    """The SHA-256 of a file, read in chunks.

    ``read_bytes()`` on a 100 MB download puts 100 MB in the process heap for a
    digest that only needs a 32-byte window, so this reads a megabyte at a time.
    Kept here rather than imported from :mod:`core.files` so the driver stays a
    leaf: it knows files and Playwright, not the delivery engine.
    """
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def safe_download_name(suggested: str) -> str:
    """A file name from a server's suggestion that is safe to put on disk.

    ``Path(name).name`` is not enough: it returns ``""`` for ``""`` and keeps
    ``".."``, and a name is written by the far side of the connection. Control
    characters and path separators are dropped, the result is bounded, and an
    empty or dot-only name becomes ``download.bin``.
    """
    raw = str(suggested or "")
    raw = _CONTROL_CHARS.sub("", raw).replace("\\", "/")
    name = raw.split("/")[-1].strip().strip(".")
    if not name:
        return "download.bin"
    return name[:180]


@runtime_checkable
class PageDriver(Protocol):
    """One page. Implemented by Playwright, and by the fake in the test suite."""

    url: str

    async def title(self) -> str: ...

    async def evaluate(self, expression: str) -> Any: ...

    async def frames(self) -> List[FrameInfo]: ...

    async def frame_evaluate(self, frame_id: Optional[str], expression: str) -> Any: ...

    async def goto(self, url: str) -> None: ...

    async def fill(
        self, selector: str, value: str, *, frame_id: Optional[str] = None, shadow_path: Sequence[str] = ()
    ) -> None: ...

    async def click(
        self,
        selector: str,
        *,
        button: str = "left",
        click_count: int = 1,
        frame_id: Optional[str] = None,
        shadow_path: Sequence[str] = (),
    ) -> None: ...

    async def type_text(
        self,
        selector: str,
        text: str,
        *,
        clear_first: bool = True,
        press_enter: bool = False,
        frame_id: Optional[str] = None,
        shadow_path: Sequence[str] = (),
    ) -> None: ...

    async def press(
        self, selector: str, key: str, *, frame_id: Optional[str] = None, shadow_path: Sequence[str] = ()
    ) -> None: ...

    async def press_keyboard(self, key: str) -> None: ...

    async def select_option(
        self,
        selector: str,
        *,
        value: Optional[str] = None,
        label: Optional[str] = None,
        frame_id: Optional[str] = None,
        shadow_path: Sequence[str] = (),
    ) -> None: ...

    async def hover(
        self, selector: str, *, frame_id: Optional[str] = None, shadow_path: Sequence[str] = ()
    ) -> None: ...

    async def hover_at(self, x: float, y: float) -> None: ...

    async def click_at(
        self, x: float, y: float, *, button: str = "left", click_count: int = 1
    ) -> None: ...

    async def drag_and_drop(
        self,
        source_selector: Optional[str] = None,
        target_selector: Optional[str] = None,
        *,
        source_frame_id: Optional[str] = None,
        target_frame_id: Optional[str] = None,
        source_xy: Optional[Tuple[float, float]] = None,
        target_xy: Optional[Tuple[float, float]] = None,
        steps: int = 10,
        source_shadow_path: Sequence[str] = (),
        target_shadow_path: Sequence[str] = (),
    ) -> None: ...

    async def scroll(self, *, direction: str = "down", amount: int = 600) -> None: ...

    async def screenshot(self, *, full_page: bool = False) -> bytes: ...

    async def wait_for(
        self,
        *,
        selector: Optional[str] = None,
        text: Optional[str] = None,
        state: Optional[str] = None,
        timeout_ms: int = 10000,
    ) -> None: ...

    async def set_input_files(
        self, selector: str, path: str, *, frame_id: Optional[str] = None, shadow_path: Sequence[str] = ()
    ) -> None: ...

    async def download(
        self,
        selector: str,
        *,
        max_bytes: int,
        destination: str,
        frame_id: Optional[str] = None,
        shadow_path: Sequence[str] = (),
        allowed_extensions: Optional[Sequence[str]] = None,
        hop_check: Optional[Callable[[str], Awaitable[Any]]] = None,
        pin: Optional[Callable[[str], Awaitable[Optional[str]]]] = None,
    ) -> DownloadResult: ...


@runtime_checkable
class BrowserSession(Protocol):
    """One browser with one context. Owns the page and the tabs."""

    async def page(self) -> PageDriver: ...

    async def tabs(self, action: str, tab_id: Optional[str] = None, url: Optional[str] = None) -> Dict[str, Any]: ...

    async def set_request_guard(self, guard: Optional[RequestGuard]) -> None: ...

    async def set_dialog_handler(self, handler: Optional[DialogHandler]) -> None: ...

    async def storage_state(self) -> Dict[str, Any]: ...

    async def set_storage_state(self, state: Dict[str, Any]) -> None: ...

    async def close(self) -> None: ...


class PlaywrightPageDriver:
    """The real page, one method per Playwright call."""

    def __init__(self, page: Any, *, action_timeout_ms: int = 15000,
                 context: Any = None) -> None:
        self._page = page
        #: The BrowserContext the page belongs to, for the cookie jar. It has to
        #: be handed in: the page driver does not own the context, and a
        #: ``getattr(self, "_context")`` that never existed made every download
        #: go out with an empty jar while the broad except hid it.
        self._context = context
        self.action_timeout_ms = int(action_timeout_ms)
        self._page.set_default_timeout(self.action_timeout_ms)
        self._frame_map: Dict[str, Any] = {}

    @property
    def url(self) -> str:
        return str(getattr(self._page, "url", "") or "")

    async def title(self) -> str:
        return str(await self._page.title())

    async def evaluate(self, expression: str) -> Any:
        return await self._page.evaluate(expression)

    # ------------------------------------------------------------- frames
    @staticmethod
    def _is_main(frame_id: Optional[str]) -> bool:
        return frame_id in (None, "", "main")

    async def frames(self) -> List[FrameInfo]:
        """Every frame on the page, main first, children in tree order.

        The ids are stable for the life of the page (``main``, ``f1``, ``f2``...)
        and the map is rebuilt on every call, so a frame that appeared or went
        away is reflected instead of remembered.
        """
        try:
            frames = list(getattr(self._page, "frames", []) or [])
        except Exception:  # noqa: BLE001 - a closed page has no frames
            frames = []
        main = getattr(self._page, "main_frame", None)
        main_url = str(getattr(main, "url", "") or self.url)
        main_origin = _origin(main_url)
        self._frame_map = {}
        infos: List[FrameInfo] = []
        if main is not None:
            self._frame_map["main"] = main
        infos.append(
            FrameInfo(
                frame_id="main",
                parent_frame_id=None,
                url=main_url,
                name=str(getattr(main, "name", "") or ""),
                is_main=True,
                is_cross_origin=False,
            )
        )
        index = 0
        for frame in frames:
            if frame is main:
                continue
            index += 1
            frame_id = f"f{index}"
            self._frame_map[frame_id] = frame
            parent = getattr(frame, "parent_frame", None)
            parent_id = "main"
            if parent is not None and parent is not main:
                for known_id, known in self._frame_map.items():
                    if known is parent:
                        parent_id = known_id
                        break
            frame_url = str(getattr(frame, "url", "") or "")
            infos.append(
                FrameInfo(
                    frame_id=frame_id,
                    parent_frame_id=parent_id,
                    url=frame_url,
                    name=str(getattr(frame, "name", "") or ""),
                    is_main=False,
                    is_cross_origin=bool(main_origin and _origin(frame_url) and _origin(frame_url) != main_origin),
                    bbox=await self._frame_bbox(frame),
                )
            )
        return infos

    async def _frame_bbox(self, frame: Any) -> Tuple[int, int, int, int]:
        """Where the iframe sits in the main viewport, so its marks line up."""
        try:
            element = await frame.frame_element()
            box = await element.bounding_box()
        except Exception:  # noqa: BLE001 - a detached or hidden frame has no box
            return (0, 0, 0, 0)
        if not box:
            return (0, 0, 0, 0)
        return (
            int(round(float(box.get("x") or 0))),
            int(round(float(box.get("y") or 0))),
            int(round(float(box.get("width") or 0))),
            int(round(float(box.get("height") or 0))),
        )

    def _frame(self, frame_id: Optional[str]) -> Any:
        """The Playwright frame for an id, refused rather than guessed."""
        if self._is_main(frame_id):
            return self._page.main_frame
        frame = self._frame_map.get(str(frame_id))
        if frame is None:
            raise DriverError(f"no frame {frame_id!r} on this page; call frames() to see them")
        try:
            detached = bool(frame.is_detached())
        except Exception:  # noqa: BLE001 - a frame we cannot ask about is not usable
            detached = True
        if detached:
            raise DriverError(f"frame {frame_id!r} has been detached from the page")
        return frame

    async def frame_evaluate(self, frame_id: Optional[str], expression: str) -> Any:
        if self._is_main(frame_id):
            return await self._page.evaluate(expression)
        return await self._frame(frame_id).evaluate(expression)

    def _locator(
        self, selector: str, frame_id: Optional[str] = None, shadow_path: Sequence[str] = ()
    ) -> Any:
        """The element a locator names, inside its frame and its shadow hosts.

        Playwright's CSS engine pierces open shadow roots, but it pierces all of
        them: two open hosts in one frame that both contain ``#submit`` are two
        matches for one selector, and ``.first`` picks whichever comes first in
        the frame. Chaining the hosts with ``>>`` names the path explicitly, which
        is the same path the scanner recorded and the label reader walks.
        """
        scoped = " >> ".join([*shadow_path, selector]) if shadow_path else selector
        # No ``.first``: a selector that matches two elements is ambiguous, and
        # Playwright's strict mode refuses it by name instead of picking whichever
        # comes first. Picking silently is how an action lands on the wrong button
        # while the label that was classified came from the other one.
        if self._is_main(frame_id):
            return self._page.locator(scoped)
        return self._frame(frame_id).locator(scoped)

    # ------------------------------------------------------------- actions
    async def goto(self, url: str) -> None:
        await self._page.goto(url, wait_until="domcontentloaded")

    async def fill(
        self, selector: str, value: str, *, frame_id: Optional[str] = None, shadow_path: Sequence[str] = ()
    ) -> None:
        # The boundary the credential bridge relies on: the value reaches this
        # call and nothing above it.
        await self._locator(selector, frame_id, shadow_path).fill(value)

    async def click(
        self,
        selector: str,
        *,
        button: str = "left",
        click_count: int = 1,
        frame_id: Optional[str] = None,
        shadow_path: Sequence[str] = (),
    ) -> None:
        await self._locator(selector, frame_id, shadow_path).click(
            button=button, click_count=int(click_count)
        )

    async def type_text(
        self,
        selector: str,
        text: str,
        *,
        clear_first: bool = True,
        press_enter: bool = False,
        frame_id: Optional[str] = None,
        shadow_path: Sequence[str] = (),
    ) -> None:
        locator = self._locator(selector, frame_id, shadow_path)
        if clear_first:
            await locator.fill("")
        await locator.type(text)
        if press_enter:
            await locator.press("Enter")

    async def press(
        self, selector: str, key: str, *, frame_id: Optional[str] = None, shadow_path: Sequence[str] = ()
    ) -> None:
        await self._locator(selector, frame_id, shadow_path).press(key)

    async def press_keyboard(self, key: str) -> None:
        """A key with no element: whatever is focused, or the page itself."""
        await self._page.keyboard.press(key)

    async def select_option(
        self,
        selector: str,
        *,
        value: Optional[str] = None,
        label: Optional[str] = None,
        frame_id: Optional[str] = None,
        shadow_path: Sequence[str] = (),
    ) -> None:
        locator = self._locator(selector, frame_id, shadow_path)
        if value is not None:
            await locator.select_option(value=value)
        elif label is not None:
            await locator.select_option(label=label)
        else:
            raise DriverError("select_option needs a value or a label")

    async def hover(
        self, selector: str, *, frame_id: Optional[str] = None, shadow_path: Sequence[str] = ()
    ) -> None:
        await self._locator(selector, frame_id, shadow_path).hover()

    async def hover_at(self, x: float, y: float) -> None:
        await self._page.mouse.move(float(x), float(y))

    async def click_at(
        self, x: float, y: float, *, button: str = "left", click_count: int = 1
    ) -> None:
        await self._page.mouse.click(float(x), float(y), button=button, click_count=int(click_count))

    async def drag_and_drop(
        self,
        source_selector: Optional[str] = None,
        target_selector: Optional[str] = None,
        *,
        source_frame_id: Optional[str] = None,
        target_frame_id: Optional[str] = None,
        source_xy: Optional[Tuple[float, float]] = None,
        target_xy: Optional[Tuple[float, float]] = None,
        steps: int = 10,
        source_shadow_path: Sequence[str] = (),
        target_shadow_path: Sequence[str] = (),
    ) -> None:
        """Drag from one place to another, by selector or by point.

        Selector to selector inside one frame is Playwright's own ``drag_to``.
        Anything that crosses a frame boundary, or names points, is driven by the
        mouse: a drag is a press, a series of moves and a release, and a slider
        or a kanban board only responds to the moves.
        """
        moves = max(1, int(steps))
        if source_xy is not None and target_xy is not None:
            await self._page.mouse.move(float(source_xy[0]), float(source_xy[1]))
            await self._page.mouse.down()
            await self._page.mouse.move(float(target_xy[0]), float(target_xy[1]), steps=moves)
            await self._page.mouse.up()
            return
        if (
            source_selector
            and target_selector
            and self._is_main(source_frame_id)
            and self._is_main(target_frame_id)
        ):
            await self._locator(source_selector, None, source_shadow_path).drag_to(
                self._locator(target_selector, None, target_shadow_path)
            )
            return
        start = await self._center(source_selector, source_frame_id, source_xy, source_shadow_path)
        end = await self._center(target_selector, target_frame_id, target_xy, target_shadow_path)
        await self._page.mouse.move(start[0], start[1])
        await self._page.mouse.down()
        await self._page.mouse.move(end[0], end[1], steps=moves)
        await self._page.mouse.up()

    async def _center(
        self,
        selector: Optional[str],
        frame_id: Optional[str],
        point: Optional[Tuple[float, float]],
        shadow_path: Sequence[str] = (),
    ) -> Tuple[float, float]:
        """The viewport point to press or release at, from a box or a point."""
        if point is not None:
            return float(point[0]), float(point[1])
        if not selector:
            raise DriverError("drag_and_drop needs a selector or a point at each end")
        locator = self._locator(selector, frame_id, shadow_path)
        try:
            box = await locator.bounding_box()
        except Exception as exc:  # noqa: BLE001 - an element that cannot be measured
            raise DriverError(f"cannot measure {selector!r} to drag from ({type(exc).__name__})") from exc
        if not box:
            raise DriverError(f"{selector!r} has no box to drag from")
        offset_x = 0.0
        offset_y = 0.0
        if not self._is_main(frame_id):
            frame_box = await self._frame_bbox(self._frame(frame_id))
            offset_x, offset_y = float(frame_box[0]), float(frame_box[1])
        return (
            offset_x + float(box.get("x") or 0) + float(box.get("width") or 0) / 2.0,
            offset_y + float(box.get("y") or 0) + float(box.get("height") or 0) / 2.0,
        )

    async def scroll(self, *, direction: str = "down", amount: int = 600) -> None:
        delta = -abs(int(amount)) if str(direction).lower() == "up" else abs(int(amount))
        await self._page.evaluate(f"window.scrollBy(0, {delta})")

    async def screenshot(self, *, full_page: bool = False) -> bytes:
        return await self._page.screenshot(full_page=bool(full_page))

    async def wait_for(
        self,
        *,
        selector: Optional[str] = None,
        text: Optional[str] = None,
        state: Optional[str] = None,
        timeout_ms: int = 10000,
        frame_id: Optional[str] = None,
    ) -> None:
        scope = self._page if self._is_main(frame_id) else self._frame(frame_id)
        if selector:
            await scope.wait_for_selector(selector, timeout=int(timeout_ms), state="visible")
            return
        if text:
            await scope.get_by_text(text, exact=False).first.wait_for(
                timeout=int(timeout_ms), state="visible"
            )
            return
        await self._page.wait_for_load_state(state or "networkidle", timeout=int(timeout_ms))

    async def set_input_files(
        self, selector: str, path: str, *, frame_id: Optional[str] = None, shadow_path: Sequence[str] = ()
    ) -> None:
        await self._locator(selector, frame_id, shadow_path).set_input_files(path)

    async def download(
        self,
        selector: str,
        *,
        max_bytes: int,
        destination: str,
        frame_id: Optional[str] = None,
        shadow_path: Sequence[str] = (),
        allowed_extensions: Optional[Sequence[str]] = None,
        hop_check: Optional[Callable[[str], Awaitable[Any]]] = None,
        pin: Optional[Callable[[str], Awaitable[Optional[str]]]] = None,
    ) -> DownloadResult:
        """Click something that downloads, then fetch it here with a counted read.

        The click reveals the URL; the browser's own transfer is cancelled at
        once, and the file is streamed in Python so the byte limit is applied to
        every chunk before it is written. What the browser would have done in the
        background - land the whole file in a temporary directory and hand over a
        finished path - is exactly what made the old limit post-hoc.
        """
        # The method the browser used is the one thing the Download object does
        # not carry, and re-fetching a POST as a GET is exactly the failure this
        # map exists to stop. What it can and cannot see was measured, not
        # assumed: a plain link download emits no request event at all in this
        # Chromium, while a download a form POST produced emits one for its own
        # URL (both halves are tests in TestRealChromium4C3Smoke). The map is
        # therefore empty for the ordinary case and carries the method for the
        # case that matters.
        #: Every method the browser used for a URL, in the order it used them.
        #: A map of one method per URL lost that order: a POST that a 303 turns
        #: into a GET on the same URL ended up holding whichever request fired
        #: last, and the re-fetch then claimed to know which request made the
        #: file when it did not.
        methods: Dict[str, List[str]] = {}

        def remember_request(request: Any) -> None:
            try:
                url = str(getattr(request, "url", "") or "")
                if url:
                    seen = methods.setdefault(url, [])
                    seen.append(str(getattr(request, "method", "") or "").upper())
            except Exception:  # noqa: BLE001 - a listener must never break the download
                return

        request_listening = False
        try:
            self._page.on("request", remember_request)
            request_listening = True
        except Exception:  # noqa: BLE001 - a page without events still downloads
            request_listening = False
        try:
            async with self._page.expect_download() as pending:
                await self._locator(selector, frame_id, shadow_path).click()
            download = await pending.value
        finally:
            if request_listening:
                try:
                    self._page.remove_listener("request", remember_request)
                except Exception:  # noqa: BLE001
                    pass
        download_url = str(getattr(download, "url", "") or "")
        suggested = str(getattr(download, "suggested_filename", "") or "")
        # Fail closed on anything the browser actually told us, and refuse to
        # guess when a request we cannot attribute was in flight. That branch has
        # a known cost: a page that fires an XHR or a beacon of its own while the
        # link is clicked will refuse the download rather than risk replaying a
        # POST. It is a deliberate trade, recorded here so it is not discovered
        # as a mystery. The one case
        # that has no record at all is the plain link download, which is
        # measured to emit no request event; that measurement is a test, so if
        # it stops being true the test fails rather than this line going quiet.
        used = [str(m) for m in methods.get(download_url) or []]
        # A blank method is not a missing one: dropping it here made ["", "GET"]
        # look like a clean GET, and the download was fetched on a guess.
        if any(not method.strip() for method in used):
            raise DownloadRefused(
                "the browser recorded a request for " + download_url + " with no method, "
                "so the download's method is unknown; it is refused rather than fetched again")
        distinct = {method.strip().upper() for method in used}
        if len(distinct) > 1:
            # POST /export then 303 then GET /export: both requests named the same
            # URL, and which one produced the bytes is not something this code can
            # see. Refused by name rather than replayed as a GET.
            raise DownloadRefused(
                "the browser requested " + download_url + " with more than one method "
                "(" + ", ".join(sorted(distinct)) + ") during this click, so which request "
                "produced the file is unknown; it is refused rather than fetched again")
        recorded = used[-1].strip().upper() if used else ""
        if recorded:
            method = recorded
        elif methods:
            raise DownloadRefused(
                "the browser made a request during this click that it did not "
                "attribute to the download, so the download's method is unknown; "
                "it is refused rather than fetched again as a GET")
        else:
            method = "GET"
        # Cancel the browser's own transfer before it has written the file: the
        # counted read below is the only path that is allowed to produce bytes.
        #
        # Gap 4: cancelling is a race, not a guarantee. The download may already
        # have finished, or finish between the cancel and the delete, and the
        # browser's copy is a file no byte cap ever saw. So the copy is deleted
        # afterwards and its absence is reported; a file that survives is named in
        # the result rather than left on disk for nobody to notice.
        try:
            await download.cancel()
        except Exception:  # noqa: BLE001 - an already-finished download cannot be cancelled
            pass
        browser_copy_gone = await self._discard_browser_copy(download)
        # The stream writes into a directory this call owns, and install() moves
        # the checked file into the destination. That is the same guard the old
        # path had and this one dropped when it stopped calling install(): a
        # symlinked destination directory or a symlinked target is refused, the
        # target has to stay inside the real directory, and the copy is atomic.
        staging = Path(tempfile.mkdtemp(prefix="sov-download-"))
        try:
            fetched = await fetch_bounded(
                download_url,
                max_bytes=int(max_bytes),
                destination=staging,
                name=suggested,
                method=method,
                cookies_for=self._cookies_for,
                hop_check=hop_check,
                pin=pin,
            )
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        source = Path(fetched["path"])
        size = int(fetched["byte_size"])
        name = sanitize_filename(suggested or source.name)
        try:
            verdict = check_download(
                source,
                max_bytes=int(max_bytes),
                name=name,
                declared_mime=str(fetched.get("content_type") or "") or None,
                allowed_extensions=allowed_extensions,
            )
        except BaseException:
            # BaseException, like the stream above it: a CancelledError is not an
            # Exception, and it used to leave this call's staging directory behind.
            shutil.rmtree(staging, ignore_errors=True)
            raise
        try:
            # The name keeps the random prefix that separates two downloads in
            # the same second; install() sanitises it again and refuses a
            # symlinked destination or a target that escapes it.
            target = install(source, Path(destination), source.name)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        digest = sha256_file(target)
        return DownloadResult(
            path=str(target),
            suggested_filename=name,
            byte_size=size,
            sha256=digest,
            chain=tuple(tuple(hop) for hop in (fetched.get("chain") or ())),
            browser_copy_removed=browser_copy_gone,
        )

    async def _discard_browser_copy(self, download: Any) -> bool:
        """Delete the browser's own copy of a download and report whether it is gone.

        ``cancel()`` stops a transfer that has not finished; it does nothing about
        one that has. Playwright's ``delete()`` removes the file it wrote, and
        ``path()`` says where that is, so this deletes, then unlinks whatever path
        is still reported, then answers whether the file is gone. A failure here
        is not allowed to turn a good download into an exception - it is reported.
        """
        try:
            await download.delete()
        except Exception:  # noqa: BLE001 - nothing to delete is not a failure
            pass
        path: Optional[str] = None
        try:
            path = str(await download.path() or "")
        except Exception:  # noqa: BLE001 - a failed download has no path
            path = None
        if path:
            try:
                Path(path).unlink(missing_ok=True)
            except OSError:
                return False
            return not Path(path).exists()
        return True

    async def _cookies_for(self, url: str) -> List[Dict[str, Any]]:
        """The cookies the context holds for this hop's own URL, and no other.

        A redirect is followed by this code, one hop at a time, so the jar is
        asked for per hop: a 302 from one site to another carries the first
        site's cookies to the first site only. The full URL is passed rather
        than a bare origin so a cookie scoped to a path comes back too.

        ``BrowserContext.cookies()`` is a coroutine on the async API. Calling it
        without awaiting built a coroutine, ``list()`` raised TypeError, and a
        broad except turned that into an empty jar - so a download behind a login
        went out with no cookies and said nothing. A page driver with no context
        (a double in a test) has no jar; anything else that fails raises.
        """
        if self._context is None:
            return []
        return list(await self._context.cookies([url]) or [])


def _launch_resolver(config: Any) -> Any:
    """The guardrail a launch pin resolves through, with this config's flags.

    Imported here rather than at module scope: the operator imports this module,
    so a module-level import of it would be circular.
    """
    from core.browser.operator import UrlGuardrail

    return UrlGuardrail(
        allow_local_test_urls=bool(getattr(config, "allow_local_test_urls", False)))


class PlaywrightBrowserDriver:
    """One Chromium, one context, one page. Nothing more."""

    def __init__(self, playwright: Any, browser: Any, context: Any, config: Any) -> None:
        self._playwright = playwright
        self._browser = browser
        self._context = context
        self.config = config
        self._pages: List[Any] = []
        self._current = 0
        self._request_guard: Optional[RequestGuard] = None
        self._route_attached = False
        self._dialog_handler: Optional[DialogHandler] = None

    # ------------------------------------------------------------- launch
    @classmethod
    async def launch(cls, config: Any) -> "PlaywrightBrowserDriver":
        """Start Chromium. Raises :class:`PlaywrightNotInstalled` with the fix."""
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:  # pragma: no cover - exercised only without the package
            raise PlaywrightNotInstalled(
                "playwright is not installed: run `pip install playwright` and then "
                "`playwright install chromium`"
            ) from exc
        playwright = await async_playwright().start()
        launch_kwargs: Dict[str, Any] = {"headless": bool(config.headless)}
        if getattr(config, "proxy", ""):
            launch_kwargs["proxy"] = {"server": str(config.proxy)}
        # Pin the browser's own DNS at launch: every allowed domain is resolved
        # once, validated, and mapped; every other name fails to resolve. This
        # raises rather than launching a browser whose mapping points inside.
        pin_args = launch_pin.launch_args(
            tuple(getattr(config, "allowed_domains", ()) or ()),
            _launch_resolver(config).resolve_address,
            proxy=str(getattr(config, "proxy", "") or ""),
            allow_external=bool(getattr(config, "allow_external_subresources", False)),
        )
        if pin_args:
            launch_kwargs["args"] = pin_args
        try:
            browser = await playwright.chromium.launch(**launch_kwargs)
        except Exception as exc:  # noqa: BLE001 - a missing browser binary lands here
            await playwright.stop()
            raise PlaywrightNotInstalled(
                "chromium did not start, which usually means it is not installed: run "
                f"`playwright install chromium` ({type(exc).__name__}: {exc})"
            ) from exc
        context = await browser.new_context(**cls._context_kwargs(config))
        return cls(playwright, browser, context, config)

    @staticmethod
    def _context_kwargs(config: Any) -> Dict[str, Any]:
        width, height = getattr(config, "viewport", (1280, 800))
        kwargs: Dict[str, Any] = {
            "viewport": {"width": int(width), "height": int(height)},
            "locale": str(getattr(config, "locale", "en-US") or "en-US"),
            "timezone_id": str(getattr(config, "timezone", "UTC") or "UTC"),
            "ignore_https_errors": False,
        }
        if getattr(config, "user_agent", ""):
            kwargs["user_agent"] = str(config.user_agent)
        return kwargs

    # ------------------------------------------------------------ requests
    async def set_request_guard(self, guard: Optional[RequestGuard]) -> None:
        """Attach a guard to every request this context makes.

        The guardrail and the domain policy see a URL before ``goto`` and that is
        all they see: a 302, a ``<meta refresh>``, a form post or an
        ``<img src="http://169.254.169.254/">`` is a request the far side chose, so
        the only place to judge it is the request itself.
        """
        self._request_guard = guard
        if guard is not None:
            await self._attach_route()

    async def _attach_route(self) -> None:
        """(Re-)attach the route handler to the current context.

        A new context - which ``set_storage_state`` makes - has no routes, so
        this runs again there. Without that, restoring a login would quietly
        remove the guard for the rest of the session.
        """
        if self._request_guard is None:
            self._route_attached = False
            return
        try:
            await self._context.route("**/*", self._handle_route)
            self._route_attached = True
        except Exception as exc:  # noqa: BLE001 - a context that cannot be routed is not guarded
            self._route_attached = False
            raise DriverError(f"browser: could not attach the request guard ({type(exc).__name__})") from exc

    async def _handle_route(self, route: Any, request: Any) -> None:
        """Judge one request, then let it through or abort it."""
        guard = self._request_guard
        if guard is None:
            await route.continue_()
            return
        navigation = getattr(request, "is_navigation_request", False)
        if callable(navigation):
            navigation = navigation()
        frame = getattr(request, "frame", None)
        parent = getattr(frame, "parent_frame", None) if frame is not None else None
        check = RequestCheck(
            url=str(getattr(request, "url", "") or ""),
            is_navigation=bool(navigation),
            is_main_frame=bool(frame is not None and parent is None),
            resource_type=str(getattr(request, "resource_type", "") or ""),
        )
        try:
            allowed = bool(await guard(check))
        except Exception:  # noqa: BLE001 - a guard that raises has not approved anything
            allowed = False
        if allowed:
            await route.continue_()
        else:
            await route.abort("blockedbyclient")

    # --------------------------------------------------------------- page
    async def page(self) -> PlaywrightPageDriver:
        if not self._pages:
            self._pages.append(await self._context.new_page())
            self._attach_dialog_handler(self._pages[-1])
        return PlaywrightPageDriver(self._pages[self._current],
                                    action_timeout_ms=self.config.action_timeout_ms,
                                    context=self._context)

    # -------------------------------------------------------------- dialogs
    async def set_dialog_handler(self, handler: Optional[DialogHandler]) -> None:
        """Answer native dialogs from Python, without ever blocking the page.

        Playwright freezes the page's JavaScript inside this event until the
        handler accepts or dismisses, so the handler it gets must decide
        immediately. The decision itself is made by the operator's controller;
        this class only carries it to the dialog.
        """
        self._dialog_handler = handler
        for page in list(self._pages):
            self._attach_dialog_handler(page)

    def _attach_dialog_handler(self, page: Any) -> None:
        if self._dialog_handler is None:
            return
        try:
            page.on("dialog", self._on_dialog)
        except Exception:  # noqa: BLE001 - a closed page has no events left
            pass

    def _on_dialog(self, dialog: Any) -> None:
        """Schedule the decision and return at once, so the page is not held."""
        try:
            asyncio.ensure_future(self._dispatch_dialog(dialog))
        except RuntimeError:  # pragma: no cover - no loop means nothing to schedule on
            pass

    async def _dispatch_dialog(self, dialog: Any) -> None:
        handler = self._dialog_handler
        if handler is None:
            return
        prompt = DialogPrompt(
            dialog_type=str(getattr(dialog, "type", "") or "alert").lower(),
            message=str(getattr(dialog, "message", "") or ""),
            default_value=str(getattr(dialog, "default_value", "") or ""),
            url=str(getattr(getattr(dialog, "page", None), "url", "") or ""),
        )
        try:
            action, text = await handler(prompt)
        except Exception:  # noqa: BLE001 - a handler that fails must still unblock the page
            action, text = "dismiss", None
        try:
            if str(action).lower() == "accept":
                if text is not None and prompt.dialog_type == "prompt":
                    await dialog.accept(str(text))
                else:
                    await dialog.accept()
            else:
                await dialog.dismiss()
        except Exception:  # noqa: BLE001 - the dialog may already be gone
            pass

    async def tabs(self, action: str, tab_id: Optional[str] = None, url: Optional[str] = None) -> Dict[str, Any]:
        action = str(action or "list").lower()
        if action == "list":
            return {
                "tabs": [
                    {"tab_id": str(index), "url": page.url, "active": index == self._current}
                    for index, page in enumerate(self._pages)
                ]
            }
        if action == "new":
            page = await self._context.new_page()
            self._attach_dialog_handler(page)
            if url:
                await page.goto(url, wait_until="domcontentloaded")
            self._pages.append(page)
            self._current = len(self._pages) - 1
            return {"tabs": len(self._pages), "active": self._current, "url": page.url}
        if action == "switch":
            index = self._tab_index(tab_id, default=0)
            if not 0 <= index < len(self._pages):
                raise DriverError(f"no tab {tab_id}; there are {len(self._pages)}")
            self._current = index
            await self._pages[index].bring_to_front()
            return {"active": index, "url": self._pages[index].url}
        if action == "close":
            if len(self._pages) <= 1:
                raise DriverError("refusing to close the last tab")
            index = self._tab_index(tab_id, default=self._current)
            if not 0 <= index < len(self._pages):
                raise DriverError(f"no tab {tab_id}; there are {len(self._pages)}")
            page = self._pages.pop(index)
            await page.close()
            self._current = min(self._current, len(self._pages) - 1)
            return {"tabs": len(self._pages), "active": self._current}
        raise DriverError(f"unknown tabs action {action!r}")

    @staticmethod
    def _tab_index(tab_id: Optional[str], *, default: int) -> int:
        """A tab index from the caller, refused rather than guessed.

        ``int("abc")`` used to raise ValueError out of the driver, and a negative
        index went straight into ``list.pop``, which silently closes the *last*
        tab instead of the one named. Both are a wrong tab closed, so both are
        refused here.
        """
        if tab_id is None or str(tab_id).strip() == "":
            return int(default)
        try:
            index = int(str(tab_id).strip())
        except (TypeError, ValueError) as exc:
            raise DriverError(f"tab id {tab_id!r} is not a tab index") from exc
        if index < 0:
            raise DriverError(f"tab id {tab_id!r} is negative; tab ids are 0 or greater")
        return index

    async def storage_state(self) -> Dict[str, Any]:
        return await self._context.storage_state()

    async def set_storage_state(self, state: Dict[str, Any]) -> None:
        """Replace the context so the restored cookies apply to a fresh page."""
        await self._context.close()
        self._context = await self._browser.new_context(
            storage_state=state, **self._context_kwargs(self.config)
        )
        self._pages = []
        self._current = 0
        # A new context has no routes and no pages; the guard goes back on it, and
        # every page made from here on gets the dialog handler attached in page().
        await self._attach_route()

    async def close(self) -> None:
        for page in list(self._pages):
            try:
                await page.close()
            except Exception:  # noqa: BLE001 - closing must not raise
                pass
        self._pages = []
        for closer in (self._context, self._browser):
            try:
                await closer.close()
            except Exception:  # noqa: BLE001 - closing must not raise
                pass
        try:
            await self._playwright.stop()
        except Exception:  # noqa: BLE001 - closing must not raise
            pass


def chromium_available() -> Tuple[bool, str]:
    """Whether a real browser can launch here, and why not when it cannot.

    Used by the tests to skip rather than fail on a machine with no browser, and
    by the smoke script to exit 2 rather than claim a pass.
    """
    try:
        import playwright  # noqa: F401
    except ImportError:
        return False, "playwright is not installed"
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover
        return False, f"playwright.sync_api is unavailable ({exc})"
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            browser.close()
        return True, "chromium launches"
    except Exception as exc:  # noqa: BLE001 - any launch failure means "not available"
        return False, f"chromium did not launch ({type(exc).__name__})"
