"""DICOM ingestion: the metadata is the geometry, so it is checked before anything is built.

The series test runs only where a series has been placed, and says where to get one. CI does
not run it: the data is not in the repository.
"""
import importlib.util
import os
import unittest

from core.blender import dicom

HAVE = all(importlib.util.find_spec(name) is not None for name in ("pydicom", "numpy"))
SERIES = os.environ.get("P4_DICOM_DIR", "")
REASON = ("no DICOM series here: set P4_DICOM_DIR to a directory of .dcm files. The series this "
          "was tested on came from the TCIA 4D-Lung collection (CC BY 3.0, stated in the "
          "LICENSE file shipped with the download). CI does not run this test.")


@unittest.skipUnless(HAVE, "pydicom and numpy are needed to read a series")
class TestRefusals(unittest.TestCase):
    def test_an_empty_directory_is_refused_with_the_path(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError) as caught:
                dicom.read_series(directory)
            self.assertIn(directory, str(caught.exception))

    def test_a_missing_reader_is_a_stated_limitation(self):
        with self.assertRaises(RuntimeError) as caught:
            dicom._require("a_module_that_is_not_installed", "reading DICOM")
        self.assertIn("not installed", str(caught.exception))


@unittest.skipUnless(HAVE and SERIES and os.path.isdir(SERIES), REASON)
class TestARealSeries(unittest.TestCase):
    def test_the_series_becomes_a_volume_with_its_geometry(self):
        record = dicom.read_series(SERIES)
        self.assertEqual(len(record["shape"]), 3)
        self.assertEqual(len(record["voxel_spacing_mm"]), 3)
        self.assertTrue(all(value > 0 for value in record["voxel_spacing_mm"]))
        self.assertEqual(len(record["orientation"]), 6)
        self.assertEqual(record["modality"], "CT")
        self.assertTrue(record["evenly_spaced"])
        # CT in Hounsfield units: air is about -1000, so a range that does not reach below
        # -500 means the rescale was not applied.
        self.assertLess(record["hu_range"][0], -500.0)


if __name__ == "__main__":
    unittest.main()
