"""Two levels of detail from the saved scene, each measured against the level above it."""
import bpy, json, os
from mathutils.kdtree import KDTree

out = "/tmp/kidney3"
report = {}
for name in ("Right", "Left"):
    source = bpy.data.objects["Kidney_%s" % name]
    reference = [source.matrix_world @ v.co for v in source.data.vertices]
    tree = KDTree(len(reference))
    for index, co in enumerate(reference):
        tree.insert(co, index)
    tree.balance()
    for lod, ratio in (("lod1", 0.25), ("lod2", 0.05)):
        copy = source.copy(); copy.data = source.data.copy()
        bpy.context.scene.collection.objects.link(copy)
        modifier = copy.modifiers.new("Decimate", "DECIMATE"); modifier.ratio = ratio
        evaluated = copy.evaluated_get(bpy.context.evaluated_depsgraph_get())
        mesh = bpy.data.meshes.new_from_object(evaluated)
        worst = 0.0; total = 0.0
        for vertex in mesh.vertices:
            _, _, distance = tree.find(vertex.co)
            worst = max(worst, distance); total += distance
        path = os.path.join(out, "kidney-%s-%s.obj" % (name.lower(), lod))
        with open(path, "w") as handle:
            handle.write("# synthetic kidney %s %s, decimate ratio %.3f\n" % (name, lod, ratio))
            for vertex in mesh.vertices:
                handle.write("v %.6f %.6f %.6f\n" % (vertex.co.x*1000.0, vertex.co.y*1000.0, vertex.co.z*1000.0))
            for polygon in mesh.polygons:
                handle.write("f " + " ".join(str(i+1) for i in polygon.vertices) + "\n")
        report[name] = report.get(name, {})
        report[name][lod] = {"vertices": len(mesh.vertices), "polygons": len(mesh.polygons),
                             "max_deviation_mm": round(worst*1000.0, 3),
                             "mean_deviation_mm": round(total/len(mesh.vertices)*1000.0, 3)}
        bpy.data.objects.remove(copy, do_unlink=True)
report["lod0"] = {name: {"vertices": len(bpy.data.objects["Kidney_%s" % name].data.vertices),
                         "polygons": len(bpy.data.objects["Kidney_%s" % name].data.polygons)}
                  for name in ("Right", "Left")}
json.dump(report, open(os.path.join(out, "lods.json"), "w"), indent=2, sort_keys=True)
print("LODS " + json.dumps(report, sort_keys=True))
