from __future__ import annotations

import argparse
from pathlib import Path

from .pipeline import run
from .security import DATA


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Make an evidence-grounded video of a public GitHub project running in Docker."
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
    args = parser.parse_args()
    if not 1 <= args.timeout <= 3600:
        parser.error("--timeout must be between 1 and 3600 seconds")
    result = run(
        args.source,
        args.out,
        sha=args.sha,
        force=args.force,
        timeout=args.timeout,
        backend=args.backend,
    )
    raise SystemExit(0 if result["success"] else 1)


if __name__ == "__main__":
    main()
