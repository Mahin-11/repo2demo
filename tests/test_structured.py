import pytest

from repo2demo.plan import PlanError, make_plan, readme_evidence
from repo2demo.structured import generation_schema


def test_narration_constraints_use_only_observed_evidence():
    schema = generation_schema(
        "narrate",
        {
            "name": "repo",
            "source": "source",
            "evidence": [{"id": "L0001", "text": "actual output"}],
        },
    )
    assert set(schema["properties"]) == {"line_ids"}
    selection = schema["properties"]["line_ids"]
    assert selection["items"] == {"type": "string", "enum": ["L0001"]}
    assert selection["minItems"] == 3 and selection["maxItems"] == 6
    assert schema["additionalProperties"] is False


def test_rejected_candidate_is_available_for_repair():
    candidate = {
        "project_type": "CLI",
        "install": [],
        "demos": [
            {"command": "tool --help", "expected": "help", "success_contains": ["help"]}
        ],
        "story": "bad plan",
    }

    class Backend:
        def complete(self, *args):
            return candidate

    context = {
        "source": "source",
        "sha": "a" * 40,
        "name": "repo",
        "entry_points": [],
        "files": [],
        "documents": {},
    }
    with pytest.raises(PlanError) as error:
        make_plan(Backend(), context)
    assert error.value.candidate == candidate


def test_readme_code_survives_badge_noise():
    text = (
        "![badge](https://example.test/image)\n" * 100
        + "```python\nprint('real example')\n```"
    )
    assert "print('real example')" in readme_evidence(text)
