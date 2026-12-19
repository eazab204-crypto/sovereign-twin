"""Phase 5B-1: the shared machinery, and the roots the Wave-2 teams own.

Every test here is about a refusal that has to happen before anything is written
or believed: a path that climbs out of its root, a symlink that would be followed,
an extension that is executable, a float where money belongs, a spreadsheet
formula in a cell.
"""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.agents.contract import ContractError
from core.agents.sandbox import AgentContext
from core.agents.teams._common import (
    escape_csv_cell,
    make_operation_resolver,
    money_str,
    parse_decimal,
    parse_iso_date,
    ratio_str,
    read_capped_utf8,
    stream_sha256,
    write_contained_file,
)
from core.secrets import SecretRedactor


def _manifest() -> Any:
    from core.agents.contract import SubAgentManifest

    return SubAgentManifest(
        name="education", team="education", version="1.0.0", description="d",
        capabilities=("study_plan",), allowed_tools=(), allowed_adapters=(),
        side_effects="local_write", requires_approval=True,
        input_schema={"type": "object", "properties": {}},
        output_schema={"type": "object", "properties": {}})


def context(*, extra_roots: Optional[Dict[str, Any]] = None,
            adapters: Optional[Dict[str, Any]] = None) -> AgentContext:
    return AgentContext(_manifest(), adapters=adapters or {},
                        redactor=SecretRedactor({}), extra_roots=extra_roots)


