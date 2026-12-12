"""Trusted local inference worker; no repository code or host secrets are loaded."""

from __future__ import annotations

import json
import sys

from .security import scrub


def main() -> None:
    def progress(phase):
        print(json.dumps({"progress": phase}), file=sys.stderr, flush=True)

    loaded = None
    for line in sys.stdin:
        try:
            cfg = json.loads(line)
            progress("importing local runtime")
            from mlx_lm import generate, load
            from mlx_lm.sample_utils import make_sampler

            if loaded is None:
                progress("loading 4B weights from external drive")
                loaded = load(cfg["model"], tokenizer_config={"trust_remote_code": False})
            model, tokenizer = loaded
            progress("preparing prompt")
            prompt = tokenizer.apply_chat_template(
                [
                    {"role": "system", "content": cfg["system"]},
                    {"role": "user", "content": cfg["user"]},
                ],
                tokenize=False,
                add_generation_prompt=True,
            )
            progress("generating structured response")
            answer = generate(
                model,
                tokenizer,
                prompt=prompt,
                max_tokens=cfg["max_tokens"],
                sampler=make_sampler(temp=0),
                max_kv_size=4096,
                prefill_step_size=128,
                verbose=False,
            )
            print(json.dumps({"text": scrub(answer)}), flush=True)
        except Exception as exc:
            print(json.dumps({"error": scrub(type(exc).__name__ + ": " + str(exc))}), flush=True)


if __name__ == "__main__":
    main()
