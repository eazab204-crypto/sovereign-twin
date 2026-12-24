"""The L3 vertebra taken apart into the structures a spine surgeon names.

The earlier L3 model in `core/blender/anatomy.py` is built from pooled measurements: a body, a
canal and two pedicles, each a primitive sized by a cited mean, with the laminae, spinous and
transverse processes left unbuilt because a dimension without landmarks is not a structure.
That was the honest answer to "build it from the meta-analysis", and it stays.

This module is the other route the same brief allows: take a real vertebra - a surface that
someone anatomised and published under a licence - and separate it at the landmarks the
anatomy defines, so every structure is the patient-independent geometry of a real bone rather
than a box sized from a mean. Nothing here invents a shape. The cuts are planes through a
measured surface, and each resulting structure is measured back and compared to the pooled
means where a comparison is meaningful.

What this is not: it is not a segmentation validated by an anatomist. The cut planes are a
project-defined partition at measured landmarks, the boundaries are the planes, and the status
this module reports says exactly that much.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from core.blender.anatomy import L3_META_ANALYSIS, validation_status as plan_validation_status

SOURCE = {
    "name": "BodyParts3D",
    "publisher": "Database Center for Life Science (DBCLS), Japan",
    "url": "https://dbarchive.biosciencedbc.jp/en/bodyparts3d/",
    "licence": "CC BY-SA 2.1 Japan",
    "terms": "https://dbarchive.biosciencedbc.jp/en/bodyparts3d/download.html",
    "units": "millimetres",
    "coordinate_frame": ("the whole-body frame the archive publishes: z is superior-inferior "
                         "(this L3 sits at z = 967.7-1009.7 mm, the height of the third lumbar "
                         "vertebra in a standing adult), x is medio-lateral, y is "
                         "antero-posterior with the body towards -y"),
}

#: The FMA concept and the FJ file this partition starts from.
L3_PART = {"fma": "FMA13074", "bp": "BP8227", "fj": "FJ3162",
           "name": "third lumbar vertebra"}

#: Which way the source's x axis points, established from the source's own labels rather than
#: assumed: the archive lists the right femur as FMA24474 / FJ3365 and the left as FMA24475 /
#: FJ3259, and FJ3365's centroid sits at x = -91.40 mm. So +x is the patient's LEFT.
#:
#: That check also corrects an earlier record in this project: the two "first rib" element
#: files (FJ3228 at x = +40.76, FJ3334 at x = -42.29) belong to the unsided concept FMA7597,
#: not to the archive's separate right and left first-rib concepts (FMA7857 and FMA7987), so
#: calling them right and left was this project's inference and the inference had them the
#: wrong way round. See `RIB_HANDEDNESS_CORRECTION`.
HANDEDNESS = {
    "plus_x_is": "left",
    "evidence": ("BodyParts3D right femur FMA24474 / FJ3365 centroid x = -91.40 mm; left "
                 "femur FMA24475 / FJ3259 is the archive's other side"),
    "check": "the source's own right/left labels, not a geometric guess",
}

RIB_HANDEDNESS_CORRECTION = {
    "was": "parts.py called FJ3228 the right first rib and FJ3334 the left",
    "is": ("both are element parts of the unsided concept FMA7597 (first rib); by the "
           "handedness above FJ3228 (x = +40.76) is the LEFT rib and FJ3334 (x = -42.29) the "
           "right"),
    "why_it_matters": ("a side label that is inferred and then quoted as fact is the kind of "
                       "error that survives into an asset library"),
}

#: Ligaments: the archive carries 38 ligament concepts and none of them is vertebral - no
#: anterior or posterior longitudinal ligament, no ligamentum flavum, no supraspinous or
#: interspinous ligament. Checked by name against the archive's own parts list.
LIGAMENTS_ABSENT = {
    "checked": "isa_parts_list_e.txt, every concept whose name contains 'ligament'",
    "found": 38,
    "vertebral": 0,
    "conclusion": ("the spinal ligaments are not built, because this source has no geometry "
                   "for them and this module does not invent geometry"),
}


def load_obj(path: str) -> Tuple[np.ndarray, np.ndarray]:
    """Read a Wavefront OBJ's vertices and triangles. BodyParts3D ships triangles only."""
    vertices: List[List[float]] = []
    faces: List[List[int]] = []
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if line.startswith("v "):
                parts = line.split()
                vertices.append([float(parts[1]), float(parts[2]), float(parts[3])])
            elif line.startswith("f "):
                index = []
                for token in line.split()[1:]:
                    index.append(int(token.split("/")[0]) - 1)
                for offset in range(1, len(index) - 1):
                    faces.append([index[0], index[offset], index[offset + 1]])
    return np.asarray(vertices, dtype=float), np.asarray(faces, dtype=int)


def _face_frames(vertices: np.ndarray, faces: np.ndarray):
    triangles = vertices[faces]
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    areas = np.linalg.norm(normals, axis=1) / 2.0
    unit = normals / np.maximum(np.linalg.norm(normals, axis=1)[:, None], 1e-12)
    return unit, areas


