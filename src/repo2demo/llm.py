"""Local default; optional explicitly selected API. Keys stay in memory."""
from __future__ import annotations
import json
import os
from pathlib import Path
import urllib.request
from .security import DATA, scrub

PROMPTS = Path(__file__).parent/"prompts"

class LLM:
    def __init__(self, backend: str = "local") -> None:
        self.backend = backend
        self.model = os.environ.get("REPO2DEMO_MODEL", str(DATA/"models/qwen3-4b"))
        self.loaded = None

    def release(self) -> None:
        if self.loaded is not None:
            self.loaded = None
            import gc
            gc.collect()
            import mlx.core as mx
            mx.clear_cache()

    def complete(self, prompt_name: str, payload: dict, max_tokens: int = 1800) -> dict:
        system = (PROMPTS/(prompt_name+".txt")).read_text()
        user = scrub(json.dumps(payload, ensure_ascii=False))
        if self.backend == "local":
            from mlx_lm import load, generate
            from mlx_lm.sample_utils import make_sampler
            if self.loaded is None:
                self.loaded = load(self.model, tokenizer_config={"trust_remote_code": False})
            model, tokenizer = self.loaded
            prompt = tokenizer.apply_chat_template([{"role":"system", "content":system}, {"role":"user", "content":user}], tokenize=False, add_generation_prompt=True)
            raw = generate(model, tokenizer, prompt=prompt, max_tokens=max_tokens,
                           sampler=make_sampler(temp=0), max_kv_size=4096, prefill_step_size=128, verbose=False)
        else:
            provider = self.backend
            key = os.environ.get("ANTHROPIC_API_KEY" if provider == "anthropic" else "OPENAI_API_KEY")
            if not key:
                raise ValueError("Optional API backend requires a key already in the environment")
            if provider == "anthropic":
                endpoint = os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com") + "/v1/messages"
                body = {"model":os.environ.get("REPO2DEMO_API_MODEL", "claude-sonnet-4-20250514"), "system":system, "messages":[{"role":"user", "content":user}], "max_tokens":max_tokens}
                headers = {"x-api-key":key, "anthropic-version":"2023-06-01", "Content-Type":"application/json"}
            else:
                endpoint = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/") + "/chat/completions"
                body = {"model":os.environ.get("REPO2DEMO_API_MODEL", "gpt-4.1-mini"), "messages":[{"role":"system", "content":system}, {"role":"user", "content":user}], "max_tokens":max_tokens, "temperature":0}
                headers = {"Authorization":"Bearer "+key,"Content-Type":"application/json"}
            req = urllib.request.Request(endpoint, data=json.dumps(body).encode(), headers=headers)
            with urllib.request.urlopen(req, timeout=180) as response:
                data = json.load(response)
            raw = data["content"][0]["text"] if provider == "anthropic" else data["choices"][0]["message"]["content"]
        raw = raw.strip()
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[1].rsplit("```", 1)[0]
        try:
            return json.loads(scrub(raw))
        except ValueError as exc:
            raise ValueError("LLM response is not valid JSON: " + scrub(raw[:300])) from exc
