"""Cycle 1 of the doctor-guided test, applied to the model that already exists.

This does not rebuild the kidney. It opens the saved scene, edits the geometry that is there, adds
the structures that were missing, and checks the result before it is rendered. Everything it
changes is recorded in docs/KIDNEY_TEST3_CYCLES.md.

Runs inside Blender: blender -b assets/kidney_synthetic/synthetic.blend -P scripts/kidney_cycle_edit.py
"""
import json
import math
import os
import sys

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

# Loaded by path: importing the package would pull in the rest of the project, which Blender's
# python does not have the dependencies for.
import importlib.util
_spec = importlib.util.spec_from_file_location(
    "kidney_duct", "/home/sandbox/work/sovereign-twin/core/blender/kidney_duct.py")
kidney_duct = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(kidney_duct)

SCENE = "/home/sandbox/work/sovereign-twin/assets/kidney_synthetic/synthetic.blend"
REPORT = "/tmp/kidney4/cycle1.json"
os.makedirs("/tmp/kidney4", exist_ok=True)

# The hilum's centre in the final frame: the measured hilum height subtracted from the upper pole.
HILUM = {"Right": (108.5, 6.6), "Left": (111.3, 2.6)}
DEEPEN_MM = 4.0        # how much the hollow is pushed laterally at its centre
DEEPEN_RADIUS_MM = 20.0  # how far that push reaches; the poles are well outside it

report = {"hilum_edit": {"amount_mm": DEEPEN_MM, "radius_mm": DEEPEN_RADIUS_MM}, "objects": {}}

# Idempotent: running this twice must not leave two pelvises and a hilum pushed twice.
for stale in [o.name for o in bpy.data.objects
              if o.name.startswith("Renal_Pelvis") or o.name.startswith("Ureter")]:
    bpy.data.objects.remove(bpy.data.objects[stale], do_unlink=True)

# --- 1. the hilum, deepened on the geometry that is already there -----------------------------
for name, (length, hilum_z) in HILUM.items():
    obj = bpy.data.objects["Kidney_%s" % name]
    mesh = obj.data
    centre = Vector((-15.0 / 1000.0, 0.0, hilum_z / 1000.0))
    moved = 0
    largest = 0.0
    for vertex in mesh.vertices:
        distance = (vertex.co - centre).length * 1000.0
        if distance > DEEPEN_RADIUS_MM:
            continue
        # Smoothstep, not a Gaussian: a Gaussian's slope does not reach zero at its edge, and the
        # step in slope showed up as a crease round the hollow in the first render.
        normalised = min(1.0, distance / DEEPEN_RADIUS_MM)
        falloff = (1.0 - normalised ** 2) ** 2
        # Push laterally: the hollow gets deeper, the poles do not move.
        offset = (DEEPEN_MM / 1000.0) * falloff
        vertex.co.x += offset
        moved += 1
        largest = max(largest, offset * 1000.0)
    mesh.update()
    report["hilum_edit"][name] = {"vertices_moved": moved, "largest_offset_mm": round(largest, 3)}

# --- 2. the structures that were missing ------------------------------------------------------
material = bpy.data.materials.get("Kidney_Surface")
duct_material = bpy.data.materials.new("Duct_Surface")
duct_material.use_nodes = True
bsdf = duct_material.node_tree.nodes.get("Principled BSDF")
if bsdf is not None:
    bsdf.inputs["Base Color"].default_value = (0.80, 0.62, 0.50, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.45

collection = bpy.data.collections.get("Kidney")
for name, (length, hilum_z) in HILUM.items():
    built = kidney_duct.pelvis_and_ureter(name.lower(), length, hilum_z)
    vertices = built["vertices"] / 1000.0
    for part, keep in (("Renal_Pelvis_%s" % name, built["radii"] > 3.0),
                       ("Ureter_%s" % name, None)):
        if part.startswith("Renal_Pelvis"):
            # The pelvis is the first stretch of the same swept path, cut where it narrows.
            end = int(np.searchsorted(built["travelled"], 32.0))
            start = 0
            sub_path = built["path"][start:end + 1]
            sub_radii = built["radii"][start:end + 1]
            sub_vertices, sub_faces = kidney_duct.tube(sub_path, sub_radii)
            sub_vertices = sub_vertices / 1000.0
        else:
            start = int(np.searchsorted(built["travelled"], 30.0))
            sub_path = built["path"][start:]
            sub_radii = built["radii"][start:]
            sub_vertices, sub_faces = kidney_duct.tube(sub_path, sub_radii)
            sub_vertices = sub_vertices / 1000.0
        mesh = bpy.data.meshes.new("%s_Mesh" % part)
        mesh.from_pydata([tuple(v) for v in sub_vertices], [], [tuple(int(i) for i in f) for f in sub_faces])
        mesh.update()
        mesh.validate()
        for polygon in mesh.polygons:
            polygon.use_smooth = True
        obj = bpy.data.objects.new(part, mesh)
        collection.objects.link(obj)
        obj.data.materials.append(duct_material)
        obj["built_from"] = "core/blender/kidney_duct.py, textbook sizes, no third-party geometry"
        report["objects"][part] = {"vertices": len(mesh.vertices), "polygons": len(mesh.polygons)}

# --- 3. inspect the geometry before anything is rendered --------------------------------------
import bmesh
for name in [o.name for o in bpy.data.objects if o.type == "MESH"]:
    obj = bpy.data.objects[name]
    mesh = obj.data
    bm = bmesh.new()
    bm.from_mesh(mesh)
    non_manifold = sum(1 for edge in bm.edges if not edge.is_manifold)
    boundary = sum(1 for edge in bm.edges if edge.is_boundary)
    # Self-intersection: overlap the surface with itself, ignoring faces that share a vertex.
    bm.faces.ensure_lookup_table()
    polygons = [[v.co.copy() for v in face.verts] for face in bm.faces]
    tree = BVHTree.FromPolygons([v.co.copy() for v in bm.verts], [[v.index for v in f.verts] for f in bm.faces])
    pairs = tree.overlap(tree)
    faces_of = [[v.index for v in f.verts] for f in bm.faces]
    self_pairs = sum(1 for a, b in pairs if a < b and not (set(faces_of[a]) & set(faces_of[b])))
    bm.free()
    report["objects"].setdefault(name, {}).update({
        "non_manifold_edges": non_manifold, "boundary_edges": boundary,
        "self_intersecting_face_pairs": self_pairs,
        "triangles": sum(1 for p in mesh.polygons if len(p.vertices) == 3),
        "quads": sum(1 for p in mesh.polygons if len(p.vertices) == 4)})

scene = bpy.context.scene
scene["cycle1"] = json.dumps(report, sort_keys=True)
bpy.ops.wm.save_as_mainfile(filepath=SCENE)
with open(REPORT, "w") as handle:
    json.dump(report, handle, indent=2, sort_keys=True)
print("CYCLE1 " + json.dumps(report, sort_keys=True))
