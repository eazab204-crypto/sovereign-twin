"""Cycle 3: a deeper sinus, and a surface that is actually quads.

Applied to the model as it stood after cycle 1 (before the first sinus carve), because the sinus
is a boolean result and cannot be deepened in place. Everything else that was already correct -
the silhouette, the poles, the pelvis, the ureter, the calyces - is carried through unchanged.

Runs inside Blender: blender -b assets/kidney_synthetic/synthetic-cycle1.blend -P scripts/kidney_cycle_edit3.py
"""
import json
import math
import os

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

SCENE = "/home/sandbox/work/sovereign-twin/assets/kidney_synthetic/synthetic.blend"
OUT = "/tmp/kidney6"
os.makedirs(OUT, exist_ok=True)
META = json.load(open("/tmp/kidney5/meta.json"))
SIDES = {"Right": (108.5, 6.6, 57.15, 47.15), "Left": (111.3, 2.6, 57.54, 40.59)}
VOXEL_MM = 1.0
report = {"objects": {}, "steps": []}

for stale in [o.name for o in bpy.data.objects
              if o.name.startswith(("Collecting_System", "Sinus_Cutter", "Topology_"))]:
    bpy.data.objects.remove(bpy.data.objects[stale], do_unlink=True)

collection = bpy.data.collections.get("Kidney") or bpy.context.scene.collection
kidney_material = bpy.data.materials.get("Kidney_Surface")
duct_material = bpy.data.materials.get("Duct_Surface")
sinus_material = bpy.data.materials.get("Sinus_Surface")
if sinus_material is None:
    sinus_material = bpy.data.materials.new("Sinus_Surface")
    sinus_material.use_nodes = True
    bsdf = sinus_material.node_tree.nodes.get("Principled BSDF")
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = (0.55, 0.24, 0.22, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.65


def mesh_object(name, vertices_mm, faces, material=None):
    mesh = bpy.data.meshes.new("%s_Mesh" % name)
    mesh.from_pydata([tuple(v / 1000.0) for v in vertices_mm], [], [tuple(f) for f in faces])
    mesh.update(); mesh.validate()
    for polygon in mesh.polygons:
        polygon.use_smooth = True
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    if material is not None:
        obj.data.materials.append(material)
    return obj


# --- 1. the deeper sinus, cut from the surface that is already there --------------------------
for name, (length, hilum_z, width, thickness) in SIDES.items():
    cavity = np.load("/tmp/kidney5/cavity-%s.npz" % name.lower())
    cutter = mesh_object("Sinus_Cutter_%s" % name, cavity["vertices"], cavity["faces"])
    kidney = bpy.data.objects["Kidney_%s" % name]
    before = (len(kidney.data.vertices), len(kidney.data.polygons))
    bpy.context.view_layer.objects.active = kidney
    modifier = kidney.modifiers.new("Sinus", "BOOLEAN")
    modifier.operation = "DIFFERENCE"; modifier.solver = "EXACT"; modifier.object = cutter
    bpy.ops.object.modifier_apply(modifier=modifier.name)
    bpy.data.objects.remove(cutter, do_unlink=True)
    report["steps"].append({"object": kidney.name, "action": "sinus carved", "before": before,
                            "after": (len(kidney.data.vertices), len(kidney.data.polygons))})

# --- 2. clean, then remesh to quads ----------------------------------------------------------
for name in SIDES:
    obj = bpy.data.objects["Kidney_%s" % name]
    reference = [v.co.copy() for v in obj.data.vertices]
    tree = KDTree(len(reference))
    for index, co in enumerate(reference):
        tree.insert(co, index)
    tree.balance()
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.select_all(action="DESELECT"); obj.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.remove_doubles(threshold=0.00005)
    bpy.ops.mesh.dissolve_degenerate(threshold=0.00001)
    bpy.ops.mesh.delete_loose()
    bpy.ops.mesh.normals_make_consistent(inside=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    cleaned = (len(obj.data.vertices), len(obj.data.polygons))
    # The voxel remesher is the route that actually produces quads here; QuadriFlow refused this
    # surface and the boolean result both, and the diagnostic is in docs/KIDNEY_ITERATION3.md.
    obj.data.remesh_voxel_size = VOXEL_MM / 1000.0
    bpy.ops.object.voxel_remesh()
    deviation = [tree.find(v.co)[2] * 1000.0 for v in obj.data.vertices]
    report["steps"].append({
        "object": obj.name, "action": "clean and voxel remesh",
        "cleaned": cleaned,
        "after": (len(obj.data.vertices), len(obj.data.polygons)),
        "voxel_mm": VOXEL_MM,
        "max_deviation_mm": round(max(deviation), 3),
        "mean_deviation_mm": round(sum(deviation) / len(deviation), 3),
        "quads": sum(1 for p in obj.data.polygons if len(p.vertices) == 4),
        "triangles": sum(1 for p in obj.data.polygons if len(p.vertices) == 3)})
    obj.data.materials.clear()
    obj.data.materials.append(kidney_material)
    obj.data.materials.append(sinus_material)
    # Faces inside the cavity field take the sinus material, so the interior reads as interior.
    chamber = META[name]["cavity"]["chamber_centre"]
    chamber_radii = META[name]["cavity"]["chamber_radii"]
    neck = META[name]["cavity"]["neck_centre"]
    neck_radii = META[name]["cavity"].get("neck_radii", [10.0, 7.0, 11.0])
    inside = 0
    for polygon in obj.data.polygons:
        centre = polygon.center * 1000.0
        in_chamber = sum(((centre[i] - chamber[i]) / chamber_radii[i]) ** 2 for i in range(3)) < 1.0
        in_neck = sum(((centre[i] - neck[i]) / neck_radii[i]) ** 2 for i in range(3)) < 1.0
        if in_chamber or in_neck:
            polygon.material_index = 1
            inside += 1
    report["steps"][-1]["sinus_faces"] = inside

# --- 3. the collecting system, inside the deeper sinus -----------------------------------------
for name, (length, hilum_z, width, thickness) in SIDES.items():
    tree = np.load("/tmp/kidney5/collecting-%s.npz" % name.lower())
    skeleton = META[name]["skeleton"]
    obj = mesh_object("Collecting_System_%s" % name, tree["vertices"], tree["faces"], duct_material)
    obj["built_from"] = "core/blender/kidney_collecting.py, textbook arrangement, no third-party geometry"
    obj["skeleton"] = json.dumps(skeleton)
    report["objects"]["Collecting_System_%s" % name] = {
        "vertices": len(obj.data.vertices), "polygons": len(obj.data.polygons),
        "minor_calyces": len(skeleton["minor"]), "major_calyces": len(skeleton["major"]),
        "papillae": len(skeleton["papillae"])}

# --- 4. the topology inspection object: the kidney alone, wireframe ---------------------------
wire_material = bpy.data.materials.get("Topology_Wire") or bpy.data.materials.new("Topology_Wire")
wire_material.use_nodes = True
wire_bsdf = wire_material.node_tree.nodes.get("Principled BSDF")
if wire_bsdf is not None:
    wire_bsdf.inputs["Base Color"].default_value = (0.02, 0.02, 0.02, 1.0)
for name in SIDES:
    source = bpy.data.objects["Kidney_%s" % name]
    copy = source.copy(); copy.data = source.data.copy()
    copy.name = "Topology_%s" % name
    copy.data.materials.clear(); copy.data.materials.append(wire_material)
    collection.objects.link(copy)
    modifier = copy.modifiers.new("Wire", "WIREFRAME")
    modifier.thickness = 0.00030
    modifier.use_replace = True
    modifier.use_even_offset = True
    copy.hide_render = True
    report["objects"]["Topology_%s" % name] = {"vertices": len(copy.data.vertices),
                                               "polygons": len(copy.data.polygons),
                                               "wireframe_thickness_mm": 0.30}

# --- 5. integrity ------------------------------------------------------------------------------
for name in [o.name for o in bpy.data.objects if o.type == "MESH" and not o.name.startswith("Topology_")]:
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

bpy.context.scene["cycle3"] = json.dumps(report, sort_keys=True)
bpy.ops.wm.save_as_mainfile(filepath=SCENE)
with open(os.path.join(OUT, "cycle3.json"), "w") as handle:
    json.dump(report, handle, indent=2, sort_keys=True)
print("CYCLE3 " + json.dumps(report, sort_keys=True))
