"""Compact model selections must still produce fully grounded Narration artifacts."""

import pytest

from repo2demo.narrate import GroundingError, narrate, verify_grounding


CONTEXT = {"name": "example", "source": "https://github.com/example/source"}
LINES = [
    {"id": "L1", "text": "first actual result"},
    {"id": "L2", "text": "second actual result: " + "x" * 190},
]


@pytest.mark.parametrize("count", [3, 6])
def test_known_ids_construct_full_exact_artifact_and_still_call_verifier(count):
    selected = ["L2", "L1"] * 3
    selected = selected[:count]
    calls = []

    class Backend:
        def complete(self, name, payload, max_tokens):
            calls.append(name)
            if name == "narrate":
                return {"line_ids": selected}
            assert name == "verify"
            assert len(payload["captions"]) == count
            by_id = {row["id"]: row["text"] for row in payload["evidence"]}
            assert all(
                cap["text"] == cap["quote"] == by_id[cap["line_ids"][0]][:180]
                for cap in payload["captions"]
            )
            return {
                "supported": [True] * count,
                "reasons": ["Exact observed quote"] * count,
            }

    artifact, report = narrate(Backend(), CONTEXT, LINES)
    assert artifact.title == CONTEXT["name"]
    assert artifact.outro == CONTEXT["source"]
    assert [cap.line_ids for cap in artifact.captions] == [
        [value] for value in selected
    ]
    assert calls == ["narrate", "verify"]
    assert verify_grounding(artifact, LINES, CONTEXT["name"], CONTEXT["source"]) == []
    assert report["proposed"] == report["supported"] == count
    assert report["final_pass_rate"] == 1.0


@pytest.mark.parametrize(
    "selection",
    [
        None,
        {"line_ids": []},
        {"line_ids": ["L1"] * 2},
        {"line_ids": ["L1"] * 7},
        {"line_ids": ["L1", "L2", "unknown"]},
        {"line_ids": ["L1", "L2", 1]},
        {"line_ids": "L1"},
        {"line_ids": ["L1"] * 3, "title": "model invented title"},
    ],
)
def test_invalid_id_selection_is_rejected_before_any_caption_or_verifier(selection):
    calls = []

    class Backend:
        def complete(self, name, payload, max_tokens):
            calls.append(name)
            assert name == "narrate"
            return selection

    with pytest.raises(GroundingError) as failure:
        narrate(Backend(), CONTEXT, LINES)
    assert calls == ["narrate"] * 3
    assert failure.value.report["proposed"] == 0
    assert failure.value.report["supported"] == 0
    assert len(failure.value.report["attempts"]) == 3


def test_independent_verifier_can_reject_known_exact_selection():
    calls = []

    class Backend:
        def complete(self, name, payload, max_tokens):
            calls.append(name)
            if name == "narrate":
                return {"line_ids": ["L1"] * 3}
            return {
                "supported": [False] * 3,
                "reasons": ["Fixture skeptic rejected the caption"] * 3,
            }

    with pytest.raises(GroundingError) as failure:
        narrate(Backend(), CONTEXT, LINES)
    assert "verify" in calls
    assert failure.value.report["pass_rate"] == 0
    assert failure.value.report["final_pass_rate"] is None
    assert any(
        "Independent verifier rejected" in error
        for row in failure.value.report["attempts"]
        for error in row["errors"]
    )
