"""The renal sinus and the collecting system, built here as fields and swept branches.

The sinus is a cavity, not a depression: a wide chamber inside the kidney joined to the surface by
a narrower neck at the hilum, so subtracting it from the kidney leaves an interior wall and one
opening. The collecting system is a branching tree of tubes - pelvis into major calyces into minor
calyces into papillae - unioned smoothly so the branches are continuous rather than a set of
cylinders laid over one another.

What is anatomy and what is not: the arrangement (two or three major calyces, minor calyces on
each, papillae at their tips, all inside the sinus) is the textbook arrangement. The sizes are
textbook ranges, **not verified against a citation in this pass**, and the exact number of calyces
and their angles are a modelling choice, recorded as such.
"""
from __future__ import annotations

import math
from typing import Dict, List, Sequence, Tuple

import numpy as np

#: Textbook, unverified in this pass. Kept beside the numbers so they cannot pass for references.
UNCERTAIN = {
    "major_calyx_width_mm": (6.0, 8.0, "textbook range, no citation checked in this pass"),
    "minor_calyx_width_mm": (3.0, 4.0, "textbook range, no citation checked in this pass"),
    "calyx_count": (7, 14, "textbook range of minor calyces per kidney, no citation checked"),
    "sinus_depth_mm": (25.0, 35.0, "modelling choice, not a measured depth"),
}


def _ellipsoid(grid: np.ndarray, centre: Sequence[float], radii: Sequence[float]) -> np.ndarray:
    x, y, z = grid
    dx = (x - centre[0]) / radii[0]
    dy = (y - centre[1]) / radii[1]
    dz = (z - centre[2]) / radii[2]
    return (np.sqrt(dx * dx + dy * dy + dz * dz) - 1.0) * min(radii)


def _segment_distance(grid: np.ndarray, start: Sequence[float], end: Sequence[float]) -> np.ndarray:
    """Distance from every grid point to a line segment, in millimetres."""
    x, y, z = grid
    ax, ay, az = start
    bx, by, bz = end
    px, py, pz = x - ax, y - ay, z - az
    dx, dy, dz = bx - ax, by - ay, bz - az
    length_squared = dx * dx + dy * dy + dz * dz
    t = np.clip((px * dx + py * dy + pz * dz) / max(length_squared, 1e-9), 0.0, 1.0)
    return np.sqrt((px - t * dx) ** 2 + (py - t * dy) ** 2 + (pz - t * dz) ** 2)


def _smooth_union(a: np.ndarray, b: np.ndarray, k: float = 3.0) -> np.ndarray:
    """Union with a rounded seam, so branches meet in a fork and not in a step."""
    h = np.clip(0.5 + 0.5 * (b - a) / k, 0.0, 1.0)
    return b * (1.0 - h) + a * h - k * h * (1.0 - h)


def _surface(values: np.ndarray, bounds: Sequence[Sequence[float]], resolution: float,
             spacing_origin: Sequence[float]) -> Tuple[np.ndarray, List[Tuple[int, ...]]]:
    from skimage import measure
    vertices, faces, _, _ = measure.marching_cubes(-values, level=0.0,
                                                   spacing=(resolution, resolution, resolution))
    vertices = vertices + np.array(spacing_origin)
    return vertices, [tuple(int(i) for i in face) for face in faces]


def _grid(bounds: Sequence[Sequence[float]], resolution: float):
    xs = np.arange(bounds[0][0], bounds[0][1], resolution)
    ys = np.arange(bounds[1][0], bounds[1][1], resolution)
    zs = np.arange(bounds[2][0], bounds[2][1], resolution)
    return np.meshgrid(xs, ys, zs, indexing="ij"), (xs[0], ys[0], zs[0])


