import pytest

from repo2demo.commands import python_snippet_command

from repo2demo import repair as api


def context(files):
    return {"name": "sample", "files": files, "entry_points": files}


def test_source_signature_annotations_and_docstring_are_actual_inert_data(tmp_path):
    sentinel = tmp_path / "must-not-exist"
    source = (
        "from pathlib import Path\nfrom sample.mode import Mode\nPath("
        + repr(str(sentinel))
        + ').write_text(\'bad\')\ndef transform(value: str, *, mode: Mode) -> str:\n    """Transform the actual input."""\n    return value\n'
    )
    (tmp_path / "source.py").write_text(source)
    result = api.source_api_reference(
        tmp_path,
        context(["source.py"]),
        "TypeError: transform() got an unexpected keyword argument 'size'",
    )
    assert "source.py:4" in result
    assert "from sample.mode import Mode" in result
    assert "def transform(value: str, *, mode: Mode) -> str:" in result
    assert 3 <= len(result.splitlines()[2:]) <= 6
    assert not sentinel.exists()


def test_missing_argument_error_matches_async_function(tmp_path):
    (tmp_path / "source.py").write_text(
        "async def transform(value, *, mode):\n    return value\n"
    )
    result = api.source_api_reference(
        tmp_path,
        context(["source.py"]),
        "TypeError: transform() missing 1 required keyword-only argument: 'mode'",
    )
    assert "async def transform(value, *, mode):" in result


@pytest.mark.parametrize(
    "error",
    [
        "ValueError: transform() got an unexpected keyword argument 'size'",
        "TypeError: missing a required argument: mode",
        "TypeError: object is not callable",
    ],
)
def test_unrelated_or_unnamed_errors_do_not_scan_source(tmp_path, monkeypatch, error):
    monkeypatch.setattr(
        api,
        "_read",
        lambda *args: pytest.fail("Do not scan without an observed callable TypeError"),
    )
    assert api.source_api_reference(tmp_path, {}, error) == ""


def test_symlink_files_directories_and_outside_paths_are_not_followed(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("def transform(value):\n return value\n")
    (root / "link.py").symlink_to(outside)
    (root / "linked").symlink_to(tmp_path, target_is_directory=True)
    error = "TypeError: transform() got an unexpected keyword argument 'size'"
    assert (
        api.source_api_reference(
            root, context(["../outside.py", "link.py", "linked/outside.py"]), error
        )
        == ""
    )


def test_file_byte_scan_and_output_limits(tmp_path, monkeypatch):
    (tmp_path / "a.py").write_text("def other():\n return None\n")
    (tmp_path / "b.py").write_text("def transform(value, *, mode):\n return value\n")
    error = "TypeError: transform() missing 1 required keyword-only argument: 'mode'"
    monkeypatch.setattr(api, "MAX_FILES", 1)
    assert api.source_api_reference(tmp_path, context(["a.py", "b.py"]), error) == ""
    monkeypatch.setattr(api, "MAX_FILES", 30)
    monkeypatch.setattr(api, "MAX_BYTES", 30)
    assert api.source_api_reference(tmp_path, context(["a.py", "b.py"]), error) == ""
    monkeypatch.setattr(api, "MAX_BYTES", 2_000_000)
    result = api.source_api_reference(tmp_path, context(["b.py"]), error)
    assert len(result) <= 1800


def plan(source=None, command=None, **kwargs):
    return {
        "project_type": "Python library",
        "install": [],
        "demos": [
            {
                "python": source,
                "command": command,
                "expected": "some output",
                "success_contains": ["output"],
            }
        ],
        "story": "intent",
        **kwargs,
    }


def test_repair_identity_ignores_only_inline_python_comments_and_presentation():
    one = plan("import sample\nprint(sample.transform(1)) # first comment")
    two = plan(
        "# new comment\nimport sample\nprint(sample.transform(1))", story="a new story"
    )
    two["demos"][0]["expected"] = "different guess"
    two["demos"][0]["success_contains"] = ["another guess"]
    assert api.execution_plan_identity(one) == api.execution_plan_identity(two)
    canonical = plan(
        command=python_snippet_command(two["demos"][0]["python"], explicit=True)
    )
    assert api.execution_plan_identity(one) == api.execution_plan_identity(canonical)
    changed = plan("import sample\nprint(sample.transform(2))")
    assert api.execution_plan_identity(one) != api.execution_plan_identity(changed)


def test_shell_quoting_and_helper_encoding_comments_remain_semantic():
    assert api.execution_plan_identity(
        plan(command="echo '$X'")
    ) != api.execution_plan_identity(plan(command='echo "$X"'))
    one = plan(
        command="python /output/demo/app.py",
        files={"app.py": "# coding: utf-8\nprint('x')"},
    )
    two = plan(
        command="python /output/demo/app.py",
        files={"app.py": "# coding: latin-1\nprint('x')"},
    )
    assert api.execution_plan_identity(one) != api.execution_plan_identity(two)


def test_canonical_python_argv_and_its_shell_quoting_are_retained():
    command = python_snippet_command("import sys\nprint(sys.argv)", explicit=True)
    assert api.execution_plan_identity(
        plan(command=command + " one")
    ) != api.execution_plan_identity(plan(command=command + " two"))
    assert api.execution_plan_identity(
        plan(command=command + " '$X'")
    ) != api.execution_plan_identity(plan(command=command + ' "$X"'))
