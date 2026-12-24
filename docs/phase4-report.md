# Phase 4 — Advanced Blender, professional 3D and medical-grade production

**Branch:** `phase-4-blender-workforce` (not merged; no pull request opened)
**Code tip when this report was written:** `b2cb129a85fa70caff4294f32fe92c5a365247de`
**Branch tip carrying this report:** the commit that adds this file, one commit later
(the repository log is the authority; a SHA cannot name the commit that contains it)
**Base:** `main` at `b34dc3d` (Phase 3 merged), untouched by this phase
**CI:** run `51621021703` on `b2cb129` — all six jobs green
**Commits on the branch:** 22

Every claim below was produced by running the thing described, in this environment or in CI.
Where something was not run, the section says so and says why.

---

## 1. Architecture

```
core/blender/bridge.py        builds the request, runs Blender, reads the response
core/blender/inblender.py     runs INSIDE Blender: bpy, bmesh, mathutils, stdlib only
tools/blender_standin.py      same contract without Blender - and refuses what it cannot do
scripts/fetch_blender.py      idempotent fetch; prints the binary path; version and URL in-repo
core/blender/anatomy.py       the medical plan: references, dimensions, confidence, unbuilt
core/blender/imaging.py       the imaging workflow and its stated limitation
core/blender/objective.py     one objective: plan, delegate, execute, validate, deliver
core/blender/recovery.py      a failure kept, diagnosed, corrected, re-run
core/agents/teams/blender_3d.py  the workforce specialist that runs the tool
```

`inblender.py` carries `# host-import: this module runs inside Blender` and the import checks
skip it visibly rather than pretending it was imported. A response missing a field, naming an
unknown implementation or status is refused; a process that wrote no response is a failure
carrying its exit code.

Two facts about Blender shaped the design and both are in the docs with the measurements
behind them: a workflow must be **one** Blender with a sequence (a second process opens a fresh
empty scene), and writing a modifier socket does **not** re-run a geometry-nodes group in
background mode (`update_tag` and `view_layer.update()` were both measured; re-assigning
`modifier.node_group` works).

## 2. Acceptance, item by item

