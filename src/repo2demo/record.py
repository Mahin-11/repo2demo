"""Trusted recorders. Untrusted programs run exclusively inside Docker."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .security import ANSI_OSC, PATTERNS, scrub

# Runs under the restricted container user; the host captures its stdout in RAM.
TERMINAL_RUNNER = r"""
import os,sys,time,json,pty,select,subprocess,fcntl,termios,struct,codecs
cfg=json.loads(sys.argv[1]);commands=cfg['commands'] if isinstance(cfg,dict) else cfg;start=time.monotonic()
if isinstance(cfg,dict) and cfg.get('http_fixture'):
 from http.server import BaseHTTPRequestHandler,HTTPServer
 from threading import Thread
 class Fixture(BaseHTTPRequestHandler):
  def log_message(self,*args):pass
  def do_GET(self):
   body=json.dumps({'fixture':True,'message':'hello','path':self.path}).encode()
   self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
 server=HTTPServer(('127.0.0.1',8765),Fixture);Thread(target=server.serve_forever,daemon=True).start()
 print(json.dumps({'kind':'output','t':time.monotonic()-start,'index':0,'data':'[repo2demo local HTTP input fixture: 127.0.0.1:8765]\r\n'}),flush=True)
displays=cfg.get('display_commands',[]) if isinstance(cfg,dict) else []
for index,cmd in enumerate(commands):
 display=displays[index] if index<len(displays) else None
 display_cmd=display if isinstance(display,str) and len(display)<=6000 else '$ '+cmd
 display_cmd=display_cmd.replace('\r\n','\n').replace('\n','\r\n')
 print(json.dumps({'kind':'command','t':time.monotonic()-start,'index':index,'data':display_cmd+'\r\n'}),flush=True)
 master,slave=pty.openpty();fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack('HHHH',30,100,0,0))
 child=subprocess.Popen(['/bin/sh','-c',cmd],stdin=subprocess.DEVNULL,stdout=slave,stderr=slave,start_new_session=True)
 os.close(slave);decoder=codecs.getincrementaldecoder('utf-8')('replace')
 while True:
  ready,_,_=select.select([master],[],[],0.1)
  if ready:
   try:data=os.read(master,4096)
   except OSError:break
   if not data:break
   print(json.dumps({'kind':'output','t':time.monotonic()-start,'index':index,'data':decoder.decode(data)}),flush=True)
  elif child.poll() is not None:break
 os.close(master);code=child.wait()
 print(json.dumps({'kind':'exit','t':time.monotonic()-start,'index':index,'code':code,'data':''}),flush=True)
 if code:sys.exit(code)
"""

# One credential pattern inventory for browser pixels and terminal text. No host
# secret values are embedded or forwarded to the container.
DOM_SANITIZER = r"""() => {
 const patterns=__PATTERNS__.map(source=>new RegExp(source,'gi'));
 const clean=s=>patterns.reduce((v,p)=>v.replace(p,'[REDACTED]'),s);
 const walk=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);let n;
 while(n=walk.nextNode())n.textContent=clean(n.textContent);
 document.querySelectorAll('input,textarea').forEach(e=>{e.value=e.type==='password'?'[REDACTED]':clean(e.value)});
 document.querySelectorAll('*').forEach(e=>{e.style.backgroundImage='none';if(['IMG','SVG','CANVAS','VIDEO','IFRAME','OBJECT','EMBED'].includes(e.tagName))e.style.visibility='hidden'});
}""".replace(
    "__PATTERNS__",
    json.dumps([pattern.pattern.replace("(?i)", "") for pattern in PATTERNS]),
)

# DOM and media sanitization occurs before each frame is persisted. No raw browser
# video is ever written. The capture is explicitly labeled as sampled (2 fps).
WEB_RUNNER = r"""
import sys,json,time,subprocess,os,re,signal
from collections import deque
from threading import Thread
from pathlib import Path
from playwright.sync_api import sync_playwright
cfg=json.loads(sys.argv[1]);start=time.monotonic()
server=subprocess.Popen(['/bin/sh','-c',cfg['server']],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,start_new_session=True)
server_tail=deque(maxlen=16)
def read_server_output():
 try:
  while True:
   block=os.read(server.stdout.fileno(),4096)
   if not block:break
   server_tail.append(block)
 except (OSError,ValueError):pass
reader=Thread(target=read_server_output,daemon=True);reader.start()
def server_exited():
 status=server.poll()
 if status is not None:
  reader.join(timeout=.2)
  raise RuntimeError('Web server exited before recording completed (status '+str(status)+')')
