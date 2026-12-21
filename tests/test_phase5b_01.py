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

    def test_an_absolute_path_or_a_parent_is_refused(self):
        from core.agents.contract import PermissionDenied

        ctx = context(extra_roots={"education": self.root})
        for path in ("/etc/notes.md", "../notes.md", "a/../../notes.md"):
            with self.assertRaises((ContractError, PermissionDenied), msg=path):
                write_contained_file(ctx, path, b"x", root_label="education",
                                     allowed_extensions=(".md",))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_a_symlinked_directory_under_the_root_is_refused(self):
        outside = Path(tempfile.mkdtemp(prefix="5b-outside-"))
        self.addCleanup(shutil.rmtree, str(outside), True)
        (self.root / "link").symlink_to(outside)
        with self.assertRaises(ContractError) as caught:
            write_contained_file(context(extra_roots={"education": self.root}),
                                 "link/notes.md", b"x", root_label="education",
                                 allowed_extensions=(".md",))
        self.assertIn("symlink", str(caught.exception))
        self.assertEqual(list(outside.iterdir()), [])

    def test_a_plain_ascii_file_between_the_two_caps_is_whole(self):
        from core.agents.teams._common import read_capped_utf8

        # 120 KB: under the byte cap, and over the character cap it used to carry.
        path = self.root / "ascii.txt"
        path.write_bytes(b"a" * 120_000)
        text, truncated = read_capped_utf8(path)
        self.assertFalse(truncated, "a 120 KB ASCII file is under the 200 KB cap")
        self.assertEqual(len(text), 120_000)

    def test_a_file_of_exactly_the_cap_is_not_truncated(self):
        from core.agents.teams._common import read_capped_utf8

        exact = self.root / "exact.txt"
        exact.write_bytes(b"a" * 1000)
        text, truncated = read_capped_utf8(exact, max_bytes=1000, max_chars=10_000)
        self.assertFalse(truncated, "a file of exactly the cap is whole")
        self.assertEqual(len(text), 1000)
        over = self.root / "over.txt"
        over.write_bytes(b"a" * 1001)
        _text, truncated = read_capped_utf8(over, max_bytes=1000, max_chars=10_000)
        self.assertTrue(truncated)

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

    def test_a_root_is_found_under_either_key(self):
        from core.agents.sandbox import AgentContext, named_root
        from core.secrets import SecretRedactor

        class Agent:
            class manifest:
                name = "a"
                team = "education"
                allowed_tools = ()
                allowed_adapters = ()

        for key in ("education", "education_root"):
            self.assertEqual(named_root({key: self.root}, "education"), self.root, key)
            ctx = AgentContext(Agent.manifest, redactor=SecretRedactor({}),
                               extra_roots={key: self.root})
            # The context and the bridge's artifact check read the same rule now,
            # so a root the bridge can see is a root the plugin can reach.
            # Resolved on both sides: the temp folder can be handed back in its
            # 8.3 short form (C:/Users/RUNNER~1/...) on Windows, and the context
            # returns the long form. Same folder, two spellings.
            self.assertEqual(Path(ctx.root("education")).resolve(), self.root.resolve(), key)
        self.assertIsNone(named_root({}, "education"))

    def test_the_context_description_carries_no_secret(self):
        described = context(extra_roots={"education": self.root}).as_dict()
        self.assertIn("education", described["extra_roots"])
        words = " ".join(str(value) for value in described.keys()).lower()
        for forbidden in ("vault", "token", "approval", "credential", "password", "secret"):
            self.assertNotIn(forbidden, words)


