"""Portable contracts for the trusted archive extractor; no project code executes."""

import io
import json
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest

from repo2demo.ingest import EXCLUDED, SNAPSHOT_EXTRACTOR, snapshot


def extract(tmp_path: Path, members):
    sandbox = tmp_path / "sandbox"
    repo = sandbox / "repo"
    repo.mkdir(parents=True)
    archive = sandbox / ".snapshot-test.tar"
    with tarfile.open(archive, "w") as packed:
        for member, content in members:
            packed.addfile(member, io.BytesIO(content) if content is not None else None)
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            SNAPSHOT_EXTRACTOR,
            json.dumps(
                {
                    "sandbox": str(sandbox),
                    "archive_name": archive.name,
                    "excluded": sorted(EXCLUDED),
                }
            ),
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )
    return result, repo


def regular(name, content=b"raise RuntimeError('source must never execute')\n"):
    member = tarfile.TarInfo(name)
    member.size = len(content)
    return member, content


def test_snapshot_extractor_preserves_regular_bytes(tmp_path):
    files = [
        regular("src/project/api.py"),
        regular("assets/data.txt", b"payload\x00exact\n"),
    ]
    result, repo = extract(tmp_path, files)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "files": 2,
        "bytes": sum(len(data) for _, data in files),
    }
    for member, data in files:
        assert (repo / member.name).read_bytes() == data
        assert not (repo / member.name).is_symlink()


@pytest.mark.parametrize(
    "name",
    [
        "../escaped.py",
        "/escaped.py",
        "a/../../escaped.py",
        ".env",
        ".env.local",
        ".ssh/key",
        "node_modules/module.py",
        "._metadata",
        "a//file.py",
        "a\\\\file.py",
    ],
)
def test_snapshot_extractor_rejects_unsafe_paths(tmp_path, name):
    result, repo = extract(tmp_path, [regular(name)])
    assert result.returncode != 0
    assert not any(repo.rglob("*"))
    assert not (tmp_path / "escaped.py").exists()


@pytest.mark.parametrize("kind", [tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE])
def test_snapshot_extractor_rejects_links_and_special_files(tmp_path, kind):
    member = tarfile.TarInfo("unsafe")
    member.type = kind
    member.linkname = "../outside"
    result, repo = extract(tmp_path, [(member, None)])
    assert result.returncode != 0
    assert not (repo / "unsafe").exists()


def test_snapshot_extractor_never_overwrites_duplicate(tmp_path):
    result, repo = extract(
        tmp_path, [regular("same", b"first"), regular("same", b"second")]
    )
    assert result.returncode != 0
    assert (repo / "same").read_bytes() == b"first"


@pytest.mark.parametrize("deadline", [None, float("inf"), time.monotonic() - 1])
def test_container_snapshot_requires_live_finite_deadline(tmp_path, deadline):
    with pytest.raises((ValueError, TimeoutError)):
        snapshot(
            tmp_path / "source",
            tmp_path / "sandbox/repo",
            use_container=True,
            deadline=deadline,
        )
    assert not (tmp_path / "sandbox").exists()
