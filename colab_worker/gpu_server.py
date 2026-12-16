"""Free GPU worker for sovereign-twin: images, image edits and short video.

This file is designed to run on a free Google Colab T4 and nowhere else. It is
not imported by the agent core; the agent only talks to it over HTTP through
``tools/media_bridge.py``.

    pip install fastapi uvicorn diffusers transformers accelerate safetensors \
                imageio imageio-ffmpeg pillow
    python gpu_server.py            # listens on 0.0.0.0:8000

Endpoints
    GET  /health
    POST /generate-image   {prompt, negative_prompt, width, height, steps, guidance, seed, model}
    POST /edit-image       {prompt, image_base64, strength, steps, guidance, seed, model}
    POST /generate-video   {prompt, negative_prompt, num_frames, fps, steps, seed, model}
"""

import base64
import io
import os
import time
from typing import Any, Dict, Optional

FASTAPI_AVAILABLE = True
try:
    import uvicorn
    from fastapi import FastAPI, HTTPException
    from pydantic import BaseModel, Field
except Exception:  # pragma: no cover - only when the worker deps are missing
    FASTAPI_AVAILABLE = False
    FastAPI = None  # type: ignore[assignment]
    HTTPException = Exception  # type: ignore[assignment]
    BaseModel = object  # type: ignore[assignment]
    Field = None  # type: ignore[assignment]

#: Hugging Face model ids the worker can load. All are free and public.
IMAGE_MODELS: Dict[str, str] = {
    "sdxl": "stabilityai/sdxl-turbo",
    "sd15": "runwayml/stable-diffusion-v1-5",
    "flux": "black-forest-labs/FLUX.1-schnell",
}
VIDEO_MODELS: Dict[str, str] = {
    "animatediff": "guoyww/animatediff-motion-adapter-v1-5-2",
    "text2video": "damo-vilab/text-to-video-ms-1.7b",
}

_PIPELINES: Dict[str, Any] = {}


def _torch():
    try:
        import torch

        return torch
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(
            "PyTorch is not installed on this worker. In Colab run: "
            "!pip install torch --index-url https://download.pytorch.org/whl/cu121"
        ) from exc


def _device() -> str:
    torch = _torch()
    if torch.cuda.is_available():
        return "cuda"
    return "cpu"


def _get_image_pipeline(model_key: str, kind: str = "text2img"):
    """Load (once) and cache a diffusers pipeline for the requested model."""
    cache_key = f"{kind}:{model_key}"
    if cache_key in _PIPELINES:
        return _PIPELINES[cache_key]

    try:
        import diffusers
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(
            "diffusers is not installed on this worker. In Colab run: "
            "!pip install diffusers transformers accelerate safetensors"
        ) from exc

    torch = _torch()
    dtype = torch.float16 if _device() == "cuda" else torch.float32
    model_id = IMAGE_MODELS.get(model_key, IMAGE_MODELS["sdxl"])

    if kind == "img2img":
        pipeline = diffusers.AutoPipelineForImage2Image.from_pretrained(
            model_id, torch_dtype=dtype, safety_checker=None, use_safetensors=True
        )
    else:
        pipeline = diffusers.AutoPipelineForText2Image.from_pretrained(
            model_id, torch_dtype=dtype, safety_checker=None, use_safetensors=True
        )
    pipeline = pipeline.to(_device())
    if hasattr(pipeline, "set_progress_bar_config"):
        pipeline.set_progress_bar_config(disable=True)
    _PIPELINES[cache_key] = pipeline
    return pipeline


def _get_video_pipeline(model_key: str):
    cache_key = f"video:{model_key}"
    if cache_key in _PIPELINES:
        return _PIPELINES[cache_key]

    try:
        import diffusers
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(
            "diffusers is not installed on this worker. In Colab run: "
            "!pip install diffusers transformers accelerate safetensors imageio imageio-ffmpeg"
        ) from exc

    torch = _torch()
    dtype = torch.float16 if _device() == "cuda" else torch.float32
    if model_key == "animatediff":
        base = diffusers.AutoPipelineForText2Image.from_pretrained(
            "runwayml/stable-diffusion-v1-5", torch_dtype=dtype, safety_checker=None
        )
        pipeline = diffusers.AnimateDiffPipeline.from_pipe(base)
        pipeline.load_motion_adapter(VIDEO_MODELS["animatediff"])
    else:
        pipeline = diffusers.TextToVideoSDPipeline.from_pretrained(
            VIDEO_MODELS["text2video"], torch_dtype=dtype
        )
    pipeline = pipeline.to(_device())
    if hasattr(pipeline, "enable_vae_slicing"):
        pipeline.enable_vae_slicing()
    _PIPELINES[cache_key] = pipeline
    return pipeline


def _png_base64(image: Any) -> str:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode()


def _decode_image(payload: str) -> Any:
    from PIL import Image

    text = payload.split(",", 1)[1] if payload.startswith("data:") else payload
    return Image.open(io.BytesIO(base64.b64decode(text))).convert("RGB")


def _frames_to_mp4_base64(frames: Any, fps: int) -> str:
    """Encode a list of PIL frames to MP4."""
    import tempfile

    try:
        from diffusers.utils import export_to_video

        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as handle:
            path = handle.name
        export_to_video(frames, path, fps=fps)
        with open(path, "rb") as handle:
            data = handle.read()
        os.unlink(path)
        return base64.b64encode(data).decode()
    except Exception:
        import imageio

        buffer = io.BytesIO()
        with imageio.get_writer(
            buffer, format="FFMPEG", mode="I", fps=fps, codec="libx264"
        ) as writer:
            for frame in frames:
                writer.append_data(frame)
        return base64.b64encode(buffer.getvalue()).decode()


