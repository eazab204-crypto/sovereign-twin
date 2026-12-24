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

    def test_a_broken_request_is_refused_with_the_tools_own_words(self):
        result = self.bridge.run("object.inspect", {"name": "NoSuchObject"})
        self.assertEqual(result.status, "failed")
        self.assertIn("NoSuchObject", result.error)


if __name__ == "__main__":
    unittest.main()
