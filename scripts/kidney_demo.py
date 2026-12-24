#!/usr/bin/env python3
"""Build the kidneys from a published anatomy archive, measure them, and render them.

The kidney is the second organ this project has taken from BodyParts3D, and the test is whether
the workforce can do for it what it did for the L3: name the source by its identifiers, measure the
geometry, compare the measurements to a citable reference, and show the result rather than
describe it.

What the source carries, and what it does not: BodyParts3D publishes the kidney as one surface.
There is no cortex, no medulla, no renal pelvis and no calyx as separate parts, so this script does
not invent them. It renders one structure per side, plus the ureters, which the archive does
publish separately.

    python3 scripts/kidney_demo.py --parts /tmp/bp3d --out /tmp/kidney --stills
    python3 scripts/kidney_demo.py --parts /tmp/bp3d --out /tmp/kidney --turntable 0 24
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.blender.anatomy_l3 import load_obj  # noqa: E402
from core.blender.bridge import BlenderBridge  # noqa: E402

SOURCE = {
    "name": "BodyParts3D",
    "publisher": "Database Center for Life Science (DBCLS), Japan",
    "url": "https://dbarchive.biosciencedbc.jp/en/bodyparts3d/",
    "licence": "CC BY-SA 2.1 Japan",
    "units": "millimetres",
    "frame": "whole-body frame, z superior",
}

PARTS = {
    "Kidney_Right": {"fma": "FMA7204", "bp": "BP8907", "fj": "FJ3147"},
    "Kidney_Left": {"fma": "FMA7205", "bp": "BP9289", "fj": "FJ3145"},
    "Ureter_Right": {"fma": "FMA15571", "bp": "", "fj": "FJ3146"},
    "Ureter_Left": {"fma": "FMA15572", "bp": "", "fj": "FJ3144"},
}

#: The reference the lengths are compared to: a 64-slice MDCT study of 1040 asymptomatic adults,
#: read from the article itself. Pole-to-pole length is the measurement it reports that this
#: geometry can actually produce.
REFERENCE = {
    "authors": ("Glodny B, Unterholzner V, Taferner B, Hofmann KJ, Rehder P, Strasak A, "
                "Petersen J"),
    "title": ("Normal kidney size and its influencing factors - a 64-slice MDCT study of 1.040 "
              "asymptomatic patients"),
    "journal": "BMC Urology 9:19", "year": 2009,
    "doi": "10.1186/1471-2490-9-19", "pmcid": "PMC2813848",
    "url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC2813848/",
    "licence": "CC BY 2.0",
    "table": "Results - length pole to pole (LPP)",
    "values": {"right_length_mm": (108.5, 12.2), "left_length_mm": (111.3, 12.6)},
    "limitation": ("the population is patients scanned for other reasons, not healthy "
                   "volunteers; LPP is measured in double oblique planes along each kidney's own "
                   "axis, which a bounding box approximates only when the kidney is not tilted"),
}

COLOURS = {"Kidney_Right": [0.55, 0.24, 0.20, 1.0], "Kidney_Left": [0.62, 0.28, 0.22, 1.0],
           "Ureter_Right": [0.85, 0.78, 0.55, 1.0], "Ureter_Left": [0.85, 0.78, 0.55, 1.0]}


def measure(path: Path) -> dict:
    """What the source's surface is, measured in its own frame."""
    vertices, faces = load_obj(str(path))
    extent = vertices.max(axis=0) - vertices.min(axis=0)
    centre = (vertices.max(axis=0) + vertices.min(axis=0)) / 2.0
    # The long axis is the cranio-caudal one (z in this frame), and the medial side is the side
    # towards the midline: the hilum is the deepest point of that side.
    medial_sign = 1.0 if vertices[:, 0].mean() > 0 else -1.0
    medial = vertices[np.argsort(medial_sign * vertices[:, 0])[:60]]
    hilum = medial[np.argmin(np.abs(medial[:, 0]))]
    upper_pole = float(vertices[:, 2].max())
    return {
        "vertices": int(len(vertices)), "faces": int(len(faces)),
        "length_mm": round(float(extent[2]), 3),
        "width_mm": round(float(extent[0]), 3),
        "thickness_mm": round(float(extent[1]), 3),
        "centre_mm": [round(float(value), 2) for value in centre],
        "hilum_mm": [round(float(value), 2) for value in hilum],
        "hilum_from_upper_pole_mm": round(float(upper_pole - hilum[2]), 2),
        "hilum_side": "medial, x towards the midline",
        "surface_only": ("one surface: the archive publishes no cortex, medulla, pelvis or "
                         "calyx as separate parts, so none is invented"),
    }


