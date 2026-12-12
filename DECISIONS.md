# Decisions

- 2026-12-11: New isolated project at ~/Developer/repo2demo; unrelated CAV work left untouched.
- Benchmark frozen before implementation: 15 tuning + 5 held-out, public GitHub metadata verified; current SHA and SPDX license retained. No held-out-specific fixes.
- Qwen3-4B-Instruct-2507-4bit (Apache-2.0), ungated, local MLX. Qwen2.5 3B rejected for its research license. Weights and all large run state stay under /Volumes/Untitled/repo2demo.
- Existing Docker Desktop engine available. No new GUI software or changes to existing Docker data. Stop before new work below 8,000,000,000 free bytes.

- The browser tooling build plus local inference caused free space to cross the 8 GB stop threshold. Development stopped for scoped cleanup. Only repo2demo build-cache IDs were pruned; its browser image was archived externally and removed from internal Docker storage. Runtime relocation to the external drive is in progress. One shell guard failed to stop subsequent bootstrap statements; this was caught and subsequent mutations guard in the same Python process.
- CLI/library runs use the pinned Python 3.11.14 slim digest. Browser tooling loads only with at least 10 GB free to preserve the 8 GB floor. Inference releases model memory before sandbox execution. Browser captures are labeled 2 fps; media is hidden before capture to avoid persisting secrets embedded in images.

- Publication halted at the user-mandated secret-scan gate: the synthetic invalid-URL fixture in tests/test_core.py matched the credential-URL detector in the working tree and historical blob 6f5fce14adfa69c0946bca57ed2f3e6cda0182bf. No real credential identified. Wrote NEEDS_HUMAN.md; did not suppress the finding, rewrite history, create a public repo, or fabricate LinkedIn/evaluation deliverables.
- Verified infrastructure smoke outputs live externally under smoke/. All 22 unit tests pass. First tuning run failed on Transformers parsing exFAT AppleDouble Python companions; 12,273 runtime metadata files removed afterward. Held-out set remains untouched.

- 2026-12-12: User authorized completion through GitHub publication before discussing posting. Resolved the synthetic URL fixture using an exact match digest limited to tests/test_core.py, including historical blobs. All logs are still redacted and all other findings block publication. LinkedIn posting is deferred.
- Docker’s documented digest-pinned desktop-reclaim-space utility reclaimed unused blocks after scoped cleanup, restoring the reserve above 9 GB without deleting unrelated containers or images. This trusted maintenance utility is separate from untrusted repository execution.

- 2026-12-12: User clarified that the external drive should be used without stalling over Mac space. Session runs use REPO2DEMO_DISK_GUARD=data (8 GB reserve on the data filesystem); the product default retains the host reserve. All large files remain external. Local inference runs in a killable worker with a hard deadline, releases memory before Docker, and inherits no API keys or host secrets. Forced runs archive prior attempts and artifacts externally.

- Runtime-only Python libraries moved back to the internal SSD after external-drive startup stalls. Weights, snapshots, archives, media, and run caches remain external. Session evaluation can retain a local worker between stages with REPO2DEMO_KEEP_MODEL_WARM=1; timeout/error paths always terminate it. Full forced-run history is retained.

- Tuning trial diagnosis: 4K rotating KV cache discarded the early task instructions in an oversized prompt; the model returned prose. Reduced repository context, replaced verbose schema descriptions with a compact exact output format, retained runtime JSON-schema validation, reinforced the task at the end, and raised the cache ceiling to 8K. Earlier failed trials remain archived; held-out repositories have not been run or inspected for tuning.

- Tuning exposed port=0 on non-web plans; made this unused field valid only for non-web projects while preserving the >=1024 web-port constraint. Venv creation now uses --without-pip plus trusted-image system pip, avoiding redundant pip/setuptools copies on exFAT. Repository dependencies still install into the isolated per-attempt venv.

- Confirmed inside the sandbox that Docker defaulted /tmp to noexec, so uv-build was not discoverable/executable during PEP 517 installation. Installation tmpfs now explicitly allows exec while retaining nosuid/nodev, resource limits, and non-root; offline run tmpfs remains noexec. This does not add host mounts or privileges. Stopped the exploratory batch to validate this generic infrastructure fix before final evaluation.