def sinus_cavity(length_mm: float, hilum_z_mm: float, *, resolution_mm: float = 1.2,
                 width_mm: float = 57.15, thickness_mm: float = 47.15) -> Dict[str, object]:
    """The sinus: a chamber inside the kidney with one narrow neck at the hilum."""
    bounds = ((-30.0, 26.0), (-thickness_mm / 2 - 4, thickness_mm / 2 + 4),
              (-length_mm / 2 - 4, length_mm / 2 + 4))
    grid, origin = _grid(bounds, resolution_mm)
    # Deeper and narrower than the first attempt: the chamber reaches further in, and the neck is
    # a smaller opening, so the hilum is a doorway and not the whole side of a bowl.
    chamber = _ellipsoid(grid, (4.0, 0.0, hilum_z_mm + 3.0),
                         (19.0, thickness_mm * 0.28, length_mm * 0.34))
    neck = _ellipsoid(grid, (-25.0, 0.0, hilum_z_mm), (10.0, thickness_mm * 0.15, 11.0))
    values = _smooth_union(chamber, neck, 5.0)
    vertices, faces = _surface(values, bounds, resolution_mm, origin)
    return {"vertices": vertices, "faces": faces,
            "chamber_centre": [4.0, 0.0, hilum_z_mm + 3.0],
            "chamber_radii": [19.0, round(thickness_mm * 0.28, 2), round(length_mm * 0.34, 2)],
            "neck_centre": [-25.0, 0.0, hilum_z_mm],
            "neck_radii": [10.0, round(thickness_mm * 0.15, 2), 11.0]}


def collecting_system(length_mm: float, hilum_z_mm: float, *, resolution_mm: float = 0.9,
                      width_mm: float = 57.15, thickness_mm: float = 47.15) -> Dict[str, object]:
    """Major calyces, minor calyces and papillae, as one continuous branching field.

    The trunk starts where the renal pelvis ends and forks into a superior, a middle and an
    inferior major calyx. Each major calyx carries two minor calyces, and each minor calyx ends in
    a papilla that is a rounded tip rather than a cut tube.
    """
    bounds = ((-26.0, 30.0), (-thickness_mm / 2, thickness_mm / 2),
              (-length_mm / 2, length_mm / 2))
    grid, origin = _grid(bounds, resolution_mm)
    half_length = length_mm / 2.0

    # The trunk, from the pelvis into the sinus.
    # The trunk reaches into the renal pelvis's open end, so the calyces are continuous with the
    # pelvis rather than sitting behind it.
    trunk = _segment_distance(grid, (6.0, 0.0, hilum_z_mm), (-4.0, 0.0, hilum_z_mm)) - 5.5
    values = trunk

    # Major calyces: superior, middle and inferior, fanning from the trunk's end.
    majors = [
        # The calyces stay inside the parenchyma: the poles are at +/- half_length, and a major
        # calyx that reached 0.55 of the way there put its minor branches outside the kidney.
        ((-4.0, 0.0, hilum_z_mm), (6.0, 0.0, hilum_z_mm + half_length * 0.40)),
        ((-4.0, 0.0, hilum_z_mm), (14.0, 0.0, hilum_z_mm + 2.0)),
        ((-4.0, 0.0, hilum_z_mm), (6.0, 0.0, hilum_z_mm - half_length * 0.40)),
    ]
    skeleton = {"trunk": [(-22.0, 0.0, hilum_z_mm), (-4.0, 0.0, hilum_z_mm)], "major": [],
                "minor": [], "papillae": []}
    for start, end in majors:
        values = _smooth_union(values, _segment_distance(grid, start, end) - 3.6, 4.0)
        skeleton["major"].append([list(start), list(end)])
        direction = np.array(end) - np.array(start)
        direction = direction / (np.linalg.norm(direction) or 1.0)
        # Two minor calyces per major calyx, splayed off the end of it, each ending in a papilla.
        for sign in (-1.0, 1.0):
            side = np.array([0.0, sign, 0.0])
            tip = np.array(end) + direction * 7.0 + side * 7.0
            values = _smooth_union(values, _segment_distance(grid, end, tuple(tip)) - 1.9, 3.0)
            skeleton["minor"].append([list(end), list(tip)])
            papilla = _ellipsoid(grid, tuple(tip), (3.0, 3.0, 3.0))
            values = _smooth_union(values, papilla, 2.5)
            skeleton["papillae"].append(list(tip))
    vertices, faces = _surface(values, bounds, resolution_mm, origin)
    return {"vertices": vertices, "faces": faces, "skeleton": skeleton, "uncertain": UNCERTAIN}


if __name__ == "__main__":
    import json
    cavity = sinus_cavity(108.5, 6.6)
    tree = collecting_system(108.5, 6.6)
    print("cavity", len(cavity["vertices"]), "verts", len(cavity["faces"]), "faces")
    print("collecting", len(tree["vertices"]), "verts", len(tree["faces"]), "faces",
          "minor calyces", len(tree["skeleton"]["minor"]))
