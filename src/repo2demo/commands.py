"""Transport Python examples as data; target code runs only inside Docker."""

from __future__ import annotations

import ast
import io
import re
import shlex
import tokenize


def normalize_python_source(source: str) -> str:
    """Recover encoded layout outside string literals without rewriting their data."""
    source = source.strip()
    if source.startswith(">>>"):
        source = "\n".join(
            line[4:]
            for line in source.splitlines()
            if line.startswith((">>> ", "... "))
        )
    try:
        ast.parse(source)
        return source
    except SyntaxError as initial:
        offsets = [0]
        for line in source.splitlines(keepends=True):
            offsets.append(offsets[-1] + len(line))
        protected = []
        try:
            for token in tokenize.generate_tokens(io.StringIO(source).readline):
                if token.type == tokenize.STRING:
                    protected.append(
                        (
                            offsets[token.start[0] - 1] + token.start[1],
                            offsets[token.end[0] - 1] + token.end[1],
                        )
                    )
                if token.type == tokenize.ERRORTOKEN and token.string in {"'", '"'}:
                    raise ValueError(
                        "Unterminated Python string; provide its source in the python field"
                    ) from initial
        except (tokenize.TokenError, IndentationError) as exc:
            if "string" in str(exc):
                raise ValueError(
                    "Unterminated Python string; provide valid source in the python field"
                ) from exc

        def layout(match):
            if any(start <= match.start() < end for start, end in protected):
                return match.group()
            return "\n" if match.group()[-1] == "n" else "\t"

        recovered = re.sub(r"\\+[nt]", layout, source)
        try:
            ast.parse(recovered)
        except SyntaxError as exc:
            raise ValueError(
                f"Invalid Python snippet at line {exc.lineno}: {exc.msg}. Use the python field with real newlines and indentation."
            ) from exc
        return recovered


def python_snippet_command(command: str, *, explicit: bool = False) -> str:
    source = command.strip()
    if not explicit and not (
        source.startswith(
            (
                "import ",
                "from ",
                "def ",
                "class ",
                "@",
                ">>>",
                "with ",
                "assert ",
                "try:",
            )
        )
        or re.match(r"print\s*\(", source)
    ):
        return command
    source = normalize_python_source(source)
    # Compile one module, preserving future imports and normal scope. Display only
    # top-level expression values, as the Python REPL does. This wrapper is data
    # on the host; both AST transformation and exec occur inside the container.
    runner = (
        "import ast,sys\n"
        "_r2d_scope={'__name__':'__main__','_repo2demo_display':sys.displayhook}\n"
        "_r2d_source=" + repr(source) + "\n"
        "_r2d_tree=ast.parse(_r2d_source)\n"
        "for _r2d_index,_r2d_node in enumerate(_r2d_tree.body):\n"
        " if isinstance(_r2d_node,ast.Expr) and not (_r2d_index==0 and isinstance(_r2d_node.value,ast.Constant) and isinstance(_r2d_node.value.value,str)):\n"
        "  _r2d_tree.body[_r2d_index]=ast.copy_location(ast.Expr(ast.Call(ast.Name('_repo2demo_display',ast.Load()),[_r2d_node.value],[])),_r2d_node)\n"
        "exec(compile(ast.fix_missing_locations(_r2d_tree),'<repo2demo-snippet>','exec'),_r2d_scope)"
    )
    result = "python -c " + shlex.quote(runner)
    if len(result) > 5000:
        raise ValueError("Python snippet exceeds the bounded command length")
    return result


def validate_inline_python(command: str) -> None:
    """Parse literal Python only. Never import or execute target code on the host."""
    if not re.match(
        r"^(?:/output/venv/bin/)?python(?:3(?:\.11)?)?\s+-c\s", command.strip()
    ):
        return
    try:
        parts = shlex.split(command)
    except ValueError as exc:
        raise ValueError(
            "Unbalanced python -c shell quotes; use a raw multiline Python snippet in the python field"
        ) from exc
    if len(parts) < 3 or "$" in parts[2] or "`" in parts[2]:
        return
    try:
        ast.parse(parts[2])
    except SyntaxError as exc:
        raise ValueError(
            f"Invalid python -c syntax at line {exc.lineno}: {exc.msg}. Use a raw multiline Python snippet in the python field with real newlines and indentation."
        ) from exc


def extract_python_source(command: str) -> str | None:
    """Read literal source for auditing; never evaluate or execute it."""
    try:
        parts = shlex.split(command)
    except ValueError:
        return None
    if (
        len(parts) < 3
        or not re.fullmatch(r"(?:/output/venv/bin/)?python(?:3(?:\.11)?)?", parts[0])
        or parts[1] != "-c"
    ):
        return None
    try:
        tree = ast.parse(parts[2])
    except SyntaxError:
        return None
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "_r2d_source"
                for target in node.targets
            )
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            original = node.value.value
            # An assignment can merely quote code that never executes. Unwrap
            # only the exact immutable adapter emitted by this module.
            try:
                canonical = python_snippet_command(original, explicit=True)
            except ValueError:
                return parts[2]
            if command.strip() == canonical:
                return original
    return parts[2]
