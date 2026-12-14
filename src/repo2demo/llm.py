"""Local default; optional explicitly selected API. Keys stay in memory."""

from __future__ import annotations

import hashlib
import json
import os
import selectors
import subprocess
import sys
import time
import urllib.request
from urllib.parse import urlparse
from pathlib import Path

from .security import DATA, scrub

PROMPTS = Path(__file__).parent / "prompts"


class LLM:
    def __init__(self, backend: str = "local") -> None:
        self.backend = backend
        self.model = os.environ.get("REPO2DEMO_MODEL", str(DATA / "models/qwen3.5-4b"))
        if backend != "local":
            self.model = os.environ.get(
                "REPO2DEMO_API_MODEL",
                "claude-sonnet-4-20250514"
                if backend == "anthropic"
                else "gpt-4.1-mini",
            )
        self.keep_warm = os.environ.get("REPO2DEMO_KEEP_MODEL_WARM") == "1"

    def identity(self) -> dict:
        """Cache identity excludes keys and detects model/provider configuration changes."""
        if self.backend != "local":
            provider = self.backend
            default = (
                "https://api.anthropic.com"
                if provider == "anthropic"
                else "https://api.openai.com/v1"
            )
            base = os.environ.get(
                "ANTHROPIC_BASE_URL" if provider == "anthropic" else "OPENAI_BASE_URL",
                default,
            ).rstrip("/")
            parsed = urlparse(base)
            if (
                parsed.scheme not in {"https", "http"}
                or not parsed.netloc
                or parsed.username
                or parsed.password
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError(
                    "API base URL must be HTTP(S) without embedded credentials, query or fragment"
                )
            return {
                "backend": provider,
                "model": os.environ.get(
                    "REPO2DEMO_API_MODEL",
                    "claude-sonnet-4-20250514"
                    if provider == "anthropic"
                    else "gpt-4.1-mini",
                ),
                "endpoint_sha256": hashlib.sha256(base.encode()).hexdigest(),
            }
        root = Path(self.model).expanduser()
        files = []
        for path in sorted(root.glob("*")) if root.is_dir() else []:
            if path.suffix in {".json", ".safetensors", ".jinja"} and path.is_file():
                stat = path.stat()
                files.append([path.name, stat.st_size, stat.st_mtime_ns])
        return {"backend": "local", "model": str(root), "files": files}

    def release(self, *, force: bool = False) -> None:
        if self.keep_warm and not force:
            return
        if getattr(self, "worker", None) is not None:
            worker = self.worker
            self.worker = None
            if worker.poll() is None:
                worker.terminate()
                try:
                    worker.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    worker.kill()
                    worker.wait()
            for pipe in (worker.stdin, worker.stdout, worker.stderr):
                if pipe is not None:
                    pipe.close()

    def _local(
        self, system: str, user: str, max_tokens: int, schema: dict | None = None
    ) -> str:
        from .security import check_disk, clean_env

        if getattr(self, "worker", None) is None:
            env = clean_env() | {
                "REPO2DEMO_DATA": str(DATA),
                "HF_HOME": str(DATA / "hf"),
                "OUTLINES_CACHE_DIR": str(DATA / "cache/outlines"),
                "XDG_CACHE_HOME": str(DATA / "cache"),
                "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
                "HF_HUB_OFFLINE": "1",
                "REPO2DEMO_DISK_GUARD": os.environ.get("REPO2DEMO_DISK_GUARD", "host"),
            }
            self.worker = subprocess.Popen(
                [sys.executable, "-u", "-m", "repo2demo.llm_worker"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                text=True,
                bufsize=1,
            )
        worker = self.worker
        assert worker.stdin is not None and worker.stdout is not None
        worker.stdin.write(
            json.dumps(
                {
                    "model": self.model,
                    "system": system,
                    "user": user,
                    "max_tokens": max_tokens,
                    "schema": schema,
                }
            )
            + "\n"
        )
        worker.stdin.flush()
        end = min(getattr(self, "deadline", float("inf")), time.monotonic() + 300)
        selector = selectors.DefaultSelector()
        selector.register(worker.stdout, selectors.EVENT_READ, "result")
        if worker.stderr is not None:
            selector.register(worker.stderr, selectors.EVENT_READ, "progress")
        try:
            while True:
                if time.monotonic() >= end:
                    raise TimeoutError("local inference hard wall-clock timeout")
                check_disk()
                for key, _ in selector.select(0.25):
                    line = key.fileobj.readline()
                    if not line:
                        selector.unregister(key.fileobj)
                        continue
                    if key.data == "progress":
                        try:
                            progress = json.loads(line)
                            if "progress" in progress:
                                print(
                                    "INFERENCE " + scrub(progress["progress"]),
                                    flush=True,
                                )
                        except ValueError:
                            pass
                        continue
                    response = json.loads(line)
                    if "error" in response:
                        raise RuntimeError("infrastructure: " + response["error"])
                    return response["text"]
                if worker.poll() is not None:
                    raise RuntimeError("infrastructure: local model worker exited")
        except BaseException:
            self.release(force=True)
            raise
        finally:
            selector.close()

    def complete(self, prompt_name: str, payload: dict, max_tokens: int = 1800) -> dict:
        self.identity()
        system = (PROMPTS / (prompt_name + ".txt")).read_text()
        user = scrub(json.dumps(payload, ensure_ascii=False))
        if self.backend == "local":
            from .structured import generation_schema

            raw = self._local(
                system, user, max_tokens, generation_schema(prompt_name, payload)
            )
        else:
            provider = self.backend
            key = os.environ.get(
                "ANTHROPIC_API_KEY" if provider == "anthropic" else "OPENAI_API_KEY"
            )
            if not key:
                raise ValueError(
                    "Optional API backend requires a key already in the environment"
                )
            if provider == "anthropic":
                endpoint = (
                    os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com")
                    + "/v1/messages"
                )
                body = {
                    "model": os.environ.get(
                        "REPO2DEMO_API_MODEL", "claude-sonnet-4-20250514"
                    ),
                    "system": system,
                    "messages": [{"role": "user", "content": user}],
                    "max_tokens": max_tokens,
                }
                headers = {
                    "x-api-key": key,
                    "anthropic-version": "2023-06-01",
                    "Content-Type": "application/json",
                }
            else:
                endpoint = (
                    os.environ.get(
                        "OPENAI_BASE_URL", "https://api.openai.com/v1"
                    ).rstrip("/")
                    + "/chat/completions"
                )
                body = {
                    "model": os.environ.get("REPO2DEMO_API_MODEL", "gpt-4.1-mini"),
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                    "max_tokens": max_tokens,
                    "temperature": 0,
                }
                headers = {
                    "Authorization": "Bearer " + key,
                    "Content-Type": "application/json",
                }
            req = urllib.request.Request(
                endpoint, data=json.dumps(body).encode(), headers=headers
            )
            with urllib.request.urlopen(
                req,
                timeout=max(
                    1,
                    min(
                        180, getattr(self, "deadline", float("inf")) - time.monotonic()
                    ),
                ),
            ) as response:
                data = json.load(response)
            raw = (
                data["content"][0]["text"]
                if provider == "anthropic"
                else data["choices"][0]["message"]["content"]
            )
        raw = raw.strip()
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[1].rsplit("```", 1)[0]
        try:
            return json.loads(scrub(raw))
        except ValueError as exc:
            raise ValueError(
                "LLM response is not valid JSON: " + scrub(raw[:300])
            ) from exc
