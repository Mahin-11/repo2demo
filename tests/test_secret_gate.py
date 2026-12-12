from repo2demo.security import publication_matches, scrub


def test_approved_fixture_is_exact_and_path_scoped():
    fixture = "https://" + "u:pass" + "@github.com/a/b"
    assert not publication_matches(fixture, "tests/test_core.py")
    assert publication_matches(fixture, "README.md")
    assert publication_matches(
        fixture.replace("pass", "different"), "tests/test_core.py"
    )
    assert "[REDACTED]" in scrub(fixture)
