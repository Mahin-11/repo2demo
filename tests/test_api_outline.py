"""Draft contracts for bounded, inert source API evidence."""

from repo2demo import api_outline as draft


def test_full_index_keeps_complete_late_method_names_and_never_imports_source(tmp_path):
    package = tmp_path / "api"
    package.mkdir()
    marker = tmp_path / "target-must-not-run"
    names = [f"method_{index:03}" for index in range(80)]
    (package / "__init__.py").write_text(
        "from pathlib import Path\nPath(" + repr(str(marker)) + ").touch()\n"
        "def search(value, *, flag=True):\n    '''First API line.\nIgnored second line.'''\n    pass\n"
        "def _private(): pass\nclass Public:\n    def __init__(self, value: str, *, flag=True): pass\n"
        "    def _hidden(self): pass\n"
        + "".join(f"    def {name}(self): pass\n" for name in names)
    )
    files = [f"docs/page_{index}.py" for index in range(600)] + ["api/__init__.py"]
    outline = draft.api_outline(tmp_path, files)
    method_list = next(line for line in outline.splitlines() if "; methods: " in line)
    assert method_list.split("; methods: ")[1].split(",") == names
    assert "def search(value, *, flag=True)" in outline
    assert "__init__(self, value, *, flag=True)" in outline
    assert "First API line." in outline and "Ignored second line." not in outline
    assert "_private" not in outline and "_hidden" not in outline
    assert len(outline) <= 1800 and not marker.exists()


def test_path_escape_symlink_private_samples_and_oversized_source_are_not_read(
    tmp_path,
):
    outside = tmp_path / "outside.py"
    outside.write_text("def OUTSIDE_MUST_NOT_APPEAR(): pass\n")
    root = tmp_path / "repo"
    root.mkdir()
    for name in ["api", "linked", "huge", "_private", "tests", "docs", "examples"]:
        (root / name).mkdir()
    (root / "api/__init__.py").write_text("def public(): pass\n")
    (root / "linked/__init__.py").symlink_to(outside)
    (root / "huge/__init__.py").write_text("#" * 250_001)
    for name in ["_private", "tests", "docs", "examples"]:
        (root / name / "__init__.py").write_text("def FORBIDDEN(): pass\n")
    files = [
        "api/__init__.py",
        "linked/__init__.py",
        "huge/__init__.py",
        "../outside.py",
        str(outside),
    ]
    files += [
        name + "/__init__.py" for name in ["_private", "tests", "docs", "examples"]
    ]
    outline = draft.api_outline(root, files, entry_points=files)
    assert "def public()" in outline
    assert "OUTSIDE" not in outline and "FORBIDDEN" not in outline


def test_read_count_byte_limits_and_output_redaction_are_hard_bounds(
    monkeypatch, tmp_path
):
    secret = "sk-" + "x" * 24
    files = []
    for name in ["a", "b", "c", "d"]:
        (tmp_path / name).mkdir()
        relative = name + "/__init__.py"
        files.append(relative)
        (tmp_path / relative).write_text(
            f"def public_{name}():\n    '''api_key={secret}'''\n    pass\n"
            + "# filler\n" * 27_000
        )
    reader, reads = draft._read, []

    def bounded_reader(root, name, remaining):
        source = reader(root, name, remaining)
        reads.append((name, remaining, len(source.encode()) if source else 0))
        return source

    monkeypatch.setattr(draft, "_read", bounded_reader)
    outline = draft.api_outline(tmp_path, files, entry_points=files)
    assert len(reads) == 3 and sum(row[2] for row in reads) <= 750_000
    assert all(row[2] <= 250_000 for row in reads)
    assert (
        "public_d" not in outline and secret not in outline and "[REDACTED]" in outline
    )
    assert len(outline) <= 1800


def test_declared_module_and_initializer_reexports_are_only_parsed_as_data(tmp_path):
    (tmp_path / "api").mkdir()
    (tmp_path / "api/__init__.py").write_text("from .core import Public\n")
    (tmp_path / "api/core.py").write_text(
        "class Public:\n    def final_method(self, *, value=1): pass\n"
    )
    (tmp_path / "launch.py").write_text(
        "raise RuntimeError('must never execute')\ndef main(*, value=2): pass\n"
    )
    outline = draft.api_outline(
        tmp_path, ["api/__init__.py", "api/core.py", "launch.py"], ["launch.py"]
    )
    assert "class Public" in outline and "final_method(self, *, value=1)" in outline
    assert "launch.py: def main(*, value=2)" in outline


def test_single_file_library_is_outlined_without_a_launcher(tmp_path):
    (tmp_path / "library.py").write_text(
        "def transform(value, *, mode='small'):\n    return value\n"
    )
    (tmp_path / "setup.py").write_text(
        "raise RuntimeError('build metadata must never execute')\ndef irrelevant(): pass\n"
    )
    outline = draft.api_outline(tmp_path, ["setup.py", "library.py"])
    assert "library.py: def transform(value, *, mode='small')" in outline
    assert "irrelevant" not in outline
