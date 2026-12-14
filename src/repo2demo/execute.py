"""Non-root resource-limited Docker execution; zero repository code on host."""

from __future__ import annotations

import json
import math
import os
import re
import selectors
import shutil
import sys
import shlex
import subprocess
import time
import tomllib
import uuid
from pathlib import Path

from .commands import extract_python_source, python_snippet_command
from .models import Plan
from .record import TERMINAL_RUNNER, WEB_RUNNER, evidence, scrub_events
from .security import DATA, MIN_FREE, check_disk, clean_env, dump, host, scrub

IMAGE = "repo2demo-python:0.2"
BROWSER_IMAGE = "repo2demo-tools:0.2"
RUNTIME_CONTEXT = Path(__file__).resolve().parent / "runtime"
CLI_DOCKERFILE = RUNTIME_CONTEXT / "python.Dockerfile"
BROWSER_DOCKERFILE = RUNTIME_CONTEXT / "browser.Dockerfile"
INSTALL_TMP_BYTES = 2 * 1024 * 1024 * 1024
RUN_TMP_BYTES = 128 * 1024 * 1024
INSTALL_MEMORY = "3072m"
RUN_MEMORY = "1536m"


def prepare_runtime_images(
    *, browser: bool = False, timeout: float = 900
) -> dict[str, str]:
    """Prepare only project-owned tooling, before a target's execution deadline."""
    check_disk()
    selected = [(IMAGE, CLI_DOCKERFILE)]
    if browser:
        selected.append((BROWSER_IMAGE, BROWSER_DOCKERFILE))
    deadline = time.monotonic() + timeout
    prepared = {}
    for image, dockerfile in selected:
        try:
            identity = host(
                ["docker", "image", "inspect", "--format", "{{.Id}}", image]
            )
        except RuntimeError:
            if not dockerfile.is_file():
                raise RuntimeError(
                    f"Trusted runtime resource is missing: {dockerfile.name}"
                )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Runtime setup deadline exceeded")
            print("SETUP building trusted runtime " + image, flush=True)
            host(
                [
                    "docker",
                    "build",
                    "--quiet",
                    "--file",
                    str(dockerfile),
                    "--tag",
                    image,
                    str(RUNTIME_CONTEXT),
                ],
                timeout=remaining,
            )
            identity = host(
                ["docker", "image", "inspect", "--format", "{{.Id}}", image]
            )
        prepared[image] = identity
    return prepared


def runtime_identity() -> tuple[int, int]:
    """Match native bind ownership without ever running a container as root."""
    uid = getattr(os, "getuid", lambda: 1000)()
    gid = getattr(os, "getgid", lambda: 1000)()
    return (uid, gid) if uid > 0 else (1000, 1000)


def _validate_root_sandbox(folder: Path) -> None:
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("Sandbox ownership preparation requires a real directory")
    resolved = folder.resolve()
    data_root = DATA.resolve()
    if (
        data_root == Path(data_root.anchor)
        or resolved in {data_root, Path(resolved.anchor), Path.home().resolve()}
        or not resolved.is_relative_to(data_root)
    ):
        raise ValueError(
            "Root sandbox ownership preparation is limited to fresh DATA subdirectories"
        )
    repo = folder / "repo"
    if repo.is_symlink() or not repo.is_dir():
        raise ValueError("Fresh sandbox must contain its own real repository directory")


def prepare_sandbox_access(folder: Path) -> None:
    """Root hosts transfer only a fresh, owned DATA sandbox before installation."""
    if getattr(os, "getuid", lambda: 1000)() != 0:
        return
    _validate_root_sandbox(folder)
    uid, gid = runtime_identity()
    for directory, directories, files in os.walk(folder, followlinks=False):
        os.chown(directory, uid, gid, follow_symlinks=False)
        for name in [*directories, *files]:
            os.chown(Path(directory) / name, uid, gid, follow_symlinks=False)