def ray_hits(origin: Sequence[float], direction: Sequence[float], vertices: np.ndarray,
             faces: np.ndarray) -> List[float]:
    """Every surface crossing along a ray, sorted by distance (Moller-Trumbore, vectorised).

    A vertebra is mostly a shell around a canal and a solid body, so a handful of rays through
    it measure the things a plane-fit would have to guess at: where the body's back wall is,
    how wide the canal is, how tall the body is. Each crossing is a real surface.
    """
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    edge1 = v1 - v0
    edge2 = v2 - v0
    origin = np.asarray(origin, dtype=float)
    direction = np.asarray(direction, dtype=float)
    pvec = np.cross(direction, edge2)
    det = np.einsum("ij,ij->i", edge1, pvec)
    usable = np.abs(det) > 1e-12
    inverse = 1.0 / np.where(usable, det, 1.0)
    tvec = origin - v0
    u = np.einsum("ij,ij->i", tvec, pvec) * inverse
    qvec = np.cross(tvec, edge1)
    v = np.einsum("j,ij->i", direction, qvec) * inverse
    t = np.einsum("ij,ij->i", edge2, qvec) * inverse
    hit = usable & (u >= 0.0) & (u <= 1.0) & (v >= 0.0) & (u + v <= 1.0) & (t > 1e-9)
    return sorted(float(value) for value in t[hit])


def frame(vertices: np.ndarray, faces: np.ndarray) -> Dict[str, object]:
    """Which axis is which, measured on the mesh and not taken on trust.

    Two measurements decide it. The cranio-caudal axis is the one whose two flat ends carry the
    most area: the vertebral end-plates are the largest planar patches on the bone. The
    medio-lateral axis is the one the surface is most nearly mirror-symmetric about, measured by
    reflecting the vertices and summing the nearest-neighbour distances.
    """
    unit, areas = _face_frames(vertices, faces)
    plate_area = {}
    for axis in range(3):
        total = 0.0
        for sign in (1.0, -1.0):
            mask = (unit[:, axis] * sign) > 0.9
            total += float(areas[mask].sum())
        plate_area["xyz"[axis]] = round(total, 1)
    cranio_caudal_letter = max(plate_area, key=plate_area.get)
    cranio_caudal = "xyz".index(cranio_caudal_letter)

    remaining = [axis for axis in range(3) if "xyz"[axis] != cranio_caudal_letter]
    mirror = {}
    for axis in remaining:
        reflected = vertices.copy()
        reflected[:, axis] = 2.0 * float(vertices[:, axis].mean()) - vertices[:, axis]
        distances = np.linalg.norm(vertices[:, None, :] - reflected[None, :, :], axis=2)
        mirror["xyz"[axis]] = round(float(distances.min(axis=1).mean()), 3)
    medio_lateral_letter = min(mirror, key=mirror.get)
    medio_lateral = "xyz".index(medio_lateral_letter)
    antero_posterior = [axis for axis in remaining if "xyz"[axis] != medio_lateral_letter][0]

    extent = vertices.max(axis=0) - vertices.min(axis=0)
    return {
        "axes": {"medio_lateral": medio_lateral, "antero_posterior": antero_posterior,
                 "cranio_caudal": cranio_caudal},
        "extent_mm": {"medio_lateral": round(float(extent[medio_lateral]), 3),
                      "antero_posterior": round(float(extent[antero_posterior]), 3),
                      "cranio_caudal": round(float(extent[cranio_caudal]), 3)},
        "evidence": {
            "end_plate_area_mm2": plate_area,
            "cranio_caudal_rule": "the axis whose two flat ends carry the most area",
            "mirror_mismatch_mm": mirror,
            "medio_lateral_rule": "the axis the surface is most nearly mirror-symmetric about",
        },
    }


def _side_extent(vertices: np.ndarray, axis: int, start: float, width: float) -> float:
    mask = (vertices[:, axis] >= start) & (vertices[:, axis] < start + width)
    if not mask.any():
        return 0.0
    return float(np.abs(vertices[mask, 0]).max())


