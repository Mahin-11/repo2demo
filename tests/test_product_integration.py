"""Behavioral product regressions; target snippets execute only inside Docker.

Run real sandbox checks with REPO2DEMO_TEST_DOCKER=1. Unit-only validation
checks remain portable to CI without a Docker daemon or local model.
"""

from __future__ import annotations

import os
import shlex
import shutil
import tempfile
import time
from pathlib import Path

import pytest
from pydantic import ValidationError

from repo2demo.execute import capture, docker_args, prepare_runtime_images
from repo2demo.models import Plan
from repo2demo.record import TERMINAL_RUNNER, evidence
from repo2demo.security import DATA


def python_plan(source: str, expected: str = "observed result") -> Plan:
    return Plan.model_validate(
        {
            "project_type": "Python library",
            "install": [],
            "demos": [
                {
                    "python": source,
                    "expected": "Show the actual value returned by the source",
                    "success_contains": [expected],
                }
            ],
            "story": "Demonstrate one source operation",
        }
    )


def test_structured_python_is_data_during_validation(tmp_path):
    marker = tmp_path / "target-code-must-not-run-on-host"
    source = (
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('target only')"
    )
    value = python_plan(source)
    assert value.demos[0].command
    assert not marker.exists()


def test_structured_python_survives_cached_plan_roundtrip():
    source = 'import json\nprint(json.dumps({"quote": "a\\"b", "literal": r"\\n"}))'
    value = python_plan(source)
    cached = Plan.model_validate(value.model_dump())
    assert cached.demos[0].command == value.demos[0].command


def test_python_source_and_shell_command_are_unambiguous():
    base = {
        "project_type": "Python library",
        "install": [],
        "story": "One operation",
        "demos": [{"expected": "value", "success_contains": ["value"]}],
    }
    for data in ({}, {"python": "print(1)", "command": "echo 2"}):
        with pytest.raises(ValidationError):
            Plan.model_validate(base | {"demos": [base["demos"][0] | data]})


def _tmpfs_options(args: list[str]) -> dict[str, str | bool]:
    mount = args[args.index("--tmpfs") + 1]
    _, options = mount.split(":", 1)
    result = {}
    for option in options.split(","):
        key, sep, value = option.partition("=")
        result[key] = value if sep else True
    return result


def test_build_capacity_does_not_relax_offline_sandbox_boundaries(tmp_path):
    install = docker_args("product-build", tmp_path, True)
    run = docker_args("product-run", tmp_path, False)
    build_tmp = _tmpfs_options(install)
    run_tmp = _tmpfs_options(run)
    assert int(build_tmp["size"]) == 2 * 1024 * 1024 * 1024
    assert int(run_tmp["size"]) == 128 * 1024 * 1024
    assert "exec" in build_tmp and "noexec" in run_tmp
    for args, memory in [(install, "3072m"), (run, "1536m")]:
        uid, gid = map(int, args[args.index("--user") + 1].split(":"))
        assert uid > 0 and gid >= 0
        if os.getuid() > 0:
            assert (uid, gid) == (os.getuid(), os.getgid())
        assert args[args.index("--memory") + 1] == memory
        assert args[args.index("--memory-swap") + 1] == memory
        assert args[args.index("--cpus") + 1] == "2"
        assert args.count("--mount") == 1
        assert "--read-only" in args
        assert args[args.index("--cap-drop") + 1] == "ALL"
    assert run[run.index("--network") + 1] == "none"
    install_env = [
        install[index + 1] for index, value in enumerate(install) if value == "--env"
    ]
    run_env = [run[index + 1] for index, value in enumerate(run) if value == "--env"]
    assert "TMPDIR=/tmp" in install_env
    assert "TMPDIR=/tmp" in run_env


@pytest.fixture(scope="session")
def product_runtime():
    if os.environ.get("REPO2DEMO_TEST_DOCKER") != "1":
        pytest.skip("Set REPO2DEMO_TEST_DOCKER=1 for actual bounded Docker checks")
    return prepare_runtime_images(browser=False)


@pytest.fixture
def sandbox_output(product_runtime):
    base = DATA / "test-product"
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="product-", dir=base))
    (folder / "repo").mkdir()
    from repo2demo.execute import prepare_sandbox_access

    prepare_sandbox_access(folder)
    try:
        yield folder
    finally:

        def ignore_disappeared_companion(function, path, error):
            # exFAT can remove ._dir automatically when its directory disappears.
            if not isinstance(error[1], FileNotFoundError):
                raise error[1]

        shutil.rmtree(folder, onerror=ignore_disappeared_companion)


def _run(folder: Path, commands: list[str], *, install: bool = False) -> list[str]:
    events = capture(
        folder,
        TERMINAL_RUNNER,
        commands,
        network=install,
        deadline=time.monotonic() + 45,
        stage="install" if install else "run",
    )
    assert any(row["kind"] == "exit" and row["code"] == 0 for row in events)
    return [row["text"] for row in evidence(events)]


