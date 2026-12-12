"""Core-library example; this is not a recursive run of the full agent."""

from pydantic import ValidationError

from repo2demo.models import Plan
from repo2demo.security import scrub

plan = Plan(
    project_type="CLI",
    install=[],
    demos=[
        {
            "command": "python -c 'print(2 + 2)'",
            "expected": "4",
            "success_contains": ["4"],
        }
    ],
    story="Validate a structured demo plan",
)
print(plan.project_type)
print(scrub("gh" + "p_" + "x" * 36))
try:
    Plan.model_validate(plan.model_dump() | {"requires_gpu": True})
except ValidationError:
    print("GPU-required plan refused")
