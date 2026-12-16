"""Image and video generation through a free Colab GPU worker.

The heavy models live in ``colab_worker/gpu_server.py``, which runs on a free
Colab T4. This tool is the thin, dependable client: it posts a request, decodes
the base64 answer and saves the artifact under ``workspace/outputs/media/``.

If ``COLAB_WORKER_URL`` is unset or the worker is asleep, the tool says exactly
how to start one and returns cleanly. It never takes the rest of the system
down with it.
"""

from __future__ import annotations

import base64
import binascii
import re
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import httpx

from core.creative_director import CreativeDirector
from tools.base_tool import BaseTool, ToolError

ACTIONS = ("generate_image", "edit_image", "generate_video", "health")

ENDPOINTS = {
    "generate_image": "/generate-image",
    "edit_image": "/edit-image",
    "generate_video": "/generate-video",
    "health": "/health",
}

_DATA_URI = re.compile(r"^data:(?P<mime>[\w./+-]+);base64,", re.IGNORECASE)

START_HINT = (
    "Set COLAB_WORKER_URL in .env to the public URL of the worker. To get one: "
    "open colab_worker/gpu_server.py in Google Colab with a T4 GPU, run the "
    "install cell, then expose port 8000 with a tunnel (Cloudflare or ngrok). "
    "colab_worker/README_COLAB.md has the three steps."
)


def _clean_base64(payload: str) -> Tuple[str, Optional[str]]:
    """Strip an optional data-URI prefix and return (base64, mime)."""
    text = str(payload or "").strip()
    match = _DATA_URI.match(text)
    mime = None
    if match:
        mime = match.group("mime")
        text = text[match.end():]
    text = text.strip()
    if not text:
        raise ToolError("media_bridge: the worker returned an empty payload")
    return text, mime


def _decode(payload: str) -> Tuple[bytes, Optional[str]]:
    text, mime = _clean_base64(payload)
    try:
        return base64.b64decode(text, validate=True), mime
    except (binascii.Error, ValueError) as exc:
        raise ToolError(f"media_bridge: the payload is not valid base64 ({exc})") from exc