@pytest.mark.parametrize(
    "source,expected",
    [
        (
            'def decorate(fn):\n    return lambda: "Hello, " + fn()\n@decorate\ndef greeting():\n    return "World"\nprint(greeting())',
            "Hello, World",
        ),
        (
            'import json\nprint(json.dumps({"literal": r"\\n", "quote": "a\\"b", "shell": "$(uname) `id`"}, sort_keys=True))',
            '{"literal": "\\\\n", "quote": "a\\"b", "shell": "$(uname) `id`"}',
        ),
        (
            "from __future__ import annotations\n"
            "def identity(value: MissingType) -> MissingType:\n"
            "    return value\nprint(identity(7))",
            "7",
        ),
        ("import math\nmath.sqrt(81)", "9.0"),
        ("print(2 + 2)", "4"),
    ],
)
def test_python_source_roundtrips_through_real_offline_execution(
    sandbox_output, source, expected
):
    value = python_plan(source, expected)
    output = _run(sandbox_output, [value.demos[0].command])
    assert expected in output


def test_real_build_tmp_can_hold_scientific_build_dependencies(sandbox_output):
    source = (
        "import os\nfrom pathlib import Path\n"
        "assert os.getuid() > 0\n"
        "with Path('/tmp/build-dependency-proof').open('wb') as stream:\n"
        "    for _ in range(192):\n"
        "        stream.write(b'x' * (1024 * 1024))\n"
        "print('192 MiB build scratch available')"
    )
    output = _run(sandbox_output, ["python -c " + shlex.quote(source)], install=True)
    assert "192 MiB build scratch available" in output
    source = (
        "import os, subprocess\nfrom pathlib import Path\n"
        "assert not Path('/tmp/build-dependency-proof').exists()\n"
        "script = Path('/tmp/noexec-proof')\n"
        "script.write_text('#!/bin/sh\\necho should-not-run\\n')\n"
        "script.chmod(0o700)\n"
        "try:\n    subprocess.run([str(script)], check=True)\n"
        "except PermissionError:\n    print('offline tmp is fresh and non-executable')\n"
        "else:\n    raise AssertionError('run tmp unexpectedly executable')"
    )
    assert "offline tmp is fresh and non-executable" in _run(
        sandbox_output, ["python -c " + shlex.quote(source)]
    )


@pytest.mark.parametrize(
    "name",
    [
        "../escape.py",
        "/escape.py",
        "nested/../../escape.py",
        "nested//app.py",
        "./app.py",
        ".env",
        "nested\\app.py",
    ],
)
def test_generated_helper_paths_cannot_escape_even_if_plan_validation_is_bypassed(
    tmp_path, name
):
    from repo2demo.execute import materialize_demo_files

    folder = tmp_path / "sandbox"
    folder.mkdir()
    value = python_plan("print(4)")
    value.files = {name: "print('helper')"}
    with pytest.raises(ValueError):
        materialize_demo_files(value, folder)
    assert not (tmp_path / "escape.py").exists()
    assert not (folder / "demo").exists()


def test_generated_helpers_cannot_reuse_existing_directory_or_follow_symlinks(tmp_path):
    from repo2demo.execute import materialize_demo_files

    folder = tmp_path / "sandbox"
    folder.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = outside / "app.py"
    sentinel.write_text("original source")
    (folder / "demo").symlink_to(outside, target_is_directory=True)
    value = python_plan("print(4)")
    value.files = {"app.py": "replacement"}
    with pytest.raises((ValueError, OSError)):
        materialize_demo_files(value, folder)
    assert sentinel.read_text() == "original source"


@pytest.mark.parametrize(
    "files",
    [
        {"app.py": "x" * 6001},
        {f"part{i}.py": "x" * 5000 for i in range(6)},
        {f"part{i}.py": "x" for i in range(7)},
    ],
)
def test_generated_helper_budgets_are_enforced_at_executor_boundary(tmp_path, files):
    from repo2demo.execute import materialize_demo_files

    value = python_plan("print(4)")
    value.files = files
    with pytest.raises(ValueError):
        materialize_demo_files(value, tmp_path)
    assert not (tmp_path / "demo").exists()


def test_helper_staging_precedes_install_and_keeps_cloned_source_unchanged(
    monkeypatch, tmp_path
):
    from repo2demo import execute

    folder = tmp_path / "sandbox"
    source = folder / "repo" / "app.py"
    source.parent.mkdir(parents=True)
    source.write_text("original tracked source")
    marker = tmp_path / "helper-must-not-execute-on-host"
    helper = (
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('target only')"
    )
    value = python_plan("print(4)")
    value.files = {"app.py": helper}
    observed_stages = []

    def captured(folder, script, payload, **kwargs):
        observed_stages.append(kwargs["stage"])
        assert (folder / "demo/app.py").read_text() == helper
        assert source.read_text() == "original tracked source"
        assert not marker.exists()
        if kwargs["stage"] == "install":
            return []
        return [
            {"kind": "output", "index": 0, "t": 0.1, "data": "4\n"},
            {"kind": "exit", "index": 0, "t": 0.2, "code": 0, "data": ""},
        ]

    monkeypatch.setattr(execute, "capture", captured)
    result = execute.run_plan(value, folder, time.monotonic() + 5)
    assert observed_stages == ["install", "run"]
    assert result["evidence"][0]["text"] == "4"
    assert source.read_text() == "original tracked source"
    assert not marker.exists()


