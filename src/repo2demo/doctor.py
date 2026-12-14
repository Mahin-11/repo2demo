"""Read-only host diagnostics and explicitly requested trusted runtime setup."""

from __future__ import annotations

import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Literal

from .execute import BROWSER_IMAGE, IMAGE
from .security import DATA, MIN_FREE, check_disk, clean_env, dump, host, scrub

Backend = Literal["local", "openai", "anthropic"]


def inspect_environment(backend: Backend = "local", browser: bool = True) -> dict:
    """Check configuration and installed tools without modifying the host."""
    checks: list[dict[str, str]] = []

    def add(name: str, status: str, message: str, action: str = "") -> None:
        checks.append(
            {
                "name": name,
                "status": status,
                "message": scrub(message),
                "action": scrub(action),
            }
        )

    supported = sys.version_info >= (3, 11)
    add(
        "python",
        "pass" if supported else "fail",
        platform.python_version(),
        "Install Python 3.11 or newer." if not supported else "",
    )
    supported_host = platform.system() in {"Darwin", "Linux"}
    add(
        "host",
        "pass" if supported_host else "fail",
        platform.system() + " / " + platform.machine(),
        "Use a macOS or Linux host; hard deadlines require POSIX timers."
        if not supported_host
        else "",
    )
    search_path = clean_env()["PATH"]
    git = shutil.which("git", path=search_path)
    add(
        "git",
        "pass" if git else "fail",
        "Git is available." if git else "Git was not found.",
        "Install Git and make it available on PATH." if not git else "",
    )

    data = DATA.expanduser()
    guard = data if os.environ.get("REPO2DEMO_DISK_GUARD") == "data" else Path("/")
    directory = data
    while not directory.exists() and directory != directory.parent:
        directory = directory.parent
    while not guard.exists() and guard != guard.parent:
        guard = guard.parent
    data_ok = directory.is_dir() and os.access(directory, os.W_OK | os.X_OK)
    if data.exists() and not data.is_dir():
        data_ok = False
    if (
        len(data.parts) >= 3
        and data.parts[1] == "Volumes"
        and not Path(*data.parts[:3]).is_dir()
    ):
        data_ok = False
    add(
        "data_directory",
        "pass" if data_ok else "fail",
        str(data)
        + (
            " appears writable; no files were created."
            if data_ok
            else " is unavailable or not writable."
        ),
        "Connect the data drive, or set REPO2DEMO_DATA to a writable directory."
        if not data_ok
        else "",
    )
    try:
        free = shutil.disk_usage(guard).free
        enough = free >= MIN_FREE
        add(
            "disk_reserve",
            "pass" if enough else "fail",
            f"{free / 1_000_000_000:.1f} GB free on {guard}; {MIN_FREE / 1_000_000_000:g} GB required.",
            "Free space on the checked filesystem. REPO2DEMO_DISK_GUARD=data selects the data filesystem instead of the host reserve."
            if not enough
            else "",
        )
    except OSError:
        add(
            "disk_reserve",
            "fail",
            f"Cannot inspect the reserve filesystem: {guard}",
            "Connect or create the configured data directory, then run doctor again.",
        )

    docker = shutil.which("docker", path=search_path)
    add(
        "docker_cli",
        "pass" if docker else "fail",
        "Docker CLI is available." if docker else "Docker CLI was not found.",
        "Install Docker CLI and start a compatible Docker engine."
        if not docker
        else "",
    )
    daemon = False
    if docker:
        try:
            version = host(
                [docker, "info", "--format", "{{.ServerVersion}}"], timeout=8
            )
            daemon = True
            add("docker_engine", "pass", "Engine " + version)
        except (RuntimeError, OSError, TimeoutError, subprocess.SubprocessError) as exc:
            add(
                "docker_engine",
                "fail",
                "The Docker engine is not reachable. " + str(exc)[:250],
                "Start your Docker engine, then run repo2demo doctor again.",
            )
    else:
        add(
            "docker_engine", "skipped", "Install Docker CLI before checking its engine."
        )
    for name, image, command in [
        (
            "sandbox_image",
            IMAGE,
            "repo2demo setup --backend " + backend + " --cli-only",
        ),
        *(
            [
                (
                    "browser_image",
                    BROWSER_IMAGE,
                    "repo2demo setup --backend " + backend,
                )
            ]
            if browser
            else []
        ),
    ]:
        if not daemon:
            add(name, "skipped", "Start Docker before checking this image.")
            continue
        try:
            host([docker, "image", "inspect", image, "--format", "{{.Id}}"], timeout=8)
            add(name, "pass", image)
        except (RuntimeError, OSError, TimeoutError, subprocess.SubprocessError):
            add(
                name,
                "fail",
                "Required image is not installed: " + image,
                command,
            )

    try:
        import imageio_ffmpeg

        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        version = host([ffmpeg, "-version"], timeout=8).splitlines()[0]
        add("ffmpeg", "pass", version)
    except (
        ImportError,
        OSError,
        RuntimeError,
        TimeoutError,
        subprocess.SubprocessError,
    ):
        add(
            "ffmpeg",
            "fail",
            "The bundled FFmpeg runtime is unavailable.",
            "Reinstall repo2demo's core dependencies with python -m pip install -e .",
        )

    if backend == "local":
        apple = platform.system() == "Darwin" and platform.machine().lower() in {
            "arm64",
            "aarch64",
        }
        add(
            "local_platform",
            "pass" if apple else "fail",
            "Apple Silicon MLX host."
            if apple
            else "The local MLX backend requires Apple Silicon macOS.",
            "Use an Apple Silicon Mac, or select an optional API backend with an existing API key."
            if not apple
            else "",
        )
        missing = [
            name
            for name in ("mlx", "mlx_lm", "outlines")
            if not installed_package(name)
        ]
        add(
            "local_runtime",
            "fail" if missing else "pass",
            "Missing local packages: " + ", ".join(missing)
            if missing
            else "MLX, mlx-lm and Outlines are installed; no model was loaded.",
            "python -m pip install -c env/runtime-constraints.txt -e '.[local]'"
            if missing
            else "",
        )
        model = Path(
            os.environ.get("REPO2DEMO_MODEL", str(data / "models/qwen3-4b"))
        ).expanduser()
        model_ok = model_files_ready(model)
        add(
            "local_model",
            "pass" if model_ok else "fail",
            "Model files found at " + str(model) + "; weights were not loaded."
            if model_ok
            else "Model files are missing or incomplete at " + str(model),
            "Run repo2demo setup, or point REPO2DEMO_MODEL to an installed MLX model."
            if not model_ok
            else "",
        )
    else:
        variable = "OPENAI_API_KEY" if backend == "openai" else "ANTHROPIC_API_KEY"
        present = bool(os.environ.get(variable, "").strip())
        add(
            "api_configuration",
            "pass" if present else "fail",
            variable
            + (
                " is set; its value was not displayed or sent anywhere."
                if present
                else " is not set."
            ),
            "Set " + variable + " in your environment before selecting this backend."
            if not present
            else "",
        )
    return {
        "ready": all(x["status"] != "fail" for x in checks),
        "backend": backend,
        "data_directory": scrub(str(data)),
        "checks": checks,
        "scope": "Host prerequisites only. Repository installation, functionality and caption grounding are checked during each run. No files were created, model loaded, API request sent, or image pulled.",
    }