class TestTheSharedMachinery(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="5b-common-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)

    def test_a_digest_is_the_digest_of_the_whole_file(self):
        import hashlib

        path = self.root / "a.bin"
        payload = b"x" * 200_000
        path.write_bytes(payload)
        self.assertEqual(stream_sha256(path), hashlib.sha256(payload).hexdigest())
        self.assertEqual(stream_sha256(path, chunk_size=7), hashlib.sha256(payload).hexdigest())

    def test_a_capped_read_does_not_split_a_character(self):
        path = self.root / "a.txt"
        # 199_999 ASCII bytes, then a three-byte character cut by the cap.
        path.write_bytes(b"a" * 199_999 + "€".encode("utf-8"))
        text, truncated = read_capped_utf8(path, max_bytes=200_000, max_chars=300_000)
        self.assertTrue(truncated)
        # The two bytes of the character that did not fit are buffered, not
        # decoded: the text ends cleanly instead of with a replacement character.
        self.assertEqual(len(text), 199_999)
        self.assertNotIn("\ufffd", text)

    def test_a_write_outside_the_root_is_refused(self):
        for relative in ("../escape.md", "/etc/passwd", "sub/../../escape.md"):
            with self.assertRaises(Exception):
                write_contained_file(context(extra_roots={"education": self.root}), relative,
                                     b"x", root_label="education",
                                     allowed_extensions=(".md",))

    def test_a_symlink_destination_is_refused(self):
        outside = self.root / "outside.md"
        outside.write_text("real", encoding="utf-8")
        link = self.root / "link.md"
        os.symlink(outside, link)
        with self.assertRaises(ContractError) as caught:
            write_contained_file(context(extra_roots={"education": self.root}), "link.md",
                                 b"x", root_label="education",
                                 allowed_extensions=(".md",), overwrite=True)
        self.assertIn("symlink", str(caught.exception))

    def test_an_existing_file_is_kept_unless_overwrite_is_asked_for(self):
        ctx = context(extra_roots={"education": self.root})
        first = write_contained_file(ctx, "notes.md", b"one", root_label="education",
                                     allowed_extensions=(".md",))
        self.assertEqual(len(first["sha256"]), 64)
        with self.assertRaises(ContractError):
            write_contained_file(ctx, "notes.md", b"two", root_label="education",
                                 allowed_extensions=(".md",))
        again = write_contained_file(ctx, "notes.md", b"two", root_label="education",
                                     allowed_extensions=(".md",), overwrite=True)
        self.assertEqual((self.root / "notes.md").read_bytes(), b"two")
        self.assertEqual(again["byte_size"], 3)

    def test_an_executable_extension_is_refused_even_when_it_was_allowed(self):
        with self.assertRaises(ContractError):
            write_contained_file(context(extra_roots={"education": self.root}), "run.sh",
                                 b"#!/bin/sh", root_label="education",
                                 allowed_extensions=(".sh",))

    def test_a_disallowed_extension_is_refused(self):
        with self.assertRaises(ContractError) as caught:
            write_contained_file(context(extra_roots={"education": self.root}), "notes.pdf",
                                 b"x", root_label="education", allowed_extensions=(".md",))
        self.assertIn(".md", str(caught.exception))

    def test_a_formula_in_a_cell_is_neutralised(self):
        for value in ("=1+1", "+1", "-1", "@SUM(A1)", "\t=1", "\r=1"):
            self.assertTrue(escape_csv_cell(value).startswith("'"), value)
        self.assertEqual(escape_csv_cell("plain"), "plain")
        self.assertEqual(escape_csv_cell(None), "")

    def test_a_decimal_that_is_not_a_plain_string_is_refused(self):
        for value in (0.1, True, "NaN", "Infinity", "-Infinity", "$10", "1,000", "1e5",
                      " 10", "10 ", "", "abc", None, 10):
            with self.assertRaises(ContractError, msg=repr(value)):
                parse_decimal(value, "amount")
        self.assertEqual(parse_decimal("0.10", "a") + parse_decimal("0.20", "b"),
                         Decimal("0.30"))
        self.assertEqual(money_str(Decimal("0.105")), "0.11")
        self.assertEqual(ratio_str(Decimal("0.12345")), "0.1235")
        with self.assertRaises(ContractError):
            parse_decimal("-1", "amount")
        with self.assertRaises(ContractError):
            parse_decimal("0", "amount", allow_zero=False)
        self.assertEqual(parse_decimal("-1", "amount", allow_negative=True), Decimal("-1"))

    def test_a_date_that_is_not_a_date_is_refused(self):
        self.assertEqual(str(parse_iso_date("2026-01-31", "start_date")), "2026-01-31")
        for value in ("2026-01-31T10:00:00", "", "31/01/2026", "2026-13-01", True, None):
            with self.assertRaises(ContractError, msg=repr(value)):
                parse_iso_date(value, "start_date")

    def test_the_resolver_refuses_what_the_table_does_not_hold(self):
        resolve = make_operation_resolver({"a": "cap_a", "b": "cap_b"})
        self.assertEqual(resolve("a"), "cap_a")
        self.assertEqual(resolve("a", "cap_a", allowed=("cap_a",)), "cap_a")
        for call in (lambda: resolve(""), lambda: resolve("z"),
                     lambda: resolve("a", "cap_b"),
                     lambda: resolve("a", allowed=("cap_b",))):
            with self.assertRaises(ContractError):
                call()


class TestTheExtraRoots(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="5b-roots-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)
        (self.root / "nested").mkdir()

    def test_a_named_root_contains_its_paths(self):
        ctx = context(extra_roots={"education": self.root})
        self.assertEqual(ctx.root("education"), self.root.resolve())
        self.assertEqual(ctx.path("nested/a.md", root="education"),
                         (self.root / "nested" / "a.md").resolve())
        with self.assertRaises(Exception):
            ctx.path("../outside.md", root="education")

    def test_a_root_that_was_not_given_is_absent_not_the_working_directory(self):
        ctx = context()
        with self.assertRaises(Exception):
            ctx.root("education")
        self.assertEqual(ctx.extra_roots, {})

    def test_the_context_description_carries_no_secret(self):
        described = context(extra_roots={"education": self.root}).as_dict()
        self.assertIn("education", described["extra_roots"])
        words = " ".join(str(value) for value in described.keys()).lower()
        for forbidden in ("vault", "token", "approval", "credential", "password", "secret"):
            self.assertNotIn(forbidden, words)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