def test_real_source_install_and_generated_helper_use_same_clone(sandbox_output):
    from repo2demo.execute import run_plan

    repo = sandbox_output / "repo"
    setup = (
        "from setuptools import setup\n"
        "setup(name='repo2demo-product-fixture', version='0.0.0', "
        "py_modules=['product_fixture'])\n"
    )
    module = "def render(value):\n    return value.upper()\n"
    (repo / "setup.py").write_text(setup)
    (repo / "product_fixture.py").write_text(module)
    value = Plan.model_validate(
        {
            "project_type": "Python library",
            "install": [],
            "files": {
                "preview.py": (
                    "from product_fixture import render\nprint(render('from clone'))\n"
                )
            },
            "demos": [
                {
                    "command": "cd /output/demo && python preview.py",
                    "expected": "Uppercase text from the source-installed fixture",
                    "success_contains": ["FROM CLONE"],
                }
            ],
            "story": "Exercise a cloned source API from a separate helper directory",
        }
    )
    result = run_plan(value, sandbox_output, time.monotonic() + 150)
    assert "FROM CLONE" in [row["text"] for row in result["evidence"]]
    assert any(
        "SOURCE_ORIGIN=file:///output/repo" in row["data"]
        for row in result["provenance_events"]
    )
    assert "python -m pip install -e ." in result["installed_commands"]
    assert (repo / "setup.py").read_text() == setup
    assert (repo / "product_fixture.py").read_text() == module
    assert (sandbox_output / "demo/preview.py").is_file()


def test_explicit_data_root_expands_home_without_writing(monkeypatch):
    from repo2demo.security import default_data_root

    monkeypatch.setenv("REPO2DEMO_DATA", "~/repo2demo-configured-output")
    assert default_data_root() == Path.home() / "repo2demo-configured-output"


def test_public_user_data_root_falls_back_to_xdg_without_mac_drive(
    monkeypatch, tmp_path
):
    from repo2demo.security import default_data_root

    original = Path.is_dir
    monkeypatch.delenv("REPO2DEMO_DATA", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "portable-data"))
    monkeypatch.setattr(
        Path,
        "is_dir",
        lambda path: False if path == Path("/Volumes/Untitled") else original(path),
    )
    selected = default_data_root()
    assert selected == tmp_path / "portable-data/repo2demo"
    assert not selected.exists()


def test_disk_preflight_checks_existing_parent_without_creating_output(
    monkeypatch, tmp_path
):
    from types import SimpleNamespace
    from repo2demo import security

    target = tmp_path / "not-created" / "runs"
    checked = []
    monkeypatch.setattr(security, "DATA", target)
    monkeypatch.setenv("REPO2DEMO_DISK_GUARD", "data")

    def usage(path):
        checked.append(path)
        return SimpleNamespace(free=security.MIN_FREE + 1)

    monkeypatch.setattr(security.shutil, "disk_usage", usage)
    security.check_disk()
    assert checked == [tmp_path]
    assert not target.exists()


def test_data_path_file_and_missing_volume_get_actionable_errors(monkeypatch, tmp_path):
    from repo2demo import security

    target = tmp_path / "file"
    target.write_text("an existing file")
    monkeypatch.setattr(security, "DATA", target)
    with pytest.raises(RuntimeError, match="expected a directory"):
        security.check_disk()
    target = Path("/Volumes/repo2demo-test-drive-not-mounted/output")
    monkeypatch.setattr(security, "DATA", target)
    with pytest.raises(RuntimeError, match="connect.*REPO2DEMO_DATA"):
        security.check_disk()
    assert not target.exists()


def test_failed_browser_server_is_fast_and_retains_scrubbed_root_cause(sandbox_output):
    from repo2demo.execute import BROWSER_IMAGE, SandboxError
    from repo2demo.record import WEB_RUNNER

    prepare_runtime_images(browser=True)
    (sandbox_output / "repo/fail.py").write_text(
        "import sys\n"
        "print('fixture startup failed', file=sys.stderr, flush=True)\n"
        "print('gh' + 'p_' + 'x' * 36, file=sys.stderr, flush=True)\n"
        "sys.exit(7)\n"
    )
    started = time.monotonic()
    with pytest.raises(SandboxError, match="fixture startup failed") as failure:
        capture(
            sandbox_output,
            WEB_RUNNER,
            {"server": "python fail.py", "port": 8765, "path": "/", "interactions": []},
            network=False,
            deadline=started + 25,
            stage="run",
            image=BROWSER_IMAGE,
        )
    text = str(failure.value)
    assert time.monotonic() - started < 15
    assert "status 7" in text
    assert "[REDACTED]" in text
    assert "gh" + "p_" + "x" * 36 not in text


