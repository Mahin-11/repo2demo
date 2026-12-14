import json

from repo2demo import pipeline
from repo2demo.llm import LLM
from repo2demo.narrate import narrate


def test_preflight_failure_is_returned_and_persisted(monkeypatch, tmp_path):
    def unavailable():
        raise RuntimeError("data_directory: configured drive is unavailable")

    monkeypatch.setattr(pipeline, "check_disk", unavailable)
    result = pipeline.run("https://github.com/owner/repo", tmp_path)
    assert result["success"] is False
    assert result["failure_category"] == "infrastructure unavailable"
    assert json.loads((tmp_path / "result.json").read_text())["success"] is False


def test_api_cache_identity_changes_with_model_and_endpoint_without_keys(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-" + "z" * 30)
    monkeypatch.setenv("OPENAI_BASE_URL", "https://first.example/v1")
    monkeypatch.setenv("REPO2DEMO_API_MODEL", "first-model")
    first = LLM("openai").identity()
    monkeypatch.setenv("REPO2DEMO_API_MODEL", "second-model")
    assert LLM("openai").identity() != first
    monkeypatch.setenv("OPENAI_BASE_URL", "https://second.example/v1")
    assert LLM("openai").identity() != first
    assert "z" * 30 not in json.dumps(first)


def test_local_model_file_change_invalidates_cache(monkeypatch, tmp_path):
    (tmp_path / "config.json").write_text("{}")
    monkeypatch.setenv("REPO2DEMO_MODEL", str(tmp_path))
    first = LLM().identity()
    (tmp_path / "config.json").write_text('{"model_type": "changed"}')
    assert LLM().identity() != first


def test_caption_repair_removes_rejected_candidates_and_keeps_real_pass_rate():
    class Reviewer:
        def __init__(self):
            self.payloads = []

        def complete(self, kind, payload, limit):
            if kind == "narrate":
                self.payloads.append([row["id"] for row in payload["evidence"]])
                line = payload["evidence"][-1]
                cap = {
                    "text": line["text"],
                    "quote": line["text"],
                    "line_ids": [line["id"]],
                }
                return {"title": "example", "outro": "source", "captions": [cap] * 3}
            valid = payload["captions"][0]["line_ids"] == ["L1"]
            return {
                "supported": [valid] * 3,
                "reasons": ["observed" if valid else "rejected"] * 3,
            }

    llm = Reviewer()
    result, report = narrate(
        llm,
        {"name": "example", "source": "source"},
        [
            {"id": "L1", "text": "actual transformation"},
            {"id": "L2", "text": "ambiguous output"},
        ],
    )
    assert llm.payloads == [["L1", "L2"], ["L1"]]
    assert result.captions[0].line_ids == ["L1"]
    assert report["pass_rate"] == 0.5 and report["final_pass_rate"] == 1.0


def test_quoted_source_assignment_cannot_hide_the_actual_executed_code():
    import shlex
    from repo2demo.commands import extract_python_source, python_snippet_command

    source = "import project\nprint(project.transform(3))"
    fake = "_r2d_source=" + repr(source) + "; print('fake result')"
    assert extract_python_source("python -c " + shlex.quote(fake)) == fake
    assert extract_python_source(python_snippet_command(source)) == source


def test_noop_python_is_rejected_before_install_but_web_smoke_is_allowed():
    import pytest
    from pydantic import ValidationError
    from repo2demo.models import Plan

    base = {
        "project_type": "Python library",
        "install": [],
        "story": "actual operation",
        "demos": [
            {"python": "pass", "expected": "output", "success_contains": ["output"]}
        ],
    }
    with pytest.raises(ValidationError, match="No runnable entry point"):
        Plan.model_validate(base)
    web = base | {
        "project_type": "web app",
        "server": "python app.py",
        "interactions": [{"action": "click", "selector": "button"}] * 2,
    }
    assert Plan.model_validate(web).server == "python app.py"


def test_repairs_keep_root_cause_when_installer_tail_is_generic():
    from repo2demo.diagnostics import failure_excerpt

    root = "error: [Errno 1] Operation not permitted: /tmp/pkg/._PKG-INFO"
    events = [{"kind": "output", "data": root + "\n" + ("generic pip advice\n" * 300)}]
    message = "metadata-generation-failed\n" + ("generic pip advice\n" * 300)
    result = failure_excerpt(message, events)
    assert "._PKG-INFO" in result and "[Errno 1]" in result
    assert len(result) <= 3600


def test_binary_placeholder_is_not_a_valid_generated_fixture():
    import pytest
    from pydantic import ValidationError
    from repo2demo.models import Plan

    with pytest.raises(ValidationError, match="placeholder media"):
        Plan(
            project_type="CLI",
            install=[],
            demos=[
                {
                    "command": "tool /output/demo/game.mp4",
                    "expected": "frames",
                    "success_contains": ["frames"],
                }
            ],
            story="process video",
            files={"game.mp4": "placeholder"},
        )
