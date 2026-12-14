"""Clone data, inspect text; never execute repository programs on the host."""

from __future__ import annotations

import ast
import hashlib
import json
import math
import os
import re
import shutil
import stat
import sys
import tarfile
import tempfile
import time
import tomllib
import uuid
from pathlib import Path
from urllib.parse import urlparse

from .api_outline import api_outline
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
    context["api_outline"] = api_outline(root, files, context["entry_points"])
    context["entry_code"] = (
        {
            name: scrub((root / name).read_text(errors="replace")[:2200])
            for name in [
                name for name in context["entry_points"] if name.endswith(".py")
            ][:2]
        }
        if not context["api_outline"]
        else {}
    )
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
    context["test_examples"] = find_test_examples(root, files)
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


def find_test_examples(root: Path, files: list[str]) -> dict[str, str]:
    """Read bounded, mock-free API usage evidence; never import or run tests."""
    samples = {"tests", "test", "docs", "examples", "example", "demo", "demos"}
    modules = set()
    for name in files:
        parts = Path(name).parts
        if len(parts) == 3 and parts[0] == "src" and parts[-1] == "__init__.py":
            modules.add(parts[1])
        elif len(parts) == 2 and parts[-1] == "__init__.py" and parts[0] not in samples:
            modules.add(parts[0])
        elif (
            len(parts) == 1
            and name.endswith(".py")
            and not name.startswith(("test_", "."))
            and Path(name).stem
            not in {"setup", "conftest", "main", "app", "cli", "manage"}
        ):
            modules.add(Path(name).stem)
    if not modules:
        return {}

    def imported(node):
        if isinstance(node, ast.Import):
            return {alias.asname or alias.name.split(".")[0] for alias in node.names}
        if isinstance(node, ast.ImportFrom):
            return {
                alias.asname or alias.name for alias in node.names if alias.name != "*"
            }
        return set()

    def project_import(node):
        if isinstance(node, ast.Import):
            return {
                alias.asname or alias.name.split(".")[0]
                for alias in node.names
                if alias.name.split(".")[0] in modules
            }
        if (
            isinstance(node, ast.ImportFrom)
            and node.level == 0
            and (node.module or "").split(".")[0] in modules
        ):
            return imported(node)
        return set()

    def call_root(node):
        while isinstance(node, ast.Attribute):
            node = node.value
        return node.id if isinstance(node, ast.Name) else None

    def literal(node, names):
        if isinstance(node, ast.Constant):
            return True
        if isinstance(node, ast.Name):
            return node.id in names
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return all(literal(value, names) for value in node.elts)
        if isinstance(node, ast.Dict):
            return all(
                key is not None and literal(key, names) and literal(value, names)
                for key, value in zip(node.keys, node.values)
            )
        return (
            isinstance(node, ast.UnaryOp)
            and isinstance(node.op, (ast.UAdd, ast.USub))
            and literal(node.operand, names)
        )

    selected = []
    for name in files:
        path = root / name
        if path.suffix != ".py" or not path.name.startswith("test_"):
            continue
        try:
            metadata = path.lstat()
            if not stat.S_ISREG(metadata.st_mode) or not 40 <= metadata.st_size <= 4000:
                continue
            source = path.read_text(errors="replace")
            tree = ast.parse(source)
        except (OSError, SyntaxError, ValueError):
            continue
        forbidden = {
            "mock",
            "mocks",
            "mocker",
            "monkeypatch",
            "patch",
            "magicmock",
            "asyncmock",
            "mock_open",
            "create_autospec",
            "fixture",
            "fixtures",
        }
        if any(
            isinstance(node, (ast.Name, ast.arg))
            and (node.id if isinstance(node, ast.Name) else node.arg).lower()
            in forbidden
            or isinstance(node, ast.Attribute)
            and node.attr.lower() in forbidden | {"__version__", "version_info"}
            or isinstance(node, (ast.Import, ast.ImportFrom))
            and any(
                part.lower() in forbidden or part == "pytest_mock"
                for value in (
                    [alias.name for alias in node.names]
                    if isinstance(node, ast.Import)
                    else [node.module or "", *[alias.name for alias in node.names]]
                )
                for part in value.split(".")
            )
            or isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and node.value in {"--help", "--version"}
            for node in ast.walk(tree)
        ):
            continue
        imports = [
            node for node in tree.body if isinstance(node, (ast.Import, ast.ImportFrom))
        ]
        assignments = {}
        constants = set()
        for node in tree.body:
            if isinstance(node, ast.Assign):
                names = {
                    target.id for target in node.targets if isinstance(target, ast.Name)
                }
                for value in names:
                    assignments[value] = node
                if literal(node.value, constants):
                    constants.update(names)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                assignments[node.target.id] = node
                if node.value is not None and literal(node.value, constants):
                    constants.add(node.target.id)
        global_functions = {
            node.name
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        candidates = []
        for function in tree.body:
            if (
                not isinstance(function, ast.FunctionDef)
                or not function.name.startswith("test_")
                or function.args.posonlyargs
                or function.args.args
                or function.args.kwonlyargs
                or function.args.vararg
                or function.args.kwarg
            ):
                continue
            if re.search(r"(?:^|_)(?:version|help|metadata)(?:_|$)", function.name):
                continue
            loads = {
                node.id
                for node in ast.walk(function)
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
            }
            local = {
                node.id
                for node in ast.walk(function)
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
            }
            required = (loads & assignments.keys()) - local
            if required - constants or loads & (global_functions - {function.name}):
                continue
            bindings = (
                set().union(
                    *(
                        project_import(node)
                        for node in [
                            *imports,
                            *[
                                node
                                for node in ast.walk(function)
                                if isinstance(node, (ast.Import, ast.ImportFrom))
                            ],
                        ]
                    )
                )
                - local
            )
            calls = [
                node
                for node in ast.walk(function)
                if isinstance(node, ast.Call) and call_root(node.func) in bindings
            ]
            if not calls:
                continue
            function_constants = set(constants)
            for node in ast.walk(function):
                if isinstance(node, ast.Assign) and literal(
                    node.value, function_constants
                ):
                    function_constants.update(
                        target.id
                        for target in node.targets
                        if isinstance(target, ast.Name)
                    )
            count = sum(
                all(literal(arg, function_constants) for arg in call.args)
                and all(
                    literal(keyword.value, function_constants)
                    for keyword in call.keywords
                )
                for call in calls
            )
            relevant_imports = [node for node in imports if imported(node) & loads]
            global_nodes = sorted(
                {assignments[value] for value in required}, key=lambda node: node.lineno
            )
            nodes = [*relevant_imports, *global_nodes, function]
            excerpt = scrub(
                "\n\n".join(
                    ast.get_source_segment(source, node) or "" for node in nodes
                )
            )
            if len(excerpt) <= 1400:
                candidates.append((-count, len(excerpt), function.lineno, excerpt))
        if candidates:
            choice = min(candidates)
            selected.append((choice[:2], len(Path(name).parts), name, choice[-1]))
    selected.sort(key=lambda value: (value[0], value[1], value[2]))
    return {name: excerpt for _, _, name, excerpt in selected[:2]}


def source_files(root: Path, *, deadline: float | None = None):
    """Use tracked source for git projects; ignore local datasets and run caches."""
    if (root / ".git").exists():
        names = host(
            ["git", "-c", "core.fsmonitor=false", "ls-files", "-z"],
            cwd=root,
            timeout=_snapshot_remaining(deadline, 60) if deadline is not None else 60,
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
        if deadline is not None:
            _snapshot_remaining(deadline)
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


def snapshot(
    root: Path,
    destination: Path,
    *,
    use_container: bool = False,
    deadline: float | None = None,
) -> None:
    """Copy filtered source; optional trusted container extraction avoids slow host metadata."""
    if use_container:
        if deadline is None:
            raise ValueError(
                "Container snapshots require an absolute execution deadline"
            )
        _snapshot_via_container(root, destination, deadline)
        return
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


def _snapshot_remaining(deadline: float, cap: float | None = None) -> float:
    remaining = deadline - time.monotonic()
    if not math.isfinite(remaining) or remaining <= 0:
        raise TimeoutError("hard wall-clock timeout during source snapshot")
    return min(remaining, cap) if cap is not None else remaining


SNAPSHOT_EXTRACTOR = r"""
import json,os,tarfile,sys
from pathlib import Path,PurePosixPath
cfg=json.loads(sys.argv[1]);sandbox=Path(cfg['sandbox']);base=sandbox/'repo'
assert sandbox.is_dir() and not sandbox.is_symlink()
assert base.is_dir() and not base.is_symlink() and not any(base.iterdir())
archive_name=cfg['archive_name']
assert archive_name.startswith('.snapshot-') and '/' not in archive_name and '\\' not in archive_name
forbidden=set(cfg['excluded'])|{'.aws','.ssh','.npmrc','.pypirc','.DS_Store'}
seen=set();total=0
with tarfile.open(sandbox/archive_name,'r:') as archive:
 for member in archive:
  relative=PurePosixPath(member.name);parts=relative.parts
  assert member.isfile() and not relative.is_absolute() and parts and '..' not in parts and member.name==relative.as_posix() and '\\' not in member.name and member.name not in seen
  assert not any(part in forbidden or part.startswith(('._','.env')) for part in parts)
  assert member.size<=5_000_000
  total+=member.size;assert total<=150_000_000;seen.add(member.name)
  parent=base
  for part in parts[:-1]:
   parent=parent/part;assert not parent.is_symlink();parent.mkdir(exist_ok=True)
  descriptor=os.open(parent/parts[-1],os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o644)
  copied=0
  with archive.extractfile(member) as src,os.fdopen(descriptor,'wb') as dst:
   while True:
    block=src.read(1024*1024)
    if not block:break
    dst.write(block);copied+=len(block)
  assert copied==member.size
print(json.dumps({'files':len(seen),'bytes':total}))
"""


def _snapshot_via_container(root: Path, destination: Path, deadline: float) -> None:
    # Local import prevents an ingest/execute import cycle. Only our fixed image
    # and stdlib extractor execute here; repository programs are never invoked.
    from .execute import IMAGE, docker_args, prepare_sandbox_access

    _snapshot_remaining(deadline)
    check_disk()
    folder = destination.parent
    if destination.name != "repo" or folder.is_symlink() or destination.is_symlink():
        raise ValueError("Container snapshots require a fresh sandbox/repo directory")
    destination.mkdir(parents=True, exist_ok=True)
    if any(destination.iterdir()):
        raise ValueError("Container snapshots cannot overwrite an existing repository")
    if any(
        path.name != "repo"
        and not path.name.startswith("._")
        and path.name != ".DS_Store"
        for path in folder.iterdir()
    ):
        raise ValueError(
            "Container snapshot output must be a fresh per-attempt sandbox"
        )
    try:
        image = host(
            ["docker", "image", "inspect", "--format", "{{.Id}}", IMAGE],
            timeout=_snapshot_remaining(deadline, 15),
        )
    except RuntimeError as exc:
        raise RuntimeError(
            "infrastructure: snapshot runtime is missing; run repo2demo setup"
        ) from exc
    descriptor, name = tempfile.mkstemp(prefix=".snapshot-", suffix=".tar", dir=folder)
    archive = Path(name)
    count = total = 0
    try:
        with (
            os.fdopen(descriptor, "wb") as sink,
            tarfile.open(fileobj=sink, mode="w", format=tarfile.PAX_FORMAT) as packed,
        ):
            for path in source_files(root, deadline=deadline):
                rel = path.relative_to(root)
                if any(
                    part in EXCLUDED
                    or part.startswith(".env")
                    or part in {".aws", ".ssh", ".npmrc", ".pypirc"}
                    for part in rel.parts
                ):
                    continue
                handle = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                with os.fdopen(handle, "rb") as stream:
                    metadata = os.fstat(stream.fileno())
                    if (
                        not stat.S_ISREG(metadata.st_mode)
                        or metadata.st_size > 5_000_000
                    ):
                        raise ValueError("Source changed while creating its snapshot")
                    total += metadata.st_size
                    if total > 150_000_000:
                        raise ValueError(
                            "Repository snapshot exceeds 150 MB source limit"
                        )
                    member = tarfile.TarInfo(rel.as_posix())
                    member.size = metadata.st_size
                    member.mode = 0o644
                    member.mtime = 0
                    packed.addfile(member, stream)
                    count += 1
                if count % 64 == 0:
                    check_disk()
        _snapshot_remaining(deadline)
        prepare_sandbox_access(folder)
        container = "repo2demo-snapshot-" + uuid.uuid4().hex[:12]
        args = docker_args(container, folder, False, image=image)
        args.insert(2, "--pull=never")
        payload = json.dumps(
            {
                "sandbox": "/output",
                "archive_name": archive.name,
                "excluded": sorted(EXCLUDED),
            }
        )
        try:
            raw = host(
                args + ["-I", "-c", SNAPSHOT_EXTRACTOR, payload],
                timeout=_snapshot_remaining(deadline),
            )
            extracted = json.loads(raw)
            if extracted != {"files": count, "bytes": total}:
                raise ValueError(
                    "Source archive extraction did not preserve its complete contents"
                )
        finally:
            try:
                host(
                    ["docker", "rm", "-f", container],
                    timeout=min(15, max(1, deadline - time.monotonic())),
                )
            except (RuntimeError, OSError):
                pass
    finally:
        archive.unlink(missing_ok=True)
    if sys.platform == "darwin" and Path("/usr/sbin/dot_clean").exists():
        host(
            ["/usr/sbin/dot_clean", "-m", str(destination)],
            timeout=_snapshot_remaining(deadline, 60),
        )
    for directory, _, names in os.walk(destination, followlinks=False):
        _snapshot_remaining(deadline)
        for name in names:
            if name.startswith("._"):
                (Path(directory) / name).unlink(missing_ok=True)
    check_disk()
