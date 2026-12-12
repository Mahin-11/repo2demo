import subprocess

from repo2demo.security import scan_repository


def test_removed_secret_remains_detectable_in_history(tmp_path):
    def git(*args):
        return subprocess.check_output(
            [
                "git",
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.test",
                *args,
            ],
            cwd=tmp_path,
            text=True,
        )

    git("init", "-q")
    secret = "gh" + "p_" + "Q" * 36
    (tmp_path / "removed.txt").write_text(secret)
    git("add", ".")
    git("commit", "-qm", "fixture")
    (tmp_path / "removed.txt").unlink()
    git("add", "-u")
    git("commit", "-qm", "remove fixture")
    findings = scan_repository(tmp_path)
    assert any(
        x.startswith("history:") and x.endswith(":removed.txt") for x in findings
    )
    assert all(secret not in x for x in findings)
