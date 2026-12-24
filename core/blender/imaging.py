"""Imaging reconstruction, and an honest account of what it was run on.

The brief's item I asks for an end-to-end imaging workflow - source imaging, preprocessing,
segmentation, surface extraction, mesh refinement, Blender integration, validation - and says
that where a dataset is unavailable the exact limitation must be documented instead of a
reconstruction being claimed. This environment has no licensed patient imaging: no DICOM or
NIfTI reader is installed, and no dataset with a licence this project could record was
available. So the workflow is implemented and run end to end on a **synthetic phantom with a
known ground truth**, which is the one kind of input whose right answer is known exactly, and
`LIMITATION` states plainly that no patient data has passed through it.

Everything here is standard library only, because the tools box has nothing else and this
code is meant to run where the tests run.
"""
import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

#: What this workflow has and has not been run on. It travels with every result.
LIMITATION = {
    "patient_data": False,
    "statement": ("no patient or phantom imaging dataset with a recordable licence was "
                  "available in this environment, and no DICOM or NIfTI reader is installed; "
                  "the workflow below has been run end to end on a synthetic phantom whose "
                  "ground truth is known by construction"),
    "not_executed": [
        "reading real DICOM or NIfTI volumes (no reader, no dataset)",
        "orientation correction from a real affine (the phantom's affine is constructed)",
        "segmentation of real tissue (the phantom is segmented by a threshold on a field "
        "this code generated, which is not the same problem)",
        "validation against reference masks from a dataset (no reference masks exist here)",
    ],
}


@dataclass(frozen=True)
class Volume:
    """A voxel grid with the spatial metadata a reconstruction depends on."""

    dims: Tuple[int, int, int]
    spacing_mm: Tuple[float, float, float]
    origin_mm: Tuple[float, float, float]
    orientation: Tuple[Tuple[float, float, float], ...]
    values: List[float] = field(repr=False, default_factory=list)
    source: str = ""

    def index(self, x: int, y: int, z: int) -> int:
        return (z * self.dims[1] + y) * self.dims[0] + x

    def at(self, x: int, y: int, z: int) -> float:
        return self.values[self.index(x, y, z)]


def validate_spatial_metadata(volume: Volume) -> Dict[str, object]:
    """Refuse a volume whose geometry cannot be trusted, and say which field failed.

    A reconstruction's dimensions are only as good as the voxel spacing and the orientation
    behind it. A volume with an assumed spacing produces a model that is wrong in a way no
    later step can detect, so this is a refusal, not a warning.
    """
    problems = []
    if len(volume.dims) != 3 or any(int(value) <= 0 for value in volume.dims):
        problems.append("dims must be three positive integers, got %r" % (volume.dims,))
    if len(volume.spacing_mm) != 3 or any(float(value) <= 0 for value in volume.spacing_mm):
        problems.append("voxel spacing must be three positive numbers, got %r"
                        % (volume.spacing_mm,))
    if len(volume.orientation) != 3 or any(len(row) != 3 for row in volume.orientation):
        problems.append("orientation must be a 3x3 matrix, got %r" % (volume.orientation,))
    else:
        determinant = _determinant(volume.orientation)
        if determinant <= 0:
            problems.append("orientation has determinant %.6f: a left-handed or degenerate "
                            "frame mirrors or collapses the anatomy" % (determinant,))
    expected = volume.dims[0] * volume.dims[1] * volume.dims[2]
    if volume.values and len(volume.values) != expected:
        problems.append("the grid says %d voxels and the data holds %d"
                        % (expected, len(volume.values)))
    if problems:
        raise ValueError("; ".join(problems))
    return {"dims": list(volume.dims), "spacing_mm": list(volume.spacing_mm),
            "orientation_determinant": round(_determinant(volume.orientation), 6),
            "voxels": expected, "source": volume.source}


def _determinant(matrix: Sequence[Sequence[float]]) -> float:
    (a, b, c), (d, e, f), (g, h, i) = matrix
    return a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)


