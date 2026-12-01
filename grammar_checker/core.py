"""Collect reviewable suggestions without altering the original input."""

from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable

from .edits import apply_edits, overlap
from .engines import Edit, checked_call
from .policy import AUTOMATIC_POLICY_VERSION, automatic_pattern_matches
from .protection import protected_literals, protected_spans, touches_protected


@dataclass(frozen=True)
class Suggestion:
    id: int
    edit: Edit
    sources: tuple[str, ...]
    conflicts_with: tuple[int, ...]
    automatic_eligible: bool


@dataclass(frozen=True)
class EngineStatus:
    engine: str
    status: str
    detail: str | None
    elapsed_ms: float
    rejected: int


@dataclass(frozen=True)
class Check:
    original_text: str
    preview: str
    suggestions: tuple[Suggestion, ...]
    uncertainties: tuple[str, ...]
    optional_alternatives: tuple[str, ...]
    engines: tuple[EngineStatus, ...]
    automatic_policy_version: str = AUTOMATIC_POLICY_VERSION
    automatic_enabled: bool = False

    def apply_selected(self, suggestion_ids: Iterable[int]) -> str:
        available = {suggestion.id: suggestion for suggestion in self.suggestions}
        selected = set(suggestion_ids)
        if not selected <= available.keys():
            raise ValueError("unknown suggestion ID")
        edits = []
        for suggestion_id in selected:
            suggestion = available[suggestion_id]
            if suggestion.edit.replacement is None:
                raise ValueError("a finding without a replacement cannot be applied")
            if selected.intersection(suggestion.conflicts_with):
                raise ValueError("choose one of the conflicting suggestions")
            edits.append(suggestion.edit)
        changed = apply_edits(self.original_text, sorted(edits, key=lambda edit: (edit.start, edit.end)))
        if protected_literals(changed) != protected_literals(self.original_text):
            raise ValueError("selected suggestions together change protected text")
        return changed


def check(text: str, languagetool, qwen=None) -> Check:
    protected = protected_spans(text)
    literal_text = tuple(text[start:end] for start, end in protected)
    groups: dict[tuple | str, list[Edit]] = defaultdict(list)
    statuses = []
    uncertainties = []
    optional = []
    for name, engine in (("lt", languagetool), ("llm", qwen)):
        if engine is None:
            continue
        result = checked_call(engine, text)
        rejected = result.rejected
        if result.status != "failed" and (name == "lt" or result.status == "ok"):
            uncertainties.extend(result.uncertainties)
            for edit in result.edits:
                if (edit.source != name or not 0 <= edit.start <= edit.end <= len(text)
                        or text[edit.start:edit.end] != edit.original
                        or touches_protected(edit.start, edit.end, protected)
                        or (edit.replacement is not None and (
                            edit.original == edit.replacement or protected_spans(edit.replacement)
                            or any(char in edit.original + edit.replacement for char in "\r\n\t")
                        ))):
                    rejected += 1
                    continue
                if edit.replacement is None:
                    key = (edit.start, edit.end)
                else:
                    key = apply_edits(text, [edit])
                    if (result.uncertainties and name == "llm") or protected_literals(key) != literal_text:
                        rejected += 1
                        continue
                groups[key].append(edit)
            if not result.uncertainties:
                optional.extend(option for option in result.optional_alternatives
                                if option != text and protected_literals(option) == literal_text)
        statuses.append(EngineStatus(name, result.status, result.detail, result.elapsed_ms, rejected))

    candidates = [
        (min(group, key=lambda edit: (edit.source != "lt", edit.end - edit.start)), group)
        for group in groups.values()
    ]
    candidates.sort(key=lambda item: (item[0].start, item[0].end))
    lt_ready = any(status.engine == "lt" and status.status == "ok" for status in statuses)
    suggestions = []
    for index, (edit, group) in enumerate(candidates, start=1):
        conflicts = tuple(other_index for other_index, (other, _) in enumerate(candidates, start=1)
                          if index != other_index and edit.replacement is not None
                          and other.replacement is not None and overlap(edit, other))
        eligible = lt_ready and not uncertainties and not conflicts and any(
            automatic_pattern_matches(text, member) for member in group
        )
        suggestions.append(Suggestion(index, edit, tuple(sorted({member.source for member in group})),
                                      conflicts, eligible))
    return Check(text, text, tuple(suggestions), tuple(dict.fromkeys(uncertainties)),
                 tuple(dict.fromkeys(optional)), tuple(statuses))
