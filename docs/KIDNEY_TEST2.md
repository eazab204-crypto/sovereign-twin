# Kidney test 2, second build: a swept tube, fitted to the source silhouette

The first build was an ellipsoid with a dent pushed into it. It rendered as an egg, and the
eye-tuned scalars were the reason. This build replaces that model with the form the anatomy has:
a spine curve bowing laterally, a cross-section swept along it, and a medial radius that follows
its own, much more concave profile over the hilum's span. The medial border is a second curvature,
not a dent in the first.

## How the form was fitted: the silhouette table

`scripts/kidney_silhouette.py` reads the part's silhouette out of the BodyParts3D viewer
screenshot `cloud-browser-20261224-204657-58c3f9ef.png` (the yellow part on the white canvas; the
viewer chrome is grey, blue or black and never passes the mask), takes its long axis from the first
principal component, and measures the width at ten heights along that axis. The same ten widths are
measured on the built surface in the anterior view. Both are divided by the object's own length, so
the comparison is of shape, not size.

| height (tenths, low to high) | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| source, width/length | 0.3249 | 0.4293 | 0.4688 | 0.4672 | 0.3187 | 0.3116 | 0.4618 | 0.4595 | 0.4174 | 0.3645 |
| built right | 0.3370 | 0.4437 | 0.4916 | 0.4875 | 0.4153 | 0.3476 | 0.4121 | 0.4523 | 0.4159 | 0.3285 |
| built left | 0.3244 | 0.4372 | 0.4826 | 0.4781 | 0.4091 | 0.3436 | 0.4064 | 0.4441 | 0.4099 | 0.3139 |

Mean absolute difference, as a fraction of length: **0.0297** right, **0.0284** left, which is
about 3.2 mm and 3.2 mm of width on average. Both compared end to end in the
same direction, so the agreement is not an artefact of flipping the profile.

The source's own notch - widths falling to 0.3187 and
0.3116 in the fifth and sixth tenths - is what the medial radius
profile had to reproduce. The first build had no notch in its profile at all; this one does.

## Measured result

| | Right | Left |
| --- | --- | --- |
| Length, pole to pole | 108.50 mm (target 108.50) | 111.30 mm (target 111.30) |
| Width | 57.15 mm (target 57.15) | 57.54 mm (target 57.54) |
| Thickness | 47.15 mm (target 47.15) | 40.59 mm (target 40.59) |
| Hilum below upper pole | 47.64 mm (target 47.72) | 53.05 mm (target 52.97) |
| Level 0 | 14200 verts / 28396 faces | 13292 verts / 26580 faces |
| Level 1 (0.25) | 3551 verts / 7098 faces, max 0.909 mm, mean 0.323 mm | 3324 verts / 6644 faces, max 0.919 mm, mean 0.328 mm |
| Level 2 (0.05) | 711 verts / 1418 faces, max 0.895 mm, mean 0.476 mm | 666 verts / 1328 faces, max 0.911 mm, mean 0.489 mm |

Length, width and thickness agree because they are the inputs to the anisotropic scale. The hilum
height is the one measured quantity that is not forced by construction, and both kidneys now land
within 0.1 mm of their targets. Getting there took a measurement fix, not a shape fix: the hilum
is located as the height where the medial edge of the silhouette is least far from the midline,
interpolated between bins, and looked for only in the middle of the kidney because both poles also
approach the midline. Earlier versions of that locator found a pole and drove the dent off the end
of the kidney.

## What this is still not

- No calyces, no renal sinus, no vessels, no pelvis. The hilum is a hollow, not a doorway.
- Width, thickness and hilum height are copied from test 1's BodyParts3D meshes, not from anatomy.
- The shape parameters were fitted to one screenshot's silhouette, which is a 2D projection from
  one viewpoint. A shape that matches that projection is not necessarily the shape that cast it.
- Accuracy claim: **Reference Compared**, and nothing higher.

## The scene

`assets/kidney_synthetic/synthetic.blend` is the working state for the repair loop: two named
meshes in a `Kidney` collection, one material, three named lights, and one camera whose transform
was solved once and stored. `scripts/kidney_synthetic_render.py` renders from that stored camera
without refitting it, so two renders of the same scene differ only by what was changed between
them.
