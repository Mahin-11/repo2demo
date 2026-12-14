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
        demo = schema["$defs"]["Demo"]
        common = {
            key: value
            for key, value in demo["properties"].items()
            if key not in {"python", "command"}
        }
        required = demo.get("required", [])
        demo.clear()
        demo["oneOf"] = [
            {
                "type": "object",
                "properties": common | {field: {"type": "string", "minLength": 1}},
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
        choices = []
        for line in payload["evidence"]:
            quote = line["text"][:180]
            if not any(char.isalnum() for char in quote):
                continue
            choices.append(
                {
                    "type": "object",
                    "properties": {
                        "text": {"const": quote},
                        "line_ids": {"const": [line["id"]]},
                        "quote": {"const": quote},
                    },
                    "required": ["text", "line_ids", "quote"],
                    "additionalProperties": False,
                }
            )
        if not choices:
            raise ValueError("caption grounding rejected: no informative output")
        return {
            "type": "object",
            "properties": {
                "title": {"const": payload["name"]},
                "captions": {
                    "type": "array",
                    "minItems": 3,
                    "maxItems": 6,
                    "items": {"anyOf": choices},
                },
                "outro": {"const": payload["source"]},
            },
            "required": ["title", "captions", "outro"],
            "additionalProperties": False,
        }
    raise ValueError("Unknown generation stage")
