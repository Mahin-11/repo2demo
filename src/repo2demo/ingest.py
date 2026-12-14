"""Clone data, inspect text; never execute repository programs on the host."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import sys
import tomllib
from pathlib import Path
from urllib.parse import urlparse

from .security import DATA, check_disk, host, scrub

MANIFESTS = {
    "pyproject.toml",
    "requirements.txt",
    "package.json",
    "Cargo.toml",
    "Makefile",
    "Dockerfile",
    "setup.cfg",
    "setup.py",
    "devcontainer.json",
}
EXCLUDED = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "weights",
    "recordings",
}


def github_url(value: str) -> str:
    u = urlparse(value)
    if (
        u.scheme != "https"
        or u.hostname != "github.com"
        or u.username
        or u.password
        or u.query
        or u.fragment
        or u.port
    ):
        raise ValueError("Expected a credential-free https://github.com/owner/repo URL")
    parts = u.path.strip("/").removesuffix(".git").split("/")
    if len(parts) != 2 or not all(
        re.fullmatch(r"[A-Za-z0-9_.-]+", x) and x not in {".", ".."} for x in parts
    ):
        raise ValueError("Expected one public GitHub repository, without subpaths")
    return "https://github.com/" + "/".join(parts)


def ingest(source: str, sha: str | None = None) -> tuple[Path, dict]:
    check_disk()
    local = Path(source).expanduser()
    if local.is_dir():
        allowed = {
            Path.home() / "Developer" / x
            for x in ("repo2demo", "PlaybookVision", "laptop-llm-speedrun")
        }
        if local.resolve() not in allowed:
            raise ValueError(
                "Local paths are limited to the three authorized dogfood projects"
            )
        root = local.resolve()
        commit = host(["git", "rev-parse", "HEAD"], cwd=root)
        identity = str(root)
    else:
        identity = github_url(source)
        if sha and not re.fullmatch(r"[a-f0-9]{40}", sha):
            raise ValueError("Commit must be a full 40-character SHA")
        key = hashlib.sha256((identity + (sha or "HEAD")).encode()).hexdigest()[:16]
        root = DATA / "clones" / key
        if not root.exists():
            root.parent.mkdir(parents=True, exist_ok=True)
            try:
                host(
                    [
                        "git",
                        "-c",
                        "core.hooksPath=/dev/null",
                        "-c",
                        "protocol.file.allow=never",
                        "-c",
                        "http.version=HTTP/1.1",
                        "clone",
                        "--depth=1",
                        "--no-recurse-submodules",
                        identity,
                        str(root),
                    ],
                    timeout=120,
                )
                if sha:
                    host(
                        ["git", "-C", str(root), "fetch", "--depth=1", "origin", sha],
                        timeout=120,
                    )
                    host(
                        [
                            "git",
                            "-C",
                            str(root),
                            "-c",
                            "core.hooksPath=/dev/null",
                            "checkout",
                            "--detach",
                            "FETCH_HEAD",
                        ]
                    )
            except Exception:
                shutil.rmtree(root, ignore_errors=True)
                raise
        commit = host(["git", "rev-parse", "HEAD"], cwd=root)
        if sha and sha != commit:
            raise ValueError("Cached checkout does not match pinned SHA")
    paths = list(source_files(root))
    total = sum(path.stat().st_size for path in paths)
    if total > 150_000_000:
        raise ValueError("Repository snapshot exceeds 150 MB source limit")
    files = [str(path.relative_to(root)) for path in paths]
    candidates = [
        path
        for path in paths
        if path.name in MANIFESTS or path.name.lower().startswith("readme")
    ]
    candidates.sort(
        key=lambda path: (
            len(path.relative_to(root).parts),
            path.name not in MANIFESTS,
            str(path),
        )
    )
    docs = {
        str(path.relative_to(root)): scrub(path.read_text(errors="replace")[:10000])
        for path in candidates[:20]
    }
    source_digest = hashlib.sha256()
    for path in paths:
        source_digest.update(str(path.relative_to(root)).encode())
        source_digest.update(path.read_bytes())
    context = {
        "source_digest": source_digest.hexdigest(),
        "source": identity,
        "sha": commit,
        "name": root.name if local.is_dir() else identity.split("/")[-1],
        "files": files[:500],
        "documents": docs,
        "entry_points": find_entry_points(root, files),
    }
    context["entry_code"] = {
        name: scrub((root / name).read_text(errors="replace")[:2200])
        for name in [name for name in context["entry_points"] if name.endswith(".py")][
            :2
        ]
    }
    examples = [
        path
        for path in paths
        if path.suffix == ".py"
        and path.name != "__init__.py"
        and 40 <= path.stat().st_size <= 5000
        and any(
            part in {"examples", "example", "demo", "demos", "docs_src"}
            for part in path.relative_to(root).parts
        )
    ]
    examples.sort(
        key=lambda path: (len(path.relative_to(root).parts), path.stat().st_size)
    )
    context["source_examples"] = {
        str(path.relative_to(root)): scrub(path.read_text(errors="replace")[:1800])
        for path in examples[:2]
    }
    return root, context


def find_entry_points(root: Path, files: list[str]) -> list[str]:
    """Prioritize declared Python launch modules by reading metadata as data."""
    available = set(files)
    declared = []
    if "pyproject.toml" in available:
        try:
            project = tomllib.loads((root / "pyproject.toml").read_text())
            scripts = project.get("project", {}).get("scripts", {})
            if isinstance(scripts, dict):
                for name, target in sorted(scripts.items()):
                    if not isinstance(target, str):
                        continue
                    module = target.partition(":")[0].strip()
                    if not re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", module):
                        continue
                    relative = module.replace(".", "/")
                    candidates = [
                        relative + ".py",
                        "src/" + relative + ".py",
                        relative + "/__init__.py",
                        "src/" + relative + "/__init__.py",
                    ]
                    selected = next(
                        (value for value in candidates if value in available), None
                    )
                    if selected and selected not in declared:
                        declared.append(selected)
        except (OSError, ValueError, TypeError):
            pass
    samples = {
        "tests",
        "test",
        "docs",
        "docs_src",
        "examples",
        "example",
        "demo",
        "demos",
    }
    candidates = [
        name
        for name in files
        if Path(name).name in {"cli.py", "__main__.py", "app.py", "main.py"}
        or name.endswith(".ipynb")
    ]

    def priority(name):
        path = Path(name)
        kind = (
            0
            if path.name == "cli.py"
            else 1
            if path.name == "__main__.py"
            else 2
            if len(path.parts) == 1
            else 3
        )
        return (
            any(part in samples for part in path.parts[:-1]),
            kind,
            len(path.parts),
            name,
        )

    ordered = declared + [
        name for name in sorted(candidates, key=priority) if name not in declared
    ]
    return ordered[:25]


def source_files(root: Path):
    """Use tracked source for git projects; ignore local datasets and run caches."""
    if (root / ".git").exists():
        names = host(
            ["git", "-c", "core.fsmonitor=false", "ls-files", "-z"], cwd=root
        ).split("\0")
        paths = (root / name for name in sorted(names) if name)
    else:

        def walk():
            for directory, dirs, names in os.walk(root, followlinks=False):
                dirs[:] = sorted(
                    name
                    for name in dirs
                    if name not in EXCLUDED
                    and not name.startswith("._")
                    and not (Path(directory) / name).is_symlink()
                )
                for name in sorted(names):
                    yield Path(directory) / name

        paths = walk()
    checked_directories: dict[Path, bool] = {}
    for path in paths:
        rel = path.relative_to(root)
        if any(
            part in EXCLUDED
            or part in {".aws", ".ssh", ".npmrc", ".pypirc", ".DS_Store"}
            or part.startswith(("._", ".env"))
            for part in rel.parts
        ):
            continue
        # Public clones are inert on the host. Check each directory once instead
        # of repeating all ancestor lstats for every file on a slow external disk.
        allowed = True
        for n in range(1, len(rel.parts)):
            directory = root.joinpath(*rel.parts[:n])
            if directory not in checked_directories:
                try:
                    checked_directories[directory] = stat.S_ISDIR(
                        directory.lstat().st_mode
                    )
                except OSError:
                    checked_directories[directory] = False
            if not checked_directories[directory]:
                allowed = False
                break
        if not allowed:
            continue
        try:
            metadata = path.lstat()
        except OSError:
            continue
        if not stat.S_ISREG(metadata.st_mode):
            continue
        if path.suffix.lower() in {
            ".mp4",
            ".webm",
            ".mov",
            ".safetensors",
            ".pt",
            ".pth",
            ".onnx",
            ".zip",
            ".tar",
            ".gz",
        }:
            continue
        if metadata.st_size <= 5_000_000:
            yield path


def remove_snapshot(path: Path) -> None:
    """Remove an owned snapshot, tolerating only files already removed by exFAT."""

    def disappeared(function, filename, error):
        if not isinstance(error[1], FileNotFoundError):
            raise error[1]

    shutil.rmtree(path, onerror=disappeared)


def snapshot(root: Path, destination: Path) -> None:
    """No symlinks, special files, .env, or git config/credentials enter the mount."""
    destination.mkdir(parents=True, exist_ok=True)
    created_directories = {destination}
    for path in source_files(root):
        rel = path.relative_to(root)
        if any(
            x in EXCLUDED
            or x.startswith(".env")
            or x in {".aws", ".ssh", ".npmrc", ".pypirc"}
            for x in rel.parts
        ):
            continue
        if path.is_symlink() or not path.is_file():
            continue
        dest = destination / rel
        if dest.parent not in created_directories:
            dest.parent.mkdir(parents=True, exist_ok=True)
            created_directories.add(dest.parent)
        shutil.copyfile(path, dest)
        dest.chmod(0o644)

    # macOS creates AppleDouble metadata even for copyfile on exFAT. Remove it
    # ONLY from this fresh host-owned snapshot, before any target code runs.
    if sys.platform == "darwin" and Path("/usr/sbin/dot_clean").exists():
        host(["/usr/sbin/dot_clean", "-m", str(destination)], timeout=60)
    for directory, _, names in os.walk(destination, followlinks=False):
        for name in names:
            if name.startswith("._"):
                (Path(directory) / name).unlink()
