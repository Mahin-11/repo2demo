"""Scan the working tree and every git object before publication; print locations only."""

import json
from pathlib import Path

from repo2demo.security import scan_repository

root = Path(__file__).resolve().parents[1]
findings = scan_repository(root)
print(
    json.dumps(
        {"scope": "working tree and full git history", "findings": findings}, indent=2
    )
)
raise SystemExit(1 if findings else 0)
