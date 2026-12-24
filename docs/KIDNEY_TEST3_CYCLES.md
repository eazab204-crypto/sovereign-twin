# Test 3: the repair loop, and its cycles log

Test 3 is the repair loop with the user in it. He looks at the kidney, gives changes in his own
words, the changes are applied to the saved scene, it is re-rendered from the identical camera,
and he looks again. This file is the log of those cycles.

## How a change is applied

1. The saved scene, `assets/kidney_synthetic/synthetic.blend`, is the working state. A change is
   an edit to that file, not a re-run of the build script.
2. The build script is re-run only when a change makes the existing geometry unusable - for
   example a change to the pole-to-pole length, which is baked into the vertex positions. When
   that happens, the entry says so and says why.
3. Only what the change names is touched. A change to the hilum does not re-tune the lights, the
   camera or the material.
4. Every cycle records the request in his words, what was done, which objects and parameters were
   touched, whether it was an edit or a rebuild, the wall-clock time, and the before and after
   render from the identical camera.

## Entry 0: the scene as handed over

- Request: none yet. This is the state test 3 starts from.
- Scene: `Kidney_Right` (14200 verts / 28396 faces) and `Kidney_Left` (13292 verts / 26580 faces),
  collection `Kidney`, material `Kidney_Surface`, lights `Studio_Key`, `Studio_Fill`,
  `Studio_Rim`, world `Studio_World` at 0.03, camera solved to 0.4533 m at 60 mm for 0.75 of the
  frame height.
- No modifiers on either object. No empties. Both objects sit at the origin with unit scale, and
  each carries its build parameters as the custom property `build_parameters`.
- Levels of detail are exported files beside the scene, not objects in it: level 1 at 0.25 and
  level 2 at 0.05 of the face count, measured against level 0.
- Renders: `kidney3-anterior.png`, `kidney3-medial.png`, `kidney3-inferior.png`, and a 24-frame
  turntable. All from the stored camera.
- Time: the second build was about 40 minutes of work from the egg to these renders, including
  the silhouette reader, the shape model and the measurement fix.
- Open gap: from the medial view the hilum reads as a broad hollow in the shading, not as a
  rimmed cavity, and the pelvis is not modelled at all.

## Entry 1: the doctor's opening brief

- Request (his words, abridged to the requirements that changed the model): "Do NOT produce a
  generic oval, egg-shaped object, or a simple smooth blob"; represent "superior and inferior
  poles, anterior and posterior surfaces, medial and lateral borders, characteristic lateral
  convexity, medial concavity and clearly defined renal hilum, appropriate kidney proportions and
  asymmetry, anatomically plausible renal pelvis and proximal ureter, where included"; "use actual
  editable geometry, not merely materials or shading tricks"; "separate anatomical structures into
  editable objects when appropriate"; "multiple inspection views: anterior, posterior, medial and
  lateral"; inspect the geometry, correct what is wrong, render again, and name the uncertainty
  rather than fill it in.
- Mode: **edit**, not rebuild. The kidney meshes were already built; the brief asks for a
  modification of the existing model, and the vertex positions are the model.
- What was touched:
  1. `Kidney_Right` and `Kidney_Left` - an incremental displacement of the hilum. Vertices within
     20 mm of the hilum centre were pushed laterally by up to 4.0 mm on a smoothstep falloff,
     which deepens the hollow without moving either pole. 1297 vertices moved on the right, 1294
     on the left; the largest actual offset was 2.97 mm and 3.13 mm, because no vertex sits at the
     exact centre of the falloff.
  2. Four new objects, built from `core/blender/kidney_duct.py`: `Renal_Pelvis_Right`,
     `Renal_Pelvis_Left`, `Ureter_Right`, `Ureter_Left`. Each is a closed quad tube swept along a
     path that starts buried inside the kidney, leaves through the hilum as a funnel, and turns
     down and medially past the lower pole. Pelvis 898 vertices / 912 faces each, ureter 994 vertices / 1008 faces each.
  3. Nothing else. The camera, the lights, the world and the material are the ones that were
     already in the scene and were not re-tuned.
- Self-inspection before rendering (all objects, `scripts/kidney_cycle_edit.py`): zero
  non-manifold edges, zero boundary edges, zero self-intersecting face pairs on every object. The
  kidney surfaces are triangle meshes from marching cubes (28396 and 26580 triangles); the duct
  objects are quad tubes with triangle caps.
- Corrections made during the pass, each after looking at a render:
  - The first hilum edit used a Gaussian falloff; its slope did not reach zero at the edge and the
    render showed a crease ring round the hollow. Replaced with a smoothstep falloff.
  - The first pelvis ended on its rim and showed its cap as a bulb; the path was moved deeper
    inside the kidney so the cap is buried and only the funnel is seen.
  - The first path turned out of the hilum with a kink and ran a straight rigid ureter to the
    bottom of the frame; the path gained control points and the ureter was shortened to a
    proximal segment.
