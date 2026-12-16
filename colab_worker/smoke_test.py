#!/usr/bin/env python3
"""End-to-end smoke test for a running GPU worker.

Runs the whole loop the agent uses - health, text-to-image, image-to-image,
text-to-video - against a live worker and checks the bytes that come back, not
just the HTTP status. Standard library only, so it runs on Colab, on a laptop
or on the agent host without installing anything.

    python smoke_test.py --url https://your-tunnel.trycloudflare.com
    python smoke_test.py --url http://127.0.0.1:8000 --skip-video
    python smoke_test.py --url ... --out /content/smoke

Exit codes: 0 = every check passed, 1 = at least one check failed.
"""

from __future__ import annotations

import argparse
import base64
import json
import struct
import sys
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


# --------------------------------------------------------------------- HTTP
def request_json(
    base_url: str, path: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 900.0
) -> Tuple[int, Any]:
    """GET (no payload) or POST JSON. Returns (status, decoded body or text)."""
    url = base_url.rstrip("/") + path
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
            status = response.status
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, OSError) as exc:
        return 0, f"connection failed: {exc}"
    try:
        return status, json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return status, body.decode("utf-8", errors="replace")


# ----------------------------------------------------------------- payloads
def png_summary(data: bytes) -> Dict[str, Any]:
    """Header, size and a flatness signal for a PNG, with no image library."""
    if not data.startswith(PNG_SIGNATURE):
        return {"ok": False, "reason": "not a PNG (bad signature)"}
    if len(data) < 64:
        return {"ok": False, "reason": f"PNG is only {len(data)} bytes"}
    width, height, bit_depth, colour_type = struct.unpack(">IIBB", data[16:26])
    idat = bytearray()
    offset = 8
    while offset + 8 <= len(data):
        (length,) = struct.unpack(">I", data[offset : offset + 4])
        kind = data[offset + 4 : offset + 8]
        if kind == b"IDAT":
            idat.extend(data[offset + 8 : offset + 8 + length])
        elif kind == b"IEND":
            break
        offset += 12 + length
    try:
        raw = zlib.decompress(bytes(idat))
    except zlib.error as exc:
        return {"ok": False, "reason": f"image data will not decompress: {exc}"}
    unique = len(set(raw))
    return {
        "ok": True,
        "width": width,
        "height": height,
        "bit_depth": bit_depth,
        "colour_type": colour_type,
        "unique_byte_values": unique,
        "bytes": len(data),
    }


def mp4_summary(data: bytes) -> Dict[str, Any]:
    """Check the ISO-BMFF boxes an MP4 needs to be playable."""
    if len(data) < 64:
        return {"ok": False, "reason": f"video is only {len(data)} bytes"}
    box = data[4:8]
    if box not in (b"ftyp", b"moov", b"mdat"):
        return {"ok": False, "reason": f"first box is {box!r}, not an MP4 box"}
    has_moov = b"moov" in data
    has_mdat = b"mdat" in data
    if not (has_moov and has_mdat):
        return {"ok": False, "reason": "MP4 is missing a moov or mdat box"}
    return {"ok": True, "bytes": len(data)}


def decode_b64(payload: str) -> bytes:
    text = (payload or "").strip()
    if text.startswith("data:"):
        text = text.split(",", 1)[-1]
    return base64.b64decode(text, validate=False)


# ------------------------------------------------------------------- checks
class Checklist:
    def __init__(self) -> None:
        self.rows: List[Dict[str, Any]] = []

    def add(self, name: str, passed: bool, detail: str, seconds: float = 0.0) -> bool:
        self.rows.append(
            {"check": name, "result": "PASS" if passed else "FAIL", "detail": detail,
             "seconds": round(seconds, 2)}
        )
        print(f"  [{'PASS' if passed else 'FAIL'}] {name:<14} {detail}")
        return passed

    def skip(self, name: str, detail: str) -> None:
        self.rows.append({"check": name, "result": "SKIP", "detail": detail, "seconds": 0.0})
        print(f"  [SKIP] {name:<14} {detail}")

    @property
    def failures(self) -> int:
        return sum(1 for row in self.rows if row["result"] == "FAIL")


