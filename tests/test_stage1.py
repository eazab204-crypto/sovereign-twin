"""Stage 1 unit tests. No API keys, no network, no external services.

Covered: Settings (folder creation), MemoryEngine (all three stores),
CodeSandboxTool (success, failure, artifacts, timeout), SkillEvolver
(validation, promotion, dynamic load, hot reload), the BrainRouter JSON
extractor, and the orchestrator's plan -> execute -> self-heal -> remember loop
driven by a fake router.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import Settings  # noqa: E402
from core.brain_router import (  # noqa: E402
    AllProvidersFailed,
    BrainError,
    BrainRouter,
    ModelNotFound,
    NoProviderConfigured,
    extract_json,
    strip_code_fences,
)
from core.memory_engine import MemoryEngine  # noqa: E402
from core.orchestrator import OrchestratorError, SovereignOrchestrator  # noqa: E402
from core.skill_evolver import SkillEvolver, SkillValidationError  # noqa: E402
from tools.base_tool import BaseTool, ToolError  # noqa: E402
from tools.code_sandbox import CodeSandboxTool  # noqa: E402


class TempSettingsMixin:
    """Point the whole system at a throw-away folder for one test."""

    def make_settings(self, **overrides):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        data = {
            "workspace_dir": root / "workspace",
            "data_dir": root / "data",
            "skills_dir": root / "skills",
            "gemini_api_key": "",
            "groq_api_key": "",
            "openrouter_api_key": "",
            "local_llm_url": "",
            "max_self_heal_retries": 2,
            "request_timeout": 5.0,
        }
        data.update(overrides)
        return Settings.load(env_file=root / "missing.env", overrides=data)


# ---------------------------------------------------------------------------
class TestSettings(TempSettingsMixin, unittest.TestCase):
    def test_creates_every_runtime_folder(self):
        settings = self.make_settings()
        for path in (
            settings.workspace_dir,
            settings.sandbox_dir,
            settings.outputs_dir,
            settings.skills_dir,
            settings.data_dir,
        ):
            self.assertTrue(Path(path).is_dir(), f"{path} was not created")
        self.assertEqual(Path(settings.memory_db_path).parent, Path(settings.data_dir))

    def test_derived_paths_follow_overridden_root(self):
        settings = self.make_settings()
        self.assertEqual(Path(settings.sandbox_dir), Path(settings.workspace_dir) / "sandbox")
        self.assertEqual(Path(settings.outputs_dir), Path(settings.workspace_dir) / "outputs")

    def test_provider_chain_is_empty_without_credentials(self):
        settings = self.make_settings()
        self.assertEqual(settings.provider_chain(), [])
        self.assertFalse(settings.is_provider_configured("gemini"))

    def test_provider_chain_puts_primary_first(self):
        settings = self.make_settings(
            primary_provider="groq",
            groq_api_key="g-key",
            gemini_api_key="gem-key",
        )
        self.assertEqual(settings.provider_chain(), ["groq", "gemini"])

    def test_unknown_primary_is_rejected(self):
        settings = self.make_settings(primary_provider="nope", gemini_api_key="k")
        with self.assertRaises(ValueError):
            settings.provider_chain()


# ---------------------------------------------------------------------------
class TestMemoryEngine(TempSettingsMixin, unittest.TestCase):
    def setUp(self):
        self.settings = self.make_settings()
        self.memory = MemoryEngine(self.settings.memory_db_path)
        self.addCleanup(self.memory.close)

    def test_set_and_get_fact_keeps_type(self):
        self.memory.set_fact("name", "Esmail")
        self.memory.set_fact("stack", {"language": "python", "version": "3.11"})
        self.memory.set_fact("retries", 3)
        self.assertEqual(self.memory.get_fact("name"), "Esmail")
        self.assertEqual(self.memory.get_fact("stack")["version"], "3.11")
        self.assertEqual(self.memory.get_fact("retries"), 3)
        self.assertIsNone(self.memory.get_fact("missing"))
        self.assertEqual(self.memory.get_fact("missing", "fallback"), "fallback")

    def test_set_fact_overwrites(self):
        self.memory.set_fact("mood", "tired")
        self.memory.set_fact("mood", "awake")
        self.assertEqual(self.memory.get_fact("mood"), "awake")
        self.assertEqual(self.memory.all_facts(), {"mood": "awake"})

    def test_profile_context_renders_every_fact(self):
        self.memory.set_fact("owner", "Esmail")
        self.memory.set_fact("project", {"repo": "sovereign-twin"})
        context = self.memory.get_all_profile_context()
        self.assertIn("owner: Esmail", context)
        self.assertIn("sovereign-twin", context)
        self.assertEqual(MemoryEngine(self.settings.data_dir / "empty.db").get_all_profile_context(), "")

    def test_episodic_errors_store_the_fix(self):
        error_id = self.memory.record_error(
            task="parse the csv report",
            code="import pandas as pd\npd.read_csv('missing.csv')",
            stderr="FileNotFoundError: missing.csv",
        )
        self.assertGreater(error_id, 0)
        self.assertTrue(
            self.memory.attach_fix(
                error_id, "import pandas as pd\npd.read_csv('report.csv')"
            )
        )
        fixes = self.memory.find_past_fixes("parse the csv report", limit=3)
        self.assertTrue(fixes)
        self.assertIn("report.csv", fixes[0]["fix"])
        self.assertGreater(fixes[0]["score"], 0)

    def test_find_past_fixes_is_relevance_ranked_and_limited(self):
        for index in range(4):
            error_id = self.memory.record_error(
                task=f"web scrape target {index}",
                code="print(1)",
                stderr="TimeoutError while scraping",
            )
            self.memory.attach_fix(error_id, f"fix number {index}")
        self.memory.record_error("totally different work", "print(2)", "unrelated")
        fixes = self.memory.find_past_fixes("scrape timed out", limit=2)
        self.assertEqual(len(fixes), 2)
        self.assertTrue(all("scrap" in item["task"] for item in fixes))

    def test_find_past_fixes_empty_for_unknown_query(self):
        self.assertEqual(self.memory.find_past_fixes(""), [])
        self.assertEqual(self.memory.find_past_fixes("zebra quantum banana"), [])

    def test_conversation_history_round_trip(self):
        for index in range(5):
            role = "user" if index % 2 == 0 else "assistant"
            self.memory.add_message("s1", role, f"turn {index}")
        self.memory.add_message("s2", "user", "other session")
        recent = self.memory.get_recent_messages("s1", limit=3)
        self.assertEqual([item["content"] for item in recent], ["turn 2", "turn 3", "turn 4"])
        self.assertEqual(len(self.memory.get_recent_messages("s2", limit=10)), 1)
        self.assertEqual(self.memory.clear_session("s1"), 5)
        self.assertEqual(self.memory.get_recent_messages("s1", limit=10), [])

    def test_stats_counts(self):
        self.memory.set_fact("a", 1)
        error_id = self.memory.record_error("t", "c", "e")
        self.memory.attach_fix(error_id, "fixed")
        self.memory.add_message("s", "user", "hi")
        stats = self.memory.stats()
        self.assertEqual(stats["profile_facts"], 1)
        self.assertEqual(stats["episodic_errors"], 1)
        self.assertEqual(stats["recorded_fixes"], 1)
        self.assertEqual(stats["conversation_turns"], 1)


# ---------------------------------------------------------------------------
class TestCodeSandbox(TempSettingsMixin, unittest.TestCase):
    def setUp(self):
        self.settings = self.make_settings()
        self.sandbox = CodeSandboxTool(self.settings.sandbox_dir, default_timeout=10)

    def test_successful_script_returns_stdout(self):
        result = self.sandbox.execute_sync(code="print('sum:', 2 + 2)")
        self.assertTrue(result["ok"])
        self.assertEqual(result["exit_code"], 0)
        self.assertIn("sum: 4", result["stdout"])
        self.assertFalse(result["timed_out"])

    def test_failure_captures_stderr_and_exit_code(self):
        result = self.sandbox.execute_sync(code="raise ValueError('boom')")
        self.assertFalse(result["ok"])
        self.assertNotEqual(result["exit_code"], 0)
        self.assertIn("ValueError: boom", result["stderr"])

    def test_created_files_are_reported(self):
        code = (
            "from pathlib import Path\n"
            "Path('made.txt').write_text('hello')\n"
            "Path('nested').mkdir(exist_ok=True)\n"
            "Path('nested/deep.txt').write_text('deep')\n"
            "print('done')\n"
        )
        result = self.sandbox.execute_sync(code=code)
        self.assertTrue(result["ok"])
        self.assertIn("made.txt", result["files_created"])
        self.assertIn("nested/deep.txt", result["files_created"])

    def test_timeout_kills_the_run(self):
        result = self.sandbox.execute_sync(code="import time\ntime.sleep(30)", timeout=1)
        self.assertFalse(result["ok"])
        self.assertTrue(result["timed_out"])
        self.assertLess(result["duration_seconds"], 15)

    def test_each_run_is_isolated(self):
        first = self.sandbox.execute_sync(code="print('first')")
        second = self.sandbox.execute_sync(code="print('second')")
        self.assertNotEqual(first["workdir"], second["workdir"])
        self.assertEqual(second["files_created"], [])

    def test_secrets_are_not_inherited(self):
        import os

        os.environ["GEMINI_API_KEY"] = "should-not-leak"
        os.environ["MY_SECRET_TOKEN"] = "should-not-leak"
        self.addCleanup(os.environ.pop, "GEMINI_API_KEY", None)
        self.addCleanup(os.environ.pop, "MY_SECRET_TOKEN", None)
        result = self.sandbox.execute_sync(
            code=(
                "import os\n"
                "print('GEMINI_API_KEY' in os.environ, "
                "'MY_SECRET_TOKEN' in os.environ, 'PATH' in os.environ)\n"
            )
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["stdout"].strip(), "False False True")

    def test_bad_arguments_are_refused(self):
        import asyncio

        with self.assertRaises(ToolError):
            asyncio.run(self.sandbox.execute(code=""))
        with self.assertRaises(ToolError):
            asyncio.run(self.sandbox.execute(code="print(1)", timeout=0))
        with self.assertRaises(ToolError):
            asyncio.run(self.sandbox.execute(code="print(1)", filename="../escape.py"))

    def test_safe_execute_never_raises(self):
        result = self.sandbox.execute_sync(code="")
        self.assertFalse(result["ok"])
        self.assertIn("non-empty", result["error"])

    def test_clean_removes_run_folders(self):
        self.sandbox.execute_sync(code="print('x')")
        removed = self.sandbox.clean()
        self.assertTrue(removed)
        self.assertEqual(list(Path(self.settings.sandbox_dir).glob("run-*")), [])


# ---------------------------------------------------------------------------
class TestSkillEvolver(TempSettingsMixin, unittest.TestCase):
    GOOD_SKILL = (
        "def run(text=''):\n"
        "    words = text.split()\n"
        "    return {'ok': True, 'words': len(words), 'chars': len(text)}\n"
    )

    def setUp(self):
        self.settings = self.make_settings()
        self.memory = MemoryEngine(self.settings.memory_db_path)
        self.addCleanup(self.memory.close)
        self.evolver = SkillEvolver(self.settings.skills_dir, memory=self.memory)

    def test_promote_writes_a_documented_module(self):
        result = self.evolver.promote_to_skill(
            skill_name="word_counter",
            description="Count words in a string",
            parameters_schema={
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
            python_code=self.GOOD_SKILL,
        )
        self.assertTrue(result["ok"])
        path = Path(result["path"])
        self.assertTrue(path.is_file())
        source = path.read_text(encoding="utf-8")
        self.assertIn("SKILL_META", source)
        self.assertIn("word_counter", source)
        self.assertIn("def run(", source)
        self.assertTrue(source.startswith('"""'))

    def test_promoted_skill_is_immediately_callable(self):
        self.evolver.promote_to_skill(
            "word_counter", "Count words", {"type": "object", "properties": {}}, self.GOOD_SKILL
        )
        tool = self.evolver.get_tool("word_counter")
        self.assertIsNotNone(tool)
        self.assertIsInstance(tool, BaseTool)
        result = tool.execute_sync(text="one two three")
        self.assertEqual(result["words"], 3)
        self.assertEqual(result["chars"], 13)

    def test_promotion_is_hot_reload(self):
        self.assertEqual(self.evolver.tool_schemas(), [])
        self.evolver.promote_to_skill(
            "word_counter", "Count words", {"type": "object", "properties": {}}, self.GOOD_SKILL
        )
        names = [schema["name"] for schema in self.evolver.tool_schemas()]
        self.assertEqual(names, ["word_counter"])

    def test_syntax_error_is_rejected_and_nothing_is_written(self):
        with self.assertRaises(SkillValidationError):
            self.evolver.promote_to_skill(
                "broken", "bad code", {}, "def run(:\n    return 1"
            )
        self.assertEqual(list(Path(self.settings.skills_dir).glob("*.py")), [])
        self.assertIsNone(self.evolver.get_tool("broken"))

    def test_missing_run_is_rejected(self):
        with self.assertRaises(SkillValidationError):
            self.evolver.promote_to_skill("no_run", "no entry point", {}, "x = 1\n")

    def test_bad_skill_name_is_rejected(self):
        for name in ("", "has space", "1leading", "a"):
            with self.assertRaises(SkillValidationError):
                self.evolver.promote_to_skill(name, "d", {}, self.GOOD_SKILL)

    def test_load_skills_picks_up_hand_written_files(self):
        hand_written = (
            "SKILL_META = {'name': 'hand_made', 'description': 'written by a human',"
            " 'parameters_schema': {'type': 'object', 'properties': {}}}\n"
            "def run(**kwargs):\n"
            "    return {'ok': True, 'echo': kwargs.get('x')}\n"
        )
        (Path(self.settings.skills_dir) / "hand_made.py").write_text(hand_written, encoding="utf-8")
        loaded = self.evolver.load_skills()
        self.assertIn("hand_made", loaded)
        self.assertEqual(self.evolver.get_tool("hand_made").execute_sync(x=7)["echo"], 7)

    def test_one_broken_skill_does_not_stop_boot(self):
        (Path(self.settings.skills_dir) / "broken.py").write_text("SKILL_META = {\n", encoding="utf-8")
        (Path(self.settings.skills_dir) / "fine.py").write_text(
            "SKILL_META = {'name': 'fine', 'description': 'ok',"
            " 'parameters_schema': {'type': 'object', 'properties': {}}}\n"
            "def run(**kwargs):\n"
            "    return {'ok': True}\n",
            encoding="utf-8",
        )
        loaded = self.evolver.load_skills()
        self.assertIn("fine", loaded)
        self.assertTrue(self.evolver.load_errors)
        self.assertEqual(self.evolver.load_errors[0]["file"], "broken.py")

    def test_remove_skill_deletes_file_and_registry_entry(self):
        self.evolver.promote_to_skill(
            "word_counter", "Count words", {"type": "object", "properties": {}}, self.GOOD_SKILL
        )
        self.assertTrue(self.evolver.remove_skill("word_counter"))
        self.assertIsNone(self.evolver.get_tool("word_counter"))
        self.assertFalse((Path(self.settings.skills_dir) / "word_counter.py").exists())

    def test_promotion_is_recorded_in_memory(self):
        self.evolver.promote_to_skill(
            "word_counter", "Count words", {"type": "object", "properties": {}}, self.GOOD_SKILL
        )
        stored = self.memory.get_fact("skill:word_counter")
        self.assertIsNotNone(stored)
        self.assertEqual(stored["description"], "Count words")

    def test_skill_can_be_async(self):
        code = "async def run(**kwargs):\n    return {'ok': True, 'async': True}\n"
        self.evolver.promote_to_skill("async_skill", "async one", {}, code)
        self.assertTrue(self.evolver.get_tool("async_skill").execute_sync()["async"])


