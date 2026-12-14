"""Prepare actual decoded frames for agent review; never auto-assign an accuracy score."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import subprocess
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw

from repo2demo.compose import font
from repo2demo.pipeline import PROTOCOL
from repo2demo.security import DATA, dump

parser = argparse.ArgumentParser(
    description="Decode real benchmark video frames for manual review."
)
parser.add_argument("--suite", choices=["product", "baseline"], default="product")
args = parser.parse_args()
root = DATA / "product" if args.suite == "product" else DATA
protocol = PROTOCOL if args.suite == "product" else "observed-execution-v1"
out = root / "reviews"
out.mkdir(parents=True, exist_ok=True)
items = []
for result_path in sorted((root / "benchmark").glob("*/result.json")):
    result = json.loads(result_path.read_text())
    if not result.get("success") or result.get("protocol") != protocol:
        continue
    work = Path(result["evidence_dir"])
    execution = json.loads((work / "execution.json").read_text())
    narration = json.loads((work / "narration.json").read_text())
    times = [
        3 + min(x["t"] for x in execution["evidence"]) + 0.2,
        3 + max(x["t"] for x in execution["events"]) + 3,
    ]
    sheet = Image.new("RGB", (1920, 660), "#0b1220")
    draw = ImageDraw.Draw(sheet)
    draw.text(
        (20, 12),
        result["source"] + " @ " + result["sha"][:12],
        font=font(24),
        fill="white",
    )
    for index, t in enumerate(times):
        proc = subprocess.run(
            [
                imageio_ffmpeg.get_ffmpeg_exe(),
                "-v",
                "error",
                "-ss",
                str(t),
                "-i",
                result["artifacts"]["video"],
                "-frames:v",
                "1",
                "-vf",
                "scale=960:540",
                "-f",
                "image2pipe",
                "-vcodec",
                "png",
                "-",
            ],
            capture_output=True,
            check=True,
            timeout=60,
        )
        with Image.open(io.BytesIO(proc.stdout)) as frame:
            sheet.paste(frame.convert("RGB"), (index * 960, 55))
        draw.text(
            (index * 960 + 20, 610),
            f"Actual decoded frame at {t:.2f} seconds",
            font=font(22),
            fill="#4bd9c5",
        )
    target = out / (result_path.parent.name + ".png")
    sheet.save(target)
    items.append(
        {
            "protocol": result["protocol"],
            "repo": result["source"],
            "sha": result["sha"],
            "video_sha256": hashlib.sha256(
                Path(result["artifacts"]["video"]).read_bytes()
            ).hexdigest(),
            "evidence": execution["evidence"],
            "frames": times,
            "sheet": str(target),
            "captions": narration["captions"],
            "plan": result["plan"],
            "reviewed": False,
        }
    )
dump(out / "inventory.json", items)
print(
    json.dumps(
        [{"repo": item["repo"], "sheet": item["sheet"]} for item in items], indent=2
    )
)
