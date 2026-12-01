"""Shared edit application and conflict rules for validated offsets."""

from .engines import Edit


def apply_edits(text: str, edits: list[Edit]) -> str:
    for edit in reversed(edits):
        if edit.replacement is not None:
            text = text[:edit.start] + edit.replacement + text[edit.end:]
    return text


def overlap(left: Edit, right: Edit) -> bool:
    start = max(left.start, right.start)
    end = min(left.end, right.end)
    if left.start == left.end or right.start == right.end:
        return start <= end
    return start < end