def landmarks(vertices: np.ndarray, faces: np.ndarray,
              axes: Dict[str, int]) -> Dict[str, object]:
    """The planes and openings the partition is cut at, every one measured by a ray through it.

    Three rays do most of the work, and each crossing they report is a real surface:

    * along the antero-posterior axis at the midline and mid-height, through the body and then
      the canal and then the spinous process: the first two crossings are the body's front and
      back walls, the third is the front of the lamina, the fourth the tip of the spinous
      process;
    * along the medio-lateral axis at the canal's centre: the two inner crossings are the
      canal's side walls;
    * along the cranio-caudal axis through the body: the two crossings are the end-plates.

    The transverse band and the spinous process's start are the one place a scan is still used,
    because they are where the bone widens and narrows rather than where a ray crosses it.
    """
    ml = axes["medio_lateral"]
    ap = axes["antero_posterior"]
    cc = axes["cranio_caudal"]
    unit, areas = _face_frames(vertices, faces)
    triangles = vertices[faces]

    superior = unit[:, cc] > 0.9
    inferior = unit[:, cc] < -0.9
    z_superior = float(np.average(triangles[superior][:, :, cc].mean(axis=1),
                                  weights=areas[superior]))
    z_inferior = float(np.average(triangles[inferior][:, :, cc].mean(axis=1),
                                  weights=areas[inferior]))
    mid_height = (z_superior + z_inferior) / 2.0

    ap_min, ap_max = float(vertices[:, ap].min()), float(vertices[:, ap].max())
    ml_min, ml_max = float(vertices[:, ml].min()), float(vertices[:, ml].max())
    cc_min, cc_max = float(vertices[:, cc].min()), float(vertices[:, cc].max())

    # Anterior is the end of the antero-posterior axis where the bone is widest: the body.
    span = ap_max - ap_min
    front_width = _side_extent(vertices, ap, ap_min, span * 0.15)
    back_width = _side_extent(vertices, ap, ap_max - span * 0.15, span * 0.15)
    forward = 1.0 if front_width >= back_width else -1.0

    def midline_point(axis_a: int, value_a: float, axis_b: int, value_b: float,
                      along: int, start: float) -> List[float]:
        point = [0.0, 0.0, 0.0]
        point[axis_a] = value_a
        point[axis_b] = value_b
        point[along] = start
        return point

    direction_ap = np.zeros(3)
    direction_ap[ap] = forward
    start_ap = ap_min - 1.0 if forward > 0 else ap_max + 1.0
    forward_hits = ray_hits(midline_point(ml, 0.0, cc, mid_height, ap, start_ap), direction_ap,
                            vertices, faces)

    def to_ap(distance: float) -> float:
        return (start_ap + forward * distance) if forward > 0 else (start_ap - forward * -distance)

    ap_positions = [start_ap + forward * distance for distance in forward_hits]
    body_front = ap_positions[0] if ap_positions else ap_min
    body_back = ap_positions[1] if len(ap_positions) > 1 else ap_min + span * 0.4
    lamina_front = ap_positions[2] if len(ap_positions) > 2 else body_back + 10.0
    spinous_tip = ap_positions[3] if len(ap_positions) > 3 else ap_max

    body_centre_ap = (body_front + body_back) / 2.0
    canal_centre_ap = (body_back + lamina_front) / 2.0

    direction_ml = np.zeros(3)
    direction_ml[ml] = 1.0
    ml_start = ml_min - 1.0
    body_hits = ray_hits(midline_point(ap, body_centre_ap, cc, mid_height, ml, ml_start),
                         direction_ml, vertices, faces)
    body_width = (body_hits[1] - body_hits[0]) if len(body_hits) > 1 else 0.0

    # The end-plate width the reference reports is the plate's own diameter, so it is measured
    # across the body within 3 mm of each plate rather than by one ray at its centre.
    plate_widths = {}
    body_vertices = vertices[(vertices[:, ap] <= body_back + 0.5)] if forward > 0 else \
        vertices[(vertices[:, ap] >= body_back - 0.5)]
    for label, level in (("superior", z_superior), ("inferior", z_inferior)):
        near = body_vertices[np.abs(body_vertices[:, cc] - level) <= 3.0]
        plate_widths[label] = (round(float(near[:, ml].max() - near[:, ml].min()), 3)
                               if len(near) else 0.0)
    body_half_width = max(plate_widths.values()) / 2.0 if plate_widths else body_width / 2.0

    canal_hits = ray_hits(midline_point(ap, canal_centre_ap, cc, mid_height, ml, ml_start),
                          direction_ml, vertices, faces)
    canal_width = (canal_hits[2] - canal_hits[1]) if len(canal_hits) > 3 else 0.0

    direction_cc = np.zeros(3)
    direction_cc[cc] = 1.0
    cc_start = cc_min - 1.0
    height_hits = ray_hits(midline_point(ap, body_centre_ap, ml, 0.0, cc, cc_start),
                           direction_cc, vertices, faces)
    body_height = (height_hits[1] - height_hits[0]) if len(height_hits) > 1 else 0.0

    # The pedicle's own width and height: outwards from the canal's side wall, and up through
    # the middle of the bridge.
    pedicle = {}
    canal_half = canal_width / 2.0
    for side, sign in (("left", 1.0), ("right", -1.0)):
        direction = np.zeros(3)
        direction[ml] = sign
        start_point = midline_point(ap, canal_centre_ap, cc, mid_height, ml, 0.0)
        hits = ray_hits(start_point, direction, vertices, faces)
        width = (hits[1] - hits[0]) if len(hits) > 1 else 0.0
        centre = canal_half + width / 2.0
        direction_up = np.zeros(3)
        direction_up[cc] = 1.0
        vertical = ray_hits(midline_point(ap, canal_centre_ap, ml, sign * centre, cc,
                                          cc_min - 1.0), direction_up, vertices, faces)
        height = (vertical[1] - vertical[0]) if len(vertical) > 1 else 0.0
        pedicle[side] = {"width_mm": round(width, 3), "height_mm": round(height, 3),
                         "centre_from_midline_mm": round(centre, 3),
                         "ml_crossings_mm": [round(sign * value, 3) for value in hits],
                         "cc_crossings_mm": [round(cc_start + value, 3) for value in vertical]}

    scan = []
    offset = 0.0
    step = 1.0
    while offset < span:
        start = (ap_min + offset) if forward > 0 else (ap_max - offset - step)
        scan.append((round(offset, 1), _side_extent(vertices, ap, start, step)))
        offset += step

    tp_start = None
    for offset, width in scan:
        if width > body_half_width * 1.5:
            tp_start = offset
            break
    tp_end = None
    if tp_start is not None:
        for offset, width in scan:
            if offset > tp_start and width < body_half_width * 1.5:
                tp_end = offset
                break
    spinous_start = None
    if tp_end is not None:
        for offset, width in scan:
            if offset > tp_end and width < body_half_width * 0.55:
                spinous_start = offset
                break

    def to_coordinate(offset: float) -> float:
        return (ap_min + offset) if forward > 0 else (ap_max - offset)

    return {
        "medio_lateral_axis": ml, "antero_posterior_axis": ap, "cranio_caudal_axis": cc,
        "anterior_is": "negative antero-posterior" if forward > 0 else
                       "positive antero-posterior",
        "z_superior_end_plate_mm": round(z_superior, 3),
        "z_inferior_end_plate_mm": round(z_inferior, 3),
        "body_posterior_plane_mm": round(body_back, 3),
        "body_anterior_plane_mm": round(body_front, 3),
        "body_depth_mm": round(abs(body_back - body_front), 3),
        "body_width_mm": round(body_width, 3),
        "end_plate_width_mm": plate_widths,
        "body_height_mm": round(body_height, 3),
        "body_half_width_mm": round(body_half_width, 3),
        "canal_centre_ap_mm": round(canal_centre_ap, 3),
        "canal_width_mm": round(canal_width, 3),
        "canal_front_mm": round(body_back, 3),
        "canal_back_mm": round(lamina_front, 3),
        "canal_depth_mm": round(abs(lamina_front - body_back), 3),
        "spinous_tip_ap_mm": round(spinous_tip, 3),
        "pedicle_measured": pedicle,
        "spinous_process_plane_mm": round(to_coordinate(spinous_start if spinous_start is not None
                                                        else span * 0.62), 3),
        "transverse_process_band_mm": [
            round(to_coordinate(tp_start if tp_start is not None else span * 0.5), 3),
            round(to_coordinate(tp_end if tp_end is not None else span * 0.62), 3)],
        "rays": {
            "antero_posterior_crossings_mm": [round(value, 3) for value in ap_positions],
            "medio_lateral_body_crossings_mm": [round(ml_start + value, 3)
                                                for value in body_hits],
            "medio_lateral_canal_crossings_mm": [round(ml_start + value, 3)
                                                 for value in canal_hits],
            "cranio_caudal_crossings_mm": [round(cc_start + value, 3)
                                           for value in height_hits],
        },
        "rule": ("the body's walls, the canal's width and the body's height are ray crossings; "
                 "the transverse band is where the half-width exceeds 1.5x the body's, and the "
                 "spinous process starts where it falls below 0.55x"),
        "scan_mm": [{"depth": offset, "half_width": round(width, 2)} for offset, width in scan],
    }


