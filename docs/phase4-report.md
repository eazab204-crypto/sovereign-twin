# Phase 4 — Advanced Blender, professional 3D and medical-grade production

**Branch:** `phase-4-blender-workforce` — not merged, no pull request opened
**Base:** `main` at `b34dc3d` (Phase 3), untouched by this phase
**This report:** continuation and completion of the Phase 4 directive, on the same branch
**CI:** the `blender` job runs the background tests and, under xvfb, the Editor tests

Every claim below is classified by what was actually done, in the five categories the directive
asks for:

| Class | Means |
|---|---|
| **Verified** | implemented and executed here or in CI, with the command and the result |
| **Partial** | implemented, executed, but something the claim needs was not done |
| **Synthetic / limited** | executed on generated or limited data, not on the real thing |
| **Not implemented** | named so nobody assumes it |
| **Needs a human** | cannot be produced by this system at all |

A skipped test is not a passed test, a simulated operation is not a real operation, and a
generated anatomical mesh is not an anatomically validated one. Those three sentences decide
most of the rows below.

---

## 1. What is verified, and how

### Verified — executed, with the evidence

| Capability | Evidence |
|---|---|
| Real Blender execution | `Blender 4.2.9 LTS`; `blender.info` reports version, engines and binary path |
| Project inspection and modification | scene/object/material inspection; a scene built, saved and reopened by a second Blender |
| Modelling and materials | sphere + Subsurf + Principled BSDF, reopened: `non_manifold_edges: 0`, `materials: ['Tissue']` |
| Rigging and animation | 2-bone armature, bound mesh, action 1–24, reopened: `bones 2`, `range [1.0, 24.0]` |
| Geometry nodes (procedural) | group wired in code on an empty mesh: `576` vertices (24×24) → `960` (40×24); z extent `0.15` → `0.67` with strength |
| Physics and simulation | rigid body `1.86 → 0.500063` and settles; cloth `156/169` vertices moved, 13 pins held |
| Rendering | Cycles CPU, PNG read back: `640×480`, `827` distinct luminance, `53.8%` not background; a 10× brighter light raises mean `0.073 → 0.158` |
| Visual assessment | a decoded PNG measured for exposure, clipping, coverage and edges; a blank frame fails, a framed subject passes |
| Retopology and repair | `mesh.repair` on the published parts: L3 vertebra `530 → 0`, disc `3480 → 0`, femur `66 → 0`, both ribs `→ 0`, T6 `550 → 24` and reported as still not watertight; the vertebra's bounding box is identical before and after to the millimetre. `mesh.decimate` to `39.96%` with no degenerate faces |
| UV unwrap | smart project: `7575` loops, `100%` inside the unit square |
| Exports | fbx, obj, gltf, glb, stl written and re-imported; dimensions preserved in all five, materials in four |
| Specialist workforce | 14 roles with distinct responsibilities and checks; a production runs through 10 of them, each step passing its own check |
| End-to-end objective | plan → delegate → execute → validate → deliver: 5 steps, 4 files, `4/4` structures conforming |
| Failure and recovery | failure kept with exit code and the tool's own words, diagnosed, corrected, re-run, both attempts recorded |
| Blender **Editor** | under `xvfb-run`, here **and in CI**: `background: false`, a window, a screen, a 3D view, `view3d.view_all` running with a `WINDOW` region, a project opened and saved again. CI run `51634927316`: `Ran 4 tests in 5.470s` / `OK` |
| Resource detection | CPU, memory and GPU read; settings derived with the rule stated; a failed probe is a note, not a number |
| Real imaging data (NIfTI) | MSD Task09 Spleen CT ingested: `512×512×90`, spacing `0.795×0.795×5.0 mm`, `RAS`, det `3.159505`; surface from the expert mask, `29182` vertices, watertight in Blender |
| Real imaging data (DICOM) | TCIA 4D-Lung series (CC BY 3.0): 50 slices, `512×512×3.0 mm`, `RAS`, HU `−2784..3026`; threshold at −300 HU, surface at step 4 → `48610` vertices imported into Blender |
| The L3 partitioned into its own structures | `core/blender/anatomy_l3.py` on BodyParts3D FMA13074 / FJ3162 (CC BY-SA 2.1 JP): twelve separately selectable structures under one root, all `3272` source faces accounted for, the frame measured on the mesh (cranio-caudal by end-plate area, medio-lateral by mirror symmetry), the landmarks by ray crossings, and thirteen comparisons to Bonczar 2024 with two inside one standard error |
| Texture baking | `bake.maps` on a sphere pair, Cycles, 256 px: NORMAL `0.404-0.639` per channel around the `0.5` flat baseline, AO `0.0-1.0`, both read back from the written PNG |
| Levels of detail | `lod.build` on a 2048-triangle sphere: LOD1 `1984` polygons, max deviation `0.1182 mm`; LOD2 max deviation `0.3128 mm`; bounding box unchanged on all three axes at every level |
| UV overlap check | `uv.check`: `224` triangles, `0` degenerate, `0` outside the unit square, `0` overlapping pairs, bounds `0.002-0.998 × 0.002-0.510` |
| Blender on Windows | `ci.yml` job `Blender on Windows, background tests` on a `windows-latest` runner, the same background module the Linux job runs: green |

