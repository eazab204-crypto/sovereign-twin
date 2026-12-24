"""The atlas method's rules, and the numbers it has actually produced.

The real registration runs in the `blender`-adjacent environment where SimpleITK is installed and
where three MSD cases are on disk; that run is not in CI, and the skip says so. What is tested
here is everything that can be tested without it: the fusion rule, the refusals, and the record of
what the method measured - including that the record keeps the worse attempt.
"""
import unittest

from core.blender import atlas

try:
    import SimpleITK  # noqa: F401
    HAVE_SITK = True
except ImportError:  # pragma: no cover - exercised where the optional package is absent
    HAVE_SITK = False


class TestTheFusionRule(unittest.TestCase):
    def test_majority_vote_is_a_majority_and_not_an_intersection(self):
        import numpy as np
        a = np.array([[1, 1, 1], [0, 1, 0]], dtype=bool)
        b = np.array([[1, 0, 1], [1, 1, 0]], dtype=bool)
        c = np.array([[0, 1, 1], [0, 1, 1]], dtype=bool)
        fused = atlas.fuse([a, b, c])
        # Two of three is inside; one of three is not. An intersection would drop the first
        # column, and a union would keep everything.
        self.assertTrue(fused[0, 0])
        self.assertFalse(fused[1, 0])
        self.assertEqual(int(fused.sum()), 4)

    def test_two_atlases_need_both(self):
        import numpy as np
        a = np.array([True, True, False])
        b = np.array([True, False, False])
        self.assertEqual(list(atlas.fuse([a, b])), [True, False, False])

    def test_fusing_nothing_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            atlas.fuse([])
        self.assertIn("at least one mask", str(caught.exception))

    def test_segmenting_with_no_atlas_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            atlas.segment("target.nii.gz", [])
        self.assertIn("at least one atlas", str(caught.exception))


class TestTheRecordOfWhatItMeasured(unittest.TestCase):
    def test_the_record_keeps_both_runs_and_the_worse_one(self):
        two = atlas.MEASURED["two_atlases"]["metrics"]
        three = atlas.MEASURED["three_atlases"]["metrics"]
        self.assertGreater(three["dice"], two["dice"])
        self.assertEqual(atlas.MEASURED["pyramid_attempt"]["verdict"][:5], "worse")

    def test_the_verdict_does_not_call_a_poor_dice_a_success(self):
        verdict = atlas.MEASURED["verdict"]
        self.assertIn("still a poor segmentation", verdict)
        self.assertIn("registration", verdict)
        # The threshold this replaced is named so a reader can see what "better" means.
        self.assertIn("0.065493", verdict)

    def test_every_setting_is_written_down_with_its_reason(self):
        for key, reason in atlas.SETTINGS.items():
            self.assertGreater(len(reason), 20, key)


class TestTheMissingDependency(unittest.TestCase):
    def test_without_simpleitk_the_refusal_names_the_package(self):
        if HAVE_SITK:
            self.skipTest("SimpleITK is installed here, so the refusal cannot be exercised")
        with self.assertRaises(RuntimeError) as caught:
            atlas.register("a.nii.gz", "b.nii.gz", "c.nii.gz")
        self.assertIn("SimpleITK", str(caught.exception))
