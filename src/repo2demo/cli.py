from __future__ import annotations

import argparse
import json
import subprocess
import sys
from contextlib import nullcontext, redirect_stdout
from pathlib import Path

from .models import classify
from .pipeline import run
from .security import DATA, scrub


FAILURE_HINTS = {
    "needs input data": "This repository needs input assets. Choose a bundled/public fixture or a data-free operation; missing media is not a successful demo.",
    "install error": "Inspect install-events.json or failed-events-*.json in the evidence directory. The target may need unsupported build tools or packages.",
    "needs credentials/GPU": "Choose a credential-free CPU example. Host keys and GPUs are never forwarded to a target repository.",
    "timeout": "Inspect the last completed stage and attempt log. --timeout accepts up to 3600 seconds when a longer bounded run is appropriate.",
    "no runnable entry point": "Check the repository's documented CLI, library example or local web entry point. Help/version output does not establish a working demo.",
    "infrastructure unavailable": "Run repo2demo doctor to identify missing Docker, model, runtime or storage prerequisites.",
    "no functional demonstration": "Inspect functional.json and the recorded output. The agent rejected a recording that did not demonstrate a real project operation.",
    "caption grounding rejected": "Inspect grounding.json and the captured output. Unsupported captions are rejected rather than published.",
    "unclear": "Inspect the saved attempt log and error in result.json; a failed plan or execution is not a working demo.",
}


def doctor_main(argv: list[str]) -> None:
    from .doctor import format_report, inspect_environment

    parser = argparse.ArgumentParser(
        prog="repo2demo doctor",
        description="Check host prerequisites without downloading, loading a model, or changing files.",
    )
    parser.add_argument(
        "--backend", choices=["local", "openai", "anthropic"], default="local"
    )
    parser.add_argument(
        "--cli-only",
        action="store_false",
        dest="browser",
        default=True,
        help="Check CLI/library prerequisites without the browser tooling image",
    )
    parser.add_argument(
        "--browser", action="store_true", dest="browser", help=argparse.SUPPRESS
    )
    parser.add_argument(
        "--json", action="store_true", help="Print a machine-readable diagnostic report"
    )
    args = parser.parse_args(argv)
    try:
        report = inspect_environment(args.backend, args.browser)
    except (OSError, RuntimeError, ValueError) as exc:
        report = {
            "ready": False,
            "backend": args.backend,
            "checks": [
                {
                    "name": "configuration",
                    "status": "fail",
                    "message": scrub(str(exc)),
                    "action": "Check REPO2DEMO_DATA and REPO2DEMO_MODEL, then run doctor again.",
                }
            ],
            "scope": "The prerequisite check did not complete.",
        }
    print(scrub(json.dumps(report, indent=2) if args.json else format_report(report)))
    raise SystemExit(0 if report["ready"] else 1)


def setup_main(argv: list[str]) -> None:
    from .doctor import format_report, setup_environment

    parser = argparse.ArgumentParser(
        prog="repo2demo setup",
        description="Prepare trusted runtime images and the pinned ungated local model. No target repository is installed or executed.",
    )
    parser.add_argument(
        "--backend", choices=["local", "openai", "anthropic"], default="local"
    )
    parser.add_argument(
        "--cli-only",
        action="store_false",
        dest="browser",
        default=True,
        help="Prepare the CLI image without browser tooling",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=900,
        help="Maximum seconds for trusted runtime image preparation",
    )
    parser.add_argument(
        "--json", action="store_true", help="Print the final diagnostic report as JSON"
    )
    args = parser.parse_args(argv)
    if not 1 <= args.timeout <= 3600:
        parser.error("--timeout must be between 1 and 3600 seconds")
    try:
        with redirect_stdout(sys.stderr) if args.json else nullcontext():
            report = setup_environment(args.backend, args.browser, args.timeout)
    except (
        OSError,
        RuntimeError,
        TimeoutError,
        ValueError,
        subprocess.SubprocessError,
    ) as exc:
        print("Setup failed: " + scrub(str(exc)), file=sys.stderr)
        print("Run repo2demo doctor for prerequisite details.", file=sys.stderr)
        raise SystemExit(1) from None
    print(scrub(json.dumps(report, indent=2) if args.json else format_report(report)))
    raise SystemExit(0 if report["ready"] else 1)


def summarize(result: dict) -> str:
    if result.get("success"):
        lines = ["Demo artifacts created."]
        for name, path in result.get("artifacts", {}).items():
            if isinstance(path, str):
                lines.append(f"  {name}: {path}")
        checks = result.get("expected_checks") or {}
        if checks.get("all_matched") is False:
            lines.append(
                "  The plan's output prediction differed; the video is labeled and shows the observed output."
            )
        lines.append(
            "Inspect the video for useful project behavior; artifact generation alone does not certify the whole project."
        )
    else:
        category = result.get("failure_category") or "unclear"
        lines = [
            "Demo generation failed: " + category + ".",
            FAILURE_HINTS.get(category, FAILURE_HINTS["unclear"]),
        ]
    if result.get("evidence_dir"):
        lines.append("Evidence: " + str(result["evidence_dir"]))
    return scrub("\n".join(lines))


def main(argv: list[str] | None = None) -> None:
    arguments = sys.argv[1:] if argv is None else argv
    if arguments and arguments[0] == "doctor":
        doctor_main(arguments[1:])
        return
    if arguments and arguments[0] == "setup":
        setup_main(arguments[1:])
        return
    parser = argparse.ArgumentParser(
        description="Make an evidence-grounded video of a public GitHub project running in Docker.",
        epilog="Prepare trusted runtimes: repo2demo setup. Check prerequisites: repo2demo doctor.",
    )
    parser.add_argument(
        "source", help="https://github.com/owner/repo or an authorized dogfood path"
    )
    parser.add_argument("--out", type=Path, default=DATA / "demos/latest")
    parser.add_argument("--sha", help="Optional immutable commit SHA")
    parser.add_argument(
        "--force", action="store_true", help="Invalidate all cached stages"
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=600,
        help="Hard deadline over the complete pipeline (seconds)",
    )
    parser.add_argument(
        "--backend", choices=["local", "openai", "anthropic"], default="local"
    )
    args = parser.parse_args(arguments)
    if not 1 <= args.timeout <= 3600:
        parser.error("--timeout must be between 1 and 3600 seconds")
    try:
        result = run(
            args.source,
            args.out,
            sha=args.sha,
            force=args.force,
            timeout=args.timeout,
            backend=args.backend,
        )
    except (
        OSError,
        RuntimeError,
        TimeoutError,
        ValueError,
        subprocess.SubprocessError,
    ) as exc:
        result = {
            "success": False,
            "failure_category": str(classify(str(exc))),
            "error": scrub(str(exc)),
        }
        print("Error: " + result["error"], file=sys.stderr)
    except KeyboardInterrupt:
        print("Cancelled.", file=sys.stderr)
        raise SystemExit(130) from None
    print(summarize(result), file=sys.stdout if result["success"] else sys.stderr)
    raise SystemExit(0 if result["success"] else 1)


if __name__ == "__main__":
    main()