class TestTheEducationTeam(unittest.TestCase):
    def setUp(self) -> None:
        from core.agents.teams.education import EducationAgent

        self.root = Path(tempfile.mkdtemp(prefix="5b-edu-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)
        self.agent = EducationAgent()

    def ctx(self, capability: str) -> Any:
        return AgentContext(self.agent.manifest, redactor=SecretRedactor({}),
                            extra_roots={"education": self.root}, capability=capability)

    def run_action(self, action: str, inputs: Dict[str, Any]) -> Any:
        payload = dict(inputs)
        payload["action"] = action
        return self.agent.run(self.ctx(action), payload)

    def test_a_plan_allocates_exactly_the_hours_it_was_given(self):
        topics = [{"name": "algebra", "weight": 2}, {"name": "geometry", "weight": 1},
                  {"name": "history", "weight": 1}]
        # More days than topics, one day per topic, and fewer days than topics: the
        # sessions have to sum to the budget every time, or a plan that says six
        # hours hands over ten.
        for days, names in ((3, topics[:2]), (3, topics), (2, topics)):
            result = self.run_action("study_plan", {
                "topics": names, "total_hours": 6, "days": days,
                "start_date": "2026-01-05"})
            self.assertEqual(result.status, "completed", result.error)
            self.assertEqual(result.output["total_hours"], 6.0)
            self.assertEqual(sum(session["hours"] for session in result.output["sessions"]),
                             6.0, (days, len(names)))
            for session in result.output["sessions"]:
                self.assertEqual(round(session["hours"] * 4), session["hours"] * 4)
            self.assertEqual(result.output["sessions"][0]["date"], "2026-01-05")

    def test_an_impossible_plan_is_refused(self):
        for inputs in ({"topics": [], "total_hours": 6, "days": 3},
                       {"topics": [{"name": "a", "weight": 0}], "total_hours": 6, "days": 3},
                       {"topics": [{"name": "a", "weight": 1}, {"name": "a", "weight": 1}],
                        "total_hours": 6, "days": 3},
                       {"topics": [{"name": "a", "weight": 1}], "total_hours": 0, "days": 3},
                       {"topics": [{"name": "a", "weight": 1}], "total_hours": 6, "days": 0},
                       {"topics": [{"name": "a", "weight": 1}], "total_hours": 6, "days": 3,
                        "start_date": "2026-02-01", "exam_date": "2026-01-01"}):
            result = self.run_action("study_plan", inputs)
            self.assertEqual(result.status, "failed", inputs)

    def test_a_quiz_whose_answer_is_not_a_choice_is_refused(self):
        good = {"items": [{"prompt": "2+2?", "choices": [{"key": "a", "text": "4"},
                                                         {"key": "b", "text": "5"}],
                           "answer_key": "a", "explanation": "because four"}]}
        built = self.run_action("quiz_build", good)
        self.assertEqual(built.status, "completed")
        # The choice text is what a learner reads, and the explanation is what they
        # get when they are wrong: neither is dropped on the way through.
        self.assertEqual(built.output["items"][0]["choices"],
                         [{"key": "a", "text": "4"}, {"key": "b", "text": "5"}])
        self.assertEqual(built.output["items"][0]["explanation"], "because four")
        for broken in ({"answer_key": "z"}, {"answer_key": ""}, {"choices": [{"key": "a", "text": "4"}]},
                       {"choices": [{"key": "a", "text": "4"}, {"key": "a", "text": "5"}]}):
            item = dict(good["items"][0])
            item.update(broken)
            result = self.run_action("quiz_build", {"items": [item]})
            self.assertEqual(result.status, "failed", broken)

    def test_a_deck_is_deduplicated_and_exported_with_formulas_neutralised(self):
        result = self.run_action("flashcard_deck", {
            "cards": [{"front": "Capital of France", "back": "Paris"},
                      {"front": "capital of france", "back": "Paris"},
                      {"front": "=cmd", "back": "a formula"}],
            "output_path": "deck.tsv"})
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.output["duplicates_removed"], 1)
        self.assertEqual(result.output["count"], 2)
        self.assertEqual(len(result.output["artifact"]["sha256"]), 64)
        exported = (self.root / "deck.tsv").read_text(encoding="utf-8")
        self.assertIn("'=cmd", exported)

    def test_a_card_holding_the_delimiter_round_trips(self):
        # newline="\n" because the card under test holds a line break, and the
        # default translates \n to the platform's line ending on the way to disk -
        # on Windows the card would arrive holding \r\n and the deck would not be
        # the one this test wrote.
        (self.root / "cards.tsv").write_text(
            'front\tback\n"a\tb"\t"x, y"\n"line one\nline two"\tplain\n',
            encoding="utf-8", newline="\n")
        result = self.run_action("flashcard_deck", {"source_path": "cards.tsv"})
        self.assertEqual(result.status, "completed", result.error)
        self.assertEqual(result.output["cards"],
                         [{"front": "a\tb", "back": "x, y"},
                          {"front": "line one\nline two", "back": "plain"}])
        exported = self.run_action("flashcard_deck", {
            "cards": [{"front": "a\tb", "back": "x, y"}], "output_path": "deck.tsv"})
        self.assertEqual(exported.status, "completed", exported.error)
        import csv
        import io

        rows = list(csv.reader(io.StringIO((self.root / "deck.tsv").read_text()),
                               delimiter="\t"))
        self.assertEqual(rows, [["front", "back"], ["a\tb", "x, y"]])

    def test_every_exported_deck_reads_back_as_the_same_deck(self):
        cards = [{"front": "a, b", "back": "x\ty"}, {"front": "line\nbreak", "back": "plain"}]
        for name in ("deck.json", "deck.csv", "deck.tsv"):
            written = self.run_action("flashcard_deck", {
                "cards": cards, "output_path": name, "overwrite": True})
            self.assertEqual(written.status, "completed", (name, written.error))
            read = self.run_action("flashcard_deck", {"source_path": name})
            self.assertEqual(read.status, "completed", (name, read.error))
            self.assertEqual(read.output["cards"], cards, name)

    def test_a_markdown_deck_round_trips_but_cannot_hold_a_line_break(self):
        plain = [{"front": "a, b", "back": "x y"}]
        written = self.run_action("flashcard_deck", {
            "cards": plain, "output_path": "plain.md", "overwrite": True})
        self.assertEqual(written.status, "completed", written.error)
        read = self.run_action("flashcard_deck", {"source_path": "plain.md"})
        self.assertEqual(read.output["cards"], plain)
        # Markdown is one line per side, so a card with a line break in it cannot
        # survive the round trip. That is a property of the format, and the report
        # says so rather than the import pretending otherwise.
        broken = self.run_action("flashcard_deck", {
            "cards": [{"front": "line\nbreak", "back": "plain"}],
            "output_path": "broken.md", "overwrite": True})
        back = self.run_action("flashcard_deck", {"source_path": "broken.md"})
        self.assertNotEqual(back.output["cards"], [{"front": "line\nbreak", "back": "plain"}])

    def test_a_deck_in_a_format_it_does_not_read_is_refused(self):
        (self.root / "cards.xyz").write_text("Q: a\nA: b\n", encoding="utf-8")
        result = self.run_action("flashcard_deck", {"source_path": "cards.xyz"})
        self.assertEqual(result.status, "failed")
        self.assertIn("a deck is read from", result.error)

    def test_a_tab_inside_a_csv_field_does_not_change_the_parse(self):
        # A tab in the last field of the last row: reading the file as TSV would
        # split it and lose the rest of the card.
        (self.root / "tabbed.csv").write_text(
            'front,back\n"a, b",plain\nc,"x\ty"\n', encoding="utf-8")
        result = self.run_action("flashcard_deck", {"source_path": "tabbed.csv"})
        self.assertEqual(result.status, "completed", result.error)
        self.assertEqual(result.output["cards"],
                         [{"front": "a, b", "back": "plain"},
                          {"front": "c", "back": "x\ty"}])

    def test_a_csv_deck_with_a_duplicate_header_is_refused(self):
        (self.root / "dup.csv").write_text("front,front\na,b\n", encoding="utf-8")
        result = self.run_action("flashcard_deck", {"source_path": "dup.csv"})
        self.assertEqual(result.status, "failed")
        self.assertIn("duplicate headers", result.error)

    def test_a_budget_under_one_slot_is_refused(self):
        for hours in (0.05, 0.1):
            result = self.run_action("study_plan", {
                "topics": [{"name": "a", "weight": 1}], "total_hours": hours, "days": 1})
            self.assertEqual(result.status, "failed", hours)
            self.assertIn("0.25", result.error)

    def test_a_deck_cannot_be_exported_outside_its_root(self):
        result = self.run_action("flashcard_deck", {
            "cards": [{"front": "f", "back": "b"}], "output_path": "../deck.json"})
        self.assertNotEqual(result.status, "completed")

    def test_the_review_schedule_is_sm2_with_a_floor(self):
        result = self.run_action("review_schedule", {
            "card_id": "c1", "repetitions": 2, "interval_days": 6, "ease_factor": 1.3,
            "quality": 0, "as_of": "2026-01-01"})
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.output["ease_factor"], 1.3)
        self.assertEqual(result.output["repetitions"], 0)
        self.assertEqual(result.output["due_date"], "2026-01-02")
        # A third successful repetition multiplies, and the floor keeps a zero
        # interval at one day instead of scheduling a card for today for ever.
        third = self.run_action("review_schedule", {
            "card_id": "c1", "repetitions": 2, "interval_days": 6, "ease_factor": 2.5,
            "quality": 4, "as_of": "2026-01-01"})
        self.assertEqual(third.output["repetitions"], 3)
        self.assertEqual(third.output["interval_days"], 15)
        self.assertEqual(third.output["due_date"], "2026-01-16")
        floored = self.run_action("review_schedule", {
            "card_id": "c1", "repetitions": 2, "interval_days": 0, "ease_factor": 1.3,
            "quality": 4, "as_of": "2026-01-01"})
        self.assertEqual(floored.output["interval_days"], 1,
                         "a zero interval would come back today and never grow")
        # A good answer lifts the ease factor; a bad one lowers it, never below 1.3.
        lifted = self.run_action("review_schedule", {
            "card_id": "c1", "repetitions": 0, "interval_days": 1, "ease_factor": 2.0,
            "quality": 5, "as_of": "2026-01-01"})
        self.assertEqual(lifted.output["ease_factor"], 2.1)

    def test_an_out_of_range_review_is_refused(self):
        base = {"card_id": "c1", "repetitions": 1, "interval_days": 6, "ease_factor": 2.5,
                "quality": 4}
        self.assertEqual(self.run_action("review_schedule", base).status, "completed")
        for broken in ({"quality": 6}, {"quality": -1}, {"quality": True},
                       {"ease_factor": 1.2}, {"repetitions": -1}, {"interval_days": -1},
                       {"card_id": ""}):
            inputs = dict(base)
            inputs.update(broken)
            self.assertEqual(self.run_action("review_schedule", inputs).status, "failed",
                             broken)

    def test_a_source_over_the_read_cap_is_refused(self):
        (self.root / "huge.json").write_text("[" + " " * 200_005, encoding="utf-8")
        result = self.run_action("quiz_build", {"source_path": "huge.json"})
        self.assertEqual(result.status, "failed")
        self.assertIn("read cap", result.error)

    def test_the_plugin_refuses_a_dispatch_under_another_capability(self):
        result = self.agent.run(self.ctx("quiz_build"),
                                {"action": "study_plan", "topics": [{"name": "a", "weight": 1}],
                                 "total_hours": 2, "days": 1})
        self.assertEqual(result.status, "failed")
        self.assertIn("study_plan", result.error)


