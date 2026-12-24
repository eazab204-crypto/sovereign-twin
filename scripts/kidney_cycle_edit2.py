"""Cycle 2 of the doctor-guided test: the renal sinus, the collecting system, and topology.

Applied to the saved scene, not a rebuild. The kidney surface is cut with a cavity field to make
a real sinus with one opening at the hilum; the collecting system is added as its own object; the
quad remesh is attempted and its result reported either way.

Runs inside Blender: blender -b assets/kidney_synthetic/synthetic.blend -P scripts/kidney_cycle_edit2.py
"""
import importlib.util
import json
import os

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree
import bmesh

SCENE = "/home/sandbox/work/sovereign-twin/assets/kidney_synthetic/synthetic.blend"
OUT = "/tmp/kidney5"
os.makedirs(OUT, exist_ok=True)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# The fields are sampled in the project's python, which has scikit-image; Blender's does not.
# This script only consumes the surfaces it produced.
META = json.load(open("/tmp/kidney5/meta.json"))

SIDES = {"Right": (108.5, 6.6, 57.15, 47.15), "Left": (111.3, 2.6, 57.54, 40.59)}
report = {"objects": {}, "steps": []}

# Idempotent: a second run must not carve twice or leave two trees.
for stale in [o.name for o in bpy.data.objects
              if o.name.startswith(("Collecting_System", "Sinus_Cutter", "Topology_"))]:
    bpy.data.objects.remove(bpy.data.objects[stale], do_unlink=True)


def mesh_object(name, vertices_mm, faces, material=None, collection=None):
    mesh = bpy.data.meshes.new("%s_Mesh" % name)
    mesh.from_pydata([tuple(v / 1000.0) for v in vertices_mm], [], [tuple(f) for f in faces])
    mesh.update(); mesh.validate()
    for polygon in mesh.polygons:
        polygon.use_smooth = True
    obj = bpy.data.objects.new(name, mesh)
    (collection or bpy.context.scene.collection).objects.link(obj)
    if material is not None:
        obj.data.materials.append(material)
    return obj


