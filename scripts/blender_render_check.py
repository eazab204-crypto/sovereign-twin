#!/usr/bin/env python3
"""Prove the Blender path end to end: build a scene, render it, inspect the PNG.

This is the check the test suite cannot do by itself. The suite runs a fake
``blender`` binary to prove the plumbing; this script runs the real one.

    python scripts/blender_render_check.py --blender /path/to/blender
    python scripts/blender_render_check.py --dry-run      # print the command only

Exit codes: 0 = a real render passed, 1 = the render failed or the image is
wrong, 2 = no Blender binary was found, so nothing could be verified.
"""

from __future__ import annotations

import argparse
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from config.settings import Settings  # noqa: E402
from core.creative_director import CreativeDirector  # noqa: E402
from tools.game_3d_studio import Game3DStudioTool  # noqa: E402

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def inspect_png(path: Path) -> Dict[str, Any]:
    """Read a PNG's header and pixel statistics without any image library."""
    data = path.read_bytes()
    if not data.startswith(PNG_SIGNATURE):
        return {"ok": False, "reason": "not a PNG (bad signature)"}

    width = height = bit_depth = colour_type = 0
    idat = bytearray()
    offset = len(PNG_SIGNATURE)
    while offset + 8 <= len(data):
        (length,) = struct.unpack(">I", data[offset : offset + 4])
        kind = data[offset + 4 : offset + 8]
        payload = data[offset + 8 : offset + 8 + length]
        if kind == b"IHDR":
            width, height, bit_depth, colour_type = struct.unpack(">IIBB", payload[:10])
        elif kind == b"IDAT":
            idat.extend(payload)
        elif kind == b"IEND":
            break
        offset += 12 + length

    if not idat:
        return {"ok": False, "reason": "no image data (IDAT) in the file"}

    try:
        raw = zlib.decompress(bytes(idat))
    except zlib.error as exc:
        return {"ok": False, "reason": f"image data will not decompress: {exc}"}

    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(colour_type, 3)
    stride = width * channels
    # Undo the per-row filter so pixel values are real, not filtered deltas.
    rows: List[bytes] = []
    previous = bytearray(stride)
    cursor = 0
    for _ in range(height):
        if cursor >= len(raw):
            break
        filter_type = raw[cursor]
        line = bytearray(raw[cursor + 1 : cursor + 1 + stride])
        cursor += 1 + stride
        for index in range(len(line)):
            left = line[index - channels] if index >= channels else 0
            up = previous[index] if index < len(previous) else 0
            up_left = previous[index - channels] if index >= channels else 0
            if filter_type == 1:
                line[index] = (line[index] + left) & 0xFF
            elif filter_type == 2:
                line[index] = (line[index] + up) & 0xFF
            elif filter_type == 3:
                line[index] = (line[index] + ((left + up) >> 1)) & 0xFF
            elif filter_type == 4:
                estimate = left + up - up_left
                pa, pb, pc = abs(estimate - left), abs(estimate - up), abs(estimate - up_left)
                predictor = left if pa <= pb and pa <= pc else (up if pb <= pc else up_left)
                line[index] = (line[index] + predictor) & 0xFF
        rows.append(bytes(line))
        previous = line

    pixels = b"".join(rows)
    if not pixels:
        return {"ok": False, "reason": "image decoded to zero pixels"}

    unique_bytes = len(set(pixels))
    mean = sum(pixels) / len(pixels)
    variance = sum((value - mean) ** 2 for value in pixels) / len(pixels)
    return {
        "ok": True,
        "width": width,
        "height": height,
        "bit_depth": bit_depth,
        "colour_type": colour_type,
        "unique_byte_values": unique_bytes,
        "mean_luminance": round(mean, 2),
        "std_dev": round(variance ** 0.5, 3),
        "bytes": len(data),
    }


def judge(stats: Dict[str, Any], expected: Optional[Tuple[int, int]] = None) -> Tuple[bool, List[str]]:
    """Turn pixel statistics into pass/fail with human-readable reasons."""
    problems: List[str] = []
    if not stats.get("ok"):
        return False, [str(stats.get("reason") or "unreadable image")]
    if expected and (stats["width"], stats["height"]) != expected:
        problems.append(
            f"resolution is {stats['width']}x{stats['height']}, expected {expected[0]}x{expected[1]}"
        )
    if stats["unique_byte_values"] < 16:
        problems.append(
            f"only {stats['unique_byte_values']} distinct byte values: the frame is flat, "
            "so nothing was lit or rendered"
        )
    if stats["std_dev"] < 1.0:
        problems.append(f"pixel spread is {stats['std_dev']}: the frame is effectively one colour")
    if stats["mean_luminance"] <= 2.0:
        problems.append("mean luminance is black: the camera sees nothing")
    if stats["mean_luminance"] >= 253.0:
        problems.append("mean luminance is white: the frame is blown out")
    return (not problems), problems


