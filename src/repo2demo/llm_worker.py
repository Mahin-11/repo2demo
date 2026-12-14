"""Trusted local inference worker; no repository code or host secrets are loaded."""

from __future__ import annotations

import json
import sys
from functools import partial

from .security import scrub


def _disable_thinking(tokenizer) -> None:
    object.__setattr__(
        tokenizer,
        "apply_chat_template",
        partial(tokenizer.apply_chat_template, enable_thinking=False),
    )


def main() -> None:
    def progress(phase):
        print(json.dumps({"progress": phase}), file=sys.stderr, flush=True)

    loaded = None
    constrained = None
    for line in sys.stdin:
        try:
            cfg = json.loads(line)
            progress("importing local runtime")
            import mlx.core as mx
            import outlines

            mx.set_cache_limit(64 * 1024 * 1024)
            from mlx_lm import load
            from mlx_lm.sample_utils import make_sampler
            from outlines.inputs import Chat
            from outlines.types import JsonSchema

            if loaded is None:
                progress("loading model weights from external drive")
                loaded = load(
                    cfg["model"], tokenizer_config={"trust_remote_code": False}
                )
                _disable_thinking(loaded[1])
                constrained = outlines.from_mlxlm(*loaded)
                progress(
                    f"model ready; active {mx.get_active_memory() // 1048576} MiB, cached {mx.get_cache_memory() // 1048576} MiB"
                )
            model, tokenizer = loaded
            progress("preparing prompt")
            prompt = Chat(
                [
                    {"role": "system", "content": cfg["system"]},
                    {"role": "user", "content": cfg["user"]},
                ]
            )
            progress("generating structured response")
            answer = constrained(
                prompt,
                output_type=JsonSchema(cfg["schema"]),
                max_tokens=cfg["max_tokens"],
                sampler=make_sampler(temp=0),
                max_kv_size=8192,
                prefill_step_size=128,
                verbose=False,
            )
            mx.clear_cache()
            print(json.dumps({"text": scrub(answer)}), flush=True)
        except Exception as exc:
            print(
                json.dumps({"error": scrub(type(exc).__name__ + ": " + str(exc))}),
                flush=True,
            )


if __name__ == "__main__":
    main()
