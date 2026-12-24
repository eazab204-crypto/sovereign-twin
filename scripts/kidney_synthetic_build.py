"""Build the test-2 kidney from its own field, then two levels of detail, inside Blender."""
import bpy, json, os, sys
import numpy as np

OUT = "/tmp/kidney-synth"
os.makedirs(OUT, exist_ok=True)
SIDES = {"Right": ("right", 108.5, 57.15, 47.15, 47.72),
         "Left": ("left", 111.3, 57.54, 40.59, 52.97)}

for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj, do_unlink=True)

report = {"kidneys": {}}
built = {}
for name, (side, length, width, thickness, hilum) in SIDES.items():
    loaded = np.load(os.path.join(OUT, "%s.npz" % side))
    verts = loaded["vertices"] / 1000.0          # millimetres to metres, once
    faces = loaded["faces"]
    mesh = bpy.data.meshes.new("Kidney_%s_Mesh" % name)
    mesh.from_pydata([tuple(v) for v in verts], [], [tuple(int(i) for i in f) for f in faces])
    mesh.update()
    mesh.validate()
    for polygon in mesh.polygons:
        polygon.use_smooth = True
    obj = bpy.data.objects.new("Kidney_%s" % name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    material = bpy.data.materials.new("Kidney_Synthetic_%s" % name)
    material.use_nodes = True
    bsdf = material.node_tree.nodes.get("Principled BSDF")
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = (0.72, 0.32, 0.28, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.55
    obj.data.materials.append(material)
    measured = None
    built[name] = (obj, verts)
    report["kidneys"][name] = {"parameters": {"length_mm": length, "width_mm": width,
                                             "thickness_mm": thickness,
                                             "hilum_below_upper_pole_mm": hilum},
                               "measured": measured,
                               "lod0": {"vertices": len(mesh.vertices), "faces": len(mesh.polygons)}}

# --- two levels of detail, each with the distance it moved away from level 0 ---------------
from mathutils.kdtree import KDTree
def deviation(reference, other):
    tree = KDTree(len(reference))
    for index, co in enumerate(reference):
        tree.insert(co, index)
    tree.balance()
    worst = 0.0
    total = 0.0
    for co in other:
        _, _, distance = tree.find(co)
        worst = max(worst, distance)
        total += distance
    return worst * 1000.0, (total / len(other)) * 1000.0

for name, (obj, verts) in built.items():
    reference = [obj.matrix_world @ v.co for v in obj.data.vertices]
    for lod, ratio in (("lod1", 0.25), ("lod2", 0.05)):
        copy = obj.copy()
        copy.data = obj.data.copy()
        bpy.context.scene.collection.objects.link(copy)
        modifier = copy.modifiers.new("Decimate", "DECIMATE")
        modifier.ratio = ratio
        depsgraph = bpy.context.evaluated_depsgraph_get()
        evaluated = copy.evaluated_get(depsgraph)
        mesh = bpy.data.meshes.new_from_object(evaluated)
        other = [copy.matrix_world @ v.co for v in mesh.vertices]
        worst, mean = deviation(reference, other)
        report["kidneys"][name][lod] = {"vertices": len(mesh.vertices),
                                        "faces": len(mesh.polygons),
                                        "ratio": ratio,
                                        "max_deviation_mm": round(worst, 3),
                                        "mean_deviation_mm": round(mean, 3)}
        path = os.path.join(OUT, "kidney-%s-%s.obj" % (name.lower(), lod))
        # Written out by hand: the export operator needs the object in the view layer and this
        # one only exists to be measured.
        with open(path, "w") as handle:
            handle.write("# synthetic kidney %s %s, decimate ratio %.3f\n" % (name, lod, ratio))
            for vertex in mesh.vertices:
                handle.write("v %.6f %.6f %.6f\n" % (vertex.co.x * 1000.0, vertex.co.y * 1000.0,
                                                      vertex.co.z * 1000.0))
            for polygon in mesh.polygons:
                handle.write("f " + " ".join(str(i + 1) for i in polygon.vertices) + "\n")
        bpy.data.objects.remove(copy, do_unlink=True)

bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, "synthetic.blend"))
with open(os.path.join(OUT, "synthetic-report.json"), "w") as handle:
    json.dump(report, handle, indent=2, sort_keys=True)
print("SYNTH " + json.dumps(report, sort_keys=True))
