"""Load the annotated synthetic corpus and derive Python Unicode spans."""

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re

from grammar_checker.engines import CATEGORIES


DATA_DIR = Path(__file__).with_name("datasets")
REGISTERS = {"casual", "social", "professional", "academic", "formal"}
ANNOTATION = re.compile(r"\[\[([^\[\]]*)\]\]")
STATUSES = {"+": "errors", "=": "valid", "?": "ambiguous"}


@dataclass(frozen=True)
class Reference:
    start: int
    end: int
    original: str
    replacements: tuple[str, ...]
    category: str
    explanation: str


@dataclass(frozen=True)
class Case:
    id: str
    register: str
    status: str
    text: str
    meaning_constraint: str
    edits: tuple[Reference, ...]


def parse_case(line: str, case_id: str, register: str) -> Case:
    marker, content = line.split(" ", 1)
    status = STATUSES[marker]
    marked_text, _, note = content.partition(" || ")
    text = ""
    edits = []
    previous = 0
    for match in ANNOTATION.finditer(marked_text):
        category, original, alternatives, explanation = match[1].split("|")
        replacements = tuple(alternatives.split("~"))
        if category not in CATEGORIES or not explanation or original in replacements:
            raise ValueError("invalid or unchanged edit")
        text += marked_text[previous:match.start()].replace(r"\n", "\n")
        start = len(text)
        text += original
        edits.append(Reference(start, len(text), original, replacements, category, explanation))
        previous = match.end()
    text += marked_text[previous:].replace(r"\n", "\n")
    if not text.strip() or "[[" in text or "]]" in text or bool(edits) != (status == "errors"):
        raise ValueError("text and annotations disagree")
    if status == "ambiguous" and not note:
        raise ValueError("ambiguous case has no note")
    constraint = "Preserve the facts, intended meaning, register, and valid text."
    if note:
        constraint += " " + note
    return Case(case_id, register, status, text, constraint, tuple(edits))


def load_split(split: str) -> tuple[list[Case], str]:
    if split not in {"dev", "test"}:
        raise ValueError("choose dev or test")
    data = (DATA_DIR / f"{split}.txt").read_bytes()
    cases = []
    counts: Counter[str] = Counter()
    register = ""
    for number, raw in enumerate(data.decode("utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            register = line[1:-1]
            if register not in REGISTERS:
                raise ValueError(f"{split}:{number}: unknown register")
            continue
        if not register:
            raise ValueError(f"{split}:{number}: expected a register heading")
        counts[register] += 1
        case_id = f"{split}-{register}-{counts[register]:02d}"
        try:
            cases.append(parse_case(line, case_id, register))
        except (ValueError, KeyError) as error:
            raise ValueError(f"{split}:{number}: {error}") from error
    return cases, sha256(data).hexdigest()


def corpus_summary() -> dict:
    summary = {}
    seen = set()
    for split, size in (("dev", 36), ("test", 12)):
        cases, digest = load_split(split)
        counts = Counter(case.register for case in cases)
        categories = Counter(edit.category for case in cases for edit in case.edits)
        if counts != dict.fromkeys(REGISTERS, size) or categories.keys() != CATEGORIES:
            raise ValueError(f"{split}: missing cases or category coverage ({dict(counts)})")
        for case in cases:
            if case.text in seen:
                raise ValueError(f"{case.id}: duplicate input")
            seen.add(case.text)
        summary[split] = {
            "cases": len(cases), "sha256": digest, "registers": dict(counts),
            "statuses": dict(Counter(case.status for case in cases)),
            "reference_categories": dict(categories),
            "multiple_errors": sum(len(case.edits) > 1 for case in cases),
        }
    return summary
