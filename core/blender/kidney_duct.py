"""The renal pelvis and the proximal ureter, built here, out of nothing borrowed.

Both are swept tubes along a path that starts inside the hilum's hollow, leaves through the
hilum, and turns downwards and medially to run below the lower pole. The cross-section is a
circle whose radius changes along the path: wide at the pelvis, narrow where the ureter begins.

The diameters are textbook values and are **not** verified against a citation in this pass: a
renal pelvis roughly 10-12 mm across at its widest and a proximal ureter roughly 3-4 mm. They are
recorded as uncertain in the same breath as they are used, which is the only honest way to use
them. Nothing else about this path is measured: it is placed so that it reads correctly against
the kidney that is already there.
"""
from __future__ import annotations

import math
from typing import Dict, List, Tuple

import numpy as np

#: Textbook, unverified in this pass. Named here so the numbers cannot be mistaken for references.
TEXTBOOK_SIZES = {
    "pelvis_width_mm": (10.0, 12.0, "textbook range, no citation checked in this pass"),
    "ureter_width_mm": (3.0, 4.0, "textbook range, no citation checked in this pass"),
    "pelvis_length_mm": (15.0, 25.0, "textbook range, no citation checked in this pass"),
}


def _catmull_rom(points: np.ndarray, samples: int) -> np.ndarray:
    """A smooth curve through the control points, sampled evenly enough to sweep a tube."""
    points = np.asarray(points, dtype=float)
    padded = np.vstack([points[0] - (points[1] - points[0]), points,
                        points[-1] + (points[-1] - points[-2])])
    curve = []
    segments = len(points) - 1
    for index in range(segments):
        p0, p1, p2, p3 = padded[index:index + 4]
        steps = max(2, samples // segments)
        for step in range(steps):
            t = step / float(steps)
            t2, t3 = t * t, t * t * t
            point = 0.5 * ((2.0 * p1) + (-p0 + p2) * t
                           + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2
                           + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3)
            curve.append(point)
    curve.append(points[-1])
    return np.array(curve)


def tube(path: np.ndarray, radii: np.ndarray, sides: int = 16) -> Tuple[np.ndarray, List[Tuple[int, ...]]]:
    """A closed tube round a path: rings perpendicular to the tangent, capped at both ends."""
    vertices = []
    faces = []
    previous_normal = None
    for index, point in enumerate(path):
        if index == 0:
            tangent = path[1] - path[0]
        elif index == len(path) - 1:
            tangent = path[-1] - path[-2]
        else:
            tangent = path[index + 1] - path[index - 1]
        tangent = tangent / (np.linalg.norm(tangent) or 1.0)
        # A frame that does not spin: carry the previous normal forward and re-orthogonalise.
        if previous_normal is None:
            reference = np.array([0.0, 0.0, 1.0]) if abs(tangent[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
            normal = np.cross(tangent, reference)
        else:
            normal = previous_normal - tangent * float(np.dot(previous_normal, tangent))
        normal = normal / (np.linalg.norm(normal) or 1.0)
        previous_normal = normal
        binormal = np.cross(tangent, normal)
        radius = float(radii[index])
        for side in range(sides):
            angle = 2.0 * math.pi * side / sides
            vertices.append(point + radius * (math.cos(angle) * normal + math.sin(angle) * binormal))
    for index in range(len(path) - 1):
        for side in range(sides):
            a = index * sides + side
            b = index * sides + (side + 1) % sides
            c = (index + 1) * sides + (side + 1) % sides
            d = (index + 1) * sides + side
            faces.append((a, b, c, d))
    # Caps, as fans round a centre point, so each object is a closed solid.
    first_centre = len(vertices)
    vertices.append(path[0])
    last_centre = len(vertices)
    vertices.append(path[-1])
    for side in range(sides):
        faces.append((first_centre, (side + 1) % sides, side))
        base = (len(path) - 1) * sides
        faces.append((last_centre, base + side, base + (side + 1) % sides))
    return np.array(vertices), faces


def pelvis_and_ureter(side: str, length_mm: float, hilum_z_mm: float, *,
                      pelvis_radius_mm: float = 8.0, ureter_radius_mm: float = 2.2,
                      reach_below_lower_pole_mm: float = 28.0,
                      sides: int = 24) -> Dict[str, object]:
    """The pelvis and the proximal ureter for one side, in the project's frame.

    Medial is -x. The path begins inside the hilum's hollow, leaves through the hilum, and turns
    down and medially to run past the lower pole.
    """
    sign = -1.0
    # The proximal end sits well inside the kidney, so the pelvis emerges from the hollow rather
    # than sitting on its rim, and the mouth stands a little proud of the surface.
    # The proximal end is buried inside the kidney, so its cap is never seen; what shows through
    # the hilum is the funnel narrowing towards the ureter.
    start = np.array([sign * 6.0, 0.0, hilum_z_mm + 2.0])
    mouth = np.array([sign * 22.0, 0.0, hilum_z_mm - 2.0])
    shoulder = np.array([sign * 27.0, 0.0, hilum_z_mm - 12.0])
    turn = np.array([sign * 29.0, 0.0, hilum_z_mm - 24.0])
    descend = np.array([sign * 28.0, 0.0, -length_mm / 2.0 - reach_below_lower_pole_mm * 0.25])
    distal = np.array([sign * 25.0, 0.0, -length_mm / 2.0 - reach_below_lower_pole_mm])
    control = np.vstack([start, mouth, shoulder, turn, descend, distal])
    # Enough samples that the turn out of the hilum is a curve and not a kink.
    path = _catmull_rom(control, samples=110)
    # The radius follows the path: wide through the pelvis, then a taper into the ureter.
    travelled = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))])
    fraction = travelled / travelled[-1]
    pelvis_length_mm = 30.0
    pelvis_end = pelvis_length_mm / travelled[-1]
    # A funnel: widest at the sinus end, narrowing smoothly into the ureter.
    radii = np.where(
        fraction <= pelvis_end,
        pelvis_radius_mm - (pelvis_radius_mm - ureter_radius_mm) * (fraction / pelvis_end) ** 0.8,
        ureter_radius_mm)
    vertices, faces = tube(path, radii, sides=sides)
    return {"vertices": vertices, "faces": faces, "path": path, "radii": radii,
            "travelled": travelled,
            "length_mm": float(travelled[-1]),
            "uncertain": TEXTBOOK_SIZES}


if __name__ == "__main__":
    for side, length, hilum in (("right", 108.5, 6.8), ("left", 111.3, 2.8)):
        built = pelvis_and_ureter(side, length, hilum)
        print(side, len(built["vertices"]), "verts", len(built["faces"]), "faces",
              "path %.1f mm" % built["length_mm"])