def run(base_url: str, out_dir: Path, timeout: float, skip_video: bool) -> Checklist:
    checklist = Checklist()
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1 - health
    started = time.time()
    status, body = request_json(base_url, "/health", timeout=min(timeout, 120.0))
    elapsed = time.time() - started
    if status != 200 or not isinstance(body, dict):
        checklist.add("health", False, f"HTTP {status}: {str(body)[:160]}", elapsed)
        return checklist
    device = str(body.get("device"))
    detail = f"device={device}, torch={body.get('torch')}, models={len(body.get('image_models') or {})} image"
    if device != "cuda":
        detail += " (no GPU attached: generation will be slow or fail)"
    checklist.add("health", body.get("status") == "ok", detail, elapsed)

    # 2 - text to image
    started = time.time()
    status, body = request_json(
        base_url,
        "/generate-image",
        {
            "prompt": "a matte ceramic sphere on a seamless grey backdrop, soft studio light",
            "negative_prompt": "text, watermark, blurry",
            "width": 512,
            "height": 512,
            "steps": 4,
            "guidance": 0.0,
            "seed": 1234,
            "model": "sdxl",
        },
        timeout=timeout,
    )
    elapsed = time.time() - started
    image_bytes = b""
    if status != 200 or not isinstance(body, dict):
        checklist.add("generate-image", False, f"HTTP {status}: {str(body)[:160]}", elapsed)
    else:
        try:
            image_bytes = decode_b64(body.get("image_base64") or "")
        except Exception as exc:  # noqa: BLE001 - any decode failure is a failure
            image_bytes = b""
            checklist.add("generate-image", False, f"image_base64 will not decode: {exc}", elapsed)
        if image_bytes:
            stats = png_summary(image_bytes)
            (out_dir / "generate-image.png").write_bytes(image_bytes)
            if not stats.get("ok"):
                checklist.add("generate-image", False, str(stats.get("reason")), elapsed)
            else:
                passed = (
                    stats["width"] == 512
                    and stats["height"] == 512
                    and stats["unique_byte_values"] > 32
                )
                detail = (
                    f"{stats['width']}x{stats['height']}, {stats['bytes']} bytes, "
                    f"{stats['unique_byte_values']} distinct values, {elapsed:.1f}s"
                )
                if not passed:
                    detail += " - wrong size or a flat frame"
                checklist.add("generate-image", passed, detail, elapsed)

    # 3 - image to image
    if not image_bytes:
        checklist.skip("edit-image", "skipped: no source image from generate-image")
    else:
        started = time.time()
        status, body = request_json(
            base_url,
            "/edit-image",
            {
                "prompt": "the same sphere, now brushed steel",
                "image_base64": base64.b64encode(image_bytes).decode("ascii"),
                "strength": 0.6,
                "steps": 20,
                "guidance": 7.5,
                "seed": 7,
                "model": "sd15",
            },
            timeout=timeout,
        )
        elapsed = time.time() - started
        if status != 200 or not isinstance(body, dict):
            checklist.add("edit-image", False, f"HTTP {status}: {str(body)[:160]}", elapsed)
        else:
            edited = decode_b64(body.get("image_base64") or "")
            (out_dir / "edit-image.png").write_bytes(edited)
            stats = png_summary(edited)
            if not stats.get("ok"):
                checklist.add("edit-image", False, str(stats.get("reason")), elapsed)
            else:
                changed = edited != image_bytes
                detail = (
                    f"{stats['width']}x{stats['height']}, {stats['bytes']} bytes, "
                    f"{'changed' if changed else 'identical to the input'}, {elapsed:.1f}s"
                )
                checklist.add("edit-image", changed and stats["unique_byte_values"] > 32, detail, elapsed)

    # 4 - text to video
    if skip_video:
        checklist.skip("generate-video", "skipped by --skip-video")
    else:
        started = time.time()
        status, body = request_json(
            base_url,
            "/generate-video",
            {
                "prompt": "a slow orbit around a ceramic sphere, studio light",
                "num_frames": 16,
                "fps": 8,
                "steps": 4,
                "seed": 11,
                "model": "animatediff",
            },
            timeout=timeout,
        )
        elapsed = time.time() - started
        if status != 200 or not isinstance(body, dict):
            checklist.add("generate-video", False, f"HTTP {status}: {str(body)[:160]}", elapsed)
        else:
            video = decode_b64(body.get("video_base64") or "")
            (out_dir / "generate-video.mp4").write_bytes(video)
            stats = mp4_summary(video)
            if not stats.get("ok"):
                checklist.add("generate-video", False, str(stats.get("reason")), elapsed)
            else:
                checklist.add(
                    "generate-video", stats["bytes"] > 10_000,
                    f"{stats['bytes']} bytes MP4, {elapsed:.1f}s", elapsed,
                )

    return checklist


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--url", required=True, help="Worker base URL, e.g. https://x.trycloudflare.com")
    parser.add_argument("--out", default="smoke_out", help="Folder for the artifacts and the report.")
    parser.add_argument("--timeout", type=float, default=900.0, help="Per-request timeout in seconds.")
    parser.add_argument("--skip-video", action="store_true", help="Skip the video check (slow on a T4).")
    args = parser.parse_args(argv)

    out_dir = Path(args.out)
    print(f"GPU worker smoke test -> {args.url}")
    checklist = run(args.url, out_dir, args.timeout, args.skip_video)

    report = {
        "url": args.url,
        "when": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "checks": checklist.rows,
        "failures": checklist.failures,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "smoke-report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    total = sum(1 for row in checklist.rows if row["result"] != "SKIP")
    passed = sum(1 for row in checklist.rows if row["result"] == "PASS")
    print(f"\n{passed}/{total} checks passed, {checklist.failures} failed")
    print(f"artifacts in {out_dir.resolve()}")
    return 0 if checklist.failures == 0 and total > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
