"""SHA-pinned benchmark runner and reproducible report. Never invent missing runs."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

import yaml

from .llm import LLM
from .pipeline import run
from .security import DATA, check_disk, dump, host

ROOT = Path(__file__).resolve().parents[2]


def report(root: Path = ROOT) -> dict:
    manifest = yaml.safe_load((root / "eval/repos.yaml").read_text())
    records = []
    for repo in manifest["repos"]:
        path = DATA / "benchmark" / repo["name"].replace("/", "__") / "result.json"
        if path.exists():
            value = json.loads(path.read_text())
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
                    **value,
                }
            )
    summary = {}
    rows = [
        "# Evaluation",
        "",
        "Generated from result.json files by `repo2demo-eval --report-only`. No missing run counts as a success.",
        "",
        "Success requires execution with literal output assertions, verified extractive captions, and a fully decoded MP4. Frame review is reported separately.",
        "",
        "| Split | Completed / selected | Successes | Success rate (completed) | Failures |",
        "|---|---:|---:|---:|---|",
    ]
    for split in ["tuning", "held-out"]:
        selected = [x for x in manifest["repos"] if x["split"] == split]
        group = [x for x in records if x["split"] == split]
        successes = sum(x["success"] for x in group)
        failures = dict(
            Counter(x.get("failure_category") for x in group if not x["success"])
        )
        rate = successes / len(group) if group else None
        summary[split] = {
            "selected": len(selected),
            "completed": len(group),
            "successes": successes,
            "success_rate": rate,
            "failures": failures,
        }
        display = f"{rate:.1%}" if rate is not None else "not measured"
        rows.append(
            f"| {split} | {len(group)} / {len(selected)} | {successes} | {display} | {failures or 'none observed'} |"
        )
    rows += [
        "",
        "A rate is a full-set result only when completed equals selected. Held-out prompts/code must be frozen before running the held-out split.",
        "",
        "| Repository | Split | Success | Attempts | Seconds | Failure | Caption pass rate |",
        "|---|---|---|---:|---:|---|---:|",
    ]
    for x in records:
        g = x.get("grounding") or {}
        rate = g.get("pass_rate")
        display = f"{rate:.1%}" if rate is not None else "n/a"
        rows.append(
            f"| {x['repo']} | {x['split']} | {x['success']} | {x['attempts']} | {x['duration_seconds']:.1f} | {x.get('failure_category') or '—'} | {display} |"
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
            }
            if freeze["status"]:
                raise ValueError("Commit all code before held-out evaluation")
            dump(marker, freeze)
        for repo in selected:
            check_disk()
            out = DATA / "benchmark" / repo["name"].replace("/", "__")
            result_path = out / "result.json"
            if result_path.exists() and not args.force:
                print("SKIP existing " + repo["name"], flush=True)
                continue
            print("BENCHMARK " + args.split + " " + repo["name"], flush=True)
            run(repo["url"], out, sha=repo["sha"], force=args.force, llm=llm)
            report()
        llm.release(force=True)
    print(json.dumps(report(), indent=2))


if __name__ == "__main__":
    main()