def test_missing_runtime_is_actionable_before_any_container_or_pull(
    monkeypatch, tmp_path
):
    from repo2demo import execute

    selected = "repo2demo-test-missing:0"
    monkeypatch.setattr(execute, "check_disk", lambda: None)

    def missing(args, **kwargs):
        assert args[-1] == selected
        raise RuntimeError("fixture: no local image")

    def forbidden_process(*args, **kwargs):
        raise AssertionError(
            "Missing runtime must not start a container or registry pull"
        )

    monkeypatch.setattr(execute, "host", missing)
    monkeypatch.setattr(execute.subprocess, "Popen", forbidden_process)
    with pytest.raises(execute.SandboxError, match="repo2demo setup") as failure:
        execute.capture(
            tmp_path,
            TERMINAL_RUNNER,
            ["python -c 'print(4)'"],
            network=False,
            deadline=time.monotonic() + 5,
            stage="run",
            image=selected,
        )
    assert failure.value.events == []
    assert failure.value.stage == "run"
    assert "infrastructure" in str(failure.value)


@pytest.mark.parametrize(
    "uid,gid,expected",
    [
        (1001, 127, (1001, 127)),
        (501, 20, (501, 20)),
        (1001, 0, (1001, 0)),
        (0, 0, (1000, 1000)),
    ],
)
def test_runtime_identity_matches_host_owner_and_never_uses_root(
    monkeypatch, uid, gid, expected
):
    from repo2demo import execute

    monkeypatch.setattr(execute.os, "getuid", lambda: uid)
    monkeypatch.setattr(execute.os, "getgid", lambda: gid)
    assert execute.runtime_identity() == expected
    assert execute.runtime_identity()[0] > 0


def test_root_ownership_preparation_rejects_outside_existing_or_symlink_scopes(
    monkeypatch, tmp_path
):
    from repo2demo import execute

    data = tmp_path / "data"
    data.mkdir()
    (data / "repo").mkdir()
    outside = tmp_path / "outside"
    (outside / "repo").mkdir(parents=True)
    real = data / "real"
    (real / "repo").mkdir(parents=True)
    link = data / "linked"
    link.symlink_to(real, target_is_directory=True)
    no_repo = data / "no-repo"
    no_repo.mkdir()
    linked_repo = data / "linked-repo"
    linked_repo.mkdir()
    (linked_repo / "repo").symlink_to(outside / "repo", target_is_directory=True)
    calls = []
    monkeypatch.setattr(execute, "DATA", data)
    monkeypatch.setattr(execute.os, "getuid", lambda: 0)
    monkeypatch.setattr(execute.os, "getgid", lambda: 0)
    monkeypatch.setattr(
        execute.os, "chown", lambda *args, **kwargs: calls.append((args, kwargs))
    )
    for folder in [data, outside, link, no_repo, linked_repo, Path("/")]:
        with pytest.raises(ValueError):
            execute.prepare_sandbox_access(folder)
    assert calls == []


def test_root_ownership_preparation_does_not_follow_repo_symlinks(
    monkeypatch, tmp_path
):
    from repo2demo import execute

    data = tmp_path / "data"
    folder = data / "sandbox"
    repo = folder / "repo"
    repo.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = outside / "sentinel"
    sentinel.write_text("untouched")
    (repo / "external-directory").symlink_to(outside, target_is_directory=True)
    (repo / "external-file").symlink_to(sentinel)
    calls = []
    monkeypatch.setattr(execute, "DATA", data)
    monkeypatch.setattr(execute.os, "getuid", lambda: 0)
    monkeypatch.setattr(execute.os, "getgid", lambda: 0)
    monkeypatch.setattr(
        execute.os,
        "chown",
        lambda path, uid, gid, **kwargs: calls.append((Path(path), uid, gid, kwargs)),
    )
    execute.prepare_sandbox_access(folder)
    assert calls
    assert all(path.is_relative_to(folder) for path, _, _, _ in calls)
    assert all((uid, gid) == (1000, 1000) for _, uid, gid, _ in calls)
    assert all(options == {"follow_symlinks": False} for _, _, _, options in calls)
    assert not any(
        path.parent == repo / "external-directory" for path, _, _, _ in calls
    )
    assert sentinel.read_text() == "untouched"


def test_real_nonroot_container_can_write_its_owned_bind_mount(sandbox_output):
    source = (
        "import os\nfrom pathlib import Path\n"
        "assert os.getuid() > 0\n"
        "Path('/output/repo/generated.txt').write_text('actual sandbox write')\n"
        "print('non-root bind write succeeded')"
    )
    assert "non-root bind write succeeded" in _run(
        sandbox_output, ["python -c " + shlex.quote(source)]
    )
    assert (sandbox_output / "repo/generated.txt").read_text() == "actual sandbox write"


