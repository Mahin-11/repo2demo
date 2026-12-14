from __future__ import annotations

import re
from pathlib import Path

from pydantic import ValidationError

from .commands import extract_python_source
from .llm import LLM
from .models import Plan
from .repair import execution_plan_identity

FORMAT = {
    "project_type": "choose one of project_types",
    "install": [],
    "demos": [
        {
            "command": "a real CLI invocation; for Python libraries use python source instead",
            "expected": "observable behavior",
            "success_contains": ["literal output"],
        }
    ],
    "story": "short factual demo intent",
    "files": {},
    "server": None,
    "port": 8000,
    "path": "/",
    "interactions": [],
    "requires_credentials": False,
    "requires_gpu": False,
    "requires_input_data": False,
    "dockerfile": None,
}


class PlanError(ValueError):
    def __init__(self, candidate: dict, reason: Exception):
        super().__init__(str(reason))
        self.candidate = candidate


def readme_evidence(text: str) -> str:
    fences = re.findall(r"```([^\n]*)\n(.*?)```", text, re.DOTALL)
    fences.sort(
        key=lambda item: (
            item[0].strip().lower() not in {"python", "py", "pycon"},
            item[0].strip().lower() in {"mermaid", "json", "yaml", "toml"},
        )
    )
    blocks = [body for _, body in fences]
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
    entries = [
        name
        for name in context["entry_points"]
        if not any(part in {"test", "tests", "profiling"} for part in Path(name).parts)
    ]
    if any(name.endswith(".py") for name in entries):
        entries = [name for name in entries if not name.endswith(".ipynb")]
    compact["entry_points"] = entries[:6]
    useful = [
        f
        for f in context["files"]
        if not f.startswith((".", "docs/", "tests/", "test/", "profiling/"))
    ]
    compact["files"] = useful[:25]
    documents = context["documents"]
    keys = sorted(
        documents,
        key=lambda key: (
            len(Path(key).parts),
            not Path(key).name.lower().startswith("readme"),
            len(key),
        ),
    )
    entry_code = context.get("entry_code", {})
    if context.get("test_examples") or context.get("source_examples"):
        entry_code = {}
    test_examples = context.get("test_examples", {})
    budget = 2600 if test_examples else 3600 if entry_code else 5200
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
    compact["source_examples"] = {
        key: value[:1400]
        for key, value in list(context.get("source_examples", {}).items())[
            : 1 if test_examples else 2
        ]
    }
    compact["entry_code"] = {
        key: value[:1800]
        for key, value in list(entry_code.items())[: 1 if test_examples else 2]
    }
    compact["test_examples"] = {
        key: value[:1400] for key, value in list(test_examples.items())[:2]
    }
    compact["runtime_capabilities"] = {
        "python": "3.11 with C compiler",
        "web": "Chromium and Node18",
        "install_network": True,
        "demo_network": False,
        "stdin": "closed (DEVNULL); no interactive prompts",
        "http_input_fixture": "http://127.0.0.1:8765/example",
        "helper_directory": "/output/demo",
    }
    repair_plan = previous
    if previous is not None:
        repair_plan = {key: value for key, value in previous.items()}
        repair_plan["demos"] = []
        for demo in previous.get("demos", []):
            item = dict(demo)
            source = extract_python_source(item.get("command") or "")
            if source:
                item.pop("command", None)
                item["python"] = source
            repair_plan["demos"].append(item)
    payload = {
        "repository": compact,
        "previous_plan": repair_plan,
        "error": error[:2600],
        "format": FORMAT,
        "project_types": ["CLI", "Python library", "web app", "notebook-ish", "other"],
        "task": (
            "Return ONLY the JSON demo plan now. Execution is NON-INTERACTIVE with stdin closed; supply all inputs as arguments, files or documented testing API input. Demos are OFFLINE: never request external domains. HTTP client library/CLI examples must use the provided http://127.0.0.1:8765/example input fixture; web apps use their own localhost server. Adapt README inputs to these limits. Use small explicit inputs, never locals/globals/environment dumps. Copy one actual documented source operation. For Python code use the python field with normal source, NEVER nested shell quotes or python -c. For executable CLI commands use command instead. Prefer an existing runnable example file. Generated web app or fixtures go in files and are referenced as /output/demo/<name>. success_contains is advisory literal output. Omit unused fields and never copy placeholders."
            + (
                " REPAIR REQUIRED: the previous plan failed. Correct the supplied error; do not repeat the failed code or missing API. If output assertions alone failed, use the actual output text. If Python syntax or quoting failed, replace command with python source using real newlines; omit command entirely. If installation failed, correct the dependency or local path rather than repeating it."
                if previous is not None
                else ""
            )
        ),
    }
    candidate = llm.complete("plan", payload, 1600)
    try:
        result = Plan.model_validate(candidate)
    except ValidationError as exc:
        raise PlanError(candidate, exc) from exc
    if previous is not None and execution_plan_identity(
        result
    ) == execution_plan_identity(previous):
        raise PlanError(
            candidate,
            ValueError(
                "Repair repeated the failed execution; comments, story and expected output do not repair code. Use the actual source reference and fix the original failure: "
                + error
            ),
        )
    return result
