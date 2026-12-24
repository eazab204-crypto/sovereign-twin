"""The real L3, taken apart: a published vertebra cut into the structures a surgeon names.

Two things are tested here and they are different things. The partition is geometry and
measurement, so it runs without Blender; the build is Blender's, so it runs there and asserts
that every structure arrives as its own selectable object under one root.

Both need the source geometry, which is not in this repository: BodyParts3D is 1.3 GB and the
licence requires its attribution to travel with the data, so `P4_BP3D_DIR` points at a checkout
of it. CI does not run these tests and the skip says so - a skip here is not evidence.
"""
import os
import unittest
from pathlib import Path

from core.blender import anatomy_l3

HAVE_NUMPY = True
try:
    import numpy  # noqa: F401
except ImportError:  # pragma: no cover - exercised only where numpy is absent
    HAVE_NUMPY = False

BP3D = os.environ.get("P4_BP3D_DIR", "")
OBJ = Path(BP3D) / "FJ3162.obj" if BP3D else None
REASON = ("no BodyParts3D here: set P4_BP3D_DIR to a checkout of the archive (the FJ3162.obj "
          "of FMA13074, third lumbar vertebra, is what these tests read; the archive is "
          "CC BY-SA 2.1 Japan and its attribution travels with it). CI does not run these "
          "tests.")
BLENDER = os.environ.get("BLENDER_PATH", "")
#: This class needs both, so it says so once: a skip whose reason names only half the missing
#: thing sends a reader to install the wrong half.
BOTH_REASON = ("no BodyParts3D and Blender together here: set P4_BP3D_DIR to a BodyParts3D "
               "checkout and BLENDER_PATH to a Blender binary. CI runs neither, because the "
               "archive is not in the repository.")


@unittest.skipUnless(HAVE_NUMPY and BP3D and OBJ.is_file(), REASON)
class TestThePartitionOfARealVertebra(unittest.TestCase):
    """What the partition produces, measured against the reference it is compared to."""

    @classmethod
    def setUpClass(cls):
        cls.record = anatomy_l3.partition(str(OBJ))

    def test_the_anatomical_frame_is_measured_and_not_assumed(self):
        frame = self.record["frame"]
        self.assertEqual(frame["axes"], {"medio_lateral": 0, "antero_posterior": 1,
                                         "cranio_caudal": 2})
        # The cranio-caudal axis is the one whose two flat ends carry the most area, and on
        # this bone that is the z axis by a clear margin.
        areas = frame["evidence"]["end_plate_area_mm2"]
        self.assertGreater(areas["z"], areas["x"])
        self.assertGreater(areas["z"], areas["y"])
        self.assertLess(frame["evidence"]["mirror_mismatch_mm"]["x"],
                        frame["evidence"]["mirror_mismatch_mm"]["y"])
        # The whole-body frame is the check on the axis meaning: L3 sits at about a metre up.
        self.assertGreater(frame["extent_mm"]["cranio_caudal"], 35.0)
        self.assertLess(frame["extent_mm"]["cranio_caudal"], 50.0)

    def test_which_way_plus_x_points_is_established_from_the_source_itself(self):
        handedness = self.record["handedness"]
        self.assertEqual(handedness["plus_x_is"], "left")
        self.assertIn("FMA24474", handedness["evidence"])
        correction = self.record["rib_handedness_correction"]
        self.assertIn("FJ3228", correction["is"])
        self.assertIn("LEFT", correction["is"])

    def test_every_structure_is_present_and_the_faces_add_up(self):
        names = [item["name"] for item in self.record["structures"]]
        for expected in ("L3_Body", "L3_Pedicle_Left", "L3_Pedicle_Right", "L3_Lamina_Left",
                         "L3_Lamina_Right", "L3_SpinousProcess", "L3_TransverseProcess_Left",
                         "L3_TransverseProcess_Right", "L3_ArticularProcessSuperior_Left",
                         "L3_ArticularProcessSuperior_Right",
                         "L3_ArticularProcessInferior_Left",
                         "L3_ArticularProcessInferior_Right"):
            self.assertIn(expected, names)
        for structure in self.record["structures"]:
            self.assertGreater(structure["faces"], 0, structure["name"])
            self.assertGreater(structure["vertices"], 0, structure["name"])
            # Cut surfaces are open where they were cut, and saying so is the point: none of
            # these is claimed watertight.
            self.assertFalse(structure["closed"], structure["name"])
            self.assertGreater(structure["boundary_edges"], 0, structure["name"])
            self.assertEqual(structure["non_manifold_edges"], 0, structure["name"])
        totals = self.record["totals"]
        self.assertTrue(totals["faces_accounted_for"])
        self.assertEqual(totals["partition_faces"], totals["source_faces"])

    def test_the_landmarks_are_the_ones_an_anatomist_would_recognise(self):
        marks = self.record["landmarks"]
        # The body's back wall is behind its front wall, and the canal sits between the body
        # and the lamina: the three planes are in that order along the axis.
        self.assertLess(marks["body_anterior_plane_mm"], marks["body_posterior_plane_mm"])
        self.assertLess(marks["body_posterior_plane_mm"], marks["canal_back_mm"])
        self.assertLess(marks["canal_back_mm"], marks["spinous_tip_ap_mm"])
        self.assertGreater(marks["body_height_mm"], 20.0)
        self.assertLess(marks["body_height_mm"], 34.0)
        self.assertGreater(marks["canal_width_mm"], 15.0)
        self.assertLess(marks["canal_width_mm"], 30.0)
        for side in ("left", "right"):
            pedicle = marks["pedicle_measured"][side]
            self.assertGreater(pedicle["width_mm"], 5.0)
            self.assertLess(pedicle["width_mm"], 15.0)

    def test_the_comparisons_are_made_and_the_disagreements_are_kept(self):
        comparisons = self.record["comparisons"]
        self.assertGreaterEqual(len(comparisons), 10)
        for item in comparisons:
            self.assertEqual(item["reference"], "bonczar-2024-lumbar-meta-analysis")
            self.assertTrue(item["verdict"])
        within = [item for item in comparisons
                  if str(item["verdict"]).startswith("within one standard error")]
        outside = [item for item in comparisons
                   if str(item["verdict"]).startswith("outside one standard error")]
        # A comparison that always agrees is not a comparison. This source disagrees with the
        # pooled means on several dimensions, and the record keeps them.
        self.assertTrue(within, "no dimension agreed with the reference at all")
        self.assertTrue(outside, "every dimension agreed, which is not what this source does")
        height = [item for item in comparisons
                  if item["what"].startswith("vertebral body height")][0]
        self.assertLess(abs(height["deviation_percent"]), 5.0)

    def test_the_status_stops_where_the_evidence_stops(self):
        status = self.record["validation"]
        self.assertEqual(status["status"], "Reference Compared")
        self.assertIn("Expert Reviewed", status["not_reached"])
        self.assertIn("Quantitatively validated", status["not_reached"])
        self.assertIn("anatomist", status["warning"])

    def test_the_ligaments_are_absent_because_the_source_has_none(self):
        absent = self.record["not_built"]
        names = [item["name"] for item in absent]
        self.assertIn("L3_SurroundingLigaments", names)
        ligaments = [item for item in absent if item["name"] == "L3_SurroundingLigaments"][0]
        self.assertIn("does not invent geometry", ligaments["reason"])
        self.assertEqual(anatomy_l3.LIGAMENTS_ABSENT["vertebral"], 0)

    def test_the_geometry_for_blender_is_in_metres_and_covers_the_same_faces(self):
        geometry = anatomy_l3.geometry(str(OBJ))
        self.assertEqual(len(geometry["structures"]), 12)
        total = 0
        for name, part in geometry["structures"].items():
            self.assertTrue(part["vertices"], name)
            total += part["faces_count"]
            span = [max(point[axis] for point in part["vertices"])
                    - min(point[axis] for point in part["vertices"]) for axis in range(3)]
            self.assertLess(max(span), 0.15, name)
        self.assertEqual(total, geometry["source_faces"])


