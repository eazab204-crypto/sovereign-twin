# Phase 4: Blender, in this project's own terms

## Which Blender, and where it comes from

Nothing here assumes a Blender version. The one this phase is built and tested against is
recorded, with the URL and the checksum, in `scripts/fetch_blender.py`:

- version **4.2.9 LTS** (`build date: 2025-04-15`)
- `https://download.blender.org/release/Blender4.2/blender-4.2.9-linux-x64.tar.xz`
- sha256 `dfbc127a7d28f9c2175b23bf9d6701b2855f31eedfb391f9a6e60adb24572846`

`python3 scripts/fetch_blender.py` downloads that archive, verifies the checksum, extracts it
into the scratch directory and prints the binary's path. It is idempotent: run it again and it
prints the path it already has. Blender is 1.3 GB unpacked, so it does not live in the
repository; the repository holds the recipe, not the tool.

## The bridge

The contract is the one Phase 3 proved for Unity, for the same reason: a `.blend` is a format
Blender owns, so Blender reads it.

```
host (this tree, Python)                      Blender (a batch process)
  core/blender/bridge.py   build the request    blender --background --factory-startup \
  tools/blender_standin.py same contract,           [scene.blend] --python core/blender/inblender.py \
                           no Blender                 -- request.json response.json
                                                                 |
  reads response.json  <----------------------------------------+
```

`core/blender/inblender.py` runs inside Blender and uses nothing but `bpy`, `bmesh` and the
standard library, because Blender's bundled Python has no packages. It answers:

| Operation | What it answers |
|---|---|
| `blender.info` | which Blender answered, its version, its engines, its binary path |
| `project.inspect` | what the file holds, by type, with units and frame range |
| `scene.inspect` | every object with its mesh, rig and action |
| `object.inspect` | one object in full, including modifiers |
| `mesh.validate` | non-manifold edges, loose vertices, degenerate faces, triangles, UVs |
| `material.inspect` | one material and its node tree |
| `scene.save` | write the file; where and how big |
| `scene.open` | open a file; what is in it |
| `render.still` | render one frame; what was written |

A response that is missing a field, names an unknown implementation or an unknown status is
refused rather than read, and a process that wrote no response at all is reported as a failure
carrying its exit code.

## What a result is worth

The four states are Phase 3's, imported rather than copied: `inspected`, `failed-to-inspect`,
`inferred`, and a verification that names its tool. A real Blender answer is
`verified-through-blender`; the stand-in's answer is `inferred` and its receipts say
`"implementation": "stand-in"`, so no reader can mistake one for the other.

## Verified in this environment

From the terminal, with the binary above:

```
blender: 4.2.9 LTS
engine: BLENDER_EEVEE_NEXT
object: Sphere verts: 114 polys: 128
saved: /tmp/bpy_smoke.blend
```

and through the bridge, on a file saved by Blender and reopened by a fresh Blender:

```
reopened: ok verified-through-blender file: /tmp/p4_scene.blend counts: {'objects': 3, 'meshes': 1, 'materials': 1, 'cameras': 1, 'lights': 1}
objects: [('Structure_A', 'MESH', 266), ('Area', 'LIGHT', None), ('Camera', 'CAMERA', None)]
validate: ok {'vertices': 266, 'faces': 288, 'non_manifold_edges': 0, 'loose_vertices': 0, 'triangles': 528, 'has_uv': True, 'materials': ['Tissue']}
```

## Rendering: which engine, and where

EEVEE Next needs a GPU or a GL context. On a headless runner it does not fail politely: the
process aborts (exit -6) and writes no response at all, which the bridge reports as "the
process wrote no response file; it ended with -6" rather than inventing a result. Cycles on
the CPU renders headless without a display, so the render test asks for it explicitly with a
low sample count. A machine with a GPU can ask for EEVEE and get it; the engine is a parameter
of `render.still`, not a decision baked into the bridge.
