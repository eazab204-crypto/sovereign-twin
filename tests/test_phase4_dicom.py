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
        # The dependencies are imported explicitly, one per name, so an unknown name is
        # refused by name rather than resolved from a string.
        with self.assertRaises(RuntimeError) as caught:
            dicom._require("a_module_that_is_not_installed", "reading DICOM")
        self.assertIn("not a dependency this module knows how to import",
                      str(caught.exception))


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


@unittest.skipUnless(HAVE and SERIES and os.path.isdir(SERIES), REASON)
class TestASeriesThroughThePipeline(unittest.TestCase):
    def test_a_series_becomes_a_surface_that_reaches_blender(self):
        """The end-to-end path: DICOM in, a mesh in Blender, with its size in millimetres."""
        import tempfile
        from pathlib import Path as _Path

        from core.blender import imaging
        from core.blender.bridge import BlenderBridge

        blender = os.environ.get("BLENDER_PATH", "")
        if not blender or not _Path(blender).is_file():
            self.skipTest("no Blender here: the surface cannot be taken into it")
        record = dicom.read_series(SERIES)
        mask = record["volume"] >= -300.0
        self.assertGreater(int(mask.sum()), 0)
        surface = imaging.surface_from_mask(mask, record["voxel_spacing_mm"], step_size=4)
        self.assertGreater(surface["vertex_count"], 1000)
        vertices = [[value / 1000.0 for value in vertex] for vertex in surface["vertices"]]
        bridge = BlenderBridge(executable=blender, timeout_s=300.0)
        built = bridge.run_many([
            ("imaging.mesh", {"name": "CT_Tissue", "reconstruction": {
                "vertices": vertices, "faces": surface["faces"],
                "source": "a DICOM series read by core/blender/dicom.py",
                "limitation": {"patient_data": True,
                               "statement": "a threshold, not a segmentation"},
                "validation": {}}}),
            ("mesh.validate", {"name": "CT_Tissue"}),
        ], empty_scene=True)
        self.assertEqual(built.status, "ok", built.error)
        self.assertEqual(built.steps[1]["result"]["vertices"], surface["vertex_count"])


if __name__ == "__main__":
    unittest.main()
