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

import hashlib
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol, Tuple, runtime_checkable


class DriverError(RuntimeError):
    """The driver could not do what it was asked."""


class PlaywrightNotInstalled(DriverError):
    """Playwright or its browser is missing on this machine."""


class DownloadTooLarge(DriverError):
    """A download exceeded the byte limit, so it was not kept."""


@dataclass(frozen=True)
class DownloadResult:
    """A download that was saved into the staging directory."""

    path: str
    suggested_filename: str
    byte_size: int
    sha256: str


@runtime_checkable
class PageDriver(Protocol):
    """One page. Implemented by Playwright, and by the fake in the test suite."""

    url: str

    async def title(self) -> str: ...

    async def evaluate(self, expression: str) -> Any: ...

    async def goto(self, url: str) -> None: ...

    async def fill(self, selector: str, value: str) -> None: ...

    async def click(self, selector: str, *, button: str = "left", click_count: int = 1) -> None: ...

    async def type_text(
        self, selector: str, text: str, *, clear_first: bool = True, press_enter: bool = False
    ) -> None: ...

    async def press(self, selector: str, key: str) -> None: ...

    async def select_option(
        self, selector: str, *, value: Optional[str] = None, label: Optional[str] = None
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

    async def set_input_files(self, selector: str, path: str) -> None: ...

    async def download(self, selector: str, *, max_bytes: int, destination: str) -> DownloadResult: ...


@runtime_checkable
class BrowserSession(Protocol):
    """One browser with one context. Owns the page and the tabs."""

    async def page(self) -> PageDriver: ...

    async def tabs(self, action: str, tab_id: Optional[str] = None, url: Optional[str] = None) -> Dict[str, Any]: ...

    async def storage_state(self) -> Dict[str, Any]: ...

    async def set_storage_state(self, state: Dict[str, Any]) -> None: ...

    async def close(self) -> None: ...


class PlaywrightPageDriver:
    """The real page, one method per Playwright call."""

    def __init__(self, page: Any, *, action_timeout_ms: int = 15000) -> None:
        self._page = page
        self.action_timeout_ms = int(action_timeout_ms)
        self._page.set_default_timeout(self.action_timeout_ms)

    @property
    def url(self) -> str:
        return str(getattr(self._page, "url", "") or "")

    async def title(self) -> str:
        return str(await self._page.title())

    async def evaluate(self, expression: str) -> Any:
        return await self._page.evaluate(expression)

    async def goto(self, url: str) -> None:
        await self._page.goto(url, wait_until="domcontentloaded")

    async def fill(self, selector: str, value: str) -> None:
        # The boundary the credential bridge relies on: the value reaches this
        # call and nothing above it.
        await self._page.locator(selector).first.fill(value)

    async def click(self, selector: str, *, button: str = "left", click_count: int = 1) -> None:
        await self._page.locator(selector).first.click(button=button, click_count=int(click_count))

    async def type_text(
        self, selector: str, text: str, *, clear_first: bool = True, press_enter: bool = False
    ) -> None:
        locator = self._page.locator(selector).first
        if clear_first:
            await locator.fill("")
        await locator.type(text)
        if press_enter:
            await locator.press("Enter")

    async def press(self, selector: str, key: str) -> None:
        await self._page.locator(selector).first.press(key)

    async def select_option(
        self, selector: str, *, value: Optional[str] = None, label: Optional[str] = None
    ) -> None:
        locator = self._page.locator(selector).first
        if value is not None:
            await locator.select_option(value=value)
        elif label is not None:
            await locator.select_option(label=label)
        else:
            raise DriverError("select_option needs a value or a label")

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
    ) -> None:
        if selector:
            await self._page.wait_for_selector(selector, timeout=int(timeout_ms), state="visible")
            return
        if text:
            await self._page.get_by_text(text, exact=False).first.wait_for(
                timeout=int(timeout_ms), state="visible"
            )
            return
        await self._page.wait_for_load_state(state or "networkidle", timeout=int(timeout_ms))

    async def set_input_files(self, selector: str, path: str) -> None:
        await self._page.locator(selector).first.set_input_files(path)

    async def download(self, selector: str, *, max_bytes: int, destination: str) -> DownloadResult:
        """Click something that downloads, then keep the file inside the limit.

        Playwright hands the download over as a finished file; it does not expose
        a byte counter while the transfer runs. The size is therefore checked on
        the completed download, before it is copied into the staging directory,
        and an oversized file is discarded. The limit bounds what this process
        keeps, not what the far side sends.
        """
        async with self._page.expect_download() as pending:
            await self._page.locator(selector).first.click()
        download = await pending.value
        source = Path(await download.path())
        size = source.stat().st_size
        if size > int(max_bytes):
            source.unlink(missing_ok=True)
            raise DownloadTooLarge(
                f"download is {size} bytes, over the {int(max_bytes)} byte limit; it was discarded"
            )
        target_dir = Path(destination)
        target_dir.mkdir(parents=True, exist_ok=True)
        name = Path(str(download.suggested_filename or "download.bin")).name
        target = target_dir / f"{int(time.time())}-{name}"
        shutil.copyfile(source, target)
        source.unlink(missing_ok=True)
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        return DownloadResult(
            path=str(target),
            suggested_filename=name,
            byte_size=size,
            sha256=digest,
        )


class PlaywrightBrowserDriver:
    """One Chromium, one context, one page. Nothing more."""

    def __init__(self, playwright: Any, browser: Any, context: Any, config: Any) -> None:
        self._playwright = playwright
        self._browser = browser
        self._context = context
        self.config = config
        self._pages: List[Any] = []
        self._current = 0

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

    # --------------------------------------------------------------- page
    async def page(self) -> PlaywrightPageDriver:
        if not self._pages:
            self._pages.append(await self._context.new_page())
        return PlaywrightPageDriver(self._pages[self._current], action_timeout_ms=self.config.action_timeout_ms)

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
            if url:
                await page.goto(url, wait_until="domcontentloaded")
            self._pages.append(page)
            self._current = len(self._pages) - 1
            return {"tabs": len(self._pages), "active": self._current, "url": page.url}
        if action == "switch":
            index = int(tab_id or 0)
            if not 0 <= index < len(self._pages):
                raise DriverError(f"no tab {tab_id}; there are {len(self._pages)}")
            self._current = index
            await self._pages[index].bring_to_front()
            return {"active": index, "url": self._pages[index].url}
        if action == "close":
            if len(self._pages) <= 1:
                raise DriverError("refusing to close the last tab")
            index = int(tab_id or self._current)
            page = self._pages.pop(index)
            await page.close()
            self._current = min(self._current, len(self._pages) - 1)
            return {"tabs": len(self._pages), "active": self._current}
        raise DriverError(f"unknown tabs action {action!r}")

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
