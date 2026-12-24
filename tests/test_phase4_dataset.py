"""Real-dataset reconstruction: the rules, and the run when the data is there.

The unit tests need no dataset and no numpy-free gymnastics: they check the refusals and the
metric arithmetic on tiny grids. The dataset test runs only where the data has been placed, and
it says in its skip reason where to get it. **CI does not run it** - the dataset is 1 GB and is
not in the repository - so a green CI run is not evidence that a real scan was reconstructed.
"""
import importlib.util
import os
import unittest
from pathlib import Path

from core.blender import imaging

NUMPY = importlib.util.find_spec("numpy") is not None
SCIPY = importlib.util.find_spec("scipy") is not None

DATASET = os.environ.get("P4_DATASET_DIR", "")
REASON = ("no real dataset here: set P4_DATASET_DIR to a directory holding "
          "imagesTr/spleen_2.nii.gz and labelsTr/spleen_2.nii.gz from "
          "https://msd-for-monai.s3-us-west-2.amazonaws.com/Task09_Spleen.tar "
          "(CC-BY-SA 4.0). CI does not run this test.")


class TestTheDatasetRecordSaysWhatItIs(unittest.TestCase):
    def test_the_dataset_is_recorded_with_its_licence_and_citation(self):
        record = imaging.DATASETS["msd-spleen"]
        self.assertIn("CC-BY-SA", record["licence"])
        self.assertTrue(record["url"].startswith("https://"))
        self.assertTrue(record["citation"])
        self.assertIn("reference standard", record["reference_standard"])

    def test_a_missing_reader_is_a_stated_limitation_not_a_fallback(self):
        # The dependencies are imported explicitly, one per name, so an unknown name is
        # refused by name rather than resolved from a string.
        with self.assertRaises(RuntimeError) as caught:
            imaging._require("a_module_that_is_not_installed", "reading a scan")
        self.assertIn("not a dependency this module knows how to import",
                      str(caught.exception))


@unittest.skipUnless(NUMPY and SCIPY, "numpy and scipy are needed for the metric arithmetic")
class TestTheMetricsAreTheMetrics(unittest.TestCase):
    def test_dice_and_iou_of_identical_masks(self):
        a = [[[1, 1], [0, 0]], [[0, 0], [0, 0]]]
        metrics = imaging.metrics_against_reference(a, a, (1.0, 1.0, 1.0))
        self.assertEqual(metrics["dice"], 1.0)
        self.assertEqual(metrics["iou"], 1.0)
        self.assertEqual(metrics["hausdorff_mm"], 0.0)

    def test_dice_of_disjoint_masks_is_zero_and_the_distance_is_not(self):
        a = [[[1, 0], [0, 0]], [[0, 0], [0, 0]]]
        b = [[[0, 0], [0, 0]], [[0, 0], [0, 1]]]
        metrics = imaging.metrics_against_reference(a, b, (1.0, 1.0, 1.0))
        self.assertEqual(metrics["dice"], 0.0)
        self.assertGreater(metrics["hausdorff_mm"], 0.0)

    def test_masks_on_different_grids_are_refused(self):
        with self.assertRaises(ValueError):
            imaging.metrics_against_reference([[[1, 0]]], [[[1, 0], [0, 0]]], (1.0, 1.0, 1.0))


@unittest.skipUnless(DATASET and (Path(DATASET) / "imagesTr/spleen_2.nii.gz").is_file(), REASON)
class TestARealScan(unittest.TestCase):
    def test_one_ct_case_is_ingested_reconstructed_and_measured(self):
        image = str(Path(DATASET) / "imagesTr/spleen_2.nii.gz")
        label = str(Path(DATASET) / "labelsTr/spleen_2.nii.gz")
        record = imaging.reconstruct_nifti(image, label)
        self.assertTrue(record["validation_state"]["image_ingested"])
        self.assertTrue(record["validation_state"]["spatial_metadata_preserved"])
        self.assertEqual(len(record["image"]["voxel_spacing_mm"]), 3)
        self.assertGreater(record["image"]["determinant"], 0)
        self.assertGreater(record["surface"]["face_count"], 1000)
        self.assertGreater(record["metrics"]["reference_volume_mm3"], 1000.0)
        # A threshold is not an organ segmentation, and this asserts the record says so
        # rather than that the score is good.
        self.assertIn("not an organ segmentation", record["segmentation"]["note"])


if __name__ == "__main__":
    unittest.main()
