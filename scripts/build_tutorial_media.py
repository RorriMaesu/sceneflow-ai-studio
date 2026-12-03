"""Draw and encode the original, redistributable After Hours practice film.

Developer tool. Requires Pillow, numpy and an FFmpeg executable passed on the
command line. All staging is adjacent to the requested destination.
"""
import argparse
from functools import lru_cache
import math
from pathlib import Path
import subprocess
import tempfile

import numpy as np
from PIL import Image, ImageDraw, ImageFont

W, H, FPS = 768, 432, 24
S = 2
NAVY, INK, BRASS, LAMP = "#15263e", "#26374c", "#cc925c", "#ffe0a1"


class Pen:
    def __init__(self, image):
        self.d = ImageDraw.Draw(image)

    def poly(self, points, color):
        self.d.polygon([(round(x*S),round(y*S)) for x,y in points],fill=color)

    def rect(self, x, y, w, h, color, radius=0):
        if w <= 0 or h <= 0:
            return
        self.d.rounded_rectangle(tuple(round(v*S) for v in (x,y,x+w,y+h)),radius=int(radius*S),fill=color)

    def ring(self, x, y, r, color):
        self.d.ellipse(tuple(round(v*S) for v in (x-r,y-r,x+r,y+r)),fill=color)

    def line(self, pts, color, width=1):
        self.d.line([(round(x*S),round(y*S)) for x,y in pts],fill=color,width=max(1,round(width*S)))

    def label(self, x, y, text, size, color, anchor="mm"):
        self.d.text((round(x*S),round(y*S)),text,font=font(size),fill=color,anchor=anchor)