def test_wheel_install_is_independent_of_checkout_and_keeps_runtime_resources(
    product_runtime,
):
    import hashlib
    import json
    import uuid
    from repo2demo import execute
    from repo2demo.ingest import snapshot
    from repo2demo.security import dump, host

    root = Path(__file__).resolve().parents[1]
    proof_dir = DATA / "proofs" / ("wheel-" + uuid.uuid4().hex[:8])
    folder = proof_dir / "sandbox"
    snapshot(root, folder / "repo")
    (folder / "home").mkdir()
    proof = {
        "purpose": "Actual Docker-built wheel installed in a clean venv; no editable checkout fallback",
        "source_commit": host(["git", "rev-parse", "HEAD"], cwd=root),
        "runtime_image": execute.IMAGE,
        "network_during_install": "bridge",
        "network_during_probe": "none",
        "build_workspace": "/tmp/wheel-source inside the bounded container tmpfs; wheel and installed venv remain external",
    }
    try:
        proof["install_events"] = capture(
            folder,
            TERMINAL_RUNNER,
            [
                "/usr/local/bin/python -m venv --without-pip --system-site-packages /output/venv",
                "python -c "
                + shlex.quote(
                    "import shutil;shutil.copytree('/output/repo','/tmp/wheel-source',ignore=shutil.ignore_patterns('._*','__pycache__'))"
                ),
                "cd /tmp/wheel-source && python -m pip wheel . --no-deps --wheel-dir /output/wheelhouse",
                "python -m pip install /output/wheelhouse/repo2demo-*.whl",
            ],
            network=True,
            deadline=time.monotonic() + 240,
            stage="install",
            prepare_access=True,
        )
        probe = (
            "import importlib.metadata as metadata, importlib.resources as resources, json\n"
            "from pathlib import Path\nimport repo2demo\n"
            "module = Path(repo2demo.__file__).resolve()\n"
            "assert module.is_relative_to(Path('/output/venv'))\n"
            "assert not module.is_relative_to(Path('/output/repo'))\n"
            "package = resources.files('repo2demo')\n"
            "prompts = ['plan.txt', 'narrate.txt', 'verify.txt', 'functionality.txt']\n"
            "runtimes = ['python.Dockerfile', 'browser.Dockerfile']\n"
            "for name in prompts:\n    assert package.joinpath('prompts', name).is_file(), name\n"
            "for name in runtimes:\n    assert package.joinpath('runtime', name).is_file(), name\n"
            "print('WHEEL_PROBE=' + json.dumps({'version': metadata.version('repo2demo'), 'module': str(module), 'prompts': prompts, 'runtime_files': runtimes}, sort_keys=True))"
        )
        proof["offline_events"] = capture(
            folder,
            TERMINAL_RUNNER,
            [
                "cd /output/home && python -I -c " + shlex.quote(probe),
                "cd /output/home && repo2demo --help",
                "cd /output/home && repo2demo doctor --help",
                "cd /output/home && repo2demo setup --help",
            ],
            network=False,
            deadline=time.monotonic() + 45,
            stage="run",
        )
        lines = evidence(proof["offline_events"])
        probe_line = next(
            line["text"] for line in lines if line["text"].startswith("WHEEL_PROBE=")
        )
        proof["installed_package"] = json.loads(probe_line.removeprefix("WHEEL_PROBE="))
        wheels = list((folder / "wheelhouse").glob("repo2demo-*.whl"))
        assert len(wheels) == 1 and not wheels[0].is_symlink()
        proof["wheel"] = str(wheels[0])
        proof["wheel_sha256"] = hashlib.sha256(wheels[0].read_bytes()).hexdigest()
        exits = [row for row in proof["offline_events"] if row["kind"] == "exit"]
        assert len(exits) == 4 and all(row["code"] == 0 for row in exits)
        output = "\n".join(line["text"] for line in lines)
        assert "repo2demo doctor" in output and "repo2demo setup" in output
        proof["success"] = True
    except Exception as exc:
        proof["success"] = False
        proof["error"] = str(exc)
        if isinstance(exc, execute.SandboxError):
            proof["failed_events"] = exc.events
        raise
    finally:
        dump(proof_dir / "proof.json", proof)
    print("WHEEL_DISTRIBUTION_PROOF " + str(proof_dir / "proof.json"))


