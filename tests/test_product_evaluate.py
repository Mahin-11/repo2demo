import json
from types import SimpleNamespace

import pytest

from repo2demo import evaluate


def repo(name="a/b", split="tuning", char="a"):
    return {
        "name": name,
        "url": "https://github.com/" + name,
        "sha": char * 40,
        "split": split,
    }


@pytest.fixture
def suite(tmp_path):
    root, data = tmp_path / "project", tmp_path / "data"
    (root / "eval").mkdir(parents=True)
    for filename, rows in [
        ("product-regression.json", [repo()]),
        ("product-heldout.json", [repo("c/d", "held-out", "c")]),
    ]:
        (root / "eval" / filename).write_text(json.dumps({"repos": rows}))
    return root, data


def value(item=None, **changes):
    item = item or repo()
    return {
        "protocol": evaluate.PRODUCT_PROTOCOL,
        "source": item["url"],
        "sha": item["sha"],
        "checked_out_sha": item["sha"],
        "video_sha256": "b" * 64,
        "success": True,
        "attempts": 1,
        "duration_seconds": 3.5,
        "failure_category": None,
        "functional_check": {
            "functional": True,
            "evidence_ids": ["L0001"],
            "reason": "actual output",
        },
        "grounding": {"proposed": 3, "supported": 3, "pass_rate": 1},
        **changes,
    }


def save(data, item, result):
    path = data / "product/benchmark" / item["name"].replace("/", "__") / "result.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result))
    return path


def reviewed(result, accepted=True):
    return {
        "protocol": result["protocol"],
        "repo": result["source"],
        "sha": result["sha"],
        "video_sha256": result["video_sha256"],
        "functional_success": accepted,
    }


def test_product_requires_both_pipeline_gate_and_exact_manual_review(suite):
    root, data = suite
    result = value()
    save(data, repo(), result)
    summary = evaluate.report(root, data_root=data, suite="product")["tuning"]
    assert (
        summary["artifact_successes"] == 1
        and summary["successes"] == 0
        and summary["awaiting_review"] == 1
    )
    (root / "eval/product-reviews.json").write_text(json.dumps([reviewed(result)]))
    assert (
        evaluate.report(root, data_root=data, suite="product")["tuning"]["successes"]
        == 1
    )
    save(data, repo(), result | {"functional_check": None})
    summary = evaluate.report(root, data_root=data, suite="product")["tuning"]
    assert summary["successes"] == 0 and summary["failures"] == {
        "pipeline functional check missing": 1
    }


def test_product_ignores_other_protocol_and_legacy_data_paths(suite):
    root, data = suite
    save(data, repo(), value(protocol="observed-execution-v1"))
    legacy = data / "benchmark/a__b/result.json"
    legacy.parent.mkdir(parents=True)
    legacy.write_text(json.dumps(value()))
    summary = evaluate.report(root, data_root=data, suite="product")
    assert summary["tuning"]["completed"] == 0
    assert (
        len(
            json.loads((root / "eval/product-results.json").read_text())[
                "excluded_records"
            ]
        )
        == 1
    )


def test_failed_clone_counts_without_claiming_a_checked_out_sha(suite):
    root, data = suite
    save(
        data,
        repo(),
        value(
            success=False,
            sha=None,
            checked_out_sha=None,
            attempts=0,
            failure_category="timeout",
            functional_check=None,
        ),
    )
    summary = evaluate.report(root, data_root=data, suite="product")["tuning"]
    assert (
        summary["completed"] == 1
        and summary["successes"] == 0
        and summary["failures"] == {"timeout": 1}
    )
    result = json.loads((root / "eval/product-results.json").read_text())["records"][0]
    assert result["sha"] == "a" * 40 and result["checked_out_sha"] is None


def test_mismatched_source_identity_is_never_counted(suite):
    root, data = suite
    save(data, repo(), value(sha="f" * 40))
    with pytest.raises(ValueError, match="SHA mismatch"):
        evaluate.report(root, data_root=data, suite="product")


def test_baseline_reporting_is_read_only_and_keeps_product_report(suite):
    root, data = suite
    baseline = root / "eval/baseline-v0.1/results.json"
    baseline.parent.mkdir()
    historical = {
        "summary": {"held-out": {"successes": 1, "completed": 5, "success_rate": 0.2}}
    }
    baseline.write_text(json.dumps(historical))
    (root / "EVAL.md").write_text("current product report")
    assert (
        evaluate.report(root, data_root=data, suite="baseline") == historical["summary"]
    )
    assert (root / "EVAL.md").read_text() == "current product report"
    assert json.loads(baseline.read_text()) == historical