| Item | Classification | Evidence |
|---|---|---|
| **A.** Phase 0–3 regression | tested | The whole pre-existing suite runs in every Python leg and on Windows. `tests/test_phase0_stabilization.py` gained the host-import marker support and 2 tests. 2633 tests in the tree, 2590 collected by discovery. |
| **B.** Real Blender integration | tested | `blender.info` reports 4.2.9 LTS and the binary path; detection, execution, project/scene/object inspection, modification, save and reopen by a second Blender. `Ran 14 tests ... OK` in the `Blender, background tests` job. |
| **C.** Modelling and materials | tested | Sphere + Subsurf + Principled BSDF, saved, reopened, `mesh.validate` → `non_manifold_edges: 0`, `materials: ['Tissue']`. |
| **D.** Rigging and animation | tested | Armature with 2 bones, mesh bound, action over frames 1–24, reopened: `bones 2`, `range [1.0, 24.0]`. |
| **E.** Procedural generation | tested | Geometry-nodes group wired in code onto an empty mesh; `vertices 576` (24×24) → `960` (40×24) after one parameter, z extent 0.15 → 0.67 with strength. |
| **F.** Physics and simulation | tested | Rigid body falls 1.86 → 0.500063 and settles; cloth moves 156/169 vertices with 13 pins held. |
| **G.** Rendering | tested | Camera and lights configured, Cycles CPU render, PNG read back: 640×480, 827 distinct luminance values, 53.8% not background; a 10× brighter light raises mean luminance 0.073 → 0.158. |
| **H.** Medical modelling | **partially tested** — built, measured, not clinically reviewed | L3 vertebra from Bonczar et al. 2024 (CC BY 4.0, Table 4): 4 structures, 4/4 conform, watertight, deviations 0.0–0.0007 mm. Status **Structurally checked**; the arch, processes, disc and ligaments are **not built** and each is listed with its reason. |
| **I.** Medical imaging | **partially tested** — workflow implemented, run on a synthetic phantom, **not** on patient data | `LIMITATION` names the four steps not executed: reading real DICOM/NIfTI, orientation from a real affine, segmenting real tissue, validation against reference masks. Phantom: Dice 1.0 (threshold on a self-generated field — not quoted as accuracy), Hausdorff 1.668 mm → 1.124 mm after refinement; the surface arrives in Blender watertight. |
| **J.** Visual quality | tested, with the visual judgement separated | Two real preview renders; technical checks and a written visual assessment are kept apart in `docs/phase4-blender.md`. The renders are honest about being four primitives and are not claimed as illustration. |
| **K.** Autonomous workflow | tested | Objective "deliver a validated L3 vertebra…": 5 planned steps, delegated to the `blender_3d` specialist, executed in one Blender, validated 4/4, render + `.blend` + provenance + run record delivered. |
| **L.** Failure and recovery | tested | A reproducible failure kept with its evidence (exit 3, the tool's own words), diagnosed, corrected and re-run to success; both attempts in one record. |
| **M.** CI and testing integrity | this document | See §3 and §4. |

## 3. Test classes, and the job that runs each

| Class | Count | Where it runs | What it proves |
|---|---|---|---|
| Unit | 41 in the Phase 4 modules (bridge 14, anatomy 11, imaging 11, objective 5) | every Python leg, and Windows | the contract, the provenance rules, the refusals, the metrics |
| Integration (host, no Blender) | part of the above | every Python leg | the stand-in speaks the contract and refuses what only Blender can do |
| **Blender background** | 14 | `Blender, background tests` only | real execution: modelling, rigging, E, F, G, H, I, K, L |
| **Blender Editor** | **0** | — | **no Editor/GUI run exists in this phase.** Everything is `--background`; there is no automated UI session against Blender. |
| Rendering | 2 | `Blender, background tests` | a real Cycles render, and the pixels read back rather than the file's existence |
| Medical reconstruction | 2 | `Blender, background tests` | the L3 build+measure and the phantom surface reaching Blender |
| End-to-end | 1 | `Blender, background tests` | the whole objective, delivered |

Skips are never passes: the 14 Blender tests skip with a stated reason where there is no
`BLENDER_PATH`, `scripts/report_skips.py` lists every skip and its reason in each job, and the
`blender` job is the one that runs them for real.

## 4. CI

Run `51621021703` on `b2cb129`:

- Python 3.10 — success
- Python 3.11 — success
- Python 3.12 — success
- Windows, Python 3.10 — success (including the native UIA acceptance suite: `VERDICT: 37/37 checks passed, 0 failed, 0 skipped`)
- Blender, background tests — success (fetches Blender with `scripts/fetch_blender.py`, prints `Blender 4.2.9 LTS`, runs the 14 real tests)
- Docker image builds — success
- Smoke test on Windows, Python 3.12 — skipped by design on a branch push; it runs on `main`

A successful CI run is **not** offered as production evidence: the Blender evidence above comes
from the Blender job running the real binary, not from a green Python leg.

## 5. Known limitations and what is not claimed

1. **No patient imaging.** No DICOM/NIfTI reader is installed and no dataset with a recordable
   licence was available. Item I is a workflow proven on a synthetic phantom, and its record
   says so on every result.
2. **No expert anatomical review.** The L3 model's status is *Structurally checked*. It is not
   reference-reviewed by a person, not quantitatively validated against reference masks (none
   exist here, so no Dice or Hausdorff against anatomy can honestly be computed), and not
   expert reviewed.
3. **No Blender Editor run.** All Blender work is background. Nothing here demonstrates the
   GUI, add-on interaction or Editor-only operators.
4. **EEVEE Next aborts headless.** Observed in CI as exit -6 with no response. It does not
   reproduce in every environment — it rendered here in 35 s — so the project asks for Cycles
   where a display is not guaranteed and reports the abort when it happens.
5. **The anatomical model is a pooled mean, not a patient.** The source's own limitation is
   carried in the record: mostly Asian population (n = 1076 of 1481), pooled across studies.
6. **Two of the pedicle's three dimensions are measured; the third is assumed** at 10 mm and
   labelled as assumed.

## 6. Changed files

```
 .github/workflows/ci.yml            |  38 ++
 README.md                           |   9 +-
 core/agents/teams/blender_3d.py     | 106 ++++
 core/blender/anatomy.py             | 289 +++++++++
 core/blender/bridge.py              | 222 +++++++
 core/blender/imaging.py             | 282 +++++++++
 core/blender/inblender.py           | 1157 +++++++++++++++++++++++++++++++++++
 core/blender/objective.py           | 171 ++++++
 core/blender/recovery.py            |  89 +++
 core/unity/provenance.py            |  31 +-
 docs/phase1-host-agent.md           |   2 +-
 docs/phase4-blender.md              | 346 +++++++++++
 scripts/fetch_blender.py            |  89 +++
 sovereign-twin-phase1-report.md     |  34 +-
 tests/test_phase0_stabilization.py  |  57 +-
 tests/test_phase4_anatomy.py        |  99 +++
 tests/test_phase4_blender_bridge.py | 147 +++++
 tests/test_phase4_blender_real.py   | 338 ++++++++++
 tests/test_phase4_imaging.py        |  94 +++
 tests/test_phase4_objective.py      |  56 ++
 tools/blender_standin.py            | 112 ++++
```

## 7. Reproducing it

```
python scripts/fetch_blender.py --dest /tmp/tools      # prints the binary path
export BLENDER_PATH=$(python scripts/fetch_blender.py --dest /tmp/tools | tail -1)
python -m unittest tests.test_phase4_blender_real -v   # the 14 real tests
python -m unittest tests.test_phase4_blender_bridge tests.test_phase4_anatomy \
                  tests.test_phase4_imaging tests.test_phase4_objective
python scripts/phase1_numbers.py --check               # the numbers this report quotes
```

The Blender binary is never stored in the repository: `scripts/fetch_blender.py` records the
version and the download URL and re-running it is a no-op when the binary is already there.
