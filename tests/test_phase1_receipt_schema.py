"""The receipt's shape, declared and checked, so a later phase can read it.

A receipt is the only thing Phase 2 will have to go on when it asks what the host agent
did. A field that appears without being declared, a status that is not in the vocabulary,
or a version a reader silently half-reads is how a durable record becomes a guess.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from core.host import receipts, risk


class TestTheReceiptDeclaresItsShape(unittest.TestCase):
    def test_every_field_a_receipt_writes_is_declared(self):
        written = tuple(receipts.ActionReceipt(operation="click").as_dict())
        self.assertEqual(written, receipts.RECEIPT_FIELDS,
                         "a field was added or removed without being declared")

    def test_a_receipt_names_its_schema_and_version(self):
        written = receipts.ActionReceipt(operation="click").as_dict()
        self.assertEqual(written["schema"], receipts.RECEIPT_SCHEMA)
        self.assertEqual(written["schema_version"], receipts.SCHEMA_VERSION)
        self.assertIsInstance(written["schema_version"], int)

    def test_the_required_fields_are_all_declared(self):
        self.assertEqual([name for name in receipts.REQUIRED_FIELDS
                          if name not in receipts.RECEIPT_FIELDS], [])

    def test_the_status_vocabulary_is_the_six_and_a_seventh_is_a_decision(self):
        # A new status is a schema change, not a detail: a reader that does not know it
        # would have to guess whether the action ran. Pinned so adding one is deliberate.
        declared = {value for name, value in vars(receipts.Status).items()
                    if name.isupper() and isinstance(value, str)}
        self.assertEqual(declared, {"VERIFIED_SUCCESS", "EXECUTED_UNVERIFIED", "FAILED",
                                    "TIMED_OUT", "DENIED", "APPROVAL_REQUIRED"})


class TestAnOlderReceiptStillParses(unittest.TestCase):
    def test_a_receipt_written_before_the_version_existed_parses(self):
        directory = Path(tempfile.mkdtemp())
        path = directory / "receipts.jsonl"
        # Exactly what a version-1 writer produced: the fields, no declaration of them.
        path.write_text(json.dumps({
            "action_id": "a1", "operation": "click", "status": "FAILED",
            "parameters": {}, "result": {}, "evidence": [], "warnings": [],
            "started_at": 1.0, "finished_at": 2.0, "duration_ms": 1000.0,
        }) + "\n", encoding="utf-8")
        log = receipts.ReceiptLog(path)
        stored = log.read()
        self.assertEqual(len(stored), 1)
        parsed = receipts.normalise_receipt(stored[0])
        self.assertEqual(parsed["schema_version"], receipts.SCHEMA_VERSION_UNVERSIONED)
        self.assertEqual(parsed["schema"], receipts.RECEIPT_SCHEMA)
        for name in receipts.RECEIPT_FIELDS:
            self.assertIn(name, parsed, f"a version-1 receipt lost {name}")
        self.assertEqual(parsed["action_id"], "a1")

    def test_a_receipt_written_now_comes_back_with_its_version(self):
        directory = Path(tempfile.mkdtemp())
        log = receipts.ReceiptLog(directory / "receipts.jsonl")
        receipt = receipts.ActionReceipt(operation="click")
        receipt.status = receipts.Status.VERIFIED_SUCCESS
        log.append(receipt)
        parsed = receipts.normalise_receipt(log.read()[-1])
        self.assertEqual(parsed["schema_version"], receipts.SCHEMA_VERSION)
        self.assertEqual(parsed["status"], receipts.Status.VERIFIED_SUCCESS)


class TestAnUnknownShapeIsReportedRatherThanHalfRead(unittest.TestCase):
    def test_a_newer_version_is_named(self):
        payload = receipts.ActionReceipt(operation="click").as_dict()
        payload["schema_version"] = receipts.SCHEMA_VERSION + 1
        parsed = receipts.normalise_receipt(payload)
        self.assertTrue(any("newer schema" in text for text in parsed["warnings"]),
                        parsed["warnings"])

    def test_a_receipt_of_another_shape_is_named(self):
        payload = receipts.ActionReceipt(operation="click").as_dict()
        payload["schema"] = "sovereign-twin.something-else"
        parsed = receipts.normalise_receipt(payload)
        self.assertTrue(any("another shape" in text for text in parsed["warnings"]),
                        parsed["warnings"])

    def test_a_field_this_reader_does_not_know_is_kept(self):
        payload = receipts.ActionReceipt(operation="click").as_dict()
        payload["memory_ref"] = "phase-5-will-want-this"
        parsed = receipts.normalise_receipt(payload)
        self.assertEqual(parsed["memory_ref"], "phase-5-will-want-this")

    def test_a_line_that_could_not_be_parsed_is_reported_as_such(self):
        parsed = receipts.normalise_receipt({"unreadable": "{\"truncated\": "})
        self.assertEqual(parsed["schema_version"], 0)
        self.assertTrue(parsed["warnings"], parsed)

class TestTheOperationTableIsVersioned(unittest.TestCase):
    """A later phase reads the table's version instead of assuming what it saw once."""

    def test_the_table_says_which_version_it_is(self):
        described = risk.describe_table()
        self.assertEqual(described["version"], risk.TABLE_VERSION)
        self.assertIsInstance(described["version"], int)

    def test_the_table_describes_every_operation_and_no_others(self):
        described = risk.describe_table()
        self.assertEqual([entry["name"] for entry in described["operations"]],
                         list(risk.NAMES))
        for entry in described["operations"]:
            self.assertEqual(set(entry), {"name", "risk", "summary", "required",
                                          "optional", "target", "implemented",
                                          "idempotent"})

    def test_an_operation_that_is_not_implemented_says_so(self):
        described = {entry["name"]: entry for entry in risk.describe_table()["operations"]}
        unimplemented = [name for name, entry in described.items()
                         if not entry["implemented"]]
        self.assertTrue(unimplemented, "the table claims every operation runs")
        for name in unimplemented:
            self.assertFalse(risk.OPERATIONS[name].implemented, name)

    def test_describing_the_table_cannot_run_anything(self):
        # The description is data: no callable, no dispatch handle, nothing a caller
        # could mistake for a way to act without the agent.
        described = risk.describe_table()
        self.assertIsInstance(described, dict)
        self.assertFalse([key for key in described if callable(described[key])])
        for entry in described["operations"]:
            self.assertFalse([key for key in entry if callable(entry[key])], entry["name"])
