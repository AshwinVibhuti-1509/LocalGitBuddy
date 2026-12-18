# LocalGitBuddy

**Private release candidate · 1.0.0rc1 · Read-only Git intelligence**

LocalGitBuddy analyzes the Git index, generates ranked Conventional Commit suggestions with local Ollama, and combines deterministic Python/C++ pattern checks with structured AI review. Static review and change summaries need no model or network service. The CLI never commits, stages, pushes, executes reviewed source, or executes generated commands.

This candidate is prepared for independent engineering review, not public release. Native Windows and actual Qwen inference are pending. See the release evidence in `audit/LGB-M04-M05/`.

## Install and prerequisites

- Python 3.13 or newer. Linux Python 3.13 was exercised; Python 3.14 and Windows are target platforms pending native/hosted verification.
- Git on PATH (tested with Git 2.47.3).
- For AI modes only: an already-installed local Ollama server listening at `127.0.0.1:11434`, a compatible installed local model, and cloud features disabled in the running server. No model is downloaded automatically. The client environment alone cannot prove server configuration.

From the release ZIP, install the provided wheel into your own selected environment (no runtime dependencies; no index access):

```console
python -m pip install --no-index --no-deps release_artifacts/localgitbuddy-1.0.0rc1-py3-none-any.whl
gitbuddy --help
```

Both Windows CMD and Linux terminals support the same `gitbuddy` commands. To use the source without installation, from the extracted source directory `python -m localgitbuddy.cli --help` checks the entry point. Use the installed CLI from a local Git working tree; the tool does not stage your changes. If creating an isolated environment yourself, use `python -m venv .venv`; activation is `.venv\Scripts\activate.bat` on CMD or `source .venv/bin/activate` on Linux. Native acceptance uses its own temporary environment, not yours.

## Quick start

Once you have staged the intended changes yourself, run:

```console
gitbuddy summary
gitbuddy review --mode static
gitbuddy commit --structured --model qwen3.5:9b
gitbuddy review --mode hybrid --model qwen3.5:9b
gitbuddy review --mode ai --model qwen3.5:9b
gitbuddy review --mode hybrid --format json --model qwen3.5:9b
gitbuddy commit --format json --model qwen3.5:9b
gitbuddy summary --format json
```

**Recommended:** structured commit suggestions and hybrid review. `--mode static` is completely model-free. `--mode ai` runs only structured AI analysis. Plain `commit` and `review` remain the legacy contracts: exactly three conventional messages or a list of potential findings. The global and subcommand model flags are both supported; subcommand wins. The legacy default is `codellama`; specify your installed model explicitly. JSON output selects the enhanced interface (hybrid by default for review).

Illustrative structured suggestion (not actual model evidence):

```text
1. fix(parser): Handle missing input
   Rationale: The staged change checks for missing input.
   Model-reported suitability: high (not calibrated)
```

Illustrative abbreviated JSON fields from a hybrid review (real reports also include summary, components, warnings and grouped observations):

```json
{"schema_version": 2, "mode": "hybrid", "status": "incomplete", "components": {"static": {"status": "complete"}, "ai": {"status": "unavailable"}}}
```

The incomplete status preserves available static findings; it is not a clean review. Enhanced findings carry source, verification status and verified added-line locations where possible. Model claims are unverified even when locations are valid. Model-reported suitability is not a probability.

## Architecture

```text
CLI -> read-only Git diff -> staged index blob verification (enhanced)
         |                        |
         +-> credential screening +-> static Python AST / C++ lexical checks
                     |                         |
                     +-> local HTTP -> Ollama  |
                                 |             |
                             schema checks     |
                                 +------> grouped findings -> text / JSON
```

