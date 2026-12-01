"""Measure automatic eligibility without applying anything to the preview."""

import argparse
import json
from pathlib import Path

from grammar_checker.core import check
from grammar_checker.engines import LanguageTool, LoopbackClient


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lt", default="http://127.0.0.1:18081")
    args = parser.parse_args()
    try:
        engine = LanguageTool(LoopbackClient(args.lt, 30), "default")
    except ValueError as error:
        parser.error(str(error))
    cases = json.loads(Path(__file__).with_name("datasets").joinpath("policy-validation.json").read_text(encoding="utf-8"))
    results = []
    for text, expected in cases:
        review = check(text, engine)
        ids = [suggestion.id for suggestion in review.suggestions if suggestion.automatic_eligible]
        hypothetical = review.apply_selected(ids) if ids else None
        results.append({"input": text, "expected": expected, "hypothetical_preview": hypothetical,
                        "engine_status": review.engines[0].status, "preview_unchanged": review.preview == text})
    print(json.dumps(results, indent=2))
    return 0 if all(row["engine_status"] == "ok" and row["preview_unchanged"] for row in results) else 2


if __name__ == "__main__":
    raise SystemExit(main())
