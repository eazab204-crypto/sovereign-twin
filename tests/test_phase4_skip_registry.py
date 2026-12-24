"""The skip registry: a skip nobody registered is a failure, not a detail."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from skip_registry import REGISTRY, check  # noqa: E402


def fake(name):
    """A test case with a chosen class name, without unittest collecting it as a real test."""
    return type(name, (unittest.TestCase,), {"test_nothing": lambda self: None})("test_nothing")


class TestTheRegistry(unittest.TestCase):
    def test_a_registered_skip_with_its_reason_passes(self):
        self.assertEqual(check([(fake("TestRealBlender"),
                                  REGISTRY["TestRealBlender"])]), [])

    def test_an_unregistered_skip_is_refused(self):
        lines = check([(fake("SomeFutureTest"), "because the machine is tired")])
        self.assertEqual(len(lines), 1)
        self.assertIn("unregistered skip", lines[0])

    def test_a_registered_class_with_the_wrong_reason_is_refused(self):
        lines = check([(fake("TestRealBlender"), "something else entirely")])
        self.assertTrue(lines)
        self.assertIn("reason does not say", lines[0])

    def test_every_registry_entry_names_a_reason_a_reader_can_judge(self):
        for name, reason in REGISTRY.items():
            self.assertGreater(len(reason), 8, name)


if __name__ == "__main__":
    unittest.main()
