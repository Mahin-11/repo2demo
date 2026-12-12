import hashlib
import json

from repo2demo import pipeline


def test_failed_new_fingerprint_never_revives_old_execution(monkeypatch, tmp_path):
    data = tmp_path / "data"
    out = tmp_path / "out"
    out.mkdir()
    key = hashlib.sha256(str(out.resolve()).encode()).hexdigest()[:16]
    work = data / "runs" / key
    work.mkdir(parents=True)
    (work / "state.json").write_text(json.dumps({"fingerprint": "old"}))
    (work / "execution.json").write_text(json.dumps({"old_evidence": True}))
    (out / "demo.mp4").write_bytes(b"old recording")
    monkeypatch.setattr(pipeline, "DATA", data)
    monkeypatch.setattr(pipeline, "check_disk", lambda: None)
    monkeypatch.setattr(pipeline, "fingerprint", lambda *args: "new")
    monkeypatch.setattr(
        pipeline,
        "ingest",
        lambda *args: (
            tmp_path,
            {
                "sha": "b" * 40,
                "source": "source",
                "name": "repo",
                "entry_points": [],
                "files": [],
                "documents": {},
            },
        ),
    )

    class Backend:
        model = "fixture"
        keep_warm = False
        calls = 0

        def complete(self, *args):
            self.calls += 1
            raise RuntimeError("infrastructure unavailable")

        def release(self, **kwargs):
            pass

    client = Backend()
    for _ in range(2):
        result = pipeline._run("source", out, sha="b" * 40, llm=client)
        assert not result["success"]
        assert not (work / "execution.json").exists()
    assert client.calls == 2
    old = list((data / "history").glob("*/*/execution.json"))
    assert len(old) == 1 and json.loads(old[0].read_text()) == {"old_evidence": True}
    assert not (out / "demo.mp4").exists()


def test_browser_image_change_invalidates_cached_execution(monkeypatch):
    current = {"browser": "old-browser"}

    def image_id(args):
        return current["browser"] if pipeline.BROWSER_IMAGE in args else "cli-image"

    monkeypatch.setattr(pipeline, "host", image_id)
    context = {"source": "source", "source_digest": "contents", "sha": "a" * 40}
    before = pipeline.fingerprint(context)
    current["browser"] = "rebuilt-browser"
    assert pipeline.fingerprint(context) != before
