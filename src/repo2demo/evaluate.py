"""Versioned product evaluation with immutable fresh-test provenance."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import re
from collections import Counter
from pathlib import Path

import yaml

from .execute import BROWSER_IMAGE, IMAGE
from .ingest import github_url
from .llm import LLM
from .pipeline import PROTOCOL, run
from .security import DATA, check_disk, dump, host

ROOT = Path(__file__).resolve().parents[2]
PRODUCT_PROTOCOL = "functional-execution-v2"
BASELINE_PROTOCOL = "observed-execution-v1"
MANIFESTS = {"tuning": "product-regression.json", "held-out": "product-heldout.json"}
LABELS = {"tuning": "Regression (previously observed)", "held-out": "Fresh held-out"}


def functional_verdict(
    value: dict, reviews: list[dict], *, protocol: str = PROTOCOL
) -> dict:
    """Keep the public hash-bound manual-review helper compatible with v0.1."""
    artifact = bool(value.get("success")) and value.get("protocol") == protocol
    identity = bool(
        re.fullmatch(r"[a-f0-9]{64}", str(value.get("video_sha256", "")))
        and re.fullmatch(r"[a-f0-9]{40}", str(value.get("sha", "")))
    )
    review = (
        next(
            (
                row
                for row in reviews
                if row.get("protocol") == protocol
                and row.get("repo") == value.get("source")
                and row.get("sha") == value.get("sha")
                and row.get("video_sha256") == value.get("video_sha256")
                and type(row.get("functional_success")) is bool
            ),
            None,
        )
        if artifact and identity
        else None
    )
    accepted = artifact and review is not None and review["functional_success"]
    category = (
        value.get("failure_category")
        if not artifact
        else None
        if accepted
        else "awaiting functional review"
        if review is None
        else "functional review rejected"
    )
    return value | {
        "artifact_success": artifact,
        "success": bool(accepted),
        "failure_category": category,
        "functional_review": review,
    }


def product_verdict(value: dict, reviews: list[dict]) -> dict:
    """Require the in-pipeline functional gate as well as the manual frame review."""
    judged = functional_verdict(value, reviews, protocol=PRODUCT_PROTOCOL)
    gate = value.get("functional_check")
    passed = isinstance(gate, dict) and gate.get("functional") is True
    judged["pipeline_functional_success"] = passed
    judged["manual_review_pending"] = (
        judged["artifact_success"] and judged["functional_review"] is None
    )
    if judged["artifact_success"] and not passed:
        judged.update(
            success=False,
            failure_category="pipeline functional check missing"
            if gate is None
            else "pipeline functional check rejected",
        )
    return judged


def load_product_repos(root: Path = ROOT) -> list[dict]:
    selected = []
    seen = set()
    for split, name in MANIFESTS.items():
        path = root / "eval" / name
        if not path.is_file():
            raise ValueError("Product manifest is missing: " + str(path))
        value = json.loads(path.read_text())
        if not isinstance(value.get("repos"), list):
            raise ValueError("Product manifest needs a repos list: " + name)
        for repo in value["repos"]:
            name = repo.get("name", "")
            if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", name) or any(
                x in {".", ".."} for x in name.split("/")
            ):
                raise ValueError("Invalid repository name in product manifest")
            url = github_url(repo.get("url", ""))
            if url != "https://github.com/" + name or not re.fullmatch(
                r"[a-f0-9]{40}", str(repo.get("sha", ""))
            ):
                raise ValueError(
                    "Product manifest requires an exact URL and full commit SHA: "
                    + name
                )
            if name.casefold() in seen:
                raise ValueError("Repository appears in both product cohorts: " + name)
            if repo.get("split") != split:
                raise ValueError("Repository has the wrong product split: " + name)
            seen.add(name.casefold())
            selected.append(
                repo
                | {
                    "split": split,
                    "cohort": "regression" if split == "tuning" else "fresh-held-out",
                }
            )
    return selected


def _checked_result(repo: dict, value: dict) -> dict:
    if value.get("source") != repo["url"]:
        raise ValueError("Source URL mismatch for " + repo["name"])
    if value.get("sha") != repo["sha"]:
        if (
            value.get("sha") is None
            and not value.get("success")
            and value.get("attempts") == 0
            and value.get("checked_out_sha") is None
        ):
            value = value | {"sha": repo["sha"], "checked_out_sha": None}
        else:
            raise ValueError("SHA mismatch for " + repo["name"])
    if value.get("success") and not re.fullmatch(
        r"[a-f0-9]{64}", str(value.get("video_sha256", ""))
    ):
        raise ValueError(
            "Successful result is missing its MP4 identity: " + repo["name"]
        )
    return value


def _summary(repos: list[dict], records: list[dict]) -> dict:
    result = {}
    for split in MANIFESTS:
        chosen = [x for x in repos if x["split"] == split]
        rows = [x for x in records if x["split"] == split]
        artifacts = sum(x["artifact_success"] for x in rows)
        pending = sum(
            x.get(
                "manual_review_pending",
                x.get("failure_category") == "awaiting functional review",
            )
            for x in rows
        )
        successes = sum(x["success"] for x in rows)
        proposed = sum((x.get("grounding") or {}).get("proposed", 0) for x in rows)
        supported = sum((x.get("grounding") or {}).get("supported", 0) for x in rows)
        result[split] = {
            "label": LABELS[split],
            "selected": len(chosen),
            "completed": len(rows),
            "artifact_successes": artifacts,
            "awaiting_review": pending,
            "successes": successes,
            "success_rate": successes / len(rows) if rows else None,
            "final": bool(chosen) and len(rows) == len(chosen) and pending == 0,
            "failures": dict(
                Counter(
                    x.get("failure_category") or "unspecified failure"
                    for x in rows
                    if not x["success"]
                )
            ),
            "caption_grounding": {
                "proposed": proposed,
                "supported": supported,
                "pass_rate": supported / proposed if proposed else None,
            },
            "pipeline_functional_successes": sum(
                x.get("pipeline_functional_success", False) for x in rows
            ),
        }
    return result


def _rate(value) -> str:
    return f"{value:.1%}" if isinstance(value, (int, float)) else "not measured"


def _render(
    summary: dict, records: list[dict], ignored: list[dict], *, product: bool
) -> str:
    lines = [
        "# Evaluation",
        "",
        "Generated from retained result files by `repo2demo-eval --suite product --report-only`. Missing runs are not successes. Rates remain provisional until every selected case completes and every produced video receives a manual frame-review verdict.",
        "",
        "## Current product cohort",
        "",
        "Regression rows retain the latest reviewed outcomes across recorded tuning revisions; they are not a frozen single-revision estimate. The original twenty observed repositories are regression inputs. The five fresh held-out repositories were selected separately before this round of tuning; the original held-out cases are no longer fresh tests. Product results require the functional-execution-v2 protocol, a passing in-pipeline functionality check, and a separate manual frame review bound to the source URL, full SHA and MP4 hash. Reviews are by the agent unless explicitly attributed otherwise; they are not independent human annotations.",
        "",
        "| Cohort | Completed / selected | Videos produced | Reviewed successes | Rate (completed) | Awaiting review | Final |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for split, value in summary.items():
        lines.append(
            f"| {value['label']} | {value['completed']} / {value['selected']} | {value['artifact_successes']} | {value['successes']} | {_rate(value['success_rate'])} | {value['awaiting_review']} | {value['final']} |"
        )
    lines += ["", "### Failure breakdown", "", "| Cohort | Failures |", "|---|---|"]
    for value in summary.values():
        display = "; ".join(
            f"{name}: {count}" for name, count in value["failures"].items()
        ) or ("none observed" if value["completed"] else "not measured")
        lines.append(f"| {value['label']} | {display} |")
    lines += [
        "",
        "### Per-repository outcomes",
        "",
        "| Repository | Cohort | Video | Pipeline functional gate | Reviewed success | Attempts | Seconds | Failure | Caption pass rate |",
        "|---|---|---|---|---|---:|---:|---|---:|",
    ]
    for value in records:
        gate = value.get("functional_check") or {}
        gate_text = (
            "pass"
            if gate.get("functional") is True
            else "rejected"
            if gate.get("functional") is False
            else "not reached / missing"
        )
        lines.append(
            f"| {value['repo']} | {LABELS[value['split']]} | {value['artifact_success']} | {gate_text} | {value['success']} | {value.get('attempts', 0)} | {value.get('duration_seconds', 0):.1f} | {value.get('failure_category') or '—'} | {_rate((value.get('grounding') or {}).get('pass_rate'))} |"
        )
    lines += [
        "",
        "## Protocol and provenance",
        "",
        "Execution installs the pinned source in a bounded non-root container. In-run deterministic functionality checks reject obvious import-only, literal-status, object-repr and help/version demonstrations; a separate evidence-citing skeptic checks actual code, commands and output before composition. Captions receive their own exact-quote checks and separate verifier. These gates are safeguards, not proof that an entire project works. A successful snippet demonstrates only its recorded behavior.",
        "",
        "- Selection: [regression manifest](eval/product-regression.json) and [fresh held-out manifest](eval/product-heldout.json).",
        "- Fresh test freeze: [code, model and runtime identity](eval/product-heldout-freeze.json), created before the first fresh source execution.",
        "- Manual review records: [product-reviews.json](eval/product-reviews.json). Unreviewed or rejected videos never add successes.",
        "- Full current records: [product-results.json](eval/product-results.json). Commands, attempts, functionality checks, caption decisions and retained evidence paths remain inspectable.",
        "",
        "Model output predictions are advisory and mismatches remain labeled. Failed clones count as completed failures with checked_out_sha=null; a requested SHA is not misrepresented as a completed checkout. Browser captures are sampled and media is hidden for redaction safety. Hardware, dependency availability, offline execution and the local model affect outcomes. The fresh test sample is small and does not establish universal reliability.",
        "",
        "## Historical baseline",
        "",
        "The original v0.1 evaluation is preserved unchanged under [eval/baseline-v0.1](eval/baseline-v0.1/EVAL.md). Its held-out result was 1/5 (20%). Those cases are now observed regressions and are never presented as fresh held-out evidence for the new code. Run `repo2demo-eval --suite baseline --report-only` to inspect the preserved summary; historical tests cannot be executed through that suite.",
    ]
    if ignored:
        lines += [
            "",
            "## Excluded records",
            "",
            "Records with an incompatible protocol or missing fresh-test provenance are excluded rather than reused:",
            "",
        ]
        lines += ["- `" + x["path"] + "` (" + str(x["protocol"]) + ")" for x in ignored]
    if not product:
        lines.insert(
            2,
            "Compatibility report for a caller-provided legacy fixture; the product CLI does not use this path.",
        )
    return "\n".join(lines) + "\n"


def _fixture_report(root: Path, data: Path) -> dict:
    """Retain the custom-root Python report API used by older helper clients/tests."""
    repos = yaml.safe_load((root / "eval/repos.yaml").read_text())["repos"]
    reviews = (
        json.loads((root / "eval/video-reviews.json").read_text())
        if (root / "eval/video-reviews.json").exists()
        else []
    )
    records = []
    for repo in repos:
        path = data / "benchmark" / repo["name"].replace("/", "__") / "result.json"
        if path.is_file():
            value = json.loads(path.read_text())
            if value.get("protocol") == PROTOCOL:
                records.append(
                    {
                        "repo": repo["name"],
                        "split": repo["split"],
                        **functional_verdict(_checked_result(repo, value), reviews),
                    }
                )
    summary = _summary(repos, records)
    (root / "EVAL.md").write_text(_render(summary, records, [], product=False))
    dump(root / "eval/results.json", {"summary": summary, "records": records})
    return summary


def report(
    root: Path = ROOT, *, data_root: Path | None = None, suite: str | None = None
) -> dict:
    """Regenerate product reports; preserved baseline reporting never rewrites them."""
    root = Path(root)
    data = Path(data_root) if data_root is not None else DATA
    if suite == "baseline":
        path = root / "eval/baseline-v0.1/results.json"
        if not path.is_file():
            raise ValueError("Preserved baseline results are unavailable: " + str(path))
        return json.loads(path.read_text())["summary"]
    # Compatibility is restricted to explicit custom roots. The CLI always passes
    # suite='product', so missing product manifests can never silently fall back.
    if (
        suite is None
        and root != ROOT
        and not (root / "eval/product-regression.json").exists()
        and (root / "eval/repos.yaml").exists()
    ):
        return _fixture_report(root, data)
    if suite not in {None, "product"}:
        raise ValueError("Unknown evaluation suite")
    repos = load_product_repos(root)
    review_path = root / "eval/product-reviews.json"
    reviews = json.loads(review_path.read_text()) if review_path.exists() else []
    records, ignored = [], []
    freeze_path = root / "eval/product-heldout-freeze.json"
    freeze = json.loads(freeze_path.read_text()) if freeze_path.exists() else None
    for repo in repos:
        path = (
            data / "product/benchmark" / repo["name"].replace("/", "__") / "result.json"
        )
        if not path.is_file():
            continue
        value = json.loads(path.read_text())
        if value.get("protocol") != PRODUCT_PROTOCOL:
            ignored.append({"path": str(path), "protocol": value.get("protocol")})
            continue
        if repo["split"] == "held-out" and (
            not isinstance(freeze, dict) or freeze.get("protocol") != PRODUCT_PROTOCOL
        ):
            ignored.append(
                {
                    "path": str(path),
                    "protocol": value.get("protocol"),
                    "reason": "Fresh result lacks a pre-test freeze marker; it cannot count as held-out evidence.",
                }
            )
            continue
        value = _checked_result(repo, value)
        records.append(
            {
                "repo": repo["name"],
                "split": repo["split"],
                "cohort": repo["cohort"],
                **product_verdict(value, reviews),
            }
        )
    summary = _summary(repos, records)
    (root / "EVAL.md").write_text(_render(summary, records, ignored, product=True))
    freeze_path = root / "eval/product-heldout-freeze.json"
    dump(
        root / "eval/product-results.json",
        {
            "suite": "product",
            "protocol": PRODUCT_PROTOCOL,
            "summary": summary,
            "records": records,
            "excluded_records": ignored,
            "heldout_freeze": json.loads(freeze_path.read_text())
            if freeze_path.exists()
            else None,
        },
    )
    return summary


def _digest(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def evaluation_identity(root: Path, llm: LLM) -> dict:
    """Hash engine/prompts/resources and record the actual local runtime identity."""
    package = root / "src/repo2demo"
    files = [
        path
        for path in package.rglob("*")
        if path.is_file()
        and not path.is_symlink()
        and (
            path.suffix in {".py", ".txt", ".Dockerfile"}
            or path.name.endswith(".Dockerfile")
        )
    ]
    files += [
        path
        for path in [
            root / "pyproject.toml",
            root / "env/runtime-constraints.txt",
            root / "env/macos-runtime.lock",
        ]
        if path.is_file()
    ]
    identities = {str(path.relative_to(root)): _digest(path) for path in sorted(files)}
    model = Path(llm.model).expanduser()
    provenance = model / "repo2demo-provenance.json"
    model_files = {
        name: _digest(model / name)
        for name in [
            "config.json",
            "tokenizer.json",
            "tokenizer_config.json",
            "model.safetensors.index.json",
            "repo2demo-provenance.json",
        ]
        if (model / name).is_file()
    }
    packages = {}
    for name in [
        "pydantic",
        "PyYAML",
        "Pillow",
        "imageio-ffmpeg",
        "pyte",
        "mlx",
        "mlx-lm",
        "outlines",
        "transformers",
    ]:
        try:
            packages[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            packages[name] = None
    return {
        "code": {
            "sha256": hashlib.sha256(
                json.dumps(identities, sort_keys=True).encode()
            ).hexdigest(),
            "files": identities,
        },
        "model": {
            "backend": llm.backend,
            "path": str(model),
            "provenance": json.loads(provenance.read_text())
            if provenance.is_file()
            else None,
            "metadata_sha256": model_files,
            "weight_files": [
                {
                    "name": path.name,
                    "bytes": path.stat().st_size,
                    "mtime_ns": path.stat().st_mtime_ns,
                }
                for path in sorted(model.glob("*.safetensors"))
                if path.is_file()
            ],
        },
        "runtime": {
            "python": platform.python_version(),
            "host": platform.platform(),
            "packages": packages,
            "images": {
                image: host(
                    ["docker", "image", "inspect", image, "--format", "{{.Id}}"],
                    timeout=15,
                )
                for image in [IMAGE, BROWSER_IMAGE]
            },
            "disk_guard": "data"
            if os.environ.get("REPO2DEMO_DISK_GUARD") == "data"
            else "host",
            "keep_model_warm": llm.keep_warm,
        },
        "manifests": {
            name: _digest(root / "eval" / name) for name in MANIFESTS.values()
        },
    }


def ensure_heldout_freeze(
    root: Path, llm: LLM, *, data_root: Path | None = None
) -> dict:
    """Freeze before the first fresh source execution; later resumes cannot retune."""
    path = root / "eval/product-heldout-freeze.json"
    data = Path(data_root) if data_root is not None else DATA
    if not path.is_file():
        held = [row for row in load_product_repos(root) if row["split"] == "held-out"]
        if any(
            (
                data
                / "product/benchmark"
                / row["name"].replace("/", "__")
                / "result.json"
            ).exists()
            for row in held
        ):
            raise ValueError(
                "Fresh results already exist without a pre-test freeze. Preserve them and select a new untouched cohort; a freeze cannot be created retroactively."
            )
    identity = evaluation_identity(root, llm)
    if path.is_file():
        existing = json.loads(path.read_text())
        if existing.get("protocol") != PRODUCT_PROTOCOL or any(
            existing.get(name) != value for name, value in identity.items()
        ):
            raise ValueError(
                "Fresh held-out implementation/model/runtime/selection changed after its freeze. Preserve these results and choose a new untouched test cohort for another iteration."
            )
        return existing
    status = host(["git", "status", "--porcelain"], cwd=root)
    if status:
        raise ValueError(
            "Commit all changes before the first fresh held-out evaluation"
        )
    freeze = {
        "commit": host(["git", "rev-parse", "HEAD"], cwd=root),
        "status": "",
        "protocol": PRODUCT_PROTOCOL,
        **identity,
        "policy": "No implementation, prompt, model, runtime or selected-case changes after this freeze. Existing outcomes are never force-overwritten.",
    }
    dump(path, freeze)
    return freeze


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Reproduce the product regression/fresh-test evaluation without reusing historical results."
    )
    parser.add_argument("--suite", choices=["product", "baseline"], default="product")
    parser.add_argument("--split", choices=["tuning", "held-out"], default="tuning")
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--limit", type=int)
    parser.add_argument(
        "--repo",
        help="Run one selected owner/repository (the report still includes the complete cohort)",
    )
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    if args.suite == "baseline":
        if not args.report_only:
            parser.error(
                "The preserved baseline is read-only. Use --suite baseline --report-only."
            )
        print(json.dumps(report(suite="baseline"), indent=2))
        return
    if args.report_only:
        print(json.dumps(report(suite="product"), indent=2))
        return
    if PROTOCOL != PRODUCT_PROTOCOL:
        parser.error(
            "The pipeline protocol does not match this product evaluation suite"
        )
    if args.split == "held-out" and args.force:
        parser.error("Fresh held-out outcomes cannot be force-overwritten")
    check_disk()
    repos = load_product_repos()
    selected = [row for row in repos if row["split"] == args.split]
    if args.repo:
        selected = [
            row for row in selected if row["name"].casefold() == args.repo.casefold()
        ]
        if not selected:
            parser.error(
                "--repo must name a repository selected in the requested split"
            )
    if args.limit:
        selected = selected[: args.limit]
    llm = LLM()
    try:
        if args.split == "held-out":
            ensure_heldout_freeze(ROOT, llm)
        for repo in selected:
            check_disk()
            out = DATA / "product/benchmark" / repo["name"].replace("/", "__")
            result_path = out / "result.json"
            if result_path.is_file():
                value = json.loads(result_path.read_text())
                if value.get("protocol") != PRODUCT_PROTOCOL:
                    if args.split == "held-out" or not args.force:
                        raise ValueError(
                            "Existing result has a different protocol; it was not reused or overwritten: "
                            + str(result_path)
                        )
                else:
                    _checked_result(repo, value)
                    if not args.force:
                        print("SKIP retained outcome " + repo["name"], flush=True)
                        continue
            print("BENCHMARK " + LABELS[args.split] + " " + repo["name"], flush=True)
            run(repo["url"], out, sha=repo["sha"], force=args.force, llm=llm)
            report(suite="product")
    finally:
        llm.release(force=True)
    print(json.dumps(report(suite="product"), indent=2))


if __name__ == "__main__":
    main()
