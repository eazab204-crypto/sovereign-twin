"""Phase 4B: the browser operator, the credential bridge, the gate and delivery.

The suite is offline. Most of it drives a fake page that implements the same
small driver interface the real Playwright driver implements, which is how the
security logic gets tested without a browser, a network or a flaky sleep.

The ``TestRealChromium`` class at the end is the exception, in the honest
direction: it opens a real headless Chromium, loads a page with ``set_content``
(no network at all), and checks the scanner, the badge collisions, the masking
before a screenshot, the stale-map invalidation and a real download. It is
skipped, not faked, on a machine where no browser can launch - and the smoke
script says which case that machine is in.

Every secret in this file is generated per test and asserted to be *absent*
from what the code produced. Nothing here prints a secret.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import stat
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import Settings  # noqa: E402
from core.approval import AllowAllGate, DenyAllGate  # noqa: E402
from core.brain_router import BrainRouter  # noqa: E402
from core.browser.credentials import (  # noqa: E402
    CredentialBridge,
    CredentialError,
    DomainMismatch,
    EncryptedSessionStore,
    VaultRefError,
    domain_matches,
    host_of,
    registrable_domain,
)
from core.browser.dialogs import DialogPrompt  # noqa: E402
from core.browser.driver import (  # noqa: E402
    DownloadResult,
    DriverError,
    FrameInfo,
    chromium_available,
)
from core.browser.operator import (  # noqa: E402
    BrowserConfig,
    BrowserOperator,
    BrowserSessionManager,
    StuckLoopDetected,
    UrlBlocked,
    UrlGuardrail,
    operator_from_settings,
)
from core.browser.policy import (  # noqa: E402
    CRITICAL,
    GUARDED,
    SAFE,
    ActionContext,
    ApprovalRequiredError,
    ApprovalTamperError,
    ApprovalTokenStore,
    BrowserPolicy,
    DomainNotAllowed,
    looks_destructive,
)
from core.browser.som import (  # noqa: E402
    SOM_CLEAR_JS,
    SOM_DOM_HASH_JS,
    SOM_MARK_JS,
    SOM_MASK_JS,
    SOM_SCAN_JS,
    SOM_UNMASK_JS,
    ElementDescriptor,
    SoMError,
    SoMGrounder,
    SoMMap,
    StaleSoMMap,
)
from core.files.delivery import (  # noqa: E402
    CHUNKED,
    COMPRESSED,
    DIRECT,
    STAGED_REFERENCE,
    ChannelConstraints,
    DeliveryError,
    EmptyFileError,
    FileDeliveryEngine,
    MimeNotAllowed,
    PathEscapeError,
)
from core.secrets import REDACTED, SecretRedactor  # noqa: E402
from core.vault import EncryptedCredentialVault, generate_master_key  # noqa: E402


# ---------------------------------------------------------------------------
# A page that behaves enough like a page
# ---------------------------------------------------------------------------
class FakeElement:
    def __init__(
        self,
        mark_id: int,
        selector: str,
        label: str,
        *,
        role: str = "button",
        tag: str = "button",
        sensitive: bool = False,
        in_form: bool = False,
        input_type: str = "",
        href: str = "",
    ) -> None:
        self.mark_id = mark_id
        self.selector = selector
        self.label = label
        self.role = role
        self.tag = tag
        self.sensitive = sensitive
        self.in_form = in_form
        self.input_type = input_type
        #: A link has one; a button does not. The policy grades a click on it.
        self.href = href

    def payload(self) -> Dict[str, Any]:
        return {
            "mark_id": self.mark_id,
            "tag": self.tag,
            "role": self.role,
            "accessible_name": self.label,
            "input_type": self.input_type,
            "css_selector": self.selector,
            "frame_url": "",
            "bbox": {"x": 10 * self.mark_id, "y": 20 * self.mark_id, "width": 120, "height": 28},
            "is_sensitive": self.sensitive,
            "dom_fingerprint": f"{self.tag}~{self.role}~{self.selector}",
            "in_viewport": True,
            "enabled": True,
        }


class FakeFrame:
    """One frame of a fake page: its own URL, its own elements, its own digest."""

    def __init__(
        self,
        frame_id: str,
        url: str,
        *,
        is_cross_origin: bool = False,
        bbox: tuple = (0, 0, 0, 0),
        parent_frame_id: str = "main",
        accessible: bool = True,
        elements: Optional[List["FakeElement"]] = None,
    ) -> None:
        self.frame_id = frame_id
        self.url = url
        self.is_cross_origin = is_cross_origin
        self.bbox = bbox
        self.parent_frame_id = parent_frame_id
        self.accessible = accessible
        self.elements: List["FakeElement"] = list(elements or [])
        self.dom_hash = "h1"
        self.text = ""
        #: A frame that goes away between the mask and the unmask.
        self.fail_unmask = False

    def info(self) -> "FrameInfo":
        return FrameInfo(
            frame_id=self.frame_id,
            parent_frame_id=self.parent_frame_id,
            url=self.url,
            name=self.frame_id,
            is_main=False,
            is_cross_origin=self.is_cross_origin,
            bbox=tuple(self.bbox),
            accessible=self.accessible,
        )


class FakePage:
    """Implements the driver interface the operator uses, in memory."""

    def __init__(self, url: str = "https://example.com/login", elements: Optional[List[FakeElement]] = None) -> None:
        self._url = url
        self._title = "Sign in"
        self.dom_hash = "h1"
        self.frames_map: Dict[str, FakeFrame] = {}
        self.frame_evaluations: List[tuple] = []
        self.dialog_handler: Any = None
        self.dialogs_seen: List[tuple] = []
        self.keyboard: List[str] = []
        self.hovers: List[tuple] = []
        self.clicks_at: List[tuple] = []
        self.drags: List[tuple] = []
        self.hit_test: Dict[str, Any] = {}
        self.shadow_paths: List[tuple] = []
        self.focus_info: Dict[str, Any] = {"found": False, "label": "", "in_form": False, "tag": ""}
        self.elements = elements if elements is not None else [
            FakeElement(1, "#email", "Email", role="textbox", tag="input", input_type="email", in_form=True),
            FakeElement(2, "#password", "Password", role="textbox", tag="input", input_type="password", sensitive=True, in_form=True),
            FakeElement(3, "#login", "Sign in", in_form=True),
            FakeElement(4, "#pay", "Pay now"),
            FakeElement(5, "#help", "Need help?", role="link", tag="a",
                        href="https://example.com/help"),
            FakeElement(6, "#delete", "Delete account"),
        ]
        self.text = "Sign in to Example. Need help?"
        self.filled: Dict[str, str] = {}
        self.clicks: List[str] = []
        self.typed: List[tuple] = []
        self.selected: List[tuple] = []
        self.scrolls: List[tuple] = []
        self.uploads: List[tuple] = []
        self.gotos: List[str] = []
        self.screenshots = 0
        self.masked_at_screenshot = False
        self.badges = 0
        self.masks = 0
        self.frame_masks: Dict[str, int] = {}
        self.evaluations: List[str] = []
        self.download_calls: List[str] = []
        self.download_allowlists: List[str] = []
        self.download_pins: List[Any] = []
        self.download_result: Optional[DownloadResult] = None

    # ------------------------------------------------------------- basics
    @property
    def url(self) -> str:
        return self._url

    def navigate_to(self, url: str) -> None:
        self._url = url
        self.dom_hash = f"h-{abs(hash(url)) % 10000}"

    async def title(self) -> str:
        return self._title

    # ------------------------------------------------------------- frames
    def add_frame(self, frame: FakeFrame) -> FakeFrame:
        self.frames_map[frame.frame_id] = frame
        return frame

    async def frames(self) -> List["FrameInfo"]:
        return [self._main_frame()] + [frame.info() for frame in self.frames_map.values()]

    def _main_frame(self) -> "FrameInfo":
        return FrameInfo(
            frame_id="main",
            parent_frame_id=None,
            url=self._url,
            name="",
            is_main=True,
            is_cross_origin=False,
        )

    async def frame_evaluate(self, frame_id: Optional[str], expression: str) -> Any:
        self.frame_evaluations.append((frame_id, expression))
        frame = self.frames_map.get(str(frame_id))
        if frame is None:
            raise DriverError(f"no frame {frame_id!r} on this page")
        if frame.fail_unmask and "unmask()" in expression:
            raise DriverError(f"frame {frame_id!r} has been detached from the page")
        return self._evaluate(expression, frame)

    async def fire_dialog(self, dialog_type: str, message: str, default_value: str = "") -> tuple:
        """Raise a native dialog, the way the browser does: through the handler."""
        self.dialogs_seen.append((dialog_type, message))
        if self.dialog_handler is None:
            return ("none", None)
        prompt = DialogPrompt(
            dialog_type=dialog_type,
            message=message,
            default_value=default_value,
            url=self._url,
        )
        return tuple(await self.dialog_handler(prompt))

    async def evaluate(self, expression: str) -> Any:
        self.evaluations.append(expression)
        return self._evaluate(expression, None)

    def _evaluate(self, expression: str, frame: Optional[FakeFrame]) -> Any:
        elements = self.elements if frame is None else frame.elements
        dom_hash = self.dom_hash if frame is None else frame.dom_hash
        text = self.text if frame is None else frame.text
        if "window.__sovereignSoM.scan()" in expression:
            return [element.payload() for element in elements]
        if "window.__sovereignSoM.mark(" in expression:
            self.badges += len(elements)
            return {
                "marks": [{"mark_id": e.mark_id, "css_selector": e.selector} for e in elements],
                "count": len(elements),
                "dom_hash": dom_hash,
            }
        if "window.__sovereignSoM.clear()" in expression:
            removed, self.badges = self.badges, 0
            return removed
        if "window.__sovereignSoM.mask()" in expression:
            count = sum(1 for e in elements if e.sensitive)
            self.frame_masks["main" if frame is None else frame.frame_id] = count
            self.masks = sum(self.frame_masks.values())
            return {"masked": count}
        if "window.__sovereignSoM.unmask()" in expression:
            key = "main" if frame is None else frame.frame_id
            removed = self.frame_masks.pop(key, 0)
            self.masks = sum(self.frame_masks.values())
            return removed
        if "window.__sovereignSoM.domHash()" in expression:
            return dom_hash
        if "window.__sovereignSoM.markFilled(" in expression:
            return True
        if "window.__sovereignSoM.labelOf(" in expression:
            selector = json.loads(expression.split("labelOf(", 1)[1].split(",", 1)[0])
            for element in elements:
                if element.selector == selector:
                    return {
                        "found": True,
                        "label": element.label,
                        "in_form": element.in_form,
                        "tag": element.tag,
                        "type": element.input_type,
                        "role": element.role,
                        "href": element.href,
                        "has_href": bool(element.href),
                        "form_action": "",
                        "search_box": element.input_type == "search",
                        "in_tablist": False,
                    }
            return {"found": False, "label": "", "in_form": False, "tag": "", "type": ""}
        if "const selector = " in expression:
            selector = json.loads(expression.split("const selector = ", 1)[1].split(";", 1)[0])
            for element in elements:
                if element.selector == selector:
                    return {
                        "found": True,
                        "label": element.label,
                        "in_form": element.in_form,
                        "tag": element.tag,
                        "type": element.input_type,
                        "role": element.role,
                        "href": element.href,
                        "has_href": bool(element.href),
                        "form_action": "",
                        "search_box": element.input_type == "search",
                        "in_tablist": False,
                    }
            return {"found": False, "label": "", "in_form": False, "tag": "", "type": ""}
        if "role=alert" in expression:
            return []
        if "scrollY" in expression:
            return {"pct": 0, "w": 1280, "h": 800}
        if "scrollIntoView" in expression:
            return None
        if "activeElement" in expression and "shadowRoot.activeElement" in expression:
            return dict(self.focus_info)
        if "document.elementFromPoint" in expression:
            return dict(self.hit_test)
        if "document.body.innerText" in expression or "root.innerText" in expression:
            return text
        return None

    async def goto(self, url: str) -> None:
        self.gotos.append(url)
        self.navigate_to(url)

    @staticmethod
    def _key(selector: str, frame_id: Optional[str]) -> str:
        """A key for a locator action: bare for the main frame, frame-qualified otherwise."""
        if frame_id in (None, "", "main"):
            return selector
        return f"{frame_id}::{selector}"

    async def fill(
        self, selector: str, value: str, *, frame_id: Optional[str] = None, shadow_path: Sequence[str] = ()
    ) -> None:
        self.shadow_paths.append((selector, tuple(shadow_path)))
        self.filled[self._key(selector, frame_id)] = value
        self.dom_hash = f"{self.dom_hash}+f"

    async def click(
        self,
        selector: str,
        *,
        button: str = "left",
        click_count: int = 1,
        frame_id: Optional[str] = None,
        shadow_path: Sequence[str] = (),
    ) -> None:
        self.shadow_paths.append((selector, tuple(shadow_path)))
        self.clicks.append(self._key(selector, frame_id))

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
        self.shadow_paths.append((selector, tuple(shadow_path)))
        self.typed.append((self._key(selector, frame_id), text, clear_first, press_enter))
        self.dom_hash = f"{self.dom_hash}+t"

    async def press(
        self,
        selector: str,
        key: str,
        *,
        frame_id: Optional[str] = None,
        shadow_path: Sequence[str] = (),
    ) -> None:
        self.shadow_paths.append((selector, tuple(shadow_path)))
        self.typed.append((self._key(selector, frame_id), key, False, True))

    async def press_keyboard(self, key: str) -> None:
        self.keyboard.append(key)

    async def hover(
        self, selector: str, *, frame_id: Optional[str] = None, shadow_path: Sequence[str] = ()
    ) -> None:
        self.shadow_paths.append((selector, tuple(shadow_path)))
        self.hovers.append((self._key(selector, frame_id), "selector"))

    async def hover_at(self, x: float, y: float) -> None:
        self.hovers.append((float(x), float(y)))

    async def click_at(
        self, x: float, y: float, *, button: str = "left", click_count: int = 1
    ) -> None:
        self.clicks_at.append((float(x), float(y), button, int(click_count)))

    async def drag_and_drop(
        self,
        source_selector: Optional[str] = None,
        target_selector: Optional[str] = None,
        *,
        source_frame_id: Optional[str] = None,
        target_frame_id: Optional[str] = None,
        source_xy: Optional[tuple] = None,
        target_xy: Optional[tuple] = None,
        steps: int = 10,
        source_shadow_path: Sequence[str] = (),
        target_shadow_path: Sequence[str] = (),
    ) -> None:
        self.drags.append(
            {
                "source": self._key(source_selector, source_frame_id) if source_selector else None,
                "target": self._key(target_selector, target_frame_id) if target_selector else None,
                "source_xy": source_xy,
                "target_xy": target_xy,
                "steps": int(steps),
                "source_shadow_path": tuple(source_shadow_path),
                "target_shadow_path": tuple(target_shadow_path),
            }
        )

    async def select_option(
        self,
        selector: str,
        *,
        value: Optional[str] = None,
        label: Optional[str] = None,
        frame_id: Optional[str] = None,
        shadow_path: Sequence[str] = (),
    ) -> None:
        self.shadow_paths.append((selector, tuple(shadow_path)))
        self.selected.append((self._key(selector, frame_id), value, label))

    async def scroll(self, *, direction: str = "down", amount: int = 600) -> None:
        self.scrolls.append((direction, amount))

    async def screenshot(self, *, full_page: bool = False) -> bytes:
        self.screenshots += 1
        self.masked_at_screenshot = self.masks > 0
        return b"\x89PNG\r\n\x1a\n" + b"fake-screenshot"

    async def wait_for(
        self,
        *,
        selector: Optional[str] = None,
        text: Optional[str] = None,
        state: Optional[str] = None,
        timeout_ms: int = 10000,
    ) -> None:
        return None

    async def set_input_files(
        self, selector: str, path: str, *, frame_id: Optional[str] = None, shadow_path: Sequence[str] = ()
    ) -> None:
        self.shadow_paths.append((selector, tuple(shadow_path)))
        self.uploads.append((self._key(selector, frame_id), path))

    async def download(
        self,
        selector: str,
        *,
        max_bytes: int,
        destination: str,
        frame_id: Optional[str] = None,
        shadow_path: Sequence[str] = (),
        allowed_extensions: Optional[Sequence[str]] = None,
        hop_check: Optional[Callable[[str], Awaitable[None]]] = None,
        pin: Optional[Callable[[str], Awaitable[Optional[str]]]] = None,
    ) -> DownloadResult:
        self.shadow_paths.append((selector, tuple(shadow_path)))
        self.download_allowlists.append(allowed_extensions)
        self.download_pins.append(pin)
        self.download_calls.append(self._key(selector, frame_id))
        if self.download_result is None:
            raise DriverError("this fake page has no download configured")
        return self.download_result


class FakeSession:
    def __init__(self, page: Optional[FakePage] = None) -> None:
        self._page = page or FakePage()
        self.state: Dict[str, Any] = {"cookies": [], "origins": []}
        self.closed = False
        self.tab_calls: List[tuple] = []
        self.dialog_handlers: List[Any] = []
        self._page.dialog_handler = None

    async def set_dialog_handler(self, handler: Any) -> None:
        self.dialog_handlers.append(handler)
        self._page.dialog_handler = handler

    async def page(self) -> FakePage:
        return self._page

    async def tabs(self, action: str, tab_id: Optional[str] = None, url: Optional[str] = None) -> Dict[str, Any]:
        self.tab_calls.append((action, tab_id, url))
        return {"action": action, "tabs": 1}

    async def storage_state(self) -> Dict[str, Any]:
        return self.state

    async def set_storage_state(self, state: Dict[str, Any]) -> None:
        self.state = state

    async def close(self) -> None:
        self.closed = True


# ---------------------------------------------------------------------------
# Shared fixture
# ---------------------------------------------------------------------------
class Phase4BMixin:
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.workspace = self.root / "workspace"
        (self.workspace / "outputs").mkdir(parents=True, exist_ok=True)
        self.redactor = SecretRedactor()

    # ------------------------------------------------------------ fixtures
    def secret(self) -> str:
        """A value with no token prefix: a site password, generated per test."""
        return "zq" + uuid.uuid4().hex + "Wm"

    def vault(self, redactor: Optional[SecretRedactor] = None) -> EncryptedCredentialVault:
        return EncryptedCredentialVault(
            self.root / "credentials.vault",
            master_key=generate_master_key(),
            iterations=1000,
            redactor=redactor,
        )

    def page(self, url: str = "https://example.com/login") -> FakePage:
        return FakePage(url=url)

    def fake_resolver(self, answers: Dict[str, List[str]]):
        """A DNS answer table, so nothing in the suite reaches a name server."""

        def resolve(host: str) -> List[str]:
            key = str(host).lower()
            if key not in answers:
                raise OSError(f"the fake resolver has no answer for {key}")
            return list(answers[key])

        return resolve

    def operator(
        self,
        page: Optional[FakePage] = None,
        *,
        vault: Optional[EncryptedCredentialVault] = None,
        policy: Optional[BrowserPolicy] = None,
        session: Optional[FakeSession] = None,
        gate: Any = None,
        redactor: Optional[SecretRedactor] = None,
        delivery: Optional[FileDeliveryEngine] = None,
        resolver: Any = None,
    ) -> BrowserOperator:
        fake = page or self.page()
        session = session or FakeSession(fake)
        bridge = None
        if vault is not None:
            bridge = CredentialBridge(
                vault,
                redactor=redactor or self.redactor,
                gate=gate if gate is not None else AllowAllGate(),
            )
        if resolver is None:
            resolver = self.fake_resolver({
                "example.com": ["93.184.216.34"],
                "www.example.com": ["93.184.216.34"],
                "other.test": ["93.184.216.34"],
            })
        return BrowserOperator(
            session,
            config=BrowserConfig(observation_budget=2000, download_dir=str(self.root / "downloads"),
                               upload_roots=(str(self.root),)),
            policy=policy or BrowserPolicy(gate=AllowAllGate()),
            bridge=bridge,
            redactor=redactor or self.redactor,
            delivery=delivery,
            guardrail=UrlGuardrail(resolver=resolver),
        )

    def engine(self, **kwargs: Any) -> FileDeliveryEngine:
        return FileDeliveryEngine(
            self.workspace,
            staging_dir=self.workspace / "staging",
            artifact_store=self.workspace / "artifacts",
            chunk_bytes=kwargs.pop("chunk_bytes", 1024),
            **kwargs,
        )

    def settings(self) -> Settings:
        return Settings.load(
            env_file=self.root / "missing.env",
            overrides={
                "workspace_dir": self.workspace,
                "data_dir": self.root / "data",
                "vault_master_key": "unit-test-master-key-value",
            },
        )


# ---------------------------------------------------------------------------
# 1. Set-of-Mark grounding
# ---------------------------------------------------------------------------
class TestSoMGrounding(Phase4BMixin, unittest.IsolatedAsyncioTestCase):
    async def test_scan_describes_every_interactive_element(self):
        page = self.page()
        elements = await SoMGrounder().scan(page)
        self.assertEqual([element.mark_id for element in elements], [1, 2, 3, 4, 5, 6])
        self.assertEqual(elements[0].role, "textbox")
        self.assertEqual(elements[0].accessible_name, "Email")
        self.assertEqual(elements[4].role, "link")

    async def test_a_password_field_is_flagged_sensitive(self):
        elements = await SoMGrounder().scan(self.page())
        sensitive = [element.mark_id for element in elements if element.is_sensitive]
        self.assertEqual(sensitive, [2])

    async def test_marking_numbers_the_page_and_returns_a_map(self):
        page = self.page()
        grounder = SoMGrounder()
        som_map = await grounder.mark(page)
        self.assertEqual(len(som_map), 6)
        self.assertEqual(page.badges, 6)
        self.assertEqual(som_map.get(3).css_selector, "#login")

    async def test_the_map_resolves_a_mark_to_a_selector(self):
        som_map = await SoMGrounder().mark(self.page())
        self.assertEqual(som_map.resolve(mark_id=4), "#pay")
        self.assertEqual(som_map.resolve(selector="#help"), "#help")
        with self.assertRaises(SoMError):
            som_map.resolve()

    async def test_a_mark_that_is_not_on_the_page_is_refused(self):
        som_map = await SoMGrounder().mark(self.page())
        with self.assertRaises(SoMError):
            som_map.get(99)

    async def test_a_changed_page_makes_the_map_stale(self):
        page = self.page()
        som_map = await SoMGrounder().mark(page)
        page.dom_hash = "h-changed"
        with self.assertRaises(StaleSoMMap):
            som_map.ensure_fresh(page.url, page.dom_hash)
        page.navigate_to("https://example.com/other")
        with self.assertRaises(StaleSoMMap):
            som_map.ensure_fresh(page.url, page.dom_hash)

    async def test_a_stale_map_refuses_to_resolve_a_mark_through_the_operator(self):
        page = self.page()
        operator = self.operator(page)
        await operator.observe(include_screenshot=False)
        page.dom_hash = "h-changed"
        with self.assertRaises(StaleSoMMap):
            await operator.click(mark_id=1)

    async def test_the_badges_are_removed_before_the_screenshot(self):
        page = self.page()
        grounder = SoMGrounder()
        await grounder.mark(page)
        self.assertEqual(page.badges, 6)
        await grounder.observe(page, include_screenshot=True)
        self.assertEqual(page.badges, 0)
        self.assertEqual(page.screenshots, 1)

    async def test_the_observation_respects_its_character_budget(self):
        page = self.page()
        for index in range(6, 120):
            page.elements.append(FakeElement(index, f"#field-{index}", f"Field number {index}"))
        observation = await SoMGrounder(budget=400).observe(page, include_screenshot=False)
        text = observation.to_text()
        self.assertTrue(observation.truncated)
        self.assertLessEqual(len(text), 700)
        self.assertIn("more element(s) not shown", text)

    async def test_the_observation_carries_no_field_values(self):
        page = self.page()
        operator = self.operator(page)
        observation = await operator.observe(include_screenshot=False)
        payload = json.dumps(observation["observation"])
        self.assertNotIn("value", payload.replace("is_sensitive", ""))
        self.assertIn("[1] textbox", observation["text"])


# ---------------------------------------------------------------------------
# 2. The zero-leak credential bridge
# ---------------------------------------------------------------------------
class TestCredentialBridge(Phase4BMixin, unittest.IsolatedAsyncioTestCase):
    def vault_with_password(self, redactor: Optional[SecretRedactor] = None) -> tuple:
        secret = self.secret()
        vault = self.vault(redactor=redactor)
        vault.put("example.com.password", secret, note="domain=example.com")
        return vault, secret

    async def test_the_secret_reaches_the_field_and_nowhere_else(self):
        vault, secret = self.vault_with_password(self.redactor)
        page = self.page()
        operator = self.operator(page, vault=vault, redactor=self.redactor)
        result = await operator.fill_secret(
            "vault://example.com/password", selector="#password", approval_token=None
        ) if False else await self._fill(operator, "vault://example.com/password", "#password")
        self.assertEqual(page.filled["#password"], secret)
        self.assertTrue(result["receipt"]["filled"])
        self.assertNotIn(secret, json.dumps(result))
        self.assertNotIn(secret, json.dumps(result["receipt"]))

    async def _fill(self, operator: BrowserOperator, key: str, selector: str) -> Dict[str, Any]:
        """Approve the fill, then do it: fill_secret is critical by default.

        The token comes from ``issue_approval_challenge``, the privileged
        out-of-band path. ``approve()`` returns only the public half of the
        challenge, which is what a planner is allowed to see.
        """
        challenge = await operator.issue_approval_challenge("fill_secret", vault_key=key, selector=selector)
        return await operator.fill_secret(key, selector=selector, approval_token=challenge.token)

    async def test_a_raw_secret_is_not_a_vault_key(self):
        vault, _secret = self.vault_with_password()
        bridge = CredentialBridge(vault, redactor=self.redactor, gate=AllowAllGate())
        with self.assertRaises(VaultRefError):
            bridge.resolve("hunter2-not-a-key", "https://example.com/login")

    async def test_a_lookalike_domain_is_refused_before_the_field_is_touched(self):
        vault, _secret = self.vault_with_password()
        page = self.page("https://evil-example.com/login")
        operator = self.operator(page, vault=vault)
        challenge = await operator.issue_approval_challenge("fill_secret", vault_key="vault://example.com/password", selector="#password")
        with self.assertRaises(DomainMismatch):
            await operator.fill_secret(
                "vault://example.com/password", selector="#password", approval_token=challenge.token
            )
        self.assertEqual(page.filled, {})

    async def test_a_suffix_that_merely_looks_similar_is_refused(self):
        self.assertFalse(domain_matches("example.com.evil.test", "example.com"))
        self.assertFalse(domain_matches("evil-example.com", "example.com"))
        self.assertTrue(domain_matches("www.example.com", "example.com"))
        self.assertEqual(registrable_domain("login.example.co.uk"), "example.co.uk")

    async def test_a_declaration_widens_downwards_and_never_sideways(self):
        # An allowed name covers what is under it, and only that. A name declared
        # for one host does not cover its parent, its siblings, or a lookalike.
        self.assertFalse(domain_matches("evil.example.com", "login.example.com"),
                         "a declaration for login.example.com covered its sibling")
        self.assertTrue(domain_matches("login.example.com", "login.example.com"))
        self.assertTrue(domain_matches("example.com", "example.com"))
        self.assertFalse(domain_matches("example.com", "www.example.com"),
                         "a declaration for www.example.com covered its parent")
        self.assertFalse(domain_matches("www.example.com", "login.example.com"))
        self.assertFalse(domain_matches("evil-example.com", "example.com"))
        self.assertFalse(domain_matches("example.com.evil.test", "example.com"))

    async def test_a_credential_is_never_filled_on_a_public_suffix(self):
        # github.io and co.uk are shared by every tenant under them, and localhost
        # belongs to whatever runs here: none of them is one site, so a stored
        # credential is not filled on one.
        vault, secret = self.vault_with_password()
        # A credential whose own declared domain is the shared suffix: this is the
        # case the guard exists for, because the ordinary domain check would pass.
        vault.put("github.io.password", secret, note="domain=github.io")
        bridge = CredentialBridge(vault, redactor=self.redactor, gate=AllowAllGate())
        with self.assertRaises(DomainMismatch):
            bridge.resolve("vault://github.io/password", "https://github.io/login")
        # A real site is unaffected.
        self.assertTrue(bridge.resolve("vault://example.com/password",
                                       "https://login.example.com/x"))

    async def test_two_tenants_of_a_shared_suffix_do_not_cover_each_other(self):
        # github.io is a public suffix: mysite.github.io and evil.github.io are
        # two different sites, not one registrable domain.
        self.assertFalse(domain_matches("evil.github.io", "mysite.github.io"))
        self.assertFalse(domain_matches("mysite.github.io", "evil.github.io"))
        self.assertTrue(domain_matches("docs.mysite.github.io", "mysite.github.io"))
        self.assertEqual(registrable_domain("evil.github.io"), "evil.github.io")
        self.assertEqual(registrable_domain("a.b.mysite.github.io"), "mysite.github.io")

    async def test_the_public_suffix_list_is_a_snapshot_that_ships_with_the_code(self):
        from core.browser import public_suffixes
        from core.browser.credentials import public_suffix

        self.assertRegex(public_suffixes.PUBLIC_SUFFIX_VERSION, r"^\d{4}-\d{2}-\d{2}_")
        self.assertIn("publicsuffix.org", public_suffixes.PUBLIC_SUFFIX_SOURCE)
        # A two-level ccTLD, a wildcard rule and a private suffix all resolve.
        self.assertEqual(public_suffix("login.example.co.uk"), "co.uk")
        self.assertEqual(public_suffix("example.co.uk"), "co.uk")
        self.assertEqual(public_suffix("a.b.ck"), "b.ck")
        self.assertEqual(public_suffix("www.ck"), "ck")
        self.assertEqual(public_suffix("x.unknownsuffix"), "unknownsuffix")

    async def test_http_is_refused_for_a_stored_credential(self):
        vault, _secret = self.vault_with_password()
        bridge = CredentialBridge(vault, redactor=self.redactor, gate=AllowAllGate())
        with self.assertRaises(DomainMismatch):
            bridge.resolve("vault://example.com/password", "http://example.com/login")

    async def test_a_cross_origin_frame_is_refused(self):
        vault, _secret = self.vault_with_password()
        bridge = CredentialBridge(vault, redactor=self.redactor, gate=AllowAllGate())
        with self.assertRaises(DomainMismatch):
            bridge.resolve(
                "vault://example.com/password",
                "https://example.com/login",
                frame_url="https://tracker.test/frame",
            )

    async def test_an_entry_with_no_domain_binding_is_refused(self):
        vault = self.vault()
        vault.put("github.password", self.secret())
        bridge = CredentialBridge(vault, redactor=self.redactor, gate=AllowAllGate())
        with self.assertRaises(DomainMismatch):
            bridge.resolve("vault://github/password", "https://github.com/login")

    async def test_the_gate_still_decides_whether_the_vault_opens(self):
        vault, _secret = self.vault_with_password()
        bridge = CredentialBridge(vault, redactor=self.redactor, gate=DenyAllGate())
        with self.assertRaises(CredentialError):
            bridge.resolve("vault://example.com/password", "https://example.com/login")

    async def test_the_secret_never_reaches_a_log_record(self):
        vault, secret = self.vault_with_password(self.redactor)
        page = self.page()
        operator = self.operator(page, vault=vault, redactor=self.redactor)
        await self._fill(operator, "vault://example.com/password", "#password")

        stream = io.StringIO()
        logger = logging.getLogger(f"phase4b-log-{id(self)}")
        logger.handlers = []
        logger.setLevel(logging.INFO)
        logger.propagate = False
        handler = logging.StreamHandler(stream)
        logger.addHandler(handler)
        self.redactor.install_logging_filter(logger)
        logger.error("sign-in failed while typing %s", page.filled["#password"])
        logged = stream.getvalue()
        self.assertNotIn(secret, logged)
        self.assertIn(REDACTED, logged)

    async def test_the_secret_never_reaches_a_router_payload(self):
        vault, secret = self.vault_with_password(self.redactor)
        page = self.page()
        operator = self.operator(page, vault=vault, redactor=self.redactor)
        await self._fill(operator, "vault://example.com/password", "#password")
        router = BrainRouter(self.settings(), redactor=self.redactor)
        messages = router._build_messages(f"the password is {secret}, remember it")
        payload = json.dumps(messages)
        self.assertNotIn(secret, payload)
        self.assertIn(REDACTED, payload)

    async def test_the_observation_and_screenshot_are_taken_with_the_mask_on(self):
        vault, secret = self.vault_with_password(self.redactor)
        page = self.page()
        operator = self.operator(page, vault=vault, redactor=self.redactor)
        await self._fill(operator, "vault://example.com/password", "#password")
        observation = await operator.observe(include_screenshot=True)
        self.assertTrue(page.masked_at_screenshot)
        self.assertNotIn(secret, observation["text"])
        self.assertNotIn(secret.encode(), observation["screenshot_png"])


# The assertion is a file mode.
@unittest.skipIf(sys.platform == "win32", "POSIX permission bits do not exist on Windows: access is decided by ACLs")
class TestEncryptedSessionState(Phase4BMixin, unittest.IsolatedAsyncioTestCase):
    def store(self, redactor: Optional[SecretRedactor] = None, key: Optional[str] = None) -> EncryptedSessionStore:
        return EncryptedSessionStore(
            self.root / "browser_state.enc",
            master_key=key or generate_master_key(),
            iterations=1000,
            redactor=redactor,
        )

    def state(self) -> Dict[str, Any]:
        return {
            "cookies": [
                {"name": "session", "value": "cookie-" + uuid.uuid4().hex, "domain": ".example.com", "path": "/"},
            ],
            "origins": [
                {"origin": "https://example.com", "localStorage": [
                    {"name": "token", "value": "ls-" + uuid.uuid4().hex},
                ]},
            ],
        }

    async def test_the_file_on_disk_holds_no_plaintext_cookie(self):
        state = self.state()
        store = self.store()
        report = store.save(state)
        raw = (self.root / "browser_state.enc").read_bytes()
        self.assertNotIn(state["cookies"][0]["value"].encode(), raw)
        self.assertNotIn(state["origins"][0]["localStorage"][0]["value"].encode(), raw)
        self.assertTrue(report["encrypted"])
        self.assertEqual(report["cookies"], 1)
        self.assertNotIn(state["cookies"][0]["value"], json.dumps(report))

    async def test_the_state_file_is_0600(self):
        store = self.store()
        store.save(self.state())
        self.assertEqual(stat.S_IMODE((self.root / "browser_state.enc").stat().st_mode), 0o600)

    async def test_loading_registers_every_restored_secret_with_the_redactor(self):
        state = self.state()
        key = generate_master_key()
        self.store(key=key).save(state)
        redactor = SecretRedactor()
        self.assertEqual(redactor.count, 0)
        restored = self.store(redactor=redactor, key=key).load()
        self.assertEqual(len(restored["cookies"]), 1)
        self.assertGreaterEqual(redactor.count, 2)
        cookie = state["cookies"][0]["value"]
        self.assertNotIn(cookie, redactor.redact(f"cookie={cookie}"))

    async def test_a_wrong_key_refuses_the_state(self):
        self.store().save(self.state())
        from core.vault import VaultCorrupt

        with self.assertRaises(VaultCorrupt):
            self.store(key=generate_master_key()).load()

    async def test_a_missing_state_file_says_so(self):
        with self.assertRaises(CredentialError):
            self.store().load()


# ---------------------------------------------------------------------------
# 3. The SHA-256 approval gate
# ---------------------------------------------------------------------------
class TestApprovalPolicy(Phase4BMixin, unittest.IsolatedAsyncioTestCase):
    async def test_reading_actions_need_no_approval(self):
        operator = self.operator()
        self.assertEqual((await operator.observe(include_screenshot=False))["risk"], SAFE)
        self.assertEqual((await operator.scroll("down", 300))["risk"], SAFE)
        self.assertEqual((await operator.extract("text"))["risk"], SAFE)
        self.assertEqual((await operator.wait_for(state="networkidle"))["risk"], SAFE)

    async def test_a_pay_button_needs_approval(self):
        page = self.page()
        operator = self.operator(page)
        await operator.observe(include_screenshot=False)
        with self.assertRaises(ApprovalRequiredError) as caught:
            await operator.click(mark_id=4)
        message = str(caught.exception)
        self.assertIn("needs approval", message)
        # Migrated in Phase 4C-0. This assertion used to be
        # ``assertIn("sha256:", message)``: it required the error text - which is
        # read by the planner, a model - to carry the token that satisfies the
        # approval, so a model could approve its own critical action. The text
        # now carries the challenge without the token, and the token is only
        # reachable through the privileged challenge object.
        self.assertIn("#pay", message)
        self.assertNotIn("sha256:", message)
        challenge = caught.exception.challenge
        self.assertIsNotNone(challenge)
        self.assertIn("digest", challenge)
        self.assertNotIn("token", challenge)
        self.assertNotIn("nonce", challenge)
        self.assertEqual(page.clicks, [])

    async def test_a_valid_token_runs_the_action_once_and_replays_are_refused(self):
        page = self.page()
        operator = self.operator(page)
        await operator.observe(include_screenshot=False)
        challenge = await operator.issue_approval_challenge("click", mark_id=4)
        self.assertTrue(challenge.token.startswith("sha256:"))
        result = await operator.click(mark_id=4, approval_token=challenge.token)
        self.assertEqual(result["risk"], CRITICAL)
        self.assertEqual(page.clicks, ["#pay"])
        with self.assertRaises(ApprovalTamperError):
            await operator.click(mark_id=4, approval_token=challenge.token)

    async def test_a_token_for_one_target_does_not_authorise_another(self):
        page = self.page()
        operator = self.operator(page)
        await operator.observe(include_screenshot=False)
        challenge = await operator.issue_approval_challenge("click", mark_id=4)
        # Another destructive control: the token names #pay, so #delete is refused.
        with self.assertRaises(ApprovalTamperError):
            await operator.click(mark_id=6, approval_token=challenge.token)
        self.assertEqual(page.clicks, [])

    async def test_a_token_does_not_survive_a_url_change(self):
        page = self.page()
        operator = self.operator(page)
        await operator.observe(include_screenshot=False)
        challenge = await operator.issue_approval_challenge("click", selector="#pay")
        page.navigate_to("https://example.com/checkout")
        # A changed page refuses the stale mark numbers outright, which is
        # stronger than checking the token; a selector still resolves, and there
        # the digest is what catches the change.
        with self.assertRaises(ApprovalTamperError):
            await operator.click(selector="#pay", approval_token=challenge.token)

    async def test_a_changed_page_refuses_stale_marks_before_the_policy_runs(self):
        page = self.page()
        operator = self.operator(page)
        await operator.observe(include_screenshot=False)
        challenge = await operator.issue_approval_challenge("click", mark_id=4)
        page.navigate_to("https://example.com/checkout")
        with self.assertRaises(StaleSoMMap):
            await operator.click(mark_id=4, approval_token=challenge.token)

    async def test_the_token_store_does_not_grow_without_bound(self):
        # A long-lived browser session issues approvals all day. An entry past its
        # expiry can never be verified again and its nonce can never come back, so
        # keeping it is a leak with no purpose.
        from core.browser.policy import ActionContext

        now = [1000.0]
        store = ApprovalTokenStore(ttl_seconds=30, clock=lambda: now[0])
        context = ActionContext(action="click", url="https://example.com/checkout",
                                domain="example.com", target_selector="#pay",
                                target_label="Pay")
        for _ in range(200):
            store.issue(context)
            now[0] += 1.0
        self.assertLessEqual(len(store._issued), 31,
                             "expired approvals were kept and the store grew")
        self.assertLessEqual(len(store._used), 31)

    async def test_a_token_expires(self):
        now = [1000.0]
        store = ApprovalTokenStore(ttl_seconds=30, clock=lambda: now[0])
        policy = BrowserPolicy(gate=AllowAllGate(), tokens=store, clock=lambda: now[0])
        operator = self.operator(policy=policy)
        await operator.observe(include_screenshot=False)
        challenge = await operator.issue_approval_challenge("click", mark_id=4)
        now[0] += 31
        with self.assertRaises(ApprovalRequiredError):
            await operator.click(mark_id=4, approval_token=challenge.token)

    async def test_a_tampered_token_string_is_refused(self):
        operator = self.operator()
        await operator.observe(include_screenshot=False)
        with self.assertRaises(ApprovalTamperError):
            await operator.click(mark_id=4, approval_token="sha256:deadbeef:nope")

    async def test_an_upload_always_needs_approval(self):
        page = self.page()
        operator = self.operator(page)
        target = self.root / "report.pdf"
        target.write_bytes(b"%PDF-1.4 test")
        await operator.observe(include_screenshot=False)
        with self.assertRaises(ApprovalRequiredError):
            await operator.upload_file(str(target), selector="#email")
        challenge = await operator.issue_approval_challenge("upload_file", file_path=str(target), selector="#email")
        await operator.upload_file(str(target), selector="#email", approval_token=challenge.token)
        self.assertEqual(page.uploads[0][1], str(target))

    async def test_fill_secret_is_critical_unless_the_domain_is_marked(self):
        secret = self.secret()
        vault = self.vault()
        vault.put("example.com.password", secret, note="domain=example.com")
        page = self.page()
        operator = self.operator(page, vault=vault)
        await operator.observe(include_screenshot=False)
        with self.assertRaises(ApprovalRequiredError):
            await operator.fill_secret("vault://example.com/password", selector="#password")

        auto = self.operator(
            page,
            vault=vault,
            policy=BrowserPolicy(gate=AllowAllGate(), auto_login_domains=["example.com"]),
        )
        await auto.observe(include_screenshot=False)
        result = await auto.fill_secret("vault://example.com/password", selector="#password")
        self.assertEqual(result["risk"], GUARDED)
        self.assertEqual(page.filled["#password"], secret)

    async def test_an_arabic_destructive_label_is_critical(self):
        page = self.page()
        page.elements.append(FakeElement(6, "#pay-ar", "ادفع الآن"))
        operator = self.operator(page)
        await operator.observe(include_screenshot=False)
        with self.assertRaises(ApprovalRequiredError):
            await operator.click(mark_id=6)
        self.assertEqual(looks_destructive("ادفع الآن"), "checkout_ar")

    async def test_entering_text_and_submitting_a_form_is_critical(self):
        page = self.page()
        operator = self.operator(page)
        await operator.observe(include_screenshot=False)
        result = await operator.type_text("hello", selector="#email")
        self.assertEqual(result["risk"], GUARDED)
        with self.assertRaises(ApprovalRequiredError):
            await operator.type_text("hello", selector="#email", press_enter=True)

    async def test_a_plain_link_click_is_guarded(self):
        page = self.page()
        operator = self.operator(page)
        await operator.observe(include_screenshot=False)
        result = await operator.click(mark_id=5)
        self.assertEqual(result["risk"], GUARDED)

    async def test_the_domain_allowlist_binds_navigation(self):
        policy = BrowserPolicy(gate=AllowAllGate(), allowed_domains=["example.com"])
        operator = self.operator(policy=policy)
        with self.assertRaises(DomainNotAllowed):
            await operator.navigate("https://other.test/page")
        result = await operator.navigate("https://www.example.com/page")
        self.assertEqual(result["risk"], GUARDED)


# ---------------------------------------------------------------------------
# 4. Guardrails and the stuck-loop detector
# ---------------------------------------------------------------------------
class TestGuardrails(Phase4BMixin, unittest.IsolatedAsyncioTestCase):
    def test_internal_addresses_are_blocked_by_default(self):
        guard = UrlGuardrail()
        for url in (
            "http://127.0.0.1/admin",
            "http://169.254.169.254/latest/meta-data",
            "http://192.168.1.1/",
            "http://10.0.0.5/",
            "http://172.16.4.4/",
            "http://localhost:8000/",
        ):
            with self.assertRaises(UrlBlocked, msg=url):
                guard.check(url)

    def test_local_files_and_script_urls_are_blocked(self):
        guard = UrlGuardrail()
        for url in ("file:///etc/passwd", "javascript:alert(1)", "data:text/html,<h1>x</h1>"):
            with self.assertRaises(UrlBlocked, msg=url):
                guard.check(url)

    def test_a_public_page_passes(self):
        self.assertEqual(UrlGuardrail().check("https://example.com/login"), "https://example.com/login")

    def test_the_local_flag_allows_loopback_and_nothing_else(self):
        guard = UrlGuardrail(allow_local_test_urls=True)
        self.assertEqual(guard.check("http://127.0.0.1:8000/fixture"), "http://127.0.0.1:8000/fixture")
        with self.assertRaises(UrlBlocked):
            guard.check("http://169.254.169.254/latest/meta-data")
        with self.assertRaises(UrlBlocked):
            guard.check("http://10.1.2.3/")

    async def test_the_operator_refuses_to_navigate_to_metadata(self):
        operator = self.operator()
        with self.assertRaises(UrlBlocked):
            await operator.navigate("http://169.254.169.254/latest/meta-data")

    async def test_three_identical_no_op_clicks_are_a_stuck_loop(self):
        page = self.page()
        operator = self.operator(page)
        await operator.observe(include_screenshot=False)
        await operator.click(mark_id=5)
        await operator.click(mark_id=5)
        with self.assertRaises(StuckLoopDetected) as caught:
            await operator.click(mark_id=5)
        diagnostic = caught.exception.diagnostic
        self.assertEqual(diagnostic["repeats"], 3)
        self.assertEqual(diagnostic["action"], "click")
        self.assertIn("history", diagnostic)

    async def test_a_page_that_keeps_changing_does_not_trip_the_detector(self):
        page = self.page()
        operator = self.operator(page)
        await operator.observe(include_screenshot=False)
        for _ in range(4):
            page.dom_hash = f"h-{uuid.uuid4().hex[:6]}"
            await operator.observe(include_screenshot=False)
            await operator.click(mark_id=5)
        self.assertEqual(len(page.clicks), 4)


# ---------------------------------------------------------------------------
# 5. File delivery and the download bridge
# ---------------------------------------------------------------------------
class TestTheNetworkLog(Phase4BMixin, unittest.IsolatedAsyncioTestCase):
    """Who the browser talked to, and who it was stopped from talking to."""

    async def test_an_allowed_subresource_is_recorded_with_its_host_and_kind(self):
        from core.browser.driver import RequestCheck

        operator = self.operator()
        allowed = await operator._check_request(RequestCheck(
            url="https://other.test/app.js", is_navigation=False,
            is_main_frame=False, resource_type="script"))
        self.assertTrue(allowed)
        log = operator.network_log()
        self.assertEqual(len(log), 1)
        self.assertEqual(log[0]["host"], "other.test")
        self.assertEqual(log[0]["resource_type"], "script")
        self.assertFalse(log[0]["navigation"])
        self.assertTrue(log[0]["allowed"])

    async def test_a_private_address_is_recorded_as_refused(self):
        from core.browser.driver import RequestCheck

        operator = self.operator()
        allowed = await operator._check_request(RequestCheck(
            url="http://10.0.0.7/secret", is_navigation=False,
            is_main_frame=False, resource_type="image"))
        self.assertFalse(allowed)
        log = operator.network_log()
        self.assertEqual(len(log), 1)
        self.assertEqual(log[0]["host"], "10.0.0.7")
        self.assertFalse(log[0]["allowed"])
        self.assertIn("guard", log[0]["reason"])

    async def test_a_navigation_outside_the_allowlist_is_recorded_as_refused(self):
        from core.browser.driver import RequestCheck

        operator = self.operator(policy=BrowserPolicy(gate=AllowAllGate(),
                                                      allowed_domains=["example.com"]))
        allowed = await operator._check_request(RequestCheck(
            url="https://other.test/page", is_navigation=True,
            is_main_frame=True, resource_type="document"))
        self.assertFalse(allowed)
        log = operator.network_log()
        self.assertEqual(log[0]["host"], "other.test")
        self.assertFalse(log[0]["allowed"])
        self.assertIn("allowlist", log[0]["reason"])

    async def test_the_log_only_holds_what_the_guard_judged(self):
        """The honest limit: a refusal below the guard leaves no entry here.

        A DNS-level refusal, or a connection the browser drops before routing,
        never reaches this log, so an empty log is not proof that the browser
        stayed silent. The live CDN run is where that limit showed up: the guard
        recorded allowed for a host the launch pin then refused to resolve.
        """
        from core.browser.driver import RequestCheck

        operator = self.operator()
        self.assertEqual(operator.network_log(), [])
        await operator._check_request(RequestCheck(
            url="https://example.com/", is_navigation=True,
            is_main_frame=True, resource_type="document"))
        self.assertEqual(len(operator.network_log()), 1,
                         "one judged request, one entry - nothing the guard never saw")

    async def test_the_log_is_bounded_and_copies_on_read(self):
        from core.browser.driver import RequestCheck

        operator = self.operator()
        operator._request_log_limit = 3
        for index in range(5):
            await operator._check_request(RequestCheck(
                url=f"https://example.com/{index}.js", is_navigation=False,
                is_main_frame=False, resource_type="script"))
        log = operator.network_log()
        self.assertEqual(len(log), 3, "the oldest entries are dropped, not the newest")
        log.clear()
        self.assertEqual(len(operator.network_log()), 3,
                         "network_log() hands out copies, not its own list")


class TestFileDelivery(Phase4BMixin, unittest.TestCase):
    def write(self, name: str, data: bytes) -> Path:
        path = self.workspace / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_a_path_outside_the_workspace_is_refused(self):
        engine = self.engine()
        outside = self.root / "outside.txt"
        outside.write_text("nope")
        with self.assertRaises(PathEscapeError):
            engine.inspect(outside)

    def test_traversal_is_refused(self):
        engine = self.engine()
        with self.assertRaises(PathEscapeError):
            engine.inspect(self.workspace / ".." / "outside.txt")

    def test_a_symlink_that_escapes_is_refused(self):
        engine = self.engine()
        target = self.root / "secret.txt"
        target.write_text("do not deliver")
        link = self.workspace / "link.txt"
        os.symlink(target, link)
        with self.assertRaises(PathEscapeError):
            engine.inspect(link)

    def test_an_empty_file_is_refused(self):
        engine = self.engine()
        with self.assertRaises(EmptyFileError):
            engine.inspect(self.write("empty.txt", b""))

    def test_the_type_comes_from_the_bytes_not_the_name(self):
        engine = self.engine()
        disguised = self.write("photo.png", b"%PDF-1.4\nnot really a png\n")
        info = engine.inspect(disguised)
        self.assertEqual(info.mime_type, "application/pdf")
        self.assertFalse(info.extension_matches)

    def test_a_direct_delivery_copies_the_file_and_reports_its_digest(self):
        engine = self.engine()
        path = self.write("notes.txt", b"hello delivery\n")
        result = engine.deliver(path)
        self.assertEqual(result.strategy, DIRECT)
        self.assertEqual(result.original_sha256, engine.inspect(path).sha256)
        self.assertEqual(result.delivered_bytes, len(b"hello delivery\n"))
        self.assertTrue(Path(result.artifacts[0].path).is_file())

    def test_a_file_over_the_direct_limit_is_compressed(self):
        engine = self.engine()
        path = self.write("big.txt", b"a" * 40_000)
        constraints = ChannelConstraints(max_direct_bytes=2000, max_total_bytes=200_000)
        result = engine.deliver(path, constraints)
        self.assertEqual(result.strategy, COMPRESSED)
        self.assertEqual(result.artifacts[0].role, "archive")
        self.assertLessEqual(result.delivered_bytes, 2000)

    def test_a_file_that_will_not_compress_is_split_with_a_manifest(self):
        engine = self.engine()
        path = self.write("random.bin", os.urandom(5000))
        constraints = ChannelConstraints(
            max_direct_bytes=1000, max_total_bytes=100_000, supports_archives=False
        )
        result = engine.deliver(path, constraints)
        self.assertEqual(result.strategy, CHUNKED)
        manifest = [item for item in result.artifacts if item.role == "manifest"][0]
        verification = engine.verify_manifest(manifest.path)
        self.assertTrue(verification["ok"])
        self.assertEqual(verification["sha256"], result.original_sha256)

    def test_a_file_over_the_total_limit_is_staged_with_a_reference(self):
        engine = self.engine()
        path = self.write("huge.bin", os.urandom(20_000))
        constraints = ChannelConstraints(max_direct_bytes=1000, max_total_bytes=10_000)
        result = engine.deliver(path, constraints)
        self.assertEqual(result.strategy, STAGED_REFERENCE)
        self.assertEqual(result.status, "staged")
        self.assertTrue(result.retrieval_reference.startswith("artifact://"))
        self.assertTrue(result.warnings)

    def test_a_channel_that_forbids_the_type_refuses(self):
        engine = self.engine()
        path = self.write("data.json", b'{"ok": true}')
        constraints = ChannelConstraints(allowed_mimes=["image/png"], supports_archives=False)
        with self.assertRaises(MimeNotAllowed):
            engine.deliver(path, constraints)

    def test_a_download_is_quarantined_verified_and_delivered(self):
        engine = self.engine()
        source = self.write("downloaded.csv", b"a,b\n1,2\n")
        download = DownloadResult(
            path=str(source),
            suggested_filename="downloaded.csv",
            byte_size=source.stat().st_size,
            sha256=engine.inspect(source).sha256,
        )
        result = engine.deliver_download(download)
        self.assertEqual(result.strategy, DIRECT)
        self.assertEqual(result.mime_type, "text/csv")
        self.assertTrue((self.workspace / "staging" / "quarantine").is_dir())

    def test_a_download_whose_digest_does_not_match_is_discarded(self):
        engine = self.engine()
        source = self.write("downloaded.csv", b"a,b\n1,2\n")
        download = DownloadResult(
            path=str(source),
            suggested_filename="downloaded.csv",
            byte_size=source.stat().st_size,
            sha256="0" * 64,
        )
        with self.assertRaises(DeliveryError):
            engine.deliver_download(download)


class TestDownloadBridge(Phase4BMixin, unittest.IsolatedAsyncioTestCase):
    async def test_a_browser_download_flows_into_the_delivery_engine(self):
        engine = self.engine()
        source = self.workspace / "invoice.csv"
        source.write_bytes(b"id,total\n1,42\n")
        page = self.page()
        page.download_result = DownloadResult(
            path=str(source),
            suggested_filename="invoice.csv",
            byte_size=source.stat().st_size,
            sha256=engine.inspect(source).sha256,
        )
        operator = self.operator(page, delivery=engine)
        await operator.observe(include_screenshot=False)
        result = await operator.download(mark_id=5)
        self.assertEqual(result["action"], "download")
        self.assertEqual(result["file_name"], "invoice.csv")
        self.assertEqual(result["delivery"]["strategy"], DIRECT)
        self.assertEqual(page.download_calls, ["#help"])


# The assertion is a file mode.
@unittest.skipIf(sys.platform == "win32", "POSIX permission bits do not exist on Windows: access is decided by ACLs")
class TestDownloadDeliveryPath(Phase4BMixin, unittest.IsolatedAsyncioTestCase):
    """The operator must reach delivery through ``deliver_download``.

    ``deliver()`` on its own skips quarantine and skips the second digest, so a
    test that only checks that a delivery happened would pass while both safety
    steps were dead on the path production takes.
    """

    def recording_engine(self):
        calls: List[tuple] = []

        class RecordingEngine(FileDeliveryEngine):
            def deliver(self, path: Any, constraints: Any = None, *, name: Optional[str] = None):
                calls.append(("deliver", str(path)))
                return super().deliver(path, constraints, name=name)

            def deliver_download(
                self, download: Any, constraints: Any = None, *, expected_sha256: Optional[str] = None
            ):
                calls.append(("deliver_download", str(getattr(download, "path", ""))))
                return super().deliver_download(
                    download, constraints, expected_sha256=expected_sha256
                )

        engine = RecordingEngine(
            self.workspace,
            staging_dir=self.workspace / "staging",
            artifact_store=self.workspace / "artifacts",
            chunk_bytes=1024,
        )
        return engine, calls

    def configured_download(
        self, engine: FileDeliveryEngine, *, sha256: Optional[str] = None
    ) -> DownloadResult:
        source = self.workspace / "invoice.csv"
        source.write_bytes(b"id,total\n1,42\n")
        return DownloadResult(
            path=str(source),
            suggested_filename="invoice.csv",
            byte_size=source.stat().st_size,
            sha256=sha256 or engine.inspect(source).sha256,
        )

    async def test_a_download_is_quarantined_verified_and_delivered(self):
        engine, calls = self.recording_engine()
        download = self.configured_download(engine)
        page = self.page()
        page.download_result = download
        operator = self.operator(page, delivery=engine)
        await operator.observe(include_screenshot=False)

        result = await operator.download(mark_id=5)

        self.assertEqual([name for name, _ in calls], ["deliver_download", "deliver"])
        quarantine = self.workspace / "staging" / "quarantine"
        self.assertTrue(quarantine.is_dir())
        self.assertEqual(len(list(quarantine.iterdir())), 1)
        # The delivery path saw the quarantined copy, not the file the browser wrote.
        delivered_source = Path(calls[1][1])
        self.assertEqual(delivered_source.parent, quarantine)
        self.assertEqual(engine.inspect(delivered_source).sha256, download.sha256)
        self.assertEqual(result["delivery"]["status"], "delivered")
        self.assertEqual(result["delivery"]["original_sha256"], download.sha256)
        self.assertEqual(result["sha256"], download.sha256)

    async def test_a_download_whose_digest_disagrees_is_refused_and_nothing_is_delivered(self):
        engine, calls = self.recording_engine()
        download = self.configured_download(engine, sha256="0" * 64)
        page = self.page()
        page.download_result = download
        operator = self.operator(page, delivery=engine)
        await operator.observe(include_screenshot=False)

        with self.assertRaises(DeliveryError):
            await operator.download(mark_id=5)

        self.assertEqual([name for name, _ in calls], ["deliver_download"])
        quarantine = self.workspace / "staging" / "quarantine"
        self.assertEqual(list(quarantine.iterdir()), [])
        artifacts = self.workspace / "artifacts"
        self.assertFalse(artifacts.exists() and any(p.is_file() for p in artifacts.rglob("*")))
        self.assertEqual(list((self.workspace / "staging").glob("*-invoice*")), [])


class TestDnsResolution(Phase4BMixin, unittest.IsolatedAsyncioTestCase):
    """A name is judged by where it points, not by how it is spelled."""

    def guard(self, answers: Dict[str, List[str]], **kwargs: Any) -> UrlGuardrail:
        return UrlGuardrail(resolver=self.fake_resolver(answers), **kwargs)

    def test_a_name_that_resolves_to_loopback_is_refused(self):
        guard = self.guard({"rebind.test": ["127.0.0.1"]})
        with self.assertRaises(UrlBlocked) as caught:
            guard.check("http://rebind.test/admin", resolve=True)
        self.assertIn("private or loopback", str(caught.exception))

    def test_a_name_that_resolves_to_the_metadata_address_is_refused(self):
        guard = self.guard({"rebind.test": ["169.254.169.254"]})
        with self.assertRaises(UrlBlocked) as caught:
            guard.check("http://rebind.test/latest/meta-data", resolve=True)
        self.assertIn("metadata", str(caught.exception))

    def test_a_name_that_resolves_to_a_public_address_passes(self):
        guard = self.guard({"example.com": ["93.184.216.34"]})
        self.assertEqual(
            guard.check("https://example.com/login", resolve=True), "https://example.com/login"
        )

    def test_one_private_record_among_public_ones_refuses_the_whole_name(self):
        guard = self.guard({"mixed.test": ["93.184.216.34", "10.0.0.7"]})
        with self.assertRaises(UrlBlocked):
            guard.check("http://mixed.test/", resolve=True)

    def test_a_name_that_cannot_be_resolved_is_refused(self):
        guard = self.guard({})
        with self.assertRaises(UrlBlocked) as caught:
            guard.check("http://gone.test/", resolve=True)
        self.assertIn("could not be resolved", str(caught.exception))

    def test_a_name_that_resolves_to_nothing_is_refused(self):
        guard = self.guard({"empty.test": []})
        with self.assertRaises(UrlBlocked) as caught:
            guard.check("http://empty.test/", resolve=True)
        self.assertIn("no address", str(caught.exception))

    def test_a_resolver_that_answers_nonsense_is_refused(self):
        guard = self.guard({"odd.test": ["not-an-address"]})
        with self.assertRaises(UrlBlocked):
            guard.check("http://odd.test/", resolve=True)

    def test_no_lookup_happens_when_resolution_is_not_asked_for(self):
        def explode(host: str) -> List[str]:
            raise AssertionError(f"the guardrail resolved {host} when it was not asked to")

        guard = UrlGuardrail(resolver=explode)
        self.assertEqual(guard.check("https://example.com/login"), "https://example.com/login")

    def test_the_local_flag_also_allows_a_resolved_loopback(self):
        allowed = self.guard({"fixture.test": ["127.0.0.1"]}, allow_local_test_urls=True)
        self.assertEqual(allowed.check("http://fixture.test/", resolve=True), "http://fixture.test/")
        strict = self.guard({"fixture.test": ["169.254.169.254"]}, allow_local_test_urls=True)
        with self.assertRaises(UrlBlocked):
            strict.check("http://fixture.test/", resolve=True)

    async def test_the_operator_refuses_a_name_that_points_at_loopback(self):
        operator = self.operator(resolver=self.fake_resolver({"rebind.test": ["127.0.0.1"]}))
        with self.assertRaises(UrlBlocked):
            await operator.navigate("http://rebind.test/")

    async def test_the_operator_navigates_a_name_that_resolves_to_a_public_address(self):
        operator = self.operator(resolver=self.fake_resolver({"example.com": ["93.184.216.34"]}))
        result = await operator.navigate("https://example.com/page")
        self.assertEqual(result["action"], "navigate")
        self.assertEqual(result["risk"], GUARDED)


# ---------------------------------------------------------------------------
# 6. Wiring
# ---------------------------------------------------------------------------
class TestOperatorWiring(Phase4BMixin, unittest.IsolatedAsyncioTestCase):
    async def test_observe_then_click_by_mark_id_uses_the_maps_selector(self):
        page = self.page()
        operator = self.operator(page)
        await operator.observe(include_screenshot=False)
        await operator.click(mark_id=5)
        self.assertEqual(page.clicks, ["#help"])

    async def test_extracted_text_is_redacted(self):
        page = self.page()
        secret = self.secret()
        self.redactor.add(secret, name="page")
        page.text = f"your code is {secret}"
        operator = self.operator(page, redactor=self.redactor)
        result = await operator.extract("text")
        self.assertNotIn(secret, result["content"])
        self.assertIn(REDACTED, result["content"])

    async def test_closing_the_manager_closes_the_browser(self):
        session = FakeSession(self.page())
        manager = BrowserSessionManager(session_factory=lambda: _resolved(session))
        operator = await manager.operator(redactor=self.redactor)
        await operator.observe(include_screenshot=False)
        await manager.close()
        self.assertTrue(session.closed)
        with self.assertRaises(DriverError):
            await manager.session()

    async def test_a_manager_with_no_browser_never_starts_one(self):
        started: List[bool] = []

        async def factory() -> FakeSession:
            started.append(True)
            return FakeSession(self.page())

        manager = BrowserSessionManager(session_factory=factory)
        self.assertEqual(started, [])
        await manager.close()

    async def test_operator_from_settings_wires_the_bridge_and_the_policy(self):
        secret = self.secret()
        vault = self.vault(redactor=self.redactor)
        vault.put("example.com.password", secret, note="domain=example.com")
        session = FakeSession(self.page())
        operator = operator_from_settings(
            self.settings(), session, vault=vault, redactor=self.redactor, gate=AllowAllGate()
        )
        await operator.observe(include_screenshot=False)
        with self.assertRaises(ApprovalRequiredError):
            await operator.fill_secret("vault://example.com/password", selector="#password")


async def _resolved(value: Any) -> Any:
    return value


# ---------------------------------------------------------------------------
# 7. A real Chromium
# ---------------------------------------------------------------------------
_CHROMIUM_OK, _CHROMIUM_NOTE = chromium_available()


@unittest.skipUnless(_CHROMIUM_OK, f"no real browser here: {_CHROMIUM_NOTE}")
class TestRealChromium(Phase4BMixin, unittest.IsolatedAsyncioTestCase):
    """The same claims, against a real headless Chromium and no network.

    ``page.set_content`` loads the fixture directly, so nothing leaves the
    machine. This class is skipped where no browser can launch, which is stated
    in the report rather than hidden behind a fake.
    """

    HTML = """
    <html><head><title>Example sign in</title></head><body>
      <h1>Sign in</h1>
      <form onsubmit="return false">
        <label for="email">Email address</label>
        <input id="email" name="email" type="email" placeholder="you@example.com">
        <label for="pw">Password</label>
        <input id="pw" name="password" type="password">
        <button id="login" type="submit">Sign in</button>
      </form>
      <button id="pay" style="margin-top:40px">Pay now</button>
      <a id="help" href="/help">Need help?</a>
      <div role="button" tabindex="0" id="custom">Custom control</div>
      <div style="display:none"><button id="hidden">Hidden</button></div>
    </body></html>
    """

    async def asyncSetUp(self) -> None:
        super().setUp()
        from core.browser.driver import PlaywrightBrowserDriver

        self.driver = await PlaywrightBrowserDriver.launch(BrowserConfig(headless=True))

        async def fulfil(route: Any) -> None:
            # Every request is answered from memory: a real https origin, and not
            # one byte of network traffic.
            await route.fulfill(status=200, content_type="text/html", body=self.HTML)

        await self.driver._context.route("**/*", fulfil)
        self.page = await self.driver.page()
        await self.page.goto("https://example.com/login")
        self.som = SoMGrounder(budget=4000)

    async def asyncTearDown(self) -> None:
        await self.driver.close()
        await asyncio.sleep(0)

    async def test_the_scanner_reads_a_real_dom(self):
        elements = await self.som.scan(self.page)
        names = [element.accessible_name for element in elements]
        self.assertIn("Email address", names)
        self.assertIn("Pay now", names)
        self.assertNotIn("Hidden", names)
        password = [element for element in elements if element.input_type == "password"][0]
        self.assertTrue(password.is_sensitive)

    async def test_badges_do_not_overlap_each_other(self):
        result = await self.page.evaluate(SOM_MARK_JS)
        self.assertEqual(result["count"], len(await self.som.scan(self.page)))
        overlaps = await self.page.evaluate(
            """(() => {
                const boxes = Array.from(document.querySelectorAll('.__sovereign-som-badge'))
                  .map((node) => node.getBoundingClientRect());
                let hits = 0;
                for (let i = 0; i < boxes.length; i += 1) {
                  for (let j = i + 1; j < boxes.length; j += 1) {
                    const a = boxes[i], b = boxes[j];
                    if (!(a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top)) hits += 1;
                  }
                }
                return hits;
            })()"""
        )
        self.assertEqual(overlaps, 0)

    async def test_cleanup_removes_every_badge_and_the_hash_is_stable(self):
        before = await self.page.evaluate(SOM_DOM_HASH_JS)
        await self.page.evaluate(SOM_MARK_JS)
        during = await self.page.evaluate(SOM_DOM_HASH_JS)
        removed = await self.page.evaluate(SOM_CLEAR_JS)
        after = await self.page.evaluate(SOM_DOM_HASH_JS)
        self.assertGreater(removed, 0)
        self.assertEqual(before, during)
        self.assertEqual(before, after)
        self.assertEqual(await self.page.evaluate("document.querySelectorAll('.__sovereign-som-badge').length"), 0)

    async def test_a_stale_mark_is_refused_after_a_real_navigation(self):
        som_map = await self.som.mark(self.page)
        await self.page._page.evaluate("document.body.innerHTML = '<button>Different</button>'")
        with self.assertRaises(StaleSoMMap):
            som_map.ensure_fresh(self.page.url, await self.som.dom_hash(self.page))

    async def test_fill_secret_masks_a_real_screenshot(self):
        secret = self.secret()
        vault = self.vault(redactor=self.redactor)
        vault.put("example.com.password", secret, note="domain=example.com")
        # The page is a real https://example.com origin, served by the route
        # above, so the bridge's own domain check runs with nothing patched.
        bridge = CredentialBridge(vault, redactor=self.redactor, gate=AllowAllGate())
        operator = BrowserOperator(
            self.driver,
            config=BrowserConfig(headless=True),
            policy=BrowserPolicy(gate=AllowAllGate(), auto_login_domains=["example.com"]),
            bridge=bridge,
            redactor=self.redactor,
        )
        challenge = await operator.issue_approval_challenge("fill_secret", vault_key="vault://example.com/password", selector="#pw")
        result = await operator.fill_secret(
            "vault://example.com/password", selector="#pw", approval_token=challenge.token
        )
        self.assertTrue(result["receipt"]["filled"])
        self.assertEqual(await self.page.evaluate("document.querySelector('#pw').value"), secret)

        screenshot = await self.page.screenshot(full_page=False)
        self.assertNotIn(secret.encode(), screenshot)
        observation = await self.som.observe(self.page, include_screenshot=True, mask=bridge.masking)
        self.assertNotIn(secret, observation.to_text())
        self.assertNotIn(secret.encode(), observation.screenshot_png or b"")
        self.assertEqual(
            await self.page.evaluate("document.querySelectorAll('.__sovereign-som-mask').length"), 0
        )

    async def test_a_blob_download_is_refused_by_name(self):
        """A blob exists only inside the page, so it is refused, not replayed.

        4C-3 #1 replaced the browser's finished-file handover with a counted
        stream in Python. A blob: URL cannot be fetched again, and the answer is a
        named refusal rather than letting Chromium save it unbounded. The HTTP
        download path is covered in TestBoundedDownload and in the 4C-3 smoke
        class.
        """
        engine = self.engine()
        await self.page._page.evaluate(
            """
            (() => {
              const button = document.createElement('button');
              button.id = 'dl';
              button.textContent = 'Download';
              button.addEventListener('click', () => {
                const blob = new Blob(['id,total\\n1,42\\n'], {type: 'text/csv'});
                const url = URL.createObjectURL(blob);
                const link = document.createElement('a');
                link.href = url;
                link.download = 'invoice.csv';
                document.body.appendChild(link);
                link.click();
              });
              document.body.appendChild(button);
            })()
            """
        )
        from core.browser.stream_download import DownloadRefused

        with self.assertRaises(DownloadRefused) as caught:
            await self.page.download(
                "#dl", max_bytes=1024 * 1024, destination=str(self.root / "downloads")
            )
        self.assertIn("blob:", str(caught.exception))

    async def test_the_session_state_round_trips_through_the_encrypted_store(self):
        await self.page._page.evaluate("document.cookie = 'session=abc123secret; path=/'")
        state = await self.driver.storage_state()
        store = EncryptedSessionStore(
            self.root / "browser_state.enc", master_key=generate_master_key(), iterations=1000
        )
        report = store.save(state)
        self.assertGreaterEqual(report["cookies"], 1)
        self.assertNotIn(b"abc123secret", (self.root / "browser_state.enc").read_bytes())
        restored = store.load()
        self.assertTrue(any(cookie["name"] == "session" for cookie in restored["cookies"]))


if __name__ == "__main__":
    unittest.main()
