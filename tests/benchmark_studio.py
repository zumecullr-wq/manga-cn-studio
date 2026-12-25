"""Offline loopback benchmark. Run with python -B tests/benchmark_studio.py."""
from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPConnection
from io import BytesIO
import json
import math
import multiprocessing
from pathlib import Path
import platform
import random
import sys
import tempfile
import threading
from time import perf_counter_ns
from urllib.parse import urlencode

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import studio as S

COUNT, SAMPLES, SIZE = 200, 24, (1000, 1400)
SEED = 42002


def setup(base):
    S.BASE = Path(base)
    S.AI = dict(S.T.load_ai_config(None), glossary_file=str(S.BASE/"empty.json"))


def seed():
    """Stream one synthetic source and one real Studio version at a time."""
    pid = S.create("离线性能基准")
    for i in range(COUNT):
        name = f"{i+1:03}.png"
        rng = random.Random(SEED+i)
        image = Image.new("RGB",SIZE,"white")
        draw = ImageDraw.Draw(image)
        blocks = []
        for j in range(4):
            x,y = 30+480*(j%2), 30+680*(j//2)
            draw.rectangle((x,y,x+455,y+655),outline="black",width=5)
            for _ in range(110):
                a,b = rng.randrange(10,390),rng.randrange(10,590)
                draw.line((x+a,y+b,x+a+55,y+b+55), fill=(rng.randrange(192),)*3,width=2)
            draw.ellipse((x+35,y+40,x+420,y+300),fill="white",outline="black",width=3)
            draw.text((x+150,y+145),f"Page {i+1} / {j+1}",fill="black",font_size=24)
            blocks.append(dict(bbox=[x+100,y+105,x+355,y+225], direction="horizontal",
                               ja="こんにちは",zh="今天的天气真好",manual=True,fill="auto"))
        raw = BytesIO()
        image.save(raw,"PNG")
        length = raw.tell()
        raw.seek(0)
        S.add_file(pid,name,raw,length)
        S.commit(pid,name,blocks,0,"median")
    return pid


@contextmanager
def server():
    with S.LocalServer(("127.0.0.1",0),S.Handler) as httpd:
        thread = threading.Thread(target=httpd.serve_forever,kwargs={"poll_interval":.02})
        thread.start()
        try:
            yield httpd.server_port
        finally:
            httpd.shutdown()
            thread.join()


def request(port,route,query=None,body=None):
    host = f"127.0.0.1:{port}"
    conn = HTTPConnection("127.0.0.1",port,timeout=45)
    try:
        url = "/api/"+route+("?"+urlencode(query) if query else "")
        conn.request("POST" if body else "GET",url,json.dumps(body).encode() if body else None,
                     {"Origin":"http://"+host,"X-Studio":"local","Content-Type":"application/json"})
        response = conn.getresponse()
        data = response.read()
        if response.status != 200:
            raise RuntimeError(f"{route} HTTP {response.status}: {data[:200]!r}")
        return data
    finally:
        conn.close()


def timed(fn):
    start = perf_counter_ns()
    value = fn()
    return (perf_counter_ns()-start)/1e6,value


def sample(args):
    """Fresh process per page. No inventory, image read or priming before the first GET."""
    base,pid,i = args
    setup(base)
    name = f"{i:03}.png"
    q = dict(id=pid,name=name)
    result = {}
    with server() as port:
        def pair(label,route,query):
            fetch = lambda: request(port,route,query)
            result[label+"_cold"],first = timed(fetch)
            result[label+"_hot"],second = timed(fetch)
            if first != second or not first:
                raise RuntimeError(label+" inconsistent")
            return first

        page = json.loads(pair("page","page",q))
        source = pair("source","image",q)
        old = pair("result","image",dict(q,out=1,v=1))
        thumb = pair("thumb","image",dict(q,thumb=1))
        rows = json.loads(pair("pages","pages",dict(id=pid)))
        if (len(rows)!=COUNT or page["revision"]!=1 or sha256(source).hexdigest()!=page["source_digest"]
                or not thumb.startswith(b"\xff\xd8") or not old.startswith(b"\x89PNG")):
            raise RuntimeError("invalid fixture")
        page["blocks"][0]["zh"] = f"请看第{i}页"
        body = dict(q,blocks=page["blocks"],revision=1,backend="median",retouch_strokes=[])

        def save_and_read():
            saved = json.loads(request(port,"save",body=body))
            return saved,request(port,"image",dict(q,out=1,v=saved["revision"]))

        result["save_and_png"],(saved,png) = timed(save_and_read)
        if (saved["revision"]!=2 or saved["blocks"][0]["zh"]!=body["blocks"][0]["zh"]
                or saved["render_key"]==page["render_key"] or png==old):
            raise RuntimeError("save did not change pixels/version")
        with Image.open(BytesIO(png)) as im:
            if im.format!="PNG" or im.size!=SIZE:
                raise RuntimeError("invalid output")
            im.verify()
    return result


def main():
    with tempfile.TemporaryDirectory(prefix="manga-bench-") as base:
        setup(base)
        pid = seed()
        indices = random.Random(SEED).sample(range(1,COUNT+1),SAMPLES)
        # No parallel requests, interpreter startup and fixture creation are not timed.
        with multiprocessing.get_context("spawn").Pool(1,maxtasksperchild=1) as pool:
            rows = pool.map(sample, [(base,pid,i) for i in indices],chunksize=1)
        summary = {}
        for key in rows[0]:
            values = sorted(row[key] for row in rows)
            summary[key] = [round(values[math.ceil(len(values)*p)-1],2) for p in (.5,.95)]
    if Path(base).exists():
        raise RuntimeError("temporary project was not removed")
    print(json.dumps(dict(pages=COUNT,size=SIZE,blocks=4,seed=SEED,samples=SAMPLES,
                          python=platform.python_version(),system=platform.platform(),cleanup=True,
                          nearest_rank_ms_p50_p95=summary),indent=2))


if __name__=="__main__":
    main()
