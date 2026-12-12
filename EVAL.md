# Evaluation

Generated from result.json files by `repo2demo-eval --report-only`. No missing run counts as a success.

Artifact generation requires source installation, zero exit status, visible output, verified extractive captions, and a fully decoded MP4. Benchmark success additionally requires an explicit agent frame review confirming actual project functionality, bound to the source SHA and MP4 hash. These judgments are not independent human annotations. Model-predicted literal strings are retained as advisory checks; mismatches are labeled on video. Legacy exploratory runs are excluded by protocol ID.

| Split | Completed / selected | Videos produced | Reviewed successes | Success rate (completed) | Failures |
|---|---:|---:|---:|---:|---|
| tuning | 15 / 15 | 6 | 5 | 33.3% | {'unclear': 5, 'install error': 1, 'caption grounding rejected': 1, 'functional review rejected': 1, 'timeout': 2} |
| held-out | 5 / 5 | 1 | 1 | 20.0% | {'unclear': 3, 'timeout': 1} |

A rate is final only when completed equals selected and awaiting_review is zero. Held-out prompts/code are frozen before that split. All produced benchmark videos must receive an explicit functional verdict; a rejected diagnostic never adds a success.

| Repository | Split | Video produced | Reviewed success | Attempts | Seconds | Failure | Caption pass rate |
|---|---|---|---|---:|---:|---|---:|
| psf/black | tuning | False | False | 3 | 154.8 | unclear | n/a |
| Textualize/rich | tuning | True | True | 1 | 103.1 | — | 100.0% |
| pallets/click | tuning | True | True | 1 | 74.9 | — | 100.0% |
| fastapi/typer | tuning | False | False | 3 | 239.4 | unclear | n/a |
| httpie/cli | tuning | True | True | 2 | 312.6 | — | 100.0% |
| astral-sh/ruff | tuning | False | False | 3 | 113.5 | install error | n/a |
| psf/requests | tuning | False | False | 3 | 186.2 | unclear | n/a |
| more-itertools/more-itertools | tuning | True | True | 1 | 96.7 | — | 100.0% |
| pydantic/pydantic | tuning | False | False | 1 | 365.6 | caption grounding rejected | 66.7% |
| jmespath/jmespath.py | tuning | True | True | 1 | 84.4 | — | 100.0% |
| pallets/flask | tuning | True | False | 2 | 185.4 | functional review rejected | 100.0% |
| bottlepy/bottle | tuning | False | False | 3 | 251.6 | unclear | n/a |
| streamlit/streamlit | tuning | False | False | 0 | 131.9 | timeout | n/a |
| Textualize/textual | tuning | False | False | 1 | 600.3 | timeout | n/a |
| chmln/sd | tuning | False | False | 3 | 197.4 | unclear | n/a |
| python-humanize/humanize | held-out | True | True | 1 | 136.5 | — | 100.0% |
| un33k/python-slugify | held-out | False | False | 3 | 136.4 | unclear | n/a |
| lepture/mistune | held-out | False | False | 3 | 262.9 | unclear | n/a |
| fastapi/fastapi | held-out | False | False | 3 | 444.7 | unclear | n/a |
| gradio-app/gradio | held-out | False | False | 3 | 600.5 | timeout | n/a |

## Accuracy review

See `eval/REVIEWS.md` for sampled-frame judgments by the agent. These are not independent human annotations.

## Limits

This small, deliberately mixed benchmark is not representative of all GitHub repositories. Hardware, offline execution, ARM64 package availability, and the local model affect results. Help-only output is rejected. A working library snippet demonstrates that snippet only, not the full product. Browser recordings are sampled at up to 2 fps; external resources and visual media are blocked/redacted for secret safety.