def check_capture_reserve() -> None:
    """Poll filesystem capacity only; never traverse target-controlled output."""
    check_disk()
    if not DATA.is_dir():
        raise RuntimeError("disk_guard: the configured data directory is unavailable")
    free = shutil.disk_usage(DATA).free
    if free < MIN_FREE:
        raise RuntimeError(
            f"disk_guard: {free} free bytes on data filesystem; minimum {MIN_FREE}; stopped running sandbox"
        )


def docker_args(
    name: str, folder: Path, network: bool, image: str = IMAGE
) -> list[str]:
    uid, gid = runtime_identity()
    return [
        "docker",
        "run",
        "--name",
        name,
        "--init",
        "--user",
        f"{uid}:{gid}",
        "--cpus",
        "2",
        "--memory",
        INSTALL_MEMORY if network else RUN_MEMORY,
        "--memory-swap",
        INSTALL_MEMORY if network else RUN_MEMORY,
        "--pids-limit",
        "256" if image == BROWSER_IMAGE else "128",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev,"
        + ("exec" if network else "noexec")
        + f",size={INSTALL_TMP_BYTES if network else RUN_TMP_BYTES}",
        "--shm-size",
        "128m",
        "--network",
        "bridge" if network else "none",
        "--log-driver",
        "none",
        "--env",
        "HOME=/output/home",
        "--env",
        "PATH=/output/venv/bin:/usr/local/bin:/usr/bin:/bin",
        "--env",
        "SETUPTOOLS_SCM_PRETEND_VERSION=0.0.0+repo2demo",
        "--env",
        "PIP_DISABLE_PIP_VERSION_CHECK=1",
        "--env",
        "PIP_NO_CACHE_DIR=1",
        "--env",
        "TMPDIR=/tmp",
        "--env",
        "TERM=xterm-256color",
        "--env",
        "COLUMNS=100",
        "--env",
        "LINES=30",
        "--workdir",
        "/output/repo",
        "--mount",
        f"type=bind,src={folder.resolve()},dst=/output",
        "--entrypoint",
        "/usr/local/bin/python",
        image,
    ]


class SandboxError(RuntimeError):
    def __init__(self, message: str, stage: str, events: list[dict]) -> None:
        super().__init__(message)
        self.stage = stage
        self.events = events


def validate_event(event: object, elapsed: float, *, browser: bool, count: int) -> dict:
    """The same-UID target can forge recorder output: validate every field."""
    if not isinstance(event, dict) or event.get("kind") not in {
        "command",
        "output",
        "exit",
        "frame",
    }:
        raise ValueError("invalid recorder event kind")
    timestamp = event.get("t")
    if (
        type(timestamp) not in (int, float)
        or not math.isfinite(timestamp)
        or not 0 <= timestamp <= elapsed + 2
    ):
        raise ValueError("invalid recorder timestamp")
    index = event.get("index")
    if type(index) is not int or not 0 <= index < count:
        raise ValueError("invalid recorder command index")
    if not isinstance(event.get("data"), str) or len(event["data"]) > 100_000:
        raise ValueError("invalid recorder text")
    if event["kind"] == "exit" and (
        type(event.get("code")) is not int or not -255 <= event["code"] <= 255
    ):
        raise ValueError("invalid recorder exit status")
    if event["kind"] == "frame" and (
        not browser
        or not isinstance(event.get("file"), str)
        or not re.fullmatch(r"[0-9]{5}\.png", event["file"])
    ):
        raise ValueError("invalid recorder frame")
    return event


