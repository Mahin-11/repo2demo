"""Render sanitized evidence at original timing; only held frames extend it."""
from __future__ import annotations
import math
from pathlib import Path
import subprocess
import textwrap
import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont
import pyte
from .models import Narration
from .security import check_disk, clean_env

FPS=12
FONT=next((str(p) for p in [Path('/System/Library/Fonts/Menlo.ttc'),Path('/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf')] if p.exists()),'DejaVuSansMono.ttf')

def font(size: int):return ImageFont.truetype(FONT,size)

def base(title: str, sub: str='') -> Image.Image:
    im=Image.new('RGB',(1920,1080),'#0b1220');d=ImageDraw.Draw(im)
    d.rectangle((0,0,1920,10),fill='#4bd9c5');d.text((70,45),'repo2demo  /  '+title,font=font(32),fill='#edf4fa')
    if sub:d.text((70,100),sub,font=font(22),fill='#a4b8c9')
    return im

def card(title: str, lines: list[str]) -> Image.Image:
    im=base('from source to observed output');d=ImageDraw.Draw(im)
    d.text((90,330),title[:50],font=font(62),fill='#4bd9c5')
    y=450
    for line in lines:
        for part in textwrap.wrap(line,100):
            d.text((90,y),part,font=font(27),fill='#edf4fa');y+=48
    return im

def write_video(path: Path, frames, size: tuple[int,int]=(1920,1080)) -> None:
    writer=imageio_ffmpeg.write_frames(str(path),size,fps=FPS,codec='libx264',pix_fmt_in='rgb24',pix_fmt_out='yuv420p',quality=7,macro_block_size=2,output_params=['-movflags','+faststart','-threads','2'])
    writer.send(None)
    try:
        for frame in frames:
            if frame.size!=size:frame=frame.resize(size,Image.Resampling.LANCZOS)
            writer.send(frame.tobytes())
    finally:writer.close()

def terminal_frames(events: list[dict], narration: Narration, lines: list[dict], browser_dir: Path):
    screen=pyte.Screen(100,30);stream=pyte.Stream(screen);position=0
    end=max((e['t'] for e in events),default=0);duration=max(end+8,12)
    cited={line['id']:line for line in lines}
    caps=sorted([(min(cited[x]['t'] for x in cap.line_ids),cap.text) for cap in narration.captions])
    last_browser=None
    for n in range(math.ceil(duration*FPS)):
        t=n/FPS
        while position<len(events) and events[position]['t']<=t:
            event=events[position]
            if event['kind'] in {'command','output'}:stream.feed(event['data'])
            if event['kind']=='frame':last_browser=browser_dir/event['file']
            position+=1
        im=base(narration.title,'Actual execution • original timing • sanitized output')
        d=ImageDraw.Draw(im)
        if last_browser and last_browser.is_file() and not last_browser.is_symlink():
            with Image.open(last_browser) as raw:
                view=raw.convert('RGB');view.thumbnail((1770,770));im.paste(view,(75,155))
            d.text((80,930),'Playwright capture: 2 fps • media hidden for secret safety',font=font(21),fill='#a4b8c9')
        else:
            d.rounded_rectangle((65,145,1855,920),radius=16,fill='#121e30')
            for row,text in enumerate(screen.display):
                d.text((85,162+row*24),text,font=font(23),fill='#d9e8f4')
        # Each extractive caption appears in order; the hold permits reading fast output.
        index=min(len(caps)-1,int(t/max(duration/len(caps),.1)))
        eligible=[x for x in caps if x[0]<=t]
        caption=eligible[min(index,len(eligible)-1)][1] if eligible else 'Waiting for recorded output…'
        for row,text in enumerate(textwrap.wrap(caption,106)[:2]):
            d.text((80,970+row*35),text,font=font(27),fill='#4bd9c5')
        if t>end:d.text((1250,1050),'Final frame held for readability',font=font(17),fill='#a4b8c9')
        yield im

def compose(out: Path, execution: dict, narration: Narration, browser_dir: Path) -> dict:
    check_disk();out.mkdir(parents=True,exist_ok=True)
    intro=card(narration.title,['A real run from a pinned source checkout.','Extractive captions cite captured output.'])
    outro=card(narration.title,[narration.outro,'Evidence, plan, attempts, and caption citations saved with this video.'])
    def frames():
        for _ in range(FPS*3):yield intro
        yield from terminal_frames(execution['events'],narration,execution['evidence'],browser_dir)
        for _ in range(FPS*3):yield outro
    write_video(out/'demo.mp4',frames())
    ffmpeg=imageio_ffmpeg.get_ffmpeg_exe()
    subprocess.run([ffmpeg,'-v','error','-y','-i',str(out/'demo.mp4'),'-vf','scale=1080:608,pad=1080:1080:0:236:color=0x0b1220','-c:v','libx264','-threads','2','-pix_fmt','yuv420p','-movflags','+faststart',str(out/'social.mp4')],env=clean_env(),check=True,timeout=180)
    subprocess.run([ffmpeg,'-v','error','-y','-ss','3','-i',str(out/'demo.mp4'),'-t','10','-vf','fps=8,scale=640:-1:flags=lanczos,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse','-loop','0',str(out/'demo.gif')],env=clean_env(),check=True,timeout=180)
    # Decode frames as an integrity check, not just a file-existence success test.
    subprocess.run([ffmpeg,'-v','error','-i',str(out/'demo.mp4'),'-f','null','-'],env=clean_env(),check=True,timeout=180)
    return {'video':str(out/'demo.mp4'),'social':str(out/'social.mp4'),'gif':str(out/'demo.gif'),'fps':FPS,'resolution':[1920,1080],'speed':1.0}
