# Evaluation

Generated from result.json files by `repo2demo-eval --report-only`. No missing run counts as a success.

Success requires execution with literal output assertions, verified extractive captions, and a fully decoded MP4. Frame review is reported separately.

| Split | Completed / selected | Successes | Success rate (completed) | Failures |
|---|---:|---:|---:|---|
| tuning | 1 / 15 | 0 | 0.0% | {'unclear': 1} |
| held-out | 0 / 5 | 0 | not measured | none observed |

A rate is a full-set result only when completed equals selected. Held-out prompts/code must be frozen before running the held-out split.

| Repository | Split | Success | Attempts | Seconds | Failure | Caption pass rate |
|---|---|---|---:|---:|---|---:|
| psf/black | tuning | False | 3 | 160.2 | unclear | n/a |

## Accuracy review

See `eval/REVIEWS.md` for sampled-frame judgments by the agent. These are not independent human annotations.

## Limits

This small, deliberately mixed benchmark is not representative of all GitHub repositories. Hardware, offline execution, ARM64 package availability, and the local model affect results. Help-only output is rejected. A working library snippet demonstrates that snippet only, not the full product. Browser recordings are sampled at 2 fps; external resources and visual media are blocked/redacted for secret safety.
