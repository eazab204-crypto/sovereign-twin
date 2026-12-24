"""Reconstruct a surface from a real NIfTI image and its reference mask.

    python scripts/reconstruct_dataset.py --image imagesTr/spleen_2.nii.gz \
        --label labelsTr/spleen_2.nii.gz --out /tmp/reconstruction

Writes the record, an OBJ of the surface, and - with --blend - a .blend holding it. The
dataset is not downloaded here: the record names where it came from and under which licence,
and the run refuses to claim a reconstruction it did not perform.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.blender import imaging  # noqa: E402


def write_obj(path, vertices, faces):
    with open(path, "w", encoding="utf-8") as handle:
        for vertex in vertices:
            handle.write("v %.6f %.6f %.6f\n" % (vertex[0] / 1000.0, vertex[1] / 1000.0,
                                                 vertex[2] / 1000.0))
        for face in faces:
            handle.write("f %d %d %d\n" % (face[0] + 1, face[1] + 1, face[2] + 1))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True, help="the NIfTI image")
    parser.add_argument("--label", required=True, help="the reference mask")
    parser.add_argument("--dataset", default="msd-spleen")
    parser.add_argument("--out", required=True, help="directory for the record and the mesh")
    parser.add_argument("--blend", action="store_true", help="also write a .blend with Blender")
    arguments = parser.parse_args(argv)

    record = imaging.reconstruct_nifti(arguments.image, arguments.label, arguments.dataset)
    out = Path(arguments.out)
    out.mkdir(parents=True, exist_ok=True)
    obj_path = out / "surface.obj"
    write_obj(obj_path, record["vertices"], record["faces"])
    record["obj"] = str(obj_path)

    if arguments.blend:
        from core.blender.bridge import BlenderBridge
        vertices = [[value / 1000.0 for value in vertex] for vertex in record["vertices"]]
        bridge = BlenderBridge()
        built = bridge.run_many([
            ("imaging.mesh", {"name": "Reconstruction",
                              "reconstruction": {"vertices": vertices, "faces": record["faces"],
                                                 "source": record["dataset_record"]["name"],
                                                 "limitation": record["limitation"],
                                                 "validation": record["metrics"]}}),
            ("mesh.validate", {"name": "Reconstruction"}),
            ("scene.save", {"path": str(out / "reconstruction.blend")}),
        ], empty_scene=True)
        record["blender"] = {"status": built.status, "error": built.error,
                             "steps": [{"operation": step["operation"],
                                        "status": step["status"]} for step in built.steps]}
        if built.ok:
            record["validation_state"]["geometry_validated_in_blender"] = True

    record_path = out / "reconstruction.json"
    record_path.write_text(json.dumps({key: value for key, value in record.items()
                                       if key not in ("vertices", "faces")},
                                      indent=2), encoding="utf-8")
    print(json.dumps({"record": str(record_path), "obj": str(obj_path),
                      "metrics": record["metrics"],
                      "surface": record["surface"],
                      "blender": record.get("blender", {}).get("status", "not asked for")},
                     indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