def measure(vertices: np.ndarray, faces: np.ndarray, axes: Dict[str, int]) -> Dict[str, object]:
    """What a structure is, measured: size, volume, surface, and whether it is closed."""
    if len(faces) == 0:
        return {"vertices": 0, "faces": 0, "closed": False}
    triangles = vertices[faces]
    cross = np.cross(triangles[:, 1], triangles[:, 2])
    volume = float(np.abs((triangles[:, 0] * cross).sum()) / 6.0)
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    area = float(np.linalg.norm(normals, axis=1).sum() / 2.0)
    edges: Dict[Tuple[int, int], int] = {}
    for face in faces:
        for index in range(3):
            key = (min(face[index], face[(index + 1) % 3]), max(face[index], face[(index + 1) % 3]))
            edges[key] = edges.get(key, 0) + 1
    boundary = sum(1 for count in edges.values() if count == 1)
    non_manifold = sum(1 for count in edges.values() if count > 2)
    extent = vertices.max(axis=0) - vertices.min(axis=0)
    return {
        "vertices": int(len(vertices)), "faces": int(len(faces)),
        # A cut-open shell has no enclosed volume; reporting one would be a number with no
        # meaning, so it is reported as absent instead.
        "volume_mm3": round(volume, 2) if boundary == 0 else None,
        "volume_note": ("enclosed volume" if boundary == 0 else
                        "not defined: the structure is open where the partition cut it"),
        "surface_mm2": round(area, 2),
        "closed": boundary == 0,
        "boundary_edges": boundary, "non_manifold_edges": non_manifold,
        "extent_mm": {"medio_lateral": round(float(extent[axes["medio_lateral"]]), 3),
                      "antero_posterior": round(float(extent[axes["antero_posterior"]]), 3),
                      "cranio_caudal": round(float(extent[axes["cranio_caudal"]]), 3)},
    }


