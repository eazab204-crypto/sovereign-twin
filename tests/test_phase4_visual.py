"""Visual assessment: what the image can be measured for, and what it cannot.

The point of these tests is the separation. A blank frame must fail the measurements, a
detailed one must pass them, and neither result may be presented as a judgement of quality.
"""
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from core.blender import visual


def write_png(path: Path, width: int, height: int, pixel) -> Path:
    """A PNG written by hand, so the test does not depend on an imaging library."""
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for x in range(width):
            raw.extend(pixel(x, y))
    def chunk(kind, payload):
        return (struct.pack(">I", len(payload)) + kind + payload
                + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b""))
    path.write_bytes(data)
    return path


class TestReadingAnImage(unittest.TestCase):
    def test_a_written_png_reads_back_with_its_size(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write_png(Path(directory) / "flat.png", 8, 6, lambda x, y: (10, 10, 10))
            image = visual.read_png(str(path))
            self.assertEqual((image.width, image.height, image.channels), (8, 6, 3))
            self.assertEqual(len(image.pixels), 8 * 6 * 3)

    def test_something_that_is_not_a_png_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "not.png"
            path.write_bytes(b"not a png at all")
            with self.assertRaises(ValueError):
                visual.read_png(str(path))


class TestTheMeasurementsFindRealProblems(unittest.TestCase):
    def test_a_blank_frame_is_reported_as_blank(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write_png(Path(directory) / "blank.png", 32, 32, lambda x, y: (0, 0, 0))
            record = visual.record(str(path))
            issues = [item["issue"] for item in record["issues"]]
            self.assertFalse(record["clean"])
            self.assertTrue(any("flat" in issue for issue in issues))
            self.assertTrue(any("nothing is in the frame" in issue for issue in issues))

    def test_a_clipped_frame_is_reported_as_clipped(self):
        with tempfile.TemporaryDirectory() as directory:
            # Half the frame is pure white and half is a gradient: bright, but clipped.
            path = write_png(Path(directory) / "clipped.png", 32, 32,
                             lambda x, y: (255, 255, 255) if y < 16 else (x * 8, x * 8, x * 8))
            record = visual.record(str(path))
            self.assertGreater(record["technical"]["clipped_high_fraction"], 0.02)
            self.assertTrue(any("clipped" in item["issue"] for item in record["issues"]))

    def test_a_frame_with_a_subject_passes_the_measurements(self):
        with tempfile.TemporaryDirectory() as directory:
            def pixel(x, y):
                inside = 8 <= x < 24 and 8 <= y < 24
                value = 200 if inside else 0
                return (value, value, value)
            path = write_png(Path(directory) / "subject.png", 32, 32, pixel)
            record = visual.record(str(path))
            self.assertTrue(record["clean"], record["issues"])
            self.assertGreater(record["technical"]["edge_fraction"], 0.005)


class TestTheSeparationIsKept(unittest.TestCase):
    def test_the_record_says_what_the_numbers_are_and_are_not(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write_png(Path(directory) / "subject.png", 16, 16,
                             lambda x, y: (200, 200, 200) if 4 <= x < 12 and 4 <= y < 12
                             else (0, 0, 0))
            record = visual.record(str(path), visual_note="reads as a bright square")
            self.assertIn("the numbers above are measurements", record["separation"])
            self.assertEqual(record["visual_assessment"]["by"], "an agent, looking at the image")
            self.assertIn("not", record["visual_assessment"])
            self.assertIn("expert review", record["visual_assessment"]["not"])


if __name__ == "__main__":
    unittest.main()
