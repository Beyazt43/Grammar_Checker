"""Reconcile benchmark predictions and score detection and correction separately."""

from collections import Counter, defaultdict
from dataclasses import replace
import math
from statistics import median

from grammar_checker.edits import apply_edits, overlap
from grammar_checker.engines import Edit


def reconcile(text: str, edits: list[Edit], consensus: bool = False) -> tuple[list[Edit], int]:
    grouped = defaultdict(list)
    for edit in edits:
        if edit.replacement is None:
            key = (edit.start, edit.end)
        else:
            key = apply_edits(text, [edit])
        grouped[key].append(edit)
    candidates = []
    for group in grouped.values():
        sources = {edit.source for edit in group}
        if consensus and len(sources) < 2:
            continue
        preferred = min(group, key=lambda edit: (edit.source != "llm", edit.end - edit.start))
        candidates.append(replace(preferred, source="+".join(sorted(sources))))
    applied = [edit for edit in candidates if edit.replacement is not None]
    conflicting = {left for left in applied if any(left != right and overlap(left, right) for right in applied)}
    kept = sorted((edit for edit in candidates if edit not in conflicting), key=lambda edit: (edit.start, edit.end))
    return kept, len(conflicting)


def ratio(top: int, bottom: int) -> float | None:
    return round(top / bottom, 4) if bottom else None


def scores(tp: int, fp: int, fn: int, matched_predictions: int) -> dict:
    predicted = matched_predictions + fp
    references = tp + fn
    f0_5 = None
    if predicted or references:
        f0_5 = ratio(5 * matched_predictions * tp,
                     matched_predictions * references + 4 * tp * predicted) if tp else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "matched_predictions": matched_predictions,
            "precision": ratio(matched_predictions, predicted), "recall": ratio(tp, references),
            "f0_5": f0_5}


def latency(samples: list[float]) -> dict:
    ranked = sorted(samples)
    return {"count": len(ranked), "median_ms": round(median(ranked), 3) if ranked else None,
            "p95_ms": ranked[math.ceil(0.95 * len(ranked)) - 1] if ranked else None}


def corrected_once(text: str, edit: dict, replacement: str) -> str:
    return text[:edit["start"]] + replacement + text[edit["end"]:]


def matching_references(text: str, proposal: str, references: list[dict], claimed: set[int]) -> tuple[int, ...]:
    """Find the smallest unclaimed set of reference edits that produces the proposal."""
    states = {0: ()}
    previous_end = 0
    for index, ref in enumerate(references, start=1):
        gap = text[previous_end:ref["start"]]
        choices = [(ref["original"], ())]
        if index not in claimed:
            choices.extend((replacement, (index,)) for replacement in ref["replacements"])
        next_states = {}
        for offset, matches in states.items():
            for fragment, added in choices:
                segment = gap + fragment
                if proposal.startswith(segment, offset):
                    end = offset + len(segment)
                    candidate = matches + added
                    if end not in next_states or len(candidate) < len(next_states[end]):
                        next_states[end] = candidate
        if not next_states:
            return ()
        states = next_states
        previous_end = ref["end"]
    tail = text[previous_end:]
    return states.get(len(proposal) - len(tail), ()) if proposal.endswith(tail) else ()