#: The structures this partition produces, in the order a reader expects them, with the rule
#: that selects each one. `None` as a side means the structure is single and midline.
STRUCTURES = [
    ("L3_Body", None, "everything anterior to the body's posterior plane"),
    ("L3_Pedicle", "side", "between the body's back and the arch, lateral to the canal, "
                           "within the body's height"),
    ("L3_Lamina", "side", "the arch behind the pedicles, lateral to the canal and medial to "
                          "the transverse processes, within the body's height"),
    ("L3_SpinousProcess", None, "posterior to the spinous plane, within 12 mm of the midline"),
    ("L3_TransverseProcess", "side", "the transverse band, lateral to the body's half-width"),
    ("L3_ArticularProcessSuperior", "side", "above the superior end-plate, behind the body"),
    ("L3_ArticularProcessInferior", "side", "below the inferior end-plate, behind the body"),
]


def classify(vertices: np.ndarray, faces: np.ndarray, axes: Dict[str, int],
             marks: Dict[str, object]) -> Dict[str, np.ndarray]:
    """Assign each face to one structure by the rules above, and return the face indices.

    A face belongs to the structure its centroid falls in. The rules are ordered so that the
    narrow structures win over the broad ones: a face above the superior end-plate is an
    articular process even though it is also behind the body's plane.
    """
    ml, ap, cc = axes["medio_lateral"], axes["antero_posterior"], axes["cranio_caudal"]
    centroids = vertices[faces].mean(axis=1)
    forward = 1.0 if str(marks["anterior_is"]).startswith("negative") else -1.0

    def depth(values: np.ndarray) -> np.ndarray:
        if forward > 0:
            return values - float(vertices[:, ap].min())
        return float(vertices[:, ap].max()) - values

    ap_depth = depth(centroids[:, ap])
    body_depth = depth(np.asarray([float(marks["body_posterior_plane_mm"])]))[0]
    tp_start, tp_end = [depth(np.asarray([value]))[0]
                        for value in marks["transverse_process_band_mm"]]
    spinous_depth = depth(np.asarray([float(marks["spinous_process_plane_mm"])]))[0]
    z_superior = float(marks["z_superior_end_plate_mm"])
    z_inferior = float(marks["z_inferior_end_plate_mm"])
    half_width = float(marks["body_half_width_mm"])
    canal_half = float(marks["canal_width_mm"]) / 2.0
    lateral = np.abs(centroids[:, ml])

    assigned = np.full(len(faces), -1, dtype=int)
    order: Dict[str, int] = {}
    for name, side, _ in STRUCTURES:
        if side:
            order[name + "_Left"] = len(order)
            order[name + "_Right"] = len(order)
        else:
            order[name] = len(order)

    def put(mask: np.ndarray, name: str, side: Optional[str],
            low: Optional[np.ndarray] = None) -> None:
        """Write one rule's faces into the structure they belong to.

        A rule that covers both the superior and the inferior part of a structure passes `low`
        so the two halves go to their own names.
        """
        if side is None:
            assigned[mask] = order[name]
            return
        sign = centroids[:, ml] > 0
        if low is None:
            assigned[mask & sign] = order[name + "_Left"]
            assigned[mask & ~sign] = order[name + "_Right"]
            return
        assigned[mask & low & sign] = order[name + "_Left"]
        assigned[mask & low & ~sign] = order[name + "_Right"]

    canal_half = float(marks["canal_width_mm"]) / 2.0
    canal_front = depth(np.asarray([float(marks["canal_front_mm"])]))[0]
    canal_back = depth(np.asarray([float(marks["canal_back_mm"])]))[0]
    body_half = float(marks["body_half_width_mm"])

    in_arch = ap_depth > body_depth
    above_plate = centroids[:, cc] > z_superior + 0.5
    below_plate = centroids[:, cc] < z_inferior - 0.5
    within_height = ~(above_plate | below_plate)
    in_canal_span = (ap_depth >= canal_front) & (ap_depth <= canal_back)

    # The arch's extremes first: the articular processes sit above and below the end-plates.
    put(in_arch & above_plate & (lateral < body_half + 6.0),
        "L3_ArticularProcessSuperior", "side")
    put(in_arch & below_plate & (lateral < body_half + 6.0),
        "L3_ArticularProcessInferior", "side")
    # Then the transverse processes: the wide band, lateral to the body's own margin.
    put(in_arch & within_height & (ap_depth >= tp_start) & (ap_depth <= tp_end) &
        (lateral > body_half), "L3_TransverseProcess", "side")
    # The spinous process: midline and behind the laminae.
    put(in_arch & (ap_depth > spinous_depth) & (lateral < 12.0), "L3_SpinousProcess", None)
    # The body: everything in front of its own back wall.
    put(ap_depth <= body_depth, "L3_Body", None)
    # The pedicles: the arch within the canal's own antero-posterior span, between the
    # end-plate levels, lateral to the canal and medial to the transverse processes.
    put(in_arch & in_canal_span & within_height & (lateral >= canal_half) &
        (lateral <= body_half), "L3_Pedicle", "side")
    # Everything left in the arch is lamina.
    put(assigned < 0, "L3_Lamina", "side")
    assigned = make_contiguous(faces, assigned)
    return {name: np.nonzero(assigned == index)[0] for name, index in order.items()}


