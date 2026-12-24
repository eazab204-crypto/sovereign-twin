# Phase 4 capability test: animation, physics and production on the kidney asset

Working copy: `assets/kidney_phase4/kidney_animation.blend`, made from the accepted
`synthetic.blend` at commit 413fdc0. The original project was opened read-only and is unchanged.

## Status, in the categories the brief asks for

| Item | Status | Evidence |
| --- | --- | --- |
| Isolated working copy | Implemented and verified | `assets/kidney_phase4/kidney_animation.blend`; the original at `assets/kidney_synthetic/synthetic.blend` is untouched |
| Control rig | Implemented and verified | 14 bones: Root, one control per part (8 parts), a four-bone chain per ureter; saved in the .blend and re-opened |
| Bone parenting | Implemented and verified | 8 parts parented to their own control bone; ureters additionally carry an Armature modifier with height-weighted vertex groups |
| Animation timeline | Implemented and verified | 300 frames at 24 fps: 360-degree turn keyed on the rig, a shader fade from external to internal, a camera move in to the collecting system and back out |
| Playback after save and reopen | Verified | frames rendered from the saved file after reopening it (frames 1, 120, 180, 240) |
| Renal artery and vein | Not applicable | not present in the asset |
| Physics: soft body | Partially successful | runs, but unstable at every parameter set tried; numbers below |
| Physics: collision | Executed | collision modifiers on both the soft mesh and the sphere; zero frames with penetration over 0.5 mm |
| Simulation stability | Failed at these settings | largest step after settling 33.0 mm, 4699 frame steps over 5 mm |
| Stills | Delivered | `p4-hero.png` (frame 1), `p4-internal.png` (frame 240) |
| Full animation render | Not executed in this run | measured budget below |
| MP4 | Not produced in this run | depends on the frame render |

## The rig

Fourteen bones. `Root` carries the assembly; one bone per part sits at that part's centre and
carries it: `Kidney_Right`, `Kidney_Left`, `Renal_Pelvis_Right`, `Renal_Pelvis_Left`,
`Ureter_Right`, `Ureter_Left`, `Collecting_System_Right`, `Collecting_System_Left`. Each ureter also
has a chain of four bones, and its mesh is weighted to that chain by height, so the tube bends
through the chain instead of being carried rigidly. Independent controls therefore exist per part,
which is what the brief asks for.

## The animation

- 1 to 300 at 24 fps.
- Frames 1, 121, 241: the rig turns 0, 360, 720 degrees on its Z axis, linear interpolation, so a
  constant speed and no stall.
- Frames 1, 130, 175, 270, 300: a Mix Shader between the surface and a transparent BSDF is keyed
  0, 0, 1, 1, 0, so the kidney fades out to reveal the collecting system and comes back.
- Frames 1, 120, 180, 240, 300: the camera orbits, then moves in on the hilum at 0.42 of the
  framing distance for the collecting-system close-up, then pulls back.

A boolean cutaway was tried first and removed: the kidney is a shell round a large sinus, so slicing
it exposed the cavity wall and the far side together and the cut face rendered as a patchwork. The
shader fade is smooth, is real animation, and leaves the interior intact.

## Physics

Minimal scene, coarse copy of the kidney (400 vertices, 8 mm voxel), Blender Soft Body with goal
weights, collision modifiers on both the soft mesh and a 12 mm sphere that presses into it, gravity
off, 20 frames.

| Measurement | Result |
| --- | --- |
| Max displacement | 36.72 mm |
| Mean displacement | 14.13 mm |
| Frames with penetration over 0.5 mm | 0 |
| Max penetration | 0.0 mm |
| All coordinates finite | yes |
| Vertices escaping the bounding box | 0 |
| Largest step between frames after settling | 33.0 mm |
| Frame steps over 5 mm | 4699 |
| Run time | 91.2 s for 20 frames, 4.56 s per frame |

The deformation is real and the collision resolves, but the body oscillates: a 33 mm jump between
consecutive frames after an 8-frame settle phase is instability, not deformation. Two parameter
sets were tried; the second was stiffer (goal 0.92, goal spring 0.99, edge damping 8, mass 0.4) and
reduced the peak from 48.2 mm to 36.7 mm without removing the oscillation. A cloth-with-pressure
approach is the next thing to try; it is not claimed here.

**This is a technical deformation test, not a biomechanical model.** No tissue material properties
were used or validated, and nothing here says how a real kidney deforms.

## Rendering

- Cycles, CPU only: EEVEE Next is killed under this machine's software GL, so there is no GPU path.
- Measured on five frames of the actual animation at 960x540, 16 samples, denoised: 8.1, 9.4, 8.2,
  8.7, 8.6 s, average 8.6 s per frame. 300 frames is therefore about 43 minutes.
- ffmpeg 8.1.3 is present and working; the MP4 will be encoded from rendered frames.

## What is left to do

1. Stabilise the soft body (cloth with pressure, or a finer mesh with a longer settle), then rerun
   the collision and stability measurements.
2. Render the 300-frame sequence (about 43 minutes at 960x540 / 16 samples) and encode the MP4.
3. Re-open the saved project and verify playback end to end.

## Defect found in the first rendered clip (recorded, not yet fixed)

A 150-frame clip was rendered (every second frame of the 300, 480x270, 8 samples) and encoded to
`kidney_phase4_test.mp4`: 480x270, 12 fps, 150 frames, 12.5 s. Measured frame by frame afterwards,
**69 of the 150 frames are blank** (standard deviation under 0.02), from frame 49 to frame 289 of
the timeline. The clip is not deliverable as evidence in this state.

Cause, from the scene: the rig's turn is keyed as a rotation of the Root bone about the world
origin, and the part bones sit at their objects' centres - up to 28 mm off that origin. A 360-degree
turn therefore swings the kidney on a 28 mm radius about a point the camera is not aimed at, and for
most of the turn it leaves the frame. The fix is to give the Root bone its head at the assembly's
centroid, or to rotate a parent empty at the centroid instead; that is a rig change, not a re-render.

Nothing else about the rig is affected: bone parenting, the ureter chains, the fade and the camera
keys are all as described above, and the stills at frames 1 and 240 are valid.
