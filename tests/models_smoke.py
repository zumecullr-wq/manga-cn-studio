"""Run only when the bundled weights and torch are installed. Uses no translation API."""
from pathlib import Path
import tempfile
import sys
import shutil
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import studio as S
from PIL import Image, ImageChops

def run(out):
    with tempfile.TemporaryDirectory() as tmp:
        S.BASE=Path(tmp)
        pid=S.create("本地识别测试")
        name="001.png"
        original=S.project(pid)/"images"/name
        S.sample.draw(original,0,S.ROOT/"fonts")
        errors=S.process(pid,[name],dict(action="ocr",mode="qwen_offline",ocr="mit",backend="median"))
        assert not errors,errors
        page=S.read_page(pid,name)
        blocks=page["blocks"]
        print("识别结果",[(b["ja"],b["bbox"]) for b in blocks])
        assert len(blocks)==3
        assert sorted(b["ja"] for b in blocks)==sorted(t[0] for t in S.sample.SCRIPT[0])
        for block in blocks:
            cx=(block["bbox"][0]+block["bbox"][2])/2
            cy=(block["bbox"][1]+block["bbox"][3])/2
            i=0 if cy<600 else (1 if cx<430 else 2)
            block["zh"]=S.sample.SCRIPT[0][i][1]
        for backend in ("median","lama"):
            page=S.commit(pid,name,blocks,page["revision"],backend)
            result=S.rendered(pid,name,page["revision"])
            with Image.open(original) as a, Image.open(result) as b:
                assert a.size==b.size and ImageChops.difference(a,b).getbbox()
            print(backend,page["status"],page["warnings"])
            assert page["status"]=="已完成"
            if out:
                shutil.copyfile(result,Path(out)/(backend+".png"))
        if out:
            shutil.copyfile(original,Path(out)/"source.png")

if __name__=="__main__":
    run(sys.argv[1] if len(sys.argv)>1 else None)
