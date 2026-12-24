# Kidney iteration 2: renal sinus, collecting system, topology

Incremental refinement of the model in `assets/kidney_synthetic/synthetic.blend`, on branch
`phase-4-kidney-synthetic`. Nothing was rebuilt from the shape field; the kidney meshes that were
already there were cut and added to.

## What changed, object by object

| Object | Change | Result |
| --- | --- | --- |
| `Kidney_Right` | A sinus cavity field subtracted with an exact boolean | 14200 verts / 28396 faces before, 14537 / 28593 after |
| `Kidney_Left` | The same, at its own dimensions | 13292 / 26580 before, 13609 / 26776 after |
| `Collecting_System_Right` | New object: trunk, 3 major calyces, 6 minor calyces, 6 papillae, one continuous field | 6190 verts / 12376 faces |
| `Collecting_System_Left` | The same | 6212 verts / 12420 faces |
| `Renal_Pelvis_Right/Left`, `Ureter_Right/Left` | Unchanged, and still separate editable objects | 898 / 912 and 994 / 1008 each |
| `Topology_Right/Left` | New wireframe copies for the topology view, hidden in the render by default | - |

The camera, the lights, the world and the materials are unchanged. The sinus faces are given a
second material so the interior can be told apart from the surface.

## The sinus

The sinus is a cavity, not a depression: a chamber inside the kidney (centre x=+2 mm, radii 16 mm
medio-laterally, 26% of the thickness, 30% of the length) joined to the surface by a narrower neck
(centre x=-20 mm, radii 12 mm, 19% of the thickness, 15 mm). The union of the two is subtracted
from the kidney, so the result has an interior wall and exactly one opening, at the hilum.

Assumption, recorded: the chamber's size and the neck's diameter are a modelling choice. I did not
find a measured sinus depth in a source I can cite in this pass, so the numbers are not presented
as measurements.

## The collecting system

One continuous field per kidney: a trunk that reaches into the pelvis's open end, forking into a
superior, a middle and an inferior major calyx, each carrying two minor calyces, each ending in a
rounded papilla. The branches are unioned with a smooth seam, so the forks are continuous surfaces
rather than cylinders laid over one another.

Recorded assumptions:
- Three major calyces and two minor calyces on each: a modelling choice. The textbook range of
  minor calyces is about 7 to 14 per kidney, and this model has 6.
- Calyx widths (major about 6-8 mm, minor about 3-4 mm) are textbook ranges, not verified against a
  citation in this pass.
- The calyces are placed inside the sinus by construction; they are not fitted to a specimen.
- The pelvis and the calyx trunk are connected by telescoping, not by a welded junction: the trunk's
  end sits inside the pelvis's lumen. Both objects remain separately editable.

## Topology

The kidney surfaces remain triangle meshes: 28304 and 26498 triangles, with 163 and 170 quads left
over from the boolean. QuadriFlow was attempted three times - plainly, with a context override, and
after recalculating normals - and refused each time with its own warning: "QuadriFlow: The mesh
needs to be manifold and have face normals that point in a consistent direction". The mesh is
manifold by every check I can run (zero non-manifold edges, zero boundary edges, zero
self-intersecting face pairs), so the refusal is on a condition the operator checks and my checks do
not reproduce. The triangles are retained because forcing quads was not possible with the tool
available, not because they were judged better.

The pelvis, ureter and topology wireframe objects are quad tubes with triangle caps.

## Validation

- Every mesh object: 0 non-manifold edges, 0 boundary edges, 0 self-intersecting face pairs.
- Collecting system stays inside the kidney: z from -24.6 to +37.8 mm on the right and -29.2 to
  +34.4 mm on the left, against poles at +/-54.2 and +/-55.6 mm.
- The pelvis and ureter are unchanged and still separate objects, still connected to the trunk.
- Renders: anterior, posterior, medial, lateral, a hilum close-up, a bisected view showing the sinus
  and the collecting system, and a wireframe topology view. Every image measured before delivery:
  standard deviation 0.040 (the wireframe view, which is mostly background) to 0.253, no pixel at
  clipping white.

## Still wrong, and not hidden

- The sinus reads as a shallow scalloped hollow in the cut face, not a deep chamber with a narrow
  neck. The neck is there; it is not convincing.
- The calyces are a regular three-branch tree. Real collecting systems are irregular, and there are
  no fornices, no infundibula and no variation between the two kidneys beyond size.
- The papillae are rounded tips on the minor calyces, not modelled papillary ducts or areas cribrosa.
- No vessels, no cortex-medulla boundary, no capsule.
- Accuracy claim unchanged: **Reference Compared** for the external form, and no claim at all for
  the internal structures beyond "textbook arrangement, sizes uncertain".
