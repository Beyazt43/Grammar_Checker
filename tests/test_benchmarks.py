import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from http.client import HTTPException
from unittest.mock import Mock, patch

from benchmarks.corpus import corpus_summary, parse_case
from grammar_checker.engines import Edit, LanguageTool, LocalLLM, LoopbackClient, Result, checked_call, lt_category
from benchmarks.evaluate import apply_edits, reconcile, score
from benchmarks.runner import evaluate_case


def prediction(start, end, original, replacement, source="llm", category="grammar"):
    return Edit(start, end, original, replacement, category, "Example explanation.", source)


class BenchmarksTest(unittest.TestCase):
    def test_corpus_splits_and_annotated_offsets(self):
        summary = corpus_summary()
        self.assertEqual([summary[split]["cases"] for split in ("dev", "test")], [180, 60])
        case = parse_case(r"+ 😊\nThanks[[punctuation||,|Use a comma.]] Kai!", "example", "casual")
        self.assertEqual((case.edits[0].start, case.edits[0].end, case.text), (8, 8, "😊\nThanks Kai!"))

    def test_local_only_transport_rejects_redirects_proxies_and_external_urls(self):
        for endpoint in ("http://localhost:1234", "https://127.0.0.1:1234", "http://192.0.2.1",
                         "http://127.0.0.1@192.0.2.1", "http://127.0.0.1/proxy"):
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                LoopbackClient(endpoint, 1)
        client = LoopbackClient("http://[::1]:1234", 1)
        with patch("grammar_checker.engines.HTTPConnection") as http:
            http.return_value.getresponse.return_value.__enter__.return_value.status = 307
            result = checked_call(LanguageTool(client, "default"), "Synthetic text.")
            self.assertEqual((result.status, result.detail), ("failed", "HTTP 307"))
            http.assert_called_once_with("::1", 1234, timeout=1)
            http.return_value.request.assert_called_once()

    def test_timeout_unavailable_and_invalid_transport(self):
        client = LoopbackClient("http://127.0.0.1:8081", 1)
        with patch("grammar_checker.engines.HTTPConnection") as http:
            for error in (TimeoutError, ConnectionRefusedError, HTTPException):
                http.return_value.request.side_effect = error
                result = checked_call(LanguageTool(client, "default"), "Synthetic text.")
                self.assertEqual(result.status, "failed")
                self.assertNotIn("Synthetic text", result.detail)

    def test_languagetool_utf16_conversion_and_punctuation_insertion(self):
        client = Mock()
        match = {"offset": 9, "length": 0, "message": "Use a comma.", "replacements": [{"value": ","}],
                 "rule": {"id": "COMMA_EXAMPLE", "category": {"id": "PUNCTUATION"}}}
        client.post.return_value = {"matches": [match, {**match, "offset": 1}],
                                    "warnings": {"incompleteResults": True}}
        text = "😊\nThanks Kai!"
        result = checked_call(LanguageTool(client, "default"), text)
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.rejected, 1)
        self.assertEqual(result.edits[0].start, 8)
        self.assertEqual(apply_edits(text, result.edits), "😊\nThanks, Kai!")

    def test_languagetool_rule_id_takes_precedence_over_its_generic_typo_category(self):
        category = {"id": "TYPOS"}
        self.assertEqual(lt_category({"id": "EN_A_VS_AN", "category": category}, "a", "an"), "article")
        self.assertEqual(lt_category({"id": "MORFOLOGIK_RULE_EN_US", "category": category},
                                     "monday", "Monday"), "capitalization")

    def test_llm_rejects_malformed_json_and_ambiguous_quotes(self):
        client = Mock()
        llm = LocalLLM(client, "test-model", None, 512)
        message = {"content": "{broken"}
        client.post.return_value = {"choices": [{"message": message}]}
        self.assertEqual(checked_call(llm, "very very good").status, "failed")
        message["content"] = json.dumps({
            "edits": [{"original": "very", "replacement": "", "category": "grammar", "explanation": "Repeated."}],
            "optional_alternatives": ["quite good"], "uncertainties": [],
        })
        result = checked_call(llm, "very very good")
        self.assertEqual((result.edits, result.rejected), ([], 1))
        self.assertEqual(result.optional_alternatives, ["quite good"])

    def test_reconcile_agreement_and_conflicts(self):
        text = "Thanks Kai!"
        insert = prediction(6, 6, "", ",", "lt", "punctuation")
        replace_span = prediction(0, 6, "Thanks", "Thanks,", "llm", "punctuation")
        agreed, conflicts = reconcile(text, [insert, replace_span], consensus=True)
        self.assertEqual(conflicts, 0)
        self.assertEqual(agreed[0].source, "llm+lt")
        self.assertEqual(apply_edits(text, agreed), "Thanks, Kai!")
        conflict = prediction(0, 6, "Thanks", "Hello")
        self.assertEqual(reconcile(text, [insert, conflict]), ([], 2))

    def test_failures_are_separate_from_clean_inputs(self):
        engine = Mock()
        engine.check.return_value = Result(status="failed", detail="test failure")
        healthy = Mock()
        healthy.check.return_value = Result()
        with ThreadPoolExecutor(max_workers=2) as pool:
            _, outputs = evaluate_case("OK.", {"lt": engine, "llm": healthy}, pool)
        self.assertEqual(outputs["lt"]["status"], "failed")
        self.assertEqual(outputs["hybrid-union"]["status"], "partial")
        self.assertEqual(outputs["llm"]["status"], "ok")

    def test_equivalent_corrections_and_review_scoring(self):
        case = parse_case("+ Thanks[[punctuation||,|Use a comma.]] Kai!", "sample", "casual")
        candidate = prediction(0, 6, "Thanks", "Thanks,", category="punctuation")
        output = {"status": "ok", "edits": [asdict(candidate)], "elapsed_ms": 10,
                  "corrected_text": "Thanks, Kai!", "review": {
                      "meaning_ok": True, "edits": {"1": {"explanation_ok": False}},
                  }}
        run = {"cases": [{**asdict(case), "outputs": {"llm": output}}]}
        stats = score(run, "llm", use_review=True)
        self.assertEqual(stats["detection"]["tp"], 1)
        self.assertEqual(stats["correction"]["tp"], 1)
        self.assertEqual(stats["review"]["explanation_accuracy"], 0)
        self.assertEqual(stats["review"]["meaning_preservation"], 1)

    def test_manual_review_can_accept_an_unlisted_equivalent_edit(self):
        case = parse_case("+ I plan to [[spelling|attnd|attend|Attend is missing an e.]] the meeting.",
                          "sample", "professional")
        candidate = prediction(7, 15, "to attnd", "on attending", category="spelling")
        outcome = {"status": "ok", "edits": [asdict(candidate)], "elapsed_ms": 10,
                   "corrected_text": "I plan on attending the meeting.",
                   "review": {"edits": {"1": {"correction_reference": 1}}}}
        run = {"cases": [{**asdict(case), "outputs": {"llm": outcome}}]}
        self.assertEqual(score(run, "llm")["correction"]["tp"], 0)
        self.assertEqual(score(run, "llm", use_review=True)["correction"]["tp"], 1)

    def test_grouped_edit_credits_each_reference_and_one_prediction(self):
        case = parse_case("+ Visit [[capitalization|new|New|Capitalize the name.]] "
                          "[[capitalization|york|York|Capitalize the name.]] soon.", "sample", "casual")
        grouped = prediction(6, 14, "new york", "New York", category="capitalization")
        extra = prediction(15, 19, "soon", "today")
        output = {"status": "ok", "edits": [asdict(grouped), asdict(extra)], "elapsed_ms": 10,
                  "corrected_text": "Visit New York today."}
        stats = score({"cases": [{**asdict(case), "outputs": {"llm": output}}]}, "llm")
        self.assertEqual(stats["correction"], {"tp": 2, "fp": 1, "fn": 0, "matched_predictions": 1,
                                               "precision": 0.5, "recall": 1.0, "f0_5": 0.5556})
        self.assertEqual(stats["detection"], stats["correction"])
        self.assertEqual(stats["by_category"]["capitalization"]["tp"], 2)
        self.assertEqual(stats["review"]["explanations_available"], 2)

    def test_group_credit_requires_preserving_unedited_text(self):
        case = parse_case("+ [[spelling|Yesturday|Yesterday|Fix the spelling.]], "
                          "I [[grammar|seen|saw~have seen|Use a finite verb.]] two birds.", "sample", "casual")
        for replacement, expected in [("Yesterday, I saw two birds.", 2), ("Yesterday, I saw birds.", 0)]:
            with self.subTest(replacement=replacement):
                grouped = prediction(0, len(case.text), case.text, replacement)
                output = {"status": "ok", "edits": [asdict(grouped)], "elapsed_ms": 10,
                          "corrected_text": replacement}
                run = {"cases": [{**asdict(case), "outputs": {"llm": output}}]}
                self.assertEqual(score(run, "llm")["correction"]["tp"], expected)


if __name__ == "__main__":
    unittest.main()