collection = bpy.data.collections.get("Kidney") or bpy.context.scene.collection
kidney_material = bpy.data.materials.get("Kidney_Surface")
duct_material = bpy.data.materials.get("Duct_Surface")
sinus_material = bpy.data.materials.new("Sinus_Surface")
sinus_material.use_nodes = True
bsdf = sinus_material.node_tree.nodes.get("Principled BSDF")
if bsdf is not None:
    bsdf.inputs["Base Color"].default_value = (0.55, 0.24, 0.22, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.65

# --- 1. the sinus: a cavity cut out of the kidney that is already there -----------------------
for name, (length, hilum_z, width, thickness) in SIDES.items():
    cavity = np.load("/tmp/kidney5/cavity-%s.npz" % name.lower())
    cutter = mesh_object("Sinus_Cutter_%s" % name, cavity["vertices"], cavity["faces"])
    kidney = bpy.data.objects["Kidney_%s" % name]
    before = (len(kidney.data.vertices), len(kidney.data.polygons))
    bpy.context.view_layer.objects.active = kidney
    modifier = kidney.modifiers.new("Sinus", "BOOLEAN")
    modifier.operation = "DIFFERENCE"
    modifier.solver = "EXACT"
    modifier.object = cutter
    bpy.ops.object.modifier_apply(modifier=modifier.name)
    bpy.data.objects.remove(cutter, do_unlink=True)
    report["steps"].append({"object": kidney.name, "before": before,
                            "after": (len(kidney.data.vertices), len(kidney.data.polygons))})
    kidney.data.materials.clear()
    kidney.data.materials.append(kidney_material)
    kidney.data.materials.append(sinus_material)
    # The new interior faces are the ones the boolean created; they take the sinus material.
    for polygon in kidney.data.polygons:
        polygon.material_index = 0

# --- 2. the collecting system ------------------------------------------------------------------
for name, (length, hilum_z, width, thickness) in SIDES.items():
    tree = np.load("/tmp/kidney5/collecting-%s.npz" % name.lower())
    skeleton = META[name]["skeleton"]
    obj = mesh_object("Collecting_System_%s" % name, tree["vertices"], tree["faces"],
                      duct_material, collection)
    obj["built_from"] = "core/blender/kidney_collecting.py, textbook arrangement, no third-party geometry"
    obj["skeleton"] = json.dumps(skeleton)
    report["objects"]["Collecting_System_%s" % name] = {
        "vertices": len(obj.data.vertices), "polygons": len(obj.data.polygons),
        "minor_calyces": len(skeleton["minor"]),
        "major_calyces": len(skeleton["major"]),
        "papillae": len(skeleton["papillae"])}

# --- 3. topology: try a quad remesh, and report exactly what it did ---------------------------
for name in SIDES:
    obj = bpy.data.objects["Kidney_%s" % name]
    before = (len(obj.data.vertices), len(obj.data.polygons))
    result = "not attempted"
    try:
        with bpy.context.temp_override(active_object=obj, selected_objects=[obj],
                                       selected_editable_objects=[obj], object=obj):
            bpy.ops.object.quadriflow_remesh(target_faces=6000, use_mesh_symmetry=False,
                                             use_preserve_sharp=False, use_preserve_boundary=True,
                                             smooth_normals=True, mode="FACES")
        after = (len(obj.data.vertices), len(obj.data.polygons))
        quads = sum(1 for p in obj.data.polygons if len(p.vertices) == 4)
        result = "changed" if after != before else "no change"
        report["objects"].setdefault("Kidney_%s" % name, {}).update(
            {"remesh_before": before, "remesh_after": after, "quads": quads,
             "triangles": sum(1 for p in obj.data.polygons if len(p.vertices) == 3),
             "remesh_result": result})
    except Exception as error:                      # noqa: BLE001 - the result is the report
        report["objects"].setdefault("Kidney_%s" % name, {})["remesh_result"] = "failed: %s" % error

# --- 4. integrity, on everything ------------------------------------------------------------------
for name in [o.name for o in bpy.data.objects if o.type == "MESH"]:
    obj = bpy.data.objects[name]
    mesh = obj.data
    bm = bmesh.new(); bm.from_mesh(mesh); bm.faces.ensure_lookup_table()
    faces_of = [[v.index for v in f.verts] for f in bm.faces]
    tree = BVHTree.FromPolygons([v.co.copy() for v in bm.verts], faces_of)
    pairs = tree.overlap(tree)
    self_pairs = sum(1 for a, b in pairs if a < b and not (set(faces_of[a]) & set(faces_of[b])))
    report["objects"].setdefault(name, {}).update({
        "non_manifold_edges": sum(1 for e in bm.edges if not e.is_manifold),
        "boundary_edges": sum(1 for e in bm.edges if e.is_boundary),
        "self_intersecting_face_pairs": self_pairs,
        "triangles": sum(1 for p in mesh.polygons if len(p.vertices) == 3),
        "quads": sum(1 for p in mesh.polygons if len(p.vertices) == 4)})
    bm.free()

# --- 5. a topology inspection object: wireframe over the surface ----------------------------------
wire_material = bpy.data.materials.new("Topology_Wire")
wire_material.use_nodes = True
wire_bsdf = wire_material.node_tree.nodes.get("Principled BSDF")
if wire_bsdf is not None:
    wire_bsdf.inputs["Base Color"].default_value = (0.02, 0.02, 0.02, 1.0)
for name in SIDES:
    source = bpy.data.objects["Kidney_%s" % name]
    copy = source.copy(); copy.data = source.data.copy()
    copy.name = "Topology_%s" % name
    bpy.context.scene.collection.objects.link(copy)
    copy.data.materials.clear(); copy.data.materials.append(wire_material)
    modifier = copy.modifiers.new("Wire", "WIREFRAME")
    modifier.thickness = 0.00035
    modifier.use_replace = True
    copy.hide_render = True          # shown only in the topology view

bpy.context.scene["cycle2"] = json.dumps(report, sort_keys=True)
bpy.ops.wm.save_as_mainfile(filepath=SCENE)
with open(os.path.join(OUT, "cycle2.json"), "w") as handle:
    json.dump(report, handle, indent=2, sort_keys=True)
print("CYCLE2 " + json.dumps(report, sort_keys=True))
