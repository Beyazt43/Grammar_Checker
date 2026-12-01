# Offline English Grammar Checker

Phase 1 benchmarks local engines for American English on the target Windows laptop. The corpus contains 240 synthetic examples across casual, social, professional, academic and technical, and formal writing. Use the 180 development cases to configure the engines. Freeze the configuration and prompt before running the separate 60-case test split.

## Verify the harness

From PowerShell in the project directory, with Python 3.11 or newer:

```powershell
python -m benchmarks.runner check-corpus
python -m unittest discover -s tests -v
```

The runner uses the Python standard library. It sends corpus examples in the body of local HTTP POST requests. It accepts only numeric loopback addresses, uses direct connections without proxies or redirects, and writes synthetic examples and benchmark results to the specified output file. Keep model weights, runtimes, benchmark outputs, and credentials out of source control. Use only the supplied synthetic corpus for these runs.

## Set up the engines on Windows

### LanguageTool

Install or unpack a Java 17 runtime and the standalone LanguageTool package. The initial benchmark uses Eclipse Temurin 17.0.21.1+2 and LanguageTool 6.6. Unpack them under `.runtimes` if using portable ZIPs and record the SHA-256 hashes. Start the server from the LanguageTool directory and leave this PowerShell window open. The default server listener is local. [Eclipse Temurin 17.0.21.1+2](https://github.com/adoptium/temurin17-binaries/releases/tag/jdk-17.0.21.1%2B2) · [LanguageTool 6.6 archive](https://languagetool.org/download/LanguageTool-6.6.zip) · [LanguageTool embedded server](https://dev.languagetool.org/http-server.html)

```powershell
$java = (Get-Command java -ErrorAction SilentlyContinue).Source
if (-not $java) {
    $java = Get-ChildItem .runtimes -Recurse -File -Filter java.exe |
        Select-Object -First 1 -ExpandProperty FullName
}
Push-Location .runtimes/LanguageTool-6.6
& $java -Xmx1g -cp languagetool-server.jar org.languagetool.server.HTTPServer --port 18081
Pop-Location
```

Use `en-US` and the default rule level for the baseline. Record the exact dataset release, license and `--languageModel` setting if testing the optional English n-grams as a separate configuration.

### Local instruction model

In LM Studio, load an existing local GGUF and set a 2,048-token context for the initial comparison. Start the OpenAI-compatible server on `127.0.0.1:18123`, leave LAN serving and tools disabled, and use the loaded model's served ID with `--model`. When the local server requires authentication, supply its token to the runner in `LM_API_TOKEN`. The runner sends a JSON schema to `/v1/chat/completions`. [LM Studio local server](https://lmstudio.ai/docs/developer/core/server) · [Structured output](https://lmstudio.ai/docs/developer/openai-compat/structured-output)

An existing `llama-server.exe` can also serve a local GGUF. The CUDA example below matches the initial Ministral 14B retry. Use `llama-server --list-devices` to check the device ID and adjust the offload if needed. The LM Studio CUDA backend may require its matching vendor DLL directory on the runtime window's `PATH`. Record the runtime build, device, and layer count. [llama.cpp server documentation](https://github.com/ggml-org/llama.cpp/tree/master/tools/server)

From the benchmark window, create a session key in the ignored runs directory and keep it in that window's environment:

```powershell
New-Item -ItemType Directory -Path benchmarks/runs -Force | Out-Null
$env:LM_API_TOKEN = python -c "import secrets; print(secrets.token_hex(32))"
Set-Content -Path benchmarks/runs/runtime-api-key.txt -Value $env:LM_API_TOKEN -Encoding ascii
```

From the runtime window, set `$llama` and `$gguf` to the executable and model paths, then start the server:

```powershell
$keyFile = (Resolve-Path benchmarks/runs/runtime-api-key.txt).Path
& $llama --model $gguf --alias ministral-14b --host 127.0.0.1 --port 18123 `
    --device CUDA0 --gpu-layers 32 --ctx-size 2048 --parallel 1 --no-webui `
    --no-cache-prompt --api-key-file $keyFile
```

Stop the runtime after the run, then delete the session key file and remove `LM_API_TOKEN` from the benchmark window.

| Candidate | Initial GGUF | Artifact |
| --- | --- | --- |
| Qwen3.5-4B | Q8_0 | [ggml-org GGUF](https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF) |
| Ministral 3 8B Instruct | Q4_K_M | [Mistral GGUF](https://huggingface.co/mistralai/Ministral-3-8B-Instruct-2512-GGUF) |
| Qwen3.5-9B | Q4_K_M | [Unsloth GGUF](https://huggingface.co/unsloth/Qwen3.5-9B-GGUF/blob/3885219b6810b007914f3a7950a8d1b469d598a5/Qwen3.5-9B-Q4_K_M.gguf) |
| Ministral 3 14B Instruct | Q4_K_M | [Mistral GGUF](https://huggingface.co/mistralai/Ministral-3-14B-Instruct-2512-GGUF) |

The listed artifacts declare Apache 2.0. Confirm the exact weight revision, hash and runtime support before use. Large model downloads require approval. Start with one loaded model. Leave tools, cloud fallback and automatic downloads disabled. If testing n-grams or GECToR, record the data or checkpoint terms and isolate that change in its own comparison.

## Run and review the benchmark

Run the single-engine configurations with only the corresponding engine started. Use the same split and seed for each configuration. Add `--limit 16` for a development smoke run or omit it for the full split. Optional `--metadata` reads a JSON object describing installed versions, model SHA-256, launch arguments, hardware, and runtime settings. The output records the prompt, schema, corpus hash, code hashes, per-case findings and failures, corrected text, and metrics.

```powershell
python -m benchmarks.runner run --split dev --resources --lt http://127.0.0.1:18081 `
    --label lt-dev --output benchmarks/runs/lt-dev.json

python -m benchmarks.runner run --split dev --resources --llm http://127.0.0.1:18123 `
    --model ministral-14b --timeout 65 --max-tokens 384 --label ministral-dev `
    --output benchmarks/runs/ministral-dev.json

python -m benchmarks.runner run --split dev --resources --lt http://127.0.0.1:18081 `
    --llm http://127.0.0.1:18123 --model ministral-14b --timeout 65 --max-tokens 384 --label hybrid-dev `
    --output benchmarks/runs/hybrid-dev.json
```

- The combined run sends the original input to both engines concurrently. Hybrid union considers both sets of findings and drops unresolved overlaps. Hybrid consensus requires agreement on the same correction. Equivalent edits retain both sources and use the LLM explanation when available. The combined run includes concurrent single-engine metrics for diagnosis. Use the separate single-engine runs when comparing standalone latency and memory.
- Automatic detection matches exact spans or equivalent reference corrections. One proposed correction can satisfy several reference edits when it produces the same text as applying those annotated corrections together. Each reference can be credited once. Precision uses the share of predictions matched, and recall uses the share of references matched. Category scores additionally require the predicted category for each credited reference. Correction scores accept annotated alternatives and equivalent edits that produce the same text, including insertion and replacement spans that yield the same punctuation. LanguageTool uses its first suggestion and omits style and register rules from definite errors. Failed cases are counted separately and excluded from quality scores. Partial results are labeled and included in the metrics.
- For human review, copy a run file. Add a `review` object under each reviewed `cases[].outputs.<variant>`. Use `meaning_ok` for the full correction and `edits` keyed by 1-based prediction index. Use `explanation_ok` for whether the explanation is accurate, specific, and supports the edit. Set `correction_reference` to a 1-based reference index when accepting an equivalent proposal the automatic matcher missed, or to `null` when rejecting a proposal. Omit fields that have yet to be reviewed. Run `python -m benchmarks.runner score <reviewed-run.json> --review` to recompute metrics and coverage.
- To measure cold start, stop the relevant runtimes, time from process launch through the first successful synthetic check, and repeat with the same method. For the hybrid configuration, start both and stop timing when both checks return. Feed the measured milliseconds to the runner with repeated `--cold-ms` arguments. Warm timing excludes two warm-up checks by default and reports median and nearest-rank p95 separately. `--resources` samples system-wide RAM and NVIDIA device VRAM after the engines are loaded. Record an idle reading for context, and keep background GPU load consistent.
- For offline verification, run with the machine disconnected and inspect outbound attempts by the Python, Java, and inference processes using Windows Firewall logging or equivalent process-aware monitoring. Review runtime logs before using any confidential text. Application history, private mode, and the desktop UI belong to later phases.

The [initial development report](benchmarks/reports/2026-12-01-initial.md) records the first laptop measurements. The [Qwen comparison](benchmarks/reports/2026-12-01-qwen35-comparison.md) tests the original and modified 4B builds on matching development cases. The [full development benchmark](benchmarks/reports/2026-12-01-qwen35-hybrid.md) compares standalone and hybrid configurations on all 180 cases. The [held-out benchmark](benchmarks/reports/2026-12-01-phase1-heldout.md) compares the frozen finalists on the 60 test cases with the corrected grouped-edit scorer. Use the [results template](benchmarks/reports/results-template.md) for the full configuration matrix and decision. Keep test data out of prompt tuning and use the same held-out cases for the frozen candidate configurations. Select the pipeline after comparing actual held-out results and reviewing false positives, meaning changes and explanations.

The [Phase 2 correction policy](benchmarks/reports/2026-12-01-phase1-heldout.md#correction-policy-for-phase-2) records the decisions from the disagreement review.

## Try the Phase 2 core

With LanguageTool running on port `18081`, pass text on standard input. The CLI returns JSON with the unchanged preview, suggested edits and their sources, conflicts, and engine status. It reads UTF-8 text and uses the existing local engines.

```powershell
'I have a updated estimate. Open settings.json on July 9, 2025.' | python -m grammar_checker
```

To request Qwen suggestions, start the original 4B model on port `18123` with the alias `qwen35-4b-original`, then supply its URL and alias. Use the same session key setup described above if the server requires authentication.

```powershell
'I have a updated estimate.' | python -m grammar_checker `
    --llm http://127.0.0.1:18123 --model qwen35-4b-original
```

The Python API returns a `Check` object. Call `apply_selected` with the IDs from that same result to preview explicitly accepted changes. IDs are local to one check. The API rejects conflicting selections and keeps the original text. Protection covers recognizable code, links, filenames, identifiers, dates, numbers, units, and emoji. Free-form meaning still requires review. Qwen can miss or fail to report ambiguity.

`automatic_eligible` records whether an edit matches the candidate rule set. The CLI and core leave the preview unchanged. Run the fresh policy fixtures against the local LanguageTool server with `python -m benchmarks.policy_validation`.

LanguageTool 6.6 produced the expected eligible correction on 9 of 10 positive fixtures and proposed zero automatic changes on 20 negative fixtures. The missed case was `rember` → `remember`. All 30 actual previews stayed unchanged. Live CLI smoke tests passed with LanguageTool alone and with both engines. This small suite establishes initial coverage for the candidate rules. Automatic correction stays disabled.

## Run the local API

Install the API dependencies with `python -m pip install -r requirements-api.txt`. Start LanguageTool as described above, then start the API from PowerShell. Generate a new API token for each session and give it to the trusted local client through `GRAMMAR_API_TOKEN`.

```powershell
$env:GRAMMAR_API_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
python -m grammar_checker.api
```

The default address is `http://127.0.0.1:18765`. Use `--port` to change the port. To make Qwen available, start its local runtime and launch the API with `--llm http://127.0.0.1:18123 --model qwen35-4b-original`. `LM_API_TOKEN` authenticates the API to Qwen when needed. Clients authenticate to the grammar API with `Authorization: Bearer <GRAMMAR_API_TOKEN>`.

| Endpoint | Behavior |
| --- | --- |
| `GET /health` | Reports that the API is running and whether Qwen is configured. |
| `POST /check` | Accepts JSON with `text` and optional `include_qwen` (defaults to `false`). Returns the unchanged preview, suggestions with IDs, per-engine status, a signed `receipt`, and its Unix `expires_at` time. The text limit is 12,000 characters. |
| `POST /apply` | Accepts JSON with the `receipt` and `suggestion_ids` selected by the user. Returns the preview produced by applying those suggestions. An empty selection preserves the original. Discard the receipt when the input changes. Invalid or expired receipts return HTTP 409. Invalid selections return HTTP 422. |

For a synthetic PowerShell check, use the same API token in the client terminal:

```powershell
$apiHeaders = @{ Authorization = "Bearer $env:GRAMMAR_API_TOKEN" }
$review = Invoke-RestMethod http://127.0.0.1:18765/check -Method Post -Headers $apiHeaders `
    -ContentType 'application/json' -Body (@{ text = 'I have a updated estimate.' } | ConvertTo-Json)
$review.review.suggestions
# After explicitly choosing suggestion 1 on this review
Invoke-RestMethod http://127.0.0.1:18765/apply -Method Post -Headers $apiHeaders `
    -ContentType 'application/json' -Body (@{ receipt = $review.receipt; suggestion_ids = @(1) } | ConvertTo-Json)
```

Receipts expire after ten minutes and a restart invalidates them. A receipt contains the checked text in encoded form, so handle it like the original text. Keep receipts and tokens out of URLs and logs. The service keeps no server-side review cache and disables access logging. Individual engine failures appear in the review's `engines` records so the client can still show available findings.

## Run the desktop review screen

Create a virtual environment with `python -m venv .venv` if needed, then install the API and desktop requirements from the project directory:

```powershell
& '.venv/Scripts/python.exe' -m pip install -r requirements-api.txt -r requirements-desktop.txt
```

Double-click [Launch Grammar Checker.cmd](<Launch Grammar Checker.cmd>) in the project folder. It starts LanguageTool, Qwen, and the API on free loopback ports. The launcher creates a fresh session token, shows startup progress, and opens the review window when the API is ready. Closing the window stops the processes from that session.

**Include Qwen suggestions** starts checked. Untick it to use LanguageTool for checks. The desktop remembers that choice across launches, and you can tick it again whenever Qwen is available. A normal launch keeps the model ready so this toggle can take effect on the next check. To skip loading the model for an entire session, use this PowerShell command:

```powershell
& '.\Launch Grammar Checker.cmd' --without-qwen
```

The launcher uses `.runtimes/models/Qwen3.5-4B-Q8_0.gguf` and the installed LM Studio CUDA12 backend `2.67.0`. If Qwen cannot start, a normal launch opens with LanguageTool and shows a notice. The `--with-qwen` flag is still available for a session that requires Qwen to start successfully.

### Manual startup

For a manual session, start LanguageTool as described above. The following PowerShell session starts the API with a fresh token, opens the desktop window, and stops that API process when you close the window:

```powershell
$grammarPython = (Resolve-Path '.venv/Scripts/python.exe').Path
$env:GRAMMAR_API_TOKEN = & $grammarPython -c "import secrets; print(secrets.token_urlsafe(32))"
$grammarApi = Start-Process -FilePath $grammarPython -ArgumentList '-m', 'grammar_checker.api' `
    -WorkingDirectory (Get-Location).Path -WindowStyle Hidden -PassThru
try {
    & $grammarPython -m grammar_checker.desktop
} finally {
    if (-not $grammarApi.HasExited) { Stop-Process -Id $grammarApi.Id }
}
```

If an API is already running, use `python -m grammar_checker.desktop` with its `GRAMMAR_API_TOKEN` and matching `--port`. Start the API with the Qwen options above to enable the desktop's optional Qwen checkbox. Use **Reconnect** if you open the desktop before the API is ready.

Press **Check text** or **Ctrl+Enter**, inspect each suggestion beside its original wording, and use **Show in text** to find the occurrence in the editor. Select the edits you want and click **Apply selected**. Conflicting edits require choosing one. Use **Copy preview** to copy the result, or **Reset** to return the preview to the original. Editing the original clears any previous review and discards in-flight results.
