"""Generation constraints; the full Pydantic validators remain authoritative."""

from __future__ import annotations

import copy

from .models import Plan


def slim(value):
    if isinstance(value, dict):
        return {
            key: slim(item)
            for key, item in value.items()
            if key not in {"title", "description", "default", "minLength", "maxLength"}
        }
    if isinstance(value, list):
        return [slim(item) for item in value]
    return value


def generation_schema(kind: str, payload: dict) -> dict:
    if kind == "plan":
        schema = slim(Plan.model_json_schema())
        schema["properties"]["demos"]["maxItems"] = 1
        demo = schema["$defs"]["Demo"]
        common = {
            key: value
            for key, value in demo["properties"].items()
            if key not in {"python", "command"}
        }
        common["expected"]["maxLength"] = 100
        common["success_contains"]["items"]["maxLength"] = 100
        required = demo.get("required", [])
        demo.clear()
        demo["oneOf"] = [
            {
                "type": "object",
                "properties": {field: {"type": "string", "minLength": 1}} | common,
                "required": required + [field],
                "additionalProperties": False,
            }
            for field in ("python", "command")
        ]
        # Once a runtime kind is selected, its transport is unambiguous. A CLI
        # gets a real executable command; Python library code never needs shell
        # quoting. Web smoke commands may use either form.
        definitions = schema.pop("$defs")
        variants = []
        for kind_name in ("Python library", "CLI", "web app", "notebook-ish", "other"):
            variant = copy.deepcopy(schema)
            variant["properties"]["project_type"] = {"const": kind_name}
            if kind_name in {"Python library", "CLI"}:
                field = "python" if kind_name == "Python library" else "command"
                variant["properties"]["demos"]["items"] = next(
                    branch for branch in demo["oneOf"] if field in branch["required"]
                )
            variants.append(variant)
        return {"$defs": definitions, "oneOf": variants}
    if kind == "functionality":
        ids = [line["id"] for line in payload["evidence"]]
        return {
            "type": "object",
            "properties": {
                "functional": {"type": "boolean"},
                "evidence_ids": {
                    "type": "array",
                    "items": {"type": "string", "enum": ids},
                    "minItems": 0,
                    "maxItems": 6,
                },
                "reason": {"type": "string", "maxLength": 500},
            },
            "required": ["functional", "evidence_ids", "reason"],
            "additionalProperties": False,
        }
    if kind == "verify":
        count = len(payload["captions"])
        return {
            "type": "object",
            "properties": {
                "supported": {
                    "type": "array",
                    "items": {"type": "boolean"},
                    "minItems": count,
                    "maxItems": count,
                },
                "reasons": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": count,
                    "maxItems": count,
                },
            },
            "required": ["supported", "reasons"],
            "additionalProperties": False,
        }
    if kind == "narrate":
        choices = [
            line["id"]
            for line in payload["evidence"]
            if any(char.isalnum() for char in line["text"][:180])
        ]
        if not choices:
            raise ValueError("caption grounding rejected: no informative output")
        return {
            "type": "object",
            "properties": {
                "line_ids": {
                    "type": "array",
                    "minItems": 3,
                    "maxItems": 6,
                    "items": {"type": "string", "enum": choices},
                },
            },
            "required": ["line_ids"],
            "additionalProperties": False,
        }
    raise ValueError("Unknown generation stage")
