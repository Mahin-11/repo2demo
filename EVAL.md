# Evaluation

Generated from result.json files by `repo2demo-eval --report-only`. No missing run counts as a success.

Artifact generation requires source installation, zero exit status, visible output, verified extractive captions, and a fully decoded MP4. Benchmark success additionally requires an explicit agent frame review confirming actual project functionality, bound to the source SHA and MP4 hash. These judgments are not independent human annotations. Model-predicted literal strings are retained as advisory checks; mismatches are labeled on video. Legacy exploratory runs are excluded by protocol ID.

| Split | Completed / selected | Videos produced | Reviewed successes | Success rate (completed) | Failures |
|---|---:|---:|---:|---:|---|
| tuning | 0 / 15 | 0 | 0 | not measured | none observed |
| held-out | 0 / 5 | 0 | 0 | not measured | none observed |

A rate is final only when completed equals selected and awaiting_review is zero. Held-out prompts/code are frozen before that split. All produced benchmark videos must receive an explicit functional verdict; a rejected diagnostic never adds a success.

| Repository | Split | Video produced | Reviewed success | Attempts | Seconds | Failure | Caption pass rate |
|---|---|---|---|---:|---:|---|---:|

## Accuracy review

See `eval/REVIEWS.md` for sampled-frame judgments by the agent. These are not independent human annotations.

## Limits

This small, deliberately mixed benchmark is not representative of all GitHub repositories. Hardware, offline execution, ARM64 package availability, and the local model affect results. Help-only output is rejected. A working library snippet demonstrates that snippet only, not the full product. Browser recordings are sampled at up to 2 fps; external resources and visual media are blocked/redacted for secret safety.