def test_real_large_wheel_scratch_uses_linux_tmp_and_offline_returns_to_tmp(
    sandbox_output,
):
    source = (
        "import os, tempfile\n"
        "assert tempfile.gettempdir() == '/tmp'\n"
        "assert os.getuid() > 0\n"
        "block = b'x' * (1024 * 1024)\n"
        "with tempfile.NamedTemporaryFile() as stream:\n"
        "    for _ in range(640):\n        stream.write(block)\n"
        "    stream.flush()\n"
        "    assert os.fstat(stream.fileno()).st_size == 640 * 1024 * 1024\n"
        "print('640 MiB wheel scratch available in Linux tmpfs')"
    )
    events = capture(
        sandbox_output,
        TERMINAL_RUNNER,
        ["python -c " + shlex.quote(source)],
        network=True,
        deadline=time.monotonic() + 90,
        stage="install",
        prepare_access=True,
    )
    assert "640 MiB wheel scratch available in Linux tmpfs" in [
        row["text"] for row in evidence(events)
    ]
    assert "offline temp remains /tmp" in _run(
        sandbox_output,
        [
            "python -c "
            + shlex.quote(
                "import tempfile;assert tempfile.gettempdir() == '/tmp';print('offline temp remains /tmp')"
            )
        ],
    )


def test_capture_stops_running_process_when_periodic_data_reserve_is_exhausted(
    monkeypatch, tmp_path
):
    import sys
    from repo2demo import execute

    # This is our trusted mock recorder on the host, never target-repository code.
    recorder = (
        "import json,time\n"
        "start=time.monotonic()\n"
        "for _ in range(200):\n"
        " print(json.dumps({'kind':'output','index':0,'t':time.monotonic()-start,'data':'fixture active\\n'}),flush=True)\n"
        " time.sleep(.05)"
    )
    real_popen = execute.subprocess.Popen
    children = []
    removals = []
    reserve_calls = []

    def spawn(*args, **kwargs):
        child = real_popen(*args, **kwargs)
        children.append(child)
        return child

    def host(args, **kwargs):
        if args[:3] == ["docker", "rm", "-f"]:
            removals.append(args)
            for child in children:
                if child.poll() is None:
                    child.terminate()
        return "fixture-image"

    def reserve():
        reserve_calls.append(time.monotonic())
        if len(reserve_calls) > 1:
            raise RuntimeError("disk_guard: synthetic data reserve exhausted")

    monkeypatch.setattr(execute, "check_disk", lambda: None)
    monkeypatch.setattr(execute, "check_capture_reserve", reserve)
    monkeypatch.setattr(execute, "docker_args", lambda *args: [sys.executable])
    monkeypatch.setattr(execute, "host", host)
    monkeypatch.setattr(execute.subprocess, "Popen", spawn)
    with pytest.raises(execute.SandboxError, match="disk_guard") as failure:
        execute.capture(
            tmp_path,
            recorder,
            ["fixture payload; never executed"],
            network=False,
            deadline=time.monotonic() + 5,
            stage="run",
        )
    assert len(reserve_calls) >= 2
    assert failure.value.events
    assert removals
    assert all(child.poll() is not None for child in children)


@pytest.mark.parametrize(
    "target,selected",
    [("pkg.cli:main", "src/pkg/cli.py"), ("pkg:main", "pkg/__init__.py")],
)
def test_declared_entrypoint_precedes_fallback_modules_without_importing_source(
    tmp_path, target, selected
):
    import json
    from repo2demo.ingest import find_entry_points

    marker = tmp_path / "must-not-import"
    module = tmp_path / selected
    module.parent.mkdir(parents=True)
    module.write_text(
        f"from pathlib import Path;Path({str(marker)!r}).write_text('bad')"
    )
    (tmp_path / "pyproject.toml").write_text(
        "[project.scripts]\nrun = " + json.dumps(target) + "\n"
    )
    points = find_entry_points(
        tmp_path, ["pyproject.toml", "cli.py", "examples/app.py", selected]
    )
    assert points[0] == selected
    assert not marker.exists()


def test_malicious_entrypoint_metadata_is_data_and_never_executes(tmp_path):
    import json
    from repo2demo.ingest import find_entry_points

    marker = tmp_path / "must-not-execute-metadata"
    target = f"__import__('pathlib').Path({str(marker)!r}).write_text('bad'):main"
    (tmp_path / "pyproject.toml").write_text(
        "[project.scripts]\nrun = " + json.dumps(target) + "\n"
    )
    points = find_entry_points(tmp_path, ["pyproject.toml", "app.py"])
    assert points == ["app.py"]
    assert not marker.exists()


def test_declared_entrypoint_cannot_reintroduce_unselected_source_files(tmp_path):
    from repo2demo.ingest import find_entry_points

    module = tmp_path / "hidden/cli.py"
    module.parent.mkdir()
    module.write_text("raise RuntimeError('unselected source must not be imported')")
    (tmp_path / "pyproject.toml").write_text(
        '[project.scripts]\nrun = "hidden.cli:main"\n'
    )
    assert find_entry_points(tmp_path, ["pyproject.toml", "examples/app.py"]) == [
        "examples/app.py"
    ]


