# Phase 1 results

## Run details

- Date, target laptop, Windows build, power mode and background load
- Python, Java and LanguageTool versions, LanguageTool rule level, optional n-grams release and license
- LLM, weight revision, quantization, GGUF SHA-256, runtime build and backend
- GPU, driver and VRAM capacity, CPU and installed RAM
- Context length, GPU offload, temperature, response token limit, prompt and schema hashes or run file
- Dataset split, SHA-256, shuffle seed, sample size and result file
- Cold-start method, sample count, warm-up count and measurement conditions

## Engine comparison

| Configuration | Successful / partial / failed | Detection P / R / F0.5 | Correction P / R | Valid cases changed | Ambiguous cases changed | Explanation accuracy / reviewed count | Meaning preserved / reviewed count |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LanguageTool default | — | — | — | — | — | — | — |
| LanguageTool with n-grams, if tested | — | — | — | — | — | — | — |
| Each LLM alone | — | — | — | — | — | — | — |
| Hybrid union, per LLM | — | — | — | — | — | — | — |
| Hybrid consensus, per LLM | — | — | — | — | — | — | — |

Include per-category and per-register tables from the run JSON. Record reference errors missed by the automatic matching scheme, alternative corrections accepted by review, and stylistic changes that made valid text worse.

## Performance and resources

| Configuration | Cold samples and median / p95 | Warm median / p95 | Idle RAM / VRAM | Sampled peak RAM / VRAM | OOM, paging or timeout observations |
| --- | --- | --- | --- | --- | --- | --- |
| LanguageTool alone | — | — | — | — | — |
| Each LLM alone | — | — | — | — | — |
| Both engines running | — | — | — | — | — |

## Privacy and resilience

- Loopback-only listener verification and disconnected run evidence
- Outbound connection audit and runtime log inspection
- Unavailable engine, timeout and invalid JSON behavior
- History encryption and private-mode verification once persistence is implemented

## Decision

- Frozen held-out runs and human-review coverage
- Comparison of false positives, missed errors, explanation quality, meaning preservation and resource costs
- Selected pipeline, alternatives considered, unresolved decisions and conditions for Phase 2
