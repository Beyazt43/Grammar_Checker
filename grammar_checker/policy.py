"""Candidate automatic rules, evaluated without applying edits automatically."""

import re

from .engines import Edit


AUTOMATIC_POLICY_VERSION = "1"
_SPELLING = {
    "definately": "definitely",
    "referance": "reference",
    "seperate": "separate",
    "recipie": "recipe",
    "rember": "remember",
}
_ARTICLES = {
    "extra": "an",
    "odor": "an",
    "personal": "a",
    "unique": "a",
    "updated": "an",
}


def automatic_pattern_matches(text: str, edit: Edit) -> bool:
    if edit.source != "lt" or edit.replacement is None:
        return False
    before = text[edit.start - 1] if edit.start else ""
    after = text[edit.end:edit.end + 1]
    if any(char and (char.isalnum() or char in "_'-’") for char in (before, after)):
        return False
    if edit.rule_id == "MORFOLOGIK_RULE_EN_US":
        return edit.category == "spelling" and _SPELLING.get(edit.original) == edit.replacement
    if edit.rule_id != "EN_A_VS_AN" or edit.category != "article" or edit.original not in {"a", "an"}:
        return False
    next_word = re.match(r"[ \t]+([a-z]+)(?![\w'-’])", text[edit.end:])
    return next_word is not None and _ARTICLES.get(next_word[1]) == edit.replacement
