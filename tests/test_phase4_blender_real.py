"""Real Blender, in a background process: the tests that need the tool itself.

These run in the `blender` CI job, which fetches Blender through `scripts/fetch_blender.py`
and points `BLENDER_PATH` at it. Everywhere else they skip with that reason - a skip is
reported by `scripts/report_skips.py`, and this project would rather report a skip than
pretend a Blender test ran where there is no Blender.

They are the brief's "Blender background tests" (item 17.M): real execution, classified
separately from the unit tests, because a green unit test says nothing about Blender.
"""
import os
import tempfile
import unittest
from pathlib import Path

from core.blender import anatomy, imaging, objective, production, recovery
from core.blender.bridge import BlenderBridge

BLENDER = os.environ.get("BLENDER_PATH", "")
REASON = ("no Blender on this machine: set BLENDER_PATH, or run the CI job `blender`, which "
          "fetches it with scripts/fetch_blender.py")


@unittest.skipUnless(BLENDER and Path(BLENDER).is_file(), REASON)
class TestRealBlender(unittest.TestCase):
    """Everything here runs the binary. Nothing here runs the stand-in."""

    @classmethod
    def setUpClass(cls):
        cls.bridge = BlenderBridge(executable=BLENDER, timeout_s=300.0)

    def test_the_tool_answers_and_says_which_build_it_is(self):
        result = self.bridge.run("blender.info")
        self.assertEqual(result.status, "ok", result.error)
        self.assertEqual(result.implementation, "blender")
        self.assertEqual(result.provenance, "verified-through-blender")
        self.assertTrue(result.result["version"].startswith("4."), result.result["version"])
        self.assertTrue(result.result["engines_available"], "a build with no engine cannot render")

    def test_a_scene_is_built_saved_and_reopened_by_a_second_blender(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "scene.blend")
            built = self.bridge.run_many([
                ("mesh.create", {"primitive": "sphere", "segments": 16, "rings": 8,
                                 "name": "Structure_A"}),
                ("modifier.add", {"name": "Structure_A", "modifier": "SUBSURF",
                                  "settings": {"levels": 1}}),
                ("material.create", {"name": "Tissue", "object": "Structure_A",
                                     "inputs": {"Base Color": [0.7, 0.25, 0.25, 1.0]}}),
                ("scene.save", {"path": path}),
            ], empty_scene=True)
            self.assertEqual(built.status, "ok", built.error)
            reopened = BlenderBridge(executable=BLENDER, blend=path, timeout_s=300.0)
            scene = reopened.run("scene.inspect")
            self.assertEqual(scene.status, "ok", scene.error)
            names = [obj["name"] for obj in scene.result["objects"]]
            self.assertIn("Structure_A", names)
            mesh = reopened.run("mesh.validate", {"name": "Structure_A"})
            self.assertEqual(mesh.result["materials"], ["Tissue"])
            self.assertEqual(mesh.result["non_manifold_edges"], 0)

    def test_a_rig_and_an_action_survive_a_save_and_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "rigged.blend")
            built = self.bridge.run_many([
                ("mesh.create", {"primitive": "cylinder", "name": "Limb"}),
                ("armature.create", {"name": "Rig", "bones": [
                    {"name": "Root", "head": [0, 0, -1], "tail": [0, 0, 0]},
                    {"name": "Upper", "head": [0, 0, 0], "tail": [0, 0, 1]}]}),
                ("object.bind", {"object": "Limb", "armature": "Rig"}),
                ("action.create", {"object": "Limb", "property": "rotation_euler",
                                   "keys": [{"frame": 1, "value": [0, 0, 0]},
                                            {"frame": 24, "value": [0, 0, 1.5]}]}),
                ("scene.save", {"path": path}),
            ], empty_scene=True)
            self.assertEqual(built.status, "ok", built.error)
            reopened = BlenderBridge(executable=BLENDER, blend=path, timeout_s=300.0)
            scene = reopened.run("scene.inspect")
            rows = {obj["name"]: obj for obj in scene.result["objects"]}
            self.assertEqual(rows["Rig"]["armature"]["bones"], 2)
            self.assertEqual(rows["Limb"]["action"]["range"], [1.0, 24.0])

    def test_a_render_writes_a_real_png(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "frame.png")
            result = self.bridge.run_many([
                ("mesh.create", {"primitive": "sphere", "name": "Ball"}),
                ("camera.create", {"location": [0, -5, 0], "rotation": [1.57, 0, 0]}),
                ("light.create", {"type": "AREA", "location": [3, -3, 4], "energy": 500}),
                # Cycles on the CPU, not EEVEE: EEVEE Next needs a GPU or a GL context, and
                # on a headless runner it aborts the process (exit -6, no response at all).
                # The bridge reports that honestly; the test asks for the engine that works
                # there.
                ("render.still", {"path": path, "resolution": [64, 48],
                                  "engine": "CYCLES", "samples": 4}),
            ], empty_scene=True)
            self.assertEqual(result.status, "ok", result.error)
            written = result.result
            self.assertTrue(written["exists"], written)
            self.assertGreater(written["size"], 1000, "a render of nothing is not a render")
            with open(path, "rb") as handle:
                self.assertEqual(handle.read(8), b"\x89PNG\r\n\x1a\n")

    def test_geometry_nodes_build_geometry_and_answer_to_their_parameters(self):
        """E. Procedural generation: a real node group, and a parameter that changes it.

        The object starts with an empty mesh, so every vertex in the answer came out of the
        node group. One number is then changed and the evaluated mesh is read again: a count
        that moved and a height that moved is what makes this a procedural workflow rather
        than a mesh this function built itself.
        """
        built = self.bridge.run_many([
            ("nodes.procedural", {"object": "Proc_Surface", "group": "ST_Procedural",
                                  "vertices_x": 24, "vertices_y": 24, "size": 2.0,
                                  "strength": 0.2, "noise_scale": 1.5}),
            ("nodes.set", {"object": "Proc_Surface", "set": {"Strength": 0.9}}),
            ("nodes.set", {"object": "Proc_Surface", "set": {"Vertices X": 40}}),
            ("nodes.inspect", {"group": "ST_Procedural", "object": "Proc_Surface"}),
        ], empty_scene=True)
        self.assertEqual(built.status, "ok", built.error)
        created, taller, denser, inspected = built.steps
        self.assertEqual(created["result"]["links"], 13, "the group is wired, not empty")
        self.assertEqual(taller["result"]["vertices"], 576, "24 x 24 from the grid node")
        self.assertEqual(denser["result"]["vertices"], 960, "40 x 24 after the parameter")
        self.assertGreater(taller["result"]["bounds"]["z"][1], 0.5,
                           "a strength of 0.9 must lift the surface further than 0.2 did")
        self.assertTrue(taller["result"]["finite"])
        self.assertEqual(inspected["result"]["bl_idname"], "GeometryNodeTree")
        self.assertIn("GeometryNodeSetPosition",
                      [node["type"] for node in inspected["result"]["nodes"]])

    def test_a_rigid_body_falls_onto_a_floor_and_settles(self):
        """F. Physics: a solved simulation, read frame by frame after Blender stepped it."""
        result = self.bridge.run("simulation.rigid_body",
                                 {"frames": 40, "drop": 2.0, "sample_every": 5})
        self.assertEqual(result.status, "ok", result.error)
        body = result.result
        self.assertTrue(body["fell"], body["samples"])
        self.assertTrue(body["settled"], body["samples"])
        self.assertAlmostEqual(body["final_z"], 0.5, places=1,
                               msg="a unit cube resting on a floor at z=0 sits at z=0.5")
        self.assertTrue(body["finite"])
        zs = [z for _, z in body["samples"]]
        self.assertEqual(max(zs), zs[0], "the highest point of the fall is where it started")
        # A rigid body settles onto the floor with a millimetre of overshoot and no bounce:
        # the frame before it comes to rest can sit a fraction below the resting height, so
        # the check is that nothing rose meaningfully, not that every step strictly fell.
        rises = [later - earlier for earlier, later in zip(zs, zs[1:]) if later > earlier]
        self.assertTrue(all(rise < 0.05 for rise in rises), f"it bounced: {rises}")

    def test_cloth_moves_where_it_is_free_and_holds_where_it_is_pinned(self):
        """F, second solver: the pins hold and the free cloth moves."""
        result = self.bridge.run("simulation.cloth", {"frames": 30, "grid": 12})
        self.assertEqual(result.status, "ok", result.error)
        cloth = result.result
        self.assertTrue(cloth["pins_held"], cloth["pinned_displacement"])
        self.assertGreater(cloth["moved_vertices"], cloth["pinned"])
        self.assertGreater(cloth["max_displacement"], 0.1, "cloth that never moved is not a solve")
        self.assertTrue(cloth["finite"])

    def test_the_render_is_inspected_and_the_light_that_lit_it_matters(self):
        """G. Rendering: lighting and camera configured, rendered, and the pixels read back.

        Two renders of the same scene with one light changed: a brighter light must raise the
        mean luminance. That is the difference between "a PNG appeared" and "the lighting is
        doing something".
        """
        with tempfile.TemporaryDirectory() as directory:
            dim = str(Path(directory) / "dim.png")
            bright = str(Path(directory) / "bright.png")
            result = self.bridge.run_many([
                ("mesh.create", {"primitive": "sphere", "name": "Ball", "radius": 1.0}),
                ("material.create", {"name": "Skin", "object": "Ball",
                                     "inputs": {"Base Color": [0.8, 0.6, 0.5, 1.0]}}),
                ("camera.create", {"location": [0, -6, 1], "lens": 50}),
                ("light.create", {"type": "AREA", "energy": 200, "size": 5,
                                  "location": [3, -3, 4]}),
                ("render.still", {"path": dim, "engine": "CYCLES",
                                  "resolution": [160, 120], "samples": 16}),
                ("render.verify", {"path": dim}),
                ("light.create", {"type": "AREA", "energy": 2000, "size": 5,
                                  "location": [-3, -3, 4]}),
                ("render.still", {"path": bright, "engine": "CYCLES",
                                  "resolution": [160, 120], "samples": 16}),
                ("render.verify", {"path": bright}),
            ], empty_scene=True)
            self.assertEqual(result.status, "ok", result.error)
            dim_read = result.steps[5]["result"]
            bright_read = result.steps[8]["result"]
            self.assertEqual([dim_read["width"], dim_read["height"]], [160, 120])
            self.assertEqual(dim_read["pixels"], 160 * 120)
            self.assertGreater(dim_read["non_background_fraction"], 0.05,
                               "an image that is only background is not a render of a sphere")
            self.assertGreater(dim_read["distinct_luminance"], 20,
                               "a flat image has no shading in it")
            self.assertGreater(bright_read["mean_luminance"], dim_read["mean_luminance"],
                               "ten times the light did not brighten the frame")

    def test_the_l3_model_is_built_as_separate_structures_and_measures_up(self):
        """H. A medical model: sourced structures, real geometry, and what it does not claim.

        Every number in the plan comes from one cited article. The test builds it, reads the
        geometry back, and checks that each dimension measures what the reference reports -
        then checks that the validation status did not creep above what a program can prove.
        """
        plan = anatomy.record()
        built = self.bridge.run_many([
            ("anatomy.build", {"plan": plan}),
            ("anatomy.validate", {"plan": plan}),
        ], empty_scene=True)
        self.assertEqual(built.status, "ok", built.error)
        model = built.steps[0]["result"]
        checked = built.steps[1]["result"]

        self.assertEqual(model["count"], 4)
        names = [structure["name"] for structure in model["structures"]]
        self.assertEqual(names, ["L3_VertebralBody", "L3_VertebralCanal",
                                 "L3_Pedicle_Left", "L3_Pedicle_Right"])
        for structure in model["structures"]:
            self.assertEqual(structure["source"], anatomy.L3_META_ANALYSIS.key)
            self.assertGreater(structure["vertices"], 0)

        self.assertEqual(checked["structures_checked"], 4)
        self.assertTrue(checked["all_conform"],
                        [item for item in checked["structures"] if not item["conforms"]])
        for structure in checked["structures"]:
            self.assertTrue(structure["integrity"]["watertight"], structure["structure"])
            self.assertEqual(structure["integrity"]["degenerate_faces"], 0)
            for dimension in structure["dimensions"]:
                self.assertTrue(dimension["within_tolerance"],
                                (structure["structure"], dimension))

        # The status is what was actually done, and the states above it are named as not
        # reached rather than left for a reader to assume.
        self.assertEqual(checked["validation_status"], "Structurally checked")
        self.assertIn("Expert reviewed", checked["not_reached"])

    def test_a_structure_without_a_source_is_refused_by_blender_too(self):
        plan = {"model": "invented", "structures": [
            {"name": "L3_VertebralBody", "source": "", "confidence": "measured",
             "dimensions": []}]}
        result = self.bridge.run("anatomy.build", {"plan": plan})
        self.assertEqual(result.status, "failed")
        self.assertIn("no reference", result.error)

    def test_the_reconstructed_surface_reaches_blender_as_a_sound_mesh(self):
        """I. Imaging: the extracted surface arrives as a real object, and Blender agrees.

        The reconstruction ran on the host from a synthetic phantom, because no patient
        dataset with a recordable licence was available here. What this test proves is the
        integration step and the geometry: a watertight manifold of the phantom's size, with
        the source and the limitation written onto the object itself.
        """
        reconstruction = imaging.reconstruct()
        result = self.bridge.run_many([
            ("imaging.mesh", {"reconstruction": {
                "vertices": reconstruction["vertices"], "faces": reconstruction["faces"],
                "source": reconstruction["source"], "limitation": reconstruction["limitation"],
                "validation": reconstruction["validation"]}}),
            ("mesh.validate", {"name": "Reconstruction"}),
            ("object.inspect", {"name": "Reconstruction"}),
        ], empty_scene=True)
        self.assertEqual(result.status, "ok", result.error)
        built = result.steps[0]["result"]
        checked = result.steps[1]["result"]
        self.assertFalse(built["patient_data"])
        self.assertIn("synthetic phantom", built["source"])
        self.assertEqual(checked["non_manifold_edges"], 0)
        self.assertEqual(checked["loose_vertices"], 0)
        self.assertEqual(checked["degenerate_faces"], 0)
        # The object Blender holds is the surface the host extracted, vertex for vertex, and
        # the deviation from the phantom's true radius is the one the host measured.
        self.assertEqual(built["vertices"], len(reconstruction["vertices"]))
        self.assertEqual(built["faces"], len(reconstruction["faces"]))
        self.assertLess(built["validation"]["hausdorff_after_mm"], 1.5)
        self.assertTrue(built["validation"]["improved"])

    def test_the_objective_runs_through_the_workforce_and_delivers(self):
        """K. One objective: planned, delegated, executed, validated, delivered.

        The run is the whole point of the phase, so the assertions are about what came out of
        it: five steps completed, the model conforming, a render with shading in it, a .blend
        that exists, and a record that names every file.
        """
        with tempfile.TemporaryDirectory() as directory:
            record = objective.run_objective(Path(directory), blender=BLENDER)
            self.assertEqual(record["status"], "delivered", record.get("stopped_at"))
            self.assertEqual(len(record["steps"]), 5)
            for step in record["steps"]:
                self.assertEqual(step["status"], "completed", step["step"])
                self.assertEqual(step["agent"], "blender_3d")
            self.assertTrue(record["validation"]["all_conform"])
            self.assertEqual(record["validation"]["validation_status"],
                             "Structurally checked")
            self.assertTrue(record["render"]["exists"])
            self.assertGreater(record["render"]["distinct_luminance"], 100)
            self.assertGreater(record["render"]["non_background_fraction"], 0.1)
            self.assertTrue(record["blend"]["exists"])
            self.assertGreater(record["blend"]["size"], 10000)
            for path in record["delivered"]:
                self.assertTrue(Path(path).is_file(), path)
            self.assertEqual(len(record["delivered"]), 4)

    def test_a_failure_is_kept_diagnosed_corrected_and_re_run(self):
        """L. A reproducible failure, with its evidence kept, then corrected and re-run."""
        with tempfile.TemporaryDirectory() as directory:
            target = str(Path(directory) / "made.blend")

            def prepare():
                made = self.bridge.run_many([
                    ("mesh.create", {"primitive": "sphere", "name": "Ball"}),
                    ("scene.save", {"path": target}),
                ], empty_scene=True)
                return "saved %s (%s)" % (target, made.status)

            record = recovery.run_with_recovery(self.bridge, "scene.open",
                                                {"path": target}, prepare=prepare)
            self.assertEqual(record["status"], "recovered")
            first, second = record["attempts"]
            # The original failure is kept exactly as it came back: exit code, the tool's
            # own words, and the request that produced it.
            self.assertEqual(first["status"], "failed")
            self.assertEqual(first["exit_code"], 3)
            self.assertIn("there is no .blend at", first["error"])
            self.assertEqual(record["parameters"], {"path": target})
            self.assertTrue(record["diagnosis"]["diagnosed"])
            self.assertEqual(second["status"], "ok")
            self.assertEqual(second["exit_code"], 0)
            self.assertEqual(record["result"]["path"], target)

    def test_the_production_runs_through_ten_specialists_and_completes(self):
        """The multi-specialist workflow: a plan, ten specialists, one delivered asset."""
        with tempfile.TemporaryDirectory() as directory:
            render = str(Path(directory) / "production.png")
            record = production.run("deliver a production-ready asset", blender=BLENDER,
                                    render_path=render)
            self.assertEqual(record["status"], "completed", record.get("stopped_at"))
            specialists = [step["step"]["specialist"] for step in record["steps"]]
            self.assertEqual(specialists, ["director", "modelling", "materials", "sculpting",
                                           "retopology", "uv", "rigging", "animation", "qa",
                                           "render"])
            for step in record["steps"]:
                self.assertEqual(step["status"], "completed", step["step"]["specialist"])
                self.assertTrue(step["agent"].startswith("blender_"))
            self.assertTrue(Path(render).is_file())
            self.assertGreater(Path(render).stat().st_size, 10000)

    def test_every_export_format_round_trips_with_its_scale_and_materials(self):
        """Unity and Mehr need the asset out; the only proof is reading it back in."""
        with tempfile.TemporaryDirectory() as directory:
            source = Path("/tmp/bp3d/FJ3162.obj")
            if not source.is_file():
                self.skipTest("the BodyParts3D part is not on this machine")
            for fmt, suffix in (("fbx", "fbx"), ("obj", "obj"), ("glb", "glb"), ("stl", "stl")):
                path = str(Path(directory) / ("asset." + suffix))
                built = self.bridge.run_many([
                    ("asset.import_obj", {"path": str(source), "name": "L3_Vertebra",
                                          "scale": 0.001}),
                    ("asset.export", {"format": fmt, "path": path,
                                      "objects": ["L3_Vertebra"]}),
                ], empty_scene=True)
                self.assertEqual(built.status, "ok", (fmt, built.error))
                written = built.steps[1]["result"]
                self.assertTrue(written["exists"], fmt)
                self.assertGreater(written["size"], 1000, fmt)

                back = self.bridge.run("asset.import_any", {"path": path, "format": fmt})
                self.assertEqual(back.status, "ok", (fmt, back.error))
                row = back.result["objects"][0]
                measured = [round(value, 2) for value in row["dimensions_mm"]]
                if fmt == "stl":
                    # STL is Z-up by convention and its importer rotates Y and Z, so the same
                    # mesh comes back with the last two axes swapped. The sizes must match and
                    # the swap is asserted rather than smoothed over: a Unity pipeline needs
                    # the rotation, and a test that hid it would let a wrong-orientation asset
                    # through.
                    self.assertEqual(sorted(measured), sorted([79.04, 85.84, 42.04]), fmt)
                    self.assertEqual(measured, [79.04, 42.04, 85.84], fmt)
                    # STL carries no materials at all - that is the format, not a defect.
                    self.assertEqual(row["materials"], [], fmt)
                else:
                    self.assertEqual(measured, [79.04, 85.84, 42.04], fmt)
                    self.assertEqual(row["materials"], ["mtl1"], fmt)

    def test_a_published_part_can_be_made_watertight_without_changing_its_size(self):
        """QA on a real source mesh: repair it, and prove the dimensions did not move."""
        source = Path("/tmp/bp3d/FJ3162.obj")
        if not source.is_file():
            self.skipTest("the BodyParts3D part is not on this machine")
        result = self.bridge.run_many([
            ("asset.import_obj", {"path": str(source), "name": "L3_Vertebra", "scale": 0.001}),
            ("anatomy.measure", {"objects": ["L3_Vertebra"]}),
            ("mesh.repair", {"name": "L3_Vertebra"}),
            ("anatomy.measure", {"objects": ["L3_Vertebra"]}),
            ("mesh.validate", {"name": "L3_Vertebra"}),
        ], empty_scene=True)
        self.assertEqual(result.status, "ok", result.error)
        repaired = result.steps[2]["result"]
        before = result.steps[1]["result"]["objects"][0]["extents_mm"]
        after = result.steps[3]["result"]["objects"][0]["extents_mm"]
        self.assertEqual(repaired["after"]["non_manifold_edges"], 0)
        self.assertTrue(repaired["after"]["watertight"])
        for axis in ("x", "y", "z"):
            self.assertAlmostEqual(after[axis], before[axis], places=3,
                                   msg="repair changed the %s dimension" % (axis,))
        checked = result.steps[4]["result"]
        self.assertEqual(checked["degenerate_faces"], 0)
        self.assertEqual(checked["loose_vertices"], 0)

    def test_a_broken_request_is_refused_with_the_tools_own_words(self):
        result = self.bridge.run("object.inspect", {"name": "NoSuchObject"})
        self.assertEqual(result.status, "failed")
        self.assertIn("NoSuchObject", result.error)


if __name__ == "__main__":
    unittest.main()
