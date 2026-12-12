import math

import pytest
from PIL import Image

from repo2demo.compose import browser_frame
from repo2demo.execute import validate_event
from repo2demo.record import scrub_events


def event(**kwargs):
    return {"kind": "output", "t": 1, "index": 0, "data": "ok"} | kwargs


@pytest.mark.parametrize(
    "changes",
    [
        {"t": math.nan},
        {"t": math.inf},
        {"t": -1},
        {"t": 99999},
        {"index": True},
        {"index": 999},
        {"data": {}},
        {"kind": "frame", "file": "../secret.png"},
        {"kind": "exit", "code": "0"},
    ],
)
def test_untrusted_recorder_protocol(changes):
    with pytest.raises(ValueError):
        validate_event(event(**changes), 2, browser=True, count=3)


def test_frame_kind_requires_browser():
    with pytest.raises(ValueError):
        validate_event(event(kind="frame", file="00000.png"), 2, browser=False, count=1)


def test_frame_reader_rejects_symlink_and_dimensions(tmp_path):
    folder = tmp_path / "browser"
    folder.mkdir()
    Image.new("RGB", (1600, 900)).save(folder / "00000.png")
    assert browser_frame(folder, "00000.png").size == (1600, 900)
    alias = tmp_path / "alias"
    alias.symlink_to(folder)
    with pytest.raises(ValueError):
        browser_frame(alias, "00000.png")
    with pytest.raises(ValueError):
        browser_frame(folder, "../00000.png")
    (folder / "00001.png").symlink_to(folder / "00000.png")
    with pytest.raises(ValueError):
        browser_frame(folder, "00001.png")
    Image.new("RGB", (10, 10)).save(folder / "00002.png")
    with pytest.raises(ValueError):
        browser_frame(folder, "00002.png")


def test_known_secret_across_chunks(monkeypatch):
    key = "fixture-" + "Y" * 30
    monkeypatch.setenv("OPENAI_API_KEY", key)
    safe = scrub_events([event(data=key[:15]), event(data=key[15:])])
    assert "".join(x["data"] for x in safe) == "[REDACTED]"
