"""The objective run's rules, checked without Blender.

A unit test here can hold the plan, the delegation and the refusal when no Blender exists. It
cannot show that an objective was delivered - that is the Blender background test - and these
tests say so rather than implying otherwise.
"""
import unittest

from core.agents.contract import validate_output
from core.agents.teams.blender_3d import MANIFEST, Blender3DAgent
from core.blender import objective


class TestThePlan(unittest.TestCase):
    def test_the_plan_covers_the_five_things_the_objective_asks_for(self):
        steps = objective.plan()
        names = [step.name for step in steps]
        self.assertEqual(names, ["build the model", "check it against the reference",
                                 "light and render it", "check the render", "save the file"])
        for step in steps:
            self.assertTrue(step.operations, step.name)
            self.assertEqual(step.capability, "blender_execute")

    def test_a_different_objective_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            objective.plan("make me a nice picture of a skull")
        self.assertIn("one objective", str(caught.exception))

    def test_the_specialist_declares_the_capability_the_plan_needs(self):
        self.assertIn("blender_execute", MANIFEST.capabilities)
        for step in objective.plan():
            self.assertIn(step.capability, MANIFEST.capabilities, step.name)


class TestTheSpecialistWithoutBlender(unittest.TestCase):
    def test_no_blender_is_unavailable_and_never_a_success(self):
        agent = Blender3DAgent()
        result = agent.run(None, {"operations": [{"operation": "blender.info",
                                                  "parameters": {}}],
                                  "blender": "/nonexistent/blender"})
        self.assertFalse(result.ok)
        self.assertEqual(result.status, "unavailable")
        self.assertIn("no Blender binary", result.error)
        # The contract still has to accept the shape of the refusal.
        validate_output(MANIFEST, result)

    def test_an_empty_operation_list_is_a_failure_with_a_reason(self):
        agent = Blender3DAgent()
        result = agent.run(None, {"operations": []})
        self.assertFalse(result.ok)
        self.assertEqual(result.status, "failed")
        self.assertIn("at least one operation", result.error)


if __name__ == "__main__":
    unittest.main()
