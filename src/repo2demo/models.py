from __future__ import annotations

import ast
import re
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .commands import (
    extract_python_source,
    python_snippet_command,
    validate_inline_python,
)


BINARY_HELPER_SUFFIXES = {
    ".mp4",
    ".mov",
    ".avi",
    ".webm",
    ".mkv",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".pt",
    ".pth",
    ".onnx",
    ".safetensors",
    ".zip",
    ".tar",
    ".gz",
    ".pdf",
    ".docx",
}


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
    FUNCTIONAL = "no functional demonstration"
    INPUT = "needs input data"


class Interaction(Strict):
    action: Literal["click", "fill", "press"]
    selector: str = Field(min_length=1, max_length=200)
    value: str = Field(default="", max_length=200)


class Demo(Strict):
    python: str | None = Field(default=None, min_length=1, max_length=3500)
    command: str | None = Field(default=None, min_length=1, max_length=5000)
    expected: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def source_transport(self) -> Demo:
        if (self.python is None) == (self.command is None):
            raise ValueError("Choose exactly one: python source or shell command")
        if self.python is not None:
            self.command = python_snippet_command(self.python, explicit=True)
            self.python = None
        return self

    # Advisory predictions; actual recorded output is authoritative.
    success_contains: list[str] = Field(min_length=1, max_length=4)


class Plan(Strict):
    project_type: Literal["CLI", "Python library", "web app", "notebook-ish", "other"]
    install: list[str] = Field(max_length=6)
    demos: list[Demo] = Field(min_length=1, max_length=3)
    story: str = Field(min_length=1, max_length=600)
    files: dict[str, str] = Field(default_factory=dict, max_length=6)
    server: str | None = Field(default=None, max_length=5000)
    port: int = Field(default=8000, ge=0, le=65535)
    path: str = Field(default="/", max_length=200)
    interactions: list[Interaction] = Field(default_factory=list, max_length=3)
    requires_credentials: bool = False
    requires_gpu: bool = False
    requires_input_data: bool = False
    dockerfile: str | None = None

    @model_validator(mode="after")
    def policy(self) -> Plan:
        if sum(len(value) for value in self.files.values()) > 24000:
            raise ValueError("Demo helper files exceed 24,000 characters")
        for name, content in self.files.items():
            path = PurePosixPath(name)
            if path.suffix.lower() in BINARY_HELPER_SUFFIXES:
                raise ValueError(
                    "files accepts text helpers, not placeholder media or model bytes; generate real binary fixtures inside the sandbox or select a data-free operation"
                )
            if (
                not re.fullmatch(r"[A-Za-z0-9_./-]+", name)
                or path.is_absolute()
                or any(
                    part in {".", ".."} or part.startswith(".") for part in path.parts
                )
                or "//" in name
                or name.endswith("/")
                or len(content) > 6000
            ):
                raise ValueError(
                    "Demo files need safe relative names under /output/demo and at most 6,000 characters each"
                )
        for demo in self.demos:
            demo.command = python_snippet_command(demo.command)
        if self.server:
            self.server = python_snippet_command(self.server)
        if self.requires_credentials or self.requires_gpu:
            raise ValueError(Failure.CREDENTIALS)
        if self.requires_input_data:
            raise ValueError(Failure.INPUT)
        if self.project_type != "web app":
            inactive = []
            for demo in self.demos:
                source = extract_python_source(demo.command)
                if source is None:
                    inactive.append(False)
                    continue
                tree = ast.parse(source)
                meaningful = any(
                    isinstance(node, ast.Call)
                    or (
                        isinstance(node, ast.Expr)
                        and not isinstance(node.value, ast.Constant)
                    )
                    for node in ast.walk(tree)
                )
                inactive.append(not meaningful)
            if all(inactive):
                raise ValueError(
                    "No runnable entry point: import-only or pass-only Python is not a demo; execute a real project operation and display its result"
                )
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
    if stage == "functional":
        return Failure.FUNCTIONAL
    if (
        "data_directory" in s
        or "disk_guard" in s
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
    if "needs input data" in s or re.search(
        r"(?:no such file|not found|does not exist|cannot open|failed to open).{0,300}\.(?:mp4|mov|avi|webm|mkv|png|jpg|jpeg|wav)",
        s,
        re.DOTALL,
    ):
        return Failure.INPUT
    if any(
        x in s
        for x in ("no runnable", "no entry point", "command not found", "no such file")
    ):
        return Failure.ENTRY
    if "grounding" in s:
        return Failure.GROUNDING
    if "functional demonstration" in s:
        return Failure.FUNCTIONAL
    return Failure.UNCLEAR
