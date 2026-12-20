"""Phase 6 item 3: tiered routing and a critic that can say no.

Two failures this file exists to catch: a tier that is really just a constant,
and a critic that always approves - which looks like review and is not.
"""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from config.settings import Settings
from core.critic import critique_answer
from core.memory_engine import MemoryEngine
from core.orchestrator import SovereignOrchestrator
from core.tiering import TIERS, estimate


class TestTiering(unittest.TestCase):
    def test_a_short_fact_is_the_light_tier(self):
        verdict = estimate("what time is it in Cairo?")
        self.assertEqual(verdict.tier.name, "light")
        self.assertTrue(verdict.reasons)

    def test_a_task_that_names_steps_and_asks_for_judgement_is_not_light(self):
        verdict = estimate(
            "review this refactor, explain why the tests fail, then propose a fix "
            "and compare the trade-offs of each option")
        self.assertIn(verdict.tier.name, ("standard", "deep"))
        self.assertGreater(verdict.score, 0.35)

    def test_every_signal_is_named_in_the_reasons(self):
        verdict = estimate("design a plan, then explain the trade-offs",
                           context="x" * 2000, history=[{}, {}, {}, {}, {}], tool_count=12)
        joined = " ".join(verdict.reasons)
        for word in ("steps", "judgement", "tools", "history"):
            self.assertIn(word, joined)

    def test_a_long_task_reaches_the_deep_tier(self):
        verdict = estimate(
            "design and review this, debug it, compare the trade-offs, prove the "
            "result step by step, and explain each choice " + "context " * 150,
            tool_count=12)
        self.assertEqual(verdict.tier.name, "deep")
        self.assertEqual(verdict.tier.max_output_tokens, TIERS["deep"].max_output_tokens)

    def test_the_same_task_always_gets_the_same_tier(self):
        prompt = "explain why this fails and then fix it"
        self.assertEqual(estimate(prompt).as_dict(), estimate(prompt).as_dict())


class TestTheCriticCanSayNo(unittest.TestCase):
    def test_an_empty_answer_fails(self):
        self.assertFalse(critique_answer("").ok)

    def test_a_placeholder_fails_and_is_named(self):
        verdict = critique_answer("TODO: write the report")
        self.assertFalse(verdict.ok)
        self.assertTrue(any("todo" in problem for problem in verdict.problems))

    def test_a_missing_piece_the_caller_asked_for_fails(self):
        verdict = critique_answer("here is a summary", required=["source", "date"])
        self.assertFalse(verdict.ok)
        self.assertIn("missing", " ".join(verdict.problems))

    def test_a_claim_with_no_source_fails_when_a_source_was_required(self):
        self.assertFalse(critique_answer("it costs 20 dollars", must_cite=True).ok)
        self.assertTrue(critique_answer("it costs 20 dollars https://example.com/x",
                                        must_cite=True).ok)

    def test_a_real_answer_passes(self):
        self.assertTrue(critique_answer("The suite is green: 1493 tests, no failures.").ok)


