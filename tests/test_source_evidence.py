"""Source evidence must survive ingest and the planner's bounded context."""

import hashlib
import importlib

from repo2demo.plan import make_plan


def test_ingest_passes_full_index_and_skips_entry_prefix_with_api_outline(
    monkeypatch, tmp_path
):
    ingest = importlib.import_module("repo2demo.ingest")
    identity = "https://github.com/example/source-evidence-fixture"
    data = tmp_path / "data"
    root = (
        data / "clones" / hashlib.sha256((identity + "HEAD").encode()).hexdigest()[:16]
    )
    root.mkdir(parents=True)
    paths = []
    for number in range(501):
        path = root / f"module_{number}.py"
        path.write_text("# inert source fixture")
        paths.append(path)
    seen = []
    monkeypatch.setattr(ingest, "DATA", data)
    monkeypatch.setattr(ingest, "check_disk", lambda: None)
    monkeypatch.setattr(ingest, "host", lambda *args, **kwargs: "a" * 40)
    monkeypatch.setattr(ingest, "source_files", lambda root: iter(paths))
    monkeypatch.setattr(ingest, "find_entry_points", lambda *args: ["unread-prefix.py"])
    monkeypatch.setattr(ingest, "find_test_examples", lambda *args: {})
    monkeypatch.setattr(
        ingest,
        "api_outline",
        lambda root, files, entries: seen.append(list(files)) or "actual source API",
    )
    _, context = ingest.ingest(identity)
    assert len(seen[0]) == 501 and "module_500.py" in seen[0]
    assert len(context["files"]) == 500
    assert context["api_outline"] == "actual source API" and context["entry_code"] == {}


def test_planner_keeps_api_evidence_and_existing_runtime_constraints_in_budget():
    class FixtureLLM:
        def complete(self, name, payload, max_tokens):
            self.payload = payload
            return {
                "project_type": "Python library",
                "install": [],
                "story": "Fixture operation",
                "demos": [
                    {
                        "python": "print(sum([1, 2]))",
                        "expected": "3",
                        "success_contains": ["3"],
                    }
                ],
            }

    context = {
        "source": "https://github.com/example/source-evidence-fixture",
        "sha": "a" * 40,
        "name": "fixture",
        "entry_points": ["api.py"],
        "files": ["api.py"],
        "api_outline": "def actual_operation(value):\n" * 100,
        "entry_code": {"api.py": "unhelpful prefix"},
        "documents": {
            "README.md": "README prose " * 500,
            "pyproject.toml": "metadata " * 500,
        },
    }
    llm = FixtureLLM()
    make_plan(llm, context)
    repository = llm.payload["repository"]
    assert repository["api_outline"] == context["api_outline"][:1800]
    assert repository["entry_code"] == {}
    assert sum(map(len, repository["documents"].values())) <= 2600
    task = llm.payload["task"]
    assert "stdin closed" in task and "Demos are OFFLINE" in task
    assert "project_type='web app' and 2-3 actual DOM interactions" in task
    assert "Never start servers or TUI event loops in demos" in task
    assert (
        "print its returned value or response" in task
        and "never print literal startup messages or simulated results" in task
    )
