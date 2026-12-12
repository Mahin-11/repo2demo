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