def capture(
    folder: Path,
    script: str,
    payload: object,
    *,
    network: bool,
    deadline: float,
    stage: str,
    image: str = IMAGE,
    prepare_access: bool = False,
) -> list[dict]:
    check_disk()
    if prepare_access:
        try:
            prepare_sandbox_access(folder)
        except (OSError, ValueError) as exc:
            raise SandboxError(
                "infrastructure: cannot prepare fresh sandbox ownership: " + str(exc),
                stage,
                [],
            ) from exc
    try:
        host(["docker", "image", "inspect", image])
    except RuntimeError as exc:
        raise SandboxError(
            "infrastructure: required runtime image "
            + image
            + " is unavailable; ensure Docker is running and run repo2demo setup",
            stage,
            [],
        ) from exc
    name = "repo2demo-" + uuid.uuid4().hex[:12]
    cmd = docker_args(name, folder, network, image) + [
        "-I",
        "-u",
        "-c",
        script,
        json.dumps(payload),
    ]
    process = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=clean_env()
    )
    started = time.monotonic()
    count = (
        1
        if script == WEB_RUNNER
        else len(payload["commands"] if isinstance(payload, dict) else payload)
    )
    events = []
    raw = bytearray()
    total = 0
    error = ""
    fatal = False
    next_reserve_check = started
    sel = selectors.DefaultSelector()
    assert process.stdout is not None
    sel.register(process.stdout, selectors.EVENT_READ)
    try:
        while True:
            now = time.monotonic()
            if now >= next_reserve_check:
                try:
                    check_capture_reserve()
                except (OSError, RuntimeError) as exc:
                    error = "infrastructure: " + str(exc)
                    break
                next_reserve_check = now + 1
            if now >= deadline:
                error = "hard wall-clock timeout"
                break
            for key, _ in sel.select(0.2):
                block = os.read(key.fileobj.fileno(), 65536)
                if not block:
                    sel.unregister(key.fileobj)
                    continue
                total += len(block)
                if total > 4_000_000:
                    error = "output limit exceeded (4 MB)"
                    fatal = True
                    break
                raw.extend(block)
                while b"\n" in raw:
                    row, _, rest = raw.partition(b"\n")
                    raw = bytearray(rest)
                    try:
                        value = json.loads(row)
                    except ValueError:
                        error += scrub(row.decode("utf-8", "replace")) + "\n"
                        continue
                    try:
                        value = validate_event(
                            value,
                            time.monotonic() - started,
                            browser=script == WEB_RUNNER,
                            count=count,
                        )
                        if events and value["t"] < events[-1]["t"]:
                            raise ValueError("recorder timestamps out of order")
                        events.append(value)
                    except ValueError as exc:
                        error = str(exc)
                        fatal = True
                        break
            if fatal:
                break
            if process.poll() is not None and not sel.get_map():
                break
        if error:
            host(["docker", "rm", "-f", name], timeout=15)
        try:
            code = process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            code = process.wait()
        safe = scrub_events(events)
        if code or error:
            tail = "".join(e.get("data", "") for e in safe)[-5000:]
            raise SandboxError(
                scrub(error + tail) or f"Container exited {code}", stage, safe
            )
        return safe
    finally:
        sel.close()
        try:
            host(["docker", "rm", "-f", name], timeout=15)
        except Exception:
            pass
        if process.poll() is None:
            process.kill()
            process.wait()


SOURCE_PROBE = "from pathlib import Path\nfrom urllib.parse import urlparse, unquote\nimport importlib.metadata as metadata\nimport json\nroot = Path('/output/repo')\norigins = []\nfor distribution in metadata.distributions():\n    try:\n        direct = json.loads(distribution.read_text('direct_url.json') or '{}').get('url', '')\n        if direct:\n            parsed = urlparse(direct)\n            if parsed.scheme != 'file' or parsed.netloc not in ('', 'localhost'):\n                continue\n            location = Path(unquote(parsed.path)).resolve()\n        else:\n            location = Path(distribution.locate_file('')).resolve()\n        if location.is_relative_to(root):\n            origins.append(location.as_uri())\n    except (ValueError, TypeError, OSError):\n        continue\nassert origins, 'No installed distribution originates from cloned source'\nprint('SOURCE_ORIGIN=' + ','.join(sorted(set(origins))))\n"


