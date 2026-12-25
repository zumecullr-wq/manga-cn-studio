"""Panel reading order and speech balloon geometry from the unmodified page."""
import cv2
import numpy as np

VERSION = 1


def runs(v):
    d = np.diff(np.r_[0,v,0])
    return zip(np.flatnonzero(d>0),np.flatnonzero(d<0))


def separators(gray, vertical):
    """Find ruled gutters, including angled ones with paired dark edges."""
    img = gray if vertical else gray.T.copy()
    h,w = img.shape
    span = max(4,round(min(h,w)*(.009 if vertical else .016)))
    ink = (img<135).astype('uint8')
    kernel = np.ones((1,span),np.uint8)
    left = cv2.dilate(ink,kernel,anchor=(span-1,0))
    right = cv2.dilate(ink,kernel,anchor=(0,0))
    gap = cv2.erode((img>212).astype('uint8'),np.ones((1,3),np.uint8))
    gap &= left & right
    # Keep thin continuous gaps, rejecting rows of text and screen tone.
    gap = cv2.morphologyEx(gap,cv2.MORPH_OPEN,np.ones((7,1),np.uint8))
    lines = cv2.HoughLinesP(gap,1,np.pi/360,max(25,h//14),
                            minLineLength=max(28,h//10),maxLineGap=max(5,h//70))
    if lines is not None:
        for a,b,c,d in lines.reshape(-1,4).tolist():
            if abs(c-a) <= .24*abs(d-b) and b!=d:
                slope=(c-a)/(d-b)
                yield a-slope*b,slope,min(b,d),max(b,d)


def reading_order(blocks, rgb):
    if len(blocks)<2:
        return list(blocks)
    gray=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY) if rgb.ndim==3 else rgb
    H,W=gray.shape
    if max(H,W)>2100:
        scale=2000/max(H,W)
        small=cv2.resize(gray,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA)
        refs=[dict(index=i,bbox=[round(x*scale) for x in b["bbox"]]) for i,b in enumerate(blocks)]
        return [blocks[b["index"]] for b in reading_order(refs,small)]
    # Black flashback gutters have the opposite polarity. Require a dark
    # border on multiple sides so dark artwork inside a white page stays intact.
    border = max(2,min(H,W)//100)
    edges = (gray[:border],gray[-border:],gray[:,:border],gray[:,-border:])
    if sum(np.mean(edge < 42) > .78 for edge in edges) >= 3:
        gray = 255-gray
    ink=gray<192
    cuts={True:list(separators(gray,True)),False:list(separators(gray,False))}
    def split(items, frame, depth):
        if len(items)<2 or depth>18:
            return items
        l,t,r,b=frame
        # Full-width white gutters separate tiers before right-to-left panels.
        for axis in (1,0):
            lo,hi=(t,b) if axis else (l,r)
            if hi<=lo:continue
            candidates=[]
            for a,z in runs(ink[t:b,l:r].mean(axis=axis)<.012):
                if z-a>=max(4,min(H,W)*(.005 if axis else .003)):
                    candidates.append((int(lo+a),int(lo+z)))
            if axis:
                top=min(q["bbox"][1] for q in items)
                bottom=max(q["bbox"][3] for q in items)
                t=max([t]+[z for a,z in candidates if z<=top])
                b=min([b]+[a for a,z in candidates if a>=bottom])
                frame=(l,t,r,b)
            for a,z in candidates:
                cut=(a+z)/2
                if not axis and (z-a)>.06*W: continue
                if not axis and (z-a)<.013*W:
                    if not (ink[t:b,max(l,a-6):a].any() and ink[t:b,z:min(r,z+6)].any()):continue
                result=divide(items,frame,depth,axis,cut,0,a,z)
                if result is not None:return result
        for axis in (1,0):
            u,v=(l,r) if axis else (t,b)
            for a,s,y,z in sorted(cuts[not axis],key=lambda k:k[2]-k[3]):
                if min(v,z)-max(u,y)<.55*(v-u):continue
                mid=round(a+s*(u+v)/2)
                if not ((t<mid<b) if axis else (l<mid<r)):continue
                result=divide(items,frame,depth,axis,a,s,mid,mid)
                if result is not None:return result
        # Unruled art: separate non-overlapping tiers; tie-break by right edge.
        seq=sorted(items,key=lambda q:q["bbox"][1])
        end=seq[0]["bbox"][3]
        for i,q in enumerate(seq[1:],1):
            x,y,x1,y1=q["bbox"]
            if y>end+.025*H:
                mid=(y+end)//2
                return split(seq[:i],(l,t,r,mid),depth+1)+split(seq[i:],(l,mid,r,b),depth+1)
            end=max(end,y1)
        ordered=[]
        while seq:
            first=seq[0]["bbox"]
            limit=first[1]+max(.028*H,.62*(first[3]-first[1]))
            row=[q for q in seq if q["bbox"][1]<=limit]
            ordered+=sorted(row,key=lambda q:-q["bbox"][2])
            seq=seq[len(row):]
        return ordered
    def divide(items,frame,depth,axis,intercept,slope,a,z):
        l,t,r,b=frame
        before,after=[],[]
        for q in items:
            box=q["bbox"]
            cut=intercept+slope*(box[1-axis]+box[3-axis])/2
            if box[axis+2]<=cut+2:before.append(q)
            elif box[axis]>=cut-2:after.append(q)
            else:return None
        if not before or not after:return None
        if axis:
            return split(before,(l,t,r,a),depth+1)+split(after,(l,z,r,b),depth+1)
        return split(after,(z,t,r,b),depth+1)+split(before,(l,t,a,b),depth+1)
    return split(blocks,(0,0,W,H),0)


def chamber(box, others, shape, pad):
    """Clip expansion at the midpoint of gaps, including two lobes sharing paper."""
    H,W=shape[:2]
    x,y,r,d=box
    l,t,u,v=max(0,x-pad),max(0,y-pad),min(W,r+pad),min(H,d+pad)
    for a,b,c,e in others:
        if c<=l or a>=u or e<=t or b>=v:continue
        dx=max(a-r,x-c)
        dy=max(b-d,y-e)
        if max(dx,dy)<0:continue
        if dx>=dy:
            if c<=x:l=max(l,(c+x+1)//2)
            else:u=min(u,(a+r)//2)
        elif e<=y:t=max(t,(e+y+1)//2)
        else:v=min(v,(b+d)//2)
    return l,t,u,v


def inscribed(mask, anchor, fs):
    """Largest nearby interior rectangle with a shape close to the source type."""
    x,y,r,d=anchor
    cx,cy=(x+r)/2,(y+d)/2
    h,w=mask.shape
    # Maximal vertical spans through the original baseline, then optimise width.
    cy0=min(h-1,int(cy))
    above=np.argmax(np.vstack([1-mask[:cy0+1][::-1],np.ones((1,w),np.uint8)]),axis=0)
    below=np.argmax(np.vstack([1-mask[cy0:],np.ones((1,w),np.uint8)]),axis=0)
    step=max(2,w//55)
    best,found=0,None
    for l in range(0,min(w,int(cx)+1),step):
        ups=np.minimum.accumulate(above[l:])
        downs=np.minimum.accumulate(below[l:])
        for u in range(max(l+14,int(cx)+1),w+1,step):
            t=cy0+1-int(ups[u-l-1])
            v=cy0-1+int(downs[u-l-1])+1
            if v-t<14:continue
            ww,hh=u-l,v-t
            distance=abs(cx-(l+u)/2)+abs(cy-(t+v)/2)
            score=ww*hh/(1+distance/max(10,2*fs))
            if score>best:best,found=score,(l,t,u,v)
    return found


def balloons(gray, blocks, threshold):
    """Locate bounded paper from the original page, before any repainting.

    Use the dominant connected paper under the text rather than one seed pixel.
    Enclosed holes include Japanese glyphs. The exterior stays off limits.
    """
    paper=cv2.morphologyEx((gray>threshold).astype('uint8'),cv2.MORPH_OPEN,np.ones((3,3),'uint8'))
    _,labels,stats,_=cv2.connectedComponentsWithStats(paper,connectivity=4)
    result={}
    for i,b in enumerate(blocks):
        if b.get("manual") or b.get("keep"):continue
        x,y,r,d=box=list(map(int,b["bbox"]))
        if min(r-x,d-y)<5:continue
        fs=max(12,min(100,round(b.get("size",28))))
        ids,cnt=np.unique(labels[y:d,x:r],return_counts=True)
        if len(ids)==0:continue
        cnt[ids==0]=0
        k=int(np.argmax(cnt))
        cid=int(ids[k])
        if not cid or cnt[k]<.48*(r-x)*(d-y):continue
        a,z,w,h,area=map(int,stats[cid])
        open_paper = area>.24*gray.size
        if open_paper:
            # Never group unrelated balloons through the page background.
            if a and z and a+w<gray.shape[1] and z+h<gray.shape[0]:continue
            if not b.get("lines") or np.mean(gray[y:d,x:r]<150)<.015:continue
            # If large open-paper text crosses onto dark artwork/screentone (e.g. brush lyrics
            # overlapping a character's collar), defer to LaMa/erase_art so dark regions clean fully.
            pad_chk = max(4, min(14, fs // 4))
            ry0, ry1 = max(0, y - pad_chk), min(gray.shape[0], d + pad_chk)
            rx0, rx1 = max(0, x - pad_chk), min(gray.shape[1], r + pad_chk)
            ring = gray[ry0:ry1, rx0:rx1]
            if ring.size > 0:
                border_mask = np.ones(ring.shape, dtype=bool)
                iy0, iy1 = y - ry0, d - ry0
                ix0, ix1 = x - rx0, r - rx0
                if iy1 > iy0 and ix1 > ix0:
                    border_mask[iy0:iy1, ix0:ix1] = False
                if border_mask.any() and np.mean(ring[border_mask] < 170) > 0.14:
                    continue
        elif area<.36*w*h:continue
        others=[q["bbox"] for j,q in enumerate(blocks) if j!=i]
        p=max(3,round(fs*.19))
        ruby=round(fs*.62)
        l,t,u,v=chamber(box,others,gray.shape,ruby if open_paper else round(1.65*fs))
        # Determine the exterior on a local crop. A background connected to
        # the page edge must not result in a page-sized white fill.
        roi=(labels[t:v,l:u]==cid).astype('uint8')
        contours=cv2.findContours(roi,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[-2]
        filled=cv2.drawContours(np.zeros_like(roi),contours,-1,1,cv2.FILLED)
        if np.mean(filled[y-t:d-t,x-l:r-l])<.88:continue
        pad=max(2,min(8,round(fs*.13)))
        inside=cv2.erode(filled,np.ones((2*pad+1,2*pad+1),'uint8'),borderValue=0)
        fit=inscribed(inside,(x-l,y-t,r-l,d-t),fs)
        if fit is None:continue
        L,T,R,D=fit
        if (R-L)*(D-T)<.52*(r-x)*(d-y):continue
        # Small margin for furigana, but no filling the whole balloon with white.
        reach=np.zeros_like(roi)
        for line in b.get("lines") or [dict(x=x,y=y,w=r-x,h=d-y)]:
            xx,yy=int(line["x"])-l,int(line["y"])-t
            rr,dd=xx+int(line["w"]),yy+int(line["h"])
            cv2.rectangle(reach,(xx-p,yy-(p if b.get('vert') else ruby)),
                          (rr+(ruby if b.get('vert') else p),dd+p),1,-1)
        if open_paper:
            # Reserve the ruby side only, within the local chamber and paper.
            clip = np.zeros_like(reach)
            top = p if b.get("vert") else ruby
            right = ruby if b.get("vert") else p
            clip[max(0,y-t-top):d-t+p, max(0,x-l-p):r-l+right] = 1
            reach &= clip
        cover=(reach & filled).astype(bool)
        if not open_paper:
            # Clean isolated furigana / missed edge punctuation floating inside closed white bubbles
            # while strictly excluding sibling blocks and keeping a safe margin from the bubble outline.
            # Do not erode edges that are internal chamber() splits (where the same white cid continues).
            safe_pad = max(3, min(9, round(fs * 0.16)))
            padded = np.pad(filled, safe_pad, mode='constant', constant_values=0)
            if t > 0:
                padded[:safe_pad, safe_pad:-safe_pad] = (labels[t - 1, l:u] == cid)[None, :]
            if v < gray.shape[0]:
                padded[-safe_pad:, safe_pad:-safe_pad] = (labels[v, l:u] == cid)[None, :]
            if l > 0:
                padded[safe_pad:-safe_pad, :safe_pad] = (labels[t:v, l - 1] == cid)[:, None]
            if u < gray.shape[1]:
                padded[safe_pad:-safe_pad, -safe_pad:] = (labels[t:v, u] == cid)[:, None]
            eroded_pad = cv2.erode(padded, np.ones((2 * safe_pad + 1, 2 * safe_pad + 1), 'uint8'), borderValue=0)
            safe_in = eroded_pad[safe_pad:-safe_pad, safe_pad:-safe_pad]
            holes = ((filled > 0) & (roi == 0) & (safe_in > 0)).astype('uint8')
            if np.any(holes):
                sib_mask = np.zeros_like(holes)
                for ox0, oy0, ox1, oy1 in others:
                    sx0 = max(0, int(ox0) - 2 - l)
                    sy0 = max(0, int(oy0) - 2 - t)
                    sx1 = min(u - l, int(ox1) + 2 - l)
                    sy1 = min(v - t, int(oy1) + 2 - t)
                    if sx1 > sx0 and sy1 > sy0:
                        sib_mask[sy0:sy1, sx0:sx1] = 1
                n_cc, cc_labels, cc_stats, _ = cv2.connectedComponentsWithStats(holes, connectivity=8)
                inside_area = max(1, int(np.count_nonzero(safe_in)))
                max_span = max(fs * 5, 160)
                extra = np.zeros_like(holes)
                for cid_h in range(1, n_cc):
                    hx, hy, hw, hh, ha = map(int, cc_stats[cid_h])
                    if ha >= 0.35 * inside_area or max(hw, hh) > max_span:
                        continue
                    if np.any(sib_mask[hy:hy+hh, hx:hx+hw]):
                        continue
                    extra[cc_labels == cid_h] = 1
                if np.any(extra):
                    extra = cv2.dilate(extra, np.ones((5, 5), 'uint8')) & safe_in
                    cover |= (extra > 0)
        # A cropped horizontal sign can have a character touching a panel
        # divider. Keep the continuous rule itself, clear the attached ink on
        # the paper side only, and never extend this exception outside OCR.
        if not b.get("vert") and r-x>3*(d-y) and d-y>15:
            g=gray[y:d,x:r]
            rules=np.flatnonzero((g<110).mean(0)>.94)
            left=rules[rules<(r-x)*.08]
            if len(left) and np.mean(g>threshold)>.60:
                start=int(left[-1])+1
                end=min(r-x,start+(d-y))
                if start<end and np.mean(g[:,start:end]>threshold)>.48:
                    cover[y-t:d-t,x-l+start:x-l+end]=True
        result[i]=dict(box=(L+l,T+t,R+l,D+t),cid=None if open_paper else cid,roi=(l,t,u,v),cover=cover,
                       paper=int(np.median(gray[t:v,l:u][roi>0])))
    return result


def erase_art(tile, block, origin, raw):
    """Repair just the text strips on patterned backgrounds, not a full rectangle."""
    x,y,r,d=map(int,block["bbox"])
    ox,oy=origin
    h,w=tile.shape[:2]
    marks=np.zeros((h,w),np.uint8)
    for ln in block.get("lines") or [dict(x=x,y=y,w=r-x,h=d-y)]:
        a,b=int(ln["x"])-ox,int(ln["y"])-oy
        c,e=a+int(ln["w"]),b+int(ln["h"])
        cv2.rectangle(marks,(a,b),(c,e),255,-1)
    large=block.get("size",0)>44
    if raw is not None and not large:
        matched=cv2.dilate((raw>64).astype('uint8'),np.ones((7,7),'uint8'))
        if matched[marks>0].mean()>.15:
            marks[matched==0]=0
    if not np.any(marks):return tile
    pad=max(3,min(18,round(block.get("size",24)*.2))) if large else 2
    marks=cv2.dilate(marks,np.ones((2*pad+1,2*pad+1),'uint8'))
    if large and not block.get("vert") and r-x>2*(d-y):
        # A horizontal sign often has a regular repeating screen tone. Continue
        # the stripes above and below the lettering instead of smearing the ink.
        a,b=y-oy-3,d-oy+3
        if min(a,h-b)>6:
            depth=min(a,h-b,12)
            top=tile[a-depth:a]
            bottom=tile[b:b+depth]
            weave=np.vstack([top,top[::-1]])
            tail=np.vstack([bottom[::-1],bottom])
            blend=np.linspace(0,1,b-a)[:,None,None]
            pos=np.arange(b-a)%(2*depth)
            texture=weave[pos]*(1-blend)+tail[pos]*blend
            result=tile.copy()
            result[a:b]=np.where(marks[a:b,:,None]>0,texture,result[a:b])
            return result
    scale=min(1.,520/max(w,h))
    sm=cv2.resize(tile,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA)
    mask=cv2.resize(marks,(sm.shape[1],sm.shape[0]),interpolation=cv2.INTER_NEAREST)
    fix=cv2.inpaint(sm,mask,4,cv2.INPAINT_NS)
    filled=cv2.resize(fix,(w,h),interpolation=cv2.INTER_CUBIC)
    return np.where(marks[:,:,None]>0,filled,tile)
