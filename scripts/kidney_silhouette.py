"""Silhouette profiles: the source viewer's kidney and a built one, measured the same way.

The question "does it look like a kidney" is turned into a table: the width of the object at ten
evenly spaced heights along its pole-to-pole axis. The source profile is read out of the
BodyParts3D viewer screenshot, cropped to the part itself; the built profile is read out of the
vertex set of the field. Both are normalised by the object's own length, so the comparison is of
shape and not of size.

Runs with the project's python: PYTHONPATH=/tmp/p4pkgs python3 scripts/kidney_silhouette.py
"""
from __future__ import annotations

import json
import sys
from typing import Dict, List, Sequence, Tuple

import numpy as np


def source_mask(path: str) -> np.ndarray:
    """The part, as a boolean mask, from a BodyParts3D viewer screenshot.

    The parts are drawn yellow on a white canvas, and the viewer chrome is grey, blue or black,
    so the mask is "yellow" and nothing else. Only components larger than 5000 pixels are kept,
    which is what separates the two kidneys in the wide shot from stray coloured pixels in the
    palette.
    """
    from PIL import Image
    from scipy import ndimage

    image = np.asarray(Image.open(path).convert("RGB")).astype(float) / 255.0
    red, green, blue = image[..., 0], image[..., 1], image[..., 2]
    mask = (red > 0.55) & (green > 0.45) & (blue < 0.55) & ((red - blue) > 0.25)
    labels, count = ndimage.label(mask)
    keep = np.zeros_like(mask)
    for index in range(1, count + 1):
        component = labels == index
        if component.sum() >= 5000:
            keep |= component
    return keep


def profiles(mask: np.ndarray, heights: int = 10) -> Dict[str, object]:
    """Width at ten heights along the object's own long axis, in pixels and as a fraction."""
    ys, xs = np.where(mask)
    points = np.stack([xs, ys], axis=1).astype(float)
    centre = points.mean(axis=0)
    centred = points - centre
    # The long axis is the first principal component; the sign is fixed so the profile runs
    # from the lower end to the upper end of the image.
    _, _, vh = np.linalg.svd(centred, full_matrices=False)
    axis = vh[0]
    if axis[1] > 0:
        axis = -axis
    along = centred @ axis
    across = centred @ np.array([-axis[1], axis[0]])
    low, high = along.min(), along.max()
    widths = []
    for index in range(heights):
        start = low + (high - low) * index / heights
        end = low + (high - low) * (index + 1) / heights
        band = (along >= start) & (along < end)
        widths.append(float(across[band].max() - across[band].min()) if band.any() else 0.0)
    length = float(high - low)
    return {"length_px": round(length, 2), "axis": [round(float(v), 4) for v in axis],
            "widths_px": [round(w, 2) for w in widths],
            "widths_fraction_of_length": [round(w / length, 4) for w in widths],
            "centre": [round(float(c), 2) for c in centre],
            "bbox": [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]}


def built_profile(vertices: np.ndarray, heights: int = 10) -> Dict[str, object]:
    """The same profile for a built surface, read in the anterior view (the x extent at each z).

    The surface is already in the project's frame: x is medio-lateral, y antero-posterior, z
    cranio-caudal, so the anterior view's silhouette width at a height is the range of x among
    the vertices at that height.
    """
    z = vertices[:, 2]
    low, high = float(z.min()), float(z.max())
    widths = []
    for index in range(heights):
        start = low + (high - low) * index / heights
        end = low + (high - low) * (index + 1) / heights
        band = (z >= start) & (z < end)
        widths.append(float(vertices[band, 0].max() - vertices[band, 0].min()) if band.any() else 0.0)
    length = high - low
    return {"length_mm": round(length, 3), "widths_mm": [round(w, 3) for w in widths],
            "widths_fraction_of_length": [round(w / length, 4) for w in widths]}


def compare(source: Dict[str, object], built: Dict[str, object]) -> Dict[str, object]:
    """How far apart the two profiles are, as fractions of each object's own length."""
    mine = np.array(built["widths_fraction_of_length"])
    theirs = np.array(source["widths_fraction_of_length"])
    # The profile runs low to high; the source's axis sign is arbitrary in principle, so the
    # comparison is made both ways round and the better one is reported, with which way it was.
    forward = float(np.abs(mine - theirs).mean())
    reversed_ = float(np.abs(mine - theirs[::-1]).mean())
    flipped = reversed_ < forward
    error = reversed_ if flipped else forward
    return {"mean_absolute_difference": round(error, 4),
            "max_difference": round(float(np.abs(mine - (theirs[::-1] if flipped else theirs)).max()), 4),
            "compared_end_to_end": "reversed" if flipped else "same",
            "built_minus_source": [round(float(a - b), 4) for a, b in
                                   zip(mine, theirs[::-1] if flipped else theirs)]}


if __name__ == "__main__":
    for path in sys.argv[1:]:
        print(json.dumps({"path": path, "profile": profiles(source_mask(path))}, sort_keys=True))
