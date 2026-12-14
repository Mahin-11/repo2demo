"""Host-side safety boundaries. No repository code is imported here."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any

MIN_FREE = 8_000_000_000


def default_data_root() -> Path:
    configured = os.environ.get("REPO2DEMO_DATA")
    if configured:
        return Path(configured).expanduser()
    external = Path("/Volumes/Untitled")
    if external.is_dir():
        return external / "repo2demo"
    return (
        Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local/share")))
        / "repo2demo"
    )


DATA = default_data_root()
# Match structured credentials and well-known token formats; never persist matches.
PATTERNS = [
    re.compile(
        r"(?i)(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-(?:proj-)?[A-Za-z0-9_-]{16,}|(?:AKIA|ASIA)[0-9A-Z]{16}|AIza[\w-]{25,}|xox[baprs]-[\w-]{12,}|hf_[A-Za-z0-9]{20,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})"
    ),
    re.compile(
        r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----[\s\S]*?(?:-----END [^-]*PRIVATE KEY-----|$)"
    ),
    re.compile(
        r"""(?i)(?:api[_-]?key|access[_-]?token|secret[_-]?key|password|authorization)["']?\s*[=:]\s*["']?(?:bearer\s+)?[A-Za-z0-9_./+\-=]{12,}"""
    ),
    re.compile(r"""(?i)https?://[^\s/:]+:[^\s/@]+@[^\s'"<>]+"""),
]
ANSI_OSC = re.compile(r"\x1b\][\s\S]*?(?:\x07|\x1b\\)")


def scrub(text: str) -> str:
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        known = os.environ.get(name)
        if known and len(known) >= 8:
            text = text.replace(known, "[REDACTED]")
    text = ANSI_OSC.sub("", text)
    for pattern in PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    return text


def check_disk() -> None:
    if DATA.exists() and not DATA.is_dir():
        raise RuntimeError(f"data_directory: expected a directory at {DATA}")
    if (
        len(DATA.parts) >= 3
        and DATA.parts[1] == "Volumes"
        and not Path(*DATA.parts[:3]).is_dir()
    ):
        raise RuntimeError(
            f"data_directory: connect the configured data drive or set REPO2DEMO_DATA: {DATA}"
        )
    location = DATA if os.environ.get("REPO2DEMO_DISK_GUARD") == "data" else Path("/")
    while not location.exists() and location != location.parent:
        location = location.parent
    free = shutil.disk_usage(location).free
    if free < MIN_FREE:
        raise RuntimeError(
            f"disk_guard: {free} free bytes on {location}; minimum {MIN_FREE}; stopped new work"
        )


def clean_env() -> dict[str, str]:
    # For trusted host utilities only. Never forward this dictionary to Docker -e.
    return {
        "PATH": os.defpath + ":/opt/homebrew/bin:/usr/local/bin",
        "HOME": str(Path.home()),
        "LANG": "en_US.UTF-8",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_COUNT": "0",
    }


def dump(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(scrub(json.dumps(value, indent=2, ensure_ascii=False)) + "\n")


def host(args: list[str], *, timeout: float = 60, cwd: Path | None = None) -> str:
    r = subprocess.run(
        args, cwd=cwd, env=clean_env(), capture_output=True, timeout=timeout
    )
    output = scrub((r.stdout + r.stderr).decode("utf-8", "replace"))
    if r.returncode:
        raise RuntimeError(output[:8000])
    return output.strip()


def scan_text(text: str) -> bool:
    return any(p.search(text) for p in PATTERNS)


# Exact synthetic fixture approved by the user on 2026-12-12.
APPROVED_FIXTURE_DIGEST = (
    "204a820586d90ab724a05d59f4e915e50838ae5d9e487e62964f83c1e6d678b2"
)


def publication_matches(text: str, location: str) -> bool:
    for pattern in PATTERNS:
        for match in pattern.finditer(text):
            approved = (
                location == "tests/test_core.py"
                and hashlib.sha256(match.group().encode()).hexdigest()
                == APPROVED_FIXTURE_DIGEST
            )
            if not approved:
                return True
    return False


def scan_repository(root: Path) -> list[str]:
    """Return only locations, including every historical blob; never matched secrets."""
    findings: list[str] = []
    for path in root.rglob("*"):
        if any(
            x in path.parts for x in (".git", ".venv", "__pycache__", ".pytest_cache")
        ):
            continue
        if path.is_symlink():
            continue
        if path.is_file() and path.stat().st_size < 5_000_000:
            raw = path.read_bytes()
            if b"\0" not in raw and publication_matches(
                raw.decode("utf-8", "replace"), str(path.relative_to(root))
            ):
                findings.append(str(path.relative_to(root)))
    listing = host(["git", "rev-list", "--objects", "--all"], cwd=root)
    for row in listing.splitlines():
        sha, _, name = row.partition(" ")
        kind = host(["git", "cat-file", "-t", sha], cwd=root)
        if kind in {"blob", "commit", "tag"}:
            r = subprocess.run(
                ["git", "cat-file", "-p", sha],
                cwd=root,
                env=clean_env(),
                capture_output=True,
                check=True,
            )
            if publication_matches(r.stdout.decode("utf-8", "replace"), name):
                findings.append(f"history:{sha}:{name}")
    return sorted(set(findings))


@contextmanager
def wall_clock(seconds: float):
    """Bound the complete CLI run, including source inspection and composition."""
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError(
            "Run the pipeline on the main thread so its hard deadline can be enforced"
        )
    previous = signal.getsignal(signal.SIGALRM)

    def expire(signum, frame):
        raise TimeoutError("hard wall-clock timeout")

    signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
