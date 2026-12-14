import json
import time

import pytest
from pydantic import ValidationError

from repo2demo import evaluate, execute
from repo2demo.models import Plan
from repo2demo.pipeline import PROTOCOL


def plan(command="python -c 'print(1)'", marker="predicted tuple"):
    return Plan(
        project_type="Python library",
        install=[],
        demos=[
            {
                "command": command,
                "expected": "one transformation",
                "success_contains": [marker],
            }
        ],
        story="Demonstrate one transformation",
    )


def test_real_plan_validation_rejects_invalid_python_and_quotes():
    for command in (
        'python -c "import x; @x.wrap; def f(): pass"',
        'python -c "print(1)',
    ):
        with pytest.raises(ValidationError, match="multiline Python"):
            plan(command)


def test_wrong_prediction_preserves_actual_successful_execution(monkeypatch, tmp_path):
    monkeypatch.setattr(
        execute,
        "capture",
        lambda folder, script, payload, **kwargs: (
            []
            if kwargs["stage"] == "install"
            else [
                {"kind": "output", "index": 0, "t": 0.1, "data": "[[1, 2], [3, 4]]\n"},
                {"kind": "exit", "index": 0, "t": 0.2, "code": 0, "data": ""},
            ]
        ),
    )
    result = execute.run_plan(plan(), tmp_path, time.monotonic() + 5)
    assert result["evidence"][0]["text"] == "[[1, 2], [3, 4]]"
    assert result["expected_checks"]["all_matched"] is False
    assert result["expected_checks"]["checks"][0]["missing"] == ["predicted tuple"]


def test_no_output_still_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(execute, "capture", lambda *args, **kwargs: [])
    with pytest.raises(execute.SandboxError, match="No visible output"):
        execute.run_plan(plan(), tmp_path, time.monotonic() + 5)


def candidate():
    return {
        "protocol": PROTOCOL,
        "source": "https://github.com/a/b",
        "sha": "a" * 40,
        "video_sha256": "b" * 64,
        "success": True,
        "failure_category": None,
    }


def review(value, verdict=True):
    return {
        "protocol": PROTOCOL,
        "repo": value["source"],
        "sha": value["sha"],
        "video_sha256": value["video_sha256"],
        "functional_success": verdict,
    }


def test_generated_video_requires_exact_functional_review_identity():
    value = candidate()
    assert (
        evaluate.functional_verdict(value, [])["failure_category"]
        == "awaiting functional review"
    )
    good = review(value)
    assert evaluate.functional_verdict(value, [good])["success"] is True
    for changes in (
        {"sha": "c" * 40},
        {"video_sha256": "d" * 64},
        {"protocol": "legacy"},
        {"repo": "https://github.com/wrong/repo"},
    ):
        assert evaluate.functional_verdict(value, [good | changes])["success"] is False
    assert (
        evaluate.functional_verdict(value, [review(value, False)])["failure_category"]
        == "functional review rejected"
    )
    assert not evaluate.functional_verdict(
        value | {"video_sha256": None}, [good | {"video_sha256": None}]
    )["success"]


