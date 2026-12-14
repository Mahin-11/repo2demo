"""Fail closed when a recording does not demonstrate project functionality.

AST inspection never imports or executes target code. A separate skeptic sees
executed code and observed evidence, never README claims or plan predictions.
"""

from __future__ import annotations

import ast
import re
import shlex
import sys
from pathlib import PurePosixPath

from .commands import extract_python_source
from .security import scrub


class FunctionalError(ValueError):
    def __init__(self, report: dict) -> None:
        self.report = report
        reasons = report.get("deterministic_errors") or [
            report.get("reason", "No grounded functional evidence")
        ]
        super().__init__("Functional demonstration rejected: " + "; ".join(reasons))


def _get(value, name, default=None):
    return (
        value.get(name, default)
        if isinstance(value, dict)
        else getattr(value, name, default)
    )


def _project_modules(context: dict) -> set[str]:
    modules = {re.sub(r"[^a-z0-9_]", "_", str(context.get("name", "")).lower())}
    for name in context.get("files", []):
        parts = PurePosixPath(name).parts
        if len(parts) >= 3 and parts[0] == "src" and parts[2] == "__init__.py":
            modules.add(parts[1])
        elif len(parts) == 2 and parts[1] == "__init__.py":
            modules.add(parts[0])
        elif (
            len(parts) == 1
            and name.endswith(".py")
            and parts[0] not in {"setup.py", "conftest.py"}
        ):
            modules.add(PurePosixPath(name).stem)
    return modules - {"", "tests", "test", "docs", "examples", "demos"}


def _active_nodes(node, functions: dict, visited: frozenset[str] = frozenset()):
    if isinstance(node, ast.ClassDef):
        yield node
        for base in node.bases:
            yield from _active_nodes(base, functions, visited)
        return
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        return
    yield node
    if isinstance(node, ast.If) and isinstance(node.test, ast.Constant):
        for child in node.body if node.test.value else node.orelse:
            yield from _active_nodes(child, functions, visited)
        return
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        name = node.func.id
        if name in functions and name not in visited and len(visited) < 6:
            for statement in functions[name].body:
                yield from _active_nodes(statement, functions, visited | {name})
    for child in ast.iter_child_nodes(node):
        yield from _active_nodes(child, functions, visited)


def _literal(node, constants: dict[str, ast.AST], seen=frozenset()) -> bool:
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.Name) and node.id in constants and node.id not in seen:
        return _literal(constants[node.id], constants, seen | {node.id})
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return all(_literal(x, constants, seen) for x in node.elts)
    if isinstance(node, ast.Dict):
        return all(
            x is not None and _literal(x, constants, seen)
            for x in [*node.keys, *node.values]
        )
    if isinstance(
        node,
        (
            ast.BinOp,
            ast.UnaryOp,
            ast.BoolOp,
            ast.Compare,
            ast.JoinedStr,
            ast.FormattedValue,
        ),
    ):
        return all(
            _literal(x, constants, seen)
            for x in ast.iter_child_nodes(node)
            if isinstance(x, ast.expr)
        )
    return False


