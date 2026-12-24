"""The specialist roster: fourteen roles, fourteen different jobs.

These are unit tests. They hold the thing that makes the workforce more than a name list - that
each specialist declares its own responsibility, runs its own operations and checks its own
work - and they refuse a roster where two roles are the same role wearing different titles.
"""
import unittest

from core.agents.teams.blender_specialists import (PRODUCTION_ORDER, SPECIALISTS, roster)
from core.blender import production


class TestTheRosterIsFourteenDistinctRoles(unittest.TestCase):
    def test_there_are_fourteen(self):
        self.assertEqual(len(SPECIALISTS), 14)
        self.assertEqual(len(roster()), 14)

    def test_every_role_has_its_own_responsibility_and_capability(self):
        responsibilities = [item["responsibility"] for item in roster()]
        capabilities = [item["capability"] for item in roster()]
        self.assertEqual(len(set(responsibilities)), 14, "two roles share a responsibility")
        self.assertEqual(len(set(capabilities)), 14, "two roles share a capability")

    def test_every_role_except_the_director_runs_operations_of_its_own(self):
        signatures = {}
        for key, specialist in SPECIALISTS.items():
            steps = specialist.steps({"name": "Asset"})
            if key == "director":
                self.assertEqual(steps, [], "the director plans; it does not run Blender")
                continue
            self.assertTrue(steps, key)
            signatures[key] = tuple(name for name, _ in steps)
        self.assertEqual(len(set(signatures.values())), len(signatures),
                         "two specialists run the same operations in the same order")

    def test_every_role_but_the_director_has_a_check_that_can_fail(self):
        for key, specialist in SPECIALISTS.items():
            if key == "director":
                continue
            ok, notes = specialist.verify([{"status": "ok", "result": {}}])
            self.assertFalse(ok, "%s passed on an empty result" % (key,))

    def test_the_plan_names_only_roster_members(self):
        plan = production.plan("deliver an asset")
        self.assertEqual(len(plan["steps"]), len(PRODUCTION_ORDER))
        for step in plan["steps"]:
            self.assertIn(step["specialist"], SPECIALISTS)
        self.assertEqual(plan["roster"], 14)

    def test_a_plan_naming_an_unknown_specialist_is_refused(self):
        with self.assertRaises(KeyError):
            production.plan("deliver an asset", order=["modelling", "wizardry"])


if __name__ == "__main__":
    unittest.main()
