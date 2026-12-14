# Evaluation

Generated from retained result files by `repo2demo-eval --suite product --report-only`. Missing runs are not successes. Rates remain provisional until every selected case completes and every produced video receives a manual frame-review verdict.

## Current product cohort

Regression rows retain the latest reviewed outcomes across recorded tuning revisions; they are not a frozen single-revision estimate. The original twenty observed repositories are regression inputs. The five fresh held-out repositories were selected separately before this round of tuning; the original held-out cases are no longer fresh tests. Product results require the functional-execution-v2 protocol, a passing in-pipeline functionality check, and a separate manual frame review bound to the source URL, full SHA and MP4 hash. Reviews are by the agent unless explicitly attributed otherwise; they are not independent human annotations.

| Cohort | Completed / selected | Videos produced | Reviewed successes | Rate (completed) | Awaiting review | Final |
|---|---:|---:|---:|---:|---:|---|
| Regression (previously observed) | 20 / 20 | 6 | 6 | 30.0% | 0 | True |
| Fresh held-out | 0 / 5 | 0 | 0 | not measured | 0 | False |

### Failure breakdown

| Cohort | Failures |
|---|---|
| Regression (previously observed) | unclear: 9; no functional demonstration: 1; timeout: 4 |
| Fresh held-out | not measured |

### Per-repository outcomes

| Repository | Cohort | Video | Pipeline functional gate | Reviewed success | Attempts | Seconds | Failure | Caption pass rate |
|---|---|---|---|---|---:|---:|---|---:|
| psf/black | Regression (previously observed) | False | not reached / missing | False | 3 | 369.6 | unclear | not measured |
| Textualize/rich | Regression (previously observed) | True | pass | True | 1 | 231.1 | — | 100.0% |
| pallets/click | Regression (previously observed) | False | not reached / missing | False | 3 | 253.5 | unclear | not measured |
| fastapi/typer | Regression (previously observed) | True | pass | True | 1 | 203.8 | — | 100.0% |
| httpie/cli | Regression (previously observed) | False | not reached / missing | False | 3 | 351.4 | unclear | not measured |
| astral-sh/ruff | Regression (previously observed) | False | not reached / missing | False | 3 | 129.2 | unclear | not measured |
| psf/requests | Regression (previously observed) | False | not reached / missing | False | 3 | 212.4 | unclear | not measured |
| more-itertools/more-itertools | Regression (previously observed) | True | pass | True | 1 | 196.5 | — | 100.0% |
| pydantic/pydantic | Regression (previously observed) | True | pass | True | 1 | 252.4 | — | 100.0% |
| jmespath/jmespath.py | Regression (previously observed) | False | not reached / missing | False | 3 | 217.3 | unclear | not measured |
| pallets/flask | Regression (previously observed) | False | rejected | False | 3 | 319.3 | no functional demonstration | not measured |
| bottlepy/bottle | Regression (previously observed) | False | not reached / missing | False | 2 | 600.2 | timeout | not measured |
| streamlit/streamlit | Regression (previously observed) | False | not reached / missing | False | 0 | 132.5 | timeout | not measured |
| Textualize/textual | Regression (previously observed) | False | not reached / missing | False | 1 | 600.1 | timeout | not measured |
| chmln/sd | Regression (previously observed) | False | not reached / missing | False | 3 | 261.0 | unclear | not measured |
| python-humanize/humanize | Regression (previously observed) | True | pass | True | 1 | 131.5 | — | 100.0% |
| un33k/python-slugify | Regression (previously observed) | True | pass | True | 1 | 123.1 | — | 100.0% |
| lepture/mistune | Regression (previously observed) | False | not reached / missing | False | 3 | 600.1 | timeout | not measured |
| fastapi/fastapi | Regression (previously observed) | False | rejected | False | 3 | 567.2 | unclear | not measured |
| gradio-app/gradio | Regression (previously observed) | False | not reached / missing | False | 3 | 582.7 | unclear | not measured |

## Protocol and provenance

Execution installs the pinned source in a bounded non-root container. In-run deterministic functionality checks reject obvious import-only, literal-status, object-repr and help/version demonstrations; a separate evidence-citing skeptic checks actual code, commands and output before composition. Captions receive their own exact-quote checks and separate verifier. These gates are safeguards, not proof that an entire project works. A successful snippet demonstrates only its recorded behavior.

- Selection: [regression manifest](eval/product-regression.json) and [fresh held-out manifest](eval/product-heldout.json).
- Fresh test freeze: [code, model and runtime identity](eval/product-heldout-freeze.json), created before the first fresh source execution.
- Manual review records: [product-reviews.json](eval/product-reviews.json). Unreviewed or rejected videos never add successes.
- Full current records: [product-results.json](eval/product-results.json). Commands, attempts, functionality checks, caption decisions and retained evidence paths remain inspectable.

Model output predictions are advisory and mismatches remain labeled. Failed clones count as completed failures with checked_out_sha=null; a requested SHA is not misrepresented as a completed checkout. Browser captures are sampled and media is hidden for redaction safety. Hardware, dependency availability, offline execution and the local model affect outcomes. The fresh test sample is small and does not establish universal reliability.

## Historical baseline

The original v0.1 evaluation is preserved unchanged under [eval/baseline-v0.1](eval/baseline-v0.1/EVAL.md). Its held-out result was 1/5 (20%). Those cases are now observed regressions and are never presented as fresh held-out evidence for the new code. Run `repo2demo-eval --suite baseline --report-only` to inspect the preserved summary; historical tests cannot be executed through that suite.
