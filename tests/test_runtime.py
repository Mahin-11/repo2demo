import subprocess
import sys
import time

import pytest
from repo2demo.llm import LLM
from repo2demo.record import evidence


def test_local_inference_timeout_kills_worker(monkeypatch):
    import repo2demo.security as security

    monkeypatch.setattr(security, "check_disk", lambda: None)
    client = LLM()
    worker = subprocess.Popen(
        [sys.executable, "-c", "import time;time.sleep(5)"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    client.worker = worker
    client.deadline = time.monotonic() + 0.1
    with pytest.raises(TimeoutError):
        client._local("system", "user", 1)
    assert worker.poll() is not None


def test_chunked_lines_are_reconstructed():
    events = [
        {"kind": "output", "index": 0, "t": 1, "data": "hel"},
        {"kind": "output", "index": 0, "t": 2, "data": "lo\nnext"},
        {"kind": "exit", "index": 0, "t": 3, "data": ""},
    ]
    lines = evidence(events)
    assert [(x["text"], x["t"]) for x in lines] == [("hello", 2), ("next", 3)]
