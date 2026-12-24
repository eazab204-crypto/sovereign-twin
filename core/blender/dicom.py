"""Reading a DICOM series: the metadata first, because the geometry depends on it.

A DICOM series is not a volume until someone sorts the slices, reads the pixel spacing and the
orientation, and checks that the files agree with each other. This module does that and refuses
a series whose slices disagree, because a volume built from mismatched slices is wrong in a way
no later step can detect.
"""
import os
from typing import Dict, List, Optional


def _require(module: str, why: str):
    """One explicit import per dependency, so the call site shows what is being imported."""
    if module == "numpy":
        try:
            import numpy
        except ImportError as missing:
            raise RuntimeError("numpy is needed for %s and is not installed: %s"
                               % (why, missing))
        return numpy
    if module == "pydicom":
        try:
            import pydicom
        except ImportError as missing:
            raise RuntimeError("pydicom is needed for %s and is not installed: %s"
                               % (why, missing))
        return pydicom
    raise RuntimeError("%s is not a dependency this module knows how to import" % (module,))


def read_series(directory: str, pattern: str = ".dcm") -> Dict[str, object]:
    """Every slice in a directory, sorted along the slice normal, with its geometry checked."""
    pydicom = _require("pydicom", "reading DICOM")
    numpy = _require("numpy", "building a volume")
    paths = sorted(os.path.join(directory, name) for name in os.listdir(directory)
                   if name.lower().endswith(pattern))
    if not paths:
        raise ValueError("no DICOM files ending %r in %s" % (pattern, directory))

    slices = []
    for path in paths:
        dataset = pydicom.dcmread(path, force=True)
        if "PixelData" not in dataset:
            continue
        slices.append(dataset)
    if not slices:
        raise ValueError("none of the files in %s carries pixel data" % (directory,))

    rows = {int(item.Rows) for item in slices}
    columns = {int(item.Columns) for item in slices}
    spacing = {tuple(float(value) for value in item.PixelSpacing) for item in slices}
    orientation = {tuple(float(value) for value in item.ImageOrientationPatient)
                   for item in slices}
    if len(rows) != 1 or len(columns) != 1:
        raise ValueError("the slices disagree on size: rows %r, columns %r"
                         % (sorted(rows), sorted(columns)))
    if len(spacing) != 1:
        raise ValueError("the slices disagree on pixel spacing: %r" % (sorted(spacing),))
    if len(orientation) != 1:
        raise ValueError("the slices disagree on orientation: %r" % (sorted(orientation),))

    row_direction = numpy.array(orientation.pop()[:3], dtype=float)
    column_direction = numpy.array([0.0, 0.0, 0.0])
    orientation_tuple = tuple(float(value) for value in slices[0].ImageOrientationPatient)
    row_direction = numpy.array(orientation_tuple[:3], dtype=float)
    column_direction = numpy.array(orientation_tuple[3:], dtype=float)
    normal = numpy.cross(row_direction, column_direction)

    positioned = []
    for item in slices:
        position = numpy.array([float(value) for value in item.ImagePositionPatient], dtype=float)
        positioned.append((float(position @ normal), position, item))
    positioned.sort(key=lambda entry: entry[0])
    distances = [round(b[0] - a[0], 6) for a, b in zip(positioned, positioned[1:])]
    if len(set(distances)) > 1:
        raise ValueError("the slices are not evenly spaced along the normal: %r" % (distances,))

    slice_spacing = distances[0] if distances else float(getattr(slices[0], "SliceThickness", 0.0))
    pixel_spacing = sorted(spacing)[0]
    volume = numpy.stack([numpy.asarray(entry[2].pixel_array, dtype=numpy.float32)
                          for entry in positioned])
    slope = float(getattr(slices[0], "RescaleSlope", 1.0))
    intercept = float(getattr(slices[0], "RescaleIntercept", 0.0))
    volume = volume * slope + intercept

    return {"path": directory, "files": len(positioned),
            "shape": [int(value) for value in volume.shape],
            "voxel_spacing_mm": [pixel_spacing[1], pixel_spacing[0], slice_spacing],
            "orientation": orientation_tuple,
            "slice_normal": [round(float(value), 6) for value in normal],
            "origin_mm": [round(float(value), 4) for value in positioned[0][1]],
            "modality": str(getattr(slices[0], "Modality", "")),
            "sop_class": str(getattr(slices[0], "SOPClassUID", "")),
            "rescale": {"slope": slope, "intercept": intercept},
            "hu_range": [round(float(volume.min()), 2), round(float(volume.max()), 2)],
            "evenly_spaced": True, "slice_spacing_mm": slice_spacing,
            "volume": volume,
            "slices": [os.path.basename(path) for path in paths]}
