"""Isolated VS Code user-settings scenarios. Never launch VS Code or touch real profiles."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import adapters
import discover
from fixtures import fixture_folder
import palette
import targets as t
import vscode_theme as vs


class VscodeThemeTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(fixture_folder())
        self.enterContext(patch.object(adapters, "ROAM", root / "Roaming"))
        self.enterContext(patch.object(adapters, "LOCAL", root / "Local"))
        self.enterContext(patch.object(adapters, "USER", root))
        self.enterContext(patch.object(t, "DATA", root / "Inhue"))
        self.enterContext(patch.object(t, "high_contrast", return_value=False))
        self.enterContext(patch("psutil.process_iter", return_value=[]))
        self.path = adapters.ROAM / "Code/User/settings.json"
        self.p = palette.scheme({"seed":"#4057C9","mode":"dark"})
        self.alt = palette.scheme({"seed":"#DB8525","mode":"light"})

    def apply(self, p, path=None):
        path = path or self.path
        text = path.read_bytes().decode("utf-8-sig")
        profile = discover.Profile(path.parent.parent.name, "editor", path)
        return discover.apply_profile(t.Manager(), profile, discover.parse(text), text, p)

    def doc(self):
        return discover.parse(self.path.read_bytes().decode("utf-8-sig"))

    def test_jsonc_roundtrip_preserves_advanced_user_rules_and_excluded_profile(self):
        original = """{
  // Keep settings on disk, including comments and uncertainty about current theme
  "workbench.colorTheme": "One",
  "workbench.colorCustomizations": {
    "editor.foreground":"#001122", /* light */
    "[One]": {"editor.background":"#001100"},
    "editor.findMatchBackground":"#ffff00",
  },
  "editor.tokenColorCustomizations": {
    // valid font-style object, do not replace
    "comments":{"foreground":"#405577","fontStyle":"italic"},
    "textMateRules":[{"scope":"string", "settings":{"fontStyle":"bold"}}],
  },
  "editor.semanticTokenColorCustomizations": {
    "enabled":true,
    "rules":{"variable.readonly":"#FFFFFF", "method":{"bold":true},},
  },
  "editor.fontSize": 19,
}""".replace("\n","\r\n").encode("utf-8-sig")
        named = self.path.parent / "profiles/one/settings.json"
        other = adapters.ROAM / "Code - Insiders/User/settings.json"
        t.atomic(self.path, original)
        t.atomic(named, '{"editor.fontSize":30}')
        t.atomic(other, '{}')
        excluded = discover.Profile("Code - Insiders", "editor", other).key
        result = discover.Discovery().scan(self.p, {"excluded":[excluded]}, True)
        self.assertIn("待确认", result[discover.Profile("Code","editor",self.path).key]["status"])
        self.assertEqual(named.read_bytes(), b'{"editor.fontSize":30}')
        self.assertEqual(other.read_bytes(), b'{}')
        raw = self.path.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        self.assertIn(b"/* light */",raw)
        self.assertIn(b"// valid font-style",raw)
        doc = self.doc()
        self.assertEqual(doc[vs.WORKBENCH]["editor.findMatchBackground"], "#ffff00")
        self.assertEqual(doc[vs.WORKBENCH]["[One]"], {"editor.background":"#001100"})
        self.assertEqual(doc[vs.SYNTAX]["comments"]["fontStyle"],"italic")
        self.assertEqual(doc[vs.SEMANTIC]["rules"]["method"],{"bold":True})
        self.assertIn("function", doc[vs.SEMANTIC]["rules"])
        self.assertIn("diffEditor.insertedTextBackground", doc[vs.WORKBENCH])
        self.assertEqual(doc["editor.fontSize"],19)
        self.apply(self.alt)
        self.apply(None)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(t.Manager().state, {})

    def test_numeric_contrast_and_no_private_background_hack(self):
        for p in (self.p, self.alt):
            d = p[p["mode"]]
            syntax, semantic = vs.tokens(p)
            for color in (*syntax.values(), *semantic.values()):
                for bg in ("surface", "selection", "accent_soft"):
                    self.assertGreaterEqual(palette.contrast(color, d[bg]), 4.5)
            for k,v in vs.layers(p).items():
                self.assertRegex(v, r"^#[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?$")
                self.assertNotIn("backgroundImage", k)

    def test_repeated_sync_is_idle_and_off_on_does_not_grow(self):
        raw = b'{"workbench.colorCustomizations":{/*initial*/}, "editor.fontSize":12,}'
        t.atomic(self.path,raw)
        for _ in range(3):
            self.apply(self.p)
            with patch.object(t, "atomic", side_effect=AssertionError("spurious write")):
                self.apply(self.p)
            self.apply(None)
            self.assertEqual(self.path.read_bytes(), raw)

    def test_manual_change_retained_and_unrelated_settings_recovered(self):
        t.atomic(self.path, '{"editor.semanticTokenColorCustomizations":{"enabled":false}}')
        self.apply(self.p)
        settings = self.doc()
        settings[vs.SYNTAX]["strings"] = "#aa3366"
        del settings[vs.SEMANTIC]["rules"]["method"]
        settings["editor.fontSize"] = 21
        t.write_json(self.path, settings)
        self.assertIn("手动", self.apply(self.alt))
        self.assertEqual(settings, self.doc())
        self.assertIn("手动", self.apply(None))
        self.assertEqual(self.doc(), {vs.SYNTAX:{"strings":"#aa3366"},
                                     vs.SEMANTIC:{"enabled":False}, "editor.fontSize":21})

    def test_upgrade_legacy_flat_ledger_and_no_profile_write(self):
        t.atomic(self.path, '{"workbench.colorCustomizations":{"editor.background":"#111111"}}')
        profile = discover.Profile("Code","editor",self.path)
        t.Manager().save(profile.key, {"existed":False,"colors":{}},
                        {"existed":True,"colors":{"editor.background":"#111111"}})
        self.apply(self.p)
        self.assertIn(vs.SYNTAX,self.doc())
        self.apply(None)
        self.assertEqual(self.doc(),{})
        for path in (self.path.parent / "profiles/secondary/settings.json",
                     adapters.USER / "some-project/.vscode/settings.json"):
            t.atomic(path,"{}")
            self.assertIn("未改",self.apply(self.p,path))
            self.assertEqual(path.read_bytes(),b"{}")

    def test_atomic_conflict_retains_recovery_point(self):
        t.atomic(self.path, '{"empty": true}')
        self.apply(self.p)
        before = t.Manager().state
        atomic = t.atomic
        def replace(path, *args, **kwargs):
            if path == self.path:
                path.write_bytes(path.read_bytes().replace(b'"empty": true', b'"empty": false'))
            atomic(path,*args,**kwargs)
        with patch.object(t,"atomic",side_effect=replace), self.assertRaises(RuntimeError):
            self.apply(self.alt)
        self.assertEqual(t.Manager().state,before)
        self.apply(None)
        self.assertEqual(self.doc(),{"empty":False})

    def test_comment_around_removed_property_remains_valid_and_unambiguous(self):
        for text in ('{"gone" /*a*/ : null /*b*/,}', '{"keep":true, "gone":0,}', '{"gone":0, "keep":true}'):
            out=vs._edit(text, {"gone":vs.MISSING})
            self.assertEqual(discover.parse(out), {k:v for k,v in discover.parse(text).items() if k!="gone"})
            if "/*a*/" in text:
                self.assertIn("/*a*/",out)
                self.assertIn("/*b*/",out)
        t.atomic(self.path, '{"editor.semanticTokenColorCustomizations":{"rules":"not an object"}}')
        raw=self.path.read_bytes()
        with self.assertRaises(ValueError):
            self.apply(self.p)
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertFalse(t.Manager().state)