def test_sample_apps_cannot_outrank_live_cli_and_package_entrypoints(tmp_path):
    from repo2demo.ingest import find_entry_points

    files = [
        "tests/cli.py",
        "examples/__main__.py",
        "docs/app.py",
        "legacy/app.py",
        "pkg/__main__.py",
        "pkg/cli.py",
        "app.py",
        "main.py",
    ]
    points = find_entry_points(tmp_path, files)
    assert points[:2] == ["pkg/cli.py", "pkg/__main__.py"]
    samples = {"tests/cli.py", "examples/__main__.py", "docs/app.py"}
    assert all(
        points.index(real) < points.index(sample)
        for real in set(files) - samples
        for sample in samples
    )


def test_real_orchestrator_builds_three_decodable_artifacts_and_reuses_cache(
    monkeypatch, product_runtime
):
    import hashlib
    import json
    import subprocess
    import uuid
    import imageio_ffmpeg
    from PIL import Image
    from repo2demo import pipeline
    from repo2demo.security import dump

    proof_dir = DATA / "proofs" / ("orchestrator-fixture-" + uuid.uuid4().hex[:8])
    root = proof_dir / "synthetic-source"
    root.mkdir(parents=True)
    files = {
        "setup.py": (
            "from setuptools import setup\n"
            "setup(name='repo2demo-orchestrator-fixture', version='0.0.0', py_modules=['orchestrator_fixture'])\n"
        ),
        "orchestrator_fixture.py": (
            "def describe(values):\n"
            "    return {'count': len(values), 'sum': sum(values), 'sorted': sorted(values)}\n"
        ),
        "README.md": "Synthetic orchestration fixture; not a public repository result or model-quality benchmark.\n",
    }
    for name, content in files.items():
        (root / name).write_text(content)
    identity = "https://github.com/example/repo2demo-orchestrator-fixture"
    source_sha = "a" * 40
    context = {
        "name": "orchestrator_fixture",
        "source": identity,
        "sha": source_sha,
        "source_digest": hashlib.sha256(
            json.dumps(files, sort_keys=True).encode()
        ).hexdigest(),
        "files": list(files),
        "documents": {"README.md": files["README.md"]},
        "entry_points": ["orchestrator_fixture.py"],
        "source_examples": {
            "orchestrator_fixture.py": files["orchestrator_fixture.py"]
        },
    }
    expected = ["count: 3", "sum: 10", "sorted: [2, 3, 5]"]

    class FixtureLLM:
        """Explicit test fixture: no real model, API calls, or evaluation credit."""

        model = "fixture-only-no-inference"
        keep_warm = False

        def __init__(self):
            self.calls = []

        def identity(self):
            return {"backend": "synthetic-test-fixture", "model": self.model}

        def release(self, *, force=False):
            pass

        def complete(self, name, payload, max_tokens=1800):
            self.calls.append(name)
            if name == "plan":
                return {
                    "project_type": "Python library",
                    "install": [],
                    "demos": [
                        {
                            "python": (
                                "from orchestrator_fixture import describe\n"
                                "result = describe([5, 2, 3])\n"
                                "for key, value in result.items():\n    print(f'{key}: {value}')"
                            ),
                            "expected": "Describe an actual list using the source-installed fixture",
                            "success_contains": expected,
                        }
                    ],
                    "story": "Synthetic test fixture: source API transforms a list into recorded summary values",
                }
            if name == "functionality":
                assert [row["text"] for row in payload["evidence"]] == expected
                return {
                    "functional": True,
                    "evidence_ids": [row["id"] for row in payload["evidence"]],
                    "reason": "Synthetic fixture verifier cites the actual captured count, sum and sorted values from the source API call.",
                }
            if name == "narrate":
                assert [row["text"] for row in payload["evidence"]] == expected
                return {
                    "title": payload["name"],
                    "outro": payload["source"],
                    "captions": [
                        {
                            "text": row["text"],
                            "quote": row["text"],
                            "line_ids": [row["id"]],
                        }
                        for row in payload["evidence"]
                    ],
                }
            if name == "verify":
                observed = {row["id"]: row["text"] for row in payload["evidence"]}
                supported = [
                    all(
                        observed[line] == cap["quote"] == cap["text"]
                        for line in cap["line_ids"]
                    )
                    for cap in payload["captions"]
                ]
                return {
                    "supported": supported,
                    "reasons": ["Exact captured fixture output"] * len(supported),
                }
            raise AssertionError("Unexpected fixture model stage: " + name)

    def ingest(source, sha=None):
        assert source == identity and sha == source_sha
        return root, dict(context)

    monkeypatch.setattr(pipeline, "ingest", ingest)
    client = FixtureLLM()
    output = proof_dir / "artifacts"
    result = pipeline.run(
        identity, output, sha=source_sha, force=True, timeout=180, llm=client
    )
    proof = {
        "purpose": "Synthetic orchestration fixture: mock ingestion and LLM only; actual Docker source installation/execution, functional gate, deterministic caption checks and FFmpeg composition. Excluded from all evaluation metrics.",
        "real_model_used": False,
        "real_github_clone_used": False,
        "result": result,
    }
    try:
        assert result["success"], result
        assert result["sha"] == result["checked_out_sha"] == source_sha
        assert result["functional_check"]["functional"] is True
        assert result["grounding"]["final_pass_rate"] == 1.0
        assert result["attempts"] == 1
        assert set(client.calls) == {"plan", "functionality", "narrate", "verify"}
        assert "SOURCE_ORIGIN=file:///output/repo" in "".join(
            row["data"] for row in result["source_provenance"]
        )
        work = Path(result["evidence_dir"])
        assert (work / "session.cast").is_file()
        assert (
            json.loads((work / "attempt-1/functional.json").read_text())["functional"]
            is True
        )
        assert (
            json.loads((work / "grounding.json").read_text())["final_pass_rate"] == 1.0
        )
        persisted = json.loads((output / "result.json").read_text())
        assert (
            persisted["sha"] == source_sha
            and persisted["functional_check"]["functional"]
        )
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        for key, size in [("video", (1920, 1080)), ("social", (1080, 1080))]:
            path = Path(result["artifacts"][key])
            reader = imageio_ffmpeg.read_frames(str(path))
            metadata = next(reader)
            reader.close()
            assert metadata["size"] == size
            subprocess.run(
                [ffmpeg, "-v", "error", "-i", str(path), "-f", "null", "-"],
                check=True,
                capture_output=True,
                timeout=30,
            )
        with Image.open(result["artifacts"]["gif"]) as gif:
            duration = 0
            for index in range(gif.n_frames):
                gif.seek(index)
                gif.load()
                duration += gif.info.get("duration", 0)
            assert 9500 <= duration <= 10500
        calls = list(client.calls)
        video = Path(result["artifacts"]["video"])
        modified = video.stat().st_mtime_ns
        cached = pipeline.run(identity, output, sha=source_sha, timeout=180, llm=client)
        assert cached["success"] and cached["cached"] is True
        assert client.calls == calls
        assert video.stat().st_mtime_ns == modified
        assert cached["video_sha256"] == result["video_sha256"]
        proof["cached_result"] = cached
        proof["fixture_stage_calls"] = client.calls
        proof["success"] = True
    except Exception as exc:
        proof["success"] = False
        proof["error"] = str(exc)
        raise
    finally:
        dump(proof_dir / "proof.json", proof)
    print("ORCHESTRATOR_FIXTURE_PROOF " + str(proof_dir / "proof.json"))


