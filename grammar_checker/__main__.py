"""Read UTF-8 text from stdin and write a local correction review as JSON."""

import argparse
from dataclasses import asdict
import json
from math import isfinite
import os
import sys

from .core import check
from .engines import LanguageTool, LocalLLM, LoopbackClient


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lt", default="http://127.0.0.1:18081", metavar="LOOPBACK_URL")
    parser.add_argument("--llm", metavar="LOOPBACK_URL", help="request optional Qwen suggestions")
    parser.add_argument("--model", help="model alias served at --llm")
    parser.add_argument("--timeout", type=float, default=30)
    args = parser.parse_args()
    if bool(args.llm) != bool(args.model):
        parser.error("provide --llm and --model together")
    if not isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be finite and positive")
    try:
        languagetool = LanguageTool(LoopbackClient(args.lt, args.timeout), "default")
        qwen = (LocalLLM(LoopbackClient(args.llm, args.timeout), args.model,
                         os.environ.get("LM_API_TOKEN"), 384) if args.llm else None)
    except ValueError as error:
        parser.error(str(error))
    try:
        text = sys.stdin.buffer.read().decode("utf-8")
    except UnicodeDecodeError:
        parser.error("stdin must contain UTF-8 text")
    result = check(text, languagetool, qwen)
    sys.stdout.buffer.write((json.dumps(asdict(result), indent=2) + "\n").encode("utf-8"))
    return 0 if all(status.status == "ok" for status in result.engines) else 2


if __name__ == "__main__":
    raise SystemExit(main())