# ---------------------------------------------------------------------------
class TestBrainRouterParsing(unittest.TestCase):
    def test_plain_json(self):
        self.assertEqual(extract_json('{"a": 1}'), {"a": 1})

    def test_fenced_json(self):
        raw = 'here you go\n```json\n{"tool": "code_sandbox", "arguments": {"code": "print(1)"}}\n```\ndone'
        parsed = extract_json(raw)
        self.assertEqual(parsed["tool"], "code_sandbox")

    def test_json_buried_in_prose(self):
        raw = 'I will call it now: {"type": "final", "content": "42"} -- that is all.'
        self.assertEqual(extract_json(raw)["content"], "42")

    def test_json_with_nested_braces_and_strings(self):
        raw = 'prefix {"code": "print({\\"a\\": 1})", "n": {"deep": [1, 2]}} suffix'
        parsed = extract_json(raw)
        self.assertEqual(parsed["n"]["deep"], [1, 2])

    def test_top_level_array(self):
        self.assertEqual(extract_json("```\n[1, 2, 3]\n```"), [1, 2, 3])

    def test_unparseable_text_raises(self):
        with self.assertRaises(ValueError):
            extract_json("there is no json here at all")

    def test_strip_code_fences(self):
        self.assertEqual(strip_code_fences("```python\nprint(1)\n```"), "print(1)")
        self.assertEqual(strip_code_fences("print(1)"), "print(1)")

    def test_decision_normalisation(self):
        router = BrainRouter.__new__(BrainRouter)  # no provider needed for this
        call = router._normalise_decision(
            {"type": "tool_call", "tool": "code_sandbox", "arguments": {"code": "print(1)"}}
        )
        self.assertEqual(call["type"], "tool_call")
        self.assertEqual(call["arguments"]["code"], "print(1)")
        final = router._normalise_decision({"content": "done"})
        self.assertEqual(final, {"type": "final", "content": "done", "thought": ""})
        guessed = router._normalise_decision({"tool": "code_sandbox", "arguments": {}})
        self.assertEqual(guessed["type"], "tool_call")

    def test_no_provider_configured_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings.load(
                env_file=Path(tmp) / "none.env",
                overrides={
                    "workspace_dir": Path(tmp) / "w",
                    "data_dir": Path(tmp) / "d",
                    "skills_dir": Path(tmp) / "s",
                    "gemini_api_key": "",
                    "groq_api_key": "",
                    "openrouter_api_key": "",
                    "local_llm_url": "",
                },
            )
            router = BrainRouter(settings)
            self.assertEqual(router.providers, [])
            with self.assertRaises(NoProviderConfigured):
                router.complete("hi")

    def test_provider_order_and_payload_shapes(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings.load(
                env_file=Path(tmp) / "none.env",
                overrides={
                    "workspace_dir": Path(tmp) / "w",
                    "data_dir": Path(tmp) / "d",
                    "skills_dir": Path(tmp) / "s",
                    "primary_provider": "gemini",
                    "gemini_api_key": "g",
                    "groq_api_key": "q",
                    "openrouter_api_key": "r",
                    "local_llm_url": "http://127.0.0.1:11434",
                },
            )
            router = BrainRouter(settings)
            self.assertEqual(
                [spec.name for spec in router.providers],
                ["gemini", "groq", "openrouter", "local"],
            )
            gemini = router.providers[0]
            payload = router._gemini_payload(
                gemini,
                router._build_messages("hi", system="be brief"),
                0.2,
                128,
            )
            self.assertEqual(payload["contents"][0]["parts"][0]["text"], "hi")
            self.assertEqual(payload["systemInstruction"]["parts"][0]["text"], "be brief")
            self.assertIn(":generateContent", router._gemini_url(gemini))
            local = router.providers[3]
            self.assertEqual(local.base_url, "http://127.0.0.1:11434/v1/chat/completions")
            self.assertIn("Authorization", router._headers(router.providers[1]))

    def test_fallback_chain_moves_past_a_failing_provider(self):
        """A 429 on the primary must not stop the task."""
        import httpx

        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings.load(
                env_file=Path(tmp) / "none.env",
                overrides={
                    "workspace_dir": Path(tmp) / "w",
                    "data_dir": Path(tmp) / "d",
                    "skills_dir": Path(tmp) / "s",
                    "primary_provider": "gemini",
                    "gemini_api_key": "g",
                    "groq_api_key": "q",
                    "local_llm_url": "",
                },
            )
            router = BrainRouter(settings)
            calls = []

            def fake_post_sync(self, spec, messages, temperature, max_output_tokens):
                calls.append(spec.name)
                if spec.name == "gemini":
                    raise httpx.HTTPStatusError(
                        "429 Too Many Requests",
                        request=httpx.Request("POST", "https://example.invalid"),
                        response=httpx.Response(429),
                    )
                return "from the fallback"

            original = BrainRouter._post_sync
            BrainRouter._post_sync = fake_post_sync
            try:
                text = router.complete("hello")
            finally:
                BrainRouter._post_sync = original

            self.assertEqual(text, "from the fallback")
            self.assertEqual(calls, ["gemini", "groq"])
            self.assertEqual(router.last_provider, "groq:openai/gpt-oss-120b")
            self.assertTrue(router.last_errors)

    def test_all_providers_failing_raises_with_details(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings.load(
                env_file=Path(tmp) / "none.env",
                overrides={
                    "workspace_dir": Path(tmp) / "w",
                    "data_dir": Path(tmp) / "d",
                    "skills_dir": Path(tmp) / "s",
                    "gemini_api_key": "g",
                    "local_llm_url": "",
                },
            )
            router = BrainRouter(settings)

            def always_fail(self, spec, messages, temperature, max_output_tokens):
                raise RuntimeError("provider down")

            original = BrainRouter._post_sync
            BrainRouter._post_sync = always_fail
            try:
                with self.assertRaises(AllProvidersFailed) as caught:
                    router.complete("hello")
            finally:
                BrainRouter._post_sync = original
            self.assertIn("gemini", str(caught.exception))

    # --- a model's own bad output is asked again, not treated as a dead provider
    @staticmethod
    def _groq_misfire() -> "BrainError":
        """The exact 400 Groq returned to a live gpt-oss run on 2026-12-21."""
        return BrainError(
            'HTTP 400: {"error":{"message":"Tool choice is none, but model called a '
            'tool","type":"invalid_request_error","code":"tool_use_failed",'
            '"failed_generation":"{\\"name\\": \\"browser\\"}"}}'
        )

    def _router_on_groq_only(self, tmp: str) -> "BrainRouter":
        settings = Settings.load(
            env_file=Path(tmp) / "none.env",
            overrides={
                "workspace_dir": Path(tmp) / "w",
                "data_dir": Path(tmp) / "d",
                "skills_dir": Path(tmp) / "s",
                "primary_provider": "groq",
                "gemini_api_key": "",
                "groq_api_key": "q",
                "local_llm_url": "",
            },
        )
        return BrainRouter(settings)

    def test_a_model_that_misfires_is_asked_again_on_the_same_provider(self):
        """The request was fine; the model's output was not. Ask it again."""
        with tempfile.TemporaryDirectory() as tmp:
            router = self._router_on_groq_only(tmp)
            calls = []
            misfire = self._groq_misfire()

            def misfire_then_answer(self, spec, messages, temperature, max_output_tokens):
                calls.append(spec.name)
                if len(calls) == 1:
                    raise misfire
                return "the answer"

            original = BrainRouter._post_sync
            BrainRouter._post_sync = misfire_then_answer
            try:
                text = router.complete("hello")
            finally:
                BrainRouter._post_sync = original

            self.assertEqual(text, "the answer")
            self.assertEqual(calls, ["groq", "groq"])
            self.assertEqual(router.last_provider, "groq:openai/gpt-oss-120b")

    def test_a_misfire_that_never_clears_moves_on_and_says_so(self):
        """Three asks, then the chain moves on rather than dying on the spot."""
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings.load(
                env_file=Path(tmp) / "none.env",
                overrides={
                    "workspace_dir": Path(tmp) / "w",
                    "data_dir": Path(tmp) / "d",
                    "skills_dir": Path(tmp) / "s",
                    "primary_provider": "gemini",
                    "gemini_api_key": "g",
                    "groq_api_key": "q",
                    "local_llm_url": "",
                },
            )
            router = BrainRouter(settings)
            calls = []
            misfire = self._groq_misfire()

            def gemini_misfires(self, spec, messages, temperature, max_output_tokens):
                calls.append(spec.name)
                if spec.name == "gemini":
                    raise misfire
                return "from the fallback"

            original = BrainRouter._post_sync
            BrainRouter._post_sync = gemini_misfires
            try:
                text = router.complete("hello")
            finally:
                BrainRouter._post_sync = original

            self.assertEqual(text, "from the fallback")
            self.assertEqual(calls, ["gemini", "gemini", "gemini", "groq"])
            self.assertIn("tool_use_failed", " ".join(router.last_errors))

    def test_an_ordinary_provider_error_is_not_asked_again(self):
        """A 429 is the provider being busy, not the model misfiring."""
        with tempfile.TemporaryDirectory() as tmp:
            router = self._router_on_groq_only(tmp)
            calls = []

            def rate_limited(self, spec, messages, temperature, max_output_tokens):
                calls.append(spec.name)
                raise BrainError("HTTP 429: rate limit reached")

            original = BrainRouter._post_sync
            BrainRouter._post_sync = rate_limited
            try:
                with self.assertRaises(AllProvidersFailed):
                    router.complete("hello")
            finally:
                BrainRouter._post_sync = original

            self.assertEqual(calls, ["groq"])

    def test_the_default_model_names_are_ones_that_answer_today(self):
        """llama-3.3-70b-versatile and gemini-2.0-flash both answered 404 on a live key."""
        with tempfile.TemporaryDirectory() as tmp:
            loaded = Settings.load(
                env_file=Path(tmp) / "none.env",
                overrides={
                    "workspace_dir": Path(tmp) / "w",
                    "data_dir": Path(tmp) / "d",
                    "skills_dir": Path(tmp) / "s",
                },
            )
        self.assertEqual(Settings().groq_model, "openai/gpt-oss-120b")
        self.assertEqual(loaded.groq_model, "openai/gpt-oss-120b")
        # The env defaults and the dataclass defaults have drifted apart before:
        # a fresh clone took the env one and got the dead name.
        self.assertEqual(loaded.gemini_model, Settings().gemini_model)
        self.assertEqual(Settings().primary_provider, "groq", "Groq answered; it goes first")
        # The third provider's default has to answer too: the :free variants of
        # llama-3.3 and deepseek 404'd on a live key, and the paid llama-3.3 bills.
        self.assertEqual(Settings().openrouter_model, "nvidia/nemotron-3.5-super-vl:free")
        self.assertEqual(loaded.openrouter_model, Settings().openrouter_model)
        self.assertEqual(loaded.primary_provider, "groq")

    def test_a_dead_model_name_is_named_rather_than_swallowed(self):
        """A fresh clone with a dead name must say which name, not look like an outage."""
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings.load(
                env_file=Path(tmp) / "none.env",
                overrides={
                    "workspace_dir": Path(tmp) / "w",
                    "data_dir": Path(tmp) / "d",
                    "skills_dir": Path(tmp) / "s",
                    "primary_provider": "groq",
                    "gemini_api_key": "",
                    "groq_api_key": "q",
                    "local_llm_url": "",
                },
            )
            router = BrainRouter(settings)

            def dead_name(self, spec, messages, temperature, max_output_tokens):
                raise ModelNotFound(
                    f"{spec.name} has no model {spec.model!r} (HTTP 404): does not exist"
                )

            original = BrainRouter._post_sync
            BrainRouter._post_sync = dead_name
            try:
                with self.assertRaises(ModelNotFound) as caught:
                    router.complete("hello")
            finally:
                BrainRouter._post_sync = original

            message = str(caught.exception)
            self.assertIn("openai/gpt-oss-120b", message)
            self.assertIn("GROQ_MODEL", message)

    def test_a_dead_model_falls_through_to_one_that_answers(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings.load(
                env_file=Path(tmp) / "none.env",
                overrides={
                    "workspace_dir": Path(tmp) / "w",
                    "data_dir": Path(tmp) / "d",
                    "skills_dir": Path(tmp) / "s",
                    "primary_provider": "groq",
                    "gemini_api_key": "g",
                    "groq_api_key": "q",
                    "local_llm_url": "",
                },
            )
            router = BrainRouter(settings)
            calls = []

            def dead_groq(self, spec, messages, temperature, max_output_tokens):
                calls.append(spec.name)
                if spec.name == "groq":
                    raise ModelNotFound("groq has no model 'x' (HTTP 404): does not exist")
                return "from the fallback"

            original = BrainRouter._post_sync
            BrainRouter._post_sync = dead_groq
            try:
                text = router.complete("hello")
            finally:
                BrainRouter._post_sync = original

            self.assertEqual(text, "from the fallback")
            self.assertEqual(calls, ["groq", "gemini"])

    def test_a_model_that_reasoned_its_budget_away_is_asked_with_more_room(self):
        """gpt-oss on Groq thinks out of the same budget: an empty answer is not a dead provider."""
        with tempfile.TemporaryDirectory() as tmp:
            router = self._router_on_groq_only(tmp)
            budgets = []

            def thinking_then_answer(self, spec, messages, temperature, max_output_tokens):
                budgets.append(max_output_tokens)
                if len(budgets) == 1:
                    raise BrainError(
                        "provider returned empty content: the model spent its budget "
                        "reasoning (finish_reason=length)"
                    )
                return "the answer"

            original = BrainRouter._post_sync
            BrainRouter._post_sync = thinking_then_answer
            try:
                text = router.complete("hello", max_output_tokens=600)
            finally:
                BrainRouter._post_sync = original

            self.assertEqual(text, "the answer")
            self.assertEqual(budgets, [600, 1200])


# ---------------------------------------------------------------------------
class FakeRouter:
    """Duck-typed stand-in for BrainRouter: scripted decisions, no network."""

    def __init__(self, decisions, repairs=None, promotion=None):
        self.decisions = list(decisions)
        self.repairs = list(repairs or [])
        self.promotion = promotion or {"promote": False, "reason": "test"}
        self.repair_calls = []

    def require_provider(self):
        return None

    async def aplan_tool_call(self, **kwargs):
        if not self.decisions:
            return {"type": "final", "content": "no more decisions"}
        return self.decisions.pop(0)

    async def arepair_code(self, task, code, stderr, past_fixes=None):
        self.repair_calls.append({"task": task, "stderr": stderr, "past_fixes": past_fixes})
        if not self.repairs:
            return code
        return self.repairs.pop(0)

    def decide_skill_promotion(self, task, code, stdout=""):
        return self.promotion

    def health(self):
        return {"providers": ["fake"]}


class TestOrchestrator(TempSettingsMixin, unittest.TestCase):
    def setUp(self):
        self.settings = self.make_settings(max_self_heal_retries=2)

    def build(self, router):
        return SovereignOrchestrator(settings=self.settings, router=router, session_id="t")

    def test_plain_answer_round_trip(self):
        router = FakeRouter([{"type": "final", "content": "the answer is 4", "thought": "easy"}])
        orchestrator = self.build(router)
        report = orchestrator.run_goal_sync("what is 2+2?")
        self.assertTrue(report["ok"])
        self.assertEqual(report["answer"], "the answer is 4")
        self.assertEqual(report["steps"], [])
        turns = orchestrator.memory.get_recent_messages("t", limit=5)
        self.assertEqual([turn["role"] for turn in turns], ["user", "assistant"])

    def test_tool_call_then_answer(self):
        code = "print('hello from the sandbox')"
        router = FakeRouter(
            [
                {"type": "tool_call", "tool": "code_sandbox", "arguments": {"code": code}},
                {"type": "final", "content": "it printed hello"},
            ]
        )
        report = self.build(router).run_goal_sync("print hello")
        self.assertTrue(report["ok"])
        self.assertEqual(len(report["steps"]), 1)
        self.assertTrue(report["steps"][0]["ok"])
        self.assertIn("hello from the sandbox", report["steps"][0]["observation"])

    def test_self_heal_repairs_and_remembers_the_fix(self):
        broken = "print(undefined_name)"
        fixed = "print('recovered')"
        router = FakeRouter(
            [
                {"type": "tool_call", "tool": "code_sandbox", "arguments": {"code": broken}},
                {"type": "final", "content": "done"},
            ],
            repairs=[fixed],
        )
        orchestrator = self.build(router)
        report = orchestrator.run_goal_sync("run the recovery script")

        self.assertTrue(report["ok"])
        step = report["steps"][0]
        self.assertTrue(step["ok"])
        self.assertTrue(step["healed"])
        self.assertEqual(len(step["self_heal"]), 1)
        self.assertTrue(step["self_heal"][0]["ok"])
        self.assertTrue(router.repair_calls)

        stats = orchestrator.memory.stats()
        self.assertEqual(stats["episodic_errors"], 1)
        self.assertEqual(stats["recorded_fixes"], 1)
        fixes = orchestrator.memory.find_past_fixes("run the recovery script")
        self.assertEqual(fixes[0]["fix"], fixed)

    def test_self_heal_gives_up_after_the_retry_budget(self):
        broken = "print(undefined_name)"
        router = FakeRouter(
            [
                {"type": "tool_call", "tool": "code_sandbox", "arguments": {"code": broken}},
                {"type": "final", "content": "could not fix it"},
            ],
            repairs=[broken, broken],
        )
        report = self.build(router).run_goal_sync("run a hopeless script")
        self.assertTrue(report["ok"])  # the loop still answers
        step = report["steps"][0]
        self.assertFalse(step["ok"])
        self.assertTrue(step.get("heal_failed"))
        self.assertEqual(len(step["self_heal"]), 2)  # max_self_heal_retries

    def test_working_script_can_be_promoted_to_a_skill(self):
        code = (
            "def run(text=''):\n"
            "    return {'ok': True, 'upper': text.upper()}\n"
        )
        router = FakeRouter(
            [
                {"type": "tool_call", "tool": "code_sandbox", "arguments": {"code": code}},
                {"type": "final", "content": "saved as a skill"},
            ],
            promotion={
                "promote": True,
                "skill_name": "shouter",
                "description": "Upper-case any text",
                "parameters_schema": {
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": [],
                },
            },
        )
        orchestrator = self.build(router)
        report = orchestrator.run_goal_sync("make a shouter skill")
        self.assertTrue(report["skills_promoted"][0]["promoted"])
        tool = orchestrator.skills.get_tool("shouter")
        self.assertIsNotNone(tool)
        self.assertEqual(tool.execute_sync(text="hi")["upper"], "HI")

    def test_unknown_tool_is_reported_not_crashed(self):
        router = FakeRouter(
            [
                {"type": "tool_call", "tool": "does_not_exist", "arguments": {}},
                {"type": "final", "content": "gave up on that tool"},
            ]
        )
        report = self.build(router).run_goal_sync("call a ghost tool")
        self.assertTrue(report["ok"])
        self.assertFalse(report["steps"][0]["ok"])
        self.assertIn("unknown tool", report["steps"][0]["error"])

    def test_available_tools_includes_sandbox_and_skills(self):
        orchestrator = self.build(FakeRouter([]))
        names = [schema["name"] for schema in orchestrator.available_tools()]
        self.assertIn("code_sandbox", names)
        orchestrator.skills.promote_to_skill(
            "word_counter",
            "Count words",
            {"type": "object", "properties": {}},
            "def run(text=''):\n    return {'ok': True, 'n': len(text.split())}\n",
        )
        names = [schema["name"] for schema in orchestrator.available_tools()]
        self.assertIn("word_counter", names)

    def test_empty_goal_is_refused(self):
        with self.assertRaises(OrchestratorError):
            self.build(FakeRouter([])).run_goal_sync("   ")

    def test_step_budget_stops_a_looping_agent(self):
        loop = [
            {"type": "tool_call", "tool": "code_sandbox", "arguments": {"code": "print(1)"}}
            for _ in range(10)
        ]
        report = self.build(FakeRouter(loop)).run_goal_sync("never finish", max_steps=3)
        self.assertFalse(report["ok"])
        self.assertIn("3 steps", report["error"])
        self.assertEqual(len(report["steps"]), 3)

    def test_memory_context_reaches_the_planner(self):
        seen = {}

        class CapturingRouter(FakeRouter):
            async def aplan_tool_call(self, **kwargs):
                seen.update(kwargs)
                return {"type": "final", "content": "ok"}

        orchestrator = self.build(CapturingRouter([]))
        orchestrator.memory.set_fact("owner_name", "Esmail")
        orchestrator.run_goal_sync("say hi")
        self.assertIn("Esmail", seen["context"])
        self.assertIn("code_sandbox", [tool["name"] for tool in seen["tools"]])

    def test_stats_exposes_the_whole_system(self):
        stats = self.build(FakeRouter([])).stats()
        self.assertEqual(stats["session_id"], "t")
        self.assertEqual(stats["brain"], {"providers": ["fake"]})
        self.assertIn("profile_facts", stats["memory"])


# ---------------------------------------------------------------------------
class TestBaseToolContract(unittest.TestCase):
    def test_schema_shape(self):
        sandbox = CodeSandboxTool(Path(tempfile.mkdtemp()))
        schema = sandbox.schema()
        self.assertEqual(set(schema), {"name", "description", "parameters"})
        self.assertEqual(schema["parameters"]["required"], ["code"])

    def test_validate_arguments_reports_missing_keys(self):
        sandbox = CodeSandboxTool(Path(tempfile.mkdtemp()))
        with self.assertRaises(ToolError):
            sandbox.validate_arguments({})

    def test_unnamed_tool_is_rejected(self):
        class Nameless(BaseTool):
            async def execute(self, **kwargs):
                return {"ok": True}

        with self.assertRaises(ValueError):
            Nameless()


if __name__ == "__main__":
    unittest.main(verbosity=2)
