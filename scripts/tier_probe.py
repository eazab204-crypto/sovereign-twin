"""Which free-tier model is actually strong enough for the deep tier.

    python3 scripts/tier_probe.py --key-file /path/to/key --candidates a,b,c

One real deep task per candidate, one call each, no retries. A candidate that is
refused for quota is reported as refused: a model that cannot answer is not the
deep tier, whatever its name suggests.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

DEEP_TASK = (
    "Design and review an approach to making a research report trustworthy, and compare "
    "it step by step with the naive alternative of asking the model to check itself. "
    "Debug the failure modes of each, explain why a critic that always approves is worse "
    "than no critic at all, and prove which of the two fails more quietly. Cover three "
    "cases explicitly: two sources disagree about the same number, only one source "
    "mentions it, and the prose is fluent but unsupported. Say what a reader would "
    "wrongly conclude in each case."
)
#: What a good answer to that task has to touch. Used as a quality signal, not a grade.
MARKERS = ("disagree", "one source", "unsupported", "approve", "critic")


def ask(model: str, key: str, *, max_tokens: int = 2400) -> dict:
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
           f"?key={key}")
    body = json.dumps({
        "contents": [{"role": "user", "parts": [{"text": DEEP_TASK}]}],
        "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.2},
    }).encode()
    request = urllib.request.Request(url, data=body,
                                     headers={"Content-Type": "application/json"})
    started = time.time()
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            payload = json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")
        return {"model": model, "ok": False, "status": exc.code,
                "error": detail[:400].replace("\n", " ")}
    except Exception as exc:  # noqa: BLE001 - a probe failure is data
        return {"model": model, "ok": False, "status": 0, "error": str(exc)[:300]}
    seconds = round(time.time() - started, 2)
    text = ""
    try:
        text = payload["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError):
        text = ""
    lowered = text.lower()
    return {"model": model, "ok": bool(text), "status": 200, "seconds": seconds,
            "chars": len(text), "markers": sum(1 for marker in MARKERS if marker in lowered),
            "finish": (payload.get("candidates") or [{}])[0].get("finishReason", ""),
            "excerpt": text[:200].replace("\n", " ")}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--key-file", required=True)
    parser.add_argument("--candidates", required=True)
    parser.add_argument("--max-tokens", type=int, default=2400)
    args = parser.parse_args()
    key = Path(args.key_file).read_text(encoding="utf-8").strip()
    results = [ask(model.strip(), key, max_tokens=args.max_tokens)
               for model in args.candidates.split(",") if model.strip()]
    for result in results:
        print(json.dumps(result, ensure_ascii=False))
    usable = [result for result in results if result["ok"]]
    if not usable:
        print("\nnone of the candidates answered within the free tier")
        return 1
    best = max(usable, key=lambda result: (result["markers"], result["chars"]))
    print(f"\nbest usable candidate: {best['model']} "
          f"(markers {best['markers']}/{len(MARKERS)}, {best['chars']} chars, "
          f"{best['seconds']}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
