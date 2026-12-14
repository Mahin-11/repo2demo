"""Only internal absolute exports and public callable protocol are added."""

import pytest

from repo2demo import api_outline as draft


@pytest.mark.parametrize("layout", ["", "src/"])
def test_same_package_absolute_exports_ignore_external_and_block_symlinks(
    monkeypatch, tmp_path, layout
):
    package = tmp_path / layout / "sample"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(
        "from external.api import External\nfrom json import loads\nfrom sample.link import Linked\nfrom sample.api import Public\n"
    )
    (package / "api.py").write_text(
        "class Public:\n    def operation(self, value): pass\n"
    )
    outside = tmp_path / "outside.py"
    outside.write_text("def ESCAPED_SOURCE(): pass\n")
    (package / "link.py").symlink_to(outside)
    (tmp_path / "external").mkdir()
    (tmp_path / "external/api.py").write_text("def EXTERNAL_SOURCE(): pass\n")
    (tmp_path / "json.py").write_text("def STDLIB_SOURCE(): pass\n")
    files = [
        layout + "sample/" + name for name in ["__init__.py", "link.py", "api.py"]
    ] + ["external/api.py", "json.py"]
    reader, reads = draft._read, []

    def recorded(root, name, remaining):
        reads.append(name)
        return reader(root, name, remaining)

    monkeypatch.setattr(draft, "_read", recorded)
    outline = draft.api_outline(tmp_path, files)
    assert "class Public" in outline and "operation" in outline
    assert reads == [
        layout + "sample/" + name for name in ["__init__.py", "link.py", "api.py"]
    ]
    assert all(
        value not in outline
        for value in ["EXTERNAL_SOURCE", "STDLIB_SOURCE", "ESCAPED_SOURCE"]
    )
    assert len(outline) <= 1800


def test_public_class_call_protocol_keeps_actual_signature_other_private_methods_hidden(
    tmp_path,
):
    package = tmp_path / "sample"
    package.mkdir()
    (package / "__init__.py").write_text(
        "class Public:\n    def __call__(self, value: int, *, scale=2): pass\n    def _private(self): pass\n    def __iter__(self): pass\n    def operation(self): pass\n"
    )
    outline = draft.api_outline(tmp_path, ["sample/__init__.py"])
    assert "; methods: __call__,operation" in outline
    assert "Public.__call__(self, value, *, scale=2)" in outline
    assert "_private" not in outline and "__iter__" not in outline
