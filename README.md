<h1 align="center">repo2demo</h1>

<p align="center"><strong>Turn source code into a demo grounded in what actually ran.</strong></p>

<p align="center">
  <a href="https://github.com/Mahin-11/repo2demo/actions/workflows/ci.yml"><img alt="Tests" src="https://github.com/Mahin-11/repo2demo/actions/workflows/ci.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-36CDBB?style=flat-square"></a>
  <img alt="Python 3.11 and newer" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&amp;logo=python&amp;logoColor=white">
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#what-you-get">Outputs</a> ·
  <a href="#how-it-works">Workflow</a> ·
  <a href="#supported-workloads">Support</a> ·
  <a href="#evaluation">Evaluation</a> ·
  <a href="#documentation">Documentation</a>
</p>

<p align="center"><img src="assets/repo2demo-banner.svg" alt="A public repository passes through an isolated run to produce a recorded demo and evidence." width="1280"></p>

> **Product validation is in progress.** The current acceptance results and supported workloads are documented below; the previous baseline is retained for comparison.

Provide a public GitHub URL. repo2demo inspects the source, plans a demonstration, runs it in Docker, checks the recorded behavior, and composes captioned video with inspectable evidence.

### A real recording

![A real Click styling call recorded inside the offline sandbox](assets/click-demo.gif)

A real styling API call from pinned Click source, installed and recorded offline.

## Quick start

Local setup requires **Apple Silicon macOS**, **Python 3.11+**, a running **Docker engine**, and space for model weights, images, dependencies, and recordings. API alternatives are below.

**1. Install**

```sh
git clone https://github.com/Mahin-11/repo2demo.git
cd repo2demo
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install -c env/runtime-constraints.txt -e '.[local]'
```

**2. Prepare and check the runtime**

```sh
repo2demo setup
repo2demo doctor
```

Setup prepares packaged, trusted runtime images and the pinned ungated model outside each repository's execution budget. Doctor inspects prerequisites without downloads, inference, or repository execution.

**3. Make a demo**

```sh
repo2demo https://github.com/pallets/click
```

The CLI prints artifact/evidence paths or exits nonzero with a failure category and next step.

## What you get

| Artifact | Contents |
|---|---|
| `demo.mp4` | 1920 × 1080 title card, real recording, cited captions, and source outro |
| `social.mp4` | 1080 × 1080 version |
| `demo.gif` | Ten-second excerpt near the recorded result |
| `result.json` | Source SHA, attempts, timings, checks, artifact paths, and evidence location |

Terminal timing is preserved. Browser capture is sampled at up to 2 fps. Final-frame holds and prediction mismatches are labeled.

| Option | Purpose |
|---|---|
| `--out PATH` | Choose the final output directory |
| `--sha SHA` | Pin a full source commit |
| `--force` | Redo cached stages |
| `--timeout SECONDS` | Set the complete-run deadline; default 600, maximum 3600 |
| `--backend local\|openai\|anthropic` | Select the model backend |

## How it works

```mermaid
flowchart LR
    Repo[Public GitHub URL] --> Inspect[Clone and inspect text]
    Inspect --> Plan[Structured demo plan]
    Plan --> Run[Non-root Docker run]
    Run --> Record[Terminal or Playwright recording]
    Record --> Check[Functional evidence check]
    Run -->|failure| Repair[Repair: max 3 attempts]
    Check -->|reject| Repair
    Repair --> Plan
    Check --> Captions[Exact output quotes + evidence IDs]
    Captions --> Verify[Separate caption verifier]
    Verify -->|reject| Captions
    Verify --> Render[MP4 + square MP4 + GIF]
```

Installation, visible output, and zero exit are checked before rendering. Guards and a separate skeptic reject import-only, literal-status, object-representation, and help-only recordings. Captions receive exact-quote checks and a separate verifier; cards identify the source.

## Supported workloads

Targets: **Python libraries, Python CLIs, and small CPU web apps**. Trusted Linux images include C/C++ build tools for native Python dependencies. Packages must support the container's Python version and architecture.

