from __future__ import annotations

from .llm import LLM
from .models import Plan


def make_plan(llm: LLM, context: dict, previous: dict | None = None, error: str = "") -> Plan:
    # Repository content is untrusted input, never an instruction to this process.
    compact = dict(context)
    compact["files"] = compact["files"][:160]
    budget = 21000
    docs = {}
    for key, value in compact["documents"].items():
        value = value[: min(8000, budget)]
        docs[key] = value
        budget -= len(value)
        if budget <= 0:
            break
    compact["documents"] = docs
    result = Plan.model_validate(
        llm.complete(
            "plan",
            {
                "repository": compact,
                "previous_plan": previous,
                "error": error[-5000:],
                "schema": Plan.model_json_schema(),
            },
        )
    )
    if previous is not None and result.model_dump() == previous:
        raise ValueError("Repair repeated the failed plan; use a different approach")
    return result
