"""Offline tests for source-directed relief, spatial stability and saved recipes."""
import json
from pathlib import Path
import sys
import unittest

from PIL import Image, ImageChops, ImageDraw, ImageStat

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import palette
import scene


def landscape(light=True):
    source = Image.new("RGB", (160,160), "#e3e6e7")
    draw = ImageDraw.Draw(source)
    draw.rectangle((0,80,159,159), fill="#28404e")
    if light:
        draw.ellipse((24,20,48,44), fill="#ffb146")
    return source


class PaintingTests(unittest.TestCase):
    def test_small_coloured_light_outweighs_plain_sky_not_single_noise(self):
        p = scene.analyze(landscape())
        self.assertAlmostEqual(p["focus"][0], .225, delta=.035)
        self.assertAlmostEqual(p["focus"][1], .20, delta=.035)
        self.assertTrue(all(r < .08 for r in p["spread"]))
        self.assertGreater(p["activity"][1], p["activity"][-1])
        r, _, b = bytes.fromhex(p["highlight"][1:])
        self.assertGreater(r-b, 100)
        im = landscape(False)
        im.putpixel((31, 21), (255,178,76))
        q = scene.analyze(im)
        self.assertAlmostEqual(q["focus"][0], .5, delta=.02)
        self.assertGreater(q["spread"][0], .2)

    def test_quiet_sections_change_relief_without_changing_palette(self):
        p = palette.palette(landscape())
        q = dict(p, scene=dict(p["scene"], activity=[.0]*8))
        diff = ImageChops.difference(scene.render(p), scene.render(q))
        self.assertGreater(sum(ImageStat.Stat(diff).mean), 2.)

    def test_scaled_preview_and_background_keep_composition(self):
        p = palette.palette(landscape())
        for variant in ("terminal","preview"):
            for size in ((300,126), (120,230)):
                with self.subTest(variant=variant, size=size):
                    small = scene.render(p, size, variant)
                    large = scene.render(p, tuple(4*v for v in size), variant)
                    down = large.resize(size, Image.Resampling.LANCZOS)
                    diff = ImageChops.difference(small.convert("L"), down.convert("L"))
                    self.assertLess(ImageStat.Stat(diff).mean[0], 2.0)
                    self.assertEqual(small.tobytes(), scene.render(
                        json.loads(json.dumps(p)), size, variant).tobytes())

    def test_extreme_wide_light_has_no_stamp_edges(self):
        field = scene._illumination(900, 120, .37, .25, (.06,.06))
        row = list(field.crop((0,30,900,31)).get_flattened_data())
        self.assertLess(max(abs(a-b) for a,b in zip(row,row[1:])), 6)
        self.assertAlmostEqual(row.index(max(row))/len(row), .37, delta=.025)
        self.assertLess(row[0], 8)
        self.assertLess(row[-1], 8)

    def test_legacy_recipe_remains_renderable(self):
        p = palette.palette(landscape())
        p["scene"].pop("spread")
        p["scene"].pop("activity")
        p["scene"]["version"] = 1
        self.assertEqual(scene.render(p,(201,190),"terminal").size, (201,190))
        self.assertFalse("spread" in p["scene"])


if __name__ == "__main__":
    unittest.main()