def installable_python_source(repo: Path) -> bool:
    if (repo / "setup.py").is_file():
        return True
    manifest = repo / "pyproject.toml"
    if manifest.is_file():
        try:
            value = tomllib.loads(manifest.read_text())
            if value.get("project", {}).get("name") or value.get("tool", {}).get(
                "poetry", {}
            ).get("name"):
                return True
        except (ValueError, OSError):
            pass
    config = repo / "setup.cfg"
    return config.is_file() and "[metadata]" in config.read_text()


def editable_source_install(command: str, repo: Path) -> str:
    """Normalize only literal, simple local-source pip targets; preserve proposals."""
    if any(
        character in command
        for character in ("$", "`", "\n", "\r", "*", "?", "~", "{", "}", "(", ")", "#")
    ):
        return command
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|<>")
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError:
        return command
    if not tokens or any(token and set(token) <= set(";&|<>") for token in tokens):
        return command
    if tokens[0] in {
        "pip",
        "pip3",
        "pip3.11",
        "/output/venv/bin/pip",
        "/output/venv/bin/pip3",
        "/output/venv/bin/pip3.11",
    }:
        install = 1
    elif (
        len(tokens) >= 4
        and re.fullmatch(r"(?:/output/venv/bin/)?python(?:3(?:\.11)?)?", tokens[0])
        and tokens[1:3] == ["-m", "pip"]
    ):
        install = 3
    else:
        return command
    if len(tokens) <= install or tokens[install] != "install":
        return command
    value_options = {
        "-e",
        "--editable",
        "-r",
        "--requirement",
        "-c",
        "--constraint",
        "--build-constraint",
        "--upgrade-strategy",
        "--target",
        "-t",
        "--prefix",
        "--root",
        "--platform",
        "--python-version",
        "--implementation",
        "--abi",
        "--index-url",
        "-i",
        "--extra-index-url",
        "--find-links",
        "-f",
        "--trusted-host",
        "--config-settings",
        "-C",
        "--global-option",
        "--install-option",
        "--cache-dir",
        "--timeout",
        "--retries",
        "--proxy",
        "--cert",
        "--client-cert",
        "--log",
        "--report",
        "--group",
        "--only-binary",
        "--no-binary",
        "--progress-bar",
        "--root-user-action",
    }
    flags = {
        "--upgrade",
        "-U",
        "--pre",
        "--no-deps",
        "--no-build-isolation",
        "--force-reinstall",
        "--ignore-installed",
        "--no-cache-dir",
        "--prefer-binary",
        "--user",
        "--break-system-packages",
        "--compile",
        "--no-compile",
        "--use-pep517",
        "--no-use-pep517",
        "--require-hashes",
        "--dry-run",
        "--ignore-requires-python",
    }
    normalized = tokens[: install + 1]
    position = install + 1
    changed = False
    positional = False
    while position < len(tokens):
        token = tokens[position]
        if not positional and token == "--":
            normalized.append(token)
            position += 1
            positional = True
            continue
        if not positional and token.startswith("-"):
            option, equal, value = token.partition("=")
            if option in value_options:
                normalized.append(token)
                if not equal:
                    if position + 1 >= len(tokens):
                        return command
                    normalized.append(tokens[position + 1])
                    position += 1
            elif token in flags or re.fullmatch(r"-(?:q+|v+)", token):
                normalized.append(token)
            elif token.startswith("-e") and len(token) > 2:
                normalized.append(token)
            else:
                return command
            position += 1
            continue
        target = re.sub(r"\[[A-Za-z0-9_,.-]+\]$", "", token)
        directory = None
        if ":" not in target:
            if target == "/output/repo":
                directory = repo
            elif target.startswith("/output/repo/"):
                directory = repo / target[len("/output/repo/") :]
            elif not target.startswith("/"):
                directory = repo / target
        try:
            local = (
                directory is not None
                and directory.resolve().is_relative_to(repo.resolve())
                and directory.is_dir()
                and not any(
                    (directory / name).is_symlink()
                    for name in ("setup.py", "pyproject.toml", "setup.cfg")
                )
                and installable_python_source(directory)
            )
        except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
            local = False
        if local and not positional:
            normalized.append("-e")
            changed = True
        elif local and positional:
            # Inserting an option after -- changes pip semantics; leave this command alone.
            return command
        normalized.append(token)
        position += 1
    return shlex.join(normalized) if changed else command