@unittest.skipUnless(BLENDER and Path(BLENDER).is_file() and BP3D and OBJ and OBJ.is_file(),
                     BOTH_REASON)
class TestThePartitionInBlender(unittest.TestCase):
    """The same partition, built: one selectable object per structure, under one root."""

    @classmethod
    def setUpClass(cls):
        from core.blender.bridge import BlenderBridge
        cls.bridge = BlenderBridge(executable=BLENDER, timeout_s=300.0)

    def test_each_structure_arrives_as_its_own_object_under_one_root(self):
        geometry = anatomy_l3.geometry(str(OBJ))
        record = anatomy_l3.partition(str(OBJ))
        built = self.bridge.run_many([("anatomy.partition", {
            "structures": {name: {"vertices": part["vertices"], "faces": part["faces"],
                                  "rule": next((item["rule"] for item in record["structures"]
                                                if item["name"] == name), "")}
                           for name, part in geometry["structures"].items()},
            "record": {"source": record["source"], "part": record["part"],
                       "validation": record["validation"],
                       "annotations": record["annotations"]},
        })], empty_scene=True)
        self.assertEqual(built.status, "ok", built.error)
        result = built.steps[0]["result"]
        self.assertEqual(result["count"], 12)
        self.assertEqual(len(result["annotations"]), 3)
        for structure in result["structures"]:
            self.assertEqual(structure["parent"], "L3")
            self.assertGreater(structure["polygons"], 0, structure["name"])
        names = {structure["name"] for structure in result["structures"]}
        self.assertIn("L3_Body", names)
        self.assertIn("L3_SpinousProcess", names)

        # The objects are independently selectable and each carries its own provenance.
        measured = self.bridge.run("anatomy.measure", {"objects": ["L3_Body"]})
        self.assertEqual(measured.status, "ok", measured.error)
        measured = self.bridge.run("anatomy.measure", {"objects": ["L3_SpinousProcess"]})
        self.assertEqual(measured.status, "ok", measured.error)