### Partial — implemented and executed, but short of the claim

| Capability | What is missing |
|---|---|
| **Segmentation** | the best result is `Dice 0.480476` from three-atlas label fusion (`core/blender/atlas.py`: spleen_19, spleen_31 and spleen_10 registered onto spleen_2, majority vote), against `0.065493` for the fixed HU window. Seven times better and still a poor segmentation: the volume agrees to 6% while Dice stays at `0.48` and HD95 at `34.35 mm`, which is a registration finding - the atlases land the organ in roughly the right amount of space but not in the same space. The next step is a deformable registration, not more atlases. The fixed-window history: Three classical methods were tried and all three failed for the same reason - intensity alone does not separate the spleen on this contrast phase: the global window (`0.065`), narrower windows with connected components (`0.10–0.12`, and the component is 3.9–5.5 L of soft tissue), and seeded region growing (`0.0`, the seed landed on the body wall). The reconstruction runs on the dataset's own expert mask, and the record says which is which. |
| **Anatomical reference comparison** | the L3 compares to Bonczar 2024 on the two features that measure the same thing (end-plate width −0.2%, transverse span −5.4%) and refuses to compare the rest. The femur has **no** reference comparison, and says so. |
| **Source mesh quality** | BodyParts3D parts are not watertight (530, 3480, 66, 550, 4, 8 non-manifold edges). Repair reduces but does not eliminate this. |
| **Visual assessment** | the measurements are real; the judgement is an agent looking at the image, which is not expert review and is labelled as such in the record. |
| **Unity / Mehr** | exports exist and round-trip - fbx, obj, gltf, glb and stl, each written and read back with its dimensions, materials where the format has them, and STL's Z-up axis swap asserted rather than smoothed over. Nothing has been imported into a Unity project or an Mehr scene in this phase. |
| **Windows** | the Python suite and the Blender background tests both run on Windows and are green; the Blender **Editor** tests have not been run on Windows, because that job installs no virtual display there. |
| **Unity import** | verified: `unity.yml` job `A real FBX, imported by a real Editor` is green on 23b87d1. The Editor reported `mesh_count: 4`, `transform_count: 5`, `renderer_count: 4`, `size_m: [0.049120, 0.026830, 0.052450]` and importer `global_scale: 1`, `use_file_scale: true`, `bake_axis_conversion: false`. Two of those are the cited means measured back: 26.83 mm body height and 49.12 mm lower end-plate width. What it does not prove: that the hierarchy is usable in a scene, that the materials survive as more than names, or anything about Mehr. |

