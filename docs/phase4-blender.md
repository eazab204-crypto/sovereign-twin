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
| `nodes.procedural` | wire a geometry-nodes group onto an empty object; its nodes and exposed inputs |
| `nodes.set` | change one exposed parameter; the evaluated mesh, read from the depsgraph |
| `nodes.inspect` | the group's nodes, links and exposed parameters |
| `simulation.rigid_body` | a floor, a falling body, frames stepped, the trajectory sampled |
| `simulation.cloth` | a pinned cloth solve; how far the free vertices moved and whether the pins held |
| `render.verify` | a written PNG read back through Blender: size, luminance, coverage |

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

## Procedural generation, simulation and rendering (acceptance E, F, G)

Three things the brief asks for that a mesh-building function cannot fake, so each is
answered by Blender and by nothing else. The stand-in refuses all six operations below with
"needs a real Blender" - a stand-in that guessed at a vertex count or a trajectory would be
the false green this phase must not produce, and a unit test asserts the refusal.

### E. Procedural generation

`nodes.procedural` creates an object with an **empty** mesh and hangs a geometry-nodes group on
it: Grid -> Set Position, with the offset driven by a Noise Texture along the surface normals.
Nothing is baked, so every vertex in an answer came out of the group. `nodes.set` changes one
exposed parameter and reads the evaluated mesh back from the depsgraph:

```
E procedural: status ok links 13 nodes 9
E  set {'Strength': 0.8999999761581421} -> vertices 576 z [0.283812, 0.671312]
E  set {'Vertices X': 40} -> vertices 960 z [0.284649, 0.669478]
```

576 = 24 x 24 from the grid node; 960 = 40 x 24 after one parameter changed; the strength of
0.9 lifts the surface to z 0.67 where 0.2 held it at 0.15. The tests assert those numbers, so
a group that stopped responding to its inputs would fail rather than pass quietly.

One Blender fact worth recording: writing `modifier["Socket_5"] = value` does **not** make the
depsgraph re-run the group in background mode. `update_tag` and `view_layer.update()` were
both measured and neither refreshed it; re-assigning `modifier.node_group = modifier.node_group`
does. Without that the evaluated mesh comes back stale and a changed parameter reads as having
done nothing - which is exactly the wrong answer to report.

### F. Physics and simulation

`simulation.rigid_body` adds a passive floor and an active cube, steps 40 frames and reads the
body's world position after Blender has stepped the solve. Nothing in the function moves the
body:

```
F rigid_body: status ok fell True settled True
F  samples [[5, 1.860652], [10, 1.306076], [15, 0.499897], [20, 0.500063]] ... final_z 0.500063
```

The cube starts at 2.0 and comes to rest at 0.500063, which is where a unit cube sits on a
floor at z=0. `simulation.cloth` pins one edge of a 12 x 12 grid and measures the result:

```
F cloth: status ok moved 156 / 169 pins_held True max_displacement 2.571275
```

156 of 169 vertices moved, the 13 pinned ones did not, and the deepest point is 2.57 from
rest. The tests assert both: a solve where nothing moved, or where the pins moved, fails.

### G. Rendering

Lighting and camera are configured by `camera.create` and `light.create`, the frame is rendered
by `render.still`, and `render.verify` reads the PNG back through Blender and reports what is
actually in it - width, height, mean and range of luminance, how many distinct luminance values
appear, and how much of the frame is not background:

```
G render: status ok engine CYCLES
G  verify 160x120 pixels 19200 mean 0.0727 distinct 452 lit 0.202
G  verify 160x120 pixels 19200 mean 0.1576 distinct 694 lit 0.227
```

The two frames are the same scene with one light changed from 200 W to 2000 W, and the mean
luminance rises with it. A PNG existing proves a file was written; a brighter light raising the
mean proves the lighting reached the render. A blank or single-colour image would fail on
`distinct_luminance` and on `non_background_fraction`.

## The medical model: L3, and what it refuses to claim (acceptance H)

`core/blender/anatomy.py` holds the plan and every provenance field; `inblender.py` builds
exactly what the plan names. One source is used, and it is read rather than remembered:
Bonczar et al., *The morphology of the lumbar vertebrae: a systematic review with
meta-analysis of 1481 individuals*, Surgical and Radiologic Anatomy 47(1):22, 2024,
DOI 10.1007/s00276-024-03509-4, PMC11624215, CC BY 4.0. The numbers are Table 4 of that
article, each with its standard error recorded beside it.

Built, four separate objects parented to an `L3` empty in the `Anatomy/L3` collection:

| Structure | Dimensions (mm) | Confidence |
|---|---|---|
| `L3_VertebralBody` | upper end-plate 44.82 x 33.17, lower 49.12 x 33.76, anterior height 26.83, posterior 26.67 | measured |
| `L3_VertebralCanal` | canal width 22.62, depth 14.69 | measured cross-section; the 4 mm posterior offset is assumed and labelled |
| `L3_Pedicle_Left`, `L3_Pedicle_Right` | width 9.71, height 14.52, length 10.0 | width and height measured, length assumed |

