"""Visual grounding: turn "the blue Subscribe button" into something clickable.

A page whose controls are a canvas, an image map or a closed shadow root has no
element a model can name. The answer is a picture and a point on it, and the
danger is that a point is a blind click: the pixel has no label, so the risk
classifier has nothing to read.

This module is the seam between a visual model and the operator, and it keeps
that danger in one place:

* a provider is injected. Nothing here calls a paid API, imports Playwright, or
  assumes a particular model - :class:`CallableVisualProvider` wraps whatever
  the caller has, and :class:`NullVisualProvider` says clearly that nothing is
  wired instead of guessing;
* a point is resolved against the Set-of-Mark map first. If the point lands
  inside an element that was scanned, the element's label is what gets
  classified and the element's mark id is what gets clicked. A coordinate is
  only ever the last resort, for the case where there is genuinely no element;
* the screenshot handed in is the masked one :meth:`BrowserOperator.observe`
  takes, so a visual model never sees a filled password.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Protocol, Sequence, Tuple, runtime_checkable

from core.browser.som import ElementDescriptor, PageObservation, SoMMap

#: Coordinate spaces a provider is allowed to answer in.
COORD_SPACES = ("px", "normalized_1000", "fraction")


class VisualGroundingError(RuntimeError):
    """No usable point: no provider, no candidate, or a point off the page."""


@dataclass(frozen=True)
class VisualPoint:
    """One candidate from a visual provider."""

    x: float
    y: float
    confidence: float
    label: str = ""
    kind: str = "point"
    bbox: Optional[Tuple[int, int, int, int]] = None
    coord_space: str = "px"
    source: str = ""

    def center(self) -> Tuple[float, float]:
        if self.kind == "box" and self.bbox:
            x, y, width, height = self.bbox
            return float(x + width / 2.0), float(y + height / 2.0)
        return float(self.x), float(self.y)


@dataclass(frozen=True)
class ResolvedVisualTarget:
    """What a visual query resolved to, and how confident that is."""

    strategy: str
    mark_id: Optional[int]
    element: Optional[ElementDescriptor]
    x: float
    y: float
    confidence: float
    label: str
    warnings: Tuple[str, ...] = ()

    def as_dict(self) -> Dict[str, Any]:
        return {
            "strategy": self.strategy,
            "mark_id": self.mark_id,
            "x": self.x,
            "y": self.y,
            "confidence": self.confidence,
            "label": self.label,
            "warnings": list(self.warnings),
            "element": self.element.as_dict() if self.element is not None else None,
        }


@runtime_checkable
class VisualGroundingProvider(Protocol):
    """A visual model, reduced to one question."""

    async def locate(
        self,
        query: str,
        screenshot_png: bytes,
        *,
        viewport: Tuple[int, int],
        elements: Sequence[ElementDescriptor],
        hints: Optional[Dict[str, Any]] = None,
    ) -> List[VisualPoint]: ...


class NullVisualProvider:
    """The provider you get when none is wired: it refuses, clearly."""

    async def locate(
        self,
        query: str,
        screenshot_png: bytes,
        *,
        viewport: Tuple[int, int],
        elements: Sequence[ElementDescriptor],
        hints: Optional[Dict[str, Any]] = None,
    ) -> List[VisualPoint]:
        raise VisualGroundingError(
            "no visual grounding provider is wired: pass one to VisualGrounder(provider=...). "
            "A coordinate click is never guessed from a screenshot without one."
        )


class CallableVisualProvider:
    """Wrap any local or remote visual model behind the provider protocol."""

    def __init__(self, fn: Any, name: str = "callable") -> None:
        self.fn = fn
        self.name = name

    async def locate(
        self,
        query: str,
        screenshot_png: bytes,
        *,
        viewport: Tuple[int, int],
        elements: Sequence[ElementDescriptor],
        hints: Optional[Dict[str, Any]] = None,
    ) -> List[VisualPoint]:
        points = await self.fn(
            query,
            screenshot_png,
            viewport=viewport,
            elements=list(elements),
            hints=dict(hints or {}),
        )
        return list(points or [])


def normalize_point(
    x: Any,
    y: Any,
    *,
    coord_space: str = "px",
    viewport: Tuple[int, int],
) -> Tuple[float, float]:
    """A point in pixels, or a refusal.

    ``normalized_1000`` is the convention most visual models answer in: a
    thousandth of the image in each direction. ``fraction`` is 0.0 to 1.0. Both
    are converted here rather than trusted, because a model that mixes them up
    clicks a corner.
    """
    try:
        fx = float(x)
        fy = float(y)
    except (TypeError, ValueError) as exc:
        raise VisualGroundingError(f"a point must be numeric, not ({x!r}, {y!r})") from exc
    if not math.isfinite(fx) or not math.isfinite(fy):
        raise VisualGroundingError("a point must be a finite number, not NaN or infinity")
    width, height = (int(viewport[0]), int(viewport[1]))
    if width <= 0 or height <= 0:
        raise VisualGroundingError(f"the viewport {viewport} is not a size")
    space = str(coord_space or "px").lower()
    if space == "px":
        px, py = fx, fy
    elif space == "normalized_1000":
        px, py = fx * width / 1000.0, fy * height / 1000.0
    elif space == "fraction":
        px, py = fx * width, fy * height
    else:
        raise VisualGroundingError(f"unknown coordinate space {coord_space!r}; one of {COORD_SPACES}")
    if px < 0 or py < 0 or px > width or py > height:
        raise VisualGroundingError(
            f"the point ({px:.1f}, {py:.1f}) is outside the {width}x{height} viewport"
        )
    return px, py


def _parse_viewport(text: str, fallback: Tuple[int, int]) -> Tuple[int, int]:
    raw = str(text or "")
    if "x" in raw:
        left, _, right = raw.partition("x")
        try:
            width, height = int(left), int(right)
        except ValueError:
            return fallback
        if width > 0 and height > 0:
            return width, height
    return fallback


def _area(box: Tuple[int, int, int, int]) -> float:
    return float(max(0, box[2])) * float(max(0, box[3]))


def _distance_to_box(x: float, y: float, box: Tuple[int, int, int, int]) -> float:
    bx, by, bw, bh = box
    dx = max(bx - x, 0.0, x - (bx + bw))
    dy = max(by - y, 0.0, y - (by + bh))
    return math.hypot(dx, dy)


class VisualGrounder:
    """Resolve a visual query to a mark when it can, and to a point when it must."""

    def __init__(
        self,
        provider: Optional[VisualGroundingProvider] = None,
        *,
        default_min_confidence: float = 0.5,
        max_snap_px: float = 12.0,
    ) -> None:
        self.provider: VisualGroundingProvider = provider or NullVisualProvider()
        self.default_min_confidence = float(default_min_confidence)
        self.max_snap_px = float(max_snap_px)

    async def locate(
        self,
        query: str,
        observation: PageObservation,
        som_map: SoMMap,
        *,
        min_confidence: Optional[float] = None,
        fallback_viewport: Tuple[int, int] = (1280, 800),
    ) -> ResolvedVisualTarget:
        """The best point for ``query``, snapped to a mark when one is there."""
        text = str(query or "").strip()
        if not text:
            raise VisualGroundingError("a visual query needs something to look for")
        if not observation.screenshot_png:
            raise VisualGroundingError(
                "visual grounding needs a screenshot; call observe(include_screenshot=True) first"
            )
        threshold = float(
            self.default_min_confidence if min_confidence is None else min_confidence
        )
        viewport = _parse_viewport(observation.viewport, fallback_viewport)
        points = list(
            await self.provider.locate(
                text,
                observation.screenshot_png,
                viewport=viewport,
                elements=list(som_map.elements),
                hints={"url": observation.url, "title": observation.title},
            )
            or []
        )
        if not points:
            raise VisualGroundingError(f"the visual provider found nothing for {text!r}")
        qualifying = [point for point in points if float(point.confidence) >= threshold]
        if not qualifying:
            best = max(float(point.confidence) for point in points)
            raise VisualGroundingError(
                f"the best visual match for {text!r} scored {best:.2f}, below the "
                f"{threshold:.2f} minimum"
            )
        chosen = max(qualifying, key=lambda point: float(point.confidence))
        cx, cy = chosen.center()
        px, py = normalize_point(cx, cy, coord_space=chosen.coord_space, viewport=viewport)
        label = str(chosen.label or "")

        enclosing = [
            element
            for element in som_map.elements
            if element.in_viewport and _encloses(element.bbox, px, py)
        ]
        if enclosing:
            element = min(enclosing, key=lambda item: _area(item.bbox))
            return ResolvedVisualTarget(
                strategy="mark_hit",
                mark_id=element.mark_id,
                element=element,
                x=px,
                y=py,
                confidence=float(chosen.confidence),
                label=element.accessible_name or label,
                warnings=(),
            )
        nearest = [
            (element, _distance_to_box(px, py, element.bbox))
            for element in som_map.elements
            if element.in_viewport
        ]
        nearest = [(element, distance) for element, distance in nearest if distance <= self.max_snap_px]
        if nearest:
            element, distance = min(nearest, key=lambda pair: pair[1])
            return ResolvedVisualTarget(
                strategy="nearest_mark",
                mark_id=element.mark_id,
                element=element,
                x=px,
                y=py,
                confidence=float(chosen.confidence),
                label=element.accessible_name or label,
                warnings=(f"snapped {distance:.1f}px to mark [{element.mark_id}]",),
            )
        return ResolvedVisualTarget(
            strategy="coordinate_fallback",
            mark_id=None,
            element=None,
            x=px,
            y=py,
            confidence=float(chosen.confidence),
            label=label,
            warnings=("no element encloses this point, so the click is a coordinate click",),
        )


def _encloses(box: Tuple[int, int, int, int], x: float, y: float) -> bool:
    bx, by, bw, bh = box
    if bw <= 0 or bh <= 0:
        return False
    return bx <= x <= bx + bw and by <= y <= by + bh
