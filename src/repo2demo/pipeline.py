from __future__ import annotations
import hashlib
import json
from pathlib import Path
import shutil
import time
from .compose import compose
from .execute import run_plan, SandboxError, IMAGE
from .ingest import ingest, snapshot
from .llm import LLM, PROMPTS
from .models import Plan, Narration, classify
from .narrate import narrate, verify_grounding
from .plan import make_plan
from .record import save_cast
from .security import DATA, check_disk, dump, host, scrub

def fingerprint(context: dict) -> str:
    code=hashlib.sha256()
    for path in sorted(Path(__file__).parent.rglob('*')):
        if path.suffix in {'.py','.txt'}:code.update(path.read_bytes())
    raw={'source':context['source'],'sha':context['sha'],'code':code.hexdigest(),'image':host(['docker','image','inspect',IMAGE,'--format','{{.Id}}'])}
    return hashlib.sha256(json.dumps(raw,sort_keys=True).encode()).hexdigest()

def run(source: str, out: Path, *, sha: str | None=None, force: bool=False, timeout: int=600, backend: str='local', llm: LLM | None=None) -> dict:
    check_disk();start=time.monotonic();out=out.expanduser().resolve();out.mkdir(parents=True,exist_ok=True)
    # Large intermediate state always resides on the external drive, even --out elsewhere.
    key=hashlib.sha256(str(out).encode()).hexdigest()[:16];work=DATA/'runs'/key
    work.mkdir(parents=True,exist_ok=True);attempts=[];stage='ingest';context={};run_id=''
    result={'source':source,'success':False,'attempts':0,'failure_category':None,'duration_seconds':0,'grounding':None,'artifacts':{}}
    llm=llm or LLM(backend)
    try:
        root,context=ingest(source,sha);result.update(sha=context['sha'],name=context['name'])
        run_id=fingerprint(context)
        cache=work/'cache.json'
        if not force and cache.exists():
            previous=json.loads(cache.read_text())
            if previous.get('fingerprint')==run_id and all(Path(v).is_file() for v in previous['result'].get('artifacts',{}).values() if isinstance(v,str)) and previous['result'].get('success'):
                return previous['result']|{'cached':True}
        dump(work/'ingest.json',context);print('INGEST '+context['name']+' @ '+context['sha'][:12],flush=True)
        state_path=work/'state.json'
        state=json.loads(state_path.read_text()) if state_path.exists() else {}
        reusable=not force and state.get('fingerprint')==run_id
        dump(state_path,{'fingerprint':run_id})
        previous_plan=None;error='';execution=None;plan=None
        deadline=time.monotonic()+timeout
        if reusable and (work/'execution.json').exists():
            execution=json.loads((work/'execution.json').read_text())
            attempts=json.loads((work/'attempts.json').read_text())
            final=next(x for x in reversed(attempts) if x.get('success'))
            plan=Plan.model_validate(final['plan'])
            folder=work/f"attempt-{final['attempt']}"/'sandbox'
            print('CACHE reused execution stage',flush=True)
        else:
            for attempt in range(1,4):
                check_disk();stage='plan';tick=time.monotonic();entry={'attempt':attempt,'stage':'plan'}
                try:
                    print(f'PLAN attempt {attempt}',flush=True)
                    plan=make_plan(llm,context,previous_plan,error)
                    previous_plan=plan.model_dump();entry['plan']=previous_plan
                    llm.release()
                    dump(work/f'plan-{attempt}.json',previous_plan)
                    if time.monotonic()>=deadline:raise TimeoutError('hard wall-clock timeout')
                    folder=work/f'attempt-{attempt}'/'sandbox'
                    # Replacing only project-owned snapshot; never reuse a failed mutable dependency tree.
                    if folder.exists():shutil.rmtree(folder)
                    snapshot(root,folder/'repo');stage='execute'
                    print(f'SANDBOX attempt {attempt}: non-root / 2 CPUs / 1536 MB / offline run',flush=True)
                    execution=run_plan(plan,folder,deadline)
                    entry.update(stage='run',success=True,duration_seconds=time.monotonic()-tick)
                    attempts.append(entry);dump(work/'attempts.json',attempts)
                    break
                except Exception as exc:
                    stage=exc.stage if isinstance(exc,SandboxError) else stage
                    error=scrub(str(exc));category=str(classify(error,stage))
                    entry.update(stage=stage,success=False,error=error,failure_category=category,duration_seconds=time.monotonic()-tick)
                    if isinstance(exc,SandboxError):dump(work/f'failed-events-{attempt}.json',exc.events)
                    attempts.append(entry);dump(work/'attempts.json',attempts)
                    print('ATTEMPT FAILED '+category+': '+error[-350:],flush=True)
                    if category in {'needs credentials/GPU','infrastructure unavailable','timeout'}:raise
                    if attempt==3:raise
        assert execution is not None and plan is not None
        stage='record';dump(work/'execution.json',execution)
        save_cast(work/'session.cast',execution['events'],context['name'])
        print('RECORD captured '+str(len(execution['evidence']))+' evidence lines',flush=True)
        stage='narrate'
        if reusable and (work/'narration.json').exists() and (work/'grounding.json').exists():
            narration=Narration.model_validate_json((work/'narration.json').read_text())
            grounding=json.loads((work/'grounding.json').read_text())
            if verify_grounding(narration,execution['evidence'],context['name'],context['source']):
                raise ValueError('Cached caption grounding rejected')
            print('CACHE reused narration stage',flush=True)
        else:
            narration,grounding=narrate(llm,context,execution['evidence'])
        dump(work/'narration.json',narration.model_dump());dump(work/'grounding.json',grounding)
        print('GROUNDING independent verifier accepted exact output citations',flush=True)
        llm.release()
        stage='compose';artifacts=compose(out,execution,narration,folder/'browser')
        result.update(success=True,grounding=grounding,artifacts=artifacts,plan=plan.model_dump(),evidence_dir=str(work))
        print('COMPOSE '+artifacts['video'],flush=True)
    except Exception as exc:
        result.update(failure_category=str(classify(str(exc),stage)),error=scrub(str(exc))[-6000:])
        print('FAILED '+str(result['failure_category'])+': '+result['error'][-400:],flush=True)
    result.update(attempts=len(attempts),attempt_log=attempts,duration_seconds=round(time.monotonic()-start,3),fingerprint=run_id)
    dump(out/'result.json',result);dump(work/'result.json',result)
    if result['success']:dump(work/'cache.json',{'fingerprint':run_id,'result':result})
    return result
