"""SHA-pinned benchmark runner and reproducible report. Never invent missing runs."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

import yaml

from .llm import LLM
from .pipeline import PROTOCOL, run
from .security import DATA, check_disk, dump, host

ROOT = Path(__file__).resolve().parents[2]


def functional_verdict(value: dict, reviews: list[dict]) -> dict:
    """A generated MP4 is not, by itself, a successful functional demonstration."""
    artifact = bool(value.get("success"))
    identity = bool(
        re.fullmatch(r"[a-f0-9]{64}", str(value.get("video_sha256", "")))
        and re.fullmatch(r"[a-f0-9]{40}", str(value.get("sha", "")))
    )
    review = (
        next(
            (
                row
                for row in reviews
                if row.get("protocol") == PROTOCOL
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
        else (
            None
            if accepted
            else "awaiting functional review"
            if review is None
            else "functional review rejected"
        )
    )
    return value | {
        "artifact_success": artifact,
        "success": bool(accepted),
        "failure_category": category,
        "functional_review": review,
    }


def report(root: Path = ROOT) -> dict:
    manifest = yaml.safe_load((root / "eval/repos.yaml").read_text())
    review_path = root / "eval/video-reviews.json"
    reviews = json.loads(review_path.read_text()) if review_path.exists() else []
    records = []
    for repo in manifest["repos"]:
        path = DATA / "benchmark" / repo["name"].replace("/", "__") / "result.json"
        if path.exists():
            value = json.loads(path.read_text())
            if value.get("protocol") != PROTOCOL:
                continue
            if value.get("sha") != repo["sha"]:
                if (
                    value.get("sha") is None
                    and not value.get("success")
                    and value.get("attempts") == 0
                    and value.get("source") == repo["url"]
                ):
                    value["sha"] = repo["sha"]
                    value["checked_out_sha"] = None
                else:
                    raise ValueError("SHA mismatch for " + repo["name"])
            records.append(
                {
                    "repo": repo["name"],
                    "split": repo["split"],
                    "sha": repo["sha"],
                    **functional_verdict(value, reviews),
                }
            )
    summary = {}
    rows = [
        "# Evaluation",
        "",
        "Generated from result.json files by `repo2demo-eval --report-only`. No missing run counts as a success.",
        "",
        "Artifact generation requires source installation, zero exit status, visible output, verified extractive captions, and a fully decoded MP4. Benchmark success additionally requires an explicit agent frame review confirming actual project functionality, bound to the source SHA and MP4 hash. These judgments are not independent human annotations. Model-predicted literal strings are retained as advisory checks; mismatches are labeled on video. Legacy exploratory runs are excluded by protocol ID.",
        "",
        "| Split | Completed / selected | Videos produced | Reviewed successes | Success rate (completed) | Failures |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for split in ["tuning", "held-out"]:
        selected = [x for x in manifest["repos"] if x["split"] == split]
        group = [x for x in records if x["split"] == split]
        artifacts = sum(x["artifact_success"] for x in group)
        pending = sum(
            x.get("failure_category") == "awaiting functional review" for x in group
        )
        successes = sum(x["success"] for x in group)
        failures = dict(
            Counter(x.get("failure_category") for x in group if not x["success"])
        )
        rate = successes / len(group) if group else None
        summary[split] = {
            "selected": len(selected),
            "completed": len(group),
            "artifact_successes": artifacts,
            "awaiting_review": pending,
            "successes": successes,
            "success_rate": rate,
            "failures": failures,
        }
        display = f"{rate:.1%}" if rate is not None else "not measured"
        rows.append(
            f"| {split} | {len(group)} / {len(selected)} | {artifacts} | {successes} | {display} | {failures or 'none observed'} |"
        )
    rows += [
        "",
        "A rate is final only when completed equals selected and awaiting_review is zero. Held-out prompts/code are frozen before that split. All produced benchmark videos must receive an explicit functional verdict; a rejected diagnostic never adds a success.",
        "",
        "| Repository | Split | Video produced | Reviewed success | Attempts | Seconds | Failure | Caption pass rate |",
        "|---|---|---|---|---:|---:|---|---:|",
    ]
    for x in records:
        g = x.get("grounding") or {}
        rate = g.get("pass_rate")
        display = f"{rate:.1%}" if rate is not None else "n/a"
        rows.append(
            f"| {x['repo']} | {x['split']} | {x['artifact_success']} | {x['success']} | {x['attempts']} | {x['duration_seconds']:.1f} | {x.get('failure_category') or '—'} | {display} |"
        )
    rows += [
        "",
        "## Accuracy review",
        "",
        "See `eval/REVIEWS.md` for sampled-frame judgments by the agent. These are not independent human annotations.",
        "",
        "## Limits",
        "",
        "This small, deliberately mixed benchmark is not representative of all GitHub repositories. Hardware, offline execution, ARM64 package availability, and the local model affect results. Help-only output is rejected. A working library snippet demonstrates that snippet only, not the full product. Browser recordings are sampled at up to 2 fps; external resources and visual media are blocked/redacted for secret safety.",
    ]
    (root / "EVAL.md").write_text("\n".join(rows) + "\n")
    dump(root / "eval/results.json", {"summary": summary, "records": records})
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["tuning", "held-out"], default="tuning")
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if not args.report_only:
        check_disk()
        manifest = yaml.safe_load((ROOT / "eval/repos.yaml").read_text())
        llm = LLM()
        selected = [x for x in manifest["repos"] if x["split"] == args.split]
        if args.limit:
            selected = selected[: args.limit]
        if args.split == "held-out":
            marker = ROOT / "eval/heldout-freeze.json"
            freeze = {
                "commit": host(["git", "rev-parse", "HEAD"], cwd=ROOT),
                "status": host(["git", "status", "--porcelain"], cwd=ROOT),
                "protocol": PROTOCOL,
            }
            if freeze["status"]:
                raise ValueError("Commit all code before held-out evaluation")
            dump(marker, freeze)
        for repo in selected:
            check_disk()
            out = DATA / "benchmark" / repo["name"].replace("/", "__")
            result_path = out / "result.json"
            if (
                result_path.exists()
                and not args.force
                and json.loads(result_path.read_text()).get("protocol") == PROTOCOL
            ):
                print("SKIP existing " + repo["name"], flush=True)
                continue
            print("BENCHMARK " + args.split + " " + repo["name"], flush=True)
            run(repo["url"], out, sha=repo["sha"], force=args.force, llm=llm)
            report()
        llm.release(force=True)
    print(json.dumps(report(), indent=2))


if __name__ == "__main__":
    main()