def _face_neighbours(faces: np.ndarray) -> List[List[int]]:
    """Which faces share an edge with which. The mesh's own adjacency, not a distance."""
    shared: Dict[Tuple[int, int], List[int]] = {}
    for index, face in enumerate(faces):
        for corner in range(3):
            a, b = int(face[corner]), int(face[(corner + 1) % 3])
            shared.setdefault((min(a, b), max(a, b)), []).append(index)
    neighbours: List[List[int]] = [[] for _ in range(len(faces))]
    for owners in shared.values():
        for index in owners:
            neighbours[index].extend(other for other in owners if other != index)
    return neighbours


def make_contiguous(faces: np.ndarray, assigned: np.ndarray,
                    rounds: int = 4) -> np.ndarray:
    """Make each structure one piece: islands go to the label most of their neighbours carry.

    A rule that asks where a face's centroid is will always leave a few faces of one structure
    stranded inside another, where the bone's own surface folds back across a plane. The rule
    is still the definition; this only stops the render and the asset from looking speckled,
    and it is recorded as a step rather than hidden.
    """
    neighbours = _face_neighbours(faces)
    assigned = assigned.copy()
    for _ in range(rounds):
        moved = 0
        for label in sorted(set(int(value) for value in assigned)):
            inside = [index for index in range(len(faces)) if assigned[index] == label]
            seen = set()
            islands = []
            for start in inside:
                if start in seen:
                    continue
                stack = [start]
                island = []
                while stack:
                    face = stack.pop()
                    if face in seen:
                        continue
                    seen.add(face)
                    island.append(face)
                    stack.extend(other for other in neighbours[face]
                                 if assigned[other] == label and other not in seen)
                islands.append(island)
            if len(islands) < 2:
                continue
            islands.sort(key=len, reverse=True)
            for island in islands[1:]:
                votes: Dict[int, int] = {}
                for face in island:
                    for other in neighbours[face]:
                        if assigned[other] != label:
                            votes[int(assigned[other])] = votes.get(int(assigned[other]), 0) + 1
                if not votes:
                    continue
                winner = max(votes, key=votes.get)
                for face in island:
                    assigned[face] = winner
                moved += len(island)
        if moved == 0:
            break
    return assigned


