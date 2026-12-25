"""Local second pass on uncertain lines and unused detector-mask components."""
from collections import Counter
import re
import unicodedata
import cv2
import numpy as np

VERSION = 2
JP = re.compile(r"[\u3041-\u30ff\u3400-\u9fff]")
KANA = re.compile(r"[ぁ-んァ-ヺ]")


def norm(s):
    return unicodedata.normalize("NFKC", s).strip(" \"'“”〝〟「」")


def bounds(q):
    b = q.aabb
    return tuple(map(int,(b.x,b.y,b.w,b.h)))


def rect(box, shape, pad_x=0., pad_y=0.):
    from manga_translator.utils import Quadrilateral
    x,y,w,h = box
    H,W = shape[:2]
    x0,y0 = max(0,round(x-pad_x)),max(0,round(y-pad_y))
    x1,y1 = min(W,round(x+w+pad_x)),min(H,round(y+h+pad_y))
    return Quadrilateral(np.array([[x0,y0],[x1,y0],[x1,y1],[x0,y1]]),"",0.)


def free_regions(mask, boxes, shape):
    """Close small gaps along just one reading axis. Never retry over known lines."""
    H,W = shape[:2]
    scale = min(1.,1800/max(H,W))
    ink = cv2.resize(mask,(round(W*scale),round(H*scale)))
    unit = min(ink.shape)/1414
    taken = np.zeros_like(ink)
    for x,y,w,h in boxes:
        a,b,c,d = [round(k*scale) for k in (x,y,x+w,y+h)]
        cv2.rectangle(taken,(a-5,b-5),(c+5,d+5),255,-1)
    ink[taken>0] = 0
    results = []
    for vertical,kw,kh in [(True,5,17),(False,55,9)]:
        kernel = np.ones((max(1,round(kh*unit))|1,max(1,round(kw*unit))|1),np.uint8)
        closed = cv2.morphologyEx((ink>55).astype(np.uint8),cv2.MORPH_CLOSE,kernel)
        for x,y,w,h,area in cv2.connectedComponentsWithStats(closed)[2][1:].tolist():
            if vertical:
                if not (15*unit<w<105*unit and 2.5*w<h<14*w and h>64*unit):
                    continue
            elif not (w>210*unit and h>48*unit and 2.2*h<w<12*h):
                continue
            if np.any(taken[y:y+h,x:x+w]) or np.mean(ink[y:y+h,x:x+w]>110)<.13:
                continue
            results.append((area,(x,y,w,h)))
    for _,(x,y,w,h) in sorted(results,reverse=True)[:8]:
        if not np.any(taken[y:y+h,x:x+w]):
            taken[y:y+h,x:x+w] = 255
            yield tuple(round(k/scale) for k in (x,y,w,h))


def is_background(q, boxes):
    """Protect short weak horizontal marks in tightly stacked grids, e.g. keypads."""
    x,y,w,h = bounds(q)
    if q.prob>=.55 or len(q.text)>4 or KANA.search(q.text) or not 1.1*h<w<3*h:
        return False
    return sum(abs(a-x)<.55*w and .35*h<abs(b-y)<2.1*h and
               .7*w<c<1.3*w and .65*h<d<1.35*h for a,b,c,d in boxes)>=2


def higher_start(box, boxes, mask, shape):
    x,y,w,h = box
    if mask is None or w<.04*min(shape[:2]) or h<6*w:
        return None
    tops = [b for a,b,c,d in boxes if abs(x-a)<7*w and .72*w<c<1.5*w
            and d>4*w and w<y-b<3.8*w]
    if len(tops)<2:
        return None
    tops = max(([t for t in tops if abs(t-b)<.45*w] for b in tops),key=len)
    if len(tops)<2:
        return None
    top = round(float(np.median(tops)))
    sy,sx = mask.shape[0]/shape[0],mask.shape[1]/shape[1]
    roi = mask[round(top*sy):round(y*sy),round(x*sx):round((x+w)*sx)]
    if roi.size and np.mean(roi>80)>.15 and not any(
            abs(a-x)<.65*w and b<y and b+d>top for a,b,c,d in boxes):
        return top