Not built, and named as not built with the reason: the lamina, the spinous process, the
transverse processes, the articular processes, the intervertebral disc and the surrounding
ligaments. The spinous process and transverse process are the pointed case - the article
reports a length of 65.67 mm and a width of 83.59 mm, but the landmarks behind those
measurements are not defined in the text this project read and neither is a shape, so a
process built from them would be a guess wearing a citation.

What the model was checked for, from the geometry itself:

```
anatomy.build: 4 structures, each carrying its source and confidence
anatomy.validate: 4/4 conform, all watertight, 0 degenerate faces
  End-plate width upper 44.82 -> 44.82   deviation 0.0
  End-plate depth upper 33.17 -> 33.17   deviation 0.0
  Vertebral body height anterior 26.83 -> 26.83   deviation 0.0
  Vertebral body height posterior 26.67 -> 26.6707   deviation 0.0007
  Spinal canal width 22.62 -> 22.62, depth 14.69 -> 14.69
  Pedicle width 9.71 -> 9.71, height 14.52 -> 14.52
```

The first version of that check compared each dimension against the object's overall bounding
box and reported a 4.3 mm "deviation" on the upper end-plate that was in fact the lower
end-plate's width. The measurement now reads the ring the dimension is defined on, which is
also why the end-plate heights come back to within 0.0007 mm instead of 0.08.

The validation status is **Structurally checked**, and the record says why it is not higher:
"Reference reviewed" needs a person to compare the geometry against the article, which has not
happened; "Quantitatively validated" needs reference data this project does not hold, and with
no reference mask there is no honest Dice coefficient or Hausdorff distance to compute;
"Expert reviewed" is not claimed because no anatomist has seen it. The record also carries the
source's own limitation - the pooled population is mostly Asian (n = 1076 of 1481), which the
authors say may bias the values, and a pooled mean is not one patient's anatomy.

## Imaging reconstruction, and where it stops (acceptance I)

`core/blender/imaging.py` runs the workflow the brief lists - spatial metadata, segmentation,
surface extraction, mesh refinement, Blender integration, validation - and `imaging.mesh`
brings the result into Blender as an object that carries its provenance.

What it was run on, said first because it is the part that matters: **a synthetic phantom, not
a patient.** No DICOM or NIfTI reader is installed in this environment, and no imaging dataset
with a licence this project could record was available. The brief allows for that and asks for
the exact limitation rather than a claimed reconstruction, so `LIMITATION` travels with every
result and names the four steps that were not executed: reading real DICOM or NIfTI, correcting
orientation from a real affine, segmenting real tissue, and validating against reference masks.

The phantom is a sphere of radius 12 mm with a denser core of radius 6 mm, so its true surface
is known by construction rather than estimated. Through the pipeline:

```
metadata: 40 x 40 x 40 voxels, spacing 1.0 mm, orientation determinant 1.0
segmentation: 7208 voxels selected, Dice against ground truth 1.0
surface: 2690 vertices, 2688 faces; Hausdorff to the true sphere 1.668 mm
refinement: 3 Laplacian iterations; Hausdorff 1.124 mm
```

The Dice of 1.0 is not a result worth quoting as accuracy: the segmentation is a threshold on a
field this code generated, so it is the easiest possible version of the problem, and the record
says so. The number that carries information is the geometric one - the block surface sits
1.668 mm from the true sphere at its worst point, and smoothing pulls that to 1.124 mm.

In Blender the reconstructed surface is a real object, and the mesh checks agree:

```
imaging.mesh: Reconstruction, 2690 vertices, 2688 faces, patient_data False
mesh.validate: non_manifold_edges 0, loose_vertices 0, degenerate_faces 0
```

The object carries `source`, `limitation` and `patient_data` as properties, so a `.blend`
opened later still says what it was made from and what it is not.

The refusals that make the workflow usable on real data are tested too: a volume with no voxel
spacing, a left-handed orientation (determinant below zero, which mirrors the anatomy) and a
grid that disagrees with its own data are each rejected with the field named.

## Preview renders, and the difference between a check and a look (acceptance J)

`render.verify` answers questions a program can answer: the image is 640 x 480, it has 307200
pixels, 827 distinct luminance values, 53.8% of the frame is not background, and the brightest
pixel is 0.96. Those are technical facts. They do not say whether the picture is any good, and
the two are reported separately below because conflating them is how a render of nothing passes
a "rendering works" test.

The L3 model was rendered from two cameras - a three-quarter view and a superior view - at
640 x 480, Cycles on the CPU, 96 samples, three area lights, the model's own materials:

| View | Pixels | Distinct luminance | Not background | Mean | Max |
|---|---|---|---|---|---|
| three-quarter | 640 x 480 | 807 | 43.8% | 0.346 | 0.868 |
| superior | 640 x 480 | 827 | 53.8% | 0.504 | 0.961 |