def source_install_commands(plan: Plan, repo: Path) -> list[str]:
    commands = [editable_source_install(command, repo) for command in plan.install]
    local_install = False
    for command in commands:
        if not re.search(r"\bpip(?:3)?\s+install\b", command):
            continue
        try:
            tokens = shlex.split(command)
        except ValueError:
            continue
        local_install |= any(
            token in {".", "/output/repo"}
            or token.startswith((".[", "./", "/output/repo/"))
            for token in tokens
        )
    if installable_python_source(repo) and not local_install:
        commands.append("python -m pip install -e .")
    return commands


PIP_SHIMS = "import os\nfrom pathlib import Path\ndirectory=Path('/output/venv/bin')\nscript='#!/bin/sh\\nexec /output/venv/bin/python -m pip \"$@\"\\n'\nfor name in ('pip','pip3','pip3.11'):\n    descriptor=os.open(directory/name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o755)\n    with os.fdopen(descriptor,'w',encoding='utf-8') as output:\n        output.write(script)\n"


def materialize_demo_files(plan: Plan, folder: Path) -> None:
    """Stage generated harnesses outside cloned source, before untrusted install."""
    files = plan.files
    if not files:
        return
    if not isinstance(files, dict) or len(files) > 6:
        raise ValueError("At most six generated demo files are allowed")
    checked = []
    total = 0
    for name, text in files.items():
        if not isinstance(name, str) or not isinstance(text, str):
            raise ValueError("Generated demo files require text names and contents")
        parts = name.split("/")
        if (
            not name
            or "\\" in name
            or any(
                not part or part in {".", ".."} or part.startswith(".")
                for part in parts
            )
            or "\x00" in name
            or len(text) > 6000
        ):
            raise ValueError("Unsafe generated demo file path or oversized contents")
        total += len(text)
        checked.append((parts, text))
    if total > 24000:
        raise ValueError("Generated demo files exceed 24000 characters")
    if folder.is_symlink():
        raise ValueError("The sandbox folder cannot be a symlink")
    directory = folder / "demo"
    directory.mkdir(mode=0o700, exist_ok=False)
    for parts, text in checked:
        parent = directory
        for component in parts[:-1]:
            parent = parent / component
            if parent.is_symlink():
                raise ValueError("Generated demo parents cannot be symlinks")
            parent.mkdir(mode=0o700, exist_ok=True)
            if not parent.is_dir():
                raise ValueError("Generated demo parent is not a directory")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(parent / parts[-1], flags, 0o644)
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            output.write(text)
    if sys.platform == "darwin" and Path("/usr/sbin/dot_clean").exists():
        host(["/usr/sbin/dot_clean", "-m", str(directory)], timeout=60)


def terminal_display_commands(commands: list[str]) -> list[str | None]:
    """Show source only for our exact adapter; commands remain the execution input."""
    displays = []
    for command in commands:
        source = extract_python_source(command)
        display = None
        if source is not None:
            try:
                canonical = python_snippet_command(source, explicit=True)
            except ValueError:
                canonical = None
            if canonical is not None and command.strip() == canonical:
                candidate = "Python snippet (expressions displayed):\n" + source
                candidate = candidate.replace("\r\n", "\n").replace("\n", "\r\n")
                if len(candidate) <= 6000:
                    display = candidate
        displays.append(display)
    return displays


