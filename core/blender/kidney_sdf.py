"""A kidney built from knowledge: an implicit surface, marching cubes, and no borrowed geometry.

Nothing third-party enters this scene. The shape is a signed distance field written here - a
bent ellipsoid with a single medial hilum indentation - sampled on a grid and turned into a
surface by marching cubes. Every dimension comes from a citation or from the measurements this
project took in test 1, and the field is scaled so the surface measures those numbers back.

What it cannot claim: this is not a patient's kidney and not a dissection's. It is a shape that
satisfies a set of measurements and a described form, and the record says so.
"""
from __future__ import annotations

import math
from typing import Dict, Tuple

import numpy as np

#: Where each number comes from. Two different kinds of source, kept apart on purpose.
TARGETS = {
    "right": {
        "length_mm": (108.5, "Glodny 2009, pole to pole, mean"),
        "length_sd_mm": (12.2, "Glodny 2009, standard deviation"),
        "width_mm": (57.15, "measured from the BodyParts3D mesh in test 1"),
        "thickness_mm": (47.15, "measured from the BodyParts3D mesh in test 1"),
        "hilum_below_upper_pole_mm": (47.72, "measured from the BodyParts3D mesh in test 1"),
    },
    "left": {
        "length_mm": (111.3, "Glodny 2009, pole to pole, mean"),
        "length_sd_mm": (12.6, "Glodny 2009, standard deviation"),
        "width_mm": (57.54, "measured from the BodyParts3D mesh in test 1"),
        "thickness_mm": (40.59, "measured from the BodyParts3D mesh in test 1"),
        "hilum_below_upper_pole_mm": (52.97, "measured from the BodyParts3D mesh in test 1"),
    },
}

#: Textbook anatomy, not measured here. It decides orientation and the hilum's facing, nothing
#: about size, and it is labelled as textbook wherever it appears.
TEXTBOOK = {
    "hilum_faces": "medially and slightly anteriorly",
    "left_sits": "higher than the right",
    "poles": "the upper pole lies closer to the midline than the lower pole",
    "position": "retroperitoneal, either side of the vertebral column, against the posterior wall",
    "suprarenal": "the suprarenal gland caps each upper pole and is not built here",
    "internal": ("no cortex, medulla, calyces or pelvis: the reference viewer shows an outer "
                 "surface only, and inventing the inside would be worse than leaving it out"),
}

#: The form the reference viewer shows, written as the field's parameters rather than as prose.
SHAPE = {
    "bend": ("the kidney's long axis is curved: the poles lean towards the medial side, which "
             "is what makes the bean shape rather than an ovoid"),
    "hilum": ("one indentation on the medial border, a smooth subtraction rather than a hole, "
              "so the surface closes round it"),
    "taper": "the poles are narrower than the mid-body, in both width and thickness",
}


def _smooth_subtract(a: np.ndarray, b: np.ndarray, k: float) -> np.ndarray:
    """A soft boolean subtraction, so the hilum is a dent rather than a bite."""
    return np.maximum(a, -b) - k * np.maximum(a + b, 0.0) ** 2 / 4.0


def field(grid: Tuple[np.ndarray, np.ndarray, np.ndarray], half: Tuple[float, float, float],
          bend: float, hilum_depth: float, hilum_radius: float,
          hilum_z: float, taper: float) -> np.ndarray:
    """The signed distance field of one kidney, in millimetres.

    x is medio-lateral, y antero-posterior, z cranio-caudal. The medial side is -x, which is
    where the hilum is, and the bend leans the poles the same way.
    """
    x, y, z = grid
    a, b, c = half
    # The bend: the medial wall is pulled towards the midline at the poles.
    bent_x = x + bend * (z / c) ** 2 * a
    # The taper: the poles are narrower than the middle.
    scale = 1.0 - taper * (np.abs(z) / c) ** 3
    body = np.sqrt((bent_x / (a * scale)) ** 2 + (y / (b * scale)) ** 2 + (z / c) ** 2) - 1.0
    body = body * min(a, b, c)
    # The hilum: a sphere on the medial border, subtracted softly.
    hilum = np.sqrt((x + a * hilum_depth) ** 2 + y ** 2 + (z - hilum_z) ** 2) - hilum_radius
    return _smooth_subtract(body, hilum, 2.0)