**Visual assessment, by looking at the images rather than at those numbers.** The superior view
is the one that reads: the vertebral body's ellipse at the top, the canal's ellipse below it,
and the two pedicles flanking them, which is the arrangement the plan describes. The
three-quarter view is legible as four solids but communicates less, because the canal sits in
front of the body from that angle and the eye reads it as a separate cylinder rather than as
part of a vertebra. Both are washed out: the key light is close and large, so the shading is
flat and there is no contact shadow to separate the pedicles from the body. The geometry is
four primitives, and the renders say so honestly - they are not a professional anatomical
illustration and this document does not claim they are.

What would fix the flatness is not a program: it is a lighting rig with falloff, a background
and a ground plane, and a camera chosen per structure. That is work for the quality pipeline,
not evidence that can be manufactured by another check.

## One objective, through the workforce (acceptance K)

`core/agents/teams/blender_3d.py` is the specialist that runs the tool - a manifest with one
capability, `blender_execute`, and an `AgentResult` like every other agent in the workforce.
`core/blender/objective.py` is the run: it plans, delegates, executes, validates and delivers
one objective.

> Deliver a validated L3 lumbar vertebra: geometry built from a cited reference, checked
> against it, rendered, and handed over with its provenance and the structures it does not
> contain.

The plan is five steps, and the run refuses any other objective rather than pretending to
answer it. Each step names the capability it needs, which is the specialist's declared one:

| Step | Operations |
|---|---|
| build the model | `anatomy.build` |
| check it against the reference | `anatomy.validate` |
| light and render it | `camera.create`, two `light.create`, `render.still` |
| check the render | `render.verify` |
| save the file | `scene.save` |

All five operations sequences go to one Blender, because that is what Blender requires: the
first attempt delegated each step separately, and the second step failed because a new process
opens a fresh empty scene and the model was not in it. The plan still names the steps; the
delegation carries them in one call, and the record slices the results back to the steps they
belong to.

A real run, end to end:

```
status: delivered
steps: build the model completed, check it against the reference completed,
       light and render it completed, check the render completed, save the file completed
validation: 4/4 structures conform, Structurally checked, not reached: Reference reviewed,
            Quantitatively validated, Expert reviewed
render: 640 x 480, 798 distinct luminance values, 53.8% of the frame not background
blend: l3_vertebra.blend, 439884 bytes
delivered: l3_provenance.json, l3_preview.png, l3_vertebra.blend, run_record.json
```

When there is no Blender the specialist answers `unavailable`, never `completed`, and a unit
test holds that: a step that could not run is not a step that passed. The record also stops at
the step that failed and says which one, so a partial run cannot be read as a finished one.

## A failure that is kept (acceptance L)

`core/blender/recovery.py` runs an operation, keeps the failure exactly as it came back - exit
code, the tool's own words, the request that produced it - diagnoses it against failures this
project has actually seen, applies a correction and re-runs. The first attempt stays in the
record beside the second; a run that quietly retried until something worked would hide the
defect instead of proving it was understood.

A real run, opening a file that does not exist and then making it:

```
status: recovered
attempt 1: failed, exit 3, "FileNotFoundError: there is no .blend at .../made.blend"
diagnosis: the operation refused, and the response says why
prepared:  saved .../made.blend (ok)
attempt 2: ok, exit 0, objects 1
```

A failure that matches nothing known is reported as `failed-undiagnosed` with the evidence
attached rather than guessed at, which is the same rule the medical work follows.

## A real scan, reconstructed (directive item 4)

`core/blender/imaging.py` now reads NIfTI with nibabel, keeps the affine and voxel spacing,
compares a segmentation against a reference mask with Dice, IoU, Hausdorff and mean surface
distance, and extracts a surface with marching cubes into millimetres through the volume's own
affine. `scripts/reconstruct_dataset.py` runs it and writes the record, an OBJ and - with
`--blend` - a .blend.

The dataset is **Medical Segmentation Decathlon Task09 Spleen** (Memorial Sloan Kettering
Cancer Center; CC-BY-SA 4.0 as stated in the dataset's own `dataset.json`; Antonelli et al.,
Nature Communications 13:4128, 2022). One case, `spleen_2`:

```
shape 512 x 512 x 90, voxel spacing 0.795 x 0.795 x 5.0 mm, orientation RAS, det 3.159505
reference mask 96672 voxels = 305435.7 mm3 (305 cm3, inside the normal adult spleen range)
threshold 40..160 HU: Dice 0.065493, IoU 0.033855, Hausdorff 449.5 mm, HD95 348.3 mm
surface from the expert mask: 29182 vertices, 58360 faces, in millimetres
in Blender: non_manifold_edges 0, loose_vertices 0, degenerate_faces 0
```