class MediaBridgeTool(BaseTool):
    """Client for the free Colab GPU worker: images, edits and short video."""

    name = "media_bridge"
    description = (
        "Generate images, edit an existing image from a text instruction, or "
        "generate a short video, using a free Google Colab GPU worker. Saves the "
        "artifact under workspace/outputs/media."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(ACTIONS)},
            "prompt": {"type": "string", "description": "What to draw, change or animate."},
            "negative_prompt": {"type": "string", "description": "What to avoid."},
            "image_path": {
                "type": "string",
                "description": "Local image to edit (absolute, or relative to the media folder).",
            },
            "width": {"type": "integer"},
            "height": {"type": "integer"},
            "steps": {"type": "integer", "description": "Diffusion steps (quality vs speed)."},
            "strength": {"type": "number", "description": "Edit strength 0-1 for edit_image."},
            "num_frames": {"type": "integer", "description": "Video frames to generate."},
            "fps": {"type": "integer"},
            "seed": {"type": "integer"},
            "filename": {"type": "string", "description": "Output file name (extension optional)."},
            "style": {
                "type": "string",
                "description": "Art direction for the prompt: cinematic, medical, editorial, product, concept_art.",
            },
            "timeout": {"type": "integer", "description": "Seconds to wait for the worker."},
        },
        "required": ["action"],
    }

    def __init__(
        self,
        settings: Any,
        client_factory: Optional[Any] = None,
        director: Optional[CreativeDirector] = None,
    ) -> None:
        super().__init__()
        self.settings = settings
        self.director = director if director is not None else CreativeDirector()
        self.media_dir = Path(settings.media_dir)
        self.media_dir.mkdir(parents=True, exist_ok=True)
        self._client_factory = client_factory

    # ------------------------------------------------------------- helpers
    @property
    def worker_url(self) -> str:
        return str(self.settings.colab_worker_url or "").strip().rstrip("/")

    def _client(self, timeout: float) -> httpx.AsyncClient:
        if self._client_factory is not None:
            return self._client_factory(timeout)
        return httpx.AsyncClient(timeout=httpx.Timeout(timeout))

    def _save(self, data: bytes, filename: Optional[str], default_stem: str, suffix: str) -> Path:
        if filename and str(filename).strip():
            name = str(filename).strip()
            if "/" in name or "\\" in name or ".." in name:
                raise ToolError("media_bridge: filename must be a plain file name")
            if not name.lower().endswith(suffix):
                name = f"{name}{suffix}"
        else:
            name = f"{default_stem}_{time.strftime('%Y%m%d-%H%M%S')}{suffix}"
        path = self.media_dir / name
        path.write_bytes(data)
        return path

    @staticmethod
    def _pick(payload: Dict[str, Any], keys: tuple) -> Optional[str]:
        for key in keys:
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value
            if isinstance(value, list) and value and isinstance(value[0], str):
                return value[0]
            if isinstance(value, dict):
                nested = value.get("base64") or value.get("data")
                if isinstance(nested, str) and nested.strip():
                    return nested
        return None

    async def _post(self, action: str, body: Dict[str, Any], timeout: float) -> Dict[str, Any]:
        url = f"{self.worker_url}{ENDPOINTS[action]}"
        async with self._client(timeout) as client:
            response = await client.post(url, json=body)
        if response.status_code >= 400:
            raise ToolError(
                f"media_bridge: worker returned HTTP {response.status_code}: "
                f"{response.text[:300]}"
            )
        try:
            return response.json()
        except ValueError as exc:
            raise ToolError("media_bridge: worker returned something that is not JSON") from exc

    # ------------------------------------------------------------ actions
    async def execute(self, **kwargs: Any) -> Dict[str, Any]:
        action = str(kwargs.get("action") or "").strip()
        if action not in ACTIONS:
            raise ToolError(
                f"media_bridge: unknown action {action!r}; choose one of {', '.join(ACTIONS)}"
            )
        if not self.worker_url:
            return {
                "ok": False,
                "action": action,
                "error": "COLAB_WORKER_URL is not set, so there is no GPU worker to call.",
                "how_to_start": START_HINT,
            }

        timeout = float(kwargs.get("timeout") or self.settings.media_timeout)
        try:
            if action == "health":
                return await self._health(timeout)
            if action == "generate_image":
                return await self._generate_image(kwargs, timeout)
            if action == "edit_image":
                return await self._edit_image(kwargs, timeout)
            return await self._generate_video(kwargs, timeout)
        except httpx.TimeoutException:
            return {
                "ok": False,
                "action": action,
                "error": f"the worker did not answer within {timeout:.0f}s; a Colab T4 can be slow on the first run while the model loads.",
                "how_to_start": START_HINT,
            }
        except httpx.HTTPError as exc:
            return {
                "ok": False,
                "action": action,
                "error": f"cannot reach the worker at {self.worker_url} ({type(exc).__name__}: {exc}).",
                "how_to_start": START_HINT,
            }

    async def _health(self, timeout: float) -> Dict[str, Any]:
        url = f"{self.worker_url}{ENDPOINTS['health']}"
        async with self._client(min(timeout, 30.0)) as client:
            response = await client.get(url)
        if response.status_code >= 400:
            return {
                "ok": False,
                "action": "health",
                "error": f"worker health check returned HTTP {response.status_code}",
            }
        try:
            payload = response.json()
        except ValueError:
            payload = {"raw": response.text[:200]}
        return {"ok": True, "action": "health", "worker": self.worker_url, "status": payload}

    def _direct(self, prompt: str, style: Optional[str]) -> tuple:
        """Run the prompt through the creative director: (raw, directed, style)."""
        resolved = self.director.resolve_style(style)
        try:
            directed = self.director.enhance_visual_prompt(prompt, style=resolved)
        except ValueError:
            directed = prompt
        return prompt, directed, resolved

    async def _generate_image(self, kwargs: Dict[str, Any], timeout: float) -> Dict[str, Any]:
        prompt = str(kwargs.get("prompt") or "").strip()
        if not prompt:
            raise ToolError("media_bridge: generate_image needs a 'prompt'")
        raw_prompt, directed, style = self._direct(prompt, kwargs.get("style"))
        body = {
            "prompt": directed,
            "negative_prompt": str(
                kwargs.get("negative_prompt") or self.director.negative_prompt_for(style)
            ),
            "width": int(kwargs.get("width") or 1024),
            "height": int(kwargs.get("height") or 1024),
            "steps": int(kwargs.get("steps") or 30),
        }
        if kwargs.get("seed") is not None:
            body["seed"] = int(kwargs["seed"])
        payload = await self._post("generate_image", body, timeout)
        raw = self._pick(payload, ("image_base64", "image", "images", "data", "result"))
        if raw is None:
            return {
                "ok": False,
                "action": "generate_image",
                "error": "the worker answered but returned no image payload",
                "worker_response_keys": sorted(payload.keys()),
            }
        data, mime = _decode(raw)
        path = self._save(data, kwargs.get("filename"), "image", ".png")
        return {
            "ok": True,
            "action": "generate_image",
            "path": str(path),
            "bytes": len(data),
            "mime": mime or "image/png",
            "prompt": raw_prompt,
            "enhanced_prompt": directed,
            "style": style,
            "seed": payload.get("seed", body.get("seed")),
            "worker": self.worker_url,
        }

    async def _edit_image(self, kwargs: Dict[str, Any], timeout: float) -> Dict[str, Any]:
        prompt = str(kwargs.get("prompt") or "").strip()
        if not prompt:
            raise ToolError("media_bridge: edit_image needs a 'prompt'")
        raw_path = str(kwargs.get("image_path") or "").strip()
        if not raw_path:
            raise ToolError("media_bridge: edit_image needs an 'image_path'")
        source = Path(raw_path)
        if not source.is_absolute():
            source = self.media_dir / source
        if not source.is_file():
            raise ToolError(f"media_bridge: image not found: {source}")

        encoded = base64.b64encode(source.read_bytes()).decode()
        raw_prompt, directed, style = self._direct(prompt, kwargs.get("style"))
        body = {
            "prompt": directed,
            "image_base64": encoded,
            "negative_prompt": str(
                kwargs.get("negative_prompt") or self.director.negative_prompt_for(style)
            ),
            "strength": float(kwargs.get("strength") or 0.6),
            "steps": int(kwargs.get("steps") or 30),
        }
        if kwargs.get("seed") is not None:
            body["seed"] = int(kwargs["seed"])
        payload = await self._post("edit_image", body, timeout)
        raw = self._pick(payload, ("image_base64", "image", "images", "data", "result"))
        if raw is None:
            return {
                "ok": False,
                "action": "edit_image",
                "error": "the worker answered but returned no image payload",
                "worker_response_keys": sorted(payload.keys()),
            }
        data, mime = _decode(raw)
        path = self._save(data, kwargs.get("filename"), "edited", ".png")
        return {
            "ok": True,
            "action": "edit_image",
            "path": str(path),
            "bytes": len(data),
            "mime": mime or "image/png",
            "source": str(source),
            "prompt": raw_prompt,
            "enhanced_prompt": directed,
            "style": style,
            "worker": self.worker_url,
        }

    async def _generate_video(self, kwargs: Dict[str, Any], timeout: float) -> Dict[str, Any]:
        prompt = str(kwargs.get("prompt") or "").strip()
        if not prompt:
            raise ToolError("media_bridge: generate_video needs a 'prompt'")
        raw_prompt, directed, style = self._direct(prompt, kwargs.get("style"))
        body = {
            "prompt": directed,
            "negative_prompt": str(
                kwargs.get("negative_prompt") or self.director.negative_prompt_for(style)
            ),
            "num_frames": int(kwargs.get("num_frames") or 16),
            "fps": int(kwargs.get("fps") or 8),
            "steps": int(kwargs.get("steps") or 25),
        }
        if kwargs.get("seed") is not None:
            body["seed"] = int(kwargs["seed"])
        payload = await self._post("generate_video", body, timeout)
        raw = self._pick(payload, ("video_base64", "video", "data", "result"))
        if raw is None:
            return {
                "ok": False,
                "action": "generate_video",
                "error": "the worker answered but returned no video payload",
                "worker_response_keys": sorted(payload.keys()),
            }
        data, mime = _decode(raw)
        path = self._save(data, kwargs.get("filename"), "clip", ".mp4")
        return {
            "ok": True,
            "action": "generate_video",
            "path": str(path),
            "bytes": len(data),
            "mime": mime or "video/mp4",
            "prompt": raw_prompt,
            "enhanced_prompt": directed,
            "style": style,
            "frames": body["num_frames"],
            "fps": body["fps"],
            "worker": self.worker_url,
        }