def geometry(parts: Path) -> dict:
    """The four parts as Blender vertices and faces, in metres, moved to the origin."""
    out = {}
    # One centre for the whole unit, not one per part: the kidneys and the ureters are placed
    # relative to each other in the source's frame, and centring each part separately stacked
    # them on top of each other. The first renders showed one kidney with both ureters through
    # it, which is what that bug looks like.
    loaded = {name: load_obj(str(parts / (part["fj"] + ".obj")))
              for name, part in PARTS.items()}
    every = np.concatenate([vertices for vertices, _ in loaded.values()])
    centre = (every.min(axis=0) + every.max(axis=0)) / 2.0
    for name, (vertices, faces) in loaded.items():
        moved = (vertices - centre) * 0.001
        out[name] = {"vertices": [[round(float(v), 6) for v in point] for point in moved],
                     "faces": [[int(i) for i in face] for face in faces],
                     "offset_mm": [round(float(value), 2) for value in centre]}
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--parts", default=os.environ.get("P4_BP3D_DIR", "/tmp/bp3d"))
    parser.add_argument("--out", default="/tmp/kidney")
    parser.add_argument("--blender", default=os.environ.get("BLENDER_PATH", ""))
    parser.add_argument("--stills", action="store_true")
    parser.add_argument("--cinematic", action="store_true")
    parser.add_argument("--diagram", action="store_true")
    parser.add_argument("--save-blend", default="")
    parser.add_argument("--open-blend", default="")
    parser.add_argument("--turntable", nargs=2, type=int, default=None)
    parser.add_argument("--frames", type=int, default=72)
    arguments = parser.parse_args()
    if not arguments.blender:
        print("no Blender: set BLENDER_PATH", file=sys.stderr)
        return 2
    parts = Path(arguments.parts)
    out = Path(arguments.out)
    out.mkdir(parents=True, exist_ok=True)

    record = {"source": SOURCE, "parts": {}, "reference": REFERENCE,
              "measurements": {}, "comparisons": [], "validation": {}}
    for name, part in PARTS.items():
        measured = measure(parts / (part["fj"] + ".obj"))
        record["parts"][name] = dict(part, **measured)
        record["measurements"][name] = measured

    for name, key, cited, error in (("Kidney_Right", "right_length_mm", 108.5, 12.2),
                                    ("Kidney_Left", "left_length_mm", 111.3, 12.6)):
        measured = record["measurements"][name]["length_mm"]
        deviation = measured - cited
        record["comparisons"].append({
            "structure": name, "what": "pole-to-pole length",
            "measured_mm": measured, "cited_mean_mm": cited,
            "cited_standard_deviation_mm": error,
            "deviation_mm": round(deviation, 3),
            "deviation_percent": round(100.0 * deviation / cited, 2),
            "verdict": ("within one standard deviation" if abs(deviation) <= error
                        else "outside one standard deviation, reported not smoothed"),
        })
    record["validation"] = {
        "status": "Reference Compared",
        "reached": ["Unvalidated", "Structurally checked", "Reference Compared"],
        "not_reached": {
            "Quantitatively validated": "no reference mesh or mask of a kidney to compare against",
            "Expert Reviewed": "no anatomist has looked at this model",
            "Clinically Validated": "no clinical use and no clinical review",
        },
        "what_was_done": [
            "the surface is the archive's own, with its FMA, BP and FJ identifiers and its licence",
            "length, width, thickness and the hilum's position were measured from that surface",
            "pole-to-pole length was compared to a cited MDCT study of 1040 adults",
            "the archive publishes no internal structures, so none were invented",
        ],
    }
    (out / "kidney-record.json").write_text(json.dumps(record, indent=2))

    built = geometry(parts)
    bridge = BlenderBridge(executable=arguments.blender, timeout_s=900.0)
    if arguments.open_blend:
        # A later stage of the same shot: the file the earlier stage saved, opened by a new
        # Blender, which is also the check that the scene survives a save.
        steps = [("scene.open", {"path": arguments.open_blend})]
    else:
        steps = [("anatomy.partition", {
        "root": "Kidneys",
        "collection": "Anatomy/Kidneys",
        "structures": {name: {"vertices": part["vertices"], "faces": part["faces"],
                              "rule": "the archive's own part, moved to its own centre"}
                       for name, part in built.items()},
        "record": {"source": SOURCE, "part": {"name": "kidneys", "fma": "FMA7204, FMA7205"},
                   "validation": record["validation"], "annotations": []},
    })]
        # Smooth shading and a subdivision: the archive's surface is 1497 vertices, which reads
        # as faceted at 1080p. The subdivision is presentation, and the measurements above were
        # taken before it.
        for name in built:
            steps.append(("modifier.add", {"name": name, "modifier": "SUBSURF",
                                           "settings": {"levels": 2, "render_levels": 2}}))
        if arguments.cinematic:
            # The first attempt at 55/10/38 W blew the surface to white: these objects are ten
            # centimetres across and the lights were a hand's width away. The energies below are
            # what the same setup needs at this scale.
            steps.append(("scene.studio", {"samples": 160, "world_grey": 0.05,
                                           "key": 12.0, "fill": 3.0, "rim": 8.0}))
            for name in built:
                steps.append(("material.create", {
                    "name": "Mat_" + name, "object": name,
                    "inputs": {"Base Color": COLOURS[name], "Roughness": 0.38,
                               "Subsurface Weight": 0.12,
                               "Subsurface Radius": [0.004, 0.0015, 0.001],
                               "Coat Weight": 0.15, "Coat Roughness": 0.25}}))
        else:
            for name, colour in COLOURS.items():
                steps.append(("material.create", {"name": "Mat_" + name, "object": name,
                                                  "inputs": {"Base Color": colour,
                                                             "Roughness": 0.45}}))
            steps.append(("light.create", {"type": "SUN", "location": [0.2, 0.25, 0.3],
                                           "energy": 2.5}))
            steps.append(("light.create", {"type": "AREA", "location": [-0.25, -0.2, 0.1],
                                           "energy": 2.0, "size": 0.3}))
            steps.append(("light.create", {"type": "AREA", "location": [0.0, 0.1, -0.3],
                                           "energy": 1.2, "size": 0.3}))

    if arguments.save_blend:
        steps.append(("scene.save", {"path": arguments.save_blend}))

    if arguments.stills:
        # Five views: superior, inferior, anterior, posterior, and a medial view that shows the
        # hilum, which is the feature that makes a kidney recognisable as a kidney.
        views = {
            "cinematic": {"location": [0.26, -0.36, 0.17], "look_at": [0.0, 0.0, 0.0],
                          "lens": 70.0, "fstop": 4.0, "focus_object": "Kidney_Right"},
            "superior": {"location": [0.0, 0.02, 0.32], "look_at": [0.0, 0.0, 0.0], "lens": 50.0},
            "inferior": {"location": [0.0, 0.02, -0.32], "look_at": [0.0, 0.0, 0.0], "lens": 50.0},
            "anterior": {"location": [0.0, -0.34, 0.02], "look_at": [0.0, 0.0, 0.0], "lens": 50.0},
            "posterior": {"location": [0.0, 0.34, 0.02], "look_at": [0.0, 0.0, 0.0], "lens": 50.0},
            "medial": {"location": [0.30, -0.02, 0.02], "look_at": [0.0, 0.0, 0.0], "lens": 50.0},
        }
        if arguments.cinematic:
            # A cinematic still is judged for craft, so it is the hero shot and the medial view
            # at 1080p; the five diagnostic views stay in the non-cinematic mode at 1000x800.
            views = {name: views[name] for name in ("cinematic", "medial")}
        for name, camera in views.items():
            steps.append(("camera.create", camera))
            steps.append(("render.still", {"path": str(out / ("kidney-%s.png" % name)),
                                           "engine": "CYCLES",
                                           "samples": 160 if arguments.cinematic else 32,
                                           "resolution": [1920, 1080] if arguments.cinematic
                                           else [1000, 800]}))

    if arguments.turntable:
        start, count = arguments.turntable
        radius = 0.34
        for index in range(start, min(start + count, arguments.frames)):
            angle = 2.0 * math.pi * index / arguments.frames
            steps.append(("camera.create", {
                "location": [radius * math.sin(angle), -radius * math.cos(angle), 0.06],
                "look_at": [0.0, 0.0, 0.0], "lens": 50.0}))
            steps.append(("render.still", {
                "path": str(out / "frames" / ("frame-%03d.png" % index)),
                "engine": "CYCLES", "samples": 12, "resolution": [640, 480]}))
    (out / "frames").mkdir(exist_ok=True)

    result = bridge.run_many(steps, empty_scene=True)
    if result.status != "ok":
        print("failed: %s" % (result.error,), file=sys.stderr)
        return 1
    renders = [step["result"]["path"] for step in result.steps
               if step["operation"] == "render.still"]
    print(json.dumps({"structures": result.steps[0]["result"]["count"],
                      "renders": len(renders), "record": str(out / "kidney-record.json")}))
    for item in record["comparisons"]:
        print("%s %s: %.3f mm vs %.1f (%.2f%%) %s"
              % (item["structure"], item["what"], item["measured_mm"], item["cited_mean_mm"],
                 item["deviation_percent"], item["verdict"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