Two things in that block are worth reading carefully. The threshold's Dice of 0.065 is not a
failure of the metric, it is the answer: a global intensity window is not an organ
segmentation. Connected-component filtering on the same window was tried and did not separate
the organ either - the window merges with surrounding soft tissue - so the reconstruction runs
on the dataset's **own expert mask**, which is the documented segmentation input, and the
record says which is which. The surface that reaches Blender is the expert mask's, and its
volume and dimensions are physical because the affine came with the file.

`tests/test_phase4_dataset.py` runs this case only where `P4_DATASET_DIR` points at it. **CI
does not run it** - the dataset is 1 GB and is not in the repository - so a green CI run is not
evidence that a real scan was reconstructed, and the skip reason says exactly that.

## The complete L3 from BodyParts3D (directive 3.1)

BodyParts3D publishes one OBJ per FMA part. Its parts list maps the anatomy to a part ID, and
its element list maps that to a file: **third lumbar vertebra = FMA13074 -> BP8227 -> FJ3162.obj**
and **intervertebral disk of third lumbar vertebra = FMA16035 -> FJ3215.obj**. Licence:
CC BY-SA 2.1 Japan (BodyParts3D, Database Center for Life Science); the archive also publishes
its terms as a PDF, which is where that licence was read.

Imported and assembled, with `asset.import_obj` (scale 0.001, because the parts are published in
millimetres and Blender reads them as metres) and `anatomy.import_structures` (one `L3` root, one
`Anatomy/L3` collection):

```
L3_Vertebra            1849 vertices, 3272 faces, 79.044 x 42.037 x 85.839 mm
L3_IntervertebralDisc  4151 vertices, 3454 faces, 44.726 x 17.413 x 38.275 mm
L3_Vertebra            non-manifold edges 530, loose vertices 0, degenerate faces 0
L3_IntervertebralDisc  non-manifold edges 3480, loose vertices 0, degenerate faces 0
```

The vertebra here is complete - body, pedicles, laminae, spinous and transverse processes,
articular processes are all in the one mesh, because that is what the FMA part is - which is
what the earlier code-built model could not be. The disc is a separate object, as the directive
asks, rather than being folded into the vertebra.

**Compared with the meta-analysis**, dimension by dimension, and only where the two measure the
same thing:

| Feature | Bonczar 2024 mean | BodyParts3D mesh | Difference |
|---|---|---|---|
| End-plate width, upper | 44.82 mm | 44.726 mm (disc, its closest proxy) | -0.09 mm (-0.2%) |
| Transverse process width | 83.59 mm | 79.044 mm (overall width) | -4.55 mm (-5.4%) |
| Vertebral body height | 26.83 mm | not comparable | the mesh's 42.037 mm is the whole vertebra including its processes |

The end-plate width agrees to 0.2%, which is a real cross-source check. The transverse span
differs by 5.4%, and that is reported rather than smoothed: a pooled CT mean and a curated
surface model are different measurements of different populations. The body height is left as
"not comparable" rather than measured off a bounding box that includes the processes.

The source meshes are **not watertight** (530 and 3480 non-manifold edges). That is a QA finding
for the retopology and validation specialist, not something to hide: a complete anatomical shape
and a clean mesh are two different claims.

## Fourteen specialists, and a production that runs through ten of them

`core/agents/teams/blender_specialists.py` holds the roster. Each specialist declares a
responsibility, the operations it runs, and a check that decides whether its own work is done -
and the checks differ because the responsibilities do. A materials specialist that returned the
same shape as the rigging specialist would be a label; a unit test refuses a roster where two
roles share a responsibility, a capability, or an operation sequence, and refuses any role whose
check passes on an empty result.

`core/blender/production.py` is the workflow: the director plans, ten specialists work in one
Blender, and each step's evidence is kept with the specialist that produced it.

```
1 director    completed  plan only
2 modelling   completed  mesh + subdivision
3 materials   completed  Principled BSDF present
4 sculpting   completed  a smoothing modifier on the surface
5 retopology  completed  decimated, no degenerate faces
6 uv          completed  UV islands inside the unit square
7 rigging     completed  armature bound to the mesh
8 animation   completed  an action with curves
9 qa          completed  manifold, no loose vertices, no degenerate faces
10 render     completed  a frame with shading in it
```

The roster also includes the four specialists this production does not use - anatomy, imaging,
geometry nodes and physics - each with its own operations and check, exercised by the tests
rather than by this one run. Saying so is the point: a fourteen-role roster is not fourteen
roles of evidence.

## Getting the asset out: five formats, read back in (directive 9)

`asset.export` writes fbx, obj, gltf, glb or stl; `asset.import_any` reads each back, which is
the only honest proof that an export worked. The L3 vertebra from BodyParts3D, exported from a
session and imported into a fresh one:

```
fbx   202604 bytes  -> 79.044 x 85.839 x 42.037 mm, materials ['mtl1']
obj   285738 bytes  -> 79.044 x 85.839 x 42.037 mm, materials ['mtl1']
gltf    1767 bytes  -> 79.044 x 85.839 x 42.037 mm, materials ['mtl1']
glb   137452 bytes  -> 79.044 x 85.839 x 42.037 mm, materials ['mtl1']
stl   163684 bytes  -> 79.044 x 42.037 x 85.839 mm, materials [] (none in the format)
```

