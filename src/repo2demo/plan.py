from __future__ import annotations

import re
from pathlib import Path

from pydantic import ValidationError

from .llm import LLM
from .models import Plan

FORMAT = {
    "project_type": "Python library",
    "install": ["python -m pip install -e ."],
    "demos": [
        {
            "command": "real command",
            "expected": "observable behavior",
            "success_contains": ["literal output"],
        }
    ],
    "story": "short factual demo intent",
    "server": None,
    "port": 8000,
    "path": "/",
    "interactions": [],
    "requires_credentials": False,
    "requires_gpu": False,
    "dockerfile": None,
}


class PlanError(ValueError):
    def __init__(self, candidate: dict, reason: Exception):
        super().__init__(str(reason))
        self.candidate = candidate


def readme_evidence(text: str) -> str:
    blocks = re.findall(r"```[^\n]*\n(.*?)```", text, re.S)
    head = re.sub(r"!?\[[^\]]*\]\([^)]*\)", "", text)[:450]
    return (
        head
        + "\nRepository code examples:\n"
        + "\n\n".join(block[:1000] for block in blocks[:3])
    )


def make_plan(
    llm: LLM, context: dict, previous: dict | None = None, error: str = ""
) -> Plan:
    compact = {key: context[key] for key in ("source", "sha", "name", "entry_points")}
    useful = [
        f for f in context["files"] if not f.startswith((".github/", "docs/", "tests/"))
    ]
    compact["files"] = useful[:35]
    documents = context["documents"]
    keys = sorted(
        documents,
        key=lambda key: (
            len(Path(key).parts),
            not Path(key).name.lower().startswith("readme"),
            len(key),
        ),
    )
    budget = 5800
    docs = {}
    for key in keys:
        limit = 2800 if Path(key).name.lower().startswith("readme") else 1800
        value = (
            readme_evidence(documents[key])
            if Path(key).name.lower().startswith("readme")
            else documents[key]
        )
        docs[key] = value[: min(limit, budget)]
        budget -= len(docs[key])
        if budget <= 0:
            break
    compact["documents"] = docs
    compact["source_examples"] = context.get("source_examples", {})
    payload = {
        "repository": compact,
        "previous_plan": previous,
        "error": error[-1800:],
        "format": FORMAT,
        "project_types": ["CLI", "Python library", "web app", "notebook-ish", "other"],
        "task": "Return ONLY the JSON demo plan now, with concrete commands for this repository. No prose or questions. Omit unused optional fields. Use the exact keys in format; never copy placeholder values.",
    }
    candidate = llm.complete("plan", payload, 1600)
    try:
        result = Plan.model_validate(candidate)
    except ValidationError as exc:
        raise PlanError(candidate, exc) from exc
    if previous is not None and result.model_dump() == previous:
        raise PlanError(
            candidate,
            ValueError(
                "Repair repeated the failed plan. Fix the original failure with a different approach: "
                + error
            ),
        )
    return result
