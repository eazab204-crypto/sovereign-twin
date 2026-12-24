# Kidney iteration 3: a deeper sinus, and quads

Applied to `assets/kidney_synthetic/synthetic.blend` on `phase-4-kidney-synthetic`. The kidney was
not rebuilt from its shape field. The sinus carve was redone from the pre-carve state
(`synthetic-cycle1.blend`) because a boolean cavity cannot be deepened in place - that is the one
step that starts from an earlier file, and everything else that was already correct (silhouette,
poles, pelvis, ureter, calyces) was carried through.

## The sinus

| | Iteration 2 | Iteration 3 |
| --- | --- | --- |
| Chamber centre (mm) | x=+2, z=hilum+4 | x=+4, z=hilum+3 |
| Chamber radii (mm) | 16, 26% of thickness, 30% of length | 19, 28% of thickness, 34% of length |
| Neck centre (mm) | x=-20 | x=-25 |
| Neck radii (mm) | 12, 19% of thickness, 15 | 10, 15% of thickness, 11 |
| Smooth-union radius (mm) | 4 | 5 |

The chamber is bigger and reaches further in; the neck is smaller and further out, so the hilum is
a doorway rather than the side of a bowl. The union is smoothed over 5 mm, so the passage from the
opening into the chamber is a curve and not a step.

Sizes are a modelling choice. No measured sinus depth is cited, and none is claimed.

## Topology

The kidney surfaces are now **all quads**: 22258 quads on the right, 20874 on the left, zero
triangles, zero non-manifold edges, zero boundary edges, zero self-intersecting face pairs. The
route was: carve, merge doubles, dissolve degenerate faces, delete loose geometry, recalculate
normals outward, then a voxel remesh at 1.0 mm, which produces quads directly. Deviation from the
pre-remesh surface: max 1.072 mm and 0.985 mm, mean 0.456 mm and 0.459 mm.

The cost is honest: the quads follow the voxel grid, so the edge flow is a uniform lattice rather
than an anatomical flow along the poles and the hilum. The topology close-up shows it. That is a
worse quad layout than a good retopology and a better mesh than a triangle soup.

### Why QuadriFlow failed - the investigation

QuadriFlow was tested four ways on this model, and once on a control:

| Surface | Result |
| --- | --- |
| A UV sphere, subdivided (7938 verts) | **converted**, 797 quads - the operator works in this headless build |
| The kidney before any boolean (marching cubes, 28396 tris) | refused: "needs to be manifold and have face normals that point in a consistent direction" |
| The kidney after the sinus boolean (28593 tris) | refused |
| The same, after merging doubles, dissolving degenerate faces and recalculating normals | refused |
| The same, after a 1.0 mm voxel remesh (34660 quads) | refused |

Diagnostics on the mesh it refuses: one connected component, zero non-manifold edges, zero
non-manifold vertices, zero boundary edges, zero wire edges, no loose vertices, no degenerate edges.
It did have 6 to 8 zero-area faces and 6 to 7 duplicated vertex positions, and most faces pointed
inward before the normals were recalculated; cleaning all of that did not change the outcome. So the
failure is in the operator's own precondition check, not in the settings and not in the mesh
conditions this project can measure. It is not a limitation of the tool being unavailable: the
sphere converts.

## The lines outside the kidney in the iteration-2 topology render

Diagnosed, and they were real geometry: the wireframe copies were made from the uncleaned
boolean mesh, which carried zero-area faces and duplicate vertices, and the Wireframe modifier turns
a degenerate face into a spike. The iteration-3 topology objects are rebuilt from the cleaned quad
mesh and rendered on their own, with no other geometry in the scene and on a light background so the
evidence is visible.

## Validation

- Every mesh object: 0 non-manifold edges, 0 boundary edges, 0 self-intersecting face pairs.
- Collecting system inside the kidney: z -24.6 to +37.8 mm (right), -29.2 to +34.4 mm (left),
  against poles at +/-54.2 and +/-55.6 mm.
- Sinus faces carry a second material: 807 faces on the right, 703 on the left.
- Renders: anterior, posterior, medial, lateral, hilum close-up, bisected sinus with the collecting
  system, topology (kidney alone), and a topology close-up. Standard deviation measured on every
  image before delivery: 0.158 to 0.252.

## Still wrong

- The sinus is deeper, but from the medial view it still reads as a hollow with a rim rather than a
  cavity with a narrow neck.
- Quad flow follows the voxel lattice, not the anatomy.
- Six minor calyces per kidney against a textbook 7 to 14; no fornices, no infundibula.
- No vessels, no cortex-medulla boundary, no capsule.
- Accuracy claim unchanged: Reference Compared for the external form; the internal structures are a
  textbook arrangement with uncertain sizes and no claim beyond that.
