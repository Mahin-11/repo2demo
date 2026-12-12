# Local dogfood artifacts

Each existing authorized local source was processed with the same planner, offline execution and bounded sandbox. These runs are outside the 20-repository benchmark. Large artifacts and evidence stay on the external drive; this local directory links to those outputs. Links are excluded from Git.

| Source | Outcome | Attempts | Seconds |
|---|---|---:|---:|
| repo2demo | unclear | 3 | 254.146 |
| PlaybookVision | unclear | 3 | 281.027 |
| laptop-llm-speedrun | Optional source directory does not exist | — | — |

The self-demo exercises library components when supported; it does not recursively run Docker inside Docker. Any failed local run remains a failure with its original attempt evidence.

Where actual failed run events are available, `failure/demo.mp4` preserves that failure with a REJECTED DOGFOOD ATTEMPT title. These diagnostics never count as functional successes. Install-only failures may have logs without a video.

The automatic self-demo failed with NameError after shell quoting removed quotes around CLI. Its diagnostic at `repo2demo/failure/demo.mp4` was inspected at 6 seconds and faithfully shows the error. PlaybookVision's build-dependency installation reported ENOSPC inside the bounded sandbox (128 MiB temporary filesystem), with subsequent repeated repairs. These are failures, not working demos; external-drive capacity was not exhausted. Full attempt logs remain under each external evidence directory.
