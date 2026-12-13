"""Generated master -> native artwork routes. All targets are disposable fixtures."""
from base64 import b64decode
from io import BytesIO
import json
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import adapters as a
import discover
import palette
import plugins
import scene
import targets as t
if __package__:
    from .fixtures import fixture_folder
else:
    from fixtures import fixture_folder


class PictureRoutes(unittest.TestCase):
    def setUp(self):
        root=self.enterContext(fixture_folder())/"入画 主题"
        self.enterContext(patch.multiple(a,USER=root,LOCAL=root/"local",ROAM=root/"roam"))
        self.enterContext(patch.multiple(t,DATA=a.LOCAL/"Inhue/data",TERMINAL=a.LOCAL/"stable.json",
                                         high_contrast=lambda:False))
        self.enterContext(patch("psutil.process_iter",return_value=[]))
        self.wez=root/".wezterm.lua"
        self.typ=a.ROAM/"Typora/themes/base.user.css"
        self.obs=root/"库/.obsidian/snippets/inhue.css"
        self.terminal=a.LOCAL/"Microsoft/Windows Terminal/settings.json"
        self.preview=a.LOCAL/"Packages/Microsoft.WindowsTerminalPreview_8wekyb3d8bbwe/LocalState/settings.json"
        self.chr=t.DATA/"Chromium"
        self.pic=Image.new("RGB",(90,90),"#094678")
        self.pic.paste("#F89869",(0,5,90,40))
        self.p=self.make(self.pic)
        self.alt=palette.palette(self.pic.transpose(Image.Transpose.ROTATE_90))
        self.opts={"scene_follow":True,"discover":False}
        self.reader=discover.Discovery()
        self.scan=self.reader.scan

    def make(self,pic):
        p=palette.palette(pic)
        return dict(p,scene_asset=str(scene.ensure_asset(p,t.DATA/"scenes")))

    def originals(self):
        self.lua='local wezterm = require "wezterm"\r\nlocal config = wezterm.config_builder()\r\nconfig.font_size = 12\r\nreturn config\r\n'.encode("utf-8-sig")
        self.css=b"body { line-height: 1.7; }\r\n"
        self.json={"profiles":{"list":[],"defaults":{"padding":"6"}},"custom":False}
        t.atomic(self.wez,self.lua)
        t.atomic(self.typ,self.css)
        t.write_json(self.terminal,self.json)
        t.write_json(self.preview,self.json)

    def vault(self):
        config=self.obs.parent.parent
        t.write_json(a.ROAM/"obsidian/obsidian.json",{"vaults":{"id":{"path":str(config.parent)}}})
        self.appearance=config/"appearance.json"
        t.write_json(self.appearance,{"enabledCssSnippets":[]})
        return plugins.Target(self.obs.with_name("laketone.css")).key

    def embeds(self,path):
        css=path.read_text("utf-8-sig")
        self.assertIn("@media screen and (forced-colors: none)",css)
        self.assertNotIn("file:",css)
        self.assertNotIn("https:",css)
        self.assertNotIn("!important",css)
        values=re.findall(r"data:image/png;base64,([a-zA-Z0-9+/=]+)",css)
        return [Image.open(BytesIO(b64decode(raw,validate=True))).convert("RGB") for raw in values]

    def test_narrow_opt_in_native_master_reapply_and_restore(self):
        self.originals()
        unrelated=[a.ROAM/"Code/User/settings.json",a.ROAM/"alacritty/alacritty.toml",
                   a.LOCAL/"Packages/OtherTerminal/LocalState/settings.json",
                   a.ROAM/"Everything/Everything.ini",t.TERMINAL,a.LOCAL/"Microsoft/Windows Terminal Fake/settings.json"]
        for path in unrelated:
            t.write_json(path,self.json)
        with patch("discover.candidates",side_effect=AssertionError("broad discovery")), \
                patch.object(a.REGISTRY["alacritty"],"detect",side_effect=AssertionError("unrelated app")):
            entries=self.scan(self.p,self.opts,True)
            self.assertEqual(len(entries),4,entries)
            self.assertTrue(all(r["scene_capable"] and r["art_status"]=="written" for r in entries.values()),entries)
            for path in [self.terminal,self.preview]:
                self.assertEqual(t.read_json(path,{})["profiles"]["defaults"]["backgroundImage"],self.p["scene_asset"])
            lua=self.wez.read_text("utf-8-sig")
            self.assertIn('File = '+json.dumps(Path(self.p["scene_asset"]).as_posix(),ensure_ascii=False),lua)
            self.assertTrue(lua.index("config.background")<lua.index("return config"))
            self.assertIn("Cover",lua)
            self.assertIn("content {", self.typ.read_text())
            with Image.open(self.p["scene_asset"]) as master:
                expected=master.convert("RGB").resize((960,600),Image.Resampling.LANCZOS)
                [css]=self.embeds(self.typ)
                self.assertEqual(css.size,expected.size)
                self.assertEqual(css.tobytes(),expected.tobytes())
            with patch.object(t,"atomic",side_effect=AssertionError("unchanged target")):
                self.assertEqual(self.scan(self.p,self.opts,True),entries)
            alt=self.make(self.pic.transpose(Image.Transpose.ROTATE_90))
            self.scan(alt,self.opts,True)
            self.assertNotEqual(self.embeds(self.typ)[0].tobytes(),expected.tobytes())
            self.assertNotIn(Path(self.p["scene_asset"]).name,self.wez.read_text("utf-8-sig"))
            self.scan(alt,dict(self.opts,excluded=[plugins.Target(self.typ).key]),True)
            self.assertEqual(self.typ.read_bytes(),self.css)
            self.assertNotEqual(self.wez.read_bytes(),self.lua)
            self.scan(None,dict(scene_follow=False,discover=False),True)
            self.assertEqual(self.wez.read_bytes(),self.lua)
            self.assertFalse(t.Manager().state)
        for path in [self.terminal,self.preview,*unrelated]:
            self.assertEqual(t.read_json(path,None),self.json)

    def test_obsidian_no_unapproved_vault_and_manual_activation(self):
        key=self.vault()
        self.assertEqual(self.scan(self.p,self.opts,True)[key]["art_status"],"none")
        self.assertFalse(self.obs.exists())
        enabled=dict(self.opts,obsidian_vaults={key:True})
        self.assertEqual(self.scan(self.p,enabled,True)[key]["art_status"],"manual")
        self.assertEqual(t.read_json(self.appearance,None),{"enabledCssSnippets":[]})
        dark,light=self.embeds(self.obs)
        self.assertEqual(dark.size,(960,600))
        self.assertNotEqual(dark.tobytes(),light.tobytes())
        self.assertIn(".markdown-reading-view",self.obs.read_text())
        self.assertIn(".markdown-source-view",self.obs.read_text())
        t.write_json(self.appearance,{"enabledCssSnippets":["inhue"]})
        self.assertEqual(self.scan(self.p,enabled,True)[key]["art_status"],"written")
        self.scan(None,self.opts,True)
        self.assertFalse(self.obs.exists())
        self.assertEqual(t.read_json(self.appearance,None),{"enabledCssSnippets":["inhue"]})

    def test_opt_out_keeps_independent_colors_only(self):
        self.originals()
        self.scan(self.p,self.opts,True)
        result=self.scan(self.p,{"scene_follow":False,"discover":True},True)
        self.assertEqual(result[plugins.Target(self.wez).key]["art_status"],"palette")
        self.assertEqual(result[plugins.Target(self.typ).key]["art_status"],"palette")
        self.assertIn("config.colors",self.wez.read_text())
        self.assertNotIn("config.background",self.wez.read_text())
        self.assertIn("--bg-color",self.typ.read_text())
        self.assertNotIn("data:image/",self.typ.read_text())
        self.scan(None,{"discover":False},True)
        self.assertEqual(self.wez.read_bytes(),self.lua)
        self.assertEqual(self.typ.read_bytes(),self.css)

    def test_browser_native_image_automatic_export_only(self):
        path=a.LOCAL/"Google/Chrome/User Data/Default/Preferences"
        t.write_json(path,{"other":"kept"})
        before=path.read_bytes()
        def check(p):
            a.export_chromium(p,self.chr)
            doc=t.read_json(self.chr/"manifest.json",None)
            self.assertEqual(set(doc),{"name","version","theme","manifest_version"})
            self.assertEqual(doc["manifest_version"],3)
            name=doc["theme"]["images"]["theme_ntp_background"]
            self.assertRegex(name,r"^inhue-[a-f0-9]{64}\.png$")
            self.assertEqual((self.chr/name).read_bytes(),Path(p["scene_asset"]).read_bytes())
            self.assertEqual(path.read_bytes(),before)
            return self.chr/name
        old=check(self.p)
        with patch.object(t,"atomic",side_effect=AssertionError("unchanged export")):
            check(self.p)
        new=check(self.make(self.pic.transpose(Image.Transpose.ROTATE_90)))
        self.assertNotEqual(old,new)
        self.assertFalse(old.exists())
        new.write_bytes(b"manual")
        check(self.p)
        self.assertEqual(new.read_bytes(),b"manual")
        self.assertFalse(t.Manager().state)

    def test_no_user_file_to_css_or_browser_and_no_overwrite_on_tampering(self):
        src=a.USER/"other.png"
        self.pic.save(src)
        forged=dict(self.p,scene_asset=str(src))
        with self.assertRaises(ValueError):
            a.export_chromium(forged,self.chr)
        self.assertEqual(a.scene_uri(forged),a.scene_uri(self.p))
        a.export_chromium(self.p,self.chr)
        [file]=self.chr.glob("*.png")
        file.write_bytes(b"manual")
        with self.assertRaises(RuntimeError):
            a.export_chromium(self.p,self.chr)
        self.assertEqual(file.read_bytes(),b"manual")

    def test_scene_marks_guard_external_edits_and_bad_lua(self):
        css='content { background-image: url("mine.png") }'
        t.atomic(self.typ,css)
        for lua in ('local config = {}\nconfig.background = {}\nreturn config',
                    'local config = {}\nconfig["window_background_image"] = "mine.png"\nreturn config',
                    'return {}','local config = get_config()\nreturn config'):
            t.atomic(self.wez,lua)
            result=self.scan(self.p,self.opts,True)
            self.assertTrue(all(row["art_status"]=="none" for row in result.values()),result)
            self.assertEqual(self.wez.read_text(),lua)
            self.assertEqual(self.typ.read_text(),css)
            self.assertFalse(t.Manager().state)
        self.originals()
        self.scan(self.p,self.opts,True)
        before=self.typ.read_bytes().replace(b"content {",b"content.changed {")
        self.typ.write_bytes(before)
        self.wez.write_bytes(self.lua)
        result=self.scan(self.p,self.opts,True)
        for path in (self.typ,self.wez):
            self.assertIn("保留",result[plugins.Target(path).key]["status"])
        self.scan(None,self.opts,True)
        self.assertEqual(self.typ.read_bytes(),before)
        self.assertEqual(self.wez.read_bytes(),self.lua)

    def test_update_failure_keeps_prior_receipt(self):
        self.typ.parent.mkdir(parents=True)
        self.scan(self.p,self.opts,True)
        old=self.typ.read_bytes()
        prior=t.Manager().state
        real=t.atomic
        def fail(path,*args,**kw):
            if path==self.typ:
                raise PermissionError("locked")
            return real(path,*args,**kw)
        with patch.object(t,"atomic",side_effect=fail):
            x=self.scan(self.alt,self.opts,True)
            self.assertEqual(x[plugins.Target(self.typ).key]["art_status"],"none")
        self.assertEqual(self.typ.read_bytes(),old)
        self.assertEqual(t.Manager().state,prior)
        self.scan(None,self.opts,True)
        self.assertFalse(self.typ.exists())
        self.assertEqual(t.Manager().state,{})

    def test_late_install_without_new_wallpaper_or_general_discovery(self):
        with patch("time.monotonic",return_value=100) as now:
            self.assertFalse(self.scan(self.p,self.opts))
            self.originals()
            now.return_value=124
            self.assertFalse(self.scan(self.p,self.opts))
            now.return_value=126
            entries=self.scan(self.p,self.opts)
            self.assertEqual(len(entries),4)
            self.assertTrue(all(x["art_status"]=="written" for x in entries.values()))

    def test_custom_mintty_theme_image_only(self):
        path=a.ROAM/"mintty/config"
        t.atomic(path,"ThemeFile=Mine\n")
        opts=dict(self.opts,git=True,mintty_image_only=True)
        def run():
            return t.Manager().sync(self.p,opts,only={"git"})["git"]
        theme=path.parent/"themes/Mine"
        t.atomic(theme,"Background=my.png\n")
        self.assertIn("保留",run())
        self.assertNotIn("Background=",path.read_text())
        t.atomic(theme,"ForegroundColour=1,2,3\n")
        self.assertIn("场景",run())
        self.assertIn("ThemeFile=Mine",path.read_text())
        self.assertIn("Background=_"+Path(self.p["scene_asset"]).as_posix(),path.read_text())
        self.assertEqual(set(t.Manager().state),{"git/Background"})

    def test_git_is_separate_and_keeps_manual_background(self):
        path=a.ROAM/"mintty/config"
        raw=b"ThemeFile=Mine\r\nOther=yes\r\n"
        t.atomic(path,raw)
        def toggle(git,follow):
            opts=dict(self.opts,git=git,scene_follow=follow)
            return t.Manager().sync(self.p,opts,only={"git"})["git"]
        toggle(False,True)
        self.assertEqual(path.read_bytes(),raw)
        toggle(True,False)
        self.assertNotIn("Background=",path.read_text())
        self.assertIn("场景",toggle(True,True))
        self.assertIn("Background=_"+Path(self.p["scene_asset"]).as_posix(),path.read_text())
        toggle(True,False)
        self.assertNotIn("Background=",path.read_text())
        toggle(False,False)
        self.assertEqual(path.read_bytes(),raw)
        raw+=b"Background=mine.png\r\n"
        path.write_bytes(raw)
        self.assertIn("保留",toggle(True,True))
        toggle(False,True)
        self.assertEqual(path.read_bytes(),raw)


    def test_legacy_snippet_flag_is_not_new_whole_vault_consent(self):
        key=self.vault()
        t.write_json(self.appearance,{"enabledCssSnippets":["inhue"]})
        row=self.scan(self.p,self.opts,True)[key]
        self.assertFalse(row["vault_selected"])
        self.assertFalse(self.obs.exists())
        row=self.scan(self.p,dict(self.opts,discover=True),True)[key]
        self.assertIn("顶栏",row["status"])
        self.assertNotIn(".markdown-reading-view",self.obs.read_text())
        row=self.scan(self.p,dict(self.opts,obsidian_vaults={key:True}),True)[key]
        self.assertEqual(row["art_status"],"written")
        self.assertIn(".markdown-reading-view",self.obs.read_text())

    def test_narrow_direct_call_never_implies_unrelated_builtin_consent(self):
        with patch.object(t.Manager,"registry",side_effect=AssertionError("registry write")), \
                patch.object(t.Manager,"file_target",side_effect=AssertionError("builtin write")):
            result=t.Manager().sync(self.p,{"scene_follow":True})
        self.assertTrue(all(x=="已关闭" for x in result.values()))
        self.assertFalse(t.Manager().state)
