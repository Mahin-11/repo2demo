"""Bounded AST source API evidence; never imports or executes target code."""

import ast
import copy
from pathlib import Path, PurePosixPath

from .repair import _read
from .security import scrub

SKIP = {
    "test",
    "tests",
    "doc",
    "docs",
    "docs_src",
    "example",
    "examples",
    "demo",
    "demos",
}


def api_outline(root: Path, files: list[str], entry_points=()) -> str:
    def safe(name):
        parts = PurePosixPath(name).parts
        return (
            parts
            and not PurePosixPath(name).is_absolute()
            and name.endswith(".py")
            and not any(
                x in SKIP
                or x in {".", ".."}
                or x.startswith(".")
                or (x.startswith("_") and x not in {"__init__.py", "__main__.py"})
                for x in parts
            )
            and not parts[-1].startswith("test_")
            and parts[-1] != "conftest.py"
        )

    available = {name for name in files if isinstance(name, str) and safe(name)}
    initializers = sorted(
        (
            name
            for name in available
            if PurePosixPath(name).name == "__init__.py"
            and (
                len(PurePosixPath(name).parts) == 2
                or (len(PurePosixPath(name).parts) == 3 and name.startswith("src/"))
            )
        ),
        key=lambda name: (len(PurePosixPath(name).parts), name),
    )
    flat_modules = sorted(
        name
        for name in available
        if (
            len(PurePosixPath(name).parts) == 1
            or (len(PurePosixPath(name).parts) == 2 and name.startswith("src/"))
        )
        and PurePosixPath(name).name not in {"setup.py", "conftest.py"}
        and not PurePosixPath(name).name.startswith("test")
    )
    pending = (
        initializers
        + [name for name in entry_points if name in available]
        + flat_modules
    )
    seen, units, read_bytes = set(), [], 0
    while pending and len(seen) < 3:
        name = pending.pop(0)
        if name in seen:
            continue
        seen.add(name)
        source = _read(root, name, 750_000 - read_bytes)
        if source is None:
            continue
        read_bytes += len(source.encode("utf-8"))
        try:
            tree = ast.parse(source)
        except (SyntaxError, ValueError, RecursionError):
            continue
        units.append((name, tree))
        exports = []
        for node in tree.body:
            if (
                PurePosixPath(name).name == "__init__.py"
                and isinstance(node, ast.ImportFrom)
                and node.module
                and any(
                    not (alias.asname or alias.name).startswith("_")
                    for alias in node.names
                )
            ):
                if node.level:
                    base = PurePosixPath(name).parent
                    for _ in range(node.level - 1):
                        base = base.parent
                    targets = [str(base / node.module.replace(".", "/"))]
                else:
                    parts = PurePosixPath(name).parts
                    package = parts[1] if parts[0] == "src" else parts[0]
                    if node.module.split(".")[0] != package:
                        continue
                    module = node.module.replace(".", "/")
                    targets = [module, "src/" + module]
                exports.extend(
                    value
                    for target in targets
                    for value in (target + ".py", target + "/__init__.py")
                    if value in available
                )
        pending[:0] = list(dict.fromkeys(exports))

    essentials, details = [], []

    def signature(node, compact=False):
        args = copy.deepcopy(node.args)
        if compact:
            for item in ast.walk(args):
                if isinstance(item, ast.arg):
                    item.annotation = None
        return (
            ("async " if isinstance(node, ast.AsyncFunctionDef) else "")
            + "def "
            + node.name
            + "("
            + ast.unparse(args)
            + ")"
            + (
                " -> " + ast.unparse(node.returns)
                if node.returns and not compact
                else ""
            )
        )

    def doc(node):
        return (ast.get_docstring(node) or "").strip().split("\n", 1)[0]

    for name, tree in units:
        for node in tree.body:
            if isinstance(
                node, (ast.FunctionDef, ast.AsyncFunctionDef)
            ) and not node.name.startswith("_"):
                essentials.append(name + ": " + signature(node))
                if doc(node):
                    details.append(node.name + ": " + doc(node))
            elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
                methods = [
                    item
                    for item in node.body
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                ]
                constructor = next(
                    (item for item in methods if item.name == "__init__"), None
                )
                names = list(
                    dict.fromkeys(
                        item.name
                        for item in methods
                        if not item.name.startswith("_") or item.name == "__call__"
                    )
                )
                essentials.append(
                    name
                    + ": class "
                    + node.name
                    + (
                        "; " + signature(constructor, compact=True).removeprefix("def ")
                        if constructor
                        else ""
                    )
                    + "; methods: "
                    + ",".join(names)
                )
                essentials.extend(
                    node.name + "." + signature(item, compact=True).removeprefix("def ")
                    for item in methods
                    if item.name == "__call__"
                )
                details.extend(
                    node.name + "." + signature(item, compact=True).removeprefix("def ")
                    for item in methods
                    if not item.name.startswith("_")
                )
    output = ""
    for record in essentials + sorted(details, key=len):
        record = scrub(record) + "\n"
        if len(output) + len(record) <= 1800:
            output += record
    return output.rstrip()
