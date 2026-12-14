"""Artifact delivery must not substitute for a working, observed project feature."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from repo2demo.commands import python_snippet_command
from repo2demo.functionality import FunctionalError, assess_functionality


class Skeptic:
    def __init__(
        self,
        ids=None,
        functional=True,
        reason="The cited output shows the project operation.",
    ):
        self.response = {
            "functional": functional,
            "evidence_ids": ids or ["L0001"],
            "reason": reason,
        }
        self.calls = []

    def complete(self, stage, payload, max_tokens):
        self.calls.append((stage, payload, max_tokens))
        return self.response


def plan(source, project_type="Python library", **kwargs):
    return SimpleNamespace(
        project_type=project_type,
        demos=[SimpleNamespace(command=python_snippet_command(source, explicit=True))],
        files={},
        server=None,
        interactions=[],
        **kwargs,
    )


def context(name="sample_project"):
    return {
        "name": name,
        "source": "https://github.com/example/" + name,
        "sha": "a" * 40,
        "files": [name + "/__init__.py"],
        "documents": {"README.md": "A claim that must never guide the verdict"},
    }


def execution(text="transformed result"):
    return {
        "events": [{"kind": "exit", "code": 0, "t": 1, "index": 0}],
        "evidence": [
            {"id": "L0001", "text": text, "command": 0, "kind": "output", "t": 0.5}
        ],
    }


def test_unused_project_import_and_literal_status_are_rejected_before_llm():
    llm = Skeptic()
    with pytest.raises(FunctionalError, match="imports are unused"):
        assess_functionality(
            llm,
            context(),
            plan("import sample_project\nprint('everything works')"),
            execution("everything works"),
        )
    assert llm.calls == []


def test_route_registration_and_literal_print_do_not_demonstrate_web_behavior():
    source = "from sample_project import Application\napp = Application(__name__)\n@app.route('/')\ndef index():\n    return 'Hello'\nprint('Route configured')"
    with pytest.raises(FunctionalError, match="only prints literal"):
        assess_functionality(
            Skeptic(), context(), plan(source), execution("Route configured")
        )


def test_object_repr_alone_is_rejected():
    with pytest.raises(FunctionalError, match="object representation"):
        assess_functionality(
            Skeptic(),
            context(),
            plan(
                "from sample_project import Application\napp = Application()\nprint(app)"
            ),
            execution("<sample_project.Application object at 0x123abc>"),
        )


def test_uncalled_project_operation_does_not_validate_a_literal_print():
    source = "import sample_project\ndef never_called():\n    return sample_project.transform(3)\nprint('done')"
    with pytest.raises(FunctionalError):
        assess_functionality(Skeptic(), context(), plan(source), execution("done"))


@pytest.mark.parametrize(
    "name,source,text",
    [
        (
            "rich",
            "from rich import print\nprint('[bold red]Hello[/bold red]')",
            "Hello",
        ),
        ("click", "import click\nclick.echo(click.style('Hello', fg='red'))", "Hello"),
        (
            "sample_project",
            "import sample_project\nprint(sample_project.transform(3))",
            "transformed result",
        ),
        (
            "sample_project",
            "import sample_project\ndef run():\n    return sample_project.transform(3)\nprint(run())",
            "transformed result",
        ),
        (
            "sample_project",
            "from sample_project import BaseModel\nclass User(BaseModel):\n    id: int\nprint(User(id='123'))",
            "id=123",
        ),
    ],
)
def test_real_project_api_output_reaches_the_separate_skeptic(name, source, text):
    llm = Skeptic()
    result = assess_functionality(llm, context(name), plan(source), execution(text))
    assert result["functional"] is True
    assert llm.calls[0][0] == "functionality"
    assert llm.calls[0][1]["commands"][0]["python_source"] == source


def test_no_target_code_is_executed_by_ast_analysis(tmp_path):
    target = tmp_path / "must-not-be-created"
    source = (
        "import sample_project\nfrom pathlib import Path\nPath("
        + repr(str(target))
        + ").write_text('bad')\nprint('done')"
    )
    with pytest.raises(FunctionalError):
        assess_functionality(Skeptic(), context(), plan(source), execution("done"))
    assert not target.exists()


def test_readme_story_and_expected_claims_are_not_in_skeptic_payload():
    candidate = plan("import sample_project\nprint(sample_project.transform(3))")
    candidate.story = "Pretend the project is perfect"
    candidate.demos[0].expected = "Invented performance claim"
    llm = Skeptic()
    assess_functionality(llm, context(), candidate, execution())
    payload = str(llm.calls[0][1])
    assert "A claim that must never guide" not in payload
    assert "Pretend the project is perfect" not in payload
    assert "Invented performance claim" not in payload


@pytest.mark.parametrize(
    "response",
    [
        {"functional": "true", "evidence_ids": ["L0001"], "reason": "not a boolean"},
        {"functional": True, "evidence_ids": [], "reason": "no evidence"},
        {"functional": True, "evidence_ids": ["L9999"], "reason": "unknown evidence"},
        {"functional": True, "evidence_ids": ["L0001"], "reason": 12},
        {
            "functional": True,
            "evidence_ids": ["L0001"],
            "reason": "missing strict shape",
            "extra": 1,
        },
    ],
)
def test_ungrounded_or_malformed_verdicts_fail_closed(response):
    llm = Skeptic()
    llm.response = response
    with pytest.raises(FunctionalError):
        assess_functionality(
            llm,
            context(),
            plan("import sample_project\nprint(sample_project.transform(3))"),
            execution(),
        )


def test_fixture_banner_alone_is_not_project_output():
    with pytest.raises(FunctionalError, match="fixture banner alone"):
        assess_functionality(
            Skeptic(),
            context(),
            plan("import sample_project\nsample_project.run()"),
            execution("[repo2demo local HTTP input fixture: 127.0.0.1:8765]"),
        )


def test_skeptic_can_reject_even_a_plausible_operation():
    llm = Skeptic(
        functional=False,
        reason="The command never requests or renders the registered route.",
    )
    with pytest.raises(FunctionalError, match="never requests"):
        assess_functionality(
            llm,
            context(),
            plan("import sample_project\nprint(sample_project.transform(3))"),
            execution(),
        )


def browser_case(changed=True, intermediate=False):
    candidate = SimpleNamespace(
        project_type="web app",
        demos=[SimpleNamespace(command="python -c 'import sample_project'")],
        server="python /output/demo/app.py",
        files={
            "app.py": "import sample_project\napp = sample_project.Application()\napp.run()"
        },
        interactions=[
            {"action": "fill", "selector": "#name"},
            {"action": "click", "selector": "#greet"},
        ],
    )
    body = "Header\nHello, Ada" if changed else "Header\nReady"
    mid = "Header\nTyping" if intermediate else "Header\nReady"
    frames = [
        {
            "kind": "frame",
            "t": 1,
            "data": "Page loaded: Header\nReady",
            "file": "00000.png",
        },
        {"kind": "frame", "t": 2, "data": "fill #name: " + mid, "file": "00001.png"},
        {"kind": "frame", "t": 3, "data": "click #greet: " + body, "file": "00002.png"},
    ]
    rows = [
        {"id": "L0001", "text": "Ready", "kind": "frame", "t": 1, "command": 0},
        {
            "id": "L0002",
            "text": "click #greet: Header",
            "kind": "frame",
            "t": 3,
            "command": 0,
        },
        {
            "id": "L0003",
            "text": "Hello, Ada" if changed else "Ready",
            "kind": "frame",
            "t": 3,
            "command": 0,
        },
    ]
    return candidate, {"events": frames, "evidence": rows}


def test_browser_action_labels_alone_do_not_count_as_state_changes():
    candidate, run = browser_case(False)
    llm = Skeptic()
    with pytest.raises(FunctionalError, match="no resulting application text change"):
        assess_functionality(llm, context(), candidate, run)
    assert llm.calls == []


@pytest.mark.parametrize("intermediate", [False, True])
def test_real_browser_interaction_result_can_pass(intermediate):
    candidate, run = browser_case(True, intermediate)
    result = assess_functionality(Skeptic(["L0003"]), context(), candidate, run)
    assert result["functional"] is True


def test_browser_verdict_must_cite_the_result_not_initial_state_or_unchanged_header():
    candidate, run = browser_case()
    for ids in [["L0001"], ["L0002"]]:
        with pytest.raises(FunctionalError, match="cited evidence does not show"):
            assess_functionality(Skeptic(ids), context(), candidate, run)


def test_literal_preface_cannot_supply_evidence_for_another_real_command():
    candidate = plan("print('starting')")
    candidate.demos.append(
        SimpleNamespace(
            command=python_snippet_command(
                "import sample_project\nprint(sample_project.transform(3))",
                explicit=True,
            )
        )
    )
    run = execution("starting")
    run["evidence"].append(
        {
            "id": "L0002",
            "text": "transformed result",
            "command": 1,
            "kind": "output",
            "t": 1,
        }
    )
    with pytest.raises(FunctionalError):
        assess_functionality(Skeptic(["L0001"]), context(), candidate, run)
    assert (
        assess_functionality(Skeptic(["L0002"]), context(), candidate, run)[
            "functional"
        ]
        is True
    )


@pytest.mark.parametrize(
    "source",
    [
        "from importlib.metadata import version\nprint(version('sample_project'))",
        "from importlib.metadata import version as package_version\nprint(package_version('sample_project'))",
        "import importlib.metadata as md\nprint(md.version('sample_project'))",
        "import importlib_metadata as md\nprint(md.version('sample_project'))",
    ],
)
def test_metadata_aliases_do_not_turn_version_output_into_a_functional_demo(source):
    llm = Skeptic()
    with pytest.raises(FunctionalError, match="Version metadata alone"):
        assess_functionality(llm, context(), plan(source), execution("1.2.3"))
    assert llm.calls == []
