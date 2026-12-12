import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from PIL import Image
import palette as p
import adapters
import desktop_sample as ds
import bitmap
import ctypes

class ColorEngine(unittest.TestCase):
    def setUp(self):
        self.im=Image.new("RGB",(80,80))
        for i,v in enumerate(("#b62343","#169058","#253aae","#f7be45")):
            self.im.paste(v,(20*i,0,20*i+20,80))

    def test_candidates_and_styles(self):
        colors=p.palette(self.im)
        self.assertEqual(colors["sampled_count"],4)
        self.assertEqual(len(set(colors["candidates"])),4)
        for idx,seed in enumerate(colors["candidates"]):
            q=p.palette(self.im,candidate=idx)
            self.assertEqual(q["seed"],seed)
            self.assertEqual(len({seed,q["secondary"],q["tertiary"]}),3)
        self.assertEqual(len({p.palette(self.im,style=k)["dark"]["accent"] for k in p.STYLES}),4)
        solid=p.palette(Image.new("RGB",(8,8),"#222222"))
        self.assertEqual(solid["sampled_count"],1)
        self.assertEqual(len(set(solid["candidates"])),4)

    def test_legibility(self):
        for im in [self.im]+[Image.new("RGB",(8,8),c) for c in ("#ffff00","#0000ff","white","black")]:
            for style in p.STYLES:
                palette=p.palette(im,style=style)
                for app in (*adapters.LABELS,"window/random.exe","auto/123"):
                    item=adapters.tailored(palette,app)
                    for key in ("light","dark"):
                        d=item[key]
                        for b in ("surface","panel","selection"):
                            self.assertGreaterEqual(p.contrast(d["ink"],d[b]),7)
                        for k in ("secondary","accent","skill"):
                            for b in ("surface","panel"):
                                self.assertGreaterEqual(p.contrast(d[k],d[b]),4.5)
        self.assertGreaterEqual(p.contrast(p.readable("#eeeeee",["#ffffff"],7),"#ffffff"),7)

    def test_auto_hysteresis(self):
        for before in ("dark","light"):
            for n in (42,50,58):
                self.assertEqual(p.resolve_mode("auto",n,before),before)
            self.assertEqual(p.resolve_mode("auto",41.9,before),"dark")
            self.assertEqual(p.resolve_mode("auto",58.1,before),"light")
            self.assertEqual(p.resolve_mode(before,100),before)

    def test_capture_guard(self):
        with patch.object(ds,"render") as render:
            self.assertIsNone(ds.capture(None))
            self.assertFalse(ds.eligible(0,0,"fake"))
            render.assert_not_called()
        with bitmap.dib(4,4) as (dc,ptr):
            self.assertTrue(dc and ptr)
            ctypes.memset(ptr,0,64)
