from __future__ import annotations

import hashlib
import json
import shutil
import time
from pathlib import Path

from .commands import extract_python_source
from .compose import compose
from .diagnostics import failure_excerpt
from .execute import BROWSER_IMAGE, IMAGE, SandboxError, run_plan
from .ingest import ingest, remove_snapshot, snapshot
from .llm import LLM
from .models import Narration, Plan, classify
from .narrate import GroundingError, narrate, verify_grounding
from .plan import PlanError, make_plan
from .record import save_cast
from .repair import source_api_reference
from .security import DATA, check_disk, dump, host, scrub, wall_clock

PROTOCOL = "functional-execution-v2"


def fingerprint(context: dict, settings: dict | None = None) -> str:
    code = hashlib.sha256()
    for path in sorted(Path(__file__).parent.rglob("*")):
        if path.suffix in {".py", ".txt"}:
            code.update(path.read_bytes())
    try:
        browser_image = host(
            ["docker", "image", "inspect", BROWSER_IMAGE, "--format", "{{.Id}}"]
        )
    except RuntimeError:
        browser_image = None
    raw = {
        "browser_image": browser_image,
        "source": context["source"],
        "source_digest": context.get("source_digest"),
        "settings": settings,
        "sha": context["sha"],
        "code": code.hexdigest(),
        "image": _runtime_identity(),
    }
    return hashlib.sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest()


def _runtime_identity() -> str:
    try:
        return host(["docker", "image", "inspect", IMAGE, "--format", "{{.Id}}"])
    except RuntimeError as exc:
        raise RuntimeError(
            "infrastructure: trusted runtime unavailable; start Docker and run repo2demo setup"
        ) from exc


def archive_run(work: Path, out: Path) -> None:
    history = DATA / "history" / work.name / str(time.time_ns())
    history.parent.mkdir(parents=True, exist_ok=True)
    work.rename(history)
    dump(
        history / "archive.json",
        {
            "former_work_dir": str(work),
            "archive_dir": str(history),
            "former_out_dir": str(out),
        },
    )
    for name in ("result.json", "demo.mp4", "social.mp4", "demo.gif"):
        old = out / name
        if old.is_file() and not old.is_symlink():
            (history / "artifacts").mkdir(exist_ok=True)
            shutil.move(str(old), str(history / "artifacts" / name))