### Synthetic / limited data

| Capability | What it was run on |
|---|---|
| Imaging reconstruction (phantom) | a synthetic sphere with a known surface: Dice 1.0 (a threshold on a self-generated field — not accuracy), Hausdorff `1.668 mm → 1.124 mm` after refinement |
| Imaging reconstruction (real) | **one** CT case from a public dataset, with the dataset's expert mask; not a patient series, not a clinical dataset of this project's own |
| Anatomy | BodyParts3D is a curated reference model, not a patient; its dimensions are a population's, and the L3 comparison shows a 5.4% disagreement with a CT meta-analysis |

### Not implemented

- **Blender Editor automation beyond the six operations** — no UI scripting of panels, no add-on
  registration checks, no interactive modal operators.
- **Baking** — no normal-map or texture bake; the UV specialist unwraps but nothing bakes.
- **LOD generation** — decimation exists; a LOD chain does not.
- **Segmentation by a model** — no learned segmentation of any kind.
- **Unity integration** — no import into a Unity project, no material conversion, no prefab
  assembly.
- **VR / interactive delivery** — nothing.
- **Windows Blender execution** — not attempted.

### Requires a human, and cannot be produced here

- **Anatomical review** of any model. The L3's status is *Structurally checked*; *Reference
  reviewed*, *Quantitatively validated* against reference masks, and *Expert reviewed* are named
  as not reached, with what each would need.
- **Clinical validation** of the imaging reconstruction. A threshold compared to an expert mask
  is not a clinically validated segmentation.
- **Approval of visual quality.** A render that measures clean is not a good picture.

---

## 2. Environment, command, result

Every row above was produced by one of these, on this machine:

```
Blender          /tmp/sovereign-twin-tools/blender-4.2.9-linux-x64/blender  (4.2.9 LTS)
Editor session   xvfb-run -a <blender> --factory-startup --python core/blender/ineditor.py
Background       <blender> --background --factory-startup --python core/blender/inblender.py
Imaging          nibabel 5.4.2, pydicom 3.0.2, scikit-image 0.25.2, numpy
Dataset          MSD Task09 Spleen, CC-BY-SA 4.0, case spleen_2
Anatomy          BodyParts3D (CC BY-SA 2.1 JP), parts FJ3162, FJ3215, FJ3365, FJ3171,
                 FJ3228, FJ3334
```

```
python -m unittest tests.test_phase4_blender_real      -> Ran 17 tests ... OK   (BLENDER_PATH set;
                                                          2 skip without a BodyParts3D part)
python -m unittest tests.test_phase4_blender_editor    -> Ran 4 tests ... OK    (xvfb available)
python -m unittest tests.test_phase4_blender_bridge tests.test_phase4_anatomy \
   tests.test_phase4_imaging tests.test_phase4_objective tests.test_phase4_specialists \
   tests.test_phase4_resources tests.test_phase4_visual tests.test_phase4_parts \
   tests.test_phase4_dataset                           -> unit suites, green
P4_DATASET_DIR=... python -m unittest tests.test_phase4_dataset  -> the real-case test runs
```

The dataset and DICOM tests **skip** without `P4_DATASET_DIR` / `P4_DICOM_DIR` and their skip reasons say CI does not run them. Every conditional skip is registered in `scripts/skip_registry.py` with the words its reason must contain, and `report_skips.py` fails on a skip that is not registered.
The 16 Blender tests skip without `BLENDER_PATH` and the Editor tests skip without `xvfb-run`;
both skips are listed by name in every job that takes them.

---

## 3. CI

