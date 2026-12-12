"""Render sanitized evidence at original timing; only held frames extend it."""

from __future__ import annotations

import math
import re
import subprocess
import textwrap
from pathlib import Path

import imageio_ffmpeg
import pyte
from PIL import Image, ImageDraw, ImageFont

from .models import Narration
from .security import check_disk, clean_env

FPS = 12
FONT = next(
    (
        str(p)
        for p in [
            Path("/System/Library/Fonts/Menlo.ttc"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
        ]
        if p.exists()
    ),
    "DejaVuSansMono.ttf",
)


def font(size: int):
    return ImageFont.truetype(FONT, size)


def base(title: str, sub: str = "") -> Image.Image:
    im = Image.new("RGB", (1920, 1080), "#0b1220")
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, 1920, 10), fill="#4bd9c5")
    d.text((70, 45), "repo2demo  /  " + title, font=font(32), fill="#edf4fa")
    if sub:
        d.text((70, 100), sub, font=font(22), fill="#a4b8c9")
    return im


def card(title: str, lines: list[str]) -> Image.Image:
    im = base("from source to observed output")
    d = ImageDraw.Draw(im)
    d.text((90, 330), title[:50], font=font(62), fill="#4bd9c5")
    y = 450
    for line in lines:
        for part in textwrap.wrap(line, 100):
            d.text((90, y), part, font=font(27), fill="#edf4fa")
            y += 48
    return im


def write_video(path: Path, frames, size: tuple[int, int] = (1920, 1080)) -> None:
    writer = imageio_ffmpeg.write_frames(
        str(path),
        size,
        fps=FPS,
        codec="libx264",
        pix_fmt_in="rgb24",
        pix_fmt_out="yuv420p",
        quality=7,
        macro_block_size=2,
        output_params=["-movflags", "+faststart", "-threads", "2"],
    )
    writer.send(None)
    try:
        for frame in frames:
            if frame.size != size:
                frame = frame.resize(size, Image.Resampling.LANCZOS)
            writer.send(frame.tobytes())
    finally:
        writer.close()


COLORS = {
    "black": "#000000",
    "red": "#cd3131",
    "green": "#0dbc79",
    "brown": "#e5e510",
    "blue": "#2472c8",
    "magenta": "#bc3fbc",
    "cyan": "#11a8cd",
    "white": "#e5e5e5",
    "brightblack": "#666666",
    "brightred": "#f14c4c",
    "brightgreen": "#23d18b",
    "brightyellow": "#f5f543",
    "brightblue": "#3b8eea",
    "brightmagenta": "#d670d6",
    "brightcyan": "#29b8db",
    "brightwhite": "#ffffff",
}


def terminal_color(value, default):
    if value == "default":
        return default
    if value in COLORS:
        return COLORS[value]
    if len(value) == 6 and all(x in "0123456789abcdefABCDEF" for x in value):
        return "#" + value
    return default


def browser_frame(directory: Path, name: str) -> Image.Image:
    """Decode only bounded PNGs in the stopped container's exact output folder."""
    if not re.fullmatch(r"[0-9]{5}\.png", name) or directory.is_symlink():
        raise ValueError("Unsafe browser frame path")
    path = directory / name
    if (
        path.is_symlink()
        or not path.is_file()
        or path.resolve().parent != directory.resolve()
    ):
        raise ValueError("Unsafe browser frame path")
    if path.stat().st_size > 10_000_000:
        raise ValueError("Browser frame exceeds size limit")
    with Image.open(path) as raw:
        if raw.format != "PNG" or raw.size != (1600, 900):
            raise ValueError("Unexpected browser frame format or dimensions")
        return raw.convert("RGB")


def caption_at(
    t: float, duration: float, caps: list[tuple[float, str]], visible: str | None = None
) -> str:
    eligible = [
        item
        for item in caps
        if item[0] <= t and (visible is None or item[1] in visible)
    ]
    if not eligible:
        return (
            "Waiting for recorded output…"
            if visible is None
            else "Recorded browser state; citations saved with the video"
        )
    index = min(len(caps) - 1, int(t / max(duration / len(caps), 0.1)))
    return eligible[min(index, len(eligible) - 1)][1]


