"""Offline scene regressions. No desktop, user config or Windows APIs required."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageChops, ImageFilter, ImageStat

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import palette
import scene


def stripe(horizontal):
    im = Image.new("RGB", (160, 160), "#233857")
    im.paste("#F7CB91", (0, 0, 160, 80) if horizontal else (0, 0, 80, 160))
    return im


def energy(im):
    """Compare the average spatial changes across columns vs across rows."""
    im = im.convert("L").filter(ImageFilter.GaussianBlur(2))
    x, y = im.size
    a = im.crop((0, 0, x - 4, y - 4))
    dx = ImageChops.difference(a, im.crop((4, 0, x, y - 4)))
    dy = ImageChops.difference(a, im.crop((0, 4, x - 4, y)))
    return ImageStat.Stat(dx).mean[0], ImageStat.Stat(dy).mean[0]


class SceneTest(unittest.TestCase):
    def test_same_histogram_different_geometry(self):
        a, b = stripe(True), stripe(False)
        self.assertEqual(a.histogram(), b.histogram())
        p, q = palette.palette(a), palette.palette(b)
        self.assertEqual(p["seed"], q["seed"])
        self.assertEqual(p["scene"]["orientation"], "horizontal")
        self.assertEqual(q["scene"]["orientation"], "vertical")
        self.assertNotEqual(p["scene"]["id"], q["scene"]["id"])
        # Even when all non-scene parameters are literally identical.
        q = dict(p, scene=q["scene"])
        self.assertNotEqual(palette.signature(p), palette.signature(q))
        for variant in ("preview", "terminal"):
            with self.subTest(variant=variant):
                x, y = energy(scene.render(p, (256, 256), variant))
                self.assertGreater(y, 1.5 * x)
                x, y = energy(scene.render(q, (256, 256), variant))
                self.assertGreater(x, 1.5 * y)

    def test_light_follows_source_and_recipe_survives_recolour(self):
        for x in (18, 118):
            im = Image.new("RGB", (160, 96), "#152D45")
            im.paste("#FFD38F", (x, 12, x+24, 36))
            p = palette.palette(im)
            self.assertAlmostEqual(p["scene"]["focus"][0], (x+12)/160, delta=.05)
            self.assertAlmostEqual(p["scene"]["focus"][1], .25, delta=.05)
            cached = json.loads(json.dumps(p))
            q = palette.choose(p["candidates"], p["sampled_count"], p["brightness"],
                               "light", "muted", 1, p["mode"], cached)
            self.assertEqual(p["scene"], q["scene"])
            self.assertEqual(scene.render(p, (320, 192)).tobytes(),
                             scene.render(cached, (320, 192)).tobytes())

    def test_terminal_text_contrast_on_every_output_colour(self):
        for mode in ("dark", "light"):
            for style in palette.STYLES:
                p = palette.palette(stripe(True), mode, style)
                t = palette.terminal(p)
                image = scene.render(p, (240, 150), "terminal")
                colours = image.getcolors(maxcolors=256)
                self.assertGreater(len(colours), 12)
                for _, pixel in colours:
                    bg = "#" + bytes(pixel).hex()
                    for k, v in t.items():
                        if k in ("name", "background", "selectionBackground"):
                            continue
                        minimum = 7 if k == "foreground" else 3 if k == "cursorColor" else 4.5
                        self.assertGreaterEqual(palette.contrast(v, bg), minimum, (mode, style, k, bg))

    def test_monochrome_and_legacy_palette(self):
        for colour in ("black", "white", "#777777"):
            p = palette.palette(Image.new("RGB", (1, 1), colour))
            self.assertEqual(p["scene"]["orientation"], "diffuse")
            p.pop("scene")
            for size in [(1, 1), (60, 180), (384, 120)]:
                self.assertEqual(scene.render(p, size, "terminal").size, size)
        for bad in [(0, 1), (20000, 20000), (1, -1)]:
            with self.assertRaises(ValueError):
                scene.render(p, bad)

    def test_redirected_asset_root_is_rejected_before_creation(self):
        p = palette.palette(stripe(True))
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            link = root / "alias"
            try:
                link.symlink_to(root, target_is_directory=True)
            except OSError:
                self.skipTest("Directory symlink creation is restricted")
            for bad in (link, link / "unwanted"):
                with self.assertRaises(OSError):
                    scene.ensure_asset(p, bad, (60, 60))
            self.assertEqual(list(root.iterdir()), [link])

    def test_cache_limit_preserves_referenced_assets(self):
        p = palette.palette(stripe(True))
        with tempfile.TemporaryDirectory() as name:
            old = scene.ensure_asset(p, name, (120, 80))
            data = old.read_bytes()
            with patch.object(scene, "_CACHE_LIMIT", len(data)):
                self.assertEqual(scene.ensure_asset(p, name, (120, 80)), old)
                with self.assertRaises(OSError):
                    scene.ensure_asset(p, name, (140, 80))
            self.assertEqual(list(Path(name).iterdir()), [old])
            self.assertEqual(old.read_bytes(), data)

    def test_cache_roundtrip_and_damage_recovery(self):
        p = palette.palette(stripe(False))
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "图像 目录"
            path = scene.ensure_asset(p, root, (160, 90))
            self.assertTrue(path.is_absolute())
            orig = path.read_bytes()
            with patch.object(scene, "render", side_effect=AssertionError("cache miss")):
                self.assertEqual(scene.ensure_asset(dict(p, scene_asset="old"), root, (160, 90)), path)
            self.assertNotEqual(scene.ensure_asset(p, root, (90, 160)), path)
            self.assertNotEqual(scene.ensure_asset(p, root, (160, 90), "preview"), path)
            self.assertNotEqual(scene.ensure_asset(dict(p, mode="light"), root, (160, 90)), path)
            path.write_bytes(b"interrupted image")
            self.assertEqual(scene.ensure_asset(p, root, (160, 90)), path)
            self.assertEqual(path.read_bytes(), orig)
            with patch("scene.os.replace", side_effect=OSError("busy")):
                with self.assertRaises(OSError):
                    scene.ensure_asset(p, root, (162, 99))
            self.assertEqual(path.read_bytes(), orig)
            self.assertEqual(list(root.glob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