def format_report(report: dict) -> str:
    lines = ["Setup checks passed." if report["ready"] else "Setup needs attention."]
    for check in report["checks"]:
        lines.append(f"[{check['status'].upper()}] {check['name']}: {check['message']}")
        if check["action"]:
            lines.append("  Fix: " + check["action"])
    lines += ["", report["scope"]]
    return "\n".join(lines)


MODEL_NAME = "mlx-community/Qwen3-4B-Instruct-2507-4bit"
MODEL_REVISION = "50d427756c6b1b2fe0c0a10f67fbda1fc8e82c1b"


def installed_package(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def model_files_ready(path: Path) -> bool:
    try:
        config = json.loads((path / "config.json").read_text())
        return (
            isinstance(config, dict)
            and (path / "tokenizer.json").is_file()
            and any(
                p.is_file() and p.stat().st_size for p in path.glob("*.safetensors")
            )
        )
    except (OSError, ValueError):
        return False


def download_default_model(destination: Path) -> None:
    # An explicit setup action, never inference or an implicit paid API call.
    os.environ.setdefault("HF_HOME", str(DATA / "hf"))
    os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
    try:
        from huggingface_hub import snapshot_download
    except ImportError as exc:
        raise RuntimeError(
            "Install the local extra first: python -m pip install -c env/runtime-constraints.txt -e '.[local]'"
        ) from exc
    snapshot_download(
        MODEL_NAME,
        revision=MODEL_REVISION,
        local_dir=destination,
        token=False,
        max_workers=2,
        allow_patterns=[
            "*.json",
            "*.safetensors",
            "*.jinja",
            "*.txt",
            "LICENSE*",
            "README.md",
        ],
    )
    dump(
        destination / "repo2demo-provenance.json",
        {"model": MODEL_NAME, "revision": MODEL_REVISION, "license": "Apache-2.0"},
    )


def setup_environment(
    backend: Backend = "local", browser: bool = True, timeout: float = 900
) -> dict:
    """Explicitly bootstrap only trusted runtime images and the pinned local model."""
    from .execute import prepare_runtime_images

    data = DATA.expanduser()
    check_disk()
    data.mkdir(parents=True, exist_ok=True)
    model = Path(
        os.environ.get("REPO2DEMO_MODEL", str(data / "models/qwen3-4b"))
    ).expanduser()
    if backend == "local":
        if platform.system() != "Darwin" or platform.machine().lower() not in {
            "arm64",
            "aarch64",
        }:
            raise RuntimeError(
                "The local MLX backend requires Apple Silicon macOS. Select an optional API backend to prepare this host instead."
            )
        if model != data / "models/qwen3-4b" and not model_files_ready(model):
            raise RuntimeError(
                "Custom REPO2DEMO_MODEL is incomplete. Install that model, or unset the variable to use the pinned default."
            )
    images = prepare_runtime_images(browser=browser, timeout=timeout)
    model_downloaded = False
    if backend == "local" and not model_files_ready(model):
        print(
            "SETUP downloading pinned ungated model to " + scrub(str(model)), flush=True
        )
        download_default_model(model)
        model_downloaded = True
    report = inspect_environment(backend, browser)
    report["setup"] = {"runtime_images": images, "model_downloaded": model_downloaded}
    report["scope"] = (
        "Trusted runtime setup completed. The final checks inspect prerequisites; individual repositories still require successful installation, execution and grounded captions."
    )
    return report