def test_report_excludes_legacy_and_does_not_credit_unreviewed_artifacts(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(evaluate, "DATA", tmp_path / "data")
    (tmp_path / "eval").mkdir()
    manifest = {
        "repos": [
            {
                "name": "a/b",
                "url": "https://github.com/a/b",
                "sha": "a" * 40,
                "split": "tuning",
            }
        ]
    }
    (tmp_path / "eval/repos.yaml").write_text(json.dumps(manifest))
    target = tmp_path / "data/benchmark/a__b/result.json"
    target.parent.mkdir(parents=True)
    value = candidate() | {
        "protocol": "legacy",
        "attempts": 1,
        "duration_seconds": 1,
        "grounding": None,
    }
    target.write_text(json.dumps(value))
    assert evaluate.report(tmp_path)["tuning"]["completed"] == 0
    value["protocol"] = PROTOCOL
    target.write_text(json.dumps(value))
    summary = evaluate.report(tmp_path)["tuning"]
    assert (
        summary["artifact_successes"] == 1
        and summary["successes"] == 0
        and summary["awaiting_review"] == 1
    )
    (tmp_path / "eval/video-reviews.json").write_text(json.dumps([review(value)]))
    summary = evaluate.report(tmp_path)["tuning"]
    assert summary["successes"] == 1 and summary["awaiting_review"] == 0


def test_silent_web_smoke_can_use_real_browser_evidence(monkeypatch, tmp_path):
    from repo2demo.record import WEB_RUNNER

    def captured(folder, script, payload, **kwargs):
        if kwargs["stage"] == "install":
            return []
        if script == WEB_RUNNER:
            return [
                {
                    "kind": "frame",
                    "index": 0,
                    "t": 0.1,
                    "file": "00000.png",
                    "data": "Page loaded: Hello fixture",
                },
                {"kind": "exit", "index": 0, "t": 0.2, "code": 0, "data": ""},
            ]
        return [{"kind": "exit", "index": 0, "t": 0.1, "code": 0, "data": ""}]

    monkeypatch.setattr(execute, "capture", captured)
    monkeypatch.setattr(execute, "host", lambda *args, **kwargs: "")
    value = {
        "project_type": "web app",
        "install": [],
        "story": "Show a browser interaction",
        "demos": [
            {
                "command": "python -c 'import http.server'",
                "expected": "Hello fixture",
                "success_contains": ["Hello fixture"],
            }
        ],
        "server": "python app.py",
        "interactions": [{"action": "click", "selector": "button"}] * 2,
    }
    result = execute.run_plan(
        Plan.model_validate(value), tmp_path, time.monotonic() + 5
    )
    assert any("Hello fixture" in row["text"] for row in result["evidence"])
    assert result["limits"]["browser_pids"] == 256


def test_browser_caption_follows_current_recorded_screen():
    from repo2demo.compose import caption_at

    caps = [(5.0, "Heading"), (5.0, "Ready"), (11.0, "Hello, Codex")]
    assert caption_at(5.5, 21.0, caps, "Heading Ready") == "Heading"
    assert caption_at(8.0, 21.0, caps, "Heading Ready") == "Ready"
    assert caption_at(12.0, 21.0, caps, "Heading Hello, Codex") == "Hello, Codex"
    assert caption_at(10.0, 21.0, caps, "Heading Hello, Codex") != "Hello, Codex"


def test_source_policy_enforces_cloned_package_without_host_execution(tmp_path):
    marker = tmp_path / "must-not-exist"
    (tmp_path / "setup.py").write_text(
        "from pathlib import Path;Path(" + repr(str(marker)) + ").write_text('bad')"
    )
    value = plan()
    value.install = ["python -m pip install published-release"]
    commands = execute.source_install_commands(value, tmp_path)
    assert commands[-1] == "python -m pip install -e ."
    assert value.install == ["python -m pip install published-release"]
    assert not marker.exists()
    value.install = ["python -m pip install -e ."]
    assert execute.source_install_commands(value, tmp_path) == value.install


def test_tool_only_pyproject_does_not_require_a_distribution(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[tool.ruff]\nline-length=88\n")
    assert execute.installable_python_source(tmp_path) is False
    (tmp_path / "pyproject.toml").write_text('[project]\nname="actual-package"\n')
    assert execute.installable_python_source(tmp_path) is True


@pytest.mark.parametrize(
    "direct,location",
    [
        ("file:///output/repo", "/output/venv/lib/site-packages"),
        (None, "/output/repo/src"),
    ],
)
def test_source_probe_accepts_modern_and_legacy_editable_metadata(
    monkeypatch, capsys, direct, location
):
    import importlib.metadata
    from pathlib import Path

    class Distribution:
        def read_text(self, name):
            return json.dumps({"url": direct}) if direct else None

        def locate_file(self, name):
            return Path(location)

    monkeypatch.setattr(importlib.metadata, "distributions", lambda: [Distribution()])
    # Execute only our trusted stdlib probe against fake metadata, never repo code.
    exec(execute.SOURCE_PROBE, {})
    assert "SOURCE_ORIGIN=file:///output/repo" in capsys.readouterr().out


@pytest.mark.parametrize(
    "direct,location",
    [
        ("file:///output/repox", "/output/venv/lib/site-packages"),
        (None, "/output/venv/lib/site-packages"),
    ],
)
def test_source_probe_rejects_sibling_or_published_metadata(
    monkeypatch, direct, location
):
    import importlib.metadata
    from pathlib import Path

    class Distribution:
        def read_text(self, name):
            return json.dumps({"url": direct}) if direct else None

        def locate_file(self, name):
            return Path(location)

    monkeypatch.setattr(importlib.metadata, "distributions", lambda: [Distribution()])
    with pytest.raises(AssertionError, match="cloned source"):
        exec(execute.SOURCE_PROBE, {})


@pytest.mark.parametrize(
    "url,enabled",
    [
        ("http://localhost:8765/example", True),
        ("http://127.0.0.1:8765/example", True),
        ("http://evil-localhost:8765/example", False),
        ("http://localhost:87650/example", False),
    ],
)
def test_loopback_http_input_fixture_aliases(monkeypatch, tmp_path, url, enabled):
    payloads = []

    def captured(folder, script, payload, **kwargs):
        if kwargs["stage"] == "install":
            return []
        payloads.append(payload)
        return [
            {"kind": "output", "index": 0, "t": 0.1, "data": "actual response\n"},
            {"kind": "exit", "index": 0, "t": 0.2, "code": 0, "data": ""},
        ]

    monkeypatch.setattr(execute, "capture", captured)
    execute.run_plan(plan("http GET " + url), tmp_path, time.monotonic() + 5)
    assert payloads[0]["http_fixture"] is enabled
