"""Download the ungated Apache-2.0 model without reading an HF token."""

import json
import os
from pathlib import Path

os.environ.setdefault(
    "HF_HOME",
    str(Path(os.environ.get("REPO2DEMO_DATA", "/Volumes/Untitled/repo2demo")) / "hf"),
)
os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
from huggingface_hub import snapshot_download

from repo2demo.security import DATA, check_disk

check_disk()
name = "mlx-community/Qwen3-4B-Instruct-2507-4bit"
revision = "50d427756c6b1b2fe0c0a10f67fbda1fc8e82c1b"
destination = DATA / "models/qwen3-4b"
snapshot_download(
    name,
    revision=revision,
    local_dir=destination,
    token=False,
    max_workers=2,
    allow_patterns=[
        "*.json",
        "*.safetensors",
        "*.jinja",
        "*.txt",
        "LICENSE*",
        "README.md",
    ],
)
(destination / "repo2demo-provenance.json").write_text(
    json.dumps({"model": name, "revision": revision, "license": "Apache-2.0"}, indent=2)
)
print(destination)