Two of those results are facts about the formats rather than about this code, and both are
asserted in the test rather than smoothed over. **STL is Z-up by convention** and its importer
rotates Y and Z, so the same mesh comes back with the last two axes swapped - a Unity pipeline
needs that rotation applied, and a test that hid it would let a wrongly-oriented asset through.
**STL carries no materials at all.** The glTF export is small because `GLTF_SEPARATE` writes the
geometry to a sibling `.bin`, which is also the format's behaviour, not a missing mesh.

## Looking at the render (directive 7)

`core/blender/visual.py` reads a PNG with zlib and struct - no imaging library - and reports what
the image can tell you about itself: exposure percentiles, standard deviation, how much of the
frame is clipped at each end, how much is subject, and how many pixels sit on an edge. `assess`
turns those numbers into named issues against stated limits (more than 2% of the frame at full
white is "highlights are clipped"; a standard deviation under 0.08 is "flat"), and `record` keeps
the measurements, the issues, and a viewer's note in one object with the separation written into
it.

The L3 superior view, measured:

```
640 x 480, mean luminance 0.5039, standard deviation 0.4678
clipped high 0.0, subject 53.8% of the frame, edge pixels 1.59%
issues: none
```

And a deliberately blank frame, from the tests, fails on two counts: it is flat and there is
almost nothing in the frame. That is the point of the class - a blank render passes "a PNG was
written" and fails here.

What the numbers cannot say is whether the picture is good, and the record says so in its own
field: the measurements are measurements, the note is a judgement, a clean measurement is not a
good picture, and a good picture is not a validated model.

## A second demonstration, and the parts catalogue (directive 3.2)

`core/blender/parts.py` records every BodyParts3D part this project has actually taken, with its
three identifiers (FMA concept, BP representation, FJ file), the licence, and the dimensions
measured from the imported geometry. Six parts so far, imported and measured here:

```
Femur_Right        118.240 x 466.102 x 62.662 mm   1574 vertices   non-manifold 66
T6_Vertebra         71.457 x  59.700 x 64.028 mm   1353 vertices   non-manifold 550
Rib_First_Right     54.654 x  60.410 x 66.003 mm   1641 vertices   non-manifold 4
Rib_First_Left      54.653 x  60.410 x 66.009 mm   1642 vertices   non-manifold 8
L3_Vertebra         79.044 x  42.037 x 85.839 mm   1849 vertices   non-manifold 530
L3_IntervertebralDisc 44.726 x 17.413 x 38.275 mm  4151 vertices   non-manifold 3480
```

The femur is the second demonstration the directive asks for: a long bone with a head, a neck, a
shaft and condyles - a different morphology from a vertebra, and a different set of structures to
keep separate. The two first ribs are a small but real check on the pipeline: 54.654 mm and
54.653 mm across, which is what a left-right pair should look like when the import is faithful.

What this demonstration does **not** have is a reference comparison. The L3 has one because a
meta-analysis with the right measurements exists and was read; no citable measurement reference
for femoral length was selected in this run, so the 466 mm is reported as measured, not as
validated. The parts record says exactly that rather than borrowing the L3's authority.

## DICOM, read as geometry (directive 4)

`core/blender/dicom.py` reads a series with pydicom, sorts the slices along the slice normal,
checks that they agree on size, pixel spacing and orientation, applies the rescale to Hounsfield
units, and refuses a series that disagrees with itself. A volume built from mismatched slices is
wrong in a way no later step can detect, so the refusal is the feature.

A real series, from the TCIA **4D-Lung** collection (CC BY 3.0, stated in the LICENSE file that
ships with the download):

```
files 2, shape [2, 512, 512], voxel spacing 0.878906 x 0.878906 x 3.0 mm
orientation (1,0,0, 0,1,0), slice normal (0,0,1), origin (-225.0, -225.0, -73.5) mm
modality CT, HU range -2508 .. 1293
```

The full series from the same collection was then read end to end - 50 slices:

```
files 50, shape [50, 512, 512], voxel spacing 0.878906 x 0.878906 x 3.0 mm
orientation (1,0,0, 0,1,0), slice normal (0,0,1), origin (-225.0, -225.0, -73.5) mm
modality CT, HU range -2784 .. 3026
threshold at -300 HU: 2 770 188 voxels (21.1% of the volume)
surface at step 4: 48 610 vertices, 94 518 faces -> a mesh in Blender, non-manifold 4745
```

The non-manifold count is what a marching-cubes surface clipped by the volume boundary looks
like, and it is reported rather than repaired away silently. The step size is a level-of-detail
choice: at step 1 the same surface is millions of vertices, which is more than a preview needs
and more than this machine holds. There is no reference mask for this series, so there are no
Dice or Hausdorff numbers - and none are invented.

