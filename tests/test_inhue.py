"""Windows integration tests. All adapters point to temporary fixtures."""
from pathlib import Path
from copy import deepcopy
import sys
import unittest
from unittest.mock import patch
import configparser
import json
import tomllib
from xml.etree import ElementTree as ET

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from PIL import Image
import palette as p
import targets as t
if __package__:
    from .fixtures import fixture_folder
else:
    from fixtures import fixture_folder
import adapters as a
import sync

def luminance(color):
    def lin(v):
        return v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4
    return sum(lin(n/255)*factor for n,factor in zip(a.rgb(color),[.2126,.7152,.0722]))

def contrast(x,y):
    l,r=sorted([luminance(x),luminance(y)])
    return (r+.05)/(l+.05)

class ThemeTest(unittest.TestCase):
    def setUp(self):
        self.base=b=self.enterContext(fixture_folder())
        self.reg={("Console","ScreenColors"):[4,7],(t.PERSONAL,"AppsUseLightTheme"):[4,1]}
        self.initial=deepcopy(self.reg)
        def put(k,n,v):
            if v is None:
                self.reg.pop((k,n),None)
            else:
                self.reg[k,n]=v
        for env in (patch.multiple(a,USER=b,LOCAL=b,ROAM=b),
                    patch.multiple(t,DATA=b/"data",CONFIG=b/"config.toml",TERMINAL=b/"terminal.json",
                                   high_contrast=lambda:False,broadcast=lambda:None,reg_set=put,
                                   reg_get=lambda k,n:self.reg.get((k,n))),
                    patch("psutil.process_iter",return_value=[])):
            env.start()
            self.addCleanup(env.stop)
        t.CONFIG.write_bytes(b'[desktop]\r\nconversationDetailMode = "STEPS_COMMANDS" # keep\r\n[unrelated]\r\nvalue = 12\r\n')
        t.write_json(t.TERMINAL,{"profiles":{"defaults":{"colorScheme":"Legacy","padding":"4"}},"schemes":[{"name":"Legacy"}]})
        t.atomic(b/"obs-studio/user.ini","[Appearance]\nFontScale=10\n[Basic]\nProfile=One\n")
        t.atomic(b/"io.github.clash-verge-rev.clash-verge-rev/verge.yaml","theme_mode: system\ntheme_setting: null\nunchanged: 9\n")
        t.write_json(b/"com.follow/clash/shared_preferences.json",{"flutter.config":json.dumps({"themeProps":{"primaryColor":None},"x":2})})
        t.write_json(b/".gemini/config/config.json",{"userSettings":{"themeMode":"THEME_MODE_LIGHT"}})
        t.write_json(b/"Google/Chrome/User Data/Default/Preferences",{"browser":{"theme":{"saved_local_theme":"test"}}})
        for app in ("FindMyMouse","FancyZones"):
            t.write_json(b/f"Microsoft/PowerToys/{app}/settings.json",{"properties":{"unrelated":2}})
        self.a=b/"blue.jpg"
        self.b=b/"red.png"
        Image.new("RGB",(200,150),(35,93,206)).save(self.a)
        Image.new("RGB",(70,160),(245,164,151)).save(self.b)
        self.blue=p.palette(self.a)
        self.red=p.palette(self.b)

    def sync(self,colors,opt=None):
        if colors:
            t.export(colors)
        result=t.Manager().sync(colors,opt or t.prefs())
        self.assertFalse(any(x.startswith("失败") for x in result.values()),result)
        return result

    def test_equal_targets_and_one_shot_adopt(self):
        m=t.Manager()
        key=t.ACC+"|AccentColorMenu"
        m.registry("windows",{key:t.dw(1)})
        self.reg[t.ACC,"AccentColorMenu"]=t.dw(2)
        m.registry("windows",{key:t.dw(2)})
        self.assertEqual(t.Manager().state["windows"]["last"][key],t.dw(2))
        path=self.base/"fixture.ini"
        t.atomic(path,"Color=before\n")
        edit=a.Adapter(m,"fixture",self.blue)
        edit.item(path,"Color","blue")
        t.atomic(path,"Color=red\n")
        edit.item(path,"Color","red")
        self.assertEqual(t.Manager().state["fixture/Color"]["last"],"Color=red")
        verge=a.REGISTRY["verge"].config()
        t.atomic(verge,"theme_mode: system\ntheme_setting: {custom: true}\n")
        opts={"verge":True}
        self.assertIn("已有",m.sync(self.blue,opts,only={"verge"})["verge"])
        m.sync(self.blue,opts,only={"verge"},adopt={"verge"})
        self.assertIn("custom",m.state["verge/theme"]["original"][1])
        t.atomic(verge,"theme_mode: system\ntheme_setting: {manual: true}\n")
        self.assertIn("保留",m.sync(self.red,opts,only={"verge"})["verge"])

    def test_hue_changes_without_brightness_switch(self):
        self.assertEqual("dark",self.red["mode"])
        self.assertEqual(self.blue["mode"],self.red["mode"])
        self.assertNotEqual(self.blue["dark"]["accent"],self.red["dark"]["accent"])
        self.assertGreater(self.red["brightness"],55)
        self.assertLess(self.blue["brightness"],50)
        for gray in ("white","black","gray"):
            Image.new("RGB",(60,60),gray).save(self.b)
            seed=p.palette(self.b)
            for mood in ("light","dark"):
                self.assertLess(max(a.rgb(seed[mood]["accent"]))-min(a.rgb(seed[mood]["accent"])),28)

    def test_shared_palette_across_all_apps(self):
        for palette in (self.blue,self.red):
            for name in (*a.LABELS,"auto/new-ide","window/custom.exe","unknown"):
                self.assertIs(a.tailored(palette,name),palette)
                for mode in ("dark","light"):
                    d=a.tailored(palette,name)[mode]
                    self.assertGreaterEqual(contrast(d["ink"],d["surface"]),10)
                    self.assertGreaterEqual(contrast(d["accent"],d["surface"]),4.5)
                    self.assertGreaterEqual(contrast(d["ink"],d["selection"]),4.5)
            t.export(palette)
            themes=t.read_json(t.DATA/"themes.json",{})
            self.assertEqual(set(themes),set(a.LABELS))
            self.assertTrue(all(d==palette[palette["mode"]] for d in themes.values()))

    def test_two_wallpapers_and_restore(self):
        original=t.CONFIG.read_bytes()
        first=self.sync(self.blue)
        self.assertEqual(first["obs"],"已写入主题")
        self.assertEqual(self.reg[t.PERSONAL,"AppsUseLightTheme"],[4,0])
        self.assertEqual(len(bytes.fromhex(self.reg[t.ACC,"AccentPalette"][1])),32)
        self.assertEqual(len(ET.parse(self.base/"Microsoft/Templates/Document Themes/Theme Colors/Inhue.xml").getroot()),12)
        oldobs=(self.base/"obs-studio/themes/Inhue.ovt").read_text()
        self.sync(self.red)
        self.assertNotEqual(oldobs,(self.base/"obs-studio/themes/Inhue.ovt").read_text())
        self.assertEqual(t.config_slice(t.CONFIG.read_text())["appearanceDarkChromeTheme"]["accent"],self.red["dark"]["accent"])
        self.assertEqual(t.term_slice(t.TERMINAL.read_text())["scheme"],"Inhue")
        self.assertEqual(t.read_json(t.TERMINAL,{})["profiles"]["defaults"]["padding"],"4")
        self.assertEqual(json.loads(t.read_json(self.base/"com.follow/clash/shared_preferences.json",{})["flutter.config"])["x"],2)
        self.sync(None)
        self.assertFalse(t.Manager().state)
        self.assertEqual(t.CONFIG.read_bytes(),original)
        self.assertEqual(t.term_slice(t.TERMINAL.read_text())["scheme"],"Legacy")
        self.assertEqual(self.initial,self.reg)
        for path in ("obs-studio/themes/Inhue.ovt","mintty/config",".idlerc/config-main.cfg",".idlerc/config-highlight.cfg"):
            self.assertFalse((self.base/path).exists(),path)
        self.assertEqual(t.read_json(self.base/".gemini/config/config.json",{}),{"userSettings":{"themeMode":"THEME_MODE_LIGHT"}})

    def test_fixed_base_and_app_mode_opt_out(self):
        key=t.PERSONAL,"AppsUseLightTheme"
        self.sync(self.blue)
        self.sync(self.red)
        self.assertEqual(self.reg[key],[4,0])
        self.sync(self.red,dict(t.prefs(),app_mode=False))
        self.assertEqual(self.reg[key],[4,1])
        self.assertNotIn("app_mode",t.Manager().state)
        self.sync(dict(self.red,mode="light"))
        self.assertEqual(self.reg[key],[4,1])
        self.assertNotIn((t.PERSONAL,"SystemUsesLightTheme"),self.reg)

    def test_antigravity_existing_accent_migration(self):
        path=self.base/".gemini/config/config.json"
        before={"userSettings":{"themeMode":"THEME_MODE_LIGHT","fontSize":15,
                                "customThemeSeedsDark":{"preset":"old","background":"#123456"}}}
        t.write_json(path,before)
        a.Adapter(t.Manager(),"antigravity",self.blue).json_fields(path,
            {"userSettings.customThemeSeedsDark.primary":"#112233",
             "userSettings.customThemeSeedsLight.primary":"#223344"})
        backgrounds=[]
        for palette in (self.blue,self.red):
            self.sync(palette)
            settings=t.read_json(path,{})["userSettings"]
            self.assertEqual(settings["themeMode"],"THEME_MODE_DARK")
            for variant in ("Light","Dark"):
                scheme=settings["customThemeSeeds"+variant]
                self.assertEqual(scheme["preset"],"")
                self.assertGreater(contrast(scheme["foregroundOverride"],scheme["background"]),7)
                self.assertGreater(contrast(scheme["primary"],scheme["background"]),4.5)
            backgrounds.append(settings["customThemeSeedsDark"]["background"])
        self.assertNotEqual(*backgrounds)
        self.sync(None)
        self.assertEqual(t.read_json(path,{}),before)

    def test_manual_changes_survive_partial_restore(self):
        self.sync(self.blue)
        cfg=tomllib.loads(t.CONFIG.read_text())
        data=t.read_json(t.TERMINAL,{})
        data["profiles"]["defaults"].update(colorScheme="Personal",padding="6")
        t.write_json(t.TERMINAL,data)
        self.sync(self.red,dict(t.prefs(),terminal=False))
        self.assertEqual(t.term_slice(t.TERMINAL.read_text())["scheme"],"Personal")
        self.assertEqual(t.read_json(t.TERMINAL,{})["profiles"]["defaults"]["padding"],"6")
        self.assertEqual(cfg["unrelated"],tomllib.loads(t.CONFIG.read_text())["unrelated"])
        self.sync(None)

    def test_clash_reformats_theme(self):
        import yaml
        self.sync(self.blue)
        path=self.base/"io.github.clash-verge-rev.clash-verge-rev/verge.yaml"
        cfg=yaml.safe_load(path.read_text())
        cfg["theme_setting"]["font_family"]=None
        path.write_text(yaml.safe_dump(cfg))
        self.sync(self.red)
        cfg=yaml.safe_load(path.read_text())
        self.assertEqual(cfg["theme_setting"]["primary_color"],a.tailored(self.red,"verge")["dark"]["accent"])
        self.sync(None)
        self.assertEqual(yaml.safe_load(path.read_text()),{"theme_mode":"system","theme_setting":None,"unchanged":9})

    def test_invalid_file_and_concurrent_update(self):
        t.CONFIG.write_text("[desktop\n")
        result=t.Manager().sync(self.blue,t.prefs())
        self.assertTrue(result["codex"].startswith("失败"))
        self.assertEqual(t.CONFIG.read_text(),"[desktop\n")
        self.assertEqual(result["terminal"],"已同步")
        with self.assertRaises(RuntimeError):
            t.atomic(t.CONFIG,b"no",before=b"old")
        self.assertEqual(t.CONFIG.read_text(),"[desktop\n")

    def test_recolor_uses_cached_candidates(self):
        w=sync.Watcher()
        w.last=["old"]
        w.state={"palette":self.blue}
        with patch.object(w,"commit") as commit, patch("palette.source",side_effect=AssertionError):
            w.change("option",("candidate",2))
            self.assertEqual(commit.call_args.args[0]["seed"],self.blue["candidates"][2])
            w.change("option",("style","muted"))
            self.assertEqual(commit.call_args.args[0]["style"],"muted")
            for key in ("atmosphere","temperature","mean_chroma","contrast_level"):
                self.assertEqual(commit.call_args.args[0][key],self.blue[key])

    def test_startup_uses_only_inhue(self):
        legacy=(sync.RUN,"LakeTone")
        self.reg[legacy]=[1,"unrelated"]
        self.assertFalse(sync.autostart())
        sync.startup(True)
        self.assertTrue(sync.autostart())
        self.assertEqual(self.reg[sync.RUN,"Inhue"][1],sync.launch_cmd())
        sync.startup(False)
        self.assertNotIn((sync.RUN,"Inhue"),self.reg)
        self.assertEqual(self.reg[legacy],[1,"unrelated"])

    def test_real_watcher_state_machine(self):
        class MockFrames:
            def update(self,arg):
                return 0
            def restore(self):
                pass
        blue=p.Wallpaper(self.a,"Windows","A")
        red=p.Wallpaper(self.b,"Wallpaper Engine","B")
        with patch("sync.frames.Frames",MockFrames),patch("sync.fast_stamp",side_effect=[1,1,2]),patch("palette.source",side_effect=[blue,red]):
            w=sync.Watcher()
            w.update()
            modified=t.CONFIG.stat().st_mtime_ns
            w.update()
            self.assertEqual(modified,t.CONFIG.stat().st_mtime_ns)
            w.change("option",("paused",True))
            w.update()
            self.assertEqual(w.state["title"],"A")
            w.change("option",("paused",False))
            self.assertEqual(w.state["title"],"B")
            w.change("restore",None)
            self.assertTrue(w.options["paused"])
            self.assertEqual(t.Manager().state,{})

if __name__=="__main__":
    unittest.main()
