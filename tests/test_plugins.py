from pathlib import Path
import sys,unittest,json,tomllib,types
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import adapters as a,plugins,targets as t,discover,palette,yaml
from PIL import Image
from fixtures import fixture_folder

class PluginCases(unittest.TestCase):
    def setUp(self):
        self.root=b=self.enterContext(fixture_folder())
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
        t.write_json(b/"v/.obsidian/appearance.json",{"enabledCssSnippets":["inhue"]})
        files={
            "Typora/themes/base.user.css":".old { padding: 6px; }",
            ".wezterm.lua":"local config = {}\r\nreturn config\r\n",
            "alacritty/alacritty.toml":"[font]\nsize=14\n",
            "Everything/Everything.ini":"[Everything]\r\nnormal_background_color=#cccccc\r\noption=1\r\n",
            "Notepad++/stylers.xml":('<NotepadPlus><GlobalStyles><WidgetStyle name="Default Style" fgColor="000000" bgColor="FFFFFF" />'
                                     '<WidgetStyle name="Current line background colour" bgColor="AAAAAA" /></GlobalStyles></NotepadPlus>')}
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
        css=b/"v/.obsidian/snippets/inhue.css"
        d=self.p["dark"]
        self.assertIn("--background-modifier-border: "+d["border"],css.read_text())
        self.assertEqual(t.read_json(b/"v/.obsidian/appearance.json",{}),{"enabledCssSnippets":["inhue"]})
        for name in ("Typora/themes/base.user.css",".wezterm.lua","alacritty/alacritty.toml"):
            self.assertIn("Inhue begin",(b/name).read_text())
            self.assertIn("Inhue end",(b/name).read_text())
        search=tomllib.loads((b/"alacritty/alacritty.toml").read_text())["colors"]["search"]
        self.assertEqual(search["focused_match"]["background"],d["tertiary"])
        self.assertIn("selected_background_color="+d["accent_soft"],(b/"Everything/Everything.ini").read_text())
        self.assertIn('bgColor="'+d["elevated"][1:]+'"',(b/"Notepad++/stylers.xml").read_text())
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
        obs=b/"v/.obsidian/snippets/inhue.css"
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

    def test_legacy_blocks_and_snippet(self):
        b=self.root
        files=self.setup_files()
        old=b/"v/.obsidian/snippets/laketone.css"
        key=plugins.Target(old).key
        t.write_json(b/"v/.obsidian/appearance.json",{"enabledCssSnippets":["laketone"]})
        m=t.Manager()
        a.Adapter(m,key,self.p).owned("snippet",old,"/* LakeTone */")
        path=b/"Typora/themes/base.user.css"
        block="\n/* LakeTone begin */\nbody {}\n/* LakeTone end */\n"
        t.atomic(path,path.read_text()+block)
        m.save(plugins.Target(path).key+"/block",None,block)

        result=self.scan(self.p,{},True)
        self.assertIn("启用 inhue",result[key]["status"])
        self.assertFalse(old.exists())
        self.assertTrue(old.with_name("inhue.css").is_file())
        self.assertNotIn("LakeTone",path.read_text())
        self.assertEqual(path.read_text().count("Inhue begin"),1)
        self.scan(self.p,{"excluded":[key]},True)
        self.assertFalse(old.with_name("inhue.css").exists())
        self.scan(None,{},True)
        self.assertEqual(path.read_text(),files["Typora/themes/base.user.css"])
        self.assertEqual(t.Manager().state,{})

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
        d=self.red["dark"]
        for role,selectors in {
            "canvas":"activityBar.background titleBar.activeBackground", "surface":"editor.background terminal.background",
            "panel":"sideBar.background statusBar.background tab.inactiveBackground",
            "elevated":"input.background dropdown.background editorWidget.background",
            "border":"widget.border input.border dropdown.border panel.border sideBar.border tab.border",
            "muted":"editorLineNumber.foreground input.placeholderForeground tab.inactiveForeground",
            "accent_soft":"tab.hoverBackground list.hoverBackground","tertiary":"badge.background",
        }.items():
            for selector in selectors.split():
                self.assertEqual(out[selector],d[role],selector)
        self.assertEqual(out["terminal.ansiBrightMagenta"],palette.terminal(self.red)["brightPurple"])
        self.scan(None,{},True)
        self.assertEqual(discover.parse(path.read_text())[discover.FIELD],prev)

    def test_discovered_terminal_upgrade_and_restore(self):
        path=a.LOCAL/"Packages/OtherTerminal/LocalState/settings.json"
        profile=discover.Profile("OtherTerminal","terminal",path)
        original={"defaultProfile":"x","profiles":{"list":[],"defaults":{"padding":"4","colorScheme":"User"}},
                  "schemes":[{"name":"User"}]}
        legacy={"name":"LakeTone","blue":"#112233"}
        for update,conflict in ((False,False),(True,False),(True,True)):
            with self.subTest(update=update,conflict=conflict):
                obj=json.loads(json.dumps(original))
                obj["profiles"]["defaults"]["colorScheme"]="LakeTone"
                obj["schemes"].append(legacy)
                local={"name":"Inhue","blue":"#010203"}
                if conflict:
                    obj["schemes"].append(local)
                t.write_json(path,obj)
                t.Manager().save(profile.key,
                    dict(scheme=None,colorScheme="User",hadDefaults=True,hadSchemes=True),
                    dict(scheme=legacy,colorScheme="LakeTone",hadDefaults=True,hadSchemes=True))
                if update:
                    status=self.scan(self.p,{},True)[profile.key]["status"]
                    if conflict:
                        self.assertIn("同名",status)
                        self.assertEqual(t.read_json(path,{}),obj)
                    else:
                        doc=t.read_json(path,{})
                        self.assertEqual(doc["profiles"]["defaults"]["colorScheme"],"Inhue")
                        self.assertEqual(doc["schemes"],[{"name":"User"},palette.terminal(self.p)])
                self.scan(None,{},True)
                expected=[{"name":"User"},local] if conflict else [{"name":"User"}]
                self.assertEqual(t.read_json(path,{}),dict(original,schemes=expected))
                self.assertEqual(t.Manager().state,{})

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
