"""Run Phase 1 comparisons against explicitly configured local engines."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from math import isfinite
import os
from pathlib import Path
import platform
import random
import sys
from time import perf_counter

from grammar_checker.engines import LanguageTool, LocalLLM, LoopbackClient, PROMPT, SCHEMA, checked_call

from .corpus import corpus_summary, load_split
from .evaluate import apply_edits, latency, reconcile, score
from .resources import Sampler


VARIANTS = {"lt": ("lt",), "llm": ("llm",), "hybrid-union": ("lt", "llm"),
            "hybrid-consensus": ("lt", "llm")}
WARMUP_TEXT = "The message are ready. I sent it yesterday."


def evaluate_case(text: str, engines: dict, pool: ThreadPoolExecutor) -> tuple[dict, dict]:
    started = perf_counter()
    pending = {key: pool.submit(checked_call, engine, text) for key, engine in engines.items()}
    results = {key: future.result() for key, future in pending.items()}
    elapsed = 1000 * (perf_counter() - started)
    outputs = {}
    for variant, requires in VARIANTS.items():
        if not all(key in results for key in requires):
            continue
        start = perf_counter()
        expected = [results[key] for key in requires]
        edits, conflicts = reconcile(text, [edit for result in expected for edit in result.edits],
                                     consensus=variant == "hybrid-consensus")
        if all(result.status == "failed" for result in expected):
            status = "failed"
        elif any(result.status != "ok" for result in expected):
            status = "partial"
        else:
            status = "ok"
        outputs[variant] = {
            "status": status,
            "edits": [asdict(edit) for edit in edits],
            "corrected_text": apply_edits(text, edits),
            "conflicting_edits_dropped": conflicts,
            "optional_alternatives": [item for result in expected for item in result.optional_alternatives],
            "uncertainties": [item for result in expected for item in result.uncertainties],
            "elapsed_ms": round((elapsed if len(requires) > 1 else expected[0].elapsed_ms)
                                + 1000 * (perf_counter() - start), 3),
        }
    return {key: asdict(result) for key, result in results.items()}, outputs


def code_hashes() -> dict:
    here = Path(__file__).resolve().parent
    files = sorted(here.glob("*.py"))
    hashes = {path.name: sha256(path.read_bytes()).hexdigest() for path in files}
    for name in ("engines.py", "edits.py"):
        path = here.parent / "grammar_checker" / name
        hashes[f"grammar_checker/{name}"] = sha256(path.read_bytes()).hexdigest()
    return hashes


def run(args) -> int:
    if not args.lt and not args.llm:
        raise ValueError("supply --lt, --llm, or both")
    if bool(args.llm) != bool(args.model):
        raise ValueError("supply --model together with --llm")
    if args.output.exists():
        raise ValueError("output already exists; choose a new filename")
    labels = json.loads(args.metadata.read_text(encoding="utf-8-sig")) if args.metadata else {}
    if not isinstance(labels, dict):
        raise ValueError("metadata must be a JSON object")
    cases, digest = load_split(args.split)
    random.Random(args.seed).shuffle(cases)
    selected = cases[:args.limit] if args.limit else cases
    engines = {}
    if args.lt:
        engines["lt"] = LanguageTool(LoopbackClient(args.lt, args.timeout), args.lt_level)
    if args.llm:
        engines["llm"] = LocalLLM(LoopbackClient(args.llm, args.timeout), args.model,
                                  os.environ.get("LM_API_TOKEN"), args.max_tokens)
    data = {
        "format_version": 1, "label": args.label, "started_utc": datetime.now(timezone.utc).isoformat(),
        "machine": {"os": platform.platform(), "architecture": platform.machine(),
                    "python": sys.version.split()[0]},
        "runtime_metadata": labels, "code_sha256": code_hashes(),
        "dataset": {"split": args.split, "sha256": digest, "seed": args.seed,
                    "selected": len(selected), "available": len(cases)},
        "settings": {"lt_endpoint": args.lt, "lt_level": args.lt_level, "lt_language": "en-US",
                     "llm_endpoint": args.llm, "model": args.model, "timeout_seconds": args.timeout,
                     "max_tokens": args.max_tokens, "temperature": 0, "warmup_requests": args.warmup,
                     "warmup_text": WARMUP_TEXT, "both_engines_concurrent": len(engines) > 1},
        "prompt": PROMPT if args.llm else None, "schema": SCHEMA if args.llm else None,
        "cold_start_ms": args.cold_ms, "cold_start": latency(args.cold_ms), "warmup": [], "cases": [],
    }
    with ThreadPoolExecutor(max_workers=len(engines)) as pool, Sampler(args.resources) as sampler:
        for _ in range(args.warmup):
            statuses, _ = evaluate_case(WARMUP_TEXT, engines, pool)
            data["warmup"].append({key: {field: status[field] for field in ("status", "detail", "elapsed_ms")}
                                   for key, status in statuses.items()})
        for index, case in enumerate(selected, start=1):
            observed, outputs = evaluate_case(case.text, engines, pool)
            data["cases"].append({**asdict(case), "engines": observed, "outputs": outputs})
            if index % 10 == 0 or index == len(selected):
                print(f"Checked {index}/{len(selected)}", flush=True)
    data["resources"] = sampler.summary()
    variants = data["cases"][0]["outputs"]
    data["summary"] = {variant: score(data, variant) for variant in variants}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(f"Saved {args.output}")
    for variant, stats in data["summary"].items():
        print(f"{variant}: {stats['statuses']}, warm latency {stats['warm_latency']['median_ms']} ms median")
    complete = all(set(stats["statuses"]) == {"ok"} for stats in data["summary"].values())
    return 0 if complete else 2


def positive_float(value: str) -> float:
    number = float(value)
    if not isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("must be finite and positive")
    return number


def nonnegative_int(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("must be nonnegative")
    return number


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("check-corpus", help="validate corpus counts and print split hashes")
    runner = subparsers.add_parser("run", help="run one configuration on a corpus split")
    runner.add_argument("--split", choices=("dev", "test"), default="dev")
    runner.add_argument("--lt", metavar="LOOPBACK_URL")
    runner.add_argument("--llm", metavar="LOOPBACK_URL")
    runner.add_argument("--model", help="served model ID")
    runner.add_argument("--lt-level", choices=("default", "picky"), default="default")
    runner.add_argument("--label", required=True)
    runner.add_argument("--output", type=Path, required=True)
    runner.add_argument("--metadata", type=Path, help="JSON object with engine, hardware and launch settings")
    runner.add_argument("--seed", type=int, default=20261201)
    runner.add_argument("--limit", type=nonnegative_int, help="restrict a smoke run to the first N shuffled cases")
    runner.add_argument("--timeout", type=positive_float, default=30, help="HTTP socket timeout in seconds")
    runner.add_argument("--warmup", type=nonnegative_int, default=2)
    runner.add_argument("--max-tokens", type=nonnegative_int, default=512)
    runner.add_argument("--resources", action="store_true", help="sample system RAM and NVIDIA VRAM")
    runner.add_argument("--cold-ms", action="append", type=positive_float, default=[],
                        help="record a measured cold-start sample in milliseconds (repeatable)")
    scoring = subparsers.add_parser("score", help="recompute metrics from a saved run")
    scoring.add_argument("input", type=Path)
    scoring.add_argument("--review", action="store_true", help="use manual review fields")
    args = parser.parse_args()
    try:
        if args.command == "run":
            if args.max_tokens < 1 or args.limit == 0:
                parser.error("--limit and --max-tokens must be positive")
            return run(args)
        if args.command == "check-corpus":
            print(json.dumps(corpus_summary(), indent=2))
        elif args.command == "score":
            data = json.loads(args.input.read_text(encoding="utf-8-sig"))
            print(json.dumps({key: score(data, key, args.review) for key in data["summary"]}, indent=2))
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"{error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