- Renders, all from the stored camera: `cyc1-anterior.png`, `cyc1-posterior.png`,
  `cyc1-medial.png`, `cyc1-lateral.png`. Before: `assets/kidney_synthetic/synthetic-cycle0.blend`
  is the scene exactly as it was handed over; the images of that state are the ones delivered with
  the shape pass.
- Time: about 10 minutes of work, including three self-correction rounds and the renders.
- Still wrong, and named rather than hidden: the kidney surfaces are triangle meshes, not quad
  topology - a quad remesh was attempted in background mode and returned without changing the
  mesh; the hilum is a hollow in the medial surface, not a sinus with a rimmed opening; the
  ureter is a smooth tube with no peristaltic curve; there are no calyces, no renal sinus and no
  vessels, which the brief puts out of scope for now.

## Entry 2: the sinus, the collecting system and the topology

- Request (his words): "The current hilum is still a depression rather than a convincing renal
  sinus"; "Create a spatially coherent renal sinus cavity extending inward from the medial hilum";
  "Ensure that the renal pelvis and calyceal structures occupy the sinus rather than appearing as
  disconnected objects placed over its opening"; "Introduce ... Major renal calyces. Minor renal
  calyces. Renal papillae where appropriate"; "The collecting system must have a branching
  arrangement rather than a collection of arbitrary tubes"; "Improve the mesh topology toward clean
  quad-based geometry where technically appropriate"; "Do not force every surface into quads if
  doing so would compromise anatomical geometry. Clearly document any remaining triangular regions
  and why they are retained."
- Mode: **edit**. The kidney meshes were cut, not rebuilt. The shape field was not re-run.
- Objects touched: `Kidney_Right` and `Kidney_Left` (a cavity subtracted with an exact boolean),
  four new objects `Collecting_System_Right/Left` and `Topology_Right/Left`, a second material on
  the kidney meshes for the sinus faces. Nothing else; the camera, lights, world and the existing
  pelvis and ureter objects were left alone.
- Self-corrections during the pass: the first calyx tree put its minor branches outside the kidney
  (major calyces reached 0.55 of the half-length and their tips went past the poles); the majors
  were brought in to 0.40 and the minor branches shortened. The first cutaway render used a boolean
  with a whole-space cutter and removed the kidney entirely; replaced with a bisect. The second
  cutaway render was invisible because the copy inherited the original's hidden state; fixed.
- Topology: QuadriFlow attempted three ways and refused each time with its own warning; the
  triangles are retained and the reason is recorded in `docs/KIDNEY_ITERATION2.md`.
- Validation: zero non-manifold edges, zero boundary edges, zero self-intersecting face pairs on
  every mesh object; the collecting system sits inside the kidney's poles with margin.
- Time: about 8 minutes of work, including the geometry, four render passes and the corrections.

## Entry 3: the sinus again, and the topology question

- Request (his words): "Replace the current shallow, dish-like depression with a convincing
  three-dimensional renal sinus cavity"; "a narrowed renal hilum opening leading into a deeper
  internal cavity"; "Position the renal pelvis and calyceal system inside the sinus"; "without
  obvious Boolean artifacts or exposed cut surfaces"; "Investigate why QuadriFlow failed despite the
  reported mesh checks"; "Investigate the unexplained lines outside the kidney mesh and determine
  whether they are actual geometry or rendering artifacts"; and the topology image must be usable as
  evidence, the kidney alone with no other geometry in the scene.
- Mode: **edit**, with one step started from `synthetic-cycle1.blend` - the sinus carve. A boolean
  cavity cannot be deepened in place, so it was re-cut from the pre-carve state; the silhouette, the
  poles, the pelvis, the ureter and the calyces are the same geometry as before.
- Objects touched: `Kidney_Right` and `Kidney_Left` (re-carved, cleaned, voxel remeshed to quads,
  sinus material reassigned by face position), `Collecting_System_Right/Left` (unchanged geometry,
  re-linked into the deeper sinus), `Topology_Right/Left` (rebuilt from the cleaned quad mesh).
  Camera, lights, world, material and the pelvis and ureter objects untouched.
- Answers to his two questions: QuadriFlow fails in its own precondition check - it converts a
  control sphere and refuses this surface before and after every cleanup, with the warning quoted in
  `docs/KIDNEY_ITERATION3.md`. The stray lines were real: degenerate faces in the uncleaned boolean
  mesh made the Wireframe modifier throw spikes.
- Self-corrections during the pass: the first voxel remesh used Blender's default voxel size, which
  is larger than the kidney, and collapsed it to a cube (8 vertices); set to 1.0 mm. The first
  topology render was black-on-black and useless; moved to a light world with Standard view
  transform, then to a close-up because 22k quads at full frame read as a dark mass.
- Time: about 12 minutes of work, including four render passes and the QuadriFlow investigation.
