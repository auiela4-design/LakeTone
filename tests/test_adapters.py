"""Integration and upgrade tests against isolated per-app files."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import adapters as a
import palette
import targets as t
if __package__:
    from .fixtures import fixture_folder
else:
    from fixtures import fixture_folder


class AdapterCases(unittest.TestCase):
    def setUp(self):
        self.root=b=self.enterContext(fixture_folder())
        self.enterContext(patch.multiple(a,USER=b,ROAM=b,LOCAL=b))
        self.enterContext(patch.object(t,"DATA",b/"data"))
        self.enterContext(patch("psutil.process_iter",return_value=[]))
        self.p=palette.scheme(dict(seed="#467998",mode="dark"))

    def test_scene_png(self):
        import random
        from PIL import Image
        from base64 import b64decode
        from io import BytesIO
        self.addCleanup(a._scene_uri.cache_clear)
        for master in (Image.new("RGB",(1440,900)),Image.frombytes("RGB",(1440,900),
                random.Random(42).randbytes(1440*900*3))):
            a._scene_uri.cache_clear()
            with patch("scene.render",return_value=master),patch.object(master,"resize",wraps=master.resize) as resize:
                uri=a._scene_uri("{}")
                resize.assert_called_once_with((960,600),Image.Resampling.LANCZOS)
            raw=b64decode(uri.split(",")[1][:-2])
            self.assertLessEqual(len(raw),620000)
            with Image.open(BytesIO(raw)) as im:
                self.assertEqual(im.size,(960,600))
                im.verify()

    def test_verge_scene_restore(self):
        plugin=a.REGISTRY["verge"]
        path=plugin.config()
        original="theme_mode: system\ntheme_setting: null\nother: true\n"
        t.atomic(path,original)
        m=t.Manager()
        p=dict(self.p,scene={"test":1})
        m.options={"scene_follow":True}
        with patch.object(a,"scene_uri",return_value='url("data:image/png;base64,AAAA")') as uri:
            plugin.apply(m,p,set())
            css=a.yaml.safe_load(path.read_text())["theme_setting"]["css_injection"]
            self.assertIn("background-image: linear-gradient(",css)
            self.assertIn(uri.return_value,css)
            m.options["scene_follow"]=False
            plugin.apply(m,p,set())
            self.assertNotIn("background-image",path.read_text())
            plugin.restore(m,p,set())
            self.assertEqual(path.read_text(),original)
            uri.assert_called_once_with(p)

    def test_shared_palette_and_renderers(self):
        for name in (*a.LABELS,"auto/editor","auto/terminal","window/unknown.exe"):
            self.assertIs(a.tailored(self.p,name),self.p,name)
        self.assertEqual(ElementTree.fromstring(a.office(self.p)).get("name"),"Inhue")
        for mode in ("dark","light"):
            p=dict(self.p,mode=mode)
            d=p[mode]
            obs=a.obs(p)
            self.assertIn("id: 'local.inhue.Yami'",obs)
            for role in ("canvas","surface","panel","elevated","border","accent","tertiary"):
                self.assertIn(d[role],obs)
            idle=a.idle(p)
            self.assertTrue(idle.startswith("[Inhue]\n"))
            for role in ("tertiary","warning","muted","border"):
                self.assertIn(d[role],idle)
            fields=a.antigravity_surfaces(p)
            prefix="userSettings.customThemeSeeds"+mode.title()+"."
            self.assertEqual(fields[prefix+"background"],d["surface"])
            self.assertEqual(fields[prefix+"foregroundOverride"],d["ink"])
            chrome=a.chromium(p)
            self.assertEqual(chrome["name"],"Inhue")
            for key,role in (("frame","canvas"),("toolbar","panel"),("omnibox_background","elevated"),
                             ("button_background","accent_soft")):
                self.assertEqual(chrome["theme"]["colors"][key],list(a.rgb(d[role])))

    def test_generated_files_upgrade_and_restore(self):
        b=self.root
        old=[("git","theme",b/"mintty/themes/LakeTone"),("obs","theme",b/"obs-studio/themes/LakeTone.ovt"),
             ("office","office",b/"Microsoft/Templates/Document Themes/Theme Colors/LakeTone.xml")]
        obs_ini=b/"obs-studio/user.ini"
        git_ini=b/"mintty/config"
        initial="[Appearance]\nTheme=Yami\n"
        t.atomic(obs_ini,initial)
        t.atomic(git_ini,"ThemeFile=User\n")
        m=t.Manager()
        for name,suffix,path in old:
            a.Adapter(m,name,self.p).owned(suffix,path,"old")
        a.Adapter(m,"obs",self.p).item(obs_ini,"Theme","local.laketone.Yami","Appearance")
        a.Adapter(m,"git",self.p).item(git_ini,"ThemeFile","LakeTone")
        highlight=b/".idlerc/config-highlight.cfg"
        section="[LakeTone]\nnormal-foreground = #EFEFEF"
        t.atomic(highlight,"[User]\nx=1\n"+section+"\n")
        m.save("idle/highlight",None,section)
        for name in ("git","obs","idle","office"):
            a.REGISTRY[name].apply(m,self.p,set())
        for _,_,path in old:
            self.assertFalse(path.exists())
            self.assertTrue(path.with_name("Inhue"+path.suffix).is_file())
        self.assertIn("Theme=local.inhue.Yami",obs_ini.read_text())
        self.assertIn("ThemeFile=Inhue",git_ini.read_text())
        self.assertIn("[Inhue]",highlight.read_text())
        self.assertNotIn("[LakeTone]",highlight.read_text())
        # Restore from the migrated ledger even when palette.json was never exported.
        a.more(t.Manager(),None,{})
        self.assertFalse(t.Manager().state)
        self.assertEqual(obs_ini.read_text(),initial)
        self.assertEqual(git_ini.read_text(),"ThemeFile=User\n")
        self.assertEqual(highlight.read_text(),"[User]\nx=1\n")
        for _,_,path in old:
            self.assertFalse(path.with_name("Inhue"+path.suffix).exists())

    def test_unowned_theme_collision(self):
        old=self.root/"mintty/themes/LakeTone"
        new=old.with_name("Inhue")
        m=t.Manager()
        a.Adapter(m,"git",self.p).owned("theme",old,"managed")
        t.atomic(new,"local")
        with self.assertRaisesRegex(RuntimeError,"同名"):
            a.REGISTRY["git"].apply(m,self.p,set())
        self.assertEqual(new.read_text(),"local")
        self.assertEqual(old.read_text(),"managed")
        a.more(m,None,{})
        self.assertFalse(old.exists())
        self.assertEqual(new.read_text(),"local")
        self.assertFalse(m.state)
