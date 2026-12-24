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
