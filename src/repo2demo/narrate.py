"""Extractive captions plus a separate LLM verifier. Fail closed."""

from __future__ import annotations

from .llm import LLM
from .models import Narration


class GroundingError(ValueError):
    def __init__(self, report: dict) -> None:
        super().__init__("caption grounding rejected after 3 attempts")
        self.report = report


def verify_grounding(
    narration: Narration, lines: list[dict], name: str, source: str
) -> list[str]:
    errors = []
    by_id = {line["id"]: line for line in lines}
    if narration.title != name:
        errors.append("Title must be the repository name")
    if narration.outro != source:
        errors.append("Outro must be the repository source")
    for index, caption in enumerate(narration.captions):
        if caption.text != caption.quote:
            errors.append(f"caption {index}: only exact extractive text allowed")
        if not all(x in by_id for x in caption.line_ids):
            errors.append(f"caption {index}: unknown evidence ID")
            continue
        if not any(caption.quote in by_id[x]["text"] for x in caption.line_ids):
            errors.append(f"caption {index}: quote not in cited output")
    return errors


def narrate(llm: LLM, context: dict, lines: list[dict]) -> tuple[Narration, dict]:
    # Keep actual output, bounded context, and stable citations. No README claims.
    candidates = [x for x in lines if 1 <= len(x["text"]) <= 240][-30:]
    payload = {
        "name": context["name"],
        "source": context["source"],
        "evidence": candidates,
        "task": "Select 3–6 informative evidence line IDs. Quotes are assembled exactly from those lines; return only line_ids.",
    }
    attempts = []
    accepted = 0
    proposed = 0
    for attempt in range(3):
        try:
            selection = llm.complete("narrate", payload, 180)
            ids = selection.get("line_ids") if isinstance(selection, dict) else None
            by_id = {line["id"]: line for line in payload["evidence"]}
            if (
                not isinstance(selection, dict)
                or set(selection) != {"line_ids"}
                or not isinstance(ids, list)
                or not 3 <= len(ids) <= 6
                or not all(isinstance(value, str) and value in by_id for value in ids)
            ):
                raise ValueError("Caption selection needs 3–6 known evidence line IDs")
            narration = Narration.model_validate(
                {
                    "title": context["name"],
                    "outro": context["source"],
                    "captions": [
                        {
                            "text": by_id[value]["text"][:180],
                            "quote": by_id[value]["text"][:180],
                            "line_ids": [value],
                        }
                        for value in ids
                    ],
                }
            )
            proposed += len(narration.captions)
            errors = verify_grounding(
                narration, lines, context["name"], context["source"]
            )
            result = llm.complete(
                "verify",
                {
                    "captions": [x.model_dump() for x in narration.captions],
                    "evidence": candidates,
                },
                500,
            )
            supported = result.get("supported", [])
            good = [x is True for x in supported]
            by_id = {line["id"]: line["text"] for line in lines}
            exact = [
                cap.text == cap.quote
                and all(x in by_id for x in cap.line_ids)
                and any(cap.quote in by_id.get(x, "") for x in cap.line_ids)
                for cap in narration.captions
            ]
            accepted += sum(a and b for a, b in zip(good, exact))
            if len(good) != len(narration.captions) or not all(good):
                errors.append("Independent verifier rejected one or more captions")
            attempts.append(
                {
                    "attempt": attempt + 1,
                    "errors": errors,
                    "verifier": result,
                    "captions": [cap.model_dump() for cap in narration.captions],
                }
            )
            if not errors:
                return narration, {
                    "attempts": attempts,
                    "proposed": proposed,
                    "supported": accepted,
                    "pass_rate": accepted / proposed if proposed else None,
                    "final_pass_rate": 1.0,
                }
            payload["repair_errors"] = errors
            payload["previous_captions"] = [
                cap.model_dump() for cap in narration.captions
            ]
            payload["verifier_feedback"] = result
            rejected = {
                line_id
                for cap, supported, precise in zip(narration.captions, good, exact)
                if not (supported and precise)
                for line_id in cap.line_ids
            }
            if rejected:
                payload["evidence"] = [
                    row for row in payload["evidence"] if row["id"] not in rejected
                ]
        except (ValueError, TypeError) as exc:
            attempts.append({"attempt": attempt + 1, "errors": [str(exc)]})
            payload["repair_errors"] = [str(exc)]
    raise GroundingError(
        {
            "attempts": attempts,
            "proposed": proposed,
            "supported": accepted,
            "pass_rate": accepted / proposed if proposed else None,
            "final_pass_rate": None,
        }
    )
