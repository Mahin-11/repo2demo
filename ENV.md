# Environment

Development host: macOS-26.5.2-arm64-arm-64bit
Python: 3.11.3 (v3.11.3:f3909b8bc8, Apr  4 2023, 20:12:10) [Clang 13.0.0 (clang-1300.0.29.30)]
Runtime libraries: isolated /Users/m.mahin/Developer/repo2demo/.venv (no inherited system packages) on the internal SSD; model weights and all run data remain external. An unused runtime backup remains under the project external-drive folder.

| Component | Version |
|---|---|
| pytest | 8.3.4 |
| pydantic | 2.10.4 |
| PyYAML | 6.0.3 |
| Pillow | 11.3.0 |
| imageio-ffmpeg | 0.6.0 |
| pyte | 0.8.2 |
| mlx | 0.32.5 |
| mlx-lm | 0.31.3 |
| mlx-metal | 0.32.5 |
| huggingface-hub | 2.7.0 |
| transformers | 5.27.1 |
| tokenizers | 0.23.3 |
| safetensors | 0.8.0 |
| Git | git version 2.50.1 (Apple Git-155) |
| Docker | 29.2.1 / 29.2.1 |
| gh | gh version 2.101.0 (2026-09-15) |
| FFmpeg | ffmpeg version 7.1 Copyright (c) 2000-2024 the FFmpeg developers |

Local default: mlx-community/Qwen3.5-4B-MLX-4bit, Apache-2.0, revision `32f3e8ecf65426fc3306969496342d504bfa13f3`, weights in external `models/qwen3.5-4b`. Installed MLX loads its text model with remote code disabled; chat thinking is disabled for constrained JSON. Observed active model memory: 2257 MiB. The preceding Qwen3-4B-Instruct-2507-4bit revision `50d427756c6b1b2fe0c0a10f67fbda1fc8e82c1b` and its weights/results remain preserved separately.

CLI runtime: Python 3.11.14 slim bookworm, pinned multi-architecture digest `sha256:65a93d69fa75478d554f4ad27c85c1e69fa184956261b4301ebaf6dbb0a3543d`.

Optional browser image: project-owned digest-pinned base Dockerfile, Playwright 1.62.0; a backup is archived at `/Volumes/Untitled/repo2demo/tooling-image.tar` after disk guard triggered. The image was reloaded for verified browser checks. See the exact observed package inventory below.

Host RAM: 8 GB. External drive: exFAT. Transformers scans Python source files eagerly; AppleDouble companions were removed from the external runtime backup. Active runtime libraries now use the internal SSD.

Session evaluation: `REPO2DEMO_DISK_GUARD=data` and `REPO2DEMO_KEEP_MODEL_WARM=1`, following the user’s instruction to continue using the external drive. The default host-reserve policy remains available for other installations.

Ruff: 0.17.7.

Outlines 1.3.3 and outlines_core 0.2.14 constrain local JSON generation. See `env/browser-toolchain.json` for exact browser/Debian package versions and `env/macos-runtime.lock` for the Python runtime.

MLX unused-buffer cache is limited to 64 MiB and cleared between responses. A 7B coding-model trial (revision `019cc73c45c770444708a6dd8690c66243cc5c80`) missed the 300-second inference deadline both before and after runtime isolation; it is retained externally but is not the default or final evaluation model. License: https://huggingface.co/Qwen/Qwen2.5-Coder-7B-Instruct/blob/main/LICENSE. The accepted default is the ungated Qwen3.5 4B model above; earlier regression rows retain their actual model identities.

Historical v0.1 validation and freeze records are preserved in `eval/baseline-v0.1`. Current product validation uses `functional-execution-v2`, separate regression and fresh held-out manifests, and a new implementation/model/runtime freeze before the first fresh run.

Product sandbox images: `repo2demo-python:0.2` and `repo2demo-tools:0.2`. Installation: 2 CPUs, 3072 MiB memory (no swap expansion), 2 GiB executable Linux tmpfs at `/tmp`. Offline execution: 2 CPUs, 1536 MiB memory, 128 MiB noexec tmpfs at `/tmp`. Host UID/GID mapping remains non-root. Source virtualenv pip shims and editable local installation preserve the pinned source origin. Actual package inventory: `env/product-runtime-versions.json`.

Current portable unit validation: 263 passed; Docker integration is run separately, including real wheel installation outside the checkout and actual sandbox/composition fixtures. Public repository acceptance and dogfood outcomes are recorded separately from test fixtures.