class _Router:
    """A planner that answers, and can be made to answer badly first."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = 0
        self.last_prompt = ""

    def require_provider(self):
        return None

    async def aplan_tool_call(self, *, goal, context, tools, observations, history=None,
                              mode=None, tier=None, max_output_tokens=None):
        self.calls += 1
        self.last_prompt = context
        answer = self.answers.pop(0) if self.answers else self.answers_last
        self.answers_last = answer
        return {"type": "final", "content": answer}


class TestTheLoopRevises(unittest.TestCase):
    def orchestrator(self, router):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        memory = MemoryEngine(Path(tmp.name) / "memory.db")
        self.addCleanup(memory.close)
        return SovereignOrchestrator(settings=Settings(), router=router, memory=memory,
                                     session_id="probe")

    def test_a_rejected_answer_is_revised_and_the_report_says_so(self):
        router = _Router(["TODO: write the answer", "The suite is green."])
        report = asyncio.run(self.orchestrator(router).run_goal("summarise the test run"))
        self.assertEqual(report["answer"], "The suite is green.")
        self.assertTrue(report["review"]["passed"])
        self.assertEqual(report["review"]["revisions"], 1)
        self.assertEqual(router.calls, 2, "the critic rejected and the loop asked again")
        self.assertIn("rejected", router.last_prompt, "the retry carried the problem")

    def test_the_loop_is_bounded_and_says_it_did_not_pass(self):
        router = _Router(["TODO: still not done"] * 5)
        report = asyncio.run(self.orchestrator(router).run_goal("summarise the test run"))
        self.assertFalse(report["review"]["passed"])
        self.assertEqual(report["review"]["revisions"], 1, "one revision, then stop")
        self.assertEqual(router.calls, 2)
        self.assertTrue(report["review"]["problems"])

    def test_an_answer_that_passes_is_not_asked_for_twice(self):
        router = _Router(["The suite is green."])
        report = asyncio.run(self.orchestrator(router).run_goal("summarise the test run"))
        self.assertEqual(report["review"]["revisions"], 0)
        self.assertEqual(router.calls, 1)

    def test_the_report_carries_the_tier_it_chose(self):
        router = _Router(["The suite is green."])
        report = asyncio.run(self.orchestrator(router).run_goal("what time is it?"))
        self.assertEqual(report["tier"]["tier"], "light")
        self.assertTrue(report["tier"]["reasons"])



class TestTheTierChoosesTheModel(unittest.TestCase):
    """A tier that does not change which model is asked is only a token budget."""

    def router(self, tier_models):
        from core.brain_router import BrainRouter, ProviderSpec

        specs = [ProviderSpec(name="gemini", kind="gemini", model="gemini-pro", api_key="k"),
                 ProviderSpec(name="gemini", kind="gemini", model="gemini-flash", api_key="k")]
        router = BrainRouter(Settings(), providers=specs, tier_models=tier_models)
        router.asked = []

        async def fake_post(spec, messages, temperature, max_output_tokens):
            router.asked.append(spec.model)
            if spec.model == "gemini-pro" and getattr(router, "pro_fails", False):
                raise RuntimeError("quota")
            return '{"type": "final", "content": "ok"}'

        router._post_async = fake_post
        return router

    def test_a_light_task_asks_the_light_model(self):
        router = self.router({"light": "gemini-flash", "deep": "gemini-pro"})
        asyncio.run(router.aplan_tool_call(goal="what time is it", tier="light"))
        self.assertEqual(router.asked, ["gemini-flash"])

    def test_a_deep_task_asks_the_deep_model(self):
        router = self.router({"light": "gemini-flash", "deep": "gemini-pro"})
        asyncio.run(router.aplan_tool_call(goal="review this design", tier="deep"))
        self.assertEqual(router.asked, ["gemini-pro"])

    def test_an_unconfigured_tier_falls_back_to_the_chain(self):
        # No tier models configured at all: the chain order, unchanged.
        router = self.router({})
        router.tier_models = {}
        asyncio.run(router.aplan_tool_call(goal="anything", tier="deep"))
        self.assertEqual(router.asked, ["gemini-pro"], "the chain order, unchanged")

    def test_a_tier_model_that_fails_falls_through_rather_than_failing(self):
        router = self.router({"light": "gemini-flash", "deep": "gemini-pro"})
        router.pro_fails = True
        answer = asyncio.run(router.aplan_tool_call(goal="review this", tier="deep"))
        self.assertEqual(router.asked, ["gemini-pro", "gemini-flash"])
        self.assertEqual(answer["content"], "ok")


class TestTheShippedRuntimeTiers(unittest.TestCase):
    """The reviewer's finding: on a real boot nothing configured the tiers."""

    def test_settings_alone_give_the_router_its_tiers(self):
        from core.brain_router import BrainRouter

        router = BrainRouter(Settings())
        self.assertEqual(router.tier_models["light"], Settings().gemini_light_model)
        self.assertEqual(router.tier_models["deep"], Settings().gemini_deep_model)

    def test_the_tier_budget_reaches_the_call(self):
        from core.brain_router import BrainRouter, ProviderSpec

        router = BrainRouter(Settings(),
                             providers=[ProviderSpec(name="g", kind="gemini",
                                                     model="m", api_key="k")])
        seen = {}

        async def fake_acomplete(prompt, **kwargs):
            seen.update(kwargs)
            return '{"type": "final", "content": "ok"}'

        router.acomplete = fake_acomplete
        asyncio.run(router.aplan_tool_call(goal="a deep design review", tier="deep",
                                           max_output_tokens=2048))
        self.assertEqual(seen["tier"], "deep")
        self.assertEqual(seen["max_output_tokens"], 2048)


class TestTheCriticReadsTheGoal(unittest.TestCase):
    """The reviewer's probe, kept as a test: a one-word answer to a design task."""

    def test_a_one_word_answer_to_a_design_task_is_rejected(self):
        verdict = critique_answer("Friday",
                                 goal="design, review and debug the whole payment pipeline")
        self.assertFalse(verdict.ok)
        self.assertTrue(any("characters" in problem for problem in verdict.problems))

    def test_the_same_answer_to_a_what_day_question_is_accepted(self):
        self.assertTrue(critique_answer("Friday", goal="what day is it?").ok)

    def test_a_goal_that_asks_for_evidence_requires_a_source(self):
        verdict = critique_answer("It costs about 20 dollars.",
                                  goal="find the price with a source")
        self.assertFalse(verdict.ok)
        self.assertTrue(any("source" in problem for problem in verdict.problems))

    def test_the_loop_revises_when_the_goal_makes_the_answer_too_thin(self):
        router = _Router(["Friday", "The payment pipeline needs three changes: ..."])
        orchestrator = TestTheLoopRevises.orchestrator(self, router)
        report = asyncio.run(orchestrator.run_goal(
            "design, review and debug the whole payment pipeline"))
        self.assertEqual(report["review"]["revisions"], 1)
        self.assertTrue(report["answer"].startswith("The payment pipeline"))

if __name__ == "__main__":  # pragma: no cover
    unittest.main()
