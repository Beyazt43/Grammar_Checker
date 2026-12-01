import unittest
from unittest.mock import Mock

from grammar_checker.core import check
from grammar_checker.engines import Edit, EngineFailure, Result
from grammar_checker.protection import protected_literals


def edit(text, original, replacement, source="lt", category="spelling", rule="MORFOLOGIK_RULE_EN_US"):
    start = text.index(original)
    return Edit(start, start + len(original), original, replacement, category, "Test explanation.", source, rule)


class CoreTest(unittest.TestCase):
    def test_suggestion_only_and_explicit_selection(self):
        text = "I will definately send an personal note."
        lt = Mock(check=Mock(return_value=Result(edits=[
            edit(text, "definately", "definitely"),
            edit(text, "an", "a", category="article", rule="EN_A_VS_AN"),
        ])))
        result = check(text, lt)
        self.assertEqual(result.preview, text)
        self.assertFalse(result.automatic_enabled)
        self.assertTrue(all(s.automatic_eligible for s in result.suggestions))
        self.assertEqual(result.apply_selected([1, 2]), "I will definitely send a personal note.")
        self.assertEqual(result.original_text, text)
        with self.assertRaises(ValueError):
            result.apply_selected([3])

    def test_protected_original_and_unsupported_additions(self):
        text = "Open `config.json` at https://example.com on June 3. Save 20 kΩ."
        lt = Mock(check=Mock(return_value=Result(edits=[
            edit(text, "json", "Jason"), edit(text, "example", "samples"),
            edit(text, "June 3", "June 4"), edit(text, "20 kΩ", "20 km"),
            edit(text, "Save", "Save on Friday, 2024"),
        ])))
        result = check(text, lt)
        self.assertEqual(result.suggestions, ())
        self.assertEqual(result.engines[0].rejected, 5)
        self.assertEqual(protected_literals(text), ("`config.json`", "https://example.com", "June 3", "20 kΩ"))

    def test_protected_boundary_and_unrelated_punctuation(self):
        text = "Read config.json now."
        start = text.index(".json") + len(".json")
        lt = Mock(check=Mock(return_value=Result(edits=[
            Edit(start, start, "", "x", "spelling", "Rename.", "lt"),
            Edit(start, start, "", ",", "punctuation", "Pause.", "lt"),
        ])))
        result = check(text, lt)
        self.assertEqual(result.engines[0].rejected, 1)
        self.assertEqual(result.apply_selected([1]), "Read config.json, now.")

    def test_conflicts_and_sources_remain_visible(self):
        text = "The lid is lose."
        lt = Mock(check=Mock(return_value=Result(edits=[edit(text, "lose", "lost")])))
        qwen = Mock(check=Mock(return_value=Result(edits=[edit(text, "lose", "loose", "llm")])))
        result = check(text, lt, qwen)
        self.assertEqual(tuple(s.sources for s in result.suggestions), (("lt",), ("llm",)))
        self.assertEqual(result.suggestions[0].conflicts_with, (2,))
        self.assertFalse(any(s.automatic_eligible for s in result.suggestions))
        with self.assertRaises(ValueError):
            result.apply_selected([1, 2])
        self.assertEqual(result.apply_selected([2]), "The lid is loose.")

    def test_uncertainty_withholds_qwen_replacements(self):
        text = "I saw her duck near the pond."
        lt = Mock(check=Mock(return_value=Result()))
        qwen = Mock(check=Mock(return_value=Result(edits=[edit(text, "duck", "ducked", "llm")],
                                                  uncertainties=["Duck could be a noun or a verb."])))
        result = check(text, lt, qwen)
        self.assertEqual(result.suggestions, ())
        self.assertEqual(result.uncertainties, ("Duck could be a noun or a verb.",))

    def test_failure_and_partial_checks(self):
        text = "We can definately wait."
        lt = Mock(check=Mock(return_value=Result(edits=[edit(text, "definately", "definitely")])))
        qwen = Mock(check=Mock(side_effect=EngineFailure("model completion did not finish normally")))
        self.assertEqual([s.status for s in check(text, lt, qwen).engines], ["ok", "failed"])
        lt.check.return_value.status = "partial"
        self.assertFalse(check(text, lt).suggestions[0].automatic_eligible)
        lt.check.side_effect = EngineFailure("LT unavailable")
        qwen.check.side_effect = None
        qwen.check.return_value = Result(edits=[edit(text, "definately", "definitely", "llm")])
        result = check(text, lt, qwen)
        self.assertEqual(result.preview, text)
        self.assertFalse(result.suggestions[0].automatic_eligible)


if __name__ == "__main__":
    unittest.main()
