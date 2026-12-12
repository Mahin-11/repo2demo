import pytest
from pydantic import ValidationError

from repo2demo.ingest import github_url, snapshot
from repo2demo.models import Failure, Plan, classify
from repo2demo.security import scan_text, scrub


def valid():
    return {
        "project_type": "Python library",
        "install": ["python -m pip install -e ."],
        "demos": [
            {
                "command": "python -c 'import x; print(x.f(1))'",
                "expected": "2",
                "success_contains": ["2"],
            }
        ],
        "story": "Transform a value",
    }


def test_schema():
    assert Plan.model_validate(valid()).port == 8000
    for bad in (
        {"unexpected": 1},
        {"requires_gpu": True},
        {"requires_credentials": True},
        {"demos": []},
        {"path": "//evil.test"},
    ):
        with pytest.raises(ValidationError):
            Plan.model_validate(valid() | bad)


def test_help_is_not_demo():
    v = valid()
    v["demos"][0]["command"] = "x --help"
    with pytest.raises(ValidationError):
        Plan.model_validate(v)


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/a/b",
        "https://u:pass@github.com/a/b",
        "https://github.com/a/b/tree/main",
        "https://evil.test/a/b",
        "https://github.com/a/..",
        "https://github.com/a/b?token=x",
    ],
)
def test_urls(url):
    with pytest.raises(ValueError):
        github_url(url)


def test_canonical_url():
    assert github_url("https://github.com/a/b.git") == "https://github.com/a/b"


@pytest.mark.parametrize(
    "message,stage,want",
    [
        ("missing API key", "install", Failure.CREDENTIALS),
        ("CUDA unavailable", "run", Failure.CREDENTIALS),
        ("timed out", "install", Failure.TIMEOUT),
        ("wheel failed", "install", Failure.INSTALL),
        ("command not found", "run", Failure.ENTRY),
        ("mystery", "run", Failure.UNCLEAR),
    ],
)
def test_classify(message, stage, want):
    assert classify(message, stage) == want


def test_scrubbing():
    token = "gh" + "p_" + "z" * 36
    value = "api_" + "key=" + "a" * 30
    assert token not in scrub(token)
    assert value not in scrub(value)
    assert scan_text(token)
    assert scrub("hello normal output") == "hello normal output"
    assert "SECRET" not in scrub("\x1b]0;SECRET\x07hello")


def test_snapshot_does_not_follow_symlinks_or_secrets(tmp_path):
    root = tmp_path / "in"
    root.mkdir()
    (root / "good.py").write_text("print(1)")
    (root / ".env").write_text("secret")
    (root / "escape").symlink_to("/etc/passwd")
    snapshot(root, tmp_path / "out")
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["good.py"]


def test_schema_errors_do_not_imply_credentials():
    assert (
        classify("schema rejected: requires_credentials: False", "plan")
        == Failure.UNCLEAR
    )


def test_unused_nonweb_port_is_allowed_but_web_privileged_port_is_not():
    data = valid() | {"port": 0}
    assert Plan.model_validate(data).port == 0
    data.update(
        project_type="web app",
        server="python app.py",
        interactions=[{"action": "click", "selector": "button"}] * 2,
    )
    with pytest.raises(ValidationError):
        Plan.model_validate(data)


def test_additional_credentials_are_scrubbed():
    token = "hf" + "_" + "x" * 30
    assert token not in scrub(token)
    value = "x" * 30
    assert value not in scrub('{"api_' + 'key": "' + value + '"}')


def test_library_version_metadata_alone_is_not_a_demo():
    data = valid()
    data["demos"][0]["command"] = (
        "python -c 'import package;print(package.__version__)'"
    )
    with pytest.raises(ValidationError):
        Plan.model_validate(data)


def test_known_api_key_is_redacted_without_a_recognizable_prefix(monkeypatch):
    key = "fixture-" + "Z" * 30
    monkeypatch.setenv("OPENAI_API_KEY", key)
    assert key not in scrub("response echoed " + key)


def test_git_snapshot_ignores_untracked_caches_and_symlink_parents(tmp_path):
    import subprocess

    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "source.py").write_text("print(1)")
    subprocess.run(["git", "-C", str(root), "add", "source.py"], check=True)
    (root / "private-cache.txt").write_text("private")
    (root / ".ssh").mkdir()
    (root / ".ssh" / "config").write_text("private")
    snapshot(root, tmp_path / "out")
    assert sorted(x.name for x in (tmp_path / "out").iterdir()) == ["source.py"]