def identity():
    return {
        "code": {"sha256": "a" * 64},
        "model": {"path": "model", "revision": "pinned"},
        "runtime": {"images": {"cli": "sha256:one"}},
        "manifests": {"selected": "sha256:selected"},
    }


def test_fresh_freeze_requires_clean_tree_and_refuses_retuning(suite, monkeypatch):
    root, data = suite
    monkeypatch.setattr(evaluate, "evaluation_identity", lambda *args: identity())
    monkeypatch.setattr(
        evaluate,
        "host",
        lambda args, **kwargs: " M src/example.py" if args[1] == "status" else "f" * 40,
    )
    with pytest.raises(ValueError, match="Commit all changes"):
        evaluate.ensure_heldout_freeze(root, SimpleNamespace(), data_root=data)
    assert not (root / "eval/product-heldout-freeze.json").exists()
    monkeypatch.setattr(
        evaluate, "host", lambda args, **kwargs: "" if args[1] == "status" else "f" * 40
    )
    freeze = evaluate.ensure_heldout_freeze(root, SimpleNamespace(), data_root=data)
    assert (
        freeze["commit"] == "f" * 40 and freeze["protocol"] == evaluate.PRODUCT_PROTOCOL
    )
    monkeypatch.setattr(
        evaluate,
        "evaluation_identity",
        lambda *args: identity() | {"code": {"sha256": "b" * 64}},
    )
    with pytest.raises(ValueError, match="changed after its freeze"):
        evaluate.ensure_heldout_freeze(root, SimpleNamespace(), data_root=data)


def test_cannot_retroactively_freeze_already_executed_fresh_cases(suite, monkeypatch):
    root, data = suite
    item = repo("c/d", "held-out", "c")
    save(data, item, value(item))
    monkeypatch.setattr(
        evaluate,
        "evaluation_identity",
        lambda *args: pytest.fail("Do not freeze after source execution"),
    )
    with pytest.raises(ValueError, match="cannot be created retroactively"):
        evaluate.ensure_heldout_freeze(root, SimpleNamespace(), data_root=data)
    summary = evaluate.report(root, data_root=data, suite="product")
    assert summary["held-out"]["completed"] == 0


def test_cli_refuses_baseline_execution_and_fresh_force_before_any_source_access(
    monkeypatch,
):
    monkeypatch.setattr(
        evaluate, "run", lambda *args, **kwargs: pytest.fail("No source may execute")
    )
    for args in [["--suite", "baseline"], ["--split", "held-out", "--force"]]:
        with pytest.raises(SystemExit) as exc:
            evaluate.main(args)
        assert exc.value.code == 2


def test_cli_retains_existing_failures_without_rerun(suite, monkeypatch, capsys):
    root, data = suite
    save(
        data,
        repo(),
        value(success=False, failure_category="install error", functional_check=None),
    )
    monkeypatch.setattr(evaluate, "ROOT", root)
    monkeypatch.setattr(evaluate, "DATA", data)
    # Default Python parameters were bound at definition time; main's calls use
    # this wrapper to pass the test root exactly as production module ROOT does.
    report = evaluate.report
    monkeypatch.setattr(
        evaluate, "report", lambda **kwargs: report(root, data_root=data, **kwargs)
    )
    loader = evaluate.load_product_repos
    monkeypatch.setattr(
        evaluate,
        "load_product_repos",
        lambda selected_root=None: loader(
            root if selected_root is None else selected_root
        ),
    )
    monkeypatch.setattr(evaluate, "check_disk", lambda: None)
    releases = []
    monkeypatch.setattr(
        evaluate,
        "LLM",
        lambda: SimpleNamespace(release=lambda **kwargs: releases.append(True)),
    )
    monkeypatch.setattr(
        evaluate, "run", lambda *args, **kwargs: pytest.fail("Retain the failed result")
    )
    evaluate.main(["--repo", "a/b"])
    assert "SKIP retained outcome" in capsys.readouterr().out
    assert releases == [True]


def test_existing_helper_contract_and_custom_root_compatibility(tmp_path, monkeypatch):
    root, data = tmp_path / "fixture", tmp_path / "data"
    (root / "eval").mkdir(parents=True)
    (root / "eval/repos.yaml").write_text(json.dumps({"repos": [repo()]}))
    target = data / "benchmark/a__b/result.json"
    target.parent.mkdir(parents=True)
    result = value()
    target.write_text(json.dumps(result))
    monkeypatch.setattr(evaluate, "DATA", data)
    assert evaluate.report(root)["tuning"]["awaiting_review"] == 1
    (root / "eval/video-reviews.json").write_text(json.dumps([reviewed(result)]))
    assert evaluate.report(root)["tuning"]["successes"] == 1
    assert (
        evaluate.functional_verdict(
            result | {"protocol": "legacy"}, [reviewed(result)]
        )["success"]
        is False
    )
