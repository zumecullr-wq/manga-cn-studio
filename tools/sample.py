"""Deterministic original test panels. No network, external artwork or model required."""
from PIL import Image, ImageDraw, ImageFont
from pathlib import Path
import os
import math
import random

SCRIPT = [
    [("もうすぐ、夏が終わる。", "夏天就快结束了。"), ("次の駅で降りよう。", "下一站下车吧。"), ("海が見えるよ！", "能看见海了！")],
    [("雨のにおいがする。", "闻起来快下雨了。"), ("傘はある？", "带伞了吗？"), ("まだ晴れてるよ。", "天还晴着呢。")],
    [("この街も変わったね。", "这座小城也变了。"), ("十年ぶりだね。", "一晃十年了。"), ("覚えてる？", "你还记得吗？")],
]
BOXES = [[618,95,784,310],[63,697,207,985],[619,738,785,1044]]


def draw(path, idx, font_dir):
    rand = random.Random(15+idx)
    im = Image.new("RGB", (850,1200),"white")
    ink = "#171a22"
    d = ImageDraw.Draw(im)
    def rect(x,y,r,b,c=ink):
        d.rectangle((x,y,r,b),fill=c)
    def line(a,b,c=ink,w=2):
        d.line((a,b),fill=c,width=w)
    def disc(x,y,r,c):
        d.ellipse((x-r,y-r,x+r,y+r),fill=c)
    def pole(x,y,k):
        rect(x-7*k,y,x+7*k,583)
        rect(x+2*k,y+3,x+4*k,582,"#666777")
        for off in [17,65,120]:
            a=y+off*k
            rect(x-44*k,a,x+46*k,a+5*k)
            for m in (-38,-10,28,40):
                rect(x+(m-2)*k,a-10*k,x+(m+2)*k,a)
                line((x+m*k,a-10*k),(x+180*k,a+80*k),ink,1)
            line((x,a+32*k),(x+33*k,a),ink,3)
        rect(x-29*k,y+91*k,x-11*k,y+148*k)
        for h in range(94,146,7):
            line((x-28*k,y+h*k),(x-14*k,y+h*k),"#888888",1)
    accent = ("#ffcb54","#a6d8d1","#ff9a70")[idx]
    for y in range(25,580):
        a = min(245,int(155+y*.27))
        line((25,y),(825,y),(a,a+3,min(255,a+10)),1)
    for x in range(30,822,6):
        for y in range(29,266,6):
            disc(x+(y//6%2)*3,y,1,"#888995")
    disc(460-idx*70,306,104,accent)
    for x,y in [(245,239),(360,286),(563,352),(97,119)]:
        for _ in range(50):
            a=rand.randint(-100,95)
            b=rand.randint(4,18)
            d.ellipse((x+a,y-b*2+abs(a)//11,x+a+rand.randint(12,65),y+10),fill="white")
    for x in range(24,820,2):
        for h,c in [(429,"#999eab"),(464,"#717583")]:
            y=h+math.sin(x/90+idx)*26+math.sin(x/34)*6+rand.randint(-5,4)
            line((x,y),(x,502),c,3)
    rect(24,484,824,580,"#d2d4db")
    for _ in range(270):
        x=rand.randint(28,785);y=rand.randint(488,578)
        line((x,y),(x+rand.randint(1,39),y),rand.choice(["#fff","#90939e"]),1)
    for x in range(21,460,30):
        y=rand.randint(369,483)
        rect(x,y,x+42,579,"#484958")
        rect(x,y,x+27,577,"#efefee")
        line((x,y),(x+42,y),ink,3)
        for h in range(y+5,560,14):
            for a in range(x+3,x+25,8):
                rect(a,h,a+3,h+6,ink)
    for off in [0,16,65,123]:
        for a in [0,7]:
            d.line([(x, 13+off+a+x*.72-x*x*.0006) for x in range(12,833)],ink,2)
    for off in [0,12,48]:
        line((163,96+off),(829,395+off),ink,2)
    pole(349,279,.65)
    pole(161,61,1.2)
    for x,y in [(365,104),(394,118),(439,95)]:
        d.line([(x-12,y-4),(x,y+3),(x+10,y-7)],ink,3)
    # Commuter train with window reflections
    rect(255,439,826,580,ink)
    rect(263,445,824,554,"#e9e8e6")
    rect(262,524,824,539,accent)
    for x in range(269,797,52):
        rect(x,456,x+43,511)
        rect(x+3,459,x+40,508,"#515767")
        for a in (6,13):
            line((x+a,502),(x+23+a,461),"#8a8b97",3)
        line((x+22,457),(x+22,510))
    for x in range(30,850,58):
        rect(x,528,x+5,582)
    rect(22,534,827,540)
    rect(22,567,827,580)
    # Foreground platform, receding rails and a station cat
    rect(24,614,826,1174,"#d1d3da")
    for y in range(619,1173,6):
        for x in range(28,822,6):
            disc(x+(y//6%2)*3,y,1,"#989ba4")
    for x in range(-1300,1801,132):
        line((420,609),(x,1175),"#878a95",2)
    for y in (628,660,714,801,930,1103):
        line((18,y),(828,y),"white",5)
        line((18,y+3),(828,y+3),ink,2)
    for x in [235,290,523,579]:
        line((415+(x-410)*.15,620),(x,1174),ink,11)
        line((420+(x-410)*.15,620),(x+5,1174),"white",3)
    rect(19,1075,830,1174,ink)
    rect(22,1094,827,1112,accent)
    for x in range(23,830,36):
        line((x,1095),(x-11,1111),ink,4)
    cx=419+idx*14
    d.ellipse((cx-105,816,cx+105,1110),fill=ink)
    disc(cx,810,95,ink)
    for sign in (-1,1):
        d.polygon([(cx+sign*87,783),(cx+sign*83,671),(cx+sign*13,740)],ink)
        for j in range(3):
            line((cx+sign*56,821+10*j),(cx+sign*148,803+23*j),ink,3)
        disc(cx+sign*43,796,14,accent)
        d.ellipse((cx+sign*43-4,784,cx+sign*43+4,808),ink)
        disc(cx+sign*43-5,790,3,"white")
    d.polygon([(cx-9,825),(cx+9,825),(cx,834)],"white")
    d.arc((cx-16,825,cx,843),0,180,fill="white",width=2)
    d.arc((cx,825,cx+16,843),0,180,fill="white",width=2)
    d.arc((cx+3,911,cx+181,1090),276,492,fill=ink,width=34)
    rect(cx-70,887,cx+70,898,accent)
    disc(cx,913,19,accent)
    disc(cx,918,5,ink)
    for a,b in [(24,580),(612,1175)]:
        for x in [0,824]:
            rect(x,0,x+25,1199,"white")
        d.rectangle((24,a,826,b),outline=ink,width=7)
    rect(0,0,849,23,"white")
    rect(0,1176,849,1199,"white")
    rect(0,582,849,609,"white")
    face = Path(font_dir) / "NotoSansSC-Medium.otf"
    if not face.is_file():
        face = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "msyh.ttc"
    font = ImageFont.truetype(str(face), 30)
    for i,(x,y,r,b) in enumerate(BOXES):
        d.rounded_rectangle((x-25,y-38,r+25,b+38),radius=94,fill="white",outline=ink,width=4)
        text=SCRIPT[idx][i][0]
        cap=(b-y)//36
        cap=math.ceil(len(text)/math.ceil(len(text)/cap))
        cols=[text[j:j+cap] for j in range(0,len(text),cap)]
        for k,col in enumerate(cols):
            for j,ch in enumerate(col):
                d.text(((x+r)/2+(len(cols)-1-2*k)*20, (y+b)/2+(j-(len(col)-1)/2)*36),
                       ch,font=font,fill=ink,anchor="mm")
    im.save(path)
