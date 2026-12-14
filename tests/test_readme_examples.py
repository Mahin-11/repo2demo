from repo2demo import plan as readme


def examples(text):
    return readme.readme_evidence(text).split("Repository code examples:\n", 1)[1]


def test_rst_python_directives_keep_order_and_remove_doctest_wants():
    text = """Intro\n\n.. code:: bash\n\n    pip install sample\n\n.. code-block:: python\n   :linenos:\n\n    >>> import sample\n    >>> sample.search('field', {'field': 3})\n    WANT_MARKER_ONE\n\nNext API\n\n.. code:: python\n\n    >>> import sample\n    >>> compiled = sample.compile('field')\n    >>> compiled.search({'field': 4})\n    WANT_MARKER_TWO\n"""
    result = readme.readme_evidence(text)
    code = examples(text)
    assert (
        code.index("import sample")
        < code.index("sample.search")
        < code.index("sample.compile")
    )
    assert code.index("sample.compile") < code.index("compiled.search")
    assert "WANT_MARKER" not in result
    assert ">>>" not in code
    assert "pip install sample" in code
    assert code.index("sample.compile") < code.index("pip install sample")


def test_plain_rst_python_source_preserves_nested_indentation():
    text = "Title\n\n.. code-block:: python\n\n    import sample\n    def run():\n        return sample.transform(3)\n    print(run())\n\nMore prose\n"
    code = examples(text)
    assert (
        "import sample\ndef run():\n    return sample.transform(3)\nprint(run())"
        in code
    )


def test_bare_doctest_includes_source_only_and_never_executes(tmp_path):
    marker = tmp_path / "must-stay-absent"
    text = (
        "Input examples\n\n>>> from pathlib import Path\n>>> Path("
        + repr(str(marker))
        + ").write_text('would execute')\nWANT_OUTPUT_SENTINEL\n\n>>> import sample\n>>> sample.transform(3)\nWANT_SECOND_SENTINEL\n"
    )
    result = readme.readme_evidence(text)
    assert not marker.exists()
    assert "Path(" in result and "sample.transform(3)" in result
    assert "WANT_OUTPUT_SENTINEL" not in result and "WANT_SECOND_SENTINEL" not in result
    assert result.index("from pathlib import Path") < result.index("Path(")


def test_markdown_pycon_drops_expected_output_even_from_the_head():
    text = (
        "```pycon\n>>> import sample\n>>> sample.transform(1)\nWANT_NEVER_COPY\n```\n"
    )
    result = readme.readme_evidence(text)
    assert "import sample\nsample.transform(1)" in result
    assert "WANT_NEVER_COPY" not in result


def test_markdown_behavior_limits_and_python_priority_remain():
    text = "p" * 500 + "\n```bash\necho shell\n```\n```json\n{}\n```\n"
    for number in range(4):
        text += "```python\nimport sample\nsample.case_" + str(number) + "()\n```\n"
    result = readme.readme_evidence(text)
    head, code = result.split("\nRepository code examples:\n", 1)
    assert len(head) == 450
    assert "sample.case_0()" in code and "sample.case_2()" in code
    assert "sample.case_3()" not in code and "echo shell" not in code
    oversized = examples("```python\n" + "x" * 1600 + "\n```")
    assert len(oversized) == 1000


def test_malformed_doctests_fail_closed_without_copying_want():
    text = "```pycon\n  >>> sample.transform(1)\nWANT_BAD_INDENT\n```\n"
    assert "WANT_BAD_INDENT" not in readme.readme_evidence(text)