def terminal_frames(
    events: list[dict],
    narration: Narration,
    lines: list[dict],
    browser_dir: Path,
    prediction_warning: bool = False,
):
    screen = pyte.Screen(100, 30)
    stream = pyte.Stream(screen)
    position = 0
    end = max((e["t"] for e in events), default=0)
    duration = max(end + 8, 12)
    cited = {line["id"]: line for line in lines}
    caps = sorted(
        [
            (min(cited[x]["t"] for x in cap.line_ids), cap.text)
            for cap in narration.captions
        ]
    )
    last_browser = None
    last_browser_text = None
    canvas = None
    mono = font(23)
    width = mono.getlength("M")
    for n in range(math.ceil(duration * FPS)):
        t = n / FPS
        changed = canvas is None
        while position < len(events) and events[position]["t"] <= t:
            event = events[position]
            if event["kind"] in {"command", "output"}:
                stream.feed(event["data"])
                changed = True
            if event["kind"] == "frame":
                last_browser = event["file"]
                last_browser_text = event["data"]
                changed = True
            position += 1
        if changed:
            canvas = base(
                narration.title,
                "Recorded execution • original timing • sanitized output"
                + (
                    " • Plan prediction differed; actual output shown"
                    if prediction_warning
                    else ""
                ),
            )
            draw = ImageDraw.Draw(canvas)
            if last_browser:
                view = browser_frame(browser_dir, last_browser)
                view.thumbnail((1770, 770))
                canvas.paste(view, (75, 155))
                draw.text(
                    (80, 930),
                    "Playwright samples: up to 2 fps • media hidden for secret safety",
                    font=font(21),
                    fill="#a4b8c9",
                )
            else:
                draw.rounded_rectangle((65, 145, 1855, 920), radius=16, fill="#121e30")
                for row in range(screen.lines):
                    for column in range(screen.columns):
                        cell = screen.buffer[row][column]
                        if not cell.data:
                            continue
                        fg = terminal_color(cell.fg, "#d9e8f4")
                        bg = terminal_color(cell.bg, "#121e30")
                        if cell.reverse:
                            fg, bg = bg, fg
                        x = 85 + column * width
                        y = 162 + row * 24
                        if bg != "#121e30":
                            draw.rectangle((x, y, x + width, y + 24), fill=bg)
                        if cell.data != " ":
                            draw.text(
                                (x, y),
                                cell.data,
                                font=mono,
                                fill=fg,
                                stroke_width=1 if cell.bold else 0,
                            )
        im = canvas.copy()
        d = ImageDraw.Draw(im)
        caption = caption_at(t, duration, caps, last_browser_text)
        for row, text in enumerate(textwrap.wrap(caption, 106)[:2]):
            d.text((80, 970 + row * 35), text, font=font(27), fill="#4bd9c5")
        if t > end:
            d.text(
                (1250, 1050),
                "Final frame held for readability",
                font=font(17),
                fill="#a4b8c9",
            )
        yield im


def compose(
    out: Path, execution: dict, narration: Narration, browser_dir: Path
) -> dict:
    check_disk()
    out.mkdir(parents=True, exist_ok=True)
    prediction_warning = not execution.get("expected_checks", {}).get(
        "all_matched", True
    )
    intro = card(
        narration.title,
        [
            "Real execution inside a restricted Docker container.",
            "Extractive captions cite captured output.",
            *(
                ["Plan prediction differed; this video shows observed output."]
                if prediction_warning
                else []
            ),
        ],
    )
    outro = card(
        narration.title,
        [
            narration.outro,
            "Evidence, plan, attempts, and caption citations saved with this video.",
        ],
    )

    def frames():
        for _ in range(FPS * 3):
            yield intro
        yield from terminal_frames(
            execution["events"],
            narration,
            execution["evidence"],
            browser_dir,
            prediction_warning=prediction_warning,
        )
        for _ in range(FPS * 3):
            yield outro

    write_video(out / "demo.mp4", frames())
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-y",
            "-i",
            str(out / "demo.mp4"),
            "-vf",
            "scale=1080:608,pad=1080:1080:0:236:color=0x0b1220",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(out / "social.mp4"),
        ],
        env=clean_env(),
        check=True,
        timeout=180,
    )
    gif_start = 3 + max(
        0, max((event["t"] for event in execution["events"]), default=0) - 7
    )
    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-y",
            "-ss",
            str(gif_start),
            "-i",
            str(out / "demo.mp4"),
            "-t",
            "10",
            "-vf",
            "fps=8,scale=640:-1:flags=lanczos,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse",
            "-loop",
            "0",
            str(out / "demo.gif"),
        ],
        env=clean_env(),
        check=True,
        timeout=180,
    )
    # Decode frames as an integrity check, not just a file-existence success test.
    subprocess.run(
        [ffmpeg, "-v", "error", "-i", str(out / "demo.mp4"), "-f", "null", "-"],
        env=clean_env(),
        check=True,
        timeout=180,
    )
    return {
        "video": str(out / "demo.mp4"),
        "social": str(out / "social.mp4"),
        "gif": str(out / "demo.gif"),
        "gif_start_seconds": gif_start,
        "gif_excerpt_seconds": 10,
        "fps": FPS,
        "resolution": [1920, 1080],
        "speed": 1.0,
    }
