"""Score the managed extraction prompts against the synthetic golden set.

Examples (run from api/):
  python scripts/run_prompt_eval.py --provider ollama --model qwen3:8b --api-base http://localhost:11434
  python scripts/run_prompt_eval.py --provider openai --model gpt-4.1-mini --api-key-env OPENAI_API_KEY
  python scripts/run_prompt_eval.py --provider anthropic --model claude-haiku-4-5 --api-key-env ANTHROPIC_API_KEY --only bank_transaction_extraction

Compare prompt versions by running on two branches with the same model and
--json-out, then diffing the per-case scores. Model output varies run to run:
use --repeat to average.
"""
import argparse
import asyncio
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("SECRET_KEY", "prompt-eval")

from tests.prompt_eval.harness import load_cases, run_case  # noqa: E402


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--provider", required=True, help="ollama | openai | anthropic | google | openrouter | custom")
    parser.add_argument("--model", required=True)
    parser.add_argument("--api-base", default=None)
    parser.add_argument("--api-key-env", default=None, help="name of the env var holding the API key")
    parser.add_argument("--only", nargs="*", default=None, help="case ids or prompt names")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--max-tokens", type=int, default=4000)
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--show-failures", action="store_true")
    parser.add_argument("--json-out", default=None, help="write per-case results to this file")
    return parser.parse_args()


async def _main() -> int:
    args = _parse_args()
    from core.utils.llm_structured import configure_litellm

    configure_litellm()
    options = {
        "provider_name": args.provider,
        "model_name": args.model,
        "api_base": args.api_base,
        "api_key": os.environ.get(args.api_key_env) if args.api_key_env else None,
        "max_tokens": args.max_tokens,
        "temperature": 0.0,
        "timeout": args.timeout,
    }
    cases = load_cases(args.only)
    if not cases:
        print("No matching cases.")
        return 1

    rows = []
    by_prompt = defaultdict(lambda: [0, 0])
    for case in cases:
        for attempt in range(args.repeat):
            result, raw = await run_case(case, options)
            by_prompt[case["prompt"]][0] += result.passed
            by_prompt[case["prompt"]][1] += result.total
            rows.append({
                "case": case["id"], "prompt": case["prompt"], "attempt": attempt + 1,
                "passed": result.passed, "total": result.total, "score": round(result.score, 3),
                "error": result.error, "failures": result.failures, "raw": raw[:4000],
            })
            status = f"{result.passed:>3}/{result.total:<3} {result.score:6.1%}"
            print(f"{status}  {case['id']}" + (f"  [{result.error}]" if result.error else ""))
            if args.show_failures:
                for failure in result.failures:
                    print(f"            - {failure}")

    print("\nBy prompt:")
    grand = [0, 0]
    for prompt, (passed, total) in sorted(by_prompt.items()):
        grand[0] += passed
        grand[1] += total
        print(f"  {prompt:<38} {passed:>4}/{total:<4} {passed / total if total else 0:6.1%}")
    print(f"  {'OVERALL':<38} {grand[0]:>4}/{grand[1]:<4} {grand[0] / grand[1] if grand[1] else 0:6.1%}")

    if args.json_out:
        Path(args.json_out).write_text(json.dumps({"model": args.model, "provider": args.provider, "results": rows}, indent=2))
        print(f"\nWrote {args.json_out}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