def _python_issues(
    source: str, context: dict, rows: list[dict], *, web: bool = False
) -> list[str]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return ["Executed Python source could not be inspected."]
    aliases = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            aliases.update(
                {x.asname or x.name.split(".")[0]: x.name for x in node.names}
            )
        elif isinstance(node, ast.ImportFrom) and node.module:
            aliases.update(
                {
                    x.asname or x.name: node.module + "." + x.name
                    for x in node.names
                    if x.name != "*"
                }
            )
    third_party = {
        name: origin
        for name, origin in aliases.items()
        if origin.split(".")[0] not in sys.stdlib_module_names
    }
    project = _project_modules(context)
    matched = {
        name: origin
        for name, origin in third_party.items()
        if origin.split(".")[0] in project
    }
    relevant = matched or third_party
    functions = {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    nodes = list(_active_nodes(tree, functions))
    used = {
        node.id
        for node in nodes
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
    }
    if relevant and not relevant.keys() & used:
        return [
            "Project imports are unused; the recorded output does not exercise the project."
        ]
    if web:
        return []

    origins = dict(relevant)
    constants = {}

    def origin(node):
        if isinstance(node, ast.Name):
            return origins.get(node.id)
        if isinstance(node, ast.Attribute):
            base = origin(node.value)
            return base + "." + node.attr if base else None
        if isinstance(node, ast.Call):
            return origin(node.func)
        return None

    for _ in range(3):
        for node in nodes:
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = (
                    node.targets if isinstance(node, ast.Assign) else [node.target]
                )
                if node.value is not None:
                    for target in targets:
                        if isinstance(target, ast.Name):
                            constants[target.id] = node.value
                            if value := origin(node.value):
                                origins[target.id] = value
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and any(
                origin(base) for base in node.bases
            ):
                origins[node.name] = "project-derived-class." + node.name

    def imported_name(node):
        if isinstance(node, ast.Name):
            return aliases.get(node.id, "")
        if isinstance(node, ast.Attribute):
            base = imported_name(node.value)
            return base + "." + node.attr if base else ""
        return ""

    calls = [node for node in nodes if isinstance(node, ast.Call)]
    metadata_calls = [
        node
        for node in calls
        if imported_name(node.func)
        in {"importlib.metadata.version", "importlib_metadata.version"}
    ]
    project_calls = [node for node in calls if origin(node.func)]
    operations = [
        node
        for node in project_calls
        if node not in metadata_calls
        and not origin(node.func).rsplit(".", 1)[-1][:1].isupper()
    ]
    metadata = [
        node
        for node in nodes
        if isinstance(node, ast.Attribute) and node.attr == "__version__"
    ] + metadata_calls
    if metadata and not operations:
        return ["Version metadata alone is not a functional demonstration."]
    prints = [
        node
        for node in calls
        if isinstance(node.func, ast.Name)
        and node.func.id == "print"
        and node.func.id not in relevant
    ]
    if (
        prints
        and all(all(_literal(arg, constants) for arg in node.args) for node in prints)
        and not operations
    ):
        return [
            "The code only prints literal or precomputed text after imports, construction or registration. Run a project operation and display its actual result."
        ]
    if (
        not operations
        and rows
        and all(
            re.fullmatch(
                r"<[^>]+ object at 0x[0-9a-fA-F]+>", str(row.get("text", "")).strip()
            )
            for row in rows
        )
    ):
        return ["An object representation alone does not show a working feature."]
    return []


def _command_source(command: str, plan, context: dict) -> str | None:
    if source := extract_python_source(command):
        return source
    try:
        parts = shlex.split(command)
    except ValueError:
        return None
    if not parts or not re.fullmatch(
        r"(?:/output/venv/bin/)?python(?:3(?:\.11)?)?", parts[0]
    ):
        return None
    if len(parts) < 2 or parts[1].startswith("-"):
        return None
    path = (
        parts[1]
        .removeprefix("/output/demo/")
        .removeprefix("/output/repo/")
        .removeprefix("./")
    )
    files = _get(plan, "files", {}) or {}
    if path in files:
        return files[path]
    return context.get("source_examples", {}).get(path)


def _browser_states(
    plan, execution: dict
) -> tuple[list[dict], list[str], float | None, set[str]]:
    labels = ["Page loaded: "] + [
        str(_get(x, "action")) + " " + str(_get(x, "selector")) + ": "
        for x in _get(plan, "interactions", [])
    ]

    def body(text):
        return next(
            (text[len(label) :] for label in labels if text.startswith(label)), text
        ).strip()

    frames = [x for x in execution.get("events", []) if x.get("kind") == "frame"]
    if not frames:
        return (
            [],
            ["No recorded browser states demonstrate the web application."],
            None,
            set(),
        )
    initial = body(frames[0].get("data", ""))
    changed = [
        x
        for x in frames
        if any(x.get("data", "").startswith(label) for label in labels[1:])
        and body(x.get("data", "")) != initial
    ]
    if not changed:
        return (
            [],
            [
                "Browser action labels changed, but no resulting application text change was captured. Choose an interaction that visibly exercises a feature."
            ],
            None,
            set(),
        )
    first = changed[0]
    additions = {
        line.strip() for frame in changed for line in body(frame["data"]).splitlines()
    } - {line.strip() for line in initial.splitlines()}
    picked = [frames[0], first, frames[-1]]
    states = [
        {"t": x["t"], "action_and_text": str(x.get("data", ""))[:1000]} for x in picked
    ]
    return states, [], first["t"], additions


def assess_functionality(llm, context: dict, plan, execution: dict) -> dict:
    """Require actual functionality and a separate evidence-citing skeptic pass."""
    rows = [
        x
        for x in execution.get("evidence", [])
        if isinstance(x.get("id"), str)
        and str(x.get("text", "")).strip()
        and not str(x.get("text", "")).startswith(
            "[repo2demo local HTTP input fixture:"
        )
    ]
    errors = []
    if not rows:
        errors.append(
            "No informative project output was recorded; an input-fixture banner alone is insufficient."
        )
    if any(
        x.get("kind") == "exit" and x.get("code") != 0
        for x in execution.get("events", [])
    ):
        errors.append("A recorded command did not exit successfully.")
    web = _get(plan, "project_type") == "web app"
    commands = []
    blocked = set()
    for index, demo in enumerate(_get(plan, "demos", [])):
        command = str(_get(demo, "command", ""))
        source = _command_source(command, plan, context)
        command_rows = [row for row in rows if row.get("command", 0) == index]
        issues = (
            _python_issues(source, context, command_rows) if source and not web else []
        )
        if re.search(r"(?:--help|-h|--version)\s*$", command.strip()):
            issues.append("Help/version output alone is not a working feature.")
        if issues:
            blocked.add(index)
        commands.append(
            {
                "index": index,
                "command": command[:5000],
                "python_source": source[:5000] if source else None,
                "static_issues": issues,
            }
        )
    if commands and len(blocked) == len(commands) and not web:
        errors.extend(
            issue for command in commands for issue in command["static_issues"]
        )
    if blocked and not web:
        rows = [row for row in rows if row.get("command", 0) not in blocked]
    states, changed_at, additions = [], None, set()
    if web:
        states, browser_errors, changed_at, additions = _browser_states(plan, execution)
        errors += browser_errors
        server = str(_get(plan, "server", ""))
        server_source = _command_source(server, plan, context)
        if server_source:
            errors += _python_issues(server_source, context, [], web=True)
        commands.append(
            {
                "server": server[:5000],
                "python_source": server_source[:5000] if server_source else None,
            }
        )
    if errors:
        raise FunctionalError(
            {
                "functional": False,
                "deterministic_errors": list(dict.fromkeys(errors)),
                "evidence_ids": [],
                "reason": "No supported functional behavior.",
            }
        )
    # Preserve a few early values as well as the final output within a fixed budget.
    candidates = (rows[:4] + rows[-20:]) if len(rows) > 24 else rows
    candidates = list({x["id"]: x for x in candidates}.values())
    code_budget = 6000
    for command in commands:
        source = command.get("python_source")
        if source:
            shown = min(3500, code_budget)
            command["python_source"] = source[:shown]
            command["source_truncated"] = len(source) > shown
            code_budget -= shown
        for key in ("command", "server"):
            if key in command:
                command[key] = command[key][: 300 if source else 1600]
    payload = {
        "repository": {k: context.get(k) for k in ("name", "source", "sha")},
        "commands": commands,
        "evidence": [
            {k: row.get(k) for k in ("id", "command", "kind", "t")}
            | {"text": str(row["text"])[:300]}
            for row in candidates
        ],
        "browser_states": states,
        "task": "Decide whether the actual executed commands and recorded output show this project's functionality. Cite observed evidence IDs. Import-only, literal status messages, route registration, object repr and help/version alone do not qualify. A real library transformation or project styling/printing API may qualify. Judge only observed behavior, not intended features or a README. Output functional, evidence_ids and reason.",
    }
    try:
        review = llm.complete("functionality", payload, 650)
    except (ValueError, TypeError) as exc:
        raise FunctionalError(
            {
                "functional": False,
                "deterministic_errors": [],
                "evidence_ids": [],
                "reason": "The skeptic did not return a valid grounded verdict: "
                + scrub(str(exc))[:300],
            }
        ) from exc
    valid_shape = (
        isinstance(review, dict)
        and set(review) == {"functional", "evidence_ids", "reason"}
        and isinstance(review.get("reason"), str)
        and 1 <= len(review["reason"]) <= 500
    )
    reason = (
        scrub(review["reason"]) if valid_shape else "Invalid skeptic response shape"
    )
    ids = review.get("evidence_ids", []) if isinstance(review, dict) else []
    supported = (
        valid_shape and type(review.get("functional")) is bool and review["functional"]
    )
    by_id = {row["id"]: row for row in candidates}
    valid_ids = (
        isinstance(ids, list)
        and 1 <= len(ids) <= 6
        and all(isinstance(x, str) and x in by_id for x in ids)
    )
    if not supported or not valid_ids or not reason.strip():
        raise FunctionalError(
            {
                "functional": False,
                "deterministic_errors": [],
                "evidence_ids": ids if valid_ids else [],
                "reason": reason or "No grounded functional verdict was returned.",
            }
        )
    if web:
        changed_rows = [
            by_id[x]
            for x in ids
            if by_id[x].get("kind") == "frame" and by_id[x].get("t", -1) >= changed_at
        ]
        if not changed_rows or (
            additions
            and not any(
                any(value in str(row["text"]) for value in additions if value)
                for row in changed_rows
            )
        ):
            raise FunctionalError(
                {
                    "functional": False,
                    "deterministic_errors": [
                        "The cited evidence does not show the resulting browser state change."
                    ],
                    "evidence_ids": ids,
                    "reason": reason,
                }
            )
    return {
        "functional": True,
        "evidence_ids": list(dict.fromkeys(ids)),
        "reason": reason,
        "deterministic_errors": [],
        "reviewer": "separate local-model skeptic; not an independent human",
    }
