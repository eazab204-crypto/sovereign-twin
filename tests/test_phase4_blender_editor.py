"""The Blender Editor, on a virtual display: the tests background mode cannot be.

These are the brief's "Blender Editor" class. They run the application, not `--background`:
there is a window, a screen, areas and a 3D view, and an operator that needs a view actually
runs. Without `xvfb-run` they skip with that reason - and the skip is not a pass.
"""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from core.blender.bridge import BlenderBridge
from core.blender.editor import EditorBridge

BLENDER = os.environ.get("BLENDER_PATH", "")
REASON = ("no Blender Editor session here: set BLENDER_PATH and install xvfb "
          "(the `blender` CI job installs it and runs this module with xvfb-run available)")


@unittest.skipUnless(BLENDER and Path(BLENDER).is_file() and shutil.which("xvfb-run"), REASON)
class TestTheEditor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.editor = EditorBridge(executable=BLENDER, timeout_s=300.0)
        cls.background = BlenderBridge(executable=BLENDER, timeout_s=300.0)
        # A machine with a display but no GL context cannot run the Editor at all: Blender
        # aborts before it writes anything. That is an environment gap, and it is reported as
        # a skip with the abort in the reason - not as a pass, and not as a failure of code
        # that never ran. Anything else that fails still fails.
        probe = cls.editor.run("editor.inspect")
        if probe.status != "ok" and cls._no_display(probe):
            raise unittest.SkipTest(
                "Blender's Editor aborted before writing a response (%s): this machine has no "
                "usable GL context under xvfb" % (probe.error,))

    @staticmethod
    def _no_display(result):
        text = (result.error or "") + (result.receipt.get("stderr_tail") or "")
        if "no response file" not in (result.error or ""):
            return False
        markers = ("GL", "EGL", "GLX", "X11", "display", "GPU", "libGL")
        return any(marker in text for marker in markers) or "ended with 134" in (result.error or "")

    def test_the_application_has_a_window_a_screen_and_a_3d_view(self):
        result = self.editor.run("editor.inspect")
        self.assertEqual(result.status, "ok", result.error)
        self.assertEqual(result.provenance, "verified-through-blender-editor")
        self.assertFalse(result.result["background"], "this is supposed to be the Editor")
        self.assertGreaterEqual(result.result["windows"], 1)
        self.assertTrue(result.result["window"])
        self.assertIn("VIEW_3D", result.result["areas"])
        self.assertGreater(len(result.result["workspaces"]), 1)

    def test_an_operator_that_needs_a_view_runs(self):
        result = self.editor.run("editor.view_operator")
        self.assertEqual(result.status, "ok", result.error)
        self.assertEqual(result.result["operator"], "view3d.view_all")
        self.assertEqual(result.result["area"], "VIEW_3D")

    def test_a_project_saved_in_background_opens_in_the_editor_and_saves_again(self):
        with tempfile.TemporaryDirectory() as directory:
            built = str(Path(directory) / "built.blend")
            again = str(Path(directory) / "edited.blend")
            made = self.background.run_many([
                ("mesh.create", {"primitive": "sphere", "name": "Structure_A"}),
                ("material.create", {"name": "Tissue", "object": "Structure_A"}),
                ("scene.save", {"path": built}),
            ], empty_scene=True)
            self.assertEqual(made.status, "ok", made.error)

            opened = self.editor.run_many([
                ("editor.open", {"path": built}),
                ("editor.inspect", {}),
                ("editor.save", {"path": again}),
            ])
            self.assertEqual(opened.status, "ok", opened.error)
            inspected = opened.steps[1]["result"]
            self.assertEqual(inspected["file"], built)
            self.assertIn("Structure_A", inspected["object_names"])
            self.assertTrue(Path(again).is_file())

            # The file the Editor wrote is opened again by background mode, which is the check
            # that the save was a real save and not a stub.
            check = BlenderBridge(executable=BLENDER, blend=again, timeout_s=300.0)
            scene = check.run("scene.inspect")
            self.assertEqual(scene.status, "ok", scene.error)
            self.assertIn("Structure_A", [row["name"] for row in scene.result["objects"]])

    def test_a_workspace_switch_reports_what_the_window_actually_shows(self):
        result = self.editor.run("editor.switch_workspace", {"workspace": "Modeling"})
        self.assertEqual(result.status, "ok", result.error)
        self.assertEqual(result.result["requested"], "Modeling")
        # Blender applies the change on its event loop, so within one call the window still
        # shows the old workspace. The operation says so instead of claiming a switch.
        self.assertIn("switched", result.result)


if __name__ == "__main__":
    unittest.main()