def run_plan(plan: Plan, folder: Path, deadline: float) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "home").mkdir(exist_ok=True)
    materialize_demo_files(plan, folder)
    runtime_image = BROWSER_IMAGE if plan.project_type == "web app" else IMAGE
    # exFAT does not implement POSIX permissions; Docker Desktop exposes this mount writable.
    setup = [
        "/usr/local/bin/python -m venv --without-pip --system-site-packages /output/venv",
        "/usr/local/bin/python -I -c " + shlex.quote(PIP_SHIMS),
        *source_install_commands(plan, folder / "repo"),
    ]
    installed = capture(
        folder,
        TERMINAL_RUNNER,
        setup,
        network=True,
        deadline=deadline,
        stage="install",
        image=runtime_image,
        prepare_access=True,
    )
    dump(folder.parent / "install-events.json", installed)
    provenance = []
    if installable_python_source(folder / "repo"):
        probe = "python -I -c " + shlex.quote(SOURCE_PROBE)
        provenance = capture(
            folder,
            TERMINAL_RUNNER,
            [probe],
            network=False,
            deadline=deadline,
            stage="install",
            image=runtime_image,
        )
    dump(folder.parent / "source-provenance.json", provenance)
    commands = [d.command for d in plan.demos]
    ran = capture(
        folder,
        TERMINAL_RUNNER,
        {
            "commands": commands,
            "display_commands": terminal_display_commands(commands),
            "http_fixture": any(
                re.search(
                    r"(?<![\w.-])(?:127\.0\.0\.1|localhost):8765(?=[/\s\'\"?#]|$)",
                    d.command,
                )
                for d in plan.demos
            ),
        },
        network=False,
        deadline=deadline,
        stage="run",
        image=runtime_image,
    )
    lines = evidence(ran)
    checks = []
    for index, demo in enumerate(plan.demos):
        output = "\n".join(row["text"] for row in lines if row["command"] == index)
        missing = [marker for marker in demo.success_contains if marker not in output]
        checks.append(
            {
                "command": index,
                "predicted": demo.success_contains,
                "missing": missing,
                "matched": not missing,
            }
        )
    expected_checks = {
        "all_matched": all(row["matched"] for row in checks),
        "checks": checks,
        "policy": "Predictions are advisory; recorded output is authoritative. Functional benchmark success requires a separate frame review.",
    }
    if not lines and plan.project_type != "web app":
        raise SandboxError("No visible output", "run", ran)
    if plan.project_type == "web app":
        web = capture(
            folder,
            WEB_RUNNER,
            plan.model_dump(),
            network=False,
            deadline=deadline,
            stage="run",
            image=BROWSER_IMAGE,
        )
        # Offset browser recording beyond the smoke command; no time compression.
        offset = ran[-1]["t"] + 1 if ran else 0
        web = [event | {"t": event["t"] + offset} for event in web]
        ran += web
        lines = evidence(ran)
    return {
        "executed_commands": commands,
        "installed_commands": setup,
        "expected_checks": expected_checks,
        "install_events": installed,
        "provenance_events": provenance,
        "events": ran,
        "evidence": lines,
        "network_during_run": "none",
        "limits": {
            "uid": runtime_identity()[0],
            "gid": runtime_identity()[1],
            "cpus": 2,
            "memory": RUN_MEMORY,
            "install_memory": INSTALL_MEMORY,
            "run_memory": RUN_MEMORY,
            "pids": 128,
            "browser_pids": 256 if plan.project_type == "web app" else None,
            "install_tmp_bytes": INSTALL_TMP_BYTES,
            "run_tmp_bytes": RUN_TMP_BYTES,
            "install_tmpdir": "/tmp",
            "install_disk_quota_bytes": None,
            "data_filesystem_reserve_bytes": MIN_FREE,
            "disk_reserve_poll_seconds": 1,
            "read_only_root": True,
        },
        "image": runtime_image,
    }