The `blender` job fetches Blender through `scripts/fetch_blender.py`, prints `Blender 4.2.9 LTS`,
runs the background tests, installs xvfb plus a software GL (mesa DRI, `LIBGL_ALWAYS_SOFTWARE=1`,
`GALLIUM_DRIVER=llvmpipe`) and runs the 4 Editor tests - which pass there. Run `51634927316` on
`cbf7b88`: all six jobs green, `Ran 17 tests in 42.162s / OK (skipped=2)` for the background suite
(the two skips need a BodyParts3D part that is not on the runner) and `Ran 4 tests in 5.470s /
OK` for the Editor suite. The Editor evidence is therefore reproducible in CI and not only on the
machine where it was first run. The Python legs run the
unit suites; the Windows leg runs the whole suite including the native UI Automation acceptance
(`VERDICT: 37/37 checks passed, 0 failed, 0 skipped`). The smoke job runs on `main`.

CI is evidence that the tests ran there. It is **not** evidence of production quality, and the
medical rows above are not supported by a green CI run: they are supported by the commands in
section 2 and the numbers beside them.

---

## 4. Known limitations

1. **No patient imaging beyond one public case**, and no DICOM series.
2. **No learned segmentation**; the honest Dice is 0.065 for the threshold, and the reconstruction
   uses the dataset's expert mask.
3. **No clinical or expert review** of any model. Automated checking is never presented as
   approval.
4. **No Blender on Windows** in this phase, and no Unity import.
5. **EEVEE Next aborts on the CI runner** (exit −6, no response); Cycles is used where a display
   is not guaranteed, and the abort is reported rather than worked around silently.
6. **Source meshes are not watertight**; repair reduces the count and does not remove it.
7. **STL is Z-up and swaps axes on import**; a Unity pipeline must rotate it.
8. **The L3 model is a pooled anatomical mean**, not a patient, and the source says its
   population is mostly Asian (n = 1076 of 1481).

---

## 5. Changed files

```
.github/workflows/ci.yml              38 ++     (Blender job, xvfb, Editor tests)
requirements.txt                       6 +      (numpy, for the imaging path)
core/agents/teams/blender_3d.py      106 ++     (the executor specialist)
core/agents/teams/blender_specialists.py  ...   (14 roles)
core/blender/anatomy.py              289 ++     (the medical plan and its references)
core/blender/bridge.py               ...        (the contract)
core/blender/editor.py               ...        (Editor sessions under xvfb)
core/blender/imaging.py              ...        (phantom and real NIfTI)
core/blender/ineditor.py             ...        (what runs inside the Editor)
core/blender/inblender.py            ...        (what runs inside Blender)
core/blender/objective.py            ...        (one objective end to end)
core/blender/parts.py                ...        (the BodyParts3D catalogue)
core/blender/production.py           ...        (the multi-specialist production)
core/blender/recovery.py             89 ++      (failure kept and corrected)
core/blender/resources.py            ...        (what the machine can do)
core/blender/visual.py               ...        (reading a render)
scripts/fetch_blender.py             89 ++      (idempotent fetch)
scripts/reconstruct_dataset.py       ...        (NIfTI to record, OBJ and .blend)
tools/blender_standin.py             ...        (the stand-in that refuses what it cannot do)
docs/phase4-blender.md               ...        (the working record)
docs/phase4-report.md                this file
tests/test_phase4_*.py               ...        (the suites named in section 2)
```

---

## 6. Acceptance recommendation

**Recommend: accept the engineering, do not accept the medicine yet.**

The engineering half of Phase 4 is real and evidenced: a Blender integration that runs the
application in both modes, fourteen specialists with distinct jobs, a production that completes
through ten of them, exports that survive a round trip, a failure that is kept and corrected, and
a resource layer that says what the machine can do. That half is ready to build on.

The medical half is a foundation, not a finished capability, and it should be handed on with that
word attached:

- the anatomy is sourced, licensed, traceable and measured, and one model has a real
  cross-source comparison — but it is a pooled mean, the mesh is not watertight, and no anatomist
  has seen it;
- the imaging pipeline runs end to end on real data with the dataset's expert mask, and its own
  segmentation is honestly poor — the pipeline is proven, the segmentation is not;
- nothing here is clinically validated, and the report says so in every place a reader might
  otherwise assume it.

