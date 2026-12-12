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
for index,cmd in enumerate(commands):
 print(json.dumps({'kind':'command','t':time.monotonic()-start,'index':index,'data':'$ '+cmd+'\r\n'}),flush=True)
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

# DOM and media sanitization occurs before each frame is persisted. No raw browser
# video is ever written. The capture is explicitly labeled as sampled (2 fps).
WEB_RUNNER = r"""
import sys,json,time,subprocess,os,re
from pathlib import Path
from playwright.sync_api import sync_playwright
cfg=json.loads(sys.argv[1]);start=time.monotonic();server=subprocess.Popen(['/bin/sh','-c',cfg['server']],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
sanitize='() => {\n const patterns=[/gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-(?:proj-)?[A-Za-z0-9_-]{16,}|(?:AKIA|ASIA)[0-9A-Z]{16}|AIza[\\w-]{25,}|xox[baprs]-[\\w-]{12,}|hf_[A-Za-z0-9]{20,}/g,/(?:api[_-]?key|access[_-]?token|secret[_-]?key|password|authorization)\\s*[=:]\\s*["\']?(?:bearer\\s+)?[A-Za-z0-9_./+\\-=]{12,}/gi,/-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----[\\s\\S]*/g];\n const clean=s=>patterns.reduce((v,p)=>v.replace(p,\'[REDACTED]\'),s);\n const walk=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);let n;\n while(n=walk.nextNode())n.textContent=clean(n.textContent);\n document.querySelectorAll(\'input,textarea\').forEach(e=>{e.value=e.type===\'password\'?\'[REDACTED]\':clean(e.value)});\n document.querySelectorAll(\'*\').forEach(e=>{e.style.backgroundImage=\'none\';if([\'IMG\',\'SVG\',\'CANVAS\',\'VIDEO\',\'IFRAME\',\'OBJECT\',\'EMBED\'].includes(e.tagName))e.style.visibility=\'hidden\'});\n}'
with sync_playwright() as pw:
 browser=pw.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox','--disable-dev-shm-usage'])
 page=browser.new_page(viewport={'width':1600,'height':900})
 page.route('**/*',lambda route:route.continue_() if route.request.url.startswith('http://127.0.0.1:'+str(cfg['port'])+'/') or route.request.url.startswith('data:') else route.abort())
 url='http://127.0.0.1:'+str(cfg['port'])+cfg['path']
 for attempt in range(80):
  try:
   response=page.goto(url,timeout=2000)
   if response and response.status<400:break
  except Exception:time.sleep(.25)
 else:raise RuntimeError('Web server not ready')
 out=Path('/output/browser');out.mkdir(exist_ok=True)
 def frames(label,count=4):
  for j in range(count):
   page.evaluate(sanitize);t=time.monotonic()-start;name=str(len(list(out.glob('*.png')))).zfill(5)+'.png'
   page.screenshot(path=str(out/name))
   print(json.dumps({'kind':'frame','t':t,'index':0,'file':name,'data':label+': '+page.locator('body').inner_text()[:2000]}),flush=True)
   time.sleep(.5)
 frames('Page loaded')
 for item in cfg['interactions']:
  target=page.locator(item['selector']).first
  if item['action']=='fill':target.fill(item['value'],timeout=5000)
  elif item['action']=='press':target.press(item['value'],timeout=5000)
  else:target.click(timeout=5000)
  frames(item['action']+' '+item['selector'])
 browser.close()
print(json.dumps({'kind':'exit','t':time.monotonic()-start,'index':0,'code':0,'data':''}),flush=True)
"""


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