def _run(
    source: str,
    out: Path,
    *,
    sha: str | None = None,
    force: bool = False,
    timeout: int = 600,
    backend: str = "local",
    llm: LLM | None = None,
) -> dict:
    check_disk()
    start = time.monotonic()
    out = out.expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    # Large intermediate state always resides on the external drive, even --out elsewhere.
    key = hashlib.sha256(str(out).encode()).hexdigest()[:16]
    work = DATA / "runs" / key
    if work.exists() and (force or not (work / "execution.json").exists()):
        archive_run(work, out)
    work.mkdir(parents=True, exist_ok=True)
    attempts = []
    stage = "ingest"
    context = {}
    run_id = ""
    result = {
        "protocol": PROTOCOL,
        "evidence_dir": str(work),
        "source": source,
        "sha": sha,
        "checked_out_sha": None,
        "success": False,
        "attempts": 0,
        "failure_category": None,
        "duration_seconds": 0,
        "grounding": None,
        "artifacts": {},
    }
    llm = llm or LLM(backend)
    try:
        root, context = ingest(source, sha)
        result.update(
            sha=context["sha"], checked_out_sha=context["sha"], name=context["name"]
        )
        configuration = {
            "backend": backend,
            "model": llm.model,
            "backend_identity": llm.identity()
            if hasattr(llm, "identity")
            else {"backend": backend, "model": llm.model},
            "timeout": timeout,
            "keep_model_warm": llm.keep_warm,
            "local_decoding": "Outlines JSON schema"
            if backend == "local"
            else "provider JSON",
        }
        run_id = fingerprint(context, configuration)
        result["configuration"] = configuration
        cache = work / "cache.json"
        if not force and cache.exists():
            previous = json.loads(cache.read_text())
            if (
                previous.get("fingerprint") == run_id
                and all(
                    Path(v).is_file()
                    for v in previous["result"].get("artifacts", {}).values()
                    if isinstance(v, str)
                )
                and previous["result"].get("success")
            ):
                return previous["result"] | {"cached": True}
        print("INGEST " + context["name"] + " @ " + context["sha"][:12], flush=True)
        state_path = work / "state.json"
        state = json.loads(state_path.read_text()) if state_path.exists() else {}
        reusable = not force and state.get("fingerprint") == run_id
        if not reusable and (work / "execution.json").exists():
            archive_run(work, out)
            work.mkdir(parents=True, exist_ok=True)
        dump(work / "ingest.json", context)
        dump(state_path, {"fingerprint": run_id})
        previous_plan = None
        error = ""
        repair_references, repair_failures = [], []
        execution = None
        plan = None
        deadline = time.monotonic() + timeout
        llm.deadline = deadline
        if reusable and (work / "execution.json").exists():
            execution = json.loads((work / "execution.json").read_text())
            attempts = json.loads((work / "attempts.json").read_text())
            final = next(x for x in reversed(attempts) if x.get("success"))
            plan = Plan.model_validate(final["plan"])
            folder = work / f"attempt-{final['attempt']}" / "sandbox"
            print("CACHE reused execution stage", flush=True)
        else:
            for attempt in range(1, 4):
                check_disk()
                stage = "plan"
                tick = time.monotonic()
                entry = {"attempt": attempt, "stage": "plan"}
                try:
                    print(f"PLAN attempt {attempt}", flush=True)
                    plan = make_plan(llm, context, previous_plan, error)
                    previous_plan = plan.model_dump()
                    entry["plan"] = previous_plan
                    print(
                        "PLAN validated: " + plan.project_type + " / " + plan.story,
                        flush=True,
                    )
                    for demo in plan.demos:
                        source_code = extract_python_source(demo.command)
                        print(
                            "PLANNED PYTHON\n" + scrub(source_code)
                            if source_code is not None
                            else "PLANNED COMMAND " + scrub(demo.command),
                            flush=True,
                        )
                    llm.release()
                    dump(work / f"plan-{attempt}.json", previous_plan)
                    if time.monotonic() >= deadline:
                        raise TimeoutError("hard wall-clock timeout")
                    folder = work / f"attempt-{attempt}" / "sandbox"
                    # Replacing only project-owned snapshot; never reuse a failed mutable dependency tree.
                    if folder.exists():
                        remove_snapshot(folder)
                    snapshot(
                        root, folder / "repo", use_container=True, deadline=deadline
                    )
                    stage = "execute"
                    print(
                        f"SANDBOX attempt {attempt}: non-root / 2 CPUs / 1536 MB / offline run",
                        flush=True,
                    )
                    execution = run_plan(plan, folder, deadline)
                    dump(folder.parent / "execution.json", execution)
                    stage = "functional"
                    from .functionality import assess_functionality

                    functional = assess_functionality(llm, context, plan, execution)
                    execution["functional_check"] = functional
                    result["functional_check"] = functional
                    dump(folder.parent / "functional.json", functional)
                    entry.update(
                        stage="run",
                        success=True,
                        duration_seconds=time.monotonic() - tick,
                    )
                    attempts.append(entry)
                    dump(work / "attempts.json", attempts)
                    break
                except Exception as exc:
                    stage = exc.stage if isinstance(exc, SandboxError) else stage
                    if isinstance(exc, PlanError):
                        previous_plan = exc.candidate
                        entry["plan"] = exc.candidate
                    error = failure_excerpt(
                        str(exc), exc.events if isinstance(exc, SandboxError) else None
                    )
                    category = str(classify(error, stage))
                    current_error = error
                    if context:
                        reference = scrub(
                            source_api_reference(root, context, current_error)
                        )[:900]
                        if reference and reference not in repair_references:
                            repair_references = (repair_references + [reference])[-2:]
                    trail = "\n".join(repair_failures[-2:])[:200]
                    repair_failures.append(f"Attempt {attempt}: {current_error[:120]}")
                    history = (
                        "\n\nEarlier observed failures:\n" + trail if trail else ""
                    ) + (
                        "\n\nKnown source API references:\n"
                        + "\n\n".join(repair_references)
                        if repair_references
                        else ""
                    )
                    label = "Latest observed failure:\n"
                    error = scrub(
                        label
                        + current_error[: 2600 - len(label) - len(history)]
                        + history
                    )
                    entry.update(
                        stage=stage,
                        success=False,
                        error=error,
                        failure_category=category,
                        duration_seconds=time.monotonic() - tick,
                    )
                    if isinstance(exc, SandboxError):
                        dump(work / f"failed-events-{attempt}.json", exc.events)
                    if stage == "functional" and execution is not None:
                        dump(
                            work / f"failed-events-{attempt}.json", execution["events"]
                        )
                        if hasattr(exc, "report"):
                            entry["functional_check"] = exc.report
                            result["functional_check"] = exc.report
                            dump(folder.parent / "functional.json", exc.report)
                        observed = "\n".join(
                            row["text"] for row in execution["evidence"][-10:]
                        )
                        error += "\nActual observed output:\n" + observed
                        entry["error"] = scrub(error)
                    attempts.append(entry)
                    dump(work / "attempts.json", attempts)
                    print(
                        "ATTEMPT FAILED " + category + ": " + error[-350:], flush=True
                    )
                    if category in {
                        "needs credentials/GPU",
                        "needs input data",
                        "infrastructure unavailable",
                        "timeout",
                    }:
                        raise
                    if attempt == 3:
                        raise
        assert execution is not None and plan is not None
        stage = "record"
        dump(work / "execution.json", execution)
        save_cast(work / "session.cast", execution["events"], context["name"])
        print(
            "RECORD captured " + str(len(execution["evidence"])) + " evidence lines",
            flush=True,
        )
        for row in execution["evidence"][-8:]:
            print("OBSERVED " + row["id"] + " " + row["text"][:200], flush=True)
        stage = "narrate"
        if (
            reusable
            and (work / "narration.json").exists()
            and (work / "grounding.json").exists()
        ):
            narration = Narration.model_validate_json(
                (work / "narration.json").read_text()
            )
            grounding = json.loads((work / "grounding.json").read_text())
            if verify_grounding(
                narration, execution["evidence"], context["name"], context["source"]
            ):
                raise ValueError("Cached caption grounding rejected")
            print("CACHE reused narration stage", flush=True)
        else:
            narration, grounding = narrate(llm, context, execution["evidence"])
        dump(work / "narration.json", narration.model_dump())
        dump(work / "grounding.json", grounding)
        print(
            "GROUNDING independent verifier accepted exact output citations", flush=True
        )
        llm.release()
        stage = "compose"
        check_disk()
        artifacts = compose(out, execution, narration, folder / "browser")
        result.update(
            success=True,
            video_sha256=hashlib.sha256(
                Path(artifacts["video"]).read_bytes()
            ).hexdigest(),
            expected_checks=execution.get("expected_checks"),
            functional_check=execution.get("functional_check"),
            installed_commands=execution.get("installed_commands", []),
            source_provenance=execution.get("provenance_events", []),
            grounding=grounding,
            artifacts=artifacts,
            plan=plan.model_dump(),
            evidence_dir=str(work),
        )
        print("COMPOSE " + artifacts["video"], flush=True)
    except Exception as exc:
        if isinstance(exc, GroundingError):
            result["grounding"] = exc.report
            dump(work / "grounding.json", exc.report)
        result.update(
            failure_category=str(classify(str(exc), stage)),
            error=scrub(str(exc))[-6000:],
        )
        print(
            "FAILED " + str(result["failure_category"]) + ": " + result["error"][-400:],
            flush=True,
        )
    llm.release()
    result.update(
        attempts=len(attempts),
        attempt_log=attempts,
        duration_seconds=round(time.monotonic() - start, 3),
        fingerprint=run_id,
    )
    dump(out / "result.json", result)
    dump(work / "result.json", result)
    if result["success"]:
        dump(work / "cache.json", {"fingerprint": run_id, "result": result})
    return result


def run(
    source: str,
    out: Path,
    *,
    sha: str | None = None,
    force: bool = False,
    timeout: int = 600,
    backend: str = "local",
    llm: LLM | None = None,
) -> dict:
    started = time.monotonic()
    owned = llm is None
    backend_llm = llm or LLM(backend)
    try:
        with wall_clock(timeout):
            return _run(
                source,
                out,
                sha=sha,
                force=force,
                timeout=timeout,
                backend=backend,
                llm=backend_llm,
            )
    except Exception as exc:
        result = {
            "protocol": PROTOCOL,
            "source": source,
            "sha": sha,
            "checked_out_sha": None,
            "success": False,
            "attempts": 0,
            "attempt_log": [],
            "failure_category": str(classify(str(exc), "preflight")),
            "error": scrub(str(exc))[-6000:],
            "duration_seconds": round(time.monotonic() - started, 3),
            "grounding": None,
            "artifacts": {},
        }
        try:
            dump(out.expanduser().resolve() / "result.json", result)
        except OSError:
            result["result_persisted"] = False
        print(
            "FAILED " + result["failure_category"] + ": " + result["error"], flush=True
        )
        return result
    finally:
        if owned:
            backend_llm.release(force=True)