sanitize=__DOM_SANITIZER_LITERAL__
try:
 with sync_playwright() as pw:
  browser=pw.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox','--disable-dev-shm-usage'])
  page=browser.new_page(viewport={'width':1600,'height':900})
  page.route('**/*',lambda route:route.continue_() if route.request.url.startswith('http://127.0.0.1:'+str(cfg['port'])+'/') or route.request.url.startswith('data:') else route.abort())
  url='http://127.0.0.1:'+str(cfg['port'])+cfg['path'];startup_deadline=time.monotonic()+60
  while time.monotonic()<startup_deadline:
   server_exited()
   try:
    response=page.goto(url,timeout=1500)
    if response and response.status<400:break
   except Exception:pass
   time.sleep(.2)
  else:raise RuntimeError('Web server not ready within 60 seconds')
  out=Path('/output/browser');out.mkdir(exist_ok=True)
  def frames(label,count=4):
   for j in range(count):
    server_exited();page.evaluate(sanitize);t=time.monotonic()-start;name=str(len(list(out.glob('*.png')))).zfill(5)+'.png'
    page.screenshot(path=str(out/name))
    print(json.dumps({'kind':'frame','t':t,'index':0,'file':name,'data':label+': '+page.locator('body').inner_text()[:2000]}),flush=True)
    time.sleep(.5)
  frames('Page loaded')
  for item in cfg['interactions']:
   server_exited();target=page.locator(item['selector']).first
   if item['action']=='fill':target.fill(item['value'],timeout=5000)
   elif item['action']=='press':target.press(item['value'],timeout=5000)
   else:target.click(timeout=5000)
   frames(item['action']+' '+item['selector'])
  browser.close()
except Exception as exc:
 tail=b''.join(server_tail).decode('utf-8','replace')[-16000:]
 print(json.dumps({'kind':'output','t':time.monotonic()-start,'index':0,'data':'Web recording failed: '+str(exc)+'\nServer output (bounded tail):\n'+tail}),flush=True)
 raise
finally:
 if server.poll() is None:
  try:os.killpg(server.pid,signal.SIGTERM)
  except ProcessLookupError:pass
  try:server.wait(timeout=2)
  except subprocess.TimeoutExpired:
   try:os.killpg(server.pid,signal.SIGKILL)
   except ProcessLookupError:pass
   server.wait(timeout=2)
 reader.join(timeout=.2)
 server.stdout.close()
print(json.dumps({'kind':'exit','t':time.monotonic()-start,'index':0,'code':0,'data':''}),flush=True)
""".replace("__DOM_SANITIZER_LITERAL__", repr(DOM_SANITIZER))


def scrub_events(events: list[dict]) -> list[dict]:
    """Redact credentials even when a token spans PTY chunks, without retiming."""
    text = "".join(e.get("data", "") for e in events)
    known = [
        re.compile(re.escape(value))
        for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY")
        if (value := os.environ.get(name)) and len(value) >= 8
    ]
    spans = sorted(
        [
            (m.start(), m.end())
            for p in [*PATTERNS, ANSI_OSC, *known]
            for m in p.finditer(text)
        ]
    )
    ranges: list[list[int]] = []
    for a, b in spans:
        if ranges and a <= ranges[-1][1]:
            ranges[-1][1] = max(b, ranges[-1][1])
        else:
            ranges.append([a, b])
    result = []
    offset = 0
    for event in events:
        raw = event.get("data", "")
        end = offset + len(raw)
        parts = []
        cursor = offset
        for a, b in ranges:
            if b <= offset or a >= end:
                continue
            parts.append(text[cursor : max(cursor, a)])
            if offset <= a < end:
                parts.append("[REDACTED]")
            cursor = max(cursor, min(b, end))
        parts.append(text[cursor:end])
        result.append(event | {"data": "".join(parts)})
        offset = end
    return result


def evidence(events: list[dict]) -> list[dict]:
    """Stable line IDs retain exact visible output and source timestamps."""
    lines = []
    pending = {}

    def add(text, event):
        text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
        if text.strip():
            lines.append(
                {
                    "id": f"L{len(lines) + 1:04}",
                    "t": event["t"],
                    "command": event["index"],
                    "text": scrub(text),
                    "kind": event["kind"],
                }
            )

    for event in events:
        kind = event["kind"]
        index = event["index"]
        if kind == "frame":
            for row in event["data"].splitlines():
                add(row, event)
        elif kind == "output":
            raw = pending.get(index, "") + event["data"]
            rows = raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
            pending[index] = rows.pop()
            for row in rows:
                add(row, event)
        elif kind == "exit" and pending.get(index):
            add(pending.pop(index), event | {"kind": "output"})
    for index, text in pending.items():
        add(text, {"kind": "output", "t": events[-1]["t"], "index": index})
    return lines


def save_cast(path: Path, events: list[dict], title: str) -> None:
    header = {
        "version": 2,
        "width": 100,
        "height": 30,
        "timestamp": 0,
        "title": title,
        "env": {"TERM": "xterm-256color", "SHELL": "/bin/sh"},
    }
    rows = [json.dumps(header)]
    rows += [
        json.dumps([round(e["t"], 4), "o", e["data"]])
        for e in events
        if e["kind"] in {"command", "output"}
    ]
    path.write_text("\n".join(rows) + "\n")
