"""The Blender bridge: the contract, the stand-in, and what may not be claimed."""
import json
import tempfile
import unittest
from pathlib import Path

from core.blender.bridge import (BlenderBridge, BlenderUnavailable, BridgeError,
                                 OPERATIONS, find_blender, parse_response)

ROOT = Path(__file__).resolve().parent.parent
STAND_IN = ROOT / "tools" / "blender_standin.py"


class TestTheContract(unittest.TestCase):
    def test_every_operation_is_answered_by_the_stand_in_and_says_it_is_one(self):
        bridge = BlenderBridge(stand_in=STAND_IN)
        for operation in OPERATIONS:
            result = bridge.run(operation, {"name": "Cube", "path": "/tmp/x.blend"})
            self.assertEqual(result.implementation, "stand-in", operation)
            # A stand-in may answer or fail; what it may never do is claim a verification.
            expected = "inferred" if result.ok else "failed-to-inspect"
            self.assertEqual(result.provenance, expected, operation)

    def test_a_response_missing_a_field_is_refused(self):
        with self.assertRaises(BridgeError) as caught:
            parse_response({"operation": "blender.info", "implementation": "blender"})
        self.assertIn("missing", str(caught.exception))

    def test_an_unknown_implementation_or_status_is_refused(self):
        good = {"operation": "blender.info", "implementation": "blender", "status": "ok",
                "result": {}, "error": ""}
        with self.assertRaises(BridgeError):
            parse_response(dict(good, implementation="something-else"))
        with self.assertRaises(BridgeError):
            parse_response(dict(good, status="maybe"))

    def test_a_real_answer_is_verified_and_a_stand_in_is_not(self):
        payload = {"operation": "blender.info", "implementation": "blender",
                   "status": "ok", "result": {"version": "4.2.9"}, "error": ""}
        real = parse_response(payload)
        self.assertEqual(real.provenance, "verified-through-blender")
        self.assertTrue(real.fact().verified_by_a_tool)
        fake = parse_response(dict(payload, implementation="stand-in"))
        self.assertEqual(fake.provenance, "inferred")

    def test_a_failed_operation_carries_the_tools_own_words(self):
        bridge = BlenderBridge(stand_in=STAND_IN)
        result = bridge.run("object.inspect", {"name": "Nothing"})
        self.assertEqual(result.status, "failed")
        self.assertIn("KeyError", result.error)
        self.assertIn("Nothing", result.error)


class TestASequence(unittest.TestCase):
    def test_a_sequence_runs_in_one_blender_and_reports_each_step(self):
        bridge = BlenderBridge(stand_in=STAND_IN)
        result = bridge.run_many([("mesh.create", {"primitive": "sphere"}),
                                  ("scene.inspect", {})])
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.implementation, "stand-in")

    def test_an_unknown_step_in_a_sequence_is_refused_before_anything_runs(self):
        bridge = BlenderBridge(stand_in=STAND_IN)
        with self.assertRaises(BridgeError) as caught:
            bridge.run_many([("mesh.create", {}), ("scene.destroy", {})])
        self.assertIn("scene.destroy", str(caught.exception))

    def test_a_failing_step_stops_the_sequence(self):
        bridge = BlenderBridge(stand_in=STAND_IN)
        result = bridge.run_many([("object.inspect", {"name": "Nothing"}),
                                  ("scene.save", {"path": "/tmp/x.blend"})])
        self.assertEqual(result.status, "failed")
        self.assertIn("Nothing", result.error)


class TestTheCommand(unittest.TestCase):
    """The command line, built without needing a Blender on this machine.

    `find_blender` is patched to return what it is given: these tests are about the shape of
    the command, and a path that exists on POSIX and not on Windows is how the first version
    of them failed on the Windows leg.
    """

    def setUp(self):
        from core.blender import bridge as bridge_module
        self.module = bridge_module
        self.original = bridge_module.find_blender
        bridge_module.find_blender = lambda explicit="": explicit or "/usr/bin/true"

    def tearDown(self):
        self.module.find_blender = self.original

    def test_the_command_names_the_script_and_passes_the_two_paths_after_a_separator(self):
        bridge = BlenderBridge(executable="/usr/bin/true")
        request, response = Path("/tmp/request.json"), Path("/tmp/response.json")
        command = bridge.command(request, response)
        self.assertEqual(command[1:3], ["--background", "--factory-startup"])
        self.assertIn("--python", command)
        self.assertTrue(command[command.index("--python") + 1].endswith("inblender.py"))
        separator = command.index("--")
        # The paths travel as Blender's own arguments, spelled the way this platform spells
        # them - on Windows that is a backslash, so the assertion compares the same Path
        # objects rather than a POSIX string.
        self.assertEqual(command[separator + 1:], [str(request), str(response)])

    def test_a_blend_file_is_named_before_the_script_so_blender_opens_it(self):
        blend = Path("/tmp/scene.blend")
        bridge = BlenderBridge(executable="/usr/bin/true", blend=str(blend))
        command = bridge.command(Path("/tmp/r.json"), Path("/tmp/s.json"))
        # The bridge resolves the blend so Blender opens the file the caller meant, and the
        # resolved spelling is the platform's: on Windows the drive root comes with it.
        self.assertLess(command.index(str(blend.resolve())), command.index("--python"))

    def test_no_blender_is_a_refusal_that_says_how_to_get_one(self):
        with self.assertRaises(BlenderUnavailable) as caught:
            find_blender("/nonexistent/blender")
        self.assertIn("fetch_blender.py", str(caught.exception))

    def test_the_procedural_and_simulation_operations_are_on_the_contract(self):
        """The host refuses an operation it does not know, so the map is the contract."""
        for name in ("nodes.procedural", "nodes.set", "nodes.inspect",
                     "simulation.rigid_body", "simulation.cloth", "render.verify"):
            self.assertIn(name, OPERATIONS)

    def test_the_stand_in_refuses_what_only_blender_can_do(self):
        """A stand-in that guessed at a vertex count would make a false green possible.

        These are the operations whose numbers are the evidence for E, F and G. With no
        Blender present they must fail loudly, and the message must say why.
        """
        bridge = BlenderBridge(stand_in=STAND_IN)
        for name in ("nodes.procedural", "simulation.rigid_body", "simulation.cloth",
                     "render.verify"):
            result = bridge.run(name, {"object": "Anything", "path": "/tmp/never.png"})
            self.assertEqual(result.status, "failed", name)
            self.assertIn("needs a real Blender", result.error, name)
            self.assertNotEqual(result.provenance, "verified-through-blender", name)

    def test_an_unknown_operation_is_refused_before_anything_runs(self):
        bridge = BlenderBridge(stand_in=STAND_IN)
        with self.assertRaises(BridgeError) as caught:
            bridge.run("scene.delete_everything")
        self.assertIn("scene.delete_everything", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
