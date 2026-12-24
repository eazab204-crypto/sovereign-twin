# Kidney, test 2: built from a field, no source mesh

Test 1 built the kidney from BodyParts3D's published meshes. This test builds a kidney surface
with no third-party geometry in the scene at all: a signed distance field in
`core/blender/kidney_sdf.py`, sampled on a 1.2 mm grid and surfaced with marching cubes, then
scaled, meshed in Blender, and reduced to two levels of detail. No downloaded model, no scanned
mesh, no BodyParts3D, HRA or Z-Anatomy geometry is loaded anywhere in this build.

## What every number traces to

| Dimension | Right (mm) | Left (mm) | Source |
| --- | --- | --- | --- |
| Pole to pole length | 108.50 | 111.30 | Glodny et al. 2009, BMC Urology 9:19, mean LPP 108.5 +/- 12.2 (right), 111.3 +/- 12.6 (left), CC BY 2.0 |
| Width | 57.15 | 57.54 | measured from the test-1 meshes (no external reference) |
| Thickness | 47.15 | 40.59 | measured from the test-1 meshes (no external reference) |
| Hilum below upper pole | 47.72 | 52.97 | measured from the test-1 meshes (no external reference) |
| Orientation (pole axis vertical, hilum medial) | - | - | textbook description |

Only the length has an external reference. Width, thickness and hilum height are carried over
from test 1's meshes, so they are a copy of a measurement, not a measurement against anatomy.
That is why this build cannot claim more than **Reference Compared**.

## Shape parameters that are guesses

`bend`, `hilum_depth`, `hilum_radius_fraction` and `taper` in `kidney_sdf.py` were set by eye
against the four BodyParts3D viewer screenshots and then tuned until the field's form read as a
bean with a medial dent. They are **tuned values, not references**. No published measurement of
renal curvature or hilum depth was used.

## Measured result

Measured with the same code path as test 1 (`kidney_sdf.measure`, the profile-based hilum
locator described in the module).

| | Right | Left |
| --- | --- | --- |
| Length, pole to pole | 108.50 mm (target 108.50) | 111.30 mm (target 111.30) |
| Width | 57.15 mm (target 57.15) | 57.54 mm (target 57.54) |
| Thickness | 47.15 mm (target 47.15) | 40.59 mm (target 40.59) |
| Hilum below upper pole | 47.35 mm (target 47.72, -0.37) | 59.74 mm (target 52.97, +6.77) |
| Level 0 | 1298 verts / 2592 faces | 946 verts / 1888 faces |
| Level 1 (0.25) | 326 verts / 648 faces, max 3.667 mm, mean 1.505 mm | 238 verts / 472 faces, max 4.399 mm, mean 1.841 mm |
| Level 2 (0.05) | 66 verts / 128 faces, max 3.291 mm, mean 1.783 mm | 49 verts / 94 faces, max 3.907 mm, mean 2.157 mm |

Length, width and thickness agree exactly because they are the inputs to an anisotropic scale:
they are the build's definition, not a result. The hilum height is the one measured quantity that
is not forced, and the left kidney misses its target by 6.8 mm. The solver that places the dent
converged for the right kidney (-0.37 mm) and did not for the left; the left kidney is the thinner
of the two (40.59 mm) and its medial profile peaks at a different height than the dent parameter
asks for. It is recorded here as a miss rather than tuned away silently.

## Renders

Three stills (anterior, medial, inferior) and a 40-frame turntable, all from one camera fitted to
the geometry: 60 mm lens, distance solved to 0.453 m so the combined box covers 0.75 of the frame
height at the widest angle of the orbit, minimum corner margin 0.2106 (stills) and 0.1764
(turntable), dark world at 0.03. Every image was measured before delivery: standard deviation
0.168 to 0.206, no pixel at clipping white.

## Judgement against test 1

Test 1's surfaces are a 99%-reduced BodyParts3D mesh: they carry real anatomical landmarks (the
hilum, the poles, the ureter's origin) because they were traced from an actual body, but the
reduction leaves faceting, and test 1's level-2 subdivision manufactured creases that looked like
lobulation.

Test 2 is smooth by construction, has no faceting and no invented creases, and its four LODs are
measured. It is also, in the parts that matter anatomically, invented: the hilum is a sphere
subtracted from an ellipsoid, there are no calyces, no sinus, no vessels, and the shape parameters
are eye-tuned. It is a **better-looking surface and a weaker anatomical object** than test 1.

Neither test can support a clinical or measurement claim. Test 1 is a decimated real mesh at
reference-compared accuracy for length; test 2 is a synthetic surface whose only external number
is its length. If a real kidney surface is needed, the route remains a licensed imaging dataset
with recorded provenance, not either of these.
