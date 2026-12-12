from repo2demo.execute import docker_args
from repo2demo.models import Narration
from repo2demo.narrate import verify_grounding
from repo2demo.record import scrub_events


def test_sandbox_flags(tmp_path):
    args = docker_args("test", tmp_path, False)
    for flag, value in [
        ("--user", "1000:1000"),
        ("--network", "none"),
        ("--memory", "1536m"),
        ("--cap-drop", "ALL"),
        ("--log-driver", "none"),
    ]:
        assert args[args.index(flag) + 1] == value
    assert args.count("--mount") == 1
    assert "--privileged" not in args and "--env-file" not in args
    assert "--read-only" in args


def test_chunk_boundary_secret():
    token = "gh" + "p_" + "x" * 36
    data = [
        {"kind": "output", "data": "before " + token[:10], "t": 1, "index": 0},
        {"kind": "output", "data": token[10:] + " after", "t": 2, "index": 0},
    ]
    safe = scrub_events(data)
    assert "".join(x["data"] for x in safe) == "before [REDACTED] after"
    assert [x["t"] for x in safe] == [1, 2]


def narration(text="actual output", quote="actual output", line="L0001"):
    return Narration(
        title="repo",
        outro="https://github.com/a/repo",
        captions=[{"text": text, "quote": quote, "line_ids": [line]}] * 3,
    )


def test_grounding_exact_citations():
    lines = [{"id": "L0001", "text": "actual output", "t": 1, "kind": "output"}]
    assert not verify_grounding(narration(), lines, "repo", "https://github.com/a/repo")
    assert verify_grounding(
        narration(text="10x faster"), lines, "repo", "https://github.com/a/repo"
    )
    assert verify_grounding(narration(quote="invented"), lines, "repo", "https://github.com/a/repo")
    assert verify_grounding(narration(line="L9999"), lines, "repo", "https://github.com/a/repo")
