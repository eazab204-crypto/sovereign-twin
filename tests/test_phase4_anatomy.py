"""The medical model's provenance rules, checked without Blender.

These are unit tests. They are not evidence that a model was built - that is the Blender
background test in `test_phase4_blender_real.py`. What they hold is the rule that decides
whether a structure may be built at all: a source, a licence, a confidence, or nothing.
"""
import unittest

from core.blender import anatomy


class TestEveryStructureCarriesItsSource(unittest.TestCase):
    def setUp(self):
        self.plan = anatomy.record()
        self.structures = self.plan["structures"]

    def test_the_plan_has_structures_and_each_one_names_a_reference(self):
        self.assertTrue(self.structures)
        for structure in self.structures:
            self.assertTrue(structure["source"], structure["name"])
            self.assertIn(structure["source"], anatomy.REFERENCES, structure["name"])
            self.assertIn(structure["confidence"], anatomy.CONFIDENCE_LEVELS, structure["name"])

    def test_every_dimension_names_the_reference_it_came_from(self):
        for structure in self.structures:
            self.assertTrue(structure["dimensions"], structure["name"])
            for dimension in structure["dimensions"]:
                self.assertIn(dimension["reference"], anatomy.REFERENCES)
                self.assertIn(dimension["confidence"], anatomy.CONFIDENCE_LEVELS)
                self.assertGreater(dimension["millimetres"], 0.0)

    def test_the_reference_carries_a_licence_a_doi_and_a_url(self):
        for reference in self.plan["references"]:
            self.assertIn("CC BY", reference["licence"])
            self.assertTrue(reference["doi"].startswith("10."))
            self.assertTrue(reference["url"].startswith("https://"))
            self.assertTrue(reference["table"])
            self.assertTrue(reference["limitation"], "a source with no stated limitation")

    def test_a_structure_with_no_source_is_refused(self):
        invented = {"name": "L3_Something", "source": "", "confidence": "measured",
                    "dimensions": []}
        with self.assertRaises(ValueError) as caught:
            anatomy.require_source(invented)
        self.assertIn("not built", str(caught.exception))

    def test_a_structure_naming_an_unknown_reference_is_refused(self):
        invented = {"name": "L3_Something", "source": "a-paper-i-remember",
                    "confidence": "measured", "dimensions": []}
        with self.assertRaises(ValueError):
            anatomy.require_source(invented)

    def test_a_dimension_with_an_unrecognised_confidence_is_refused(self):
        structure = {"name": "L3_Something", "source": anatomy.L3_META_ANALYSIS.key,
                     "confidence": "measured",
                     "dimensions": [{"name": "Width", "millimetres": 1.0,
                                     "reference": anatomy.L3_META_ANALYSIS.key,
                                     "confidence": "probably fine"}]}
        with self.assertRaises(ValueError) as caught:
            anatomy.require_source(structure)
        self.assertIn("confidence", str(caught.exception))


class TestWhatWasNotBuiltAndWhy(unittest.TestCase):
    def test_every_unbuilt_structure_states_a_reason(self):
        unbuilt = anatomy.l3_plan()["unbuilt"]
        self.assertTrue(unbuilt, "a complete-looking vertebra that silently omits the arch")
        for item in unbuilt:
            self.assertTrue(item["reason"], item["name"])
            self.assertGreater(len(item["reason"]), 20, item["name"])

    def test_the_arch_is_named_as_unbuilt(self):
        names = {item["name"] for item in anatomy.l3_plan()["unbuilt"]}
        for expected in ("L3_Lamina", "L3_SpinousProcess", "L3_TransverseProcess",
                         "L3_ArticularProcesses"):
            self.assertIn(expected, names)


class TestTheValidationStatusSaysWhatWasDone(unittest.TestCase):
    def test_the_status_is_structurally_checked_and_no_higher(self):
        status = anatomy.validation_status()
        self.assertEqual(status["status"], "Structurally checked")
        self.assertNotIn("Expert reviewed", status["reached"])
        self.assertNotIn("Reference reviewed", status["reached"])

    def test_the_states_not_reached_say_what_would_be_needed(self):
        status = anatomy.validation_status()
        for state in ("Reference reviewed", "Quantitatively validated", "Expert reviewed"):
            self.assertIn(state, status["not_reached"])
            self.assertTrue(status["not_reached"][state])

    def test_the_record_says_automated_checking_is_not_approval(self):
        status = anatomy.validation_status()
        self.assertIn("not anatomical validation", status["warning"])
        self.assertIn("never expert approval", status["warning"])


if __name__ == "__main__":
    unittest.main()