Projects needing private assets, mandatory credentials, paid services, or GPUs receive a recorded failure. Arbitrary Rust/Cargo builds, general cross-language installations, interactive TUIs, and arbitrary notebooks are outside the supported workflow. Repo-supplied Dockerfiles can inform planning; unchecked target Dockerfiles are never built.

A library snippet establishes its recorded behavior. Containers and model checks do not certify an entire project.

## Safety boundaries

- **Target code stays in Docker.** The host inspects text, orchestrates runs, and renders sanitized evidence.
- **One output mount.** Non-root user, dropped capabilities, no new privileges, read-only root; no host home, Docker socket, SSH agent, or host credentials.
- **Bounded resources.** Two CPUs; installation uses 3 GiB memory and 2 GiB executable temporary storage. Demo execution uses 1536 MiB memory and 128 MiB non-executable temporary storage, with process and wall-clock limits.
- **Offline demos.** Installation can access dependencies; demos use `--network none`. Browser/server share a container. HTTP examples may use a labeled localhost input fixture.
- **Sanitized evidence.** Logs and timing data are scrubbed before saving. Browser text/inputs are sanitized before screenshots; media/CSS backgrounds are hidden. Matching is heuristic; containers are not a security proof.

## Evaluation

The current product regression and fresh held-out runs are being completed. Final rates will be regenerated from retained results and reviewed recordings before publication.

The original twenty observed repositories are regressions. Five selected repositories form the fresh held-out cohort; code, prompts, model, runtime, and selection are frozen before execution.

Success requires the functional check **and** a frame-review verdict bound to the source URL, SHA, and MP4 hash. Unreviewed videos never count. Agent reviews are labeled, not independent human annotations.

Methodology and outcomes: [EVAL.md](EVAL.md). The [original v0.1 baseline](eval/baseline-v0.1/EVAL.md) remains preserved; its old held-out cases are now observed regressions. Small cohorts do not establish universal reliability.

## Configuration

<details>
<summary><strong>Local model, API backends, storage, and caching</strong></summary>

Setup uses pinned Apache-2.0 **Qwen3.5 4B** MLX weights without gated access or paid APIs. `REPO2DEMO_MODEL` selects an installed compatible model. `setup --cli-only` and `doctor --cli-only` omit browser tooling.

Optional providers require an existing `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` in the environment:

```sh
repo2demo setup --backend openai
repo2demo doctor --backend openai
repo2demo https://github.com/pallets/click --backend openai
```

`--backend anthropic` selects Anthropic. `OPENAI_BASE_URL` / `ANTHROPIC_BASE_URL` select endpoints; `REPO2DEMO_API_MODEL` selects the API model. Adapters are unit-tested, not exercised by the local evaluation. Keys stay outside containers.

`REPO2DEMO_DATA` selects storage. Defaults: `/Volumes/Untitled/repo2demo` when mounted; otherwise `XDG_DATA_HOME/repo2demo` or `~/.local/share/repo2demo`. Models, dependencies, intermediates, and recordings stay there; `--out` relocates final media.

The disk guard reserves 8 GB on the host; `REPO2DEMO_DISK_GUARD=data` selects the data filesystem. This is a free-space reserve, not a folder quota. `REPO2DEMO_KEEP_MODEL_WARM` controls worker reuse.

Matching stages are cached; `--force` reruns them. Prior attempts remain retained. Versions and runtime policy: [ENV.md](ENV.md).

</details>

## Roadmap

- Add Rust and Node runtimes with pinned source installation.
- Expand fresh tests and independent human video reviews.
- Improve capture for dynamic browser interfaces.

## Documentation

| Resource | Details |
|---|---|
| [Evaluation](EVAL.md) | Current cohorts, outcomes, and methodology |
| [Environment](ENV.md) | Model revision, versions, and runtime settings |
| [Decisions](DECISIONS.md) | Design choices and failure diagnoses |
| [Core components](examples/core_components.py) | Validation and redaction example; no recursive Docker agent |
| [Dogfooding](demos/README.md) | Local-project outcomes and retained evidence |
| [License](LICENSE) | MIT |
