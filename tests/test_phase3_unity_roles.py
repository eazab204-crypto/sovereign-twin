"""The eight specialist roles: that each one does work, and says what its work is worth."""
import json
import unittest
from pathlib import Path

from core.unity import workforce
from core.unity.project import inspect_project
from core.unity.provenance import PROVENANCES

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "unity-mini"


class FakeOperation:
    def __init__(self, payload):
        self.result = payload


class FakeResult:
    """What the bridge returns, as far as a role may look at it."""

    def __init__(self, payload, status="ok"):
        self.status = status
        self.operations = [FakeOperation(payload)] if payload is not None else []


def editor_that_answers(payload):
    def call(operation, parameters):
        return FakeResult(payload)
    return call


def editor_that_fails(operation, parameters):
    return FakeResult(None, status="failed")


class TestTheRoster(unittest.TestCase):
    def setUp(self):
        self.project = inspect_project(FIXTURE)

    def test_the_brief_s_eight_roles_are_all_there_and_distinct(self):
        self.assertEqual(len(workforce.ROLES), 8)
        letters = [role.letter for role in workforce.ROLES]
        self.assertEqual(letters, list("ABCDEFGH"))
        names = [role.name for role in workforce.ROLES]
        self.assertEqual(len(set(names)), 8, "eight roles, eight names")
        functions = [role.examine for role in workforce.ROLES]
        self.assertEqual(len(set(functions)), 8, "each role does its own work")
        for role in workforce.ROLES:
            self.assertTrue(role.mandate.strip(), f"{role.role_id} has no mandate")
            self.assertTrue(role.operations, f"{role.role_id} asks the Editor for nothing")

    def test_every_role_answers_on_a_real_project_and_labels_every_fact(self):
        reports = workforce.examine_all(self.project)
        self.assertEqual(len(reports), 8)
        for role_id, report in reports.items():
            self.assertTrue(report.findings, f"{role_id} found nothing and said nothing")
            for fact in report.findings:
                self.assertIn(fact.provenance, PROVENANCES,
                              f"{role_id} used a provenance that does not exist")

    def test_an_unknown_role_is_refused_by_name(self):
        with self.assertRaises(KeyError) as caught:
            workforce.examine("unity.chef", self.project)
        self.assertIn("unity.architect", str(caught.exception), "the refusal lists the roster")


class TestWhatARoleWillAndWillNotClaim(unittest.TestCase):
    def setUp(self):
        self.project = inspect_project(FIXTURE)

    def test_a_scene_read_without_an_editor_is_inspected_and_says_so(self):
        report = workforce.examine("unity.scene_prefab", self.project)
        provenances = {fact.provenance for fact in report.findings}
        self.assertEqual(provenances, {"inspected"},
                         "no Editor answered, so nothing may be verified")
        details = " ".join(fact.detail for fact in report.findings)
        self.assertIn("no Editor answered", details)

    def test_the_same_scene_through_an_editor_is_verified(self):
        payload = {"objects": [{"path": "Main Camera", "components": [{"type": "Transform"}]},
                               {"path": "Ground", "components": [{"type": "BoxCollider"}]}]}
        report = workforce.examine("unity.scene_prefab", self.project,
                                   editor_that_answers(payload))
        verified = report.verified()
        self.assertTrue(verified, "the Editor's answer is the one that counts as verified")
        self.assertEqual(verified[0].value[0]["path"], "Main Camera")
        expected = ["scene.inspect"] + ["prefab.inspect"] * len(self.project.prefabs)
        self.assertEqual([entry["operation"] for entry in report.operations], expected,
                         "the role asked about every scene and every prefab, and says so")

    def test_a_failed_editor_answer_is_not_turned_into_a_finding(self):
        report = workforce.examine("unity.scene_prefab", self.project, editor_that_fails)
        self.assertFalse(report.verified(), "a failed call verifies nothing")
        self.assertTrue(all(fact.provenance == "inspected" for fact in report.findings))

    def test_qa_names_the_dependency_that_stopped_it(self):
        report = workforce.examine("unity.qa", self.project)
        unrun = [fact for fact in report.findings if fact.provenance == "inferred"]
        self.assertEqual(len(unrun), 1)
        self.assertIn("licensed Editor", unrun[0].detail,
                      "an unrun test names what was missing, not just that it did not run")

    def test_qa_reports_a_real_test_run_as_verified(self):
        payload = {"passed": 2, "failed": 0}
        report = workforce.examine("unity.qa", self.project, editor_that_answers(payload))
        self.assertEqual(len(report.verified()), 1)
        self.assertEqual(report.verified()[0].value, payload)


class TestWhatTheSpecialistsFindInTheFixture(unittest.TestCase):
    def setUp(self):
        self.project = inspect_project(FIXTURE)

    def test_physics_finds_the_player_body_and_its_collider(self):
        report = workforce.examine("unity.physics", self.project)
        bodies = report.findings[0].value
        player = [body for body in bodies if body["object"] == "Player"]
        self.assertTrue(player, "the fixture's Player has physics on it")
        self.assertTrue(player[0]["rigidbody"])
        self.assertIn("CapsuleCollider", player[0]["colliders"])

    def test_the_reviewer_finds_no_broken_script_reference_in_the_fixture(self):
        report = workforce.examine("unity.reviewer", self.project)
        unresolved = report.findings[0].value
        self.assertEqual(unresolved, [],
                         "the fixture's components all resolve; a finding here is a real defect")

    def test_the_developer_sees_which_scripts_are_referenced(self):
        report = workforce.examine("unity.developer", self.project)
        unreferenced = report.findings[2].value
        self.assertTrue(any("PlayerController" in str(path) for path in
                            [f.value for f in self.project.scripts
                             if isinstance(f.value, dict)]))
        self.assertFalse([path for path in unreferenced if "PlayerController" in str(path)],
                         "PlayerController is on the prefab, so it is not unreferenced")

    def test_the_architect_reads_the_assembly_graph(self):
        report = workforce.examine("unity.architect", self.project)
        assemblies = report.findings[0].value
        self.assertTrue(assemblies, "the fixture has assembly definitions")
        self.assertTrue(any("Mini.Runtime" in str(assembly) for assembly in assemblies))

    def test_every_report_is_json_serialisable(self):
        for role_id, report in workforce.examine_all(self.project).items():
            text = json.dumps(report.as_dict())
            self.assertIn(role_id, text)


if __name__ == "__main__":
    unittest.main()
