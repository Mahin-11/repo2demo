# repo2demo

[![Tests](https://github.com/Mahin-11/repo2demo/actions/workflows/ci.yml/badge.svg)](https://github.com/Mahin-11/repo2demo/actions/workflows/ci.yml)

Turn a public GitHub URL into a video of the project actually running, with captions tied to captured output.

**Status: experimental.** This agent runs real code in Docker, retains evidence and failures, and refuses unsupported caption claims. Benchmark results are generated in [EVAL.md](EVAL.md); unmeasured results are never advertised as successes.

![A real Click styling example recorded by repo2demo](assets/click-demo.gif)

A real Click API call, source-installed and recorded in the offline sandbox. The GIF is a narrow styling example; it does not demonstrate all of Click.

## One command, any public repo URL

```sh
repo2demo https://github.com/owner/repo --out /Volumes/Untitled/repo2demo/demos/example
```

Success is not guaranteed for arbitrary repositories. Output: `demo.mp4` (1920×1080), `social.mp4` (1080×1080), `demo.gif` (10-second excerpt near the end of the recording), and `result.json`. Large intermediates, source snapshots, timing data, and evidence live under the external data root. `--force` reruns stages; otherwise matching successful stages can be reused. `--sha` pins a commit. The default hard deadline is ten minutes across the complete pipeline.

## How it works

```mermaid
flowchart LR
    URL[Public GitHub URL] --> Ingest[Shallow clone and inspect text]
    Ingest --> Plan[Local LLM / constrained JSON plan]
    Plan --> Sandbox[Non-root Docker sandbox]
    Sandbox -->|failure + scrubbed error| Repair[Repair: max 3 total attempts]
    Repair --> Plan
    Sandbox --> Capture[Timestamped terminal / Playwright captures]
    Capture --> Captions[Extractive captions + evidence IDs]
    Captions --> Verify[Separate verifier + exact-quote checks]
    Verify -->|reject| Captions
    Verify --> Compose[FFmpeg MP4 + square MP4 + GIF]
```

Each attempt and failure category is retained. Execution must exit successfully and produce visible captured output; `--help` or `--version` alone does not qualify. Model-predicted output strings are advisory checks retained in the result. A mismatch is labeled on the video. Benchmark success additionally requires an explicit functional frame review bound to the source SHA and MP4 hash. Local generation is constrained to the JSON schema. For installable root Python packages, the executor enforces a local source install and checks its recorded origin. The original model proposal and actual install commands are retained. The planner receives actual README code examples and small source examples; rejected candidates and errors are retained for repair. Raw Python library examples run in CPython expression-display mode inside the container. Captions select actual output quotes and cite exact evidence lines. A separate call to the same local model verifies them alongside deterministic checks. Grounded means visible in the recording; it does not certify statements printed by a repository. Static title/outro cards identify the source; they do not invent performance claims. Real-time terminal timing is preserved; final-frame holds and sampled browser capture are labeled.

## Setup

Python 3.11, Docker engine/CLI, and an external data directory are required. On Apple Silicon, use the local MLX extra and an ungated Apache-2.0 Qwen3 instruct model. No login or paid API is needed. The setup helper downloads a SHA-pinned model directly to the external drive.

```sh
git clone https://github.com/Mahin-11/repo2demo.git
cd repo2demo
export REPO2DEMO_DATA=/Volumes/Untitled/repo2demo
export PIP_CACHE_DIR="$REPO2DEMO_DATA/cache/pip-host"
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install -c env/runtime-constraints.txt -e '.[local,test]'
python scripts/setup_model.py
# Minimal CLI/library runtime (pinned by digest in execute.py):
docker pull python:3.11.14-slim-bookworm@sha256:65a93d69fa75478d554f4ad27c85c1e69fa184956261b4301ebaf6dbb0a3543d
# Optional browser tooling; requires adequate disk headroom:
docker build -t repo2demo-tools:0.1 docker
pytest -q
repo2demo https://github.com/owner/repo --out /Volumes/Untitled/repo2demo/demos/example
```

`REPO2DEMO_DATA` changes the data root (default `/Volumes/Untitled/repo2demo`). `REPO2DEMO_MODEL` can point to a compatible local MLX model. On this development Mac, model weights and run data live on the external drive while runtime libraries use the internal SSD; see [ENV.md](ENV.md).

Optional API backends are explicit: `--backend openai` uses an existing `OPENAI_API_KEY`, and `--backend anthropic` uses an existing `ANTHROPIC_API_KEY`. Base URLs and model names can be configured with the corresponding `*_BASE_URL` and `REPO2DEMO_API_MODEL`. Keys are read in memory and never sent into the sandbox. These optional adapters are not exercised in the no-key local evaluation. Use `--force` after changing an API endpoint or API model.

## Safe core-library example

The orchestration CLI needs Docker and a local model. Its validation and redaction components can also be demonstrated in a plain container without nested Docker:

```python
from pydantic import ValidationError
from repo2demo.models import Plan
from repo2demo.security import scrub

plan = Plan(
    project_type="CLI",
    install=[],
    demos=[{"command": "python -c 'print(2 + 2)'", "expected": "4", "success_contains": ["4"]}],
    story="Validate a structured demo plan",
)
print(plan.project_type)
print(scrub("gh" + "p_" + "x" * 36))
try:
    Plan.model_validate(plan.model_dump() | {"requires_gpu": True})
except ValidationError:
    print("GPU-required plan refused")
```

This demonstrates core components; it is not a recursive run of the full agent.

## Safety model

- Cloned target-repository code is never executed or imported on the host. Text inspection and cloning occur on the host; installation and execution occur in containers.
- UID 1000, two CPUs, 1536 MB memory/no extra swap, 128 tasks (256 for browser capture), capabilities dropped, no new privileges, read-only root filesystem, bounded temporary storage, and a wall-clock deadline.
- Exactly one host mount: that attempt's external sandbox output folder. No Docker socket, home directory, SSH agent, host credentials, or host environment variables are forwarded.
- Dependency install has internet. The demo and browser steps use `--network none`. HTTP-client examples may use a visibly labeled localhost input fixture. The browser is in the same container as the app; no published ports are needed.
- Logs and terminal recordings are scrubbed before saving, including tokens split across output chunks. Browser DOM text and inputs are scrubbed before sampled screenshots; images/canvas/iframes and CSS backgrounds are hidden. Raw browser video is never persisted.
- Mandatory credentials, paid APIs, and GPUs are clean failures. No repo-supplied Dockerfile is built unchecked: its safe installation intent may be mapped into the trusted tooling image. Dockerfiles that need root/system privileges are not supported.
- All large artifacts belong under the external data root. The default reserve is 8 GB on the host filesystem; `REPO2DEMO_DISK_GUARD=data` checks the external data filesystem instead. The default policy requires 10 GB host headroom before loading the browser image.

Containers are a practical isolation boundary, not a proof against kernel/engine vulnerabilities. Dependency installation still has network access, so only public source data is made available inside the mount. Secret matching is heuristic; visual media is hidden rather than claimed to be perfectly OCR-scrubbed. The default workflow does not enable voiceover.

## Evaluation

The 20-repository list, licenses, stars at selection, exact SHAs, and 15/5 split were frozen before implementation in [eval/repos.yaml](eval/repos.yaml). The five held-out repos must not guide prompt or code changes. The final model, runtime, review protocol and code freeze are recorded in [eval/final-config.json](eval/final-config.json). Exploratory model trials are separate from the final cohort. Frame review judgments are by an agent and are labeled as such, not attributed to a human. Reviews identify each MP4 by hash and distinguish successful demos from rejected diagnostic recordings; diagnostics never add benchmark successes.

```sh
repo2demo-eval --split tuning
# Commit the frozen implementation before this command:
repo2demo-eval --split held-out
repo2demo-eval --report-only
```

<!-- measured-results -->

| Split | Repositories | Videos produced | Reviewed functional successes | Success rate | Failures |
|---|---:|---:|---:|---:|---|
| tuning | 15 | 6 | 5 | 33.3% | unclear: 5; install error: 1; caption grounding rejected: 1; functional review rejected: 1; timeout: 2 |
| held-out | 5 | 1 | 1 | 20.0% | unclear: 3; timeout: 1 |

The tuning cohort contains one affected HTTPie replay after a localhost-fixture repair; the other fourteen cases retain the preceding implementation. Model and prompts were unchanged. All five held-out cases use the same clean freeze. Exact case-to-commit provenance is in [eval/tuning-run.json](eval/tuning-run.json).

Generated from all 20 selected cases, with failed clones counted as failures and every produced benchmark MP4 reviewed by the agent. These are narrow demonstrations, not whole-product certification; five held-out repos are too few for a general reliability claim. See [EVAL.md](EVAL.md) for attempts, time, failure categories and caption checks, [eval/REVIEWS.md](eval/REVIEWS.md) for judgments, and [eval/heldout-freeze.json](eval/heldout-freeze.json) for the pre-test commit.

## Limitations and roadmap

This is a research prototype. Linux ARM64, offline execution, missing system packages, source-version metadata, and local-model planning can all prevent a run. A library snippet demonstrates only that snippet. Local-model repairs can repeat invalid syntax or incorrect assertions; a functioning call can therefore be rejected. Short outputs can produce repetitive captions. Browser output is sampled at up to 2 fps with media hidden; it is not a full-fidelity screen recording. Native devcontainers, root installs, GPU programs, interactive TUI controls, and arbitrary notebooks are not generally supported. Voiceover is off and currently unimplemented. The agent does not bypass authentication or invent an evaluation result.

Next: better planning and repair, richer demonstrations, smaller browser tooling, broader language support, visual OCR redaction, and independent human evaluation.

MIT licensed. Design decisions: [DECISIONS.md](DECISIONS.md).
