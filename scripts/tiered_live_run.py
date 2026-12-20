"""Two real tasks through the loop, and which model each one landed on.

    python3 scripts/tiered_live_run.py --key-file /path/to/key

The key is read from a file and never printed. Nothing here creates a billing
account, claims a credit or enables a paid tier: it calls the free key as it is,
and if the key is out of quota the API's own rejection is what you will see.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.settings import Settings  # noqa: E402
from core.brain_router import BrainRouter  # noqa: E402
from core.memory_engine import MemoryEngine  # noqa: E402
from core.orchestrator import SovereignOrchestrator  # noqa: E402
from core.tiering import estimate  # noqa: E402

LIGHT = "What day of the week is 2026-12-25? Answer in one short line."
DEEP = ("Design and review an approach to making a research report trustworthy, and "
        "compare it step by step with the naive alternative of asking the model to check "
        "itself: debug the failure modes of each, explain why a critic that always approves "
        "is worse than no critic at all, prove which of the two fails more quietly, and "
        "compare the trade-offs of the two designs in terms of what an owner can verify. "
        "Consider the case where two sources disagree about the same number, the case where "
        "only one source mentions it at all, and the case where the prose is fluent but "
        "unsupported, and explain for each what the reader would wrongly conclude.")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--key-file", required=True)
    parser.add_argument("--state-dir", default="/tmp/sovereign-tiered-live")
    parser.add_argument("--light-model", default="gemini-3.5-flash-lite")
    parser.add_argument("--standard-model", default="gemini-3.5-flash-lite")
    parser.add_argument("--deep-model", default="gemini-3.5-flash")
    args = parser.parse_args()
    key = Path(args.key_file).read_text(encoding="utf-8").strip()
    if not key:
        print("the key file is empty")
        return 2
    state = Path(args.state_dir)
    state.mkdir(parents=True, exist_ok=True)

    settings = Settings(gemini_api_key=key, gemini_model=args.light_model)
    router = BrainRouter(settings=settings,
                         tier_models={"light": args.light_model,
                                      "standard": args.standard_model,
                                      "deep": args.deep_model})
    memory = MemoryEngine(state / "memory.db")
    orchestrator = SovereignOrchestrator(settings=settings, router=router, memory=memory,
                                         session_id="tiered-live")
    orchestrator.critic_rounds = 1
    print("configured providers:", router.available_providers)
    print("tier models:", router.tier_models)

    for label, goal in (("light", LIGHT), ("deep", DEEP)):
        verdict = estimate(goal)
        report = asyncio.run(orchestrator.run_goal(goal))
        print(f"\n--- {label} task ---")
        print(f"tier: {report.get('tier', {}).get('tier')} (score "
              f"{report.get('tier', {}).get('score')})")
        print(f"model that answered: {router.last_provider}")
        print(f"ok: {report.get('ok')}  review: {report.get('review')}")
        print(f"answer: {str(report.get('answer'))[:400]}")
        print(f"errors: {router.last_errors}")
    memory.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
