"""The hand, the eye and the loop: the operations, the rubric, and the critic's decisions."""
import json
import unittest
from pathlib import Path

from core.agents.teams.model_critic import (DEFAULT_STATE, REMEDIES, judge, load_rubric,
                                            next_state, passed)
from core.blender.bridge import OPERATIONS

ROOT = Path(__file__).resolve().parent.parent
RUBRIC = ROOT / "core" / "blender" / "render_rubric.json"


class TestTheNewOperations(unittest.TestCase):
    def test_each_new_operation_is_on_the_contract_with_a_description(self):
        for name in ("material.cleanup", "shade.smooth", "mesh.subdivide",
                     "camera.frame_object", "render.analyze", "asset.fetch",
                     "object.transform", "world.setup", "mesh.inspect"):
            self.assertIn(name, OPERATIONS)
            self.assertTrue(OPERATIONS[name].strip(), name)


class TestTheRubric(unittest.TestCase):
    def test_the_rubric_is_readable_and_has_the_six_criteria(self):
        payload = json.loads(RUBRIC.read_text(encoding="utf-8"))
        ids = [item["id"] for item in payload["criteria"]]
        self.assertEqual(ids, ["material_colour", "no_clipping", "subject_coverage",
                               "no_stray_geometry", "smooth_surface", "anatomy_readable"])

    def test_every_criterion_says_how_it_passes_and_what_failure_means(self):
        for criterion in load_rubric():
            self.assertTrue(criterion.pass_when, criterion.id)
            self.assertTrue(criterion.failure, criterion.id)
            self.assertTrue(criterion.measure, criterion.id)

    def test_the_unmeasurable_criterion_says_so(self):
        criteria = {item.id: item for item in load_rubric()}
        self.assertIn("not machine-checkable", criteria["anatomy_readable"].measure)


class TestTheJudge(unittest.TestCase):
    def good_analysis(self):
        return {"near_target_fraction_of_subject": 0.5, "clipped_fraction": 0.0,
                "background_fraction": 0.9}

    def good_scene(self):
        return {"mesh_objects": 1, "frame_height_fraction": 0.7, "polygons": 9000,
                "subdivision_levels": 1, "smooth_shading": True}

    def test_a_good_render_passes_every_measurable_criterion(self):
        verdicts = judge(self.good_analysis(), self.good_scene(), load_rubric())
        self.assertTrue(passed(verdicts))
        unchecked = [v for v in verdicts if v["passed"] is None]
        self.assertEqual([v["id"] for v in unchecked], ["anatomy_readable"])

    def test_white_plaster_fails_on_measurement_not_on_opinion(self):
        analysis = dict(self.good_analysis(), near_target_fraction_of_subject=0.02)
        verdicts = judge(analysis, self.good_scene(), load_rubric())
        failing = [v["id"] for v in verdicts if v["passed"] is False]
        self.assertEqual(failing, ["material_colour"])

    def test_a_clipped_render_fails(self):
        analysis = dict(self.good_analysis(), clipped_fraction=0.2)
        verdicts = judge(analysis, self.good_scene(), load_rubric())
        self.assertIn("no_clipping", [v["id"] for v in verdicts if v["passed"] is False])

    def test_an_unmeasured_criterion_never_counts_as_a_pass(self):
        verdicts = judge(self.good_analysis(), self.good_scene(), load_rubric())
        anatomy = [v for v in verdicts if v["id"] == "anatomy_readable"][0]
        self.assertIsNone(anatomy["passed"])


class TestTheRemedy(unittest.TestCase):
    def test_every_criterion_has_a_remedy_or_says_it_has_none(self):
        for criterion in load_rubric():
            self.assertIn(criterion.id, REMEDIES)

    def test_fixes_are_applied_together_not_one_per_cycle(self):
        state = dict(DEFAULT_STATE)
        verdicts = [{"id": "material_colour", "passed": False, "remedy": "halve_lighting"},
                    {"id": "smooth_surface", "passed": False, "remedy": "subdivide_and_smooth"}]
        updated = next_state(state, verdicts)
        self.assertLess(updated["light_scale"], state["light_scale"])
        self.assertEqual(updated["subdivision_levels"], 1)
        self.assertTrue(updated["smooth_shading"])

    def test_nothing_failing_means_no_change(self):
        state = dict(DEFAULT_STATE)
        updated = next_state(state, [{"id": "x", "passed": True, "remedy": ""}])
        self.assertEqual(updated["light_scale"], state["light_scale"])
        self.assertEqual(updated["last_remedy"], "none needed")


if __name__ == "__main__":
    unittest.main()
