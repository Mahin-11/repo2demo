from __future__ import annotations

import re
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .commands import python_snippet_command, validate_inline_python


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Failure(StrEnum):
    INSTALL = "install error"
    CREDENTIALS = "needs credentials/GPU"
    TIMEOUT = "timeout"
    ENTRY = "no runnable entry point"
    UNCLEAR = "unclear"
    INFRA = "infrastructure unavailable"
    GROUNDING = "caption grounding rejected"


class Interaction(Strict):
    action: Literal["click", "fill", "press"]
    selector: str = Field(min_length=1, max_length=200)
    value: str = Field(default="", max_length=200)


class Demo(Strict):
    command: str = Field(min_length=1, max_length=5000)
    expected: str = Field(min_length=1, max_length=500)
    # Literal observable output assertions, not a free-form LLM success judgment.
    success_contains: list[str] = Field(min_length=1, max_length=4)


class Plan(Strict):
    project_type: Literal["CLI", "Python library", "web app", "notebook-ish", "other"]
    install: list[str] = Field(max_length=6)
    demos: list[Demo] = Field(min_length=1, max_length=3)
    story: str = Field(min_length=1, max_length=600)
    server: str | None = Field(default=None, max_length=5000)
    port: int = Field(default=8000, ge=0, le=65535)
    path: str = Field(default="/", max_length=200)
    interactions: list[Interaction] = Field(default_factory=list, max_length=3)
    requires_credentials: bool = False
    requires_gpu: bool = False
    dockerfile: str | None = None

    @model_validator(mode="after")
    def policy(self) -> Plan:
        for demo in self.demos:
            demo.command = python_snippet_command(demo.command)
        if self.server:
            self.server = python_snippet_command(self.server)
        if self.requires_credentials or self.requires_gpu:
            raise ValueError(Failure.CREDENTIALS)
        if self.project_type == "web app" and (
            not self.server or not 2 <= len(self.interactions) <= 3
        ):
            raise ValueError("Web apps need a server and 2–3 interactions")
        if self.project_type == "web app" and self.port < 1024:
            raise ValueError("Web server port must be at least 1024")
        if not self.path.startswith("/") or self.path.startswith("//"):
            raise ValueError("Only same-origin paths are allowed")
        for command in [
            *self.install,
            *(d.command for d in self.demos),
            self.server or "",
        ]:
            validate_inline_python(command)
            if re.search(
                r"(?i)\b(?:sudo|docker|podman|ssh|mount)\b|/var/run|/proc/|host\.docker\.internal",
                command,
            ):
                raise ValueError("Privileged or host-directed command refused")
        if all(
            re.search(
                r"(?:--help|-h|--version)\s*$|\.__version__|metadata\.version\s*\(",
                d.command,
            )
            for d in self.demos
        ):
            raise ValueError("Help/version alone is not a working demo")
        return self


class Caption(Strict):
    text: str = Field(min_length=1, max_length=240)
    line_ids: list[str] = Field(min_length=1, max_length=4)
    quote: str = Field(min_length=1, max_length=200)


class Narration(Strict):
    title: str = Field(min_length=1, max_length=120)
    captions: list[Caption] = Field(min_length=3, max_length=6)
    outro: str = Field(min_length=1, max_length=200)


def classify(message: str, stage: str = "run") -> Failure:
    s = message.lower()
    if (
        "disk_guard" in s
        or "cannot connect to the docker" in s
        or "daemon" in s
        or "infrastructure" in s
    ):
        return Failure.INFRA
    if any(
        x in s
        for x in (
            "api key",
            "api_key",
            "authentication required",
            "needs credentials",
            "missing credentials",
            "credentials required",
            "unauthorized",
            "cuda",
            "requires gpu",
            "no nvidia",
        )
    ):
        return Failure.CREDENTIALS
    if "timed out" in s or "timeout" in s:
        return Failure.TIMEOUT
    if stage == "install":
        return Failure.INSTALL
    if any(
        x in s
        for x in ("no runnable", "no entry point", "command not found", "no such file")
    ):
        return Failure.ENTRY
    if "grounding" in s:
        return Failure.GROUNDING
    return Failure.UNCLEAR
