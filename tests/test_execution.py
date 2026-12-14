import pytest

from repo2demo.execute import docker_args, runtime_identity
from repo2demo.models import Narration
from repo2demo.narrate import verify_grounding
from repo2demo.record import scrub_events


def test_sandbox_flags(tmp_path):
    args = docker_args("test", tmp_path, False)
    for flag, value in [
        ("--user", ":".join(map(str, runtime_identity()))),
        ("--network", "none"),
        ("--memory", "1536m"),
        ("--cap-drop", "ALL"),
        ("--log-driver", "none"),
    ]:
        assert args[args.index(flag) + 1] == value
    assert runtime_identity()[0] > 0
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
    assert verify_grounding(
        narration(quote="invented"), lines, "repo", "https://github.com/a/repo"
    )
    assert verify_grounding(
        narration(line="L9999"), lines, "repo", "https://github.com/a/repo"
    )


def test_build_tools_can_execute_only_in_install_tmpfs(tmp_path):
    install = docker_args("test", tmp_path, True)
    run = docker_args("test", tmp_path, False)
    assert ",exec," in install[install.index("--tmpfs") + 1]
    assert ",noexec," in run[run.index("--tmpfs") + 1]


def test_llm_verifier_cannot_override_false_citations():
    from repo2demo.narrate import GroundingError, narrate

    class Backend:
        def __init__(self):
            self.verifier_calls = 0

        def complete(self, name, payload, max_tokens):
            if name == "verify":
                self.verifier_calls += 1
                return {"supported": [True] * 3, "reasons": ["claimed supported"] * 3}
            return {"line_ids": ["L9999"] * 3}

    backend = Backend()

    with pytest.raises(GroundingError) as failure:
        narrate(
            backend,
            {"name": "repo", "source": "source"},
            [{"id": "L0001", "text": "actual output", "t": 1, "kind": "output"}],
        )
    assert failure.value.report["proposed"] == 0
    assert failure.value.report["supported"] == 0
    assert backend.verifier_calls == 0
    assert len(failure.value.report["attempts"]) == 3


def test_capture_retains_root_cause_after_first_stderr_chunk(monkeypatch, tmp_path):
    import sys
    import time

    import repo2demo.execute as execution

    monkeypatch.setattr(execution, "check_disk", lambda: None)
    monkeypatch.setattr(execution, "check_capture_reserve", lambda: None)
    monkeypatch.setattr(execution, "docker_args", lambda *args: [sys.executable])
    monkeypatch.setattr(execution, "host", lambda *args, **kwargs: "")
    script = "import sys,time;sys.stderr.write('Traceback header\\n');sys.stderr.flush();time.sleep(.05);sys.stderr.write('Detailed root cause\\n');sys.exit(1)"
    with pytest.raises(execution.SandboxError, match="Detailed root cause"):
        execution.capture(
            tmp_path,
            script,
            [],
            network=False,
            deadline=time.monotonic() + 2,
            stage="run",
        )
