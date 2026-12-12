"""Turn Python library examples into explicit container commands, without host execution."""

from __future__ import annotations

import ast
import re
import shlex


def python_snippet_command(command: str) -> str:
    source = command.strip()
    if not source.startswith(("import ", "from ", "def ", "class ", "@", ">>>")):
        return command
    if source.startswith(">>>"):
        source = re.sub(r"\\+n", "\n", source)
        source = "\n".join(
            line[4:]
            for line in source.splitlines()
            if line.startswith((">>> ", "... "))
        )
    try:
        ast.parse(source)
    except SyntaxError:
        source = re.sub(r"\\+n", "\n", source)
        source = re.sub(r"\\+t", "\t", source)
        try:
            ast.parse(source)
        except SyntaxError as exc:
            raise ValueError(
                "Invalid Python snippet; provide valid source or an explicit python command"
            ) from exc
    # CPython single-statement mode displays expression results exactly like its REPL.
    # The source is a string here; compile/exec happens only inside the container.
    runner = (
        "import ast; _r2d_scope={'__name__':'__main__'}; "
        "_r2d_source=" + repr(source) + "; "
        "[exec(compile(ast.Interactive(body=[node]),'<repo2demo-snippet>','single'),_r2d_scope) "
        "for node in ast.parse(_r2d_source).body]"
    )
    result = "python -c " + shlex.quote(runner)
    if len(result) > 5000:
        raise ValueError("Python snippet exceeds the bounded command length")
    return result


def validate_inline_python(command: str) -> None:
    """Catch literal python -c syntax errors by parsing only, never running code."""
    if not re.match(
        r"^(?:/output/venv/bin/)?python(?:3(?:\.11)?)?\s+-c\s", command.strip()
    ):
        return
    try:
        parts = shlex.split(command)
    except ValueError as exc:
        raise ValueError(
            "Unbalanced python -c shell quotes; use a raw multiline Python snippet"
        ) from exc
    if len(parts) < 3 or "$" in parts[2] or "`" in parts[2]:
        return
    try:
        ast.parse(parts[2])
    except SyntaxError as exc:
        raise ValueError(
            f"Invalid python -c syntax at line {exc.lineno}: {exc.msg}. "
            "Use a raw multiline Python snippet with real newlines and indentation; "
            "decorators and function definitions cannot follow a semicolon."
        ) from exc