@lru_cache
def font(size):
    for name in ("arialbd.ttf","DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name,size*2)
        except OSError:
            pass
    return ImageFont.load_default()


def sky():
    colors=np.array([[25,39,77],[83,88,132],[208,151,134],[238,183,137]])
    axes=np.linspace(0,1,H*S)
    rgb=np.stack([np.interp(axes,[0,.36,.66,1],colors[:,i]) for i in range(3)],axis=1)
    noise=np.random.default_rng(74).normal(0,1.4,(H*S,W*S,1))
    pic=Image.fromarray(np.uint8(np.clip(rgb[:,None,:]+noise,0,255)))
    p=Pen(pic)
    rng=np.random.default_rng(42)
    for x,y in zip(rng.integers(0,W,110),rng.integers(4,122,110)):
        p.ring(x,y,.45 if y>50 else .7,"#ccc5bc")
    p.ring(571,69,26,"#fbd4a3")
    p.poly([(0,221),(61,169),(94,183),(168,141),(204,167),(290,151),(334,178),(420,127),(457,151),(507,122),(569,169),(608,143),(702,179),(768,152),(768,260),(0,260)],"#76758a")
    for depth,(base,color,window) in enumerate([(230,"#58617a","#c3a292"),(265,"#424e68","#d4ab87")]):
        x=-4
        while x<W:
            w=int(rng.integers(14,44)); h=int(rng.integers(18,71))
            p.rect(x,base-h,w,h,color)
            if rng.random()>.65:
                p.rect(x+3,base-h-7,w*.5,7,color)
            for xx in range(x+3,x+w-2,7):
                for yy in range(base-h+4,base-2,9):
                    if rng.random()>.75:p.rect(xx,yy,2,3,window)
            x+=w+int(rng.integers(2,7))
    return pic


def clock_face(p,x,y,r,sec,detail=False):
    for scale,color in [(1.06,INK),(1.0,BRASS),(.96,"#41434b"),(.91,"#eee2c1")]:
        p.ring(x,y,r*scale,color)
    def polar(a, distance):
        a=math.radians(a-90)
        return (x+distance*math.cos(a),y+distance*math.sin(a))
    for n in range(60 if detail else 12):
        a=n*(6 if detail else 30)
        big=n%5==0 if detail else True
        p.line([polar(a,r*(.73 if big else .81)),polar(a,r*.86)],INK, max(.65,r*(.027 if big else .009)))
    if detail:
        p.label(x,y+r*.43,"MERIDIAN",max(7,int(r*.12)),INK)
    for a,length,width,color in [(359.9,r*.44,r*.07,INK),(359.4,r*.69,r*.046,INK),(sec*6,r*.75,r*.019,"#b8543c")]:
        p.line([polar(a,-r*.12),polar(a,length)],color,width)
    p.ring(x,y,max(1.2,r*.052),BRASS)


@lru_cache
def background():
    im=sky();p=Pen(im)
    p.rect(0,269,W,82,"#52586c")
    p.poly([(0,248),(768,266),(768,280),(0,267)],"#ab8d83")
    p.rect(0,288,W,64,"#444a60")
    for x in range(-15,800,37):p.line([(x,289),(x+24,307)],"#b9a499",1)
    for x in [-5,209,423,637,851]:
        p.rect(x,143,7,132,"#37455e")
        p.poly([(x-4,137),(x+2,129),(x+92,141),(x+70,148),(x+7,143)],"#394861")
        p.rect(x+22,143,48,2,LAMP)
    # Departures hall, spanning trusses and a big enamel sign under its canopy.
    p.poly([(-20,73),(256,94),(397,139),(394,147),(252,111),(-20,91)],"#273a50")
    for n in range(6):
        x=-4+n*45
        p.line([(x,85+x*.085),(x+14,111+x*.09),(x+39,90+x*.09)],"#536071",3)
    p.poly([(-20,111),(249,132),(385,161),(385,167),(-20,124)],"#444d5c")
    for x in [35,173,286]:
        y=123+x*.083
        p.rect(x,y,7,143,"#333e50")
        p.line([(x+5,y+21),(x+36,y+2)],"#333e50",4)
        p.rect(x+16,y+4,32,2,LAMP)
    p.rect(61,118,112,23,"#263747",2)
    p.label(117,130,"M E R I D I A N",9,"#f1d6ad")
    for x in range(0,800,51):
        p.line([(x,275),(x+2,284)],"#d9b388",2)
    return im


def train(p,x,y):
    # Long body and two bogies, with a sloped driver's cab at the right.
    body="#498b91"
    for a in (46,71,218,243,399,426):
        p.ring(x+a,y+87,10,INK);p.ring(x+a,y+87,5,"#6a7179")
    p.rect(x-95,y+80,558,8,"#2b3746")
    p.poly([(x-95,y),(x+390,y),(x+419,y+7),(x+450,y+35),(x+467,y+62),(x+469,y+74),(x+458,y+84),(x-95,y+84)],body)
    p.poly([(x-90,y-1),(x+390,y-1),(x+419,y+6),(x+428,y+14),(x-90,y+11)],"#bad1bc")
    p.rect(x-90,y+57,523,7,"#e5c091")
    p.poly([(x+432,y+57),(x+463,y+55),(x+467,y+62),(x+432,y+64)],"#e5c091")
    p.poly([(x+394,y+12),(x+418,y+14),(x+444,y+40),(x+403,y+39)],"#1b3546")
    p.poly([(x+417,y+15),(x+439,y+36),(x+432,y+36),(x+410,y+14)],"#658995")
    p.rect(x+450,y+49,10,5,"#fff0b6",2)
    p.rect(x-80,y+13,465,40,"#284b58",2)
    for n,off in enumerate([-74,-42,-10,22,101,134,167,201,279,312,346]):
        p.rect(x+off,y+17,26,28,"#f0c894",3)
        p.poly([(x+off+3,y+18),(x+off+10,y+18),(x+off+25,y+36),(x+off+25,y+42)],"#ffe0b2")
        if n%3!=1:
            p.ring(x+off+12,y+35,4,"#80776e")
            p.rect(x+off+6,y+39,13,7,"#80776e",3)
    for off in (56,237):
        p.rect(x+off,y+14,34,66,"#467680",2)
        for k in (3,18):p.rect(x+off+k,y+18,12,27,"#d1b996",2)
        p.line([(x+off+17,y+15),(x+off+17,y+79)],"#335563",1)
    p.label(x+370,y+71,"M • 04",6,"#e1d4b4")


def draw_arrival(t,close):
    pic=background().copy();p=Pen(pic)
    # Ease the arrival as the platform nears, without dropping moving frames.
    progress=1-(1-min(t/4.55,1))**1.6
    x=-173+335*progress
    train(p,x,197)
    p.poly([(0,302),(768,288),(768,432),(0,432)],"#303d50")
    p.poly([(0,307),(768,292),(768,299),(0,315)],"#d5a865")
    p.poly([(0,318),(768,301),(768,307),(0,329)],"#74777d")
    for dx in range(-82,920,100):
        p.line([(dx+59,303),(dx-27,432)],"#546072",1)
    p.poly([(0,385),(768,332),(768,339),(0,397)],"#253447")
    for x in (25,733):
        p.rect(x,100,8,234,"#2b384b");p.rect(x+2,101,2,225,"#566075")
    p.rect(18,89,23,15,"#27384c",3);p.rect(21,92,18,6,LAMP,2)
    p.rect(710,101,47,28,"#253447",3);p.label(733,115,"04",16,LAMP)
    if close:
        left=177+22*progress;top=105
        pic=pic.crop(tuple(round(v*S) for v in (left,top,left+475,top+475*H/W)))
    return pic.resize((W,H),Image.Resampling.LANCZOS)


def draw_clock(t):
    pic=sky();p=Pen(pic)
    # The last car glides behind the clock; the practice cut can leave early.
    train(p,95+120*t,196)
    p.poly([(0,281),(768,268),(768,432),(0,432)],"#374555")
    for x in range(-400,1200,104):p.line([(x+60,278),(x-95,432)],"#5e6573",1)
    p.poly([(0,0),(768,0),(768,41),(0,115)],"#233444")
    for x in range(10,800,95):
        p.line([(x,0),(x+27,65-x*.04),(x+79,0)],"#415166",6)
    p.line([(447,0),(447,102)],INK,8);p.line([(570,0),(570,102)],INK,8)
    p.rect(385,67,249,18,INK,5);p.rect(390,70,239,4,BRASS,2)
    clock_face(p,510,193,112,56.04+t,True)
    p.rect(32,92,138,42,INK,3);p.label(101,113,"PLATFORM 04",14,LAMP)
    # The active indicator supplies a visible punctual beat on the last second.
    p.rect(423,329,174,34,INK,3)
    p.ring(439,346,3,("#e6c887" if t>.55 else "#9a9b84"))
    p.label(516,346,"NIGHT SERVICE",12,LAMP)
    return pic.resize((W,H),Image.Resampling.LANCZOS)


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("ffmpeg",type=Path); cli.add_argument("destination",type=Path)
    args=cli.parse_args(); out=args.destination.resolve()
    out.mkdir(parents=True,exist_ok=True)
    ff=str(args.ffmpeg)
    with tempfile.TemporaryDirectory(dir=out.parent,prefix="tutorial-art-") as folder:
        staged=Path(folder)
        for key in ("arrival-wide","arrival-close","clock"):
            target=staged/(key+".mp4")
            process=subprocess.Popen([ff,"-v","error","-y","-f","rawvideo","-pix_fmt","rgb24","-s",f"{W}x{H}","-r",str(FPS),"-i","-","-an","-c:v","libx264","-threads","2","-preset","veryfast","-crf","21","-profile:v","main","-g","24","-bf","0","-pix_fmt","yuv420p","-movflags","+faststart",str(target)],stdin=subprocess.PIPE)
            try:
                for i in range(4*FPS):
                    frame=draw_clock(i/FPS) if key=="clock" else draw_arrival(i/FPS,key=="arrival-close")
                    if i==0:frame.save(staged/(key+".jpg"),quality=91)
                    process.stdin.write(frame.tobytes())
                process.stdin.close()
                if process.wait():raise RuntimeError("Failed to encode "+key)
            finally:
                if process.poll() is None:process.kill();process.wait()
        for framing in ("wide","close"):
            for seconds in (2,4):
                # Re-encode to ensure the shortened last clip stops on its exact final frame.
                command=[ff,"-v","error","-y","-i",str(staged/f"arrival-{framing}.mp4"),"-i",str(staged/"clock.mp4"),"-filter_complex",f"[1:v]trim=duration={seconds},setpts=PTS-STARTPTS[c];[0:v][c]concat=n=2:v=1:a=0[v]","-map","[v]","-an","-c:v","libx264","-threads","2","-preset","veryfast","-crf","20","-pix_fmt","yuv420p","-movflags","+faststart",str(staged/f"after-hours-{framing}-{seconds}.mp4")]
                subprocess.run(command,check=True)
        for file in staged.iterdir():file.replace(out/file.name)


if __name__=="__main__":
    main()
