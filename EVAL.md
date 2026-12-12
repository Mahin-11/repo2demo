# Evaluation

Generated from result.json files by `repo2demo-eval --report-only`. No missing run counts as a success.

Success requires execution with literal output assertions, verified extractive captions, and a fully decoded MP4. Frame review is reported separately.

| Split | Completed / selected | Successes | Success rate (completed) | Failures |
|---|---:|---:|---:|---|
| tuning | 8 / 15 | 2 | 25.0% | {'unclear': 6} |
| held-out | 0 / 5 | 0 | not measured | none observed |

A rate is a full-set result only when completed equals selected. Held-out prompts/code must be frozen before running the held-out split.

| Repository | Split | Success | Attempts | Seconds | Failure | Caption pass rate |
|---|---|---|---:|---:|---|---:|
| psf/black | tuning | False | 3 | 256.3 | unclear | n/a |
| Textualize/rich | tuning | False | 3 | 384.8 | unclear | n/a |
| pallets/click | tuning | True | 1 | 134.3 | — | 100.0% |
| fastapi/typer | tuning | False | 3 | 359.3 | unclear | n/a |
| httpie/cli | tuning | False | 3 | 196.0 | unclear | n/a |
| astral-sh/ruff | tuning | False | 3 | 349.8 | unclear | n/a |
| psf/requests | tuning | False | 3 | 315.6 | unclear | n/a |
| more-itertools/more-itertools | tuning | True | 1 | 192.8 | — | 100.0% |

## Accuracy review

See `eval/REVIEWS.md` for sampled-frame judgments by the agent. These are not independent human annotations.

## Limits

This small, deliberately mixed benchmark is not representative of all GitHub repositories. Hardware, offline execution, ARM64 package availability, and the local model affect results. Help-only output is rejected. A working library snippet demonstrates that snippet only, not the full product. Browser recordings are sampled at up to 2 fps; external resources and visual media are blocked/redacted for secret safety.
