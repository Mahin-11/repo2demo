from pathlib import Path

import pytest

from repo2demo.ingest import find_test_examples


def make_source(root: Path, text: str) -> list[str]:
    package = root / "src/sample"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(
        "raise RuntimeError('Target module must never be imported on host')\n"
    )
    tests = root / "tests"
    tests.mkdir()
    (tests / "test_api.py").write_text(text)
    return ["docs/page-" + str(index) + ".txt" for index in range(600)] + [
        "src/sample/__init__.py",
        "tests/test_api.py",
    ]


def test_api_examples_use_full_source_index_without_running_target_or_tests(tmp_path):
    files = make_source(
        tmp_path,
        """raise RuntimeError('Tests must never execute on host')
from sample import total
DATA = [1, 2]

def test_total():
    assert total(DATA) == 3

def test_needs_fixture(tmp_path):
    assert total([1]) == 1
""",
    )
    result = find_test_examples(tmp_path, files)
    assert list(result) == ["tests/test_api.py"]
    excerpt = result["tests/test_api.py"]
    assert "from sample import total" in excerpt and "DATA = [1, 2]" in excerpt
    assert "def test_total" in excerpt and "total(DATA)" in excerpt
    assert "test_needs_fixture" not in excerpt and "tmp_path" not in excerpt
    assert len(excerpt) <= 1400


@pytest.mark.parametrize(
    "text",
    [
        "from unittest.mock import patch\nfrom sample import total\ndef test_real():\n    assert total([1,2])==3\n",
        "from sample import total\ndef test_only_fixture(tmp_path):\n    assert total([1])==1\n",
        "from sample import __version__\ndef test_version():\n    assert __version__ == '1.0'\n",
        "from unrelated import total\ndef test_other_project():\n    assert total([1,2])==3\n",
    ],
)
def test_api_examples_have_no_mock_fixture_metadata_or_unrelated_fallback(
    tmp_path, text
):
    files = make_source(tmp_path, text)
    assert find_test_examples(tmp_path, files) == {}