def resolve(q, trials, reason):
    """Never replace ambiguous numbers by the most confident digit guess."""
    ts = [r for r in trials if r.text.strip() and r.prob>=.06]
    votes = Counter(norm(r.text) for r in ts)
    old = norm(q.text) if q else ""
    best,count = votes.most_common(1)[0] if votes else ("",0)
    winner = max((t for t in ts if norm(t.text)==best),key=lambda r:r.prob,default=None)
    if reason=="mask":
        if count>=2 and winner.prob>=.55 and JP.search(best) and not re.search(r"([ぁ-んァ-ヺ])\1{2,}",best):
            winner.review = ["补检区域，请对照原图"]
            return winner
        return None
    notes = []
    if reason=="extend" and len(ts)>=2:
        variants = {norm(r.text) for r in ts}
        if len(variants)>1 and len({s.replace("‰","%") for s in variants})==1:
            winner = max(ts,key=lambda r:r.prob)
            if winner.prob>=.4 and norm(winner.text).endswith(old) and len(norm(winner.text))>len(old):
                winner.review = ["行首补检中 % 与 ‰ 不一致，请核对原图"]
                return winner
    if reason=="extend" and count>=2 and winner.prob>=.25 and len(best)>len(old):
        if best.endswith(old.lstrip("-ー―")):
            winner.review = ["补齐行首，请核对数字和单位"]
            return winner
    if reason=="short" and count>=2 and winner.prob>=.8 and len(old)<len(best)<=len(old)+2:
        if (best.startswith(old) or best.endswith(old)) and not re.search(r"\d",best):
            q.text,q.prob = winner.text,winner.prob
            notes.append("扩框复读补字，请核对")
    if q.prob<.2:
        same = votes[old]>=1 and len(old)>=2
        numeric = re.search(r"\d",old) and any(re.sub(r"\d+","#",a)==re.sub(r"\d+","#",old) for a in votes)
        if not (q.prob>=.08 and JP.search(old) and (same or numeric)):
            return None
        notes.append("低分候选经复读找回")
    if re.search(r"[‰%％]",old):
        notes.append("请核对百分号、千分号和数值")
        if old.replace("‰","%") in votes and "‰" in old:
            notes.append("另一次读作 "+old.replace("‰","%")[:36])
    elif re.search(r"[ロ口]\d",old):
        notes.append("请区分汉字口和片假名ロ")
    if re.search(r"\d",old):
        alternatives = [a for a in votes if re.findall(r"\d+",a)!=re.findall(r"\d+",old) and re.search(r"\d",a)]
        if alternatives:
            notes.append("数字不一致，另一次读作 "+alternatives[0][:36])
    if reason=="extend" and not notes:
        notes.append("行首可能不完整")
    if q.prob<.55 and not notes:
        notes.append("行置信度较低")
    q.review = notes
    return q


async def review(img, mask, detected, read):
    boxes = [bounds(q) for q in detected]
    first = await read(detected) if detected else []
    jobs, batch, good, protected = [],[],[],[]
    for q in first:
        x,y,w,h = box = bounds(q)
        if min(w,h)<4:
            continue
        if is_background(q,boxes):
            if q.text.strip() and q.prob>=.2:
                q.review = ["疑似背景按键，默认保留原文"]
                protected.append(q)
            continue
        top = higher_start(box,boxes,mask,img.shape)
        reason = ""
        if top is not None:
            box = (x,top,w,h+y-top)
            reason = "extend"
        elif q.prob<.2:
            reason = "weak"
        elif 1<=len(q.text)<=4 and h/w>len(q.text)+.82 and KANA.search(q.text):
            reason = "short"
        elif "‰" in q.text:
            reason = "unit"
        if reason and len(batch)<24 and max(w,h)<=24*min(w,h):
            pads = {"short": (0,.06,.12,.2), "unit": (0,.06,.12)}.get(reason,(.06,.12))
            k = min(w,h)
            trials = [rect(box,img.shape,p*k,.12*k) for p in pads]
            jobs.append((q,trials,reason))
            batch.extend(trials)
        elif q.text.strip() and q.prob>=.2:
            good.append(resolve(q,[],""))
    if mask is not None:
        for b in free_regions(mask,boxes,img.shape):
            k = min(b[2:])
            pads = [(0,.03),(.06,.03),(.12,.03)] if b[2]>b[3] else [(.04,.04),(.12,.1)]
            trials = [rect(b,img.shape,dx*k,dy*k) for dx,dy in pads]
            jobs.append((None,trials,"mask"))
            batch.extend(trials)
    if batch:
        await read(batch)
    for q,trials,reason in jobs:
        result = resolve(q,trials,reason)
        if result is not None and result.text.strip():
            good.append(result)
    return good,protected,len(batch)
