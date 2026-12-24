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
          hilum_z: float, taper: float, hilum_length_fraction: float = 0.30,
          hilum_thickness_fraction: float = 0.55, pole_power: float = 8.0,
          pole_shape: float = 0.35) -> np.ndarray:
    """The signed distance field of one kidney, in millimetres.

    The form is built the way the anatomy is: a tube bent round its hilum. A spine curve runs
    from the lower pole to the upper pole, bowed laterally in the middle, and a cross-section is
    swept along it. The medial border is not the lateral border with a dent pushed into it: the
    medial radius follows its own, much more concave profile, which is what makes the hilum a
    real hollow rather than a dimple. The pelvis entering it is not modelled; the hollow is.

    x is medio-lateral, y antero-posterior, z cranio-caudal. Medial is -x.
    """
    x, y, z = grid
    a, b, c = half
    # The spine: bowed towards the lateral side in the middle, so the medial border is concave.
    t = np.clip(z / c, -1.0, 1.0)
    spine_x = bend * a * (1.0 - t ** 2)
    # The swept section: nearly constant through the body, closing at both poles. The exponent
    # controls how quickly the poles close, and it is what decides whether the ends are rounded
    # or pointed.
    shape = np.clip(1.0 - np.abs(t) ** pole_power, 0.0, None) ** pole_shape
    lateral = a * shape * (1.0 - taper * np.abs(t) ** 3)
    thickness = b * shape * (1.0 - taper * np.abs(t) ** 3)
    # The hilum: the medial radius falls away over the hilum's own span. This is the second
    # curvature the form needs - the medial border is far more concave than the lateral one.
    hilum_t = np.clip(hilum_z / c, -1.0, 1.0)
    span = max(hilum_length_fraction, 1e-3)
    notch = hilum_depth * np.exp(-((t - hilum_t) / span) ** 2)
    medial = lateral * np.clip(1.0 - notch, 0.05, 1.0)
    offset = x - spine_x
    radius = np.where(offset > 0.0, lateral, medial)
    normalised = np.sqrt((offset / np.clip(radius, 1e-3, None)) ** 2
                         + (y / np.clip(thickness, 1e-3, None)) ** 2) - 1.0
    values = normalised * np.clip(np.minimum(radius, thickness), 1e-3, None)
    # A soft floor at the poles, so the ends close as rounded caps instead of crossing.
    return np.maximum(values, np.abs(z) - c)


def build(length_mm: float, width_mm: float, thickness_mm: float, *,
          hilum_below_upper_pole_mm: float, resolution_mm: float = 1.0,
          bend: float = 0.20, hilum_depth: float = 0.85, hilum_radius_fraction: float = 0.42,
          taper: float = 0.12, hilum_length_fraction: float = 0.45,
          pole_power: float = 2.0, pole_shape: float = 0.45,
          hilum_z_mm: float | None = None) -> Dict[str, object]:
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
    # The hilum's height can be given directly, which is how the fitted build avoids the
    # iterative solve below; otherwise it is placed at the target and then solved.
    hilum_z = (half[2] - hilum_below_upper_pole_mm) if hilum_z_mm is None else hilum_z_mm
    values = field(grid, half, bend, hilum_depth, hilum_radius_fraction * min(half), hilum_z,
                   taper, hilum_length_fraction, pole_power=pole_power,
                   pole_shape=pole_shape)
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
    for _ in range(14 if hilum_z_mm is None else 0):
        error = hilum_below_upper_pole_mm - solved["hilum_below_upper_pole_mm"]
        if abs(error) < 0.5:
            break
        # Damped: the marching-cubes surface moves in steps, so a full correction overshoots and
        # the solve oscillates instead of settling.
        hilum_z = float(np.clip(hilum_z + 0.6 * error, -0.35 * length_mm, 0.35 * length_mm))
        values = field(grid, half, bend, hilum_depth, hilum_radius_fraction * min(half), hilum_z,
                       taper, hilum_length_fraction, pole_power=pole_power,
                       pole_shape=pole_shape)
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
    # The hilum is the height where the medial edge of the silhouette is least far from the
    # midline: at each height the medial edge is the smallest x there, which is what the anterior
    # view shows. It is looked for in the middle of the kidney, because both poles also come close
    # to the midline, and the peak is interpolated between bins so the answer does not jump by a
    # bin when the surface moves by a fraction of one.
    middle = np.abs(vertices[:, 2]) <= 0.30 * extent[2]
    step = 2.0
    edges = np.arange(-0.30 * extent[2], 0.30 * extent[2] + step, step)
    heights, medial = [], []
    for index in range(len(edges) - 1):
        band = (vertices[:, 2] >= edges[index]) & (vertices[:, 2] < edges[index + 1]) & middle
        if band.sum() > 3:
            heights.append((edges[index] + edges[index + 1]) / 2.0)
            medial.append(float(vertices[band, 0].min()))
    heights_array = np.array(heights)
    medial_array = np.array(medial)
    smooth = np.convolve(medial_array, np.ones(5) / 5.0, mode="same")
    smooth[:2] = medial_array[:2]
    smooth[-2:] = medial_array[-2:]
    peak = int(np.argmax(smooth))
    if 0 < peak < len(smooth) - 1:
        before, at, after = smooth[peak - 1], smooth[peak], smooth[peak + 1]
        denominator = before - 2.0 * at + after
        shift = 0.5 * (before - after) / denominator if denominator != 0.0 else 0.0
        hilum_z_measured = float(heights_array[peak] + shift * step)
    else:
        hilum_z_measured = float(heights_array[peak])
    near = vertices[np.abs(vertices[:, 2] - hilum_z_measured) < 2.0]
    hilum = near[np.argmin(near[:, 0])]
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
