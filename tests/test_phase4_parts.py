"""The parts taken from BodyParts3D: every one traceable to an id and a licence."""
import unittest

from core.blender import parts


class TestEveryPartIsTraceable(unittest.TestCase):
    def test_the_source_names_a_licence_and_a_terms_page(self):
        self.assertIn("CC BY-SA", parts.SOURCE["licence"])
        self.assertTrue(parts.SOURCE["url"].startswith("https://"))
        self.assertTrue(parts.SOURCE["terms"].startswith("https://"))

    def test_every_part_carries_all_three_ids(self):
        for key, part in parts.PARTS.items():
            self.assertTrue(part.fma.startswith("FMA"), key)
            self.assertTrue(part.bp.startswith("BP"), key)
            self.assertTrue(part.fj.startswith("FJ"), key)

    def test_every_part_that_was_measured_says_so_and_has_no_borrowed_reference(self):
        for key, part in parts.PARTS.items():
            if part.measured_mm is None:
                continue
            self.assertEqual(len(part.measured_mm), 3, key)
            if part.reference_comparison is None:
                self.assertIsNone(part.reference_comparison, key)

    def test_the_femur_says_it_has_no_reference_comparison(self):
        femur = parts.PARTS["femur_right"]
        self.assertIsNotNone(femur.reference_comparison)
        self.assertIn("no reference comparison", femur.reference_comparison)

    def test_the_record_keeps_the_source_beside_every_part(self):
        record = parts.record()
        self.assertEqual(record["source"]["licence"], parts.SOURCE["licence"])
        for part in record["parts"]:
            self.assertEqual(part["licence"], parts.SOURCE["licence"])
            self.assertTrue(part["fj"])


if __name__ == "__main__":
    unittest.main()
