"""Non-root resource-limited Docker execution; zero repository code on host."""
from __future__ import annotations
import json
import os
from pathlib import Path
import selectors
import shutil
import subprocess
import time
import uuid
from .models import Plan
from .record import TERMINAL_RUNNER, WEB_RUNNER, scrub_events, evidence
from .security import check_disk, clean_env, host, scrub

IMAGE = 'python:3.11.14-slim-bookworm@sha256:65a93d69fa75478d554f4ad27c85c1e69fa184956261b4301ebaf6dbb0a3543d'
BROWSER_IMAGE = 'repo2demo-tools:0.1'

def docker_args(name: str, folder: Path, network: bool, image: str = IMAGE) -> list[str]:
    return ['docker','run','--name',name,'--init','--user','1000:1000',
            '--cpus','2','--memory','1536m','--memory-swap','1536m','--pids-limit','128',
            '--cap-drop','ALL','--security-opt','no-new-privileges','--read-only',
            '--tmpfs','/tmp:rw,nosuid,nodev,size=134217728','--shm-size','128m',
            '--network','bridge' if network else 'none','--log-driver','none',
            '--env','HOME=/output/home','--env','PATH=/output/venv/bin:/usr/local/bin:/usr/bin:/bin',
            '--env','PIP_DISABLE_PIP_VERSION_CHECK=1','--env','PIP_NO_CACHE_DIR=1',
            '--env','TERM=xterm-256color','--env','COLUMNS=100','--env','LINES=30',
            '--workdir','/output/repo','--mount',f'type=bind,src={folder.resolve()},dst=/output',
            '--entrypoint','/usr/local/bin/python',image]

class SandboxError(RuntimeError):
    def __init__(self, message: str, stage: str, events: list[dict]) -> None:
        super().__init__(message);self.stage=stage;self.events=events

def capture(folder: Path, script: str, payload: object, *, network: bool, deadline: float, stage: str, image: str = IMAGE) -> list[dict]:
    check_disk()
    name='repo2demo-'+uuid.uuid4().hex[:12]
    cmd=docker_args(name,folder,network,image)+['-u','-c',script,json.dumps(payload)]
    process=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,env=clean_env())
    events=[];raw=bytearray();total=0;error='';sel=selectors.DefaultSelector()
    assert process.stdout is not None
    sel.register(process.stdout,selectors.EVENT_READ)
    try:
        while True:
            if time.monotonic()>=deadline:
                error='hard wall-clock timeout';break
            for key,_ in sel.select(.2):
                block=os.read(key.fileobj.fileno(),65536)
                if not block:
                    sel.unregister(key.fileobj);continue
                total+=len(block)
                if total>4_000_000:
                    error='output limit exceeded (4 MB)';break
                raw.extend(block)
                while b'\n' in raw:
                    row,_,rest=raw.partition(b'\n');raw=bytearray(rest)
                    try:events.append(json.loads(row))
                    except ValueError:error+=scrub(row.decode('utf-8','replace'))+'\n'
            if error:break
            if process.poll() is not None and not sel.get_map():break
        if error:
            host(['docker','rm','-f',name],timeout=15)
        try:code=process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill();code=process.wait()
        safe=scrub_events(events)
        if code or error:
            tail=''.join(e.get('data','') for e in safe)[-5000:]
            raise SandboxError(scrub(error+tail) or f'Container exited {code}',stage,safe)
        return safe
    finally:
        sel.close()
        try:host(['docker','rm','-f',name],timeout=15)
        except Exception:pass
        if process.poll() is None:process.kill();process.wait()

def run_plan(plan: Plan, folder: Path, deadline: float) -> dict:
    folder.mkdir(parents=True,exist_ok=True)
    (folder/'home').mkdir(exist_ok=True)
    # exFAT does not implement POSIX permissions; Docker Desktop exposes this mount writable.
    setup=['/usr/local/bin/python -m venv --system-site-packages /output/venv', *plan.install]
    installed=capture(folder,TERMINAL_RUNNER,setup,network=True,deadline=deadline,stage='install')
    ran=capture(folder,TERMINAL_RUNNER,[d.command for d in plan.demos],network=False,deadline=deadline,stage='run')
    lines=evidence(ran)
    for index,demo in enumerate(plan.demos):
        output='\n'.join(row['text'] for row in lines if row['command']==index)
        if not all(marker in output for marker in demo.success_contains):
            raise SandboxError('Expected output assertion missing for demo '+str(index)+': '+output[-2500:],'run',ran)
    if not lines:raise SandboxError('No visible output','run',ran)
    if plan.project_type=='web app':
        try:
            host(['docker','image','inspect',BROWSER_IMAGE])
        except Exception:
            from .security import DATA
            archive=DATA/'tooling-image.tar'
            if not archive.exists() or shutil.disk_usage('/').free<10_000_000_000:
                raise SandboxError('infrastructure: browser image requires at least 10 GB free before loading', 'run', ran)
            host(['docker','image','load','-i',str(archive)],timeout=max(1,deadline-time.monotonic()))
        web=capture(folder,WEB_RUNNER,plan.model_dump(),network=False,deadline=deadline,stage='run',image=BROWSER_IMAGE)
        # Offset browser recording beyond the smoke command; no time compression.
        offset=ran[-1]['t']+1 if ran else 0
        web=[event|{'t':event['t']+offset} for event in web]
        ran+=web;lines=evidence(ran)
    return {'install_events':installed,'events':ran,'evidence':lines,'network_during_run':'none',
            'limits':{'uid':1000,'cpus':2,'memory':'1536m','pids':128,'read_only_root':True},'image':IMAGE}