def build_check_scene(resolution: Tuple[int, int], image_name: str) -> Dict[str, Any]:
    """A small lit scene that is guaranteed to produce visible shading."""
    director = CreativeDirector()
    scene = director.aesthetic_scene(
        {
            "name": "render_check",
            "objects": [
                {"name": "Subject", "primitive": "torus", "location": [0.0, 0.0, 0.0]},
                {"name": "Ground", "primitive": "plane", "scale": [6.0, 6.0, 1.0],
                 "location": [0.0, 0.0, -1.2]},
            ],
        },
        style="cinematic",
    )
    scene["render"] = {
        "engine": "BLENDER_EEVEE",
        "resolution": [resolution[0], resolution[1]],
        "samples": 16,
        "image": image_name,
    }
    return scene


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--blender", help="Path to the blender binary (default: settings, then PATH).")
    parser.add_argument("--out", default="workspace/render_check", help="Folder for the script and PNG.")
    parser.add_argument("--resolution", default="640x360", help="Render size as WIDTHxHEIGHT.")
    parser.add_argument("--timeout", type=int, default=600, help="Seconds before Blender is killed.")
    parser.add_argument("--dry-run", action="store_true", help="Write the script, print the command, stop.")
    args = parser.parse_args(argv)

    try:
        width, height = (int(part) for part in args.resolution.lower().split("x", 1))
    except ValueError:
        print(f"--resolution must look like 640x360, got {args.resolution!r}")
        return 1

    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = REPO_ROOT / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    settings = Settings.load()
    tool = Game3DStudioTool(settings, CreativeDirector())
    image_name = "render_check.png"
    scene = build_check_scene((width, height), image_name)
    script_path = out_dir / "render_check_scene.py"
    script_path.write_text(tool.build_blender_script(scene, script_path.name), encoding="utf-8")

    binary = args.blender or str(settings.blender_path or "") or shutil.which("blender")
    command = [binary or "blender", "--background", "--factory-startup", "--python", str(script_path)]

    print("Blender render check")
    print(f"  scene script : {script_path}")
    print(f"  command      : {' '.join(command)}")
    print(f"  expected     : {width}x{height} PNG at {out_dir / image_name}")

    if args.dry_run:
        print("  dry run      : script written and the command is proven; nothing was rendered")
        return 0

    if not binary or not (Path(binary).is_file() or shutil.which(binary)):
        print("  RESULT       : SKIPPED - no blender binary found, so no render could be verified")
        print("  next         : install Blender or pass --blender /path/to/blender")
        return 2

    image_path = out_dir / image_name
    if image_path.exists():
        image_path.unlink()

    try:
        completed = subprocess.run(
            command, capture_output=True, text=True, timeout=args.timeout, cwd=str(out_dir)
        )
    except subprocess.TimeoutExpired:
        print(f"  RESULT       : FAIL - Blender ran longer than {args.timeout}s")
        return 1
    except OSError as exc:
        print(f"  RESULT       : FAIL - could not start Blender: {exc}")
        return 1

    tail = (completed.stdout or "").strip().splitlines()[-6:]
    for line in tail:
        print(f"  blender| {line}")
    if completed.returncode != 0:
        print(f"  RESULT       : FAIL - Blender exited {completed.returncode}")
        print((completed.stderr or "").strip()[-1500:])
        return 1

    if "SCENE_OK:" not in (completed.stdout or ""):
        print("  RESULT       : FAIL - the script never reported SCENE_OK")
        return 1
    if not image_path.exists():
        print(f"  RESULT       : FAIL - no image at {image_path}")
        return 1

    stats = inspect_png(image_path)
    passed, problems = judge(stats, expected=(width, height))
    print(
        "  image        : "
        + (
            f"{stats['width']}x{stats['height']}, {stats['unique_byte_values']} distinct byte values, "
            f"mean {stats['mean_luminance']}, sd {stats['std_dev']}, {stats['bytes']} bytes"
            if stats.get("ok")
            else str(stats.get("reason"))
        )
    )
    if passed:
        print("  RESULT       : PASS - a real headless render produced a lit, non-flat image")
        return 0
    for problem in problems:
        print(f"  problem      : {problem}")
    print("  RESULT       : FAIL")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
