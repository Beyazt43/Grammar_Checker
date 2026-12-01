# Qwen3.5-4B Q8_0 development comparison

## Method

This comparison uses the first 60 cases from the development split shuffled with seed `20261201`. The sample has 49 reference edits, nine valid inputs, and five ambiguous inputs. The LanguageTool figures come from those exact cases in the standalone run. The 60 held-out cases remain reserved for final evaluation.

Both Qwen runs use one model at a time on a Windows laptop with a CUDA-capable GPU and approximately 8 GiB of device memory. They use llama.cpp `0893ec9` with CUDA, full requested GPU offload, 2,048 context tokens, reasoning disabled, temperature 0, a 384-token response cap, and two warm-up requests. The runner records the prompt, schema, per-case edits, failures, and hardware samples in each result file.

The original artifact from `ggml-org/Qwen3.5-4B-GGUF` revision `8d43d97` is installed under `.runtimes/models`. The downloaded file matches the publisher's 4,482,403,264-byte size and SHA-256 `1b19cef95f45262988c3a82319cc0018022ef4a930ee11182425023587cd2ca5`. [Pinned source and checksum](https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF/raw/8d43d97/Qwen3.5-4B-Q8_0.gguf)

## Automatic scores

| Engine | Detection P / R | Correction P / R | Reference corrections | Valid / ambiguous inputs changed | Warm median / p95 |
| --- | --- | --- | --- | --- | --- |
| LanguageTool 6.6 | 90.6% / 59.2% | 84.4% / 55.1% | 27/49 | 2/9 · 0/5 | 70 ms / 266 ms |
| Qwen3.5-4B-Uncensored | 79.3% / 85.7% | 77.4% / 83.7% | 41/49 | 5/9 · 1/5 | 1.74 s / 2.41 s |
| Original Qwen3.5-4B | 86.3% / 89.8% | 80.4% / 83.7% | 41/49 | 3/9 · 0/5 | 1.77 s / 2.53 s |

Both Qwen variants returned results for all 60 requests. The original matched the installed variant's correction recall and made two fewer non-reference corrections. It correctly changed `I have a updated estimate.` to `I have an updated estimate.` The installed variant changed `updated` to `update` and left the article error. The original still altered valid language, including `any change` to `any changes` and `p < 0.05` to `p < .05`. The scores use automatic reference matching. Explanation accuracy and meaning preservation still need human review.

## Resources

| Model | Sampled peak RAM | Sampled peak VRAM | Launch through first check, one sample |
| --- | --- | --- | --- |
| Original | 12,565 MiB | 4,573 MiB | 7.14 s |
| Uncensored | 12,338 MiB | 4,724 MiB | 10.23 s |

## Possible next step

Compare the original Qwen standalone and LanguageTool hybrid configurations on the full development split. Review unnecessary edits on valid inputs before freezing the settings for held-out evaluation.