- Browser smoke diagnosis: Chromium exhausted the 128-task cgroup limit, preventing Playwright from creating its screenshot writer thread. Browser containers now have a bounded 256-task limit; CLI/install containers retain 128, with the same non-root UID, CPU/memory limits, dropped capabilities, and offline network. Full stderr is retained in memory until exit, scrubbed, then saved.

- Infrastructure checks passed: real uv-build source installation recorded SOURCE_ORIGIN=file:///output/repo and executed offline; real Chromium fill/click changed the DOM to Hello, Codex and rendered/decode-checked MP4, square MP4 and GIF. These are infrastructure fixtures, excluded from benchmark success counts. Full-pipeline SIGALRM enforces the CLI deadline, with bounded container cleanup.

- Tuning showed schema drift and invented APIs despite readable JSON. Added local Outlines-constrained decoding (runtime Pydantic validation remains), preserved rejected structured candidates for repair, extracted actual README code blocks and two small source examples, and constrained extractive narration to observed quotes/IDs. This uses no remote service. Held-out source remains uninspected. Outlines MLX integration: https://github.com/dottxt-ai/outlines/blob/main/docs/features/models/mlxlm.md

- Cache audit fixed a stale-evidence hazard: a failed rerun with a changed source/code fingerprint could leave an older execution file beside the new state marker. Fingerprint changes now archive prior execution and artifacts before writing state; a regression test covers two failed reruns. Known configured API key values are also redacted in memory even without a recognizable token prefix.

- The constrained pilot returned a valid Python library example in the command field but not a shell executable. Added a deterministic Python-snippet adapter: parse only on host, then run each statement in CPython single/expression-display mode inside the sandbox. This produces real return values, never synthetic expected output. Canonical executed commands are recorded. REPL output lines are discarded when importing >>> examples.

### External-drive source builds and recorder boundaries

macOS copyfile creates AppleDouble `._` companions on exFAT. Typer's PDM backend attempted to read one and failed with EPERM. Fresh snapshots now remove AppleDouble metadata with dot_clean before any untrusted code starts; cleanup never runs concurrently with a target. A real PDM-backend source-install fixture on the external drive validates this path separately from benchmark results.

Trusted recorder Python starts with `-I` so a repository cannot shadow its standard-library imports. Recorder messages remain untrusted: times, indices, text, exit codes and browser filenames are bounded and validated. Host frame decoding rejects symlink directories/files, traversal, oversized files, unexpected formats and dimensions. Known host API values are scrubbed across recording chunks as well as ordinary logs. These tests address data crossing the container boundary; they do not imply kernel isolation is perfect.

A visibly labeled localhost HTTP input fixture is available for HTTP-client demonstrations while Docker networking remains disabled. The target client makes the actual request and produces the recorded response. The fixture is input data, never substituted library behavior. Literal output-assertion failures now report both the assertion and observed output for model repair, without automatically accepting a mismatch.

- Git projects now snapshot tracked source files only, with fsmonitor disabled during listing. Local dogfood trees contain large untracked footage, model caches and run data; these should not become repository input or enter the sandbox. Tracked working-tree content is hashed, and symlink parents and credential directories are excluded. This changes local input hygiene; the active tuning process already loaded the previous ingest implementation. Its public clones contained only tracked source. Held-out execution starts from the final committed implementation recorded by the freeze marker.
- After recorder hardening, an actual isolated Chromium run filled the local fixture and clicked Greet; captured DOM output contained Hello, Codex and passed bounded PNG decoding. Fixtures remain excluded from benchmark metrics.

- The complete tuning pass retains conservative failures: Black and Rich produced genuine functional output but failed literal assertions proposed by the local model, including strings absent from the visible output. Repair did not reliably fix these assertions. No hand-authored replacement plans or automatic acceptance of mismatches are used to inflate the benchmark.

- Final cache audit includes the local browser image ID, so rebuilding tooling invalidates cached execution. The active benchmark is forced and never reuses stages; this cache-only fix cannot change its execution behavior. A regression test verifies invalidation.

- Browser sanitization now derives JavaScript regexes from the same credential-pattern inventory as terminal redaction. This closes drift for JWTs and credential-bearing URLs without forwarding any host secret values. A real offline Chromium probe asserted both synthetic values and a password were replaced before screenshot persistence; the PNG was also visually inspected. The active forced tuning process had already imported its recorder; held-out execution uses the committed final sanitizer. None of the reviewed tuning outputs contained such credentials.
