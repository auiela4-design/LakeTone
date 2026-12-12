from pathlib import Path
import tempfile,sys,unittest,json,tomllib,types
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import adapters as a,plugins,targets as t,discover,palette,yaml
from PIL import Image

class PluginCases(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=b=Path(tmp.name)
        for m in (patch.multiple(a,USER=b,LOCAL=b,ROAM=b),patch.object(t,"DATA",b/"data"),
                  patch.object(t,"high_contrast",return_value=False),patch("psutil.process_iter",return_value=[])):
            m.start()
            self.addCleanup(m.stop)
        self.p=palette.palette(Image.new("RGB",(16,16),"orange"))
        self.red=palette.palette(Image.new("RGB",(16,16),"red"))
        t.export(self.p)
        self.scan=discover.Discovery().scan

    def setup_files(self):
        b=self.root
        t.write_json(b/"obsidian/obsidian.json",{"vaults":{"local":{"path":str(b/"v")}}})
        t.write_json(b/"v/.obsidian/appearance.json",{"enabledCssSnippets":["laketone"]})
        files={
            "Typora/themes/base.user.css":".old { padding: 6px; }",
            ".wezterm.lua":"local config = {}\r\nreturn config\r\n",
            "alacritty/alacritty.toml":"[font]\nsize=14\n",
            "Everything/Everything.ini":"[Everything]\r\nnormal_background_color=#cccccc\r\noption=1\r\n",
            "Notepad++/stylers.xml":'<NotepadPlus><GlobalStyles><WidgetStyle name="Default Style" fgColor="000000" bgColor="FFFFFF" /></GlobalStyles></NotepadPlus>'}
        for path,contents in files.items():
            t.atomic(b/path,contents)
        return files

    def test_registration_and_byte_exact_restore(self):
        b=self.root
        files=self.setup_files()
        entries=self.scan(self.p,{},True)
        self.assertEqual({v["plugin"] for v in entries.values()},
                         {"obsidian","alacritty","typora","wezterm","everything","notepad"})
        for obj in a.REGISTRY.values():
            self.assertTrue(obj.id and obj.description and obj.label)
        for path,raw in files.items():
            self.assertNotEqual((b/path).read_bytes(),raw.encode(),path)
        css=b/"v/.obsidian/snippets/laketone.css"
        self.assertIn("--background-primary",css.read_text())
        self.assertEqual(t.read_json(b/"v/.obsidian/appearance.json",{}),{"enabledCssSnippets":["laketone"]})
        self.assertIn("colors",tomllib.loads((b/"alacritty/alacritty.toml").read_text()))
        self.scan(self.red,{},True)
        self.scan(self.p,{"excluded":list(entries)},True)
        self.assertFalse(css.exists())
        for path,raw in files.items():
            self.assertEqual((b/path).read_bytes(),raw.encode(),path)
        self.assertEqual(t.Manager().state,{})
        self.scan(self.p,{},True)
        self.scan(None,{},True)
        self.assertEqual(t.Manager().state,{})
        for path,raw in files.items():
            self.assertEqual((b/path).read_bytes(),raw.encode(),path)

    def test_preserve_edits_and_decline_ambiguous(self):
        b=self.root
        self.setup_files()
        path=b/"Typora/themes/base.user.css"
        obs=b/"v/.obsidian/snippets/laketone.css"
        t.atomic(obs,"existing")
        t.atomic(b/".wezterm.lua","return { font_size=13 }")
        entries=self.scan(self.p,{},True)
        self.assertTrue(any("同名" in x["status"] or "已有" in x["status"] for x in entries.values()))
        path.write_text(path.read_text().replace("--bg-color","--user-custom"),encoding="utf8")
        after=path.read_bytes()
        self.scan(self.red,{},True)
        self.scan(None,{},True)
        self.assertEqual(path.read_bytes(),after)
        self.assertEqual(obs.read_text(),"existing")
        self.assertEqual((b/".wezterm.lua").read_text(),"return { font_size=13 }")

    def test_profiles_and_exports(self):
        for root,name in (("Google/Chrome","Default"),("Microsoft/Edge","Default"),("Microsoft/Edge","Profile 3"),
                          ("Chromium","Guest Profile")):
            t.atomic(self.root/root/"User Data"/name/"Preferences","{}")
        self.assertEqual(discover.browsers(),{"Chrome":["Default"],"Edge":["Default","Profile 3"]})
        self.assertEqual(t.read_json(t.DATA/"tokens.json",{})["dark"]["ink"]["$value"]["hex"],self.p["dark"]["ink"])
        self.assertEqual(len([k for k in yaml.safe_load((t.DATA/"base16.yaml").read_text()) if k.startswith("base")]),16)
        self.assertTrue((t.DATA/"Chromium/manifest.json").is_file())

    def test_editor_migration(self):
        path=a.ROAM/"Code/User/settings.json"
        prev={"editor.foreground":"#010101","button.background":"#424242","[Test]":{"a":1}}
        t.write_json(path,{discover.FIELD:prev})
        old={"editor.foreground":"#ABCABC"}
        with patch("discover.editor_colors",return_value=old):
            self.scan(self.p,{},True)
        self.scan(self.red,{},True)
        out=discover.parse(path.read_text())[discover.FIELD]
        self.assertEqual(len([k for k in out if k.startswith("terminal.ansi")]),16)
        self.assertIn("tab.hoverBackground",out)
        self.scan(None,{},True)
        self.assertEqual(discover.parse(path.read_text())[discover.FIELD],prev)

    def test_busy_apps_are_not_written(self):
        self.setup_files()
        path=self.root/"Everything/Everything.ini"
        original=path.read_bytes()
        running=[types.SimpleNamespace(info={"name":"Everything.exe"})]
        with patch("psutil.process_iter",return_value=running):
            self.scan(self.p,{},True)
        self.assertEqual(path.read_bytes(),original)
        self.scan(self.p,{},True)
        self.assertNotEqual(path.read_bytes(),original)
        self.scan(None,{},True)
        self.assertEqual(path.read_bytes(),original)

    def test_ledger_race_and_links(self):
        m1,m2=t.Manager(),t.Manager()
        m1.save("one",{},{"x":3})
        with self.assertRaises(OSError):
            m2.save("other",{},{"x":4})
        self.assertNotIn("other",t.Manager().state)
        with patch.object(t,"linked",return_value=True):
            with self.assertRaises(OSError):
                t.atomic(self.root/"bad.txt","no")

    def test_partial_editor_restore(self):
        path=a.ROAM/"Code/User/settings.json"
        t.write_json(path,{discover.FIELD:{"editor.background":"#001122","x":1}})
        self.scan(self.p,{},True)
        settings=t.read_json(path,{})
        settings[discover.FIELD]["terminal.ansiBlue"]="#333333"
        t.write_json(path,settings)
        self.scan(None,{},True)
        self.assertEqual(t.read_json(path,{})[discover.FIELD],
                         {"editor.background":"#001122","x":1,"terminal.ansiBlue":"#333333"})
        self.assertEqual(t.Manager().state,{})

    def test_high_contrast_no_changes(self):
        files=self.setup_files()
        with patch.object(t,"high_contrast",return_value=True):
            self.assertFalse(self.scan(self.p,{},True))
            with self.assertRaises(RuntimeError):
                t.Manager().sync(self.p,t.prefs())
        self.assertFalse(t.Manager().state)
        for name,raw in files.items():
            self.assertEqual((self.root/name).read_bytes(),raw.encode())
