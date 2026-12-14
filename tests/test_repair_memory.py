"""Repair memory is exercised through the three-attempt controller, without target execution."""

import json

from repo2demo import pipeline
from repo2demo.execute import SandboxError


def test_third_repair_keeps_source_signature_and_latest_actual_name_error(
    monkeypatch, tmp_path
):
    root = tmp_path / "source"
    package = root / "fixture_api"
    package.mkdir(parents=True)
    marker = tmp_path / "target-module-must-not-run-on-host"
    secret = "sk-" + "x" * 24
    (package / "mode.py").write_text("class Mode:\n    pass\n")
    (package / "__init__.py").write_text(
        "from pathlib import Path\n"
        + "Path("
        + repr(str(marker))
        + ").write_text('bad')\n"
        + "from fixture_api.mode import Mode\n"
        + "def format_text(text: str, *, mode: Mode) -> str:\n"
        + '    """Usage: import fixture_api; mode=fixture_api.Mode(). '
        + "Unrelated CUDA documentation. api_key="
        + secret
        + '."""\n'
        + "    return text\n"
    )
    identity = "https://github.com/example/repair-memory-fixture"
    context = {
        "source": identity,
        "name": "fixture_api",
        "sha": "a" * 40,
        "source_digest": "fixture-only",
        "files": ["fixture_api/__init__.py", "fixture_api/mode.py"],
        "entry_points": ["fixture_api/__init__.py"],
        "documents": {},
    }
    sources = [
        "import fixture_api\nprint(fixture_api.format_text('value', line_length=80))",
        "from fixture_api import format_text\nprint(format_text('value', mode=fixture_api.Mode()))",
        "import fixture_api\nprint(fixture_api.format_text('value', mode=fixture_api.Mode()))",
    ]
    generic_trailer = "\nGeneric pip advice: consult the tool documentation." * 80
    errors = [
        "TypeError: format_text() got an unexpected keyword argument 'line_length'"
        + generic_trailer,
        "NameError: name 'fixture_api' is not defined [root-cause-kept]"
        + generic_trailer,
        "ValueError: isolated fixture completed",
    ]

    class FixtureLLM:
        model = "fixture-only-no-inference"
        keep_warm = False

        def __init__(self):
            self.inputs = []

        def identity(self):
            return {"backend": "fixture-only"}

        def release(self, *, force=False):
            pass

        def complete(self, name, payload, max_tokens):
            assert name == "plan"
            self.inputs.append(json.loads(json.dumps(payload)))
            return {
                "project_type": "Python library",
                "install": [],
                "story": "Repair a source API call",
                "demos": [
                    {
                        "python": sources[len(self.inputs) - 1],
                        "expected": "value",
                        "success_contains": ["value"],
                    }
                ],
            }

    llm = FixtureLLM()
    execution_calls = []

    def failed_execution(plan, folder, deadline):
        message = errors[len(execution_calls)]
        execution_calls.append(message)
        raise SandboxError(
            message,
            "run",
            [{"kind": "output", "index": 0, "t": 0.1, "data": message + "\n"}],
        )

    monkeypatch.setattr(pipeline, "DATA", tmp_path / "data")
    monkeypatch.setattr(pipeline, "check_disk", lambda: None)
    monkeypatch.setattr(pipeline, "ingest", lambda *args: (root, context))
    monkeypatch.setattr(pipeline, "fingerprint", lambda *args: "fixture-only")
    monkeypatch.setattr(
        pipeline,
        "snapshot",
        lambda source, destination, **kwargs: destination.mkdir(parents=True),
    )
    monkeypatch.setattr(pipeline, "run_plan", failed_execution)
    result = pipeline.run(identity, tmp_path / "out", force=True, timeout=10, llm=llm)
    assert len(llm.inputs) == 3 and len(execution_calls) == 3
    error = llm.inputs[2]["error"]
    assert "def format_text(text: str, *, mode: Mode) -> str:" in error
    assert (
        "from fixture_api.mode import Mode" in error and "import fixture_api" in error
    )
    assert error.count("def format_text(") == 1
    assert "NameError: name 'fixture_api' is not defined" in error[:600]
    assert "[root-cause-kept]" in error[:600]
    assert "line_length" in error and "TypeError" in error
    assert len(error) <= 2600
    assert secret not in json.dumps(llm.inputs) + json.dumps(result)
    assert "[REDACTED]" in error
    assert all(row["failure_category"] == "unclear" for row in result["attempt_log"])
    assert not marker.exists()
