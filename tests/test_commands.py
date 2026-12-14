from repo2demo.commands import python_snippet_command


def test_python_examples_are_explicit_commands_without_host_execution(tmp_path):
    target = tmp_path / "must-not-exist"
    source = (
        "from pathlib import Path\nPath("
        + repr(str(target))
        + ").write_text('never on host')"
    )
    command = python_snippet_command(source)
    assert command.startswith("python -c ") and "sys.displayhook" in command
    assert not target.exists()


def test_double_escaped_newline_is_normalized():
    source = "import math" + "\\\\n" + "math.sqrt(9)"
    result = python_snippet_command(source)
    assert "python -c" in result and "math.sqrt(9)" in result


def test_shell_commands_stay_shell_commands():
    assert python_snippet_command("python -c 'print(1)'") == "python -c 'print(1)'"


def test_invalid_inline_python_is_rejected_before_container_start():
    import pytest

    from repo2demo.commands import validate_inline_python

    with pytest.raises(ValueError, match="raw multiline Python"):
        validate_inline_python(
            'python -c "from typer import Typer; app=Typer(); @app.command(); def hello(): print(1)"'
        )
    validate_inline_python("python -c 'print(1)' ")
    validate_inline_python("python -m example")


def test_inline_python_validation_never_executes(tmp_path):
    import shlex

    from repo2demo.commands import validate_inline_python

    path = tmp_path / "must-not-exist"
    source = "from pathlib import Path;Path(" + repr(str(path)) + ").write_text('bad')"
    validate_inline_python("python -c " + shlex.quote(source))
    assert not path.exists()