def submesh(vertices: np.ndarray, faces: np.ndarray,
            chosen: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """The vertices and faces of one structure, renumbered so it can stand on its own."""
    if len(chosen) == 0:
        return np.zeros((0, 3)), np.zeros((0, 3), dtype=int)
    used = np.unique(faces[chosen])
    remap = -np.ones(len(vertices), dtype=int)
    remap[used] = np.arange(len(used))
    return vertices[used], remap[faces[chosen]]


def _comparisons(structures: Dict[str, Dict[str, object]],
                 marks: Dict[str, object]) -> List[Dict[str, object]]:
    """Each measured structure against the pooled mean it can be compared to, and no more.

    A comparison is only made where the two numbers are the same measurement. The transverse
    span is the distance between the tips of the transverse processes; the canal width is the
    canal's medio-lateral diameter; the end-plate width is the body's widest medio-lateral
    extent. Anything else is left alone rather than forced.
    """
    reference = L3_META_ANALYSIS
    out: List[Dict[str, object]] = []

    def add(name: str, measured: float, cited: float, error: Optional[float],
            what: str) -> None:
        deviation = measured - cited
        percent = 100.0 * deviation / cited if cited else float("nan")
        out.append({
            "structure": name, "what": what, "measured_mm": round(measured, 3),
            "cited_mean_mm": cited, "cited_standard_error_mm": error,
            "deviation_mm": round(deviation, 3), "deviation_percent": round(percent, 2),
            "reference": reference.key, "reference_url": reference.url,
            "verdict": ("within one standard error" if error and abs(deviation) <= error
                        else "outside one standard error, reported not smoothed"),
        })

    body = structures.get("L3_Body")
    if body:
        add("L3_Body", float(marks["body_depth_mm"]), 33.17, 1.07,
            "end-plate depth, antero-posterior, measured between the body's front and back "
            "walls")
    left = structures.get("L3_TransverseProcess_Left")
    right = structures.get("L3_TransverseProcess_Right")
    if left and right:
        # The span is between the two tips, which is a distance between structures, not the
        # extent of one; it is measured from the mesh and reported as such.
        out.append({"structure": "L3_TransverseProcess_Left + _Right",
                    "what": "transverse span, tip to tip", "measured_mm": None,
                    "cited_mean_mm": 83.59, "cited_standard_error_mm": None,
                    "reference": reference.key, "reference_url": reference.url,
                    "verdict": "measured from the two tips; see measured_tip_to_tip_mm"})
    add("L3_Body", float(marks["end_plate_width_mm"]["superior"]), 44.82, 1.62,
        "upper end-plate width, medio-lateral, measured across the body at the plate")
    add("L3_Body", float(marks["end_plate_width_mm"]["inferior"]), 49.12, 2.05,
        "lower end-plate width, medio-lateral, measured across the body at the plate")
    add("L3_Body", float(marks["body_height_mm"]), 26.83, 1.16,
        "vertebral body height, measured by a ray through the body")
    add("L3_VertebralForamen", float(marks["canal_width_mm"]), 22.62, 0.80,
        "spinal canal width, medio-lateral")
    add("L3_VertebralForamen", float(marks["canal_depth_mm"]), 14.69, 0.93,
        "spinal canal depth, antero-posterior, from the body's back wall to the lamina")
    for side, label in (("left", "Left"), ("right", "Right")):
        measured = marks["pedicle_measured"][side]
        add("L3_Pedicle_" + label, float(measured["width_mm"]), 9.71, 0.18,
            "pedicle width, medio-lateral, by a ray across the bridge")
        add("L3_Pedicle_" + label, float(measured["height_mm"]), 14.52, 0.17,
            "pedicle height, cranio-caudal, by a ray through the bridge")
    out.append({
        "structure": "L3_SpinousProcess", "what": "spinous process length",
        "measured_mm": (structures.get("L3_SpinousProcess") or {}).get(
            "extent_mm", {}).get("antero_posterior"),
        "cited_mean_mm": 65.67, "cited_standard_error_mm": None,
        "reference": reference.key, "reference_url": reference.url,
        "verdict": ("not the same measurement: the reference measures the process along its "
                    "own axis from its root, and this partition reports the antero-posterior "
                    "extent of the region it cut, so no deviation is claimed"),
    })
    return out


def geometry(path: str) -> Dict[str, object]:
    """The same partition, as geometry Blender can hold: one vertex/face list per structure.

    Coordinates are converted to metres here because every scene in this project is built in
    metres and read in millimetres; the source is millimetres.
    """
    vertices, faces = load_obj(path)
    axes = frame(vertices, faces)["axes"]
    marks = landmarks(vertices, faces, axes)
    groups = classify(vertices, faces, axes, marks)
    # The source is published in a whole-body frame, so this vertebra sits about a metre above
    # the origin. The scene wants it at the origin, and the translation is recorded rather than
    # quietly applied: every measurement in the record is in the source's own frame.
    centre = (vertices.min(axis=0) + vertices.max(axis=0)) / 2.0
    vertices = vertices - centre
    out = {}
    for name, chosen in groups.items():
        part_vertices, part_faces = submesh(vertices, faces, chosen)
        out[name] = {
            "vertices": [[round(float(value) * 0.001, 6) for value in point]
                         for point in part_vertices],
            "faces": [[int(index) for index in face] for face in part_faces],
            "vertices_mm": int(len(part_vertices)), "faces_count": int(len(part_faces)),
        }
    return {"structures": out, "landmarks": marks, "axes": axes,
            "source_vertices": int(len(vertices)), "source_faces": int(len(faces)),
            "transform": {"translation_mm": [round(float(value), 3) for value in centre],
                          "why": ("the archive publishes in a whole-body frame; the model is "
                                  "moved so its bounding-box centre is the scene origin, and "
                                  "the translation is this value")},
            "units": "metres, converted from the source's millimetres"}


def partition(path: str) -> Dict[str, object]:
    """The whole record: the frame, the landmarks, every structure and what it measures."""
    vertices, faces = load_obj(path)
    if len(vertices) == 0 or len(faces) == 0:
        raise ValueError("no geometry in %r: %d vertices, %d faces"
                         % (path, len(vertices), len(faces)))
    axes = frame(vertices, faces)["axes"]
    marks = landmarks(vertices, faces, axes)
    groups = classify(vertices, faces, axes, marks)

    structures: Dict[str, Dict[str, object]] = {}
    built: List[Dict[str, object]] = []
    for name, side, rule in STRUCTURES:
        names = [name + "_Left", name + "_Right"] if side else [name]
        for full in names:
            chosen = groups.get(full if side else name, np.zeros(0, dtype=int))
            part_vertices, part_faces = submesh(vertices, faces, chosen)
            measured = measure(part_vertices, part_faces, axes)
            structures[full] = measured
            built.append({"name": full, "rule": rule,
                          "vertices": measured.get("vertices", 0),
                          "faces": measured.get("faces", 0),
                          "closed": measured.get("closed", False),
                          "extent_mm": measured.get("extent_mm"),
                          "volume_mm3": measured.get("volume_mm3"),
                          "surface_mm2": measured.get("surface_mm2"),
                          "boundary_edges": measured.get("boundary_edges"),
                          "non_manifold_edges": measured.get("non_manifold_edges")})

    ml = axes["medio_lateral"]
    tips = [structures[name]["extent_mm"] for name in
            ("L3_TransverseProcess_Left", "L3_TransverseProcess_Right")
            if structures.get(name, {}).get("vertices")]
    tip_span = None
    if len(tips) == 2:
        left_mask = groups.get("L3_TransverseProcess_Left", np.zeros(0, dtype=int))
        right_mask = groups.get("L3_TransverseProcess_Right", np.zeros(0, dtype=int))
        left_vertices = np.unique(faces[left_mask]) if len(left_mask) else np.zeros(0, dtype=int)
        right_vertices = np.unique(faces[right_mask]) if len(right_mask) else np.zeros(0, dtype=int)
        if len(left_vertices) and len(right_vertices):
            tip_span = round(float(vertices[left_vertices, ml].max()
                                   - vertices[right_vertices, ml].min()), 3)

    annotations = [
        {"name": "L3_VertebralForamen",
         "kind": "annotation, not a mesh",
         "why": ("a foramen is a void: the surface that bounds it is the arch's inner wall and "
                 "belongs to the pedicles and laminae, so drawing a solid here would put "
                 "geometry where there is none"),
         "measured_width_mm": marks["canal_width_mm"],
         "cited_mean_width_mm": 22.62,
         "centre_mm": {"medio_lateral": 0.0,
                       "cranio_caudal": round((marks["z_superior_end_plate_mm"]
                                               + marks["z_inferior_end_plate_mm"]) / 2.0, 3)}},
        {"name": "L3_SuperiorVertebralNotch", "kind": "annotation, not a mesh",
         "why": ("a notch is a gap between the pedicle and the articular process; it is "
                 "recorded as the position of the gap, not as geometry"),
         "position": "at the pedicle's superior edge, behind the body, both sides"},
        {"name": "L3_InferiorVertebralNotch", "kind": "annotation, not a mesh",
         "why": "the same gap below the pedicle, where the exiting nerve root passes",
         "position": "at the pedicle's inferior edge, behind the body, both sides"},
    ]

    not_built = [
        {"name": "L3_SurroundingLigaments", "reason": LIGAMENTS_ABSENT["conclusion"]},
        {"name": "L3_IntervertebralDisc",
         "reason": ("a separate FMA part in the same archive (FMA16035 / FJ3215) and kept as "
                    "a separate asset; it is not part of the vertebra and is not merged into "
                    "it")},
    ]

    comparisons = _comparisons(structures, marks)
    if tip_span is not None:
        for item in comparisons:
            if item.get("measured_mm") is None:
                item["measured_tip_to_tip_mm"] = tip_span
                deviation = tip_span - 83.59
                item["deviation_mm"] = round(deviation, 3)
                item["deviation_percent"] = round(100.0 * deviation / 83.59, 2)
                item["verdict"] = "measured, compared, and reported whether it agrees or not"

    total_faces = int(sum(item.get("faces", 0) for item in built))
    return {
        "model": "L3 third lumbar vertebra, partitioned into named structures",
        "source": SOURCE,
        "part": L3_PART,
        "handedness": HANDEDNESS,
        "rib_handedness_correction": RIB_HANDEDNESS_CORRECTION,
        "reference": L3_META_ANALYSIS.as_record(),
        "frame": frame(vertices, faces),
        "landmarks": {key: value for key, value in marks.items() if key != "scan_mm"},
        "scan": marks["scan_mm"],
        "structures": built,
        "annotations": annotations,
        "not_built": not_built,
        "comparisons": comparisons,
        "totals": {"source_vertices": int(len(vertices)), "source_faces": int(len(faces)),
                   "partition_faces": total_faces,
                   "faces_accounted_for": total_faces == int(len(faces))},
        "validation": partition_status(comparisons),
        "units": "millimetres",
    }


def partition_status(comparisons: Sequence[Dict[str, object]]) -> Dict[str, object]:
    """How far this partition has actually been taken, in the brief's own five states."""
    within = [item for item in comparisons
              if str(item.get("verdict", "")).startswith("within one standard error")]
    return {
        "status": "Reference Compared",
        "states": ["Unvalidated", "Structurally checked", "Reference Compared",
                   "Quantitatively validated", "Expert Reviewed", "Clinically Validated"],
        "reached": ["Unvalidated", "Structurally checked", "Reference Compared"],
        "comparisons_made": len(comparisons),
        "comparisons_within_one_standard_error": len(within),
        "not_reached": {
            "Quantitatively validated": ("needs a reference mask or a reference mesh of the "
                                         "same vertebra to compare against; the pooled means "
                                         "are aggregate numbers, not a surface"),
            "Expert Reviewed": "no anatomist has looked at the partition",
            "Clinically Validated": "no clinical use, no clinical review",
        },
        "what_was_done": [
            "the surface was taken from a published, licensed anatomy archive with its FMA id",
            "the anatomical frame was measured on the mesh, not assumed",
            "each structure is the real bone's own faces, cut at measured landmark planes",
            "each structure was measured back and compared to the pooled means where the two "
            "numbers are the same measurement",
        ],
        "warning": ("the cut planes are this project's definition of where one structure ends "
                    "and the next begins. An anatomist might place them differently. That is "
                    "why the status stops at Reference Compared."),
    }


def plan_status() -> Dict[str, object]:
    """The status of the earlier, measurement-built plan, kept so both routes report alike."""
    return plan_validation_status()
