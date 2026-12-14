"""Frozen evaluation must bind the actual external tokenizer template bytes."""

import hashlib
import json
import os
from types import SimpleNamespace

import pytest

from repo2demo import evaluate


def test_template_only_change_rejects_resume_without_rehashing_model_weights(
    monkeypatch, tmp_path
):
    root, model = tmp_path / "project", tmp_path / "model"
    (root / "eval").mkdir(parents=True)
    model.mkdir()
    for filename, split, name in [
        ("product-regression.json", "tuning", "fixture/observed"),
        ("product-heldout.json", "held-out", "fixture/untouched"),
    ]:
        (root / "eval" / filename).write_text(
            json.dumps(
                {
                    "repos": [
                        {
                            "name": name,
                            "url": "https://github.com/" + name,
                            "sha": "a" * 40,
                            "split": split,
                        }
                    ]
                }
            )
        )
    (model / "config.json").write_text("{}")
    (model / "vocab.json").write_text('{"sample": 0}')
    (model / "model.safetensors").write_bytes(b"synthetic stat-only weight fixture")
    template = model / "chat_template.jinja"
    template.write_text("old-template")
    template_stat = template.stat()
    llm = SimpleNamespace(model=str(model), backend="local", keep_warm=False)

    def host(args, **kwargs):
        if args[0] == "docker":
            return "sha256:fixture-runtime"
        if args[:2] == ["git", "status"]:
            return ""
        if args[:2] == ["git", "rev-parse"]:
            return "b" * 40
        raise AssertionError(args)

    digest, hashed = evaluate._digest, []

    def metadata_digest(path):
        assert path.suffix != ".safetensors", "Model weights must remain stat-only"
        hashed.append(path.name)
        return digest(path)

    monkeypatch.setattr(evaluate, "host", host)
    monkeypatch.setattr(evaluate, "_digest", metadata_digest)
    frozen = evaluate.ensure_heldout_freeze(root, llm, data_root=tmp_path / "data")
    assert (
        evaluate.ensure_heldout_freeze(root, llm, data_root=tmp_path / "data") == frozen
    )
    template.write_text("new-template")
    os.utime(template, ns=(template_stat.st_atime_ns, template_stat.st_mtime_ns))
    assert template.stat().st_size == template_stat.st_size
    changed = evaluate.evaluation_identity(root, llm)
    with pytest.raises(ValueError, match="changed after its freeze"):
        evaluate.ensure_heldout_freeze(root, llm, data_root=tmp_path / "data")
    before, after = frozen["model"], changed["model"]
    assert before != after and before["weight_files"] == after["weight_files"]
    assert (
        before["metadata_sha256"]["config.json"]
        == after["metadata_sha256"]["config.json"]
    )
    assert (
        before["metadata_sha256"]["chat_template.jinja"]
        != after["metadata_sha256"]["chat_template.jinja"]
    )
    assert (
        after["metadata_sha256"]["vocab.json"]
        == hashlib.sha256(b'{"sample": 0}').hexdigest()
    )
    assert "model.safetensors" not in hashed
