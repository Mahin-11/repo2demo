# Evaluation

Generated from result.json files by `repo2demo-eval --report-only`. No missing run counts as a success.

Success requires execution with literal output assertions, verified extractive captions, and a fully decoded MP4. Frame review is reported separately.

| Split | Completed / selected | Successes | Success rate (completed) | Failures |
|---|---:|---:|---:|---|
| tuning | 6 / 15 | 2 | 33.3% | {'unclear': 3, 'install error': 1} |
| held-out | 0 / 5 | 0 | not measured | none observed |

A rate is a full-set result only when completed equals selected. Held-out prompts/code must be frozen before running the held-out split.

| Repository | Split | Success | Attempts | Seconds | Failure | Caption pass rate |
|---|---|---|---:|---:|---|---:|
| psf/black | tuning | False | 3 | 157.3 | unclear | n/a |
| Textualize/rich | tuning | False | 3 | 313.3 | unclear | n/a |
| pallets/click | tuning | True | 1 | 131.6 | — | 100.0% |
| fastapi/typer | tuning | False | 3 | 446.5 | install error | n/a |
| httpie/cli | tuning | False | 3 | 405.3 | unclear | n/a |
| more-itertools/more-itertools | tuning | True | 1 | 192.8 | — | 100.0% |

## Accuracy review

See `eval/REVIEWS.md` for sampled-frame judgments by the agent. These are not independent human annotations.

## Limits

This small, deliberately mixed benchmark is not representative of all GitHub repositories. Hardware, offline execution, ARM64 package availability, and the local model affect results. Help-only output is rejected. A working library snippet demonstrates that snippet only, not the full product. Browser recordings are sampled at up to 2 fps; external resources and visual media are blocked/redacted for secret safety.