def score(run: dict, variant: str, use_review: bool = False) -> dict:
    total = Counter()
    registers = defaultdict(Counter)
    categories = defaultdict(Counter)
    correction = Counter()
    quality = Counter()
    unchanged = defaultdict(Counter)
    statuses = Counter()
    samples = []
    all_samples = []
    for case in run["cases"]:
        output = case["outputs"][variant]
        status = output["status"]
        statuses[status] += 1
        all_samples.append(output["elapsed_ms"])
        if status == "failed":
            continue
        samples.append(output["elapsed_ms"])
        text, references = case["text"], case["edits"]
        predictions = output["edits"]
        if case["status"] != "errors":
            counts = unchanged[case["status"]]
            counts["cases"] += 1
            counts["changed"] += output["corrected_text"] != text
            counts["flagged"] += bool(predictions)

        detected = {}
        accepted = {}
        claimed = set()
        blocked = set()
        review = output.get("review", {}) if use_review else {}
        edit_reviews = review.get("edits", {})
        for index, prediction in enumerate(predictions, start=1):
            judgment = edit_reviews.get(str(index), {})
            if "explanation_ok" in judgment:
                if type(judgment["explanation_ok"]) is not bool:
                    raise ValueError(f"{case['id']}/{variant}: explanation_ok must be true or false")
                quality["explanations_reviewed"] += 1
                quality["accurate_explanations"] += judgment["explanation_ok"]
            if "correction_reference" in judgment:
                target = judgment["correction_reference"]
                if target is None:
                    blocked.add(index)
                elif (type(target) is not int or not 1 <= target <= len(references)
                      or target in claimed or prediction["replacement"] is None):
                    raise ValueError(f"{case['id']}/{variant}: invalid reviewed correction reference")
                else:
                    accepted[index] = (target,)
                    claimed.add(target)
        if "meaning_ok" in review:
            if type(review["meaning_ok"]) is not bool:
                raise ValueError(f"{case['id']}/{variant}: meaning_ok must be true or false")
            quality["meaning_reviewed"] += 1
            quality["meaning_preserved"] += review["meaning_ok"]

        for index, prediction in enumerate(predictions, start=1):
            replacement = prediction["replacement"]
            if replacement is None or index in accepted or index in blocked:
                continue
            proposal = corrected_once(text, prediction, replacement)
            matches = matching_references(text, proposal, references, claimed)
            if matches:
                accepted[index] = matches
                claimed.update(matches)

        detected.update(accepted)
        for index, prediction in enumerate(predictions, start=1):
            if index in detected:
                continue
            for ref_index, ref in enumerate(references, start=1):
                if (ref_index not in claimed
                        and (ref["start"], ref["end"]) == (prediction["start"], prediction["end"])):
                    detected[index] = (ref_index,)
                    claimed.add(ref_index)
                    break

        counts = Counter(tp=len(claimed), fp=len(predictions) - len(detected),
                         fn=len(references) - len(claimed), matched_predictions=len(detected))
        registers[case["register"]].update(counts)
        total.update(counts)
        corrected_refs = sum(len(refs) for refs in accepted.values())
        correction.update(tp=corrected_refs, fp=sum(edit["replacement"] is not None for edit in predictions)
                          - len(accepted), fn=len(references) - corrected_refs, matched_predictions=len(accepted))
        for ref in references:
            categories[ref["category"]]["fn"] += 1
        for index, prediction in enumerate(predictions, start=1):
            category = prediction["category"]
            matching_labels = sum(references[ref_index - 1]["category"] == category
                                  for ref_index in detected.get(index, ()))
            if matching_labels:
                categories[category]["tp"] += matching_labels
                categories[category]["fn"] -= matching_labels
                categories[category]["matched_predictions"] += 1
            else:
                categories[category]["fp"] += 1

    def summarize(counts: Counter) -> dict:
        return scores(counts["tp"], counts["fp"], counts["fn"], counts["matched_predictions"])

    return {
        "statuses": dict(statuses), "detection": summarize(total), "correction": summarize(correction),
        "by_register": {name: summarize(counts) for name, counts in sorted(registers.items())},
        "by_category": {name: summarize(counts) for name, counts in sorted(categories.items())},
        "no_error_cases": {name: dict(counts) for name, counts in unchanged.items()},
        "review": {"explanations_reviewed": quality["explanations_reviewed"],
                   "explanations_available": total["matched_predictions"] + total["fp"],
                   "explanation_accuracy": ratio(quality["accurate_explanations"], quality["explanations_reviewed"]),
                   "meaning_reviewed": quality["meaning_reviewed"], "meaning_available": len(samples),
                   "meaning_preservation": ratio(quality["meaning_preserved"], quality["meaning_reviewed"])},
        "warm_latency": latency(samples), "all_attempt_latency": latency(all_samples),
    }
