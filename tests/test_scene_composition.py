"""Cloud and Windows regressions for the third scene recipe, with synthetic inputs."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageStat

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import palette
import scene


def fixture(kind):
    a,b,c = "#1A3653","#FFC181","#507891"
    im = Image.new("RGB",(240,160),a)
    draw = ImageDraw.Draw(im)
    if kind == "horizon":
        draw.rectangle((0,0,239,79),fill=b)
    elif kind == "opening":
        draw.rectangle((0,0,119,159),fill=b)
    elif kind == "slash":
        draw.polygon([(0,0),(239,159),(239,0)],fill=b)
    elif kind in ("lights","reflected"):
        for x,y in ((45,40),(195,120)):
            if kind == "reflected":
                y = 160-y
            draw.ellipse((x-17,y-17,x+17,y+17),fill=b)
    elif kind == "mountains":
        draw.rectangle((0,0,239,159),fill=c)
        draw.ellipse((168,26,198,56),fill=b)
        draw.polygon([(0,92),(54,61),(102,92),(151,80),(189,106),(240,76),(240,160),(0,160)],fill=a)
    elif kind == "city":
        for i in range(18):
            draw.rectangle((i*13,35+(i%3)*4+(i*13)%47,i*13+10,160),fill=c if i%2 else "#407189")
        for i in range(14):
            draw.rectangle((86+i*7,15+(i*11)%34,86+i*7+2,100),fill="#19304F")
        draw.rectangle((145,38,153,103),fill=b)
    else:
        raise ValueError(kind)
    return im


def delta(a,b):
    def gray(pic):
        return pic.convert("L").filter(ImageFilter.GaussianBlur(3))
    return ImageStat.Stat(ImageChops.difference(gray(a),gray(b))).mean[0]


class StructureTests(unittest.TestCase):
    def test_two_lights_with_same_center_have_distinct_layouts(self):
        a,b = fixture("lights"),fixture("reflected")
        self.assertEqual(a.histogram(),b.histogram())
        p = palette.palette(a)
        q = dict(p,scene=scene.analyze(b))
        for x,y in zip(p["scene"]["focus"],q["scene"]["focus"]):
            self.assertAlmostEqual(x,y,delta=.01)
        for theme in (p,q):
            self.assertEqual(len(theme["scene"]["lights"]),2)
            self.assertEqual(theme["scene"]["orientation"],"diffuse")
        for mode in ("dark","light"):
            first,second = [scene.render(dict(t,mode=mode),(360,220),"terminal") for t in (p,q)]
            self.assertGreater(delta(first,second),5.)
            # The right bright island follows the input, not its global centroid.
            for asset,y in ((first,165),(second,55)):
                def level(cy):
                    return ImageStat.Stat(asset.crop((285,cy-10,305,cy+10)).convert("L")).mean[0]
                self.assertGreater(level(y)-level(220-y),14)

    def test_structural_branches_and_restored_recipe(self):
        for source,kind in (("horizon","horizontal"),("opening","vertical"),
                            ("slash","diagonal"),("mountains","horizontal"),("city","vertical")):
            with self.subTest(source=source):
                p = palette.palette(fixture(source))
                self.assertEqual(p["scene"]["orientation"],kind)
                self.assertEqual(p["scene"]["version"],3)
                restored = json.loads(json.dumps(p))
                self.assertEqual(scene.render(p).tobytes(),scene.render(restored).tobytes())
                previous = dict(p["scene"],version=2)
                previous.pop("lights")
                self.assertEqual(scene.render(dict(p,scene=previous),(110,75)).size,(110,75))

    def test_content_area_gradient_has_no_hard_cut(self):
        for dark in (False,True):
            field = Image.new("L",(800,10),200 if dark else 50)
            row = list(scene._reading_zone(field,dark).crop((0,0,800,1)).get_flattened_data())
            self.assertGreater(abs(row[-1]-row[0]),25)
            self.assertLessEqual(max(abs(a-b) for a,b in zip(row,row[1:])),2)
            self.assertEqual(row[-1],field.getpixel((0,0)))

    def test_all_possible_terminal_colours_in_each_drawing_branch(self):
        for source in ("horizon","opening","slash","lights"):
            p = palette.palette(fixture(source))
            for mode in ("dark","light"):
                with self.subTest(source=source,mode=mode):
                    q = dict(p,mode=mode)
                    scheme = palette.terminal(q)
                    lut = scene._colours(q,q["scene"],True)
                    self.assertEqual(len(lut),768)
                    pixels = ["#"+bytes(lut[i:i+3]).hex() for i in range(0,768,3)]
                    edge = (max if mode == "dark" else min)(pixels,key=palette.luminance)
                    for key,value in scheme.items():
                        if key in ("name","background","selectionBackground"):
                            continue
                        minimum = {"foreground":7.,"cursorColor":3.}.get(key,4.5)
                        self.assertGreaterEqual(palette.contrast(value,edge),minimum,(key,edge))
                    # Graphic variation must not be just texture or a hash.
                    image = scene.render(q,(320,200),"terminal").convert("L")
                    self.assertGreater(ImageStat.Stat(image.filter(ImageFilter.GaussianBlur(3))).stddev[0],7.)

    def test_v2_cache_survives_but_cannot_mask_regeneration(self):
        p = palette.palette(fixture("city"))
        with tempfile.TemporaryDirectory() as root:
            with patch.object(scene,"_VERSION",2):
                old = scene.ensure_asset(p,root,(280,140))
                before = old.read_bytes()
            current = scene.ensure_asset(p,root,(280,140))
            self.assertNotEqual(old,current)
            self.assertEqual(before,old.read_bytes())
            with patch.object(scene,"render",side_effect=AssertionError("cache miss")):
                self.assertEqual(scene.ensure_asset(p,root,(280,140)),current)
