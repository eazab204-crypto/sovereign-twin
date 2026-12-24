#!/usr/bin/env python3
"""The kidney's views, lit for reading rather than for drama, and checked by their own pixels.

Two jobs, two rigs. The anatomical views get even light, a mid-grey backdrop, no rim and no depth
of field, because their job is that a reader can see the form and the hilum. The cinematic frame
and the turntable get the studio rig. Every render is read back and its clipping measured, because
a view that is half blown to white is the failure that a thumbnail hides.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.blender import visual  # noqa: E402
from core.blender.bridge import BlenderBridge  # noqa: E402

#: Framed to hold the whole unit - both kidneys and both ureters - with a margin. The first
#: attempt cropped the ureter at the bottom and the vessels at the top, which is what a camera at
#: 0.34 m from a 0.26 m object does with a 70 mm lens.
VIEWS = {
    "anterior": {"location": [0.0, -0.95, 0.02], "lens": 50.0},
    "posterior": {"location": [0.0, 0.95, 0.02], "lens": 50.0},
    "superior": {"location": [0.0, 0.02, 0.95], "lens": 50.0},
    "inferior": {"location": [0.0, 0.02, -0.95], "lens": 50.0},
    # The right kidney sits at negative x, so its medial face is the one looking towards +x.
    "medial": {"location": [0.72, -0.34, 0.02], "lens": 70.0},
    # The first cinematic frame at 0.46 m with an 85 mm lens cropped both kidneys at the top.
    # The beauty frame has to hold the whole unit as well as the anatomical ones do.
    "cinematic": {"location": [0.62, -0.86, 0.16], "lens": 70.0},
}


def exposure(path: Path) -> dict:
    """The fraction of pixels clipped at each end, measured from the file that was written."""
    image = visual.read_png(str(path))
    pixels = image.luminance()
    if not pixels:
        return {"pixels": 0}
    high = sum(1 for value in pixels if value > 0.98) / len(pixels)
    low = sum(1 for value in pixels if value < 0.02) / len(pixels)
    return {"pixels": len(pixels), "clipped_high": round(high, 5),
            "clipped_low": round(low, 5),
            "mean": round(sum(pixels) / len(pixels), 4),
            "passes": high <= 0.01 and low <= 0.01}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--blend", default="/tmp/kidney/kidney.blend")
    parser.add_argument("--out", default="/tmp/kidney")
    parser.add_argument("--blender", default=os.environ.get("BLENDER_PATH", ""))
    parser.add_argument("--views", default="anterior,posterior,superior,inferior,medial")
    parser.add_argument("--resolution", default="1280x720")
    parser.add_argument("--samples", type=int, default=48)
    parser.add_argument("--cinematic", action="store_true")
    parser.add_argument("--timing", action="store_true")
    parser.add_argument("--turntable", default="")
    arguments = parser.parse_args()
    out = Path(arguments.out)
    width, height = [int(value) for value in arguments.resolution.split("x")]
    bridge = BlenderBridge(executable=arguments.blender, timeout_s=900.0, blend=arguments.blend)

    steps = []
    if arguments.cinematic:
        steps.append(("scene.studio", {"samples": arguments.samples, "world_grey": 0.05,
                                       "key": 12.0, "fill": 3.0, "rim": 8.0}))
    else:
        # Even, unromantic light: a large key front-left, a big fill, a soft top light, a
        # mid-grey backdrop, no rim and no depth of field.
        steps.append(("scene.studio", {"samples": arguments.samples, "even": True,
                                       "world_grey": 0.32, "key": 9.0, "key_size": 0.4,
                                       "fill": 6.0, "fill_size": 0.5}))
        steps.append(("light.create", {"type": "AREA", "location": [0.0, -0.05, 0.45],
                                       "energy": 5.0, "size": 0.5}))
        for name in ("Kidney_Right", "Kidney_Left", "Ureter_Right", "Ureter_Left"):
            steps.append(("mesh.shade_smooth", {"name": name}))
    for name in arguments.views.split(","):
        view = VIEWS[name]
        camera = {"location": view["location"], "look_at": [0.0, 0.0, 0.0],
                  "lens": view["lens"]}
        if arguments.cinematic:
            camera.update({"fstop": 4.0, "focus_object": "Kidney_Right"})
        steps.append(("camera.create", camera))
        steps.append(("render.still", {"path": str(out / ("%s-%s.png" % (name, arguments.resolution))),
                                       "engine": "CYCLES", "samples": arguments.samples,
                                       "resolution": [width, height]}))
    result = bridge.run_many(steps, empty_scene=False)
    if result.status != "ok":
        print("failed: %s" % (result.error,), file=sys.stderr)
        return 1
    report = []
    for step in result.steps:
        if step["operation"] != "render.still":
            continue
        path = Path(step["result"]["path"])
        measured = exposure(path)
        report.append({"view": path.stem, "path": str(path), **measured})
        print("%-24s clipped_high=%.4f clipped_low=%.4f mean=%.3f %s"
              % (path.stem, measured.get("clipped_high", -1), measured.get("clipped_low", -1),
                 measured.get("mean", -1), "pass" if measured.get("passes") else "FAIL"))
    (out / "exposure.json").write_text(json.dumps(report, indent=2))
    return 0 if all(item.get("passes") for item in report) else 3


if __name__ == "__main__":
    raise SystemExit(main())