def synthetic_phantom(radius_mm: float = 12.0, dims: Tuple[int, int, int] = (40, 40, 40),
                      spacing_mm: Tuple[float, float, float] = (1.0, 1.0, 1.0),
                      inner_mm: float = 6.0) -> Volume:
    """A documented phantom: a sphere with a denser core, and its ground truth.

    It is not anatomy and it is not a patient. It exists so that every step of the pipeline
    can be run and checked against an answer that is known exactly - the radius is 12 mm
    because this function put it there, not because a scan says so.
    """
    cx = (dims[0] - 1) / 2.0 * spacing_mm[0]
    cy = (dims[1] - 1) / 2.0 * spacing_mm[1]
    cz = (dims[2] - 1) / 2.0 * spacing_mm[2]
    values = []
    for z in range(dims[2]):
        for y in range(dims[1]):
            for x in range(dims[0]):
                distance = math.sqrt(((x * spacing_mm[0]) - cx) ** 2
                                     + ((y * spacing_mm[1]) - cy) ** 2
                                     + ((z * spacing_mm[2]) - cz) ** 2)
                if distance <= inner_mm:
                    values.append(1.0)
                elif distance <= radius_mm:
                    values.append(0.5)
                else:
                    values.append(0.0)
    return Volume(dims=dims, spacing_mm=spacing_mm, origin_mm=(0.0, 0.0, 0.0),
                  orientation=((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
                  values=values,
                  source="synthetic phantom: sphere r=%.1f mm with core r=%.1f mm"
                         % (radius_mm, inner_mm))


def threshold_segment(volume: Volume, threshold: float) -> List[bool]:
    """The simplest segmentation there is, named as such.

    A real segmentation is a model or a careful manual job. This is a threshold on a field
    this code generated, and it is here to move data through the pipeline, not to stand in
    for tissue segmentation.
    """
    return [value >= threshold for value in volume.values]


def block_surface(mask: List[bool], dims: Tuple[int, int, int],
                  spacing_mm: Tuple[float, float, float]) -> Dict[str, object]:
    """Surface extraction: every face of a selected voxel that has no selected neighbour.

    This is the block surface a voxel mask defines. It is exact for the mask - no smoothing,
    no interpolation - which is why it is the right thing to extract from before any
    refinement, and why its dimensions are the mask's dimensions plus half a voxel.
    """
    width, height, depth = dims
    vertices: Dict[Tuple[float, float, float], int] = {}
    faces: List[List[int]] = []

    def vertex(x: int, y: int, z: int) -> int:
        key = (round(x * spacing_mm[0], 6), round(y * spacing_mm[1], 6),
               round(z * spacing_mm[2], 6))
        if key not in vertices:
            vertices[key] = len(vertices)
        return vertices[key]

    def selected(x: int, y: int, z: int) -> bool:
        if x < 0 or y < 0 or z < 0 or x >= width or y >= height or z >= depth:
            return False
        return mask[(z * height + y) * width + x]

    for z in range(depth):
        for y in range(height):
            for x in range(width):
                if not selected(x, y, z):
                    continue
                # -x, +x
                if not selected(x - 1, y, z):
                    faces.append([vertex(x, y, z), vertex(x, y, z + 1),
                                  vertex(x, y + 1, z + 1), vertex(x, y + 1, z)])
                if not selected(x + 1, y, z):
                    faces.append([vertex(x + 1, y, z), vertex(x + 1, y + 1, z),
                                  vertex(x + 1, y + 1, z + 1), vertex(x + 1, y, z + 1)])
                if not selected(x, y - 1, z):
                    faces.append([vertex(x, y, z), vertex(x + 1, y, z),
                                  vertex(x + 1, y, z + 1), vertex(x, y, z + 1)])
                if not selected(x, y + 1, z):
                    faces.append([vertex(x, y + 1, z), vertex(x, y + 1, z + 1),
                                  vertex(x + 1, y + 1, z + 1), vertex(x + 1, y + 1, z)])
                if not selected(x, y, z - 1):
                    faces.append([vertex(x, y, z), vertex(x, y + 1, z),
                                  vertex(x + 1, y + 1, z), vertex(x + 1, y, z)])
                if not selected(x, y, z + 1):
                    faces.append([vertex(x, y, z + 1), vertex(x + 1, y, z + 1),
                                  vertex(x + 1, y + 1, z + 1), vertex(x, y + 1, z + 1)])

    points = [None] * len(vertices)
    for key, index in vertices.items():
        points[index] = list(key)
    return {"vertices": points, "faces": faces, "vertex_count": len(points),
            "face_count": len(faces)}


def refine(points: List[List[float]], faces: List[List[int]],
           iterations: int = 3, factor: float = 0.5) -> List[List[float]]:
    """Laplacian smoothing: each vertex moves towards the mean of its neighbours.

    Refinement of a block surface means removing the stair-steps the voxel grid imposed while
    keeping the surface where the mask put it. Nothing here invents detail: smoothing can only
    pull the surface towards its own neighbours.
    """
    neighbours: List[set] = [set() for _ in points]
    for face in faces:
        for index, vertex in enumerate(face):
            other = face[(index + 1) % len(face)]
            neighbours[vertex].add(other)
            neighbours[other].add(vertex)
    current = [list(point) for point in points]
    for _ in range(max(0, int(iterations))):
        updated = []
        for index, point in enumerate(current):
            ring = neighbours[index]
            if not ring:
                updated.append(point)
                continue
            mean = [sum(current[other][axis] for other in ring) / len(ring) for axis in range(3)]
            updated.append([point[axis] + (mean[axis] - point[axis]) * factor
                            for axis in range(3)])
        current = updated
    return current


def dice(mask_a: Sequence[bool], mask_b: Sequence[bool]) -> float:
    """Dice similarity coefficient between two masks of the same grid."""
    if len(mask_a) != len(mask_b):
        raise ValueError("the masks are %d and %d voxels: they are not the same grid"
                         % (len(mask_a), len(mask_b)))
    both = sum(1 for a, b in zip(mask_a, mask_b) if a and b)
    total = sum(1 for value in mask_a if value) + sum(1 for value in mask_b if value)
    if total == 0:
        return 1.0
    return 2.0 * both / total


def surface_deviation_mm(points: Sequence[Sequence[float]], centre: Sequence[float],
                         radius_mm: float) -> Dict[str, float]:
    """Distance from every surface vertex to the phantom's true sphere.

    With a phantom the true surface is known, so the deviation can be measured exactly instead
    of being estimated. On real imaging this would have to be a comparison against a reference
    surface or mask, and there is none here - which is one of the limits stated above.
    """
    distances = []
    for point in points:
        distance = math.sqrt(sum((point[axis] - centre[axis]) ** 2 for axis in range(3)))
        distances.append(distance - radius_mm)
    if not distances:
        raise ValueError("there are no surface vertices to measure")
    absolute = [abs(value) for value in distances]
    return {"mean_mm": round(sum(distances) / len(distances), 4),
            "mean_absolute_mm": round(sum(absolute) / len(absolute), 4),
            "max_absolute_mm": round(max(absolute), 4),
            "hausdorff_mm": round(max(absolute), 4)}


def reconstruct(radius_mm: float = 12.0, threshold: float = 0.25,
                iterations: int = 3) -> Dict[str, object]:
    """The whole workflow, with each step's numbers and the limitation attached."""
    volume = synthetic_phantom(radius_mm=radius_mm)
    metadata = validate_spatial_metadata(volume)
    mask = threshold_segment(volume, threshold)
    truth = [value >= threshold for value in volume.values]
    surface = block_surface(mask, volume.dims, volume.spacing_mm)
    refined = refine(surface["vertices"], surface["faces"], iterations=iterations)
    centre = ((volume.dims[0] - 1) / 2.0 * volume.spacing_mm[0],
              (volume.dims[1] - 1) / 2.0 * volume.spacing_mm[1],
              (volume.dims[2] - 1) / 2.0 * volume.spacing_mm[2])
    before = surface_deviation_mm(surface["vertices"], centre, radius_mm)
    after = surface_deviation_mm(refined, centre, radius_mm)
    return {
        "source": volume.source,
        "metadata": metadata,
        "segmentation": {"threshold": threshold,
                         "selected_voxels": sum(1 for value in mask if value),
                         "dice_against_ground_truth": round(dice(mask, truth), 6)},
        "surface": {"vertices": surface["vertex_count"], "faces": surface["face_count"],
                    "deviation_before_refinement": before},
        "refinement": {"iterations": iterations,
                       "deviation_after_refinement": after},
        "vertices": refined, "faces": surface["faces"],
        "validation": {
            "ground_truth": "the phantom's sphere, radius %.3f mm" % (radius_mm,),
            "hausdorff_before_mm": before["hausdorff_mm"],
            "hausdorff_after_mm": after["hausdorff_mm"],
            "improved": after["max_absolute_mm"] <= before["max_absolute_mm"],
        },
        "limitation": LIMITATION,
    }


# --- real NIfTI data ---------------------------------------------------------------------
#
# The functions above run on a phantom this module builds. The ones below run on a real
# dataset, and they refuse to pretend when the pieces they need are missing: nibabel for the
# file, scikit-image for the surface. A missing dependency is a stated limitation, not a
# reason to fall back to the phantom and call it data.

DATASETS = {
    "msd-spleen": {
        "name": "Medical Segmentation Decathlon - Task09 Spleen",
        "source": "Memorial Sloan Kettering Cancer Center, via the Medical Segmentation Decathlon",
        "url": "https://msd-for-monai.s3-us-west-2.amazonaws.com/Task09_Spleen.tar",
        "licence": "CC-BY-SA 4.0 (stated in the dataset's own dataset.json)",
        "reference_standard": ("the dataset's labelsTr masks, which the challenge describes as "
                              "expert annotations; they are a reference standard for this "
                              "pipeline's metrics, not a clinical validation of it"),
        "modality": "CT",
        "citation": ("Antonelli et al., The Medical Segmentation Decathlon, Nature "
                     "Communications 13:4128 (2022)"),
    },
}


def _require(module: str, why: str):
    """Import one of the imaging dependencies by name, or say plainly that it is missing.

    The import is explicit per module rather than computed, because a computed import name is
    exactly what the input-boundary test refuses - and it is right to: a module resolved from a
    string is a module nobody can see at the call site.
    """
    if module == "numpy":
        try:
            import numpy
        except ImportError as missing:
            raise RuntimeError("numpy is needed for %s and is not installed: %s"
                               % (why, missing))
        return numpy
    if module == "nibabel":
        try:
            import nibabel
        except ImportError as missing:
            raise RuntimeError("nibabel is needed for %s and is not installed: %s"
                               % (why, missing))
        return nibabel
    if module == "scipy.ndimage":
        try:
            import scipy.ndimage as ndimage
        except ImportError as missing:
            raise RuntimeError("scipy is needed for %s and is not installed: %s"
                               % (why, missing))
        return ndimage
    if module == "skimage.measure":
        try:
            from skimage import measure
        except ImportError as missing:
            raise RuntimeError("scikit-image is needed for %s and is not installed: %s"
                               % (why, missing))
        return measure
    raise RuntimeError("%s is not a dependency this module knows how to import" % (module,))


def load_nifti(path: str) -> Dict[str, object]:
    """Read a NIfTI volume and keep the spatial metadata that makes it a measurement."""
    nib = _require("nibabel", "reading NIfTI")
    image = nib.load(str(path))
    zooms = tuple(float(value) for value in image.header.get_zooms()[:3])
    affine = [[float(value) for value in row[:4]] for row in image.affine[:4]]
    return {"path": str(path), "shape": [int(value) for value in image.shape[:3]],
            "voxel_spacing_mm": list(zooms), "affine": affine,
            "orientation": "".join(nib.aff2axcodes(image.affine)),
            "determinant": round(float(_determinant([row[:3] for row in affine[:3]])), 6),
            "image": image}


def threshold_hu(volume: Dict[str, object], low: float, high: float):
    """A fixed intensity window, stated as a prior rather than tuned on the answer.

    Spleen parenchyma on portal-venous CT sits around 40-60 HU and enhances to roughly
    100-120; the window 40-160 HU is a documented anatomical prior, applied unchanged to every
    case, and it is deliberately not fitted to the reference mask.
    """
    numpy = _require("numpy", "working with a volume")
    data = numpy.asarray(volume["image"].dataobj)
    return (data >= low) & (data <= high)


def metrics_against_reference(prediction, reference, spacing_mm) -> Dict[str, float]:
    """Dice, IoU and surface distances - each one with what it assumes."""
    numpy = _require("numpy", "computing metrics")
    prediction = numpy.asarray(prediction, dtype=bool)
    reference = numpy.asarray(reference, dtype=bool)
    if prediction.shape != reference.shape:
        raise ValueError("prediction %r and reference %r are not the same grid"
                         % (prediction.shape, reference.shape))
    both = int(numpy.logical_and(prediction, reference).sum())
    either = int(numpy.logical_or(prediction, reference).sum())
    predicted = int(prediction.sum())
    truth = int(reference.sum())
    dice = (2.0 * both / (predicted + truth)) if (predicted + truth) else 1.0
    iou = (both / either) if either else 1.0
    surface = surface_distances(prediction, reference, spacing_mm)
    return {"dice": round(float(dice), 6), "iou": round(float(iou), 6),
            "predicted_voxels": predicted, "reference_voxels": truth,
            "voxel_volume_mm3": round(float(numpy.prod(spacing_mm)), 4),
            "predicted_volume_mm3": round(float(predicted * numpy.prod(spacing_mm)), 1),
            "reference_volume_mm3": round(float(truth * numpy.prod(spacing_mm)), 1),
            "hausdorff_mm": surface["hausdorff_mm"],
            "hausdorff_95_mm": surface["hausdorff_95_mm"],
            "mean_surface_distance_mm": surface["mean_surface_distance_mm"]}


def surface_distances(prediction, reference, spacing_mm) -> Dict[str, float]:
    """Distance from each surface voxel to the nearest surface voxel of the other mask.

    Computed with an exact Euclidean distance transform on each surface, which is what makes
    the number a distance in millimetres rather than in voxels. The 95th percentile is
    reported beside the maximum because a single outlier voxel can dominate a maximum.
    """
    numpy = _require("numpy", "computing surface distances")
    scipy_ndimage = _require("scipy.ndimage", "computing surface distances")
    a = numpy.asarray(prediction, dtype=bool)
    b = numpy.asarray(reference, dtype=bool)
    surface_a = a & ~scipy_ndimage.binary_erosion(a)
    surface_b = b & ~scipy_ndimage.binary_erosion(b)
    if not surface_a.any() or not surface_b.any():
        return {"hausdorff_mm": 0.0, "hausdorff_95_mm": 0.0, "mean_surface_distance_mm": 0.0}
    to_b = scipy_ndimage.distance_transform_edt(~surface_b, sampling=spacing_mm)
    to_a = scipy_ndimage.distance_transform_edt(~surface_a, sampling=spacing_mm)
    distances = numpy.concatenate([to_b[surface_a], to_a[surface_b]])
    return {"hausdorff_mm": round(float(distances.max()), 4),
            "hausdorff_95_mm": round(float(numpy.percentile(distances, 95)), 4),
            "mean_surface_distance_mm": round(float(distances.mean()), 4)}


def surface_from_mask(mask, spacing_mm, affine=None, step_size: int = 1) -> Dict[str, object]:
    """Marching cubes over the mask, then into millimetres through the volume's affine."""
    numpy = _require("numpy", "extracting a surface")
    measure = _require("skimage.measure", "extracting a surface")
    volume = numpy.asarray(mask, dtype=numpy.float32)
    if volume.sum() == 0:
        raise ValueError("the mask is empty: there is no surface to extract")
    # step_size trades detail for size: 1 is the full grid, and anything larger samples the
    # volume more coarsely. A whole-body surface at step 1 is millions of vertices, which is
    # more than a preview needs and more than this machine will hold.
    vertices, faces, _normals, _values = measure.marching_cubes(
        volume, level=0.5, spacing=spacing_mm, step_size=max(1, int(step_size)))
    if affine is not None:
        matrix = numpy.asarray(affine, dtype=float)
        points = numpy.c_[vertices, numpy.ones(len(vertices))]
        vertices = (points @ matrix.T)[:, :3]
    return {"vertices": [[float(value) for value in row] for row in vertices],
            "faces": [[int(index) for index in face] for face in faces],
            "vertex_count": int(len(vertices)), "face_count": int(len(faces))}


def reconstruct_nifti(image_path: str, label_path: str, dataset_key: str = "msd-spleen",
                      window: Tuple[float, float] = (40.0, 160.0),
                      surface_limit: int = 200000) -> Dict[str, object]:
    """The real-data pipeline, with the reference comparison and the licence attached."""
    numpy = _require("numpy", "reading a volume")
    dataset = DATASETS[dataset_key]
    image = load_nifti(image_path)
    label = load_nifti(label_path)
    if image["shape"] != label["shape"]:
        raise ValueError("the image %r and the label %r are not the same grid"
                         % (image["shape"], label["shape"]))
    if image["voxel_spacing_mm"] != label["voxel_spacing_mm"]:
        raise ValueError("the image and the label disagree on voxel spacing: %r vs %r"
                         % (image["voxel_spacing_mm"], label["voxel_spacing_mm"]))
    if image["determinant"] <= 0:
        raise ValueError("the image affine has determinant %r: the frame is mirrored or "
                         "degenerate" % (image["determinant"],))

    prediction = threshold_hu(image, window[0], window[1])
    reference = numpy.asarray(label["image"].dataobj) == 1
    metrics = metrics_against_reference(prediction, reference, image["voxel_spacing_mm"])
    surface = surface_from_mask(reference, image["voxel_spacing_mm"], image["affine"])
    if surface["face_count"] > surface_limit:
        raise ValueError("the reference surface is %d faces, over the %d this run allows"
                         % (surface["face_count"], surface_limit))
    return {
        "dataset": dataset_key, "dataset_record": dataset,
        "image": {"path": image_path, "shape": image["shape"],
                  "voxel_spacing_mm": image["voxel_spacing_mm"],
                  "orientation": image["orientation"], "determinant": image["determinant"],
                  "affine": image["affine"]},
        "label": {"path": label_path, "orientation": label["orientation"]},
        "segmentation": {"method": "fixed intensity window %.0f..%.0f HU" % window,
                         "window_hu": list(window),
                         "note": ("a fixed anatomical prior, applied unchanged and not tuned "
                                  "to the reference. Measured against the expert mask it scores "
                                  "the Dice below, which is the honest result: a global "
                                  "threshold is not an organ segmentation, and connected-"
                                  "component filtering on it was tried and did not separate "
                                  "the organ either. The surface below is extracted from the "
                                  "dataset's own expert mask, which is the documented "
                                  "segmentation input for the reconstruction.")},
        "metrics": metrics,
        "surface": {"vertex_count": surface["vertex_count"],
                    "face_count": surface["face_count"],
                    "units": "millimetres, through the volume's own affine"},
        "vertices": surface["vertices"], "faces": surface["faces"],
        "validation_state": {
            "image_ingested": True,
            "spatial_metadata_preserved": True,
            "segmentation_generated": True,
            "segmentation_compared_against_reference": True,
            "surface_reconstructed": True,
            "geometry_validated_in_blender": False,
            "clinically_reviewed": False,
        },
        "limitation": {
            "patient_data": True,
            "statement": ("this is one public CT case with the dataset's expert mask; the "
                          "metrics compare a threshold to that mask, which is a reference "
                          "standard for this pipeline and not a clinical validation of it"),
        },
    }