Legacy commands use the validated diff only. Enhanced commands verify Git object IDs and patch transformations before reading staged source. No working-tree source substitutes for index contents. Review is not a full compiler, data-flow analyzer or security audit. Python patterns cover literal zero divisors, mutable defaults, bare except, direct eval/exec names and statements after return. C/C++ checks are lexical (selected buffer-call tokens and integer zero divisors); comments and literals are masked where feasible. Other languages may be summarized or submitted to AI but are not statically analyzed.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Completed successfully, no potential findings, or no-op/help |
| 1 | Completed review with potential findings (not necessarily confirmed bugs) |
| 2 | Invalid CLI usage |
| 3 | Operational failure or incomplete analysis |
| 130 | User interruption |

## Privacy and limits

Only direct IPv4 loopback HTTP is used by AI workflows. No cloud APIs, telemetry, persistent raw prompts, or automatic model downloads. Confirm server-local configuration before inference; a local endpoint alone is not proof of local inference. Screening uses selected credential patterns on the complete outgoing patch including hunk headers, added/removed/context lines; enhanced modes also scan new staged blobs. Recognized indicators block inference. Static findings remain available in hybrid mode. Screening is heuristic: unknown formats, obfuscated secrets and credentials outside legacy patch context can be missed. Never stage sensitive material merely to test the tool.

Limits: 256 KiB accepted patch, 64 files, 512 KiB per blob and 2 MiB aggregate unique blobs (enhanced), 30 s per Git subprocess, 120 s socket timeout and 4 MiB HTTP body. Capture limits are not total process-memory bounds; socket timeout is not total wall-clock deadline. Unsupported binary patches, unresolved conflicts and invalid UTF-8 fail closed. Git attributes/configuration may affect patch presentation. Multiple Git commands are not an atomic snapshot; avoid concurrent index modifications. Unusual or hostile repositories are not sandboxed. No guarantee of code correctness, semantic model accuracy or complete secret detection.

## Evaluation and development

From the extracted source root (Python and Git available):

```console
python -m unittest discover -s tests -v
python -m compileall -q localgitbuddy tests scripts setup.py
python scripts/evaluate.py
python scripts/check_package.py
python scripts/final_acceptance.py
```

The offline evaluator uses original synthetic fixtures, real temporary Git repositories and ephemeral loopback servers. Exact rule/line matching measures deterministic fixture precision/recall/F1, not real-world accuracy. Structural fixture acceptance/rejection is separate from model semantic usefulness. See `evaluation/SEMANTIC_RUBRIC.md`. Performance workloads report actual local times. Build checks require an offline setuptools backend (tested 82.0.1) and Python venv/ensurepip support. No index fetch is attempted by the acceptance scripts. The release ZIP includes the wheel and sdist; rebuilding may produce different archive hashes due to build metadata. Source fingerprints identify this candidate.

## Troubleshooting

| Symptom | Action |
|---|---|
| Git or repository unavailable | Ensure Git is on PATH and run inside an ordinary local working tree. |
| No staged changes | Stage intended changes manually, then retry. |
| Unresolved conflicts or binary/oversized patch | Resolve conflicts manually or inspect unsupported changes separately; no automatic changes are made. |
| Model unavailable / timeout | Verify the running local server and installed model. Use static mode meanwhile. |
| Model response fails validation | Record the finding; do not weaken schemas or assume the review was clean. |
| Potential credential detected | Inspect your staged data privately; do not bypass the guard. |
| Hybrid incomplete | Review the component status; available findings are not proof that missing checks passed. |
| Build backend unavailable | Use the supplied wheel for normal use; release verification requires the local build prerequisite and reports missing checks. |

## Final acceptance and licensing

Follow `audit/LGB-M04-M05/OWNER_ACCEPTANCE_GUIDE.md` for one consolidated Windows CMD procedure. Offline execution never requests real inference. The explicitly authorized live path uses synthetic repos and at most four generation requests, with no retry or model substitution. It reports structural outcomes and unverified heuristic observations. The optional evaluator has a separate two-request budget; not required for final owner acceptance.

License selection and authorization remain with the owner. No license is granted by this candidate, no public repository has been created, and no final 1.0.0 release is claimed.
