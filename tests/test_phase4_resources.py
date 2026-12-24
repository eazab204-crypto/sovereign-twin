"""Resource detection: what the machine is, and the settings that follow from it."""
import unittest

from core.blender import resources


class TestDetection(unittest.TestCase):
    def test_a_known_machine_is_reported_as_it_is(self):
        machine = resources.detect(cpu=lambda: 4, memory=lambda: 16.0,
                                   gpu=lambda: ("", "no GPU probe answered"))
        record = machine.as_record()
        self.assertEqual(record["cpu_count"], 4)
        self.assertEqual(record["memory_gb"], 16.0)
        self.assertEqual(record["gpu"], "")

    def test_a_failed_probe_is_a_note_not_a_number(self):
        machine = resources.detect(cpu=lambda: 2, memory=lambda: 0.0,
                                   gpu=lambda: ("", "no GPU probe answered"))
        notes = " ".join(machine.notes)
        self.assertIn("memory could not be read", notes)
        self.assertIn("no GPU", notes)

    def test_a_real_machine_reports_something_usable(self):
        machine = resources.detect()
        self.assertGreaterEqual(machine.cpu_count, 1)
        self.assertGreaterEqual(machine.memory_gb, 0.0)


class TestSettingsFollowTheMachine(unittest.TestCase):
    def test_a_small_machine_gets_a_small_setting(self):
        machine = resources.detect(cpu=lambda: 2, memory=lambda: 8.0, gpu=lambda: ("", ""))
        settings = resources.render_settings(machine)
        self.assertEqual(settings["samples"], 16)
        self.assertEqual(settings["engine"], "CYCLES")

    def test_a_bigger_machine_gets_more_samples(self):
        machine = resources.detect(cpu=lambda: 16, memory=lambda: 64.0, gpu=lambda: ("", ""))
        self.assertEqual(resources.render_settings(machine)["samples"], 64)

    def test_a_gpu_changes_the_engine_and_the_reason_says_why(self):
        machine = resources.detect(cpu=lambda: 8, memory=lambda: 32.0,
                                   gpu=lambda: ("NVIDIA RTX 3060, 12288 MiB", "nvidia-smi"))
        settings = resources.render_settings(machine, asset_triangles=2_000_000)
        self.assertEqual(settings["engine"], "BLENDER_EEVEE_NEXT")
        self.assertIn("RTX 3060", settings["reason"])
        self.assertEqual(settings["resolution"], [1280, 720])

    def test_every_setting_carries_the_rule_behind_it(self):
        machine = resources.detect(cpu=lambda: 4, memory=lambda: 16.0, gpu=lambda: ("", ""))
        settings = resources.render_settings(machine)
        for key in ("samples", "engine", "resolution"):
            self.assertIn(key, settings["rules"])


if __name__ == "__main__":
    unittest.main()
