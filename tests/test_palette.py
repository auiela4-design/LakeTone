import ctypes
import sys
import unittest
from itertools import combinations
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from PIL import Image
import palette as p
import adapters
import desktop_sample as ds
import bitmap

class ColorEngine(unittest.TestCase):
    def setUp(self):
        self.im=Image.new("RGB",(80,80))
        for i,v in enumerate(("#b62343","#169058","#253aae","#f7be45")):
            self.im.paste(v,(20*i,0,20*i+20,80))

    def test_candidates_and_styles(self):
        self.assertEqual(p.STYLES, {"balanced": "雅致", "vibrant": "灵动", "muted": "素净", "fidelity": "映画"})
        self.assertEqual(p.MODES, {"dark": "墨夜", "light": "晨宣", "auto": "跟随明度"})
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

    def test_atmosphere_and_cached_selection(self):
        im = Image.new("RGB", (20, 20), "#888888")
        im.paste("#FFF4DE", (0, 0, 20, 7))
        im.paste("#101124", (0, 13, 20, 20))
        analysis = p.analyze_image(im)
        self.assertEqual(analysis["contrast_level"], "high")
        self.assertEqual(analysis["atmosphere"]["top_glow"], "#FFF4DE")
        self.assertEqual(analysis["atmosphere"]["bottom_base"], "#101124")
        q = p.palette(im)
        cached = p.choose(q["candidates"], q["sampled_count"], q["brightness"],
                          "auto", "muted", 1, q["mode"], q)
        for key, value in analysis.items():
            self.assertEqual(cached[key], value)
        for field in ("top_glow", "bottom_base", "archetype", "label"):
            changed = dict(q, atmosphere={**q["atmosphere"], field: "changed"})
            self.assertNotEqual(p.signature(q), p.signature(changed))

    def test_atmosphere_labels(self):
        for color, temperature, label in (("#FFD298", "warm", "暖雾微光"),
                                          ("#112244", "cool", "清冷幽夜"),
                                          ("#64C6AA", "cool", "青岚柔境"),
                                          ("#BD1055", "warm", "绯霞映彩"),
                                          ("#808080", "neutral", "素墨淡雅")):
            with self.subTest(color=color):
                analysis = p.analyze_image(Image.new("RGB", (1, 1), color))
                self.assertEqual(analysis["contrast_level"], "low")
                self.assertEqual(analysis["temperature"], temperature)
                self.assertAlmostEqual(analysis["mean_chroma"], p.hct(color).chroma, delta=.1)
                self.assertEqual(analysis["atmosphere"]["label"], label)
                self.assertTrue(analysis["atmosphere"]["archetype"])
        for color, expected in (("white", 100), ("black", 0)):
            self.assertEqual(p.analyze_image(Image.new("L", (2, 2), color))["brightness"], expected)

    def test_low_chroma_tone_ladder(self):
        roles = ("canvas", "surface", "panel", "elevated", "border")
        for color in ("#FF2200", "#00FF00", "#0066FF", "#FFFF00", "#808080"):
            for style in p.STYLES:
                q = p.palette(Image.new("RGB", (10, 10), color), style=style)
                for key, tones in (("dark", (6, 9, 13, 17, 24)), ("light", (98, 96, 92, 89, 82))):
                    with self.subTest(color=color, style=style, mode=key):
                        for role, tone in zip(roles, tones):
                            actual = p.hct(q[key][role])
                            self.assertAlmostEqual(actual.tone, tone, delta=.5)
                            self.assertGreaterEqual(actual.chroma, 3)
                            self.assertLessEqual(actual.chroma, 12)

    def test_reconstructed_harmonies(self):
        near = Image.new("RGB", (10, 10), "#2152BE")
        near.paste("#1949AE", (0, 0, 5, 5))
        near.paste("#757575", (5, 5, 10, 10))
        for im in [near] + [Image.new("RGB", (8, 8), c) for c in ("#2152BE", "gray", "black", "white")]:
            for style in p.STYLES:
                q = p.palette(im, style=style)
                with self.subTest(seed=q["seed"], style=style):
                    for role in ("secondary", "tertiary"):
                        self.assertGreaterEqual(p.hct(q[role]).chroma, 12)
                    for a, b in combinations(("seed", "secondary", "tertiary"), 2):
                        delta = abs(p.hct(q[a]).hue - p.hct(q[b]).hue)
                        self.assertGreaterEqual(min(delta, 360 - delta), 24)

        # Distant, chromatic samples should be retained in preference to invented hues.
        q = p.choose(["#D63325", "#AAAAAA", "#186B24", "#2059AC"], 4, 50,
                     "dark", "balanced", 0, None)
        self.assertEqual((q["secondary"], q["tertiary"]), ("#186B24", "#2059AC"))

    def test_unified_palette_and_export(self):
        q = p.palette(self.im)
        for app in (*adapters.LABELS, "window/random.exe", "auto/123"):
            self.assertIs(adapters.tailored(q, app), q)
        css = p.css(q)
        for role, value in q[q["mode"]].items():
            self.assertIn(f"--inhue-{role}: {value};", css)
        self.assertNotIn("--lake-", css)

    def test_legibility(self):
        ansi = "black red green yellow blue purple cyan white".split()
        ansi += ["bright" + k.title() for k in ansi]
        roles = ("secondary", "accent", "tertiary", "skill", "added", "removed", "warning", "info")
        for im in [self.im] + [Image.new("RGB", (8, 8), c) for c in ("#ffff00", "#0000ff", "white", "black")]:
            for style in p.STYLES:
                q = p.palette(im, style=style)
                for key in ("light", "dark"):
                    with self.subTest(style=style, mode=key, seed=q["seed"]):
                        d = q[key]
                        term = p.terminal(dict(q, mode=key))
                        self.assertEqual(term["name"], "Inhue")
                        self.assertEqual(len({term[k] for k in ansi}), 16)
                        for b in ("canvas", "surface", "panel", "selection"):
                            self.assertGreaterEqual(p.contrast(d["ink"], d[b]), 7)
                            for k in ansi:
                                self.assertGreaterEqual(p.contrast(term[k], d[b]), 4.5)
                        for b in ("canvas", "surface", "panel"):
                            for k in roles:
                                self.assertGreaterEqual(p.contrast(d[k], d[b]), 4.5)
                            self.assertGreaterEqual(p.contrast(d["muted"], d[b]), 3.5)
        self.assertAlmostEqual(p.contrast("#777777", "#FFFFFF"), 4.478, places=3)
        self.assertGreaterEqual(p.contrast(p.readable("#eeeeee",["#ffffff"],7),"#ffffff"),7)

    def test_harmonization_tracks_seed_across_zero(self):
        hue = p.hct(p.harmonize(350, 20, 55, 35)).hue
        self.assertAlmostEqual(hue, 356.6, delta=1)
        schemes = [p.scheme(dict(seed=c, mode="dark")) for c in ("#FF5500", "#1166FF", "#00AA44")]
        for role in ("added", "removed", "warning", "info"):
            self.assertGreater(len({q["dark"][role] for q in schemes}), 1)
        terminals = [p.terminal(q) for q in schemes]
        for key in terminals[0].keys() - {"name"}:
            self.assertGreater(len({term[key] for term in terminals}), 1, key)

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
