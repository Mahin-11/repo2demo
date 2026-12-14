"""Prediction limits constrain actual generated JSON without restricting source."""

import json
import re

import pytest

from repo2demo.commands import extract_python_source
from repo2demo.models import Plan
from repo2demo.plan import make_plan
from repo2demo.structured import generation_schema


@pytest.fixture(scope="module")
def plan_regex():
    compiler = pytest.importorskip("outlines_core.json_schema")
    return re.compile(
        compiler.build_regex_from_schema(json.dumps(generation_schema("plan", {})))
    )


def candidate(
    field="python", transport="print(sum([1, 2]))", expected="3", success="3"
):
    return {
        "project_type": "Python library" if field == "python" else "CLI",
        "install": [],
        "demos": [
            {field: transport, "expected": expected, "success_contains": [success]}
        ],
        "story": "Execute a real operation",
    }


@pytest.mark.parametrize("field", ["expected", "success"])
@pytest.mark.parametrize("character", ["x", "\n"])
def test_actual_outlines_regex_bounds_plain_and_escaped_predictions(
    plan_regex, field, character
):
    assert plan_regex.fullmatch(json.dumps(candidate(**{field: character * 100})))
    assert not plan_regex.fullmatch(json.dumps(candidate(**{field: character * 101})))


def test_prediction_bounds_preserve_long_raw_source_and_command_transport(plan_regex):
    source = (
        "message = 'literal \\\\n remains'\n"
        + "# source evidence\n" * 100
        + "print(sum([1, 2]))"
    )
    command = "tool --value '" + "value" * 100 + "'"
    for field, transport in [("python", source), ("command", command)]:
        raw = candidate(field=field, transport=transport)
        assert len(transport) > 100 and plan_regex.fullmatch(json.dumps(raw))
        plan = Plan.model_validate(raw)
        assert (
            extract_python_source(plan.demos[0].command)
            if field == "python"
            else plan.demos[0].command
        ) == transport


def test_malformed_json_error_requests_repair_without_a_previous_candidate():
    class FixtureLLM:
        def complete(self, name, payload, max_tokens):
            self.payload = payload
            return candidate()

    context = {
        "source": "https://github.com/example/bounds-fixture",
        "sha": "a" * 40,
        "name": "fixture",
        "entry_points": [],
        "files": [],
        "documents": {},
    }
    llm = FixtureLLM()
    make_plan(llm, context)
    assert "REPAIR REQUIRED" not in llm.payload["task"]
    error = "JSONDecodeError: expecting ',' delimiter in truncated plan"
    make_plan(llm, context, error=error)
    assert llm.payload["previous_plan"] is None and llm.payload["error"] == error
    assert "REPAIR REQUIRED" in llm.payload["task"]


def test_constrained_decoder_emits_transport_before_output_predictions(plan_regex):
    for field in ("python", "command"):
        source_first = candidate(field=field)
        output_first = candidate(field=field)
        item = output_first["demos"][0]
        transport = item.pop(field)
        item[field] = transport
        assert plan_regex.fullmatch(json.dumps(source_first))
        assert not plan_regex.fullmatch(json.dumps(output_first))
        assert Plan.model_validate(source_first) == Plan.model_validate(output_first)


def test_generation_focuses_on_one_demo_while_public_plan_still_accepts_two(plan_regex):
    raw = candidate()
    raw["demos"] *= 2
    assert len(Plan.model_validate(raw).demos) == 2
    assert not plan_regex.fullmatch(json.dumps(raw))
