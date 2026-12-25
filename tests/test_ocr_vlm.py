import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "ai"))

import common as C
import ocr_vlm
import run_pipeline as P
import translate_batch as T


def _make_handwritten_bubble_page():
    """Create a synthetic manga page with a 2-column enclosed white speech bubble
    (including one touching the right edge) and a second oval bubble missed by MIT."""
    img = np.full((1200, 900, 3), 180, dtype=np.uint8)
    # Bubble 1: enclosed oval bubble on the left with 2 vertical columns of ink
    cv2.ellipse(img, (250, 450), (140, 220), 0, 0, 360, (255, 255, 255), -1)
    cv2.ellipse(img, (250, 450), (140, 220), 0, 0, 360, (20, 20, 20), 6)
    # Column 1 (right) and Column 2 (left) strokes inside Bubble 1
    for y in range(300, 560, 45):
        cv2.rectangle(img, (285, y), (315, y + 26), (15, 15, 15), -1)
        cv2.rectangle(img, (185, y + 10), (215, y + 36), (15, 15, 15), -1)

    # Bubble 2: standalone oval bubble on the top-right (missed by MIT detector)
    cv2.ellipse(img, (680, 260), (95, 130), 0, 0, 360, (255, 255, 255), -1)
    cv2.ellipse(img, (680, 260), (95, 130), 0, 0, 360, (20, 20, 20), 6)
    for y in range(180, 330, 45):
        cv2.rectangle(img, (665, y), (695, y + 26), (15, 15, 15), -1)
    return img


class TestOcrVlm(unittest.TestCase):
    def test_bubble_expansion_merges_columns_and_discovers_missed_bubble(self):
        img = _make_handwritten_bubble_page()
        # Simulate MIT only detecting the right column of Bubble 1, missing left col & Bubble 2
        mit_blocks = [
            {
                "ja": "partial",
                "bbox": [280, 295, 320, 580],
                "vert": True,
                "size": 30.0,
                "prob": 0.42,
                "fg": [0, 0, 0],
                "bg": [255, 255, 255],
                "keep": False,
                "lines": [],
            }
        ]
        # Half-scale mask_raw (as returned by detect-20241225) to verify automatic resize alignment
        mask_raw = np.zeros((600, 450), dtype=np.uint8)
        cands, mask_out = ocr_vlm.build_vlm_candidates(img, mask_raw, mit_blocks)

        self.assertEqual(mask_out.shape, (1200, 900))
        self.assertEqual(len(cands), 2)
        anchored = [c for c in cands if not c["discovered"]]
        discovered = [c for c in cands if c["discovered"]]
        self.assertEqual(len(anchored), 1)
        self.assertEqual(len(discovered), 1)
        # Anchored bubble must expand leftwards to cover Column 2 (x <= 190)
        ax0, ay0, ax1, ay1 = anchored[0]["bbox"]
        self.assertLessEqual(ax0, 190)
        self.assertGreaterEqual(ax1, 310)
        # Mask must now paint both columns inside Bubble 1
        self.assertGreater(int(mask_out[320, 200]), 0)
        self.assertGreater(int(mask_out[320, 300]), 0)

    def test_parse_vlm_ocr_response(self):
        txt, sfx = ocr_vlm.parse_vlm_ocr_response('```json\n{"text": "もうすぐ\\n夏が終わる。", "is_sfx": false}\n```')
        self.assertEqual(txt, "もうすぐ夏が終わる。")
        self.assertFalse(sfx)

        txt2, sfx2 = ocr_vlm.parse_vlm_ocr_response('<think>reasoning</think>{"text": "ガタン", "is_sfx": true}')
        self.assertEqual(txt2, "ガタン")
        self.assertTrue(sfx2)

        # Runaway repetition is rejected as empty
        txt3, _ = ocr_vlm.parse_vlm_ocr_response('{"text": "' + "あ" * 150 + '", "is_sfx": false}')
        self.assertEqual(txt3, "")

    def test_build_vlm_reader_rejects_remote_ollama_and_missing_cloud_key(self):
        ai = T.load_ai_config(None)
        ai["vlm_ocr"]["provider"] = "ollama"
        ai["vlm_ocr"]["endpoint"] = "http://10.0.0.5:11434"
        with self.assertRaises(ValueError):
            ocr_vlm.build_vlm_reader(ai, {})

        ai2 = T.load_ai_config(None)
        ai2["vlm_ocr"]["provider"] = "openai_compat"
        ai2["vlm_ocr"]["endpoint"] = "https://api.example.invalid/v1"
        ai2["vlm_ocr"]["model"] = "gpt-4o-mini"
        ai2["vlm_ocr"]["api_key_env"] = "MISSING_VLM_TEST_KEY"
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MISSING_VLM_TEST_KEY", None)
            with self.assertRaises(T.ProviderError):
                ocr_vlm.build_vlm_reader(ai2, {})

    def test_run_ocr_vlm_batch_and_pipeline_dispatch(self):
        img = _make_handwritten_bubble_page()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p = root / "001.png"
            Image.fromarray(img).save(p)
            out_jsonl = str(root / "ocr.jsonl")
            cfg = {
                **C.DEFAULT_CONFIG,
                "src_dir": str(root),
                "ocr_jsonl": out_jsonl,
                "mask_dir": str(root / "masks"),
            }

            async def fake_mit_batch(cfg_, paths, out_path, **kwargs):
                return {
                    "001.png": {
                        "file": "001.png",
                        "backend": "mit",
                        "width": 900,
                        "height": 1200,
                        "mask_raw_path": "",
                        "lines": [],
                        "blocks": [
                            {
                                "ja": "partial",
                                "bbox": [280, 295, 320, 580],
                                "vert": True,
                                "size": 30.0,
                                "prob": 0.4,
                                "fg": [0, 0, 0],
                                "bg": [255, 255, 255],
                                "keep": False,
                                "lines": [],
                            }
                        ],
                    }
                }

            def fake_reader(im, bbox, vert):
                cx = (bbox[0] + bbox[2]) / 2
                if cx > 500:
                    return "海が見えるよ！", False
                return "もうすぐ夏が終わる。次の駅で降りよう。", False

            with patch.object(ocr_vlm.ocr_mit, "run_ocr_batch", side_effect=fake_mit_batch):
                recs = asyncio.run(
                    ocr_vlm.run_ocr_vlm_batch(cfg, [str(p)], out_jsonl, reader=fake_reader)
                )

            rec = recs["001.png"]
            self.assertEqual(rec["backend"], "vlm")
            self.assertEqual(rec["vlm_version"], ocr_vlm.VERSION)
            self.assertEqual(len(rec["blocks"]), 2)
            texts = [b["ja"] for b in rec["blocks"]]
            self.assertIn("海が見えるよ！", texts)
            self.assertIn("もうすぐ夏が終わる。次の駅で降りよう。", texts)
            self.assertTrue(Path(rec["mask_raw_path"]).is_file())

            # Verify run_pipeline.recognize dispatches "vlm" cleanly
            called = []

            async def fake_vlm_batch(*args, **kwargs):
                called.append((args, kwargs))
                return recs

            with patch.object(ocr_vlm, "run_ocr_vlm_batch", side_effect=fake_vlm_batch):
                P.recognize(cfg, ["001.png"], "vlm", ai_cfg=T.load_ai_config(None))
            self.assertEqual(len(called), 1)


if __name__ == "__main__":
    unittest.main()
