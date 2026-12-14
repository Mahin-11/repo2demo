"""Readable presentation must never substitute different executed source."""

import shlex
from pathlib import Path

from repo2demo.commands import python_snippet_command
from repo2demo.execute import terminal_display_commands


def test_canonical_snippet_displays_exact_source_without_running_it(tmp_path):
    marker = tmp_path / "must-not-run"
    source = f"from pathlib import Path\nPath({str(marker)!r}).write_text('container only')\nprint('value')"
    command = python_snippet_command(source, explicit=True)
    assert terminal_display_commands([command]) == [
        "Python snippet (expressions displayed):\r\n" + source.replace("\n", "\r\n")
    ]
    assert not marker.exists()
    assert "exec(compile" in command


def test_arbitrary_shell_and_spoofed_adapter_do_not_override_display():
    spoofed = "python -c " + shlex.quote("_r2d_source='print(999)'\nprint('actual')")
    canonical = python_snippet_command("print('canonical')", explicit=True)
    commands = [
        "printf actual",
        "python -c 'print(7)'",
        spoofed,
        canonical + "; printf extra",
    ]
    assert terminal_display_commands(commands) == [None] * len(commands)


def test_source_display_is_bounded_after_line_ending_normalization():
    source = "print('" + "x" * 3500 + "')"
    command = python_snippet_command(source, explicit=True)
    display = terminal_display_commands([command])[0]
    assert display is not None and len(display) <= 6000


def test_execution_metadata_retains_exact_command(monkeypatch, tmp_path):
    import time

    import repo2demo.execute as execution
    from repo2demo.models import Plan

    source = "import math\nmath.sqrt(81)"
    plan = Plan.model_validate(
        {
            "project_type": "Python library",
            "install": [],
            "story": "Calculate one value",
            "demos": [
                {"python": source, "expected": "9.0", "success_contains": ["9.0"]}
            ],
        }
    )
    folder = tmp_path / "sandbox"
    (folder / "repo").mkdir(parents=True)
    calls = []

    def trusted_recorder_stub(folder: Path, script, payload, **kwargs):
        calls.append((payload, kwargs["stage"]))
        if kwargs["stage"] == "install":
            return []
        return [
            {
                "kind": "command",
                "t": 0.0,
                "index": 0,
                "data": payload["display_commands"][0] + "\r\n",
            },
            {"kind": "output", "t": 0.5, "index": 0, "data": "9.0\r\n"},
            {"kind": "exit", "t": 0.6, "index": 0, "data": "", "code": 0},
        ]

    monkeypatch.setattr(execution, "capture", trusted_recorder_stub)
    result = execution.run_plan(plan, folder, time.monotonic() + 5)
    assert result["executed_commands"] == [plan.demos[0].command]
    assert calls[0][1] == "install" and isinstance(calls[0][0], list)
    assert calls[1][0]["commands"] == result["executed_commands"]
    assert result["evidence"] == [
        {"id": "L0001", "t": 0.5, "command": 0, "text": "9.0", "kind": "output"}
    ]
