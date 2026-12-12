"""Non-root resource-limited Docker execution; zero repository code on host."""

from __future__ import annotations

import json
import math
import os
import re
import selectors
import shutil
import subprocess
import time
import uuid
from pathlib import Path

from .models import Plan
from .record import TERMINAL_RUNNER, WEB_RUNNER, evidence, scrub_events
from .security import check_disk, clean_env, host, scrub

IMAGE = "python:3.11.14-slim-bookworm@sha256:65a93d69fa75478d554f4ad27c85c1e69fa184956261b4301ebaf6dbb0a3543d"
BROWSER_IMAGE = "repo2demo-tools:0.1"


def docker_args(
    name: str, folder: Path, network: bool, image: str = IMAGE
) -> list[str]:
    return [
        "docker",
        "run",
        "--name",
        name,
        "--init",
        "--user",
        "1000:1000",
        "--cpus",
        "2",
        "--memory",
        "1536m",
        "--memory-swap",
        "1536m",
        "--pids-limit",
        "256" if image == BROWSER_IMAGE else "128",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev," + ("exec" if network else "noexec") + ",size=134217728",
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
) -> list[dict]:
    check_disk()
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
    sel = selectors.DefaultSelector()
    assert process.stdout is not None
    sel.register(process.stdout, selectors.EVENT_READ)
    try:
        while True:
            if time.monotonic() >= deadline:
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


def run_plan(plan: Plan, folder: Path, deadline: float) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "home").mkdir(exist_ok=True)
    # exFAT does not implement POSIX permissions; Docker Desktop exposes this mount writable.
    setup = [
        "/usr/local/bin/python -m venv --without-pip --system-site-packages /output/venv",
        *plan.install,
    ]
    installed = capture(
        folder, TERMINAL_RUNNER, setup, network=True, deadline=deadline, stage="install"
    )
    provenance = []
    if any(
        "pip" in command and "install" in command for command in plan.install
    ) and any(
        (folder / "repo" / name).exists()
        for name in ("pyproject.toml", "setup.py", "setup.cfg")
    ):
        probe = "python -c \"import importlib.metadata as m,json; origins=[json.loads(d.read_text('direct_url.json') or '{}').get('url','') for d in m.distributions()]; source=[x for x in origins if x.startswith('file:///output/repo')]; assert source, 'No installed distribution originates from cloned source'; print('SOURCE_ORIGIN='+','.join(source))\""
        provenance = capture(
            folder,
            TERMINAL_RUNNER,
            [probe],
            network=False,
            deadline=deadline,
            stage="install",
        )
    ran = capture(
        folder,
        TERMINAL_RUNNER,
        {
            "commands": [d.command for d in plan.demos],
            "http_fixture": any("127.0.0.1:8765" in d.command for d in plan.demos),
        },
        network=False,
        deadline=deadline,
        stage="run",
    )
    lines = evidence(ran)
    for index, demo in enumerate(plan.demos):
        output = "\n".join(row["text"] for row in lines if row["command"] == index)
        if not all(marker in output for marker in demo.success_contains):
            raise SandboxError(
                "Command exited 0 but expected output assertion missing for demo "
                + str(index)
                + ". Required literal substrings: "
                + repr(demo.success_contains)
                + ". Actual visible output: "
                + output[-2500:]
                + "\nRepair the assertion using actual visible text (no markup) if the command worked. Do not fabricate output.",
                "run",
                ran,
            )
    if not lines:
        raise SandboxError("No visible output", "run", ran)
    if plan.project_type == "web app":
        try:
            host(["docker", "image", "inspect", BROWSER_IMAGE])
        except Exception:
            from .security import DATA

            archive = DATA / "tooling-image.tar"
            if not archive.exists() or (
                os.environ.get("REPO2DEMO_DISK_GUARD") != "data"
                and shutil.disk_usage("/").free < 10_000_000_000
            ):
                raise SandboxError(
                    "infrastructure: browser image requires at least 10 GB free before loading",
                    "run",
                    ran,
                )
            host(
                ["docker", "image", "load", "-i", str(archive)],
                timeout=max(1, deadline - time.monotonic()),
            )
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
        "install_events": installed,
        "provenance_events": provenance,
        "events": ran,
        "evidence": lines,
        "network_during_run": "none",
        "limits": {
            "uid": 1000,
            "cpus": 2,
            "memory": "1536m",
            "pids": 128,
            "browser_pids": 256 if plan.project_type == "web app" else None,
            "read_only_root": True,
        },
        "image": IMAGE,
    }
