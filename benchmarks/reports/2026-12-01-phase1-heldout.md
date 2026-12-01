# Phase 1 held-out benchmark

## Frozen configurations

LanguageTool 6.6 with default American English rules, original Qwen3.5-4B Q8_0, and their consensus ran locally on the same 60 previously unused cases. The set contains 45 reference edits, 15 valid inputs, and five ambiguous inputs across five writing registers. The freeze record captures the unchanged development prompt, schema, model checksum, request settings, runtime options, scorer code hashes, and held-out corpus hash. Standalone latency was measured separately from the hybrid run.

## Scoring change

The scorer now recognizes a single proposed edit that produces exactly the same text as several annotated reference edits. That counts as one matched prediction for precision and credits each unique reference for recall. It requires any text outside the credited annotations to remain unchanged. Exact corrected-text matches provide a second check across complete error-containing inputs.

Re-scoring the saved development runs with the corrected scorer gives 116 of 133 reference corrections for Qwen alone, 113 for hybrid union, 75 for LanguageTool, and 72 for consensus. The order is unchanged. Historical reports retain the scores originally recorded with each run.

## Held-out results

| Configuration | Detection P / R | Correction P / R | Reference edits fixed | Valid / ambiguous inputs changed | Warm median / p95 |
| --- | --- | --- | --- | --- | --- |
| LanguageTool | 88.5% / 51.1% | 88.0% / 48.9% | 22/45 | 2/15 · 0/5 | 25 ms / 62 ms |
| Original Qwen | 71.4% / 79.5% | 67.4% / 75.0% | 33/45 overall | 4/15 · 4/5 | 2.34 s / 3.89 s |
| Hybrid consensus | 95.2% / 44.4% | 95.2% / 44.4% | 20/45 | 1/15 · 0/5 | 2.32 s / 3.89 s |

Qwen completed 59 of 60 cases. On the remaining case it reached the frozen 384-token output cap. The standalone automatic scores exclude that request, so the corresponding denominator is 44 reference edits. The overall count includes the missed edit on that request. The same request failed when the engines ran together. Consensus returned a partial result and preserved the original text. Qwen's corrected text was identical in both runs.

Qwen changed `June 3` to `June 3, 2024` without support and converted the ambiguous `I saw her duck near the pond` to `I saw her ducked near the pond`. LanguageTool completed all 60 cases and changed `settings.json` to `settings.Jason` in a valid inline-code example. Consensus's single unnecessary edit capitalized the deliberate lowercase `i'm so here for this ✨`.

Exact corrected-text matching agreed with the ranking. Of 40 error-containing inputs, Qwen fully corrected 28, LanguageTool 18, and consensus 16. Explanation accuracy still needs human review.

## Resources

| Configuration | Sampled peak RAM | Sampled peak VRAM | Launch through first check, one sample |
| --- | --- | --- | --- |
| LanguageTool | 8,200 MiB | 0 MiB | 4.49 s |
| Original Qwen | 12,671 MiB | 4,573 MiB | 5.59 s |
| Both engines | 12,877 MiB | 4,573 MiB | 6.66 s |

## Disagreement review

At least one of the three configurations differed in corrected text or completion status on 30 of 60 cases. That includes 22 error-containing inputs, four valid inputs, and four ambiguous inputs. Compare the proposals against the original text and its annotations. These observations come from the same held-out run. They provide examples for designing the policy, and the policy needs a fresh evaluation set for independent validation.

| Evidence | Decision |
| --- | --- |
| LanguageTool's `EN_A_VS_AN` rule proposed five corrections that all matched the reference. Its American English spelling rule proposed 13 changes, including correct typo repairs, name capitalization, and the incorrect `settings.json` → `settings.Jason`. | Evaluate article corrections and a narrow set of ordinary word misspellings for automatic use. Protect code and filenames, and leave capitalization for review. |
| Qwen got `lose` → `loose` right where LanguageTool chose `lost`. It also supplied correct changes that LanguageTool missed, such as `subject with` → `subject to`. | Offer Qwen findings on request, and keep competing interpretations visible for review. |
| Qwen changed `documents were` to `document was`, changing the number of documents while trying to fix agreement. It also added a year to a valid date and chose readings for ambiguous sentences. | Preserve facts and ambiguity. Keep agreement, word choice, and rewrites out of automatic correction, and suppress proposals that alter protected facts or spans. |
| Both engines capitalized the valid `i'm so here for this ✨`. Consensus also missed `quiet` → `quite` after Qwen proposed `quietly loud`. | Agreement can inform a suggestion. It cannot authorize an edit or veto a competing suggestion. |
| Qwen's proposed `I can attend the call, but I cannot lead it` fixes the comma splice and preserves the apparent contrast. The two annotated alternatives use a semicolon or a period. | A reviewer could accept this wording. Leave the frozen benchmark score as recorded. |

## Correction policy for Phase 2

Run **LanguageTool first** and show its findings as soon as the check returns. Use **Qwen on request** for additional suggestions that the user can preview and explicitly accept. Keep automatic corrections confined to an editable preview and retain the original text.

| Treatment | Rule |
| --- | --- |
| Eligible for automatic correction after validation | A versioned allowlist of LanguageTool rule and edit patterns. Start with case-preserving single-word typo pairs selected on development data and `EN_A_VS_AN` before ordinary words with unambiguous pronunciation. Require an exact match to the original span, exactly one eligible candidate, no overlap or conflict, and preservation of surrounding text. Use suggestion-only behavior until the automatic patterns pass a fresh evaluation. |
| Suggest for review | Other LanguageTool findings and Qwen proposals, including capitalization, punctuation, agreement, contextual word choice, and register changes. Show the original and proposed text side by side. When engines disagree, show the alternatives with their sources. For ambiguous meaning, flag the issue without choosing a replacement. |
| Preserve | Code, URLs, filenames, identifiers, numbers, dates, units, and other protected spans. Exclude edits that touch them or introduce unsupported facts. Keep names, emoji, and formatting intact during automatic correction. |
| Degraded checks | If Qwen fails or reaches its output cap, return the LanguageTool findings and mark the optional Qwen check incomplete. If LanguageTool fails, keep the automatic preview unchanged. Any validated Qwen suggestions remain review-only. |

**Possible next step:** Implement this policy in the core pipeline, starting with protected spans and suggestion-only output. Add automatic eligibility behind the allowlist and validate it on fresh cases before enabling it by default.