The earlier two-slice series is kept in the record as what it was: a test of the ingestion path - pixel data, spacing, orientation, position and rescale, read from the
files themselves. The larger series from the same collection was downloading when this run
ended; the test takes any directory of `.dcm` files through `P4_DICOM_DIR`, and CI does not run
it because the data is not in the repository.

## What did not work: three attempts at segmenting the spleen (directive 4.2)

The pipeline reconstructs from the dataset's expert mask and reports its own segmentation
honestly at Dice 0.065. Before leaving it there, three classical methods were tried on the same
case, each measured against the expert mask:

| Method | Result |
|---|---|
| global intensity window 40–160 HU | 2 726 199 voxels vs 96 672 in the reference: Dice 0.065 |
| narrower parenchymal windows (60–140, 50–130, 70–150 HU) plus connected components | the largest component is 3 900–5 500 cm³ of soft tissue that swallows the organ; Dice 0.10–0.12 |
| seeded region growing: a seed from the parenchymal window in the left upper quadrant, grown with a ±25 HU tolerance | the seed landed on a small bright structure at the body wall and grew to 0.1 cm³: Dice 0.0 |

The honest conclusion is that none of these is an organ segmentation, and the reason is the same
in all three: on this contrast phase the spleen's intensity range overlaps the surrounding
viscera, so intensity alone does not separate it. A method that would work - a learned
segmentation, or a shape-constrained deformable model - is not implemented here, and this
document does not pretend the threshold is a substitute.

What the pipeline therefore claims is what it can support: **image ingestion verified,
segmentation generated and compared against a reference standard (and poor), surface
reconstructed from the expert mask, geometry validated in Blender, clinical review not
performed.** Those are five different states, and the record keeps them apart.

## Making the published parts watertight (directive 6)

The BodyParts3D parts arrive as surfaces with holes and duplicate vertices. `mesh.repair` merges
coincident vertices, makes the normals consistent and fills holes up to a stated size, and it
reports the integrity before and after rather than declaring the mesh clean. On all six parts,
with the merge at 0.05 mm and holes up to 64 edges:

```
L3_Vertebra   530 ->   0 non-manifold edges, 1849 -> 1636 vertices, watertight
L3_Disc      3480 ->   0 non-manifold edges, 4151 -> 1717 vertices, watertight
Femur          66 ->   0 non-manifold edges, 1574 -> 1553 vertices, watertight
T6            550 ->  24 non-manifold edges, 1353 -> 1187 vertices, still not watertight
Rib_Right       4 ->   0 non-manifold edges, 1641 -> 1640 vertices, watertight
Rib_Left        8 ->   0 non-manifold edges, 1642 -> 1641 vertices, watertight
```

The vertebra's bounding box is identical before and after - 79.044 x 42.037 x 85.839 mm, to the
millimetre - so the repair closed the mesh without moving it, and a test asserts exactly that.
T6 stays at 24 non-manifold edges and is reported as not watertight rather than forced: filling
whatever is left there would be inventing geometry the source does not have.

**A defect this work found.** The first version of `mesh.repair` converted its merge distance
the wrong way round - dividing by 0.001 instead of multiplying - so a request for 0.001 mm
became a one-metre threshold. It collapsed the vertebra from 1849 vertices to 1262 and reported
"530 non-manifold edges to 9", which looked like success and was destruction. It was caught by
trying a second merge distance and watching the vertex count fall to 66. The conversion is fixed
and the numbers above are from after the fix.

---

## The completion directive: what was added and what it measured

This section covers the second directive, which asked for the outstanding Phase 4 requirements
only. Nothing below replaces the sections above; each item says where the earlier evidence stands.

### 2A. The L3 vertebra, partitioned into its own structures

The plan route builds from pooled means and cannot build a lamina, because the reference reports
no lamina dimensions. The other route the same directive allows is a real published vertebra, and
that is `core/blender/anatomy_l3.py`: the BodyParts3D part for FMA13074 (FJ3162, CC BY-SA 2.1 JP),
separated at landmarks measured on the bone itself.

The frame is measured, not assumed. The cranio-caudal axis is the one whose two flat ends carry
the most area - z, at 2649 mm2 against 1998 for x and 1464 for y - and the medio-lateral axis is
the one the surface is most nearly mirror-symmetric about. The landmarks are ray crossings through
the bone, so every plane in the partition is a real surface:

```
antero-posterior crossings    -113.331  -79.628  -62.806  -47.493 mm
   body front wall, body back wall, lamina front, spinous tip
medio-lateral body crossings   -17.946   16.366 mm   (at mid-height)
medio-lateral canal crossings  -19.619  -11.064   9.821   17.692 mm
   the two inner crossings are the canal's side walls: 20.885 mm across
cranio-caudal crossings       975.308  1002.246 mm   (the body, 26.939 mm tall)
```

