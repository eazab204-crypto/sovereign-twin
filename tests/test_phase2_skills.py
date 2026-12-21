"""Phase 2, second half: a written procedure the brain reads before it starts.

What the owner asked for: a skill is a written procedure - when it applies, the
steps in order, the traps, and how anyone knows it is done - so a second job of
the same kind is done the way the first one was, instead of improvised again.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.skill_book import Procedure, SkillBook  # noqa: E402


CERTIFICATE = dict(
    name="Getting a course certificate",
    when="a course page offers a certificate and he asks to get it",
    steps=[
        "Open the course dashboard and find the certificate panel.",
        "Read what it asks for before clicking anything.",
        "Download the file, then check it opens and carries his name.",
    ],
    traps=["the download button sits behind the progress tab, not the course tab"],
    done=["the file is on disk and opens", "it carries his name"],
    source="work done with him",
)


class TestAProcedureIsWrittenAndRead(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.book = SkillBook(Path(self._tmp.name) / "procedures")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_a_saved_procedure_is_a_readable_markdown_file(self):
        procedure = self.book.save(**CERTIFICATE)
        self.assertTrue(procedure.path.exists())
        raw = procedure.path.read_text(encoding="utf-8")
        self.assertIn("name: Getting a course certificate", raw)
        self.assertIn("when: a course page offers a certificate", raw)
        self.assertIn("## Steps", raw)
        self.assertIn("1. Open the course dashboard", raw)
        self.assertIn("## Traps", raw)
        self.assertIn("## Done when", raw)

    def test_it_reads_back_with_every_part_in_order(self):
        self.book.save(**CERTIFICATE)
        (loaded,) = self.book.all()
        self.assertEqual(loaded.name, "Getting a course certificate")
        self.assertEqual(len(loaded.steps), 3)
        self.assertIn("the download button sits behind the progress tab", loaded.traps[0])
        self.assertEqual(loaded.done[0], "the file is on disk and opens")

    def test_saving_the_same_name_replaces_rather_than_duplicates(self):
        self.book.save(**CERTIFICATE)
        changed = dict(CERTIFICATE, steps=["A better first step.", "A second one."])
        self.book.save(**changed)
        self.assertEqual(len(self.book.all()), 1)
        (loaded,) = self.book.all()
        self.assertEqual(loaded.steps[0], "A better first step.")

    def test_a_procedure_needs_a_name_and_a_step(self):
        with self.assertRaises(ValueError):
            self.book.save(name="  ", when="x", steps=["y"])
        with self.assertRaises(ValueError):
            self.book.save(name="Something", when="x", steps=["   "])


class TestItIsReadBeforeTheJob(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.book = SkillBook(Path(self._tmp.name) / "procedures")
        self.book.save(**CERTIFICATE)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_the_right_job_finds_its_procedure(self):
        found = self.book.match("get my certificate from the course")
        self.assertIsNotNone(found)
        self.assertEqual(found.name, "Getting a course certificate")

    def test_an_unrelated_job_gets_no_procedure(self):
        self.assertIsNone(self.book.match("what is the weather in Bristol tomorrow"))
        self.assertEqual(self.book.format_for_prompt("book a table for two"), "")

    def test_the_prompt_carries_the_steps_the_traps_and_the_end(self):
        block = self.book.format_for_prompt("get my certificate from the course")
        self.assertIn("procedures/getting-a-course-certificate.md", block)
        self.assertIn("Steps, in order:", block)
        self.assertIn("1. Open the course dashboard", block)
        self.assertIn("Traps:", block)
        self.assertIn("It is done when:", block)
        # The order is the point: step one comes before step three.
        self.assertLess(block.index("1. Open the course dashboard"),
                        block.index("3. Download the file"))

    def test_a_procedure_survives_the_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "procedures"
            writer = textwrap.dedent(f"""
                import sys
                sys.path.insert(0, {str(PROJECT_ROOT)!r})
                from core.skill_book import SkillBook
                SkillBook({str(root)!r}).save(
                    name="Downloading a file",
                    when="he asks for a file from a site",
                    steps=["Open the page.", "Find the download link.", "Save it and check it."],
                    traps=["the link opens a viewer instead of downloading"],
                    done=["the file is on disk"],
                )
                print("written")
            """)
            first = subprocess.run([sys.executable, "-c", writer], capture_output=True, text=True)
            self.assertEqual(first.returncode, 0, first.stderr)

            reader = textwrap.dedent(f"""
                import sys
                sys.path.insert(0, {str(PROJECT_ROOT)!r})
                from core.skill_book import SkillBook
                book = SkillBook({str(root)!r})
                print(book.match("download that file from the site").name)
            """)
            second = subprocess.run([sys.executable, "-c", reader], capture_output=True, text=True)
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertIn("Downloading a file", second.stdout)
