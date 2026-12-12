"""Render retained failed run evidence for inspection; never change benchmark success."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from repo2demo.compose import compose
from repo2demo.models import Narration
from repo2demo.pipeline import PROTOCOL
from repo2demo.record import evidence
from repo2demo.security import DATA, dump

for name in sys.argv[1:]:
    result_path = DATA / "benchmark" / name / "result.json"
    result = json.loads(result_path.read_text())
    if result["success"] or result.get("protocol") != PROTOCOL:
        continue
    work = (
        DATA
        / "runs"
        / hashlib.sha256(str(result_path.parent).encode()).hexdigest()[:16]
    )
    for attempt in reversed(result["attempt_log"]):
        path = work / f"failed-events-{attempt['attempt']}.json"
        if attempt["stage"] != "run" or not path.exists():
            continue
        events = json.loads(path.read_text())
        lines = evidence(events)
        short = [row for row in lines if 0 < len(row["text"]) <= 180]
        if not short:
            continue
        chosen = (short[:3] * 3)[:3]
        narration = Narration(
            title=result.get("name", name)[:90] + " / REJECTED ATTEMPT",
            outro=result["source"] + " / diagnostic only",
            captions=[
                {"text": row["text"], "quote": row["text"], "line_ids": [row["id"]]}
                for row in chosen
            ],
        )
        out = DATA / "diagnostics" / name
        execution = {"events": events, "evidence": lines}
        artifacts = compose(
            out,
            execution,
            narration,
            work / f"attempt-{attempt['attempt']}" / "sandbox/browser",
        )
        dump(
            out / "diagnostic.json",
            {
                "repo": result["source"],
                "sha": result["sha"],
                "attempt": attempt["attempt"],
                "status": "rejected diagnostic; excluded from benchmark successes",
                "error": attempt["error"],
                "artifacts": artifacts,
                "video_sha256": hashlib.sha256(
                    Path(artifacts["video"]).read_bytes()
                ).hexdigest(),
                "execution": execution,
                "narration": narration.model_dump(),
            },
        )
        print("DIAGNOSTIC " + artifacts["video"], flush=True)
        break