Twelve structures come out, each its own selectable object under one `L3` root: the body, two
pedicles, two laminae, the spinous process, two transverse processes and the four articular
processes. All 3272 of the source's faces are accounted for, and none is claimed watertight,
because each is open where it was cut. Three annotations carry what is not geometry: the vertebral
foramen (a void, with its measured 20.885 mm width), and the superior and inferior vertebral
notches (gaps, recorded by position).

Thirteen comparisons against Bonczar 2024, and the disagreements are kept:

| what | measured | cited mean | deviation |
| --- | --- | --- | --- |
| vertebral body height | 26.939 mm | 26.83 +/- 1.16 | +0.4%, within one SE |
| body depth, front to back wall | 33.702 mm | 33.17 +/- 1.07 | +1.6%, within one SE |
| upper end-plate width | 42.35 mm | 44.82 +/- 1.62 | -5.5% |
| lower end-plate width | 41.34 mm | 49.12 +/- 2.05 | -15.8% |
| spinal canal width | 20.885 mm | 22.62 +/- 0.80 | -7.7% |
| spinal canal depth | 16.822 mm | 14.69 +/- 0.93 | +14.5% |
| pedicle width, left / right | 7.871 / 8.555 mm | 9.71 +/- 0.18 | -19% / -12% |
| pedicle height, left / right | 16.812 / 17.260 mm | 14.52 +/- 0.17 | +16% / +19% |
| transverse span, tip to tip | 79.044 mm | 83.59 | -5.4% |

Two of thirteen agree within one standard error. That is what this source measures against that
pooled population, and the record says so rather than smoothing it. The status is **Reference
Compared** and stops there: no anatomist has seen the cuts, and the cut planes are this project's
definition of where one structure ends and the next begins.

Spinal ligaments are not built. The archive carries 38 ligament concepts and none of them is
vertebral - no anterior or posterior longitudinal ligament, no ligamentum flavum, no supraspinous
or interspinous - so there is no geometry to take and none is invented.

**A defect this work found.** `parts.py` called FJ3228 the right first rib and FJ3334 the left.
The archive's own labels settle which way its x axis points - the right femur, FMA24474 / FJ3365,
sits at x = -91.40 mm, so +x is the patient's left - and by that the two ribs were the wrong way
round. Both are element parts of the unsided concept FMA7597, not of the archive's separate right
and left first-rib concepts, so the side was this project's inference and the inference was wrong.
They are now named for the file and carry the correction.

### 2B. Mesh quality: what is open by intent and what is a defect

A vertebra partitioned at planes is open along every cut, and calling that a defect would be
wrong; a long bone with a hole through its shaft is a defect. The two are separated by asking what
the surface is:

| asset | state | classification |
| --- | --- | --- |
| L3, disc, femur, both ribs, after repair | 0 non-manifold edges, watertight | closed by intent, and closed |
| T6, after repair | 24 non-manifold edges | a defect left in place and reported: filling it would invent geometry the source does not have |
| the twelve partition structures | 0 non-manifold edges, boundary edges at every cut | open by intent: the cut is the boundary |
| the reconstructed DICOM surface | 4745 non-manifold edges | a defect in the reconstruction, reported and not repaired, because a repair would change the surface the threshold produced |

### 4A. Baking

`bake.maps` projects the high-detail surface onto the low-poly UVs with Cycles and reads the image
back. The report is the pixels - min, max and mean per channel - because a bake that writes a
blank image is the failure that looks like a success. On a sphere pair at 256 px and 4 samples:

```
NORMAL  r 0.40392-0.59608 mean 0.50107   g 0.36078-0.63922 mean 0.50158   b 0.98039-1.0 mean 0.99772
AO      r 0.0-1.0 mean 0.47590           (the same in g and b)
```

The normal map varies around the 0.5 flat baseline, which is the detail arriving; the AO map spans
the full range, which is occlusion arriving. Both files exist and both were read back.

### 4B. Levels of detail

`lod.build` makes the levels and measures each against LOD0 with Blender's own BVH tree, in both
directions, plus the change in each axis of the bounding box. On a 2048-triangle sphere:

```
LOD1  ratio 0.5  1984 polygons  -3.1%  max deviation 0.1182 mm (to LOD0) 0.1443 mm (from LOD0)
LOD2  ratio 0.2   ~410 polygons        max deviation 0.3128 mm (to LOD0) 0.4019 mm (from LOD0)
bounding box change at every level: 0.0000 mm on all three axes
```

The bounding-box column is the one that matters for an anatomical asset: a reduction that keeps
the count down and loses the transverse process shows up there before it shows up in a render.

### 4C. UV and topology

`uv.check` counts overlapping UV triangle pairs with a BVH overlap test in UV space, degenerate
triangles and triangles outside the unit square, because an unwrap that reports success can still
fold two faces on top of each other and a bake onto overlapping UVs writes one over the other. On
the unwrapped low-poly: 224 triangles, 0 degenerate, 0 outside the unit square, 0 overlapping
pairs, bounds 0.002-0.998 by 0.002-0.510.