class TestTheOfficeTeam(unittest.TestCase):
    def setUp(self) -> None:
        from core.agents.teams.office import OfficeAgent

        self.root = Path(tempfile.mkdtemp(prefix="5b-office-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)
        self.agent = OfficeAgent()
        (self.root / "notes.md").write_text("# Title\n\nbody text here\n", encoding="utf-8")
        (self.root / "rows.csv").write_text("name,amount\na,1\nb,2\n", encoding="utf-8")
        (self.root / "blob.bin").write_bytes(b"\x00\x01")

    def ctx(self, capability: str) -> Any:
        return AgentContext(self.agent.manifest, redactor=SecretRedactor({}),
                            extra_roots={"office": self.root}, capability=capability)

    def run_action(self, action: str, inputs: Dict[str, Any]) -> Any:
        payload = dict(inputs)
        payload["action"] = action
        return self.agent.run(self.ctx(action), payload)

    def test_an_inspect_reports_what_the_file_says(self):
        result = self.run_action("doc_inspect", {"source_path": "notes.md"})
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.output["summary"]["headings"], ["Title"])
        self.assertTrue(result.untrusted)
        self.assertEqual(len(result.output["sha256"]), 64)

    def test_a_binary_is_refused_rather_than_summarised(self):
        result = self.run_action("doc_inspect", {"source_path": "blob.bin"})
        self.assertEqual(result.status, "failed")

    def test_a_draft_fails_closed_on_an_unresolved_placeholder(self):
        ok = self.run_action("doc_draft", {"title": "T", "sections": [
            {"heading": "H", "body": "hello {{name}}"}], "values": {"name": "world"}})
        self.assertEqual(ok.status, "completed")
        self.assertIn("hello world", ok.output["text"])
        for body in ("hello {{name}}", "[TODO] write this"):
            result = self.run_action("doc_draft", {
                "title": "T", "sections": [{"heading": "H", "body": body}], "values": {}})
            self.assertEqual(result.status, "failed", body)

    def test_a_credential_key_in_template_values_is_refused(self):
        result = self.run_action("doc_draft", {"title": "T",
                                               "sections": [{"heading": "H", "body": "x"}],
                                               "values": {"api_key": "sk-live"}})
        self.assertEqual(result.status, "failed")
        self.assertIn("credential", result.error)

    def test_a_table_transform_is_deterministic_and_neutralises_formulas(self):
        (self.root / "formula.csv").write_text("name,note\na,=1+1\n", encoding="utf-8")
        result = self.run_action("table_transform", {"source_path": "formula.csv",
                                                     "output_path": "out.csv"})
        self.assertEqual(result.status, "completed")
        exported = (self.root / "out.csv").read_text(encoding="utf-8")
        self.assertIn("'=1+1", exported)
        sorted_rows = self.run_action("table_transform", {"source_path": "rows.csv",
                                                          "sort_by": "amount",
                                                          "reverse": True,
                                                          "select_columns": ["name"]})
        self.assertEqual([row["name"] for row in sorted_rows.output["rows"]], ["b", "a"])

    def test_an_explicit_zero_row_limit_returns_no_rows(self):
        result = self.run_action("table_transform", {"source_path": "rows.csv", "max_rows": 0})
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.output["rows"], [])

    def test_duplicate_headers_are_refused_before_they_collapse(self):
        (self.root / "dup.csv").write_text("name,amount,name\na,1,b\n", encoding="utf-8")
        result = self.agent.run(self.ctx("table_transform"),
                                {"action": "table_transform", "source_path": "dup.csv"})
        self.assertEqual(result.status, "failed")
        self.assertIn("duplicate headers", result.error)

    def test_a_header_only_table_keeps_its_columns(self):
        (self.root / "empty.csv").write_text("name,amount\n", encoding="utf-8")
        result = self.agent.run(self.ctx("table_transform"),
                                {"action": "table_transform", "source_path": "empty.csv"})
        self.assertEqual(result.status, "completed", result.error)
        self.assertEqual(result.output["headers"], ["name", "amount"])
        self.assertEqual(result.output["rows"], [])
        self.assertEqual(result.output["row_count"], 0)

    def test_the_cap_applies_after_the_filter_and_the_sort(self):
        (self.root / "wide.csv").write_text(
            "name,amount\na,9\nb,1\nc,7\nd,3\n", encoding="utf-8")
        result = self.agent.run(self.ctx("table_transform"),
                                {"action": "table_transform", "source_path": "wide.csv",
                                 "filter_eq": {"name": "c"}, "sort_by": "amount",
                                 "max_rows": 1})
        self.assertEqual(result.status, "completed", result.error)
        self.assertEqual([row["name"] for row in result.output["rows"]], ["c"])
        zero = self.agent.run(self.ctx("table_transform"),
                              {"action": "table_transform", "source_path": "wide.csv",
                               "max_rows": 0})
        self.assertEqual(zero.output["rows"], [])
        self.assertEqual(zero.output["headers"], ["name", "amount"])

    def test_a_row_with_more_fields_than_headers_is_refused(self):
        (self.root / "long.csv").write_text("name,amount\na,1,extra\n", encoding="utf-8")
        result = self.agent.run(self.ctx("table_transform"),
                                {"action": "table_transform", "source_path": "long.csv"})
        self.assertEqual(result.status, "failed")
        self.assertIn("no column name", result.error)

    def test_a_wave_2_artifact_is_checked_against_its_own_root(self):
        from core.agents.contract import AgentResult, ContractError, SubAgentManifest
        from core.agents.orchestrator import SubAgentBridge
        from core.agents.registry import SubAgentRegistry

        manifest = SubAgentManifest(
            name="fake_edu", team="education", version="1.0.0", description="a fake",
            capabilities=("study_plan",), allowed_tools=(), allowed_adapters=(),
            side_effects="read_only", requires_approval=False, timeout_s=10.0,
            max_output_bytes=4096,
            input_schema={"type": "object", "properties": {"action": {"type": "string"}}},
            output_schema={"type": "object", "properties": {"artifact": {"type": "object"}},
                           "required": ["artifact"], "additionalProperties": False})

        class Fake:
            def __init__(self, path: str) -> None:
                self.path = path

            @property
            def manifest(self) -> Any:
                return manifest

            def run(self, context: Any, inputs: Dict[str, Any]) -> Any:
                return AgentResult(ok=True, agent="fake_edu", team="education",
                                   status="completed",
                                   output={"artifact": {"path": self.path,
                                                        "sha256": "0" * 64,
                                                        "byte_size": 1}})

        # A symlink inside the root that points out of it: the path itself has no
        # ".." in it, so only a check against the root can refuse it.
        outside = Path(tempfile.mkdtemp(prefix="5b-outside-"))
        self.addCleanup(shutil.rmtree, str(outside), True)
        (outside / "secret.md").write_text("not yours", encoding="utf-8")
        (self.root / "escape.md").symlink_to(outside / "secret.md")
        for path, accepted in (("notes.md", True), ("escape.md", False)):
            registry = SubAgentRegistry()
            registry.register(Fake(path))
            bridge = SubAgentBridge(registry=registry, redactor=SecretRedactor({}))
            if accepted:
                result = bridge.run("study_plan", {"action": "study_plan"},
                                    extra_roots={"education": self.root})
                self.assertEqual(result.status, "completed", result.error)
            else:
                with self.assertRaises(ContractError):
                    bridge.run("study_plan", {"action": "study_plan"},
                               extra_roots={"education": self.root})

    def test_a_column_that_is_not_there_is_refused(self):
        result = self.run_action("table_transform", {"source_path": "rows.csv",
                                                     "sort_by": "nope"})
        self.assertEqual(result.status, "failed")

    def test_a_table_over_the_read_cap_is_refused(self):
        (self.root / "huge.csv").write_text("name,amount\n" + "a,1\n" * 50_005,
                                            encoding="utf-8")
        result = self.agent.run(self.ctx("table_transform"),
                                {"action": "table_transform", "source_path": "huge.csv"})
        self.assertEqual(result.status, "failed")
        self.assertIn("read cap", result.error)

    def test_a_conversion_is_unavailable_and_never_runs_a_binary(self):
        import unittest.mock as mock

        with mock.patch("shutil.which", return_value="/usr/bin/libreoffice") as which:
            with mock.patch("subprocess.run") as run:
                result = self.run_action("doc_convert", {"source_path": "notes.md",
                                                         "target_format": "pdf"})
        self.assertEqual(result.status, "unavailable")
        self.assertIn("libreoffice", result.error)
        self.assertTrue(which.called)
        self.assertFalse(run.called, "a conversion ran a subprocess")

    def test_the_plugin_refuses_a_dispatch_under_another_capability(self):
        result = self.agent.run(self.ctx("doc_convert"), {"action": "doc_inspect",
                                                          "source_path": "notes.md"})
        self.assertEqual(result.status, "failed")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
