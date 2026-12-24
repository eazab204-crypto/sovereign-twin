"""The imaging workflow's rules, checked without Blender.

These are unit tests: they hold the metadata refusals, the metric properties and the
limitation statement. They are not evidence that a surface reached Blender - the Blender
background test does that - and none of them is evidence that a patient scan was reconstructed.
"""
import unittest

from core.blender import imaging


class TestASpaceThatCannotBeTrustedIsRefused(unittest.TestCase):
    def test_a_volume_with_no_spacing_is_refused(self):
        volume = imaging.synthetic_phantom()
        broken = imaging.Volume(dims=volume.dims, spacing_mm=(0.0, 0.0, 0.0),
                                origin_mm=volume.origin_mm, orientation=volume.orientation,
                                values=volume.values, source=volume.source)
        with self.assertRaises(ValueError) as caught:
            imaging.validate_spatial_metadata(broken)
        self.assertIn("spacing", str(caught.exception))

    def test_a_left_handed_frame_is_refused(self):
        volume = imaging.synthetic_phantom()
        flipped = imaging.Volume(dims=volume.dims, spacing_mm=volume.spacing_mm,
                                 origin_mm=volume.origin_mm,
                                 orientation=((-1.0, 0.0, 0.0), (0.0, 1.0, 0.0),
                                              (0.0, 0.0, 1.0)),
                                 values=volume.values, source=volume.source)
        with self.assertRaises(ValueError) as caught:
            imaging.validate_spatial_metadata(flipped)
        self.assertIn("determinant", str(caught.exception))

    def test_a_grid_that_disagrees_with_its_data_is_refused(self):
        volume = imaging.synthetic_phantom()
        short = imaging.Volume(dims=volume.dims, spacing_mm=volume.spacing_mm,
                               origin_mm=volume.origin_mm, orientation=volume.orientation,
                               values=volume.values[:-5], source=volume.source)
        with self.assertRaises(ValueError) as caught:
            imaging.validate_spatial_metadata(short)
        self.assertIn("voxels", str(caught.exception))

    def test_the_phantom_itself_passes(self):
        report = imaging.validate_spatial_metadata(imaging.synthetic_phantom())
        self.assertEqual(report["voxels"], 40 * 40 * 40)
        self.assertEqual(report["orientation_determinant"], 1.0)


class TestTheMetricsBehaveLikeTheMetrics(unittest.TestCase):
    def test_dice_of_a_mask_with_itself_is_one(self):
        volume = imaging.synthetic_phantom()
        mask = imaging.threshold_segment(volume, 0.25)
        self.assertEqual(imaging.dice(mask, mask), 1.0)

    def test_dice_of_disjoint_masks_is_zero(self):
        a = [True, True, False, False]
        b = [False, False, True, True]
        self.assertEqual(imaging.dice(a, b), 0.0)

    def test_dice_of_different_grids_is_refused(self):
        with self.assertRaises(ValueError):
            imaging.dice([True, False], [True, False, False])

    def test_refinement_moves_the_surface_closer_to_the_true_sphere(self):
        result = imaging.reconstruct()
        before = result["surface"]["deviation_before_refinement"]["max_absolute_mm"]
        after = result["refinement"]["deviation_after_refinement"]["max_absolute_mm"]
        self.assertLess(after, before)
        self.assertTrue(result["validation"]["improved"])

    def test_the_surface_is_where_the_phantom_put_it(self):
        result = imaging.reconstruct(radius_mm=12.0)
        # A block surface sits within one voxel of the true boundary, and smoothing pulls it
        # in: anything beyond a voxel and a half would mean the extraction is misplaced.
        self.assertLess(result["refinement"]["deviation_after_refinement"]["max_absolute_mm"],
                        1.5)
        self.assertGreater(result["surface"]["faces"], 1000)


class TestTheLimitationTravelsWithTheResult(unittest.TestCase):
    def test_the_result_says_it_is_not_patient_data(self):
        result = imaging.reconstruct()
        self.assertFalse(result["limitation"]["patient_data"])
        self.assertIn("synthetic phantom", result["limitation"]["statement"])

    def test_the_steps_not_executed_are_named(self):
        steps = imaging.LIMITATION["not_executed"]
        self.assertTrue(steps)
        joined = " ".join(steps).lower()
        for expected in ("dicom", "orientation", "segmentation", "reference masks"):
            self.assertIn(expected, joined)


if __name__ == "__main__":
    unittest.main()