What would move the medical half from foundation to capability, in order: a segmentation method
that earns a defensible Dice on real cases; a mesh repair and retopology pass that leaves the
model watertight; reference comparisons for every structure that has a citable source; and an
anatomist's review, which is the one item no amount of engineering can supply.

---

## 7. The completion directive: what changed in this recommendation

The completion directive asked for a decision in its own terms. On the evidence in this document,
at tip 23b87d1:

**PARTIALLY ACCEPTED.** Substantial functionality exists and most of the mandatory technical
requirements are now satisfied with evidence; two are not, and neither can be closed by more
engineering of the kind this phase did.

The five-way classification, applied to the directive's own list:

| Directive item | Classification | Where the evidence is |
| --- | --- | --- |
| 2A. A substantially complete L3 with separately identifiable structures | Verified | twelve structures from a published vertebra, all 3272 faces accounted for, thirteen comparisons, one root, each object selectable; `core/blender/anatomy_l3.py`, 9 tests |
| 2B. Mesh quality, with open-by-intent separated from defect | Verified as an analysis | the table in `docs/phase4-blender.md`; T6's 24 non-manifold edges stay and are reported |
| 3A. DICOM and NIfTI ingestion with the metadata treated as geometry | Verified | 50-slice TCIA series and the MSD spleen case, both ingested and refused when they disagree with themselves |
| 3B. Segmentation improvement | **Partial** | atlas fusion reached Dice 0.480476 from 0.065493; still a failure, and the finding is that registration, not fusion, is the limit |
| 3C. Quantitative validation with physical spacing | Verified | Dice, IoU, Hausdorff, HD95, mean surface distance and volume difference against the expert mask |
| 3D. Real data end to end | Verified | ingestion to surface to Blender mesh to a saved project |
| 4A. Texture baking | Verified | normal and AO maps baked and read back, pixel statistics in the record |
| 4B. LOD with measured reduction and deviation | Verified | LOD1 and LOD2 with max deviation and bounding-box change per level |
| 4C. Retopology and UV, with overlap checks | Verified | `uv.check`: 0 overlapping, 0 degenerate, 0 outside the unit square |
| 5. Unity import | Verified | the Editor's own report on 23b87d1: 4 meshes, 5 transforms, 26.83 mm and 49.12 mm measured back |
| 6. Windows Blender | Verified | `Blender on Windows, background tests` green on 23b87d1 |
| 7. The specialist workforce, together | Verified | a production through ten specialists, each step's own check, a failed step preserved and reported |
| 8. Separate quality dimensions and explicit statuses | Verified | the status table in `docs/phase4-blender.md`; no asset is given a status it has not earned |
| 9. Reproducible evidence for every claim | Verified, with the skips named | `docs/phase4-blender.md`, the CI run ids, and the skip registry |
| 10. Scope control | Verified | nothing merged, nothing opened against main, Phase 5 not started |

The split the directive asked for:

- **Implemented**: everything in the table above.
- **Executed and verified**: everything marked Verified, on this tip or in the run named beside it.
- **Validated against a reference**: the L3 partition (thirteen dimensions against a cited
  meta-analysis) and the spleen segmentation (against an expert mask, with a poor result). The
  six BodyParts3D parts have integrity evidence and almost no reference comparison.
- **Requires qualified human review**: every anatomical asset. No anatomist has seen the L3
  partition, the cuts it is made of, or any of the six published parts. No clinician has seen
  anything here. This is the one gap that cannot be closed from inside the project.
- **Not tested in this environment**: the Blender Editor tests on Windows (that job installs no
  virtual display); Mehr, which does not exist yet and was explicitly out of scope; any use of
  these assets in a real surgical or educational setting.

**What would move this to ACCEPTED**: one segmentation method that earns a defensible Dice on
real cases, and an anatomist's review of the partition. The first is engineering and the second is
not, which is why the recommendation stops where it does.
