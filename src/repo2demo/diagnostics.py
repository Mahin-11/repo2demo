"""Concise root-cause evidence for repairs, without running target code."""

from __future__ import annotations
import re
from .security import scrub

CSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
CAUSE = re.compile(
    r"(?:[A-Za-z]+(?:Error|Exception):|\[Errno \d+\]|No module named|No matching distribution|not a regular file|fatal error:|cannot open|does not exist|not found|error: \[)",
    re.IGNORECASE,
)


def failure_excerpt(
    message: str, events: list[dict] | None = None, limit: int = 3600
) -> str:
    """Keep the actionable cause even when pip appends pages of generic advice."""
    transcript = "".join(
        str(row.get("data", ""))
        for row in (events or [])
        if row.get("kind") in {"output", "frame"}
    )
    text = scrub(CSI.sub("", transcript or message)).replace("\r", "\n")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    selected = []
    for index, line in enumerate(lines):
        if CAUSE.search(line):
            selected.extend(lines[max(0, index - 1) : index + 2])
    selected = list(dict.fromkeys(selected))
    if selected:
        causes = "\n".join(selected)
        if len(causes) > limit - 800:
            causes = (
                causes[: (limit - 800) // 2] + "\n…\n" + causes[-(limit - 800) // 2 :]
            )
        return (
            "Root-cause evidence from captured output:\n"
            + causes
            + "\nFinal error:\n"
            + scrub(CSI.sub("", message))[-650:]
        )[:limit]
    return scrub(CSI.sub("", message))[-limit:]