def _torch_available() -> bool:
    try:
        import torch  # noqa: F401

        return True
    except Exception:
        return False


def _torch_version() -> Optional[str]:
    try:
        import torch

        return torch.__version__
    except Exception:
        return None


if FASTAPI_AVAILABLE:

    class ImageRequest(BaseModel):
        prompt: str
        negative_prompt: str = ""
        width: int = Field(default=1024, ge=256, le=1536)
        height: int = Field(default=1024, ge=256, le=1536)
        steps: int = Field(default=4, ge=1, le=60)
        guidance: float = Field(default=0.0, ge=0.0, le=20.0)
        seed: Optional[int] = None
        model: str = "sdxl"

    class EditRequest(BaseModel):
        prompt: str
        image_base64: str
        negative_prompt: str = ""
        strength: float = Field(default=0.6, ge=0.05, le=0.95)
        steps: int = Field(default=25, ge=1, le=60)
        guidance: float = Field(default=7.5, ge=0.0, le=20.0)
        seed: Optional[int] = None
        model: str = "sd15"

    class VideoRequest(BaseModel):
        prompt: str
        negative_prompt: str = ""
        num_frames: int = Field(default=16, ge=8, le=64)
        fps: int = Field(default=8, ge=4, le=30)
        steps: int = Field(default=25, ge=1, le=60)
        seed: Optional[int] = None
        model: str = "animatediff"


def create_app():
    """Build the FastAPI app. Imported lazily so the core never needs fastapi."""
    if not FASTAPI_AVAILABLE:
        raise RuntimeError(
            "fastapi is not installed. On Colab: pip install fastapi uvicorn "
            "diffusers transformers accelerate safetensors imageio imageio-ffmpeg"
        )

    app = FastAPI(title="sovereign-twin GPU worker", version="1.0.0")

    @app.get("/health")
    def health() -> Dict[str, Any]:
        info: Dict[str, Any] = {
            "status": "ok",
            "device": _device() if _torch_available() else "unknown",
            "image_models": IMAGE_MODELS,
            "video_models": VIDEO_MODELS,
            "loaded_pipelines": sorted(_PIPELINES.keys()),
            "torch": _torch_version(),
        }
        if info["device"] == "cuda":
            try:
                import torch

                info["gpu"] = torch.cuda.get_device_name(0)
                info["vram_gb"] = round(
                    torch.cuda.get_device_properties(0).total_memory / 1e9, 1
                )
            except Exception:
                pass
        return info

    @app.post("/generate-image")
    def generate_image(request: ImageRequest) -> Dict[str, Any]:
        started = time.time()
        try:
            import torch

            pipeline = _get_image_pipeline(request.model, "text2img")
            generator = None
            if request.seed is not None:
                generator = torch.Generator(device=_device()).manual_seed(int(request.seed))
            result = pipeline(
                prompt=request.prompt,
                negative_prompt=request.negative_prompt or None,
                width=request.width,
                height=request.height,
                num_inference_steps=request.steps,
                guidance_scale=request.guidance,
                generator=generator,
            )
            image = result.images[0]
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"image generation failed: {exc}")
        return {
            "image_base64": _png_base64(image),
            "mime": "image/png",
            "model": request.model,
            "seed": request.seed,
            "elapsed_seconds": round(time.time() - started, 2),
        }

    @app.post("/edit-image")
    def edit_image(request: EditRequest) -> Dict[str, Any]:
        started = time.time()
        try:
            import torch

            pipeline = _get_image_pipeline(request.model, "img2img")
            source = _decode_image(request.image_base64)
            generator = None
            if request.seed is not None:
                generator = torch.Generator(device=_device()).manual_seed(int(request.seed))
            result = pipeline(
                prompt=request.prompt,
                negative_prompt=request.negative_prompt or None,
                image=source,
                strength=request.strength,
                num_inference_steps=request.steps,
                guidance_scale=request.guidance,
                generator=generator,
            )
            image = result.images[0]
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"image edit failed: {exc}")
        return {
            "image_base64": _png_base64(image),
            "mime": "image/png",
            "model": request.model,
            "strength": request.strength,
            "elapsed_seconds": round(time.time() - started, 2),
        }

    @app.post("/generate-video")
    def generate_video(request: VideoRequest) -> Dict[str, Any]:
        started = time.time()
        try:
            import torch

            pipeline = _get_video_pipeline(request.model)
            generator = None
            if request.seed is not None:
                generator = torch.Generator(device=_device()).manual_seed(int(request.seed))
            result = pipeline(
                prompt=request.prompt,
                negative_prompt=request.negative_prompt or None,
                num_frames=request.num_frames,
                num_inference_steps=request.steps,
                generator=generator,
            )
            frames = result.frames[0]
            video = _frames_to_mp4_base64(frames, request.fps)
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"video generation failed: {exc}")
        return {
            "video_base64": video,
            "mime": "video/mp4",
            "model": request.model,
            "frames": request.num_frames,
            "fps": request.fps,
            "elapsed_seconds": round(time.time() - started, 2),
        }

    return app


app = create_app() if FASTAPI_AVAILABLE else None


if __name__ == "__main__":
    if app is None:
        raise SystemExit(
            "fastapi is not installed. Run: pip install fastapi uvicorn diffusers "
            "transformers accelerate safetensors imageio imageio-ffmpeg"
        )
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