@pytest.fixture
def local_install_tree(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    marker = tmp_path / "setup-must-not-run-on-host"
    setup = f"from pathlib import Path;Path({str(marker)!r}).write_text('bad')"
    (repo / "setup.py").write_text(setup)
    (repo / "lib").mkdir()
    (repo / "lib/setup.py").write_text(setup)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "setup.py").write_text(setup)
    (repo / "outside-link").symlink_to(outside, target_is_directory=True)
    return repo, marker


@pytest.mark.parametrize(
    "command,target",
    [
        ("pip install .", "."),
        ("python -m pip install '.[test]'", ".[test]"),
        ("pip3 install ./lib", "./lib"),
        ("pip install --no-deps .", "."),
    ],
)
def test_simple_local_source_installs_become_editable_without_executing_setup(
    local_install_tree, command, target
):
    from repo2demo.execute import editable_source_install

    repo, marker = local_install_tree
    normalized = shlex.split(editable_source_install(command, repo))
    assert normalized.count("-e") == 1
    assert normalized[normalized.index("-e") + 1] == target
    assert not marker.exists()


@pytest.mark.parametrize(
    "command",
    [
        "pip install . && echo done",
        "pip install .; echo done",
        "pip install . | tee install.log",
        'pip install "$PROJECT"',
        "pip install https://example.com/package.whl",
        "pip install ./distribution.whl",
        "pip install ../outside",
        "pip install ./outside-link",
        "python -c \"print('pip install .')\"",
        "pip install --target . remote-package",
        "pip install --upgrade-strategy only-if-needed remote-package",
        "pip install --unknown-option .",
        "pip install -- .",
        "pip install -e .",
        "pip install --editable=.",
    ],
)
def test_complex_remote_option_and_outside_installs_are_not_rewritten(
    local_install_tree, command
):
    from repo2demo.execute import editable_source_install

    repo, marker = local_install_tree
    assert editable_source_install(command, repo) == command
    assert not marker.exists()


def test_actual_editable_commands_preserve_the_original_install_proposal(
    local_install_tree,
):
    from repo2demo.execute import source_install_commands

    repo, marker = local_install_tree
    value = python_plan("import math\nprint(math.sqrt(16))")
    value.install = ["pip install ."]
    assert shlex.split(source_install_commands(value, repo)[0]) == [
        "pip",
        "install",
        "-e",
        ".",
    ]
    assert value.install == ["pip install ."]
    assert not marker.exists()