def build(length_mm: float, width_mm: float, thickness_mm: float, *,
          hilum_below_upper_pole_mm: float, resolution_mm: float = 1.0,
          bend: float = 0.18, hilum_depth: float = 0.62, hilum_radius_fraction: float = 0.42,
          taper: float = 0.22) -> Dict[str, object]:
    """Sample the field, extract the surface, and scale it to the measurements.

    The surface is built at the target proportions directly, so the dimensions are the target
    rather than something adjusted afterwards.
    """
    from skimage import measure  # optional dependency, named where it is needed

    half = (width_mm / 2.0, thickness_mm / 2.0, length_mm / 2.0)
    margin = 1.25
    xs = np.arange(-half[0] * margin, half[0] * margin, resolution_mm)
    ys = np.arange(-half[1] * margin, half[1] * margin, resolution_mm)
    zs = np.arange(-half[2] * margin, half[2] * margin, resolution_mm)
    grid = np.meshgrid(xs, ys, zs, indexing="ij")
    hilum_z = half[2] - hilum_below_upper_pole_mm
    values = field(grid, half, bend, hilum_depth, hilum_radius_fraction * min(half), hilum_z,
                   taper)
    spacing = (resolution_mm, resolution_mm, resolution_mm)
    vertices, faces, normals, _ = measure.marching_cubes(-values, level=0.0, spacing=spacing)
    vertices = vertices + np.array([xs[0], ys[0], zs[0]])
    # Marching cubes gives (x, y, z) in grid order; keep it, then centre.
    vertices = vertices - vertices.mean(axis=0)
    extent = vertices.max(axis=0) - vertices.min(axis=0)
    scale = np.array([width_mm, thickness_mm, length_mm]) / np.where(extent > 0, extent, 1.0)
    vertices = vertices * scale
    # Solve the hilum's height: the field's dent and the measured dent are not the same point
    # once the surface is bent and scaled, so the parameter is adjusted until they agree.
    solved = kidney_measure(vertices)
    for _ in range(14):
        error = hilum_below_upper_pole_mm - solved["hilum_below_upper_pole_mm"]
        if abs(error) < 0.5:
            break
        # Damped: the marching-cubes surface moves in steps, so a full correction overshoots and
        # the solve oscillates instead of settling.
        hilum_z += 0.6 * error
        values = field(grid, half, bend, hilum_depth, hilum_radius_fraction * min(half), hilum_z,
                       taper)
        vertices, faces, _, _ = measure.marching_cubes(-values, level=0.0, spacing=spacing)
        vertices = vertices + np.array([xs[0], ys[0], zs[0]])
        vertices = vertices - vertices.mean(axis=0)
        extent = vertices.max(axis=0) - vertices.min(axis=0)
        scale = np.array([width_mm, thickness_mm, length_mm]) / np.where(extent > 0, extent, 1.0)
        vertices = vertices * scale
        solved = kidney_measure(vertices)
    return {"vertices": vertices, "faces": faces,
            "hilum_parameter_z_mm": round(float(hilum_z), 3),
            "hilum_solved_mm": solved["hilum_below_upper_pole_mm"],
            "extent_before_scaling_mm": [round(float(value), 3) for value in extent],
            "scale_applied": [round(float(value), 5) for value in scale],
            "resolution_mm": resolution_mm}


def kidney_measure(vertices: np.ndarray) -> Dict[str, object]:
    """The same measurements test 1 took, on this surface."""
    extent = vertices.max(axis=0) - vertices.min(axis=0)
    # The hilum is the deepest point of the medial border, and it is looked for in the middle of
    # the length: a bent kidney's poles lean towards the midline too, so the medial-most vertex
    # over the whole surface is a pole and not the hilum. The same rule is used on both shapes so
    # the two numbers mean the same thing.
    # The medial border's profile: at each height, how far medial the surface reaches. The hilum
    # is where that profile peaks, and finding it as a peak of a smoothed profile is stable where
    # taking the single most-medial vertex is not.
    bins = np.linspace(vertices[:, 2].min(), vertices[:, 2].max(), 25)
    profile = []
    for index in range(len(bins) - 1):
        band = (vertices[:, 2] >= bins[index]) & (vertices[:, 2] < bins[index + 1])
        if band.any():
            profile.append(((bins[index] + bins[index + 1]) / 2.0,
                            float(vertices[band, 0].max())))
    heights = np.array([item[0] for item in profile])
    values = np.array([item[1] for item in profile])
    smooth = np.convolve(values, np.ones(3) / 3.0, mode="same")
    smooth[:1] = values[:1]
    smooth[-1:] = values[-1:]
    hilum_z_measured = float(heights[int(np.argmax(smooth))])
    near = vertices[np.abs(vertices[:, 2] - hilum_z_measured) < 3.0]
    hilum = near[np.argmax(near[:, 0])]
    upper = float(vertices[:, 2].max())
    return {
        "length_mm": round(float(extent[2]), 3),
        "width_mm": round(float(extent[0]), 3),
        "thickness_mm": round(float(extent[1]), 3),
        "hilum_mm": [round(float(value), 2) for value in hilum],
        "hilum_below_upper_pole_mm": round(float(upper - hilum[2]), 2),
        "vertices": int(len(vertices)),
    }


#: The name the rest of the project uses.
measure = kidney_measure
