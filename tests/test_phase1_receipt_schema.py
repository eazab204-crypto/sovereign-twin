"""The receipt's shape, declared and checked, so a later phase can read it.

A receipt is the only thing Phase 2 will have to go on when it asks what the host agent
did. A field that appears without being declared, a status that is not in the vocabulary,
or a version a reader silently half-reads is how a durable record becomes a guess.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from core.host import engines, receipts, risk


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


class TestAMissingFieldIsNeverFilledWithAPlausibleDefault(unittest.TestCase):
    """A durable record must fail toward "I do not know", never toward a confident default.

    A payload that never stated an outcome is not a failed action, and one that never
    recorded a result is not "nothing happened". Both are receipts that do not say, and the
    difference is the whole reason the schema exists.
    """

    def test_an_absent_status_is_not_reported_as_failed(self):
        parsed = receipts.normalise_receipt({"action_id": "a1", "operation": "click"})
        self.assertIsNone(parsed["status"], parsed)
        self.assertTrue(any("status" in text and "required" in text
                            for text in parsed["warnings"]), parsed["warnings"])

    def test_an_absent_result_is_not_reported_as_nothing_happened(self):
        parsed = receipts.normalise_receipt({"action_id": "a1", "operation": "click",
                                             "status": receipts.Status.VERIFIED_SUCCESS})
        self.assertIsNone(parsed["result"], parsed)
        self.assertIsNone(parsed["parameters"], parsed)
        self.assertIsNone(parsed["evidence"], parsed)

    def test_every_required_field_is_a_key_even_when_the_payload_has_none(self):
        parsed = receipts.normalise_receipt({})
        self.assertEqual([name for name in receipts.REQUIRED_FIELDS if name not in parsed],
                         [], "a reader following REQUIRED_FIELDS would get a KeyError")

    def test_the_warning_names_the_fields_that_were_missing(self):
        parsed = receipts.normalise_receipt({"action_id": "a1", "operation": "click"})
        named = [text for text in parsed["warnings"] if "written without" in text]
        self.assertTrue(named, parsed["warnings"])
        for field in ("status", "result", "evidence"):
            self.assertIn(field, named[0])

    def test_a_complete_receipt_carries_no_such_warning(self):
        complete = receipts.ActionReceipt(operation="click").as_dict()
        parsed = receipts.normalise_receipt(complete)
        self.assertEqual([text for text in parsed["warnings"] if "written without" in text],
                         [])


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
        # None, not 0: zero is not a version, and a reader comparing numbers would have
        # accepted it as one it understands.
        self.assertIsNone(parsed["schema_version"])
        self.assertEqual(parsed["schema"], "")
        self.assertTrue(parsed["warnings"], parsed)

    def test_an_unparsed_line_does_not_attribute_the_action_to_anyone(self):
        # A fresh receipt's requester is "agent". Carrying that onto a line nothing could
        # parse would attribute an action to someone on the strength of a default.
        for payload in ({"unreadable": "{\"truncated\": "}, ["x"]):
            with self.subTest(payload=payload):
                parsed = receipts.normalise_receipt(payload)
                for name in ("requester", "risk", "host", "started_at", "finished_at",
                             "duration_ms", "timestamp_utc", "timestamp_local",
                             "timezone", "project_id", "session_id", "agent_id"):
                    self.assertIsNone(parsed[name], f"{name} was fabricated")

    def test_a_receipt_that_parsed_keeps_what_it_says(self):
        complete = receipts.ActionReceipt(operation="click").as_dict()
        parsed = receipts.normalise_receipt(complete)
        self.assertEqual(parsed["requester"], "agent")
        self.assertEqual(parsed["status"], receipts.Status.FAILED)
        self.assertEqual(parsed["risk"], "")

    def test_a_payload_that_is_not_a_receipt_has_no_version_to_mistake(self):
        for payload in (["x"], "not a receipt", 7, None):
            with self.subTest(payload=payload):
                parsed = receipts.normalise_receipt(payload)
                self.assertIsNone(parsed["schema_version"], parsed)
                self.assertEqual(parsed["schema"], "")
                self.assertTrue(parsed["warnings"], parsed)
                self.assertEqual([name for name in receipts.REQUIRED_FIELDS
                                  if name not in parsed], [])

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


class TestTheEnginePayloadIsDeclaredToo(unittest.TestCase):
    """The run receipt travels inside `result`, which is a plain dict.

    Nothing above it would notice a field changing, and these are the fields a later phase
    reads one by one - they moved five times in this block alone. So the payload has its
    own declared shape, and the drift test covers it rather than only the envelope.
    """

    def _run_receipt(self):
        profile = engines.EngineProfile(name="stand-in", executable=sys.executable,
                                        configured_by="a test")
        return engines._receipt(
            profile=profile, command=["engine"], started=0.0, finished=1.0, lines=["a"],
            seen_lines=1, replaced=False, hung=False, still_running=False, exit_code=0,
            stop=None, pass_through=False)

    def test_every_field_a_run_receipt_writes_is_declared(self):
        self.assertEqual(tuple(self._run_receipt()), engines.RUN_RECEIPT_FIELDS,
                         "a run-receipt field was added or removed without being declared")

    def test_a_run_receipt_names_its_schema_and_version(self):
        receipt = self._run_receipt()
        self.assertEqual(receipt["schema"], engines.RUN_RECEIPT_SCHEMA)
        self.assertEqual(receipt["schema_version"], engines.RUN_RECEIPT_SCHEMA_VERSION)

    def test_the_run_receipt_required_fields_are_all_declared(self):
        self.assertEqual([name for name in engines.RUN_RECEIPT_REQUIRED_FIELDS
                          if name not in engines.RUN_RECEIPT_FIELDS], [])

    def test_the_tree_fields_are_required_because_a_reader_acts_on_them(self):
        for name in ("child_stopped", "group_confirmed_empty", "tree_confirmed_stopped",
                     "tree_stop_note"):
            self.assertIn(name, engines.RUN_RECEIPT_REQUIRED_FIELDS)
