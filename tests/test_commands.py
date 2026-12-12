from repo2demo.commands import python_snippet_command


def test_python_examples_are_explicit_commands_without_host_execution(tmp_path):
    target = tmp_path / "must-not-exist"
    source = (
        "from pathlib import Path\nPath("
        + repr(str(target))
        + ").write_text('never on host')"
    )
    command = python_snippet_command(source)
    assert command.startswith("python -c ") and "ast.Interactive" in command
    assert not target.exists()


def test_double_escaped_newline_is_normalized():
    source = "import math" + "\\\\n" + "math.sqrt(9)"
    result = python_snippet_command(source)
    assert "python -c" in result and "math.sqrt(9)" in result


def test_shell_commands_stay_shell_commands():
    assert python_snippet_command("python -c 'print(1)'") == "python -c 'print(1)'"
