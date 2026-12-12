# Decisions

- 2026-12-11: New isolated project at ~/Developer/repo2demo; unrelated CAV work left untouched.
- Benchmark frozen before implementation: 15 tuning + 5 held-out, public GitHub metadata verified; current SHA and SPDX license retained. No held-out-specific fixes.
- Qwen3-4B-Instruct-2507-4bit (Apache-2.0), ungated, local MLX. Qwen2.5 3B rejected for its research license. Weights and all large run state stay under /Volumes/Untitled/repo2demo.
- Existing Docker Desktop engine available. No new GUI software or changes to existing Docker data. Stop before new work below 8,000,000,000 free bytes.

- The browser tooling build plus local inference caused free space to cross the 8 GB stop threshold. Development stopped for scoped cleanup. Only repo2demo build-cache IDs were pruned; its browser image was archived externally and removed from internal Docker storage. Runtime relocation to the external drive is in progress. One shell guard failed to stop subsequent bootstrap statements; this was caught and subsequent mutations guard in the same Python process.
- CLI/library runs use the pinned Python 3.11.14 slim digest. Browser tooling loads only with at least 10 GB free to preserve the 8 GB floor. Inference releases model memory before sandbox execution. Browser captures are labeled 2 fps; media is hidden before capture to avoid persisting secrets embedded in images.