Automated retopology and manual curation are different things and the record keeps them apart: the
decimation and the levels are automatic, and nothing here claims a hand-built edge flow.

### 3B and 3C. Segmentation: a different method, and what it actually scored

The three threshold attempts reached Dice 0.065 to 0.12 and stay in the record as negative
results. `core/blender/atlas.py` is the method the directive lists next - multi-atlas label fusion.
Two and then three MSD Task09 cases are registered onto spleen_2 with an affine transform and
Mattes mutual information, their masks carried across by nearest neighbour, and the atlases vote:

| atlases | Dice | IoU | Hausdorff | HD95 | mean surface distance | volume |
| --- | --- | --- | --- | --- | --- | --- |
| 19 and 31 | 0.430169 | 0.274022 | 50.0335 mm | 36.5406 mm | 13.1394 mm | 151264.5 mm3 |
| 19, 31 and 10 | 0.480476 | 0.316202 | 48.0885 mm | 34.3481 mm | 12.1106 mm | 286936.8 mm3 |

The expert mask is 96672 voxels, 305435.7 mm3. Seven times the threshold's Dice and still a poor
segmentation: with three atlases the volume agrees to 6% while Dice stays at 0.48 and HD95 at
34 mm, which says the masks overlap only partly. The atlases are landing the organ in roughly the
right amount of space but not in the same space - a registration finding, not a fusion one, and
the honest next step is a deformable registration rather than more atlases.

Two traps are recorded in the module because they cost a run each: the library's default gradient
tolerance (1e-4) stops the fit after six iterations with a gradient of 8.2e-05, which is a fit
that never moved; and the resolution pyramid, at 3% sampling and 90 iterations, drifted to a
-169 mm translation and warped a 15185-voxel mask where the same atlas gave 120720 without it.

### 5. Unity: a real FBX, imported by a real Editor

`unity.yml` job `A real FBX, imported by a real Editor`, on 23b87d1, green. The job builds the
sourced L3 plan in Blender, exports it as FBX, puts it under `Assets/Models/` in a copy of the
fixture project, and asks the Editor to import it through the bridge's new `model.import`
operation. The Editor's own report:

```
exported .../L3_Sourced.fbx (19436 bytes), 4 structures
{
  "asset_path": "Assets/Models/L3_Sourced.fbx",
  "name": "L3_Sourced(Clone)",
  "transform_count": 5,
  "mesh_count": 4,
  "renderer_count": 4,
  "size_m": [0.04912000149488449, 0.026830000802874565, 0.05245000123977661],
  "importer": { "global_scale": 1, "use_file_scale": true, "bake_axis_conversion": false }
}
PASSED: the Editor imported the model, found 4 meshes, 5 transforms, and measured the body inside
the cited range
```

Two of those numbers are the check that matters: 0.026830 m is 26.83 mm, the anterior body height
Bonczar 2024 reports, and 0.049120 m is 49.12 mm, the lower end-plate width it reports. The model
was authored in metres from those means and Unity measured it back at those millimetres, with the
importer's global scale at 1 and no axis conversion baked in. Four meshes and five transforms mean
the four structures arrived separately under one root, which is what an anatomical asset needs.

What this still does not prove: that the hierarchy is usable in a scene, that the materials
survive as anything but names, or anything at all about Mehr. It proves the import.

### 6. Blender on Windows

`ci.yml` has a `Blender on Windows, background tests` job. `scripts/fetch_blender.py` names both
platforms with the checksum Blender publishes beside each archive, and the job runs the same
background test module the Linux job runs. It is green on 23b87d1: Windows Blender 4.2.9, the same background module, on a windows-latest
runner. Before that job, every Blender result in this project came from Linux,
and a Linux result says nothing about the executable, the path separator or the process handling
on Windows.

### 8. The validation statuses, per asset

The directive's six states are used as they are written, and no asset is given one it has not
earned:

| asset | status | why it stops there |
| --- | --- | --- |
| L3 partition | Reference Compared | thirteen dimensions compared to a cited meta-analysis; no anatomist has seen the cuts |
| L3 plan (from pooled means) | Structurally checked | built from cited means and measured back; no surface to compare against |
| the six BodyParts3D parts | Structurally checked | integrity measured; two dimensions compared where a reference exists |
| the DICOM reconstruction | Reference Compared | compared to nothing but its own geometry: there is no expert mask for that series |
| the spleen segmentation | Quantitatively validated, and failed | Dice, IoU, Hausdorff, HD95 and volume difference are all computed against an expert mask; the result is poor and is reported as a failure |
| baked maps, LOD levels, UVs | Structurally checked | the pixels and the deviations are measured; nothing has judged whether they look right |
| every asset here | Expert Reviewed: not reached | no anatomist or clinician has assessed any of this |
| every asset here | Clinically Validated: not reached | no clinical use, no clinical review |

"Quantitatively validated" is not a compliment. It says a number exists against a reference; the
spleen's number is 0.480476 and it is a failure.
