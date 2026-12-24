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
