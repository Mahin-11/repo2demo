"""User-facing setup checks must be useful without network or target execution."""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace

import imageio_ffmpeg
import pytest

from repo2demo import cli, doctor, execute


@pytest.fixture
def host_ready(monkeypatch, tmp_path):
    data = tmp_path / "external-data"
    data.mkdir()
    model = data / "models/qwen3.5-4b"
    model.mkdir(parents=True)
    (model / "config.json").write_text('{"model_type":"qwen3"}')
    (model / "tokenizer.json").write_text("{}")
    (model / "model.safetensors").write_bytes(b"test metadata only; never loaded")
    monkeypatch.setattr(doctor, "DATA", data)
    monkeypatch.delenv("REPO2DEMO_MODEL", raising=False)
    monkeypatch.setenv("REPO2DEMO_DISK_GUARD", "data")
    monkeypatch.setattr(doctor.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(doctor.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(
        doctor.shutil, "which", lambda name, **kwargs: "/usr/bin/" + name
    )
    monkeypatch.setattr(
        doctor.shutil, "disk_usage", lambda path: SimpleNamespace(free=20_000_000_000)
    )
    monkeypatch.setattr(doctor, "installed_package", lambda name: True)
    # Platform is synthetic here; real bundled FFmpeg discovery would select a
    # Mac binary on a Linux runner. All host tool execution is mocked below.
    monkeypatch.setattr(imageio_ffmpeg, "get_ffmpeg_exe", lambda: "/fixture/ffmpeg")
    calls = []

    def read_tool(args, **kwargs):
        calls.append(args)
        if args[1:2] == ["info"]:
            return "29.2.1"
        if args[1:3] == ["image", "inspect"]:
            return "sha256:trusted-image"
        return "ffmpeg version test"

    monkeypatch.setattr(doctor, "host", read_tool)
    return data, calls


def by_name(report, name):
    return next(x for x in report["checks"] if x["name"] == name)


def test_doctor_is_read_only_and_checks_full_setup(host_ready):
    data, calls = host_ready
    before = sorted(
        (str(p.relative_to(data)), p.stat().st_mtime_ns) for p in data.rglob("*")
    )
    report = doctor.inspect_environment()
    after = sorted(
        (str(p.relative_to(data)), p.stat().st_mtime_ns) for p in data.rglob("*")
    )
    assert report["ready"] is True
    assert before == after
    assert by_name(report, "browser_image")["status"] == "pass"
    assert by_name(report, "local_model")["status"] == "pass"
    assert all("pull" not in x and "build" not in x and "run" not in x for x in calls)
    assert "weights were not loaded" in by_name(report, "local_model")["message"]


def test_doctor_reports_unreachable_engine_without_pull(host_ready, monkeypatch):
    _, calls = host_ready
    original = doctor.host

    def stopped(args, **kwargs):
        if args[1:2] == ["info"]:
            raise subprocess.TimeoutExpired(args, 8)
        return original(args, **kwargs)

    monkeypatch.setattr(doctor, "host", stopped)
    report = doctor.inspect_environment()
    assert report["ready"] is False
    assert by_name(report, "docker_engine")["status"] == "fail"
    assert by_name(report, "sandbox_image")["status"] == "skipped"
    assert "Start your Docker engine" in by_name(report, "docker_engine")["action"]
    assert not any("pull" in x or "build" in x for x in calls)


def test_missing_image_gives_setup_command_for_selected_backend(
    host_ready, monkeypatch
):
    monkeypatch.setenv("OPENAI_API_KEY", "present")
    original = doctor.host

    def missing(args, **kwargs):
        if args[1:3] == ["image", "inspect"]:
            raise RuntimeError("image does not exist")
        return original(args, **kwargs)

    monkeypatch.setattr(doctor, "host", missing)
    report = doctor.inspect_environment("openai", False)
    assert report["ready"] is False
    assert (
        by_name(report, "sandbox_image")["action"]
        == "repo2demo setup --backend openai --cli-only"
    )
    assert not any(x["name"] == "browser_image" for x in report["checks"])


def test_api_mode_skips_local_model_and_never_exposes_key(host_ready, monkeypatch):
    key = "fixture-" + "z" * 30
    monkeypatch.setenv("OPENAI_API_KEY", key)
    monkeypatch.setattr(doctor.platform, "system", lambda: "Linux")
    monkeypatch.setattr(doctor.platform, "machine", lambda: "x86_64")

    def no_model_check(name):
        raise AssertionError("API mode must not inspect local MLX packages")

    monkeypatch.setattr(doctor, "installed_package", no_model_check)
    report = doctor.inspect_environment("openai")
    assert report["ready"] is True
    assert by_name(report, "api_configuration")["status"] == "pass"
    assert not any(x["name"].startswith("local_") for x in report["checks"])
    assert key not in json.dumps(report)


def test_errors_are_redacted_in_json_diagnostics(host_ready, monkeypatch):
    key = "fixture-" + "q" * 30
    monkeypatch.setenv("ANTHROPIC_API_KEY", key)
    original = doctor.host

    def error_with_key(args, **kwargs):
        if args[1:2] == ["info"]:
            raise RuntimeError("unexpected error " + key)
        return original(args, **kwargs)

    monkeypatch.setattr(doctor, "host", error_with_key)
    report = doctor.inspect_environment("anthropic")
    assert key not in json.dumps(report)
    assert "[REDACTED]" in json.dumps(report)


def test_missing_data_directory_uses_writable_parent_without_creating_it(
    host_ready, monkeypatch
):
    data, _ = host_ready
    missing = data / "not-created"
    monkeypatch.setattr(doctor, "DATA", missing)
    report = doctor.inspect_environment("openai")
    assert report["ready"] is False
    assert by_name(report, "data_directory")["status"] == "pass"
    assert not missing.exists()


def test_incomplete_model_is_rejected_and_setup_is_actionable(host_ready):
    data, _ = host_ready
    (data / "models/qwen3.5-4b/config.json").write_text("malformed")
    report = doctor.inspect_environment()
    assert report["ready"] is False
    assert by_name(report, "local_model")["status"] == "fail"
    assert "repo2demo setup" in by_name(report, "local_model")["action"]


def test_doctor_json_exit_code_is_not_a_product_reliability_claim(host_ready, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["doctor", "--json", "--cli-only"])
    assert exc.value.code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ready"] is True
    assert "Repository installation, functionality" in report["scope"]


def test_existing_url_flags_and_result_paths_are_preserved(
    monkeypatch, tmp_path, capsys
):
    received = {}

    def generated(source, out, **kwargs):
        received.update(source=source, out=out, **kwargs)
        return {
            "success": True,
            "artifacts": {"video": str(out / "demo.mp4")},
            "evidence_dir": "/external/evidence",
        }

    monkeypatch.setattr(cli, "run", generated)
    with pytest.raises(SystemExit) as exc:
        cli.main(
            [
                "https://github.com/owner/repo",
                "--out",
                str(tmp_path),
                "--sha",
                "a" * 40,
                "--force",
                "--timeout",
                "900",
                "--backend",
                "anthropic",
            ]
        )
    assert exc.value.code == 0
    assert received == {
        "source": "https://github.com/owner/repo",
        "out": tmp_path,
        "sha": "a" * 40,
        "force": True,
        "timeout": 900,
        "backend": "anthropic",
    }
    output = capsys.readouterr().out
    assert str(tmp_path / "demo.mp4") in output
    assert "/external/evidence" in output
    assert "artifact generation alone" in output


def test_early_failure_is_actionable_and_has_nonzero_exit(monkeypatch, capsys):
    def unavailable(*args, **kwargs):
        raise RuntimeError("infrastructure: Docker is not available")

    monkeypatch.setattr(cli, "run", unavailable)
    with pytest.raises(SystemExit) as exc:
        cli.main(["https://github.com/owner/repo"])
    assert exc.value.code == 1
    error = capsys.readouterr().err
    assert "repo2demo doctor" in error
    assert "Traceback" not in error


def test_setup_api_backend_skips_model_and_only_prepares_trusted_images(
    host_ready, monkeypatch
):
    monkeypatch.setenv("OPENAI_API_KEY", "present")
    monkeypatch.setattr(doctor, "check_disk", lambda: None)
    monkeypatch.setattr(doctor.platform, "system", lambda: "Linux")
    calls = []
    monkeypatch.setattr(
        execute,
        "prepare_runtime_images",
        lambda **kwargs: calls.append(kwargs) or {"cli": "sha256:image"},
        raising=False,
    )
    monkeypatch.setattr(
        doctor,
        "download_default_model",
        lambda *args: pytest.fail("API setup must not download a model"),
    )
    report = doctor.setup_environment("openai", False, 120)
    assert calls == [{"browser": False, "timeout": 120}]
    assert report["setup"]["model_downloaded"] is False
    assert report["ready"] is True


def test_setup_reuses_installed_model_and_keeps_browser_default(
    host_ready, monkeypatch
):
    monkeypatch.setattr(doctor, "check_disk", lambda: None)
    calls = []
    monkeypatch.setattr(
        execute,
        "prepare_runtime_images",
        lambda **kwargs: (
            calls.append(kwargs) or {"cli": "sha256:image", "browser": "sha256:browser"}
        ),
        raising=False,
    )
    monkeypatch.setattr(
        doctor,
        "download_default_model",
        lambda *args: pytest.fail("Do not download an installed model again"),
    )
    report = doctor.setup_environment()
    assert calls == [{"browser": True, "timeout": 900}]
    assert report["setup"]["model_downloaded"] is False


def test_setup_rejects_unknown_incomplete_custom_model(
    host_ready, monkeypatch, tmp_path
):
    monkeypatch.setattr(doctor, "check_disk", lambda: None)
    monkeypatch.setenv("REPO2DEMO_MODEL", str(tmp_path / "custom-missing"))
    monkeypatch.setattr(
        execute,
        "prepare_runtime_images",
        lambda **kwargs: pytest.fail(
            "Validate the requested model before building images"
        ),
        raising=False,
    )
    with pytest.raises(RuntimeError, match="Custom REPO2DEMO_MODEL"):
        doctor.setup_environment()


def test_setup_json_keeps_progress_on_stderr(monkeypatch, capsys):
    def fake_setup(*args):
        print("SETUP progress from a trusted image build")
        return {"ready": True, "checks": [], "scope": "Setup verified."}

    monkeypatch.setattr(doctor, "setup_environment", fake_setup)
    with pytest.raises(SystemExit) as exc:
        cli.main(["setup", "--json", "--backend", "openai"])
    assert exc.value.code == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["ready"] is True
    assert "SETUP progress" in captured.err


def test_model_download_is_pinned_ungated_and_safetensors_only(
    host_ready, monkeypatch, tmp_path
):
    import sys

    calls = []
    monkeypatch.setenv("HF_HOME", str(doctor.DATA / "hf"))
    monkeypatch.setenv("HF_HUB_DISABLE_IMPLICIT_TOKEN", "0")
    monkeypatch.setitem(
        sys.modules,
        "huggingface_hub",
        SimpleNamespace(
            snapshot_download=lambda *args, **kwargs: calls.append((args, kwargs))
        ),
    )
    destination = tmp_path / "downloaded-model"
    doctor.download_default_model(destination)
    args, kwargs = calls[0]
    assert args == ("mlx-community/Qwen3.5-4B-MLX-4bit",)
    assert kwargs["revision"] == "32f3e8ecf65426fc3306969496342d504bfa13f3"
    assert kwargs["token"] is False
    assert kwargs["local_dir"] == destination
    assert "*.safetensors" in kwargs["allow_patterns"]
    assert "*.py" not in kwargs["allow_patterns"]
    assert doctor.os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] == "1"
    provenance = json.loads((destination / "repo2demo-provenance.json").read_text())
    assert provenance["revision"] == doctor.MODEL_REVISION
    assert provenance["license"] == "Apache-2.0"


def test_explicit_setup_downloads_only_a_missing_default_model(host_ready, monkeypatch):
    data, _ = host_ready
    weights = data / "models/qwen3.5-4b/model.safetensors"
    weights.unlink()
    monkeypatch.setattr(doctor, "check_disk", lambda: None)
    calls = []
    monkeypatch.setattr(
        execute,
        "prepare_runtime_images",
        lambda **kwargs: calls.append("trusted images") or {"cli": "sha256:image"},
        raising=False,
    )

    def download(path):
        calls.append("pinned model")
        assert path == data / "models/qwen3.5-4b"
        weights.write_bytes(b"test metadata only; never loaded")

    monkeypatch.setattr(doctor, "download_default_model", download)
    report = doctor.setup_environment(browser=False)
    assert calls == ["trusted images", "pinned model"]
    assert report["setup"]["model_downloaded"] is True
    assert report["ready"] is True
