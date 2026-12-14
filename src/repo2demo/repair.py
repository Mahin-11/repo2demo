"""Bounded source-only repair references and execution-plan identity.

Target files are parsed as inert AST data. This module never imports, evaluates,
compiles for execution, or runs any target code.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shlex
import stat
from pathlib import Path, PurePosixPath

from repo2demo.commands import (
    extract_python_source,
    normalize_python_source,
    python_snippet_command,
)

MAX_FILE = 250_000
MAX_BYTES = 2_000_000
MAX_FILES = 30
MAX_REFERENCE = 1800
SKIP = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "build",
    "dist",
    "docs",
    "tests",
    "assets",
}


def _callable(error: str) -> str | None:
    if "TypeError" not in error:
        return None
    matches = re.findall(
        r"\b([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\(\)\s+(?:got an unexpected keyword argument|missing[^\n]{0,90}?arguments?)",
        error[-8000:],
    )
    return matches[-1] if matches else None


def _read(root: Path, relative: str, remaining: int) -> str | None:
    rel = PurePosixPath(relative)
    if (
        rel.is_absolute()
        or not rel.parts
        or any(x in {".", ".."} or x.startswith(".") for x in rel.parts)
        or rel.suffix != ".py"
    ):
        return None
    descriptor = None
    try:
        flags = (
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_DIRECTORY", 0)
        )
        descriptor = os.open(root, flags)
        for part in rel.parts[:-1]:
            child = os.open(part, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        file = os.open(
            rel.parts[-1], os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=descriptor
        )
        try:
            info = os.fstat(file)
            if not stat.S_ISREG(info.st_mode) or info.st_size > min(
                MAX_FILE, remaining
            ):
                return None
            blocks = bytearray()
            while len(blocks) <= min(MAX_FILE, remaining):
                chunk = os.read(
                    file, min(65536, min(MAX_FILE, remaining) + 1 - len(blocks))
                )
                if not chunk:
                    break
                blocks.extend(chunk)
            if len(blocks) > min(MAX_FILE, remaining):
                return None
            return blocks.decode("utf-8")
        finally:
            os.close(file)
    except (OSError, UnicodeError, ValueError):
        return None
    finally:
        if descriptor is not None:
            os.close(descriptor)


def _paths(root: Path, context: dict, callable_name: str):
    seen = set()
    initial = list(context.get("entry_points", []))[:25]
    modules = callable_name.split(".")[:-1]
    modules += [str(context.get("name", "")).replace("-", "_")]
    for module in modules:
        if re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", module):
            name = module.replace(".", "/")
            initial.extend(
                [
                    "src/" + name + "/__init__.py",
                    name + "/__init__.py",
                    "src/" + name + ".py",
                    name + ".py",
                ]
            )
    files = [x for x in context.get("files", [])[:500] if str(x).endswith(".py")]
    files.sort(
        key=lambda name: (
            any(x in SKIP for x in PurePosixPath(name).parts),
            callable_name.split(".")[-1] not in name,
            not name.startswith("src/"),
            len(PurePosixPath(name).parts),
            name,
        )
    )
    for name in [*initial, *files]:
        if name not in seen:
            seen.add(name)
            yield name
    # Bounded metadata fallback for sparse contexts. No symlink directories.
    pending = [(root, 0)]
    entries = 0
    while pending and entries < 2048:
        directory, depth = pending.pop(0)
        try:
            with os.scandir(directory) as iterator:
                for item in iterator:
                    entries += 1
                    if entries > 2048:
                        return
                    if (
                        item.name.startswith(".")
                        or item.name in SKIP
                        or item.is_symlink()
                    ):
                        continue
                    if item.is_file(follow_symlinks=False) and item.name.endswith(
                        ".py"
                    ):
                        name = str(Path(item.path).relative_to(root))
                        if name not in seen:
                            seen.add(name)
                            yield name
                    elif depth < 6 and item.is_dir(follow_symlinks=False):
                        pending.append((Path(item.path), depth + 1))
        except OSError:
            continue


def _reference(tree: ast.Module, function, relative: str) -> str:
    annotations = [
        x.annotation
        for x in [
            *function.args.posonlyargs,
            *function.args.args,
            *function.args.kwonlyargs,
        ]
        if x.annotation is not None
    ]
    annotations += [
        x.annotation
        for x in [function.args.vararg, function.args.kwarg]
        if x is not None and x.annotation is not None
    ]
    if function.returns is not None:
        annotations.append(function.returns)
    names = {
        name
        for node in annotations
        for name in re.findall(r"\b[A-Za-z_]\w*\b", ast.unparse(node))
    }
    imports = []
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            selected = [
                x for x in node.names if (x.asname or x.name.split(".")[0]) in names
            ]
            if selected:
                filtered = (
                    ast.Import(names=selected)
                    if isinstance(node, ast.Import)
                    else ast.ImportFrom(
                        module=node.module, names=selected, level=node.level
                    )
                )
                imports.append(ast.unparse(filtered))
    signature = (
        ("async " if isinstance(function, ast.AsyncFunctionDef) else "")
        + "def "
        + function.name
        + "("
        + ast.unparse(function.args)
        + ")"
    )
    if function.returns is not None:
        signature += " -> " + ast.unparse(function.returns)
    signature += ":"
    if len(signature) > 900:
        signature = signature[:880] + " ... [truncated]"
    doc = " ".join((ast.get_docstring(function, clean=True) or "[none]").split())[:240]
    return "\n".join(
        [
            relative.replace("\n", "\\n").replace("\r", "\\r")
            + ":"
            + str(function.lineno),
            *[line[:200] for line in imports[:2]],
            signature,
            "Docstring: " + doc,
        ]
    )


def source_api_reference(root: Path, context: dict, error: str) -> str:
    """Return at most two real definitions for an observed argument TypeError."""
    name = _callable(error)
    root = Path(root)
    if not name or root.is_symlink() or not root.is_dir():
        return ""
    function_name = name.rsplit(".", 1)[-1]
    remaining, scanned, matches = MAX_BYTES, 0, []
    for relative in _paths(root, context, name):
        if scanned >= MAX_FILES or remaining <= 0:
            break
        source = _read(root, relative, remaining)
        if source is None:
            continue
        scanned += 1
        remaining -= len(source.encode("utf-8"))
        try:
            tree = ast.parse(source)
        except (SyntaxError, ValueError, RecursionError):
            continue
        for node in ast.walk(tree):
            if (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == function_name
            ):
                matches.append(_reference(tree, node, relative))
                if len(matches) == 2:
                    break
        if len(matches) == 2:
            break
    if not matches:
        return ""
    return (
        "Actual source definitions for the observed "
        + name
        + " argument error (read as data, never executed):\n\n"
        + "\n\n".join(matches)
    )[:MAX_REFERENCE]


def _source_identity(source: str) -> dict:
    try:
        tree = ast.parse(normalize_python_source(source))
        return {
            "python_ast": ast.dump(tree, annotate_fields=True, include_attributes=False)
        }
    except (SyntaxError, ValueError, RecursionError):
        return {"invalid_python": source.strip()}


def _command_identity(command: str, *, inline_python: bool = False) -> dict:
    if inline_python:
        try:
            parts = shlex.split(command)
            prefix = shlex.join(parts[:3])
            source = extract_python_source(prefix)
            canonical = (
                python_snippet_command(source, explicit=True)
                if source is not None
                else ""
            )
            if (
                canonical
                and prefix == canonical
                and command.startswith(canonical)
                and (
                    len(command) == len(canonical) or command[len(canonical)].isspace()
                )
            ):
                return _source_identity(source) | {
                    "argv_shell": command[len(canonical) :]
                }
        except (ValueError, IndexError):
            pass
    # Shell quoting/expansion is behavior, so preserve the original command.
    return {"shell": command}


def execution_plan_identity(plan) -> str:
    """Ignore narration, expected strings and Python comments when comparing repairs."""
    value = plan.model_dump() if hasattr(plan, "model_dump") else plan
    demos = []
    for demo in value.get("demos", []):
        demos.append(
            _source_identity(demo["python"]) | {"argv_shell": ""}
            if demo.get("python") is not None
            else _command_identity(demo.get("command") or "", inline_python=True)
        )
    payload = {
        "project_type": value.get("project_type"),
        "install": [_command_identity(x) for x in value.get("install", [])],
        "demos": demos,
        "files": {
            name: content for name, content in sorted(value.get("files", {}).items())
        },
    }
    if value.get("project_type") == "web app":
        payload.update(
            server=_command_identity(value.get("server") or ""),
            port=value.get("port"),
            path=value.get("path", "/"),
            interactions=[
                {name: item.get(name, "") for name in ["action", "selector", "value"]}
                for item in value.get("interactions", [])
            ],
        )
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
