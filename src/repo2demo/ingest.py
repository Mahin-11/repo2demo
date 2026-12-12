"""Clone data, inspect text; never execute repository programs on the host."""
from __future__ import annotations
import hashlib
from pathlib import Path
import re
import shutil
from urllib.parse import urlparse
from .security import DATA, check_disk, host, scrub

MANIFESTS = {"pyproject.toml", "requirements.txt", "package.json", "Cargo.toml", "Makefile", "Dockerfile", "setup.cfg", "setup.py", "devcontainer.json"}
EXCLUDED = {".git", "node_modules", ".venv", "venv", "__pycache__", "weights", "recordings", "demos", "demo"}

def github_url(value: str) -> str:
    u = urlparse(value)
    if u.scheme != "https" or u.hostname != "github.com" or u.username or u.password or u.query or u.fragment or u.port:
        raise ValueError("Expected a credential-free https://github.com/owner/repo URL")
    parts = u.path.strip("/").removesuffix(".git").split("/")
    if len(parts) != 2 or not all(re.fullmatch(r"[A-Za-z0-9_.-]+", x) and x not in {".", ".."} for x in parts):
        raise ValueError("Expected one public GitHub repository, without subpaths")
    return "https://github.com/" + "/".join(parts)

def ingest(source: str, sha: str | None = None) -> tuple[Path, dict]:
    check_disk()
    local = Path(source).expanduser()
    if local.is_dir():
        allowed = {Path.home()/"Developer"/x for x in ("repo2demo", "PlaybookVision", "laptop-llm-speedrun")}
        if local.resolve() not in allowed:
            raise ValueError("Local paths are limited to the three authorized dogfood projects")
        root = local.resolve()
        commit = host(["git", "rev-parse", "HEAD"], cwd=root)
        identity = str(root)
    else:
        identity = github_url(source)
        if sha and not re.fullmatch(r"[a-f0-9]{40}", sha):
            raise ValueError("Commit must be a full 40-character SHA")
        key = hashlib.sha256((identity + (sha or "HEAD")).encode()).hexdigest()[:16]
        root = DATA/"clones"/key
        if not root.exists():
            root.parent.mkdir(parents=True, exist_ok=True)
            try:
                host(["git", "-c", "core.hooksPath=/dev/null", "-c", "protocol.file.allow=never", "clone", "--depth=1", "--no-recurse-submodules", identity, str(root)], timeout=120)
                if sha:
                    host(["git", "-C", str(root), "fetch", "--depth=1", "origin", sha], timeout=120)
                    host(["git", "-C", str(root), "-c", "core.hooksPath=/dev/null", "checkout", "--detach", "FETCH_HEAD"])
            except Exception:
                shutil.rmtree(root, ignore_errors=True)
                raise
        commit = host(["git", "rev-parse", "HEAD"], cwd=root)
        if sha and sha != commit:
            raise ValueError("Cached checkout does not match pinned SHA")
    files = []
    docs = {}
    total = 0
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part in EXCLUDED for part in relative.parts) or path.is_symlink() or not path.is_file():
            continue
        total += path.stat().st_size
        if total > 150_000_000:
            raise ValueError("Repository snapshot exceeds 150 MB limit")
        files.append(str(relative))
        if path.name in MANIFESTS or path.name.lower().startswith("readme"):
            if len(docs) < 20:
                docs[str(relative)] = scrub(path.read_text(errors="replace")[:10000])
    # Bound model input. Manifests before README, preserving direct source evidence.
    docs = dict(sorted(docs.items(), key=lambda x: (Path(x[0]).name not in MANIFESTS, len(x[0]))))
    context = {"source": identity, "sha": commit, "name": root.name if local.is_dir() else identity.split("/")[-1],
               "files": files[:500], "documents": docs, "entry_points": [f for f in files if f.endswith(("__main__.py", "cli.py", "app.py", "main.py", ".ipynb"))][:25]}
    return root, context

def snapshot(root: Path, destination: Path) -> None:
    """No symlinks, special files, .env, or git config/credentials enter the mount."""
    destination.mkdir(parents=True, exist_ok=True)
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if any(x in EXCLUDED or x.startswith(".env") or x in {".aws", ".ssh", ".npmrc", ".pypirc"} for x in rel.parts):
            continue
        if path.is_symlink() or not path.is_file():
            continue
        dest = destination/rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
        dest.chmod(0o644)
