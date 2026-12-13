"""Opt-in, persistent follow, precise route withdrawal and UI evidence; fixtures only."""
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import Mock, patch

from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import adapters
import dialogs
import main
import palette
import preview
import scene
import sync
import targets as t
import terminal_theme
if __package__:
    from .fixtures import fixture_folder
else:
    from fixtures import fixture_folder


class FollowTests(unittest.TestCase):
    def setUp(self):
        self.root=self.enterContext(fixture_folder())
        self.enterContext(patch.multiple(t,HOME=self.root/"Inhue",DATA=self.root/"Inhue/data",
            CONFIG=self.root/"config.toml",TERMINAL=self.root/"wt.json",high_contrast=lambda:False,
            reg_get=lambda *a:None))
        self.enterContext(patch.multiple(adapters,USER=self.root,LOCAL=self.root,ROAM=self.root/"roam"))
        self.enterContext(patch("sync.frames.Frames"))
        self.enterContext(patch("psutil.process_iter",return_value=[]))
        self.enterContext(patch("app_catalog.registrations",return_value=({},False)))
        self.enterContext(patch("targets.reg_set",side_effect=AssertionError("unrelated system writes")))
        self.raw=b'{// own comments\n"profiles":{"list":[], "defaults":{"font":{"size":11}},},}'

    def ready(self,**options):
        t.prepare_resident()
        w=sync.Watcher()
        w.options.update(options)
        theme=palette.palette(Image.new("RGB",(48,48),"#326678"))
        image=scene.ensure_asset(theme,t.DATA/"scenes",size=(1440,900),variant="terminal")
        w.state=dict(title="fixture",path="",source="Windows",status={},palette=dict(theme,scene_asset=str(image)))
        w.last=[1]
        return w

    def test_explicit_adopt_then_clear_preview(self):
        w=self.ready(codex=True)
        t.atomic(t.CONFIG,'[desktop]\nappearanceTheme="initial"\n')
        w.apply_builtin("codex",w.state["palette"])
        original=t.Manager().state["codex"]["original"]
        t.atomic(t.CONFIG,'[desktop]\nappearanceTheme="manual"\n')
        w.change("adopt","codex")
        self.assertEqual(t.Manager().state["codex"]["original"],original)
        self.assertNotIn("manual",t.CONFIG.read_text())
        t.atomic(t.TERMINAL,'{"profiles":{},"schemes":[{"name":"Inhue Preview Test"}]}')
        w.change("clear_terminal_preview",None)
        self.assertEqual(w.state["status"]["terminal"],"已关闭")
        self.assertEqual(terminal_theme.parse(t.TERMINAL.read_text())["schemes"],[])

    def test_confirmation_only_on_actual_first_opt_in(self):
        studio=preview.Studio.__new__(preview.Studio)
        studio.root=Mock()
        studio.redraw=studio.pending=None
        studio.proceed=False
        studio.request_follow=Mock(return_value=False)
        with patch.object(dialogs,"confirm_follow",return_value=False) as confirm:
            studio.follow()
            studio.root.destroy.assert_not_called()
            self.assertFalse(studio.proceed)
            studio.request_follow.return_value=True
            studio.follow()
            self.assertFalse(studio.proceed)
            self.assertEqual(confirm.call_count,1)
            self.assertFalse(t.DATA.exists())
            studio.request_follow.return_value=False
            confirm.return_value=True
            studio.follow()
            self.assertEqual(studio.proceed,"follow")
        with patch.object(sys,"argv",["Inhue.exe"]),patch("preview.open_gallery",return_value="follow"),\
                patch("main.instance",return_value=None) as instance,patch("main.sync.configure_log",side_effect=StopIteration):
            main.main()
            self.assertFalse(t.DATA.exists())
            instance.return_value=1
            with self.assertRaises(StopIteration):
                main.main()
        opts=t.prefs()
        self.assertTrue(opts["scene_follow"])
        self.assertFalse(opts["discover"] or opts["tint"] or opts["terminal"] or opts["windows"])
        self.assertTrue(t.routes(opts)["terminal"])

    def test_legacy_settings_cannot_silently_opt_in(self):
        t.write_json(t.DATA/"options.json",{"discover":True,"terminal":True})
        t.prepare_resident()
        self.assertFalse(t.prefs()["scene_follow"])
        t.write_json(t.DATA/"options.json",{"scene_follow":"false"})
        with self.assertRaises(ValueError):
            t.prepare_resident()

    def test_follow_terminal_uninstall_pause_and_persisted_exclusion(self):
        w=self.ready()
        t.atomic(t.TERMINAL,self.raw)
        t.atomic(t.CONFIG,'model = "fixture"\n')
        editor=adapters.ROAM/"Code/User/settings.json"
        t.atomic(editor,"{}")
        with patch("sync.discover.browsers",side_effect=AssertionError("browser read")):
            w.change("follow",True)
        self.assertTrue(t.prefs()["scene_follow"])
        self.assertFalse(t.prefs()["terminal"])
        self.assertEqual(set(t.Manager().state),{"terminal"})
        self.assertEqual(t.CONFIG.read_bytes(),b'model = "fixture"\n')
        self.assertEqual(editor.read_bytes(),b'{}')
        self.assertIn("场景",w.state["status"]["terminal"])
        self.assertIn("画面跟随",w.state["status"]["terminal"])
        disabled=[k for k in adapters.LABELS if k!="terminal"]
        self.assertFalse(any(t.routes(w.options)[k] for k in disabled))
        self.assertFalse(w.options["tint"] or w.options["discover"])
        w.change("option",("terminal",False))
        self.assertIn("terminal",t.prefs()["excluded"])
        self.assertEqual(terminal_theme.parse(t.TERMINAL.read_text()),terminal_theme.parse(self.raw.decode()))
        self.assertIn(b"own comments",t.TERMINAL.read_bytes())
        w.change("follow",False)
        w.change("follow",True)
        self.assertFalse(t.routes(sync.Watcher().options)["terminal"])
        self.assertFalse(t.Manager().state)
        w.change("option",("terminal",True))
        self.assertTrue(t.routes(t.prefs())["terminal"])
        self.assertFalse(t.prefs()["terminal"])
        self.assertIn("terminal",t.Manager().state)
        w.change("option",("paused",True))
        w.change("follow",False)
        self.assertFalse(t.Manager().state)
        self.assertEqual(terminal_theme.parse(t.TERMINAL.read_text()),terminal_theme.parse(self.raw.decode()))

    def test_installs_without_wallpaper_change_and_per_application_withdrawal(self):
        w=self.ready()
        w.change("follow",True)
        self.assertEqual(w.state["status"]["terminal"],"未找到配置")
        t.atomic(t.TERMINAL,self.raw)
        wez=self.root/".wezterm.lua"
        before=b"local config = {}\nreturn config\n"
        t.atomic(wez,before)
        unknown=self.root/"unknown.json"
        t.atomic(unknown,b'{"profiles":{}}')
        with patch("palette.palette",side_effect=AssertionError("unneeded wallpaper analysis")):
            w.discovery.last=0
            with patch("time.monotonic",return_value=90):
                w.reconcile_apps(90)
        self.assertIn("场景",w.state["status"]["terminal"])
        self.assertIn(b"config.background",wez.read_bytes())
        self.assertIn(Path(w.state["palette"]["scene_asset"]).as_posix(),wez.read_text())
        self.assertEqual(unknown.read_bytes(),b'{"profiles":{}}')
        key=next(k for k,v in w.profiles.items() if v.get("plugin")=="wezterm")
        self.assertEqual(w.profiles[key]["art_status"],"written")
        w.change("option",("excluded",[key]))
        self.assertEqual(wez.read_bytes(),before)
        self.assertIn("terminal",t.Manager().state)
        w.change("rescan",None)
        self.assertEqual(wez.read_bytes(),before)
        w.change("follow",False)
        self.assertFalse(t.Manager().state)

    def test_master_off_retains_manual_terminal_and_mintty_palette(self):
        w=self.ready(terminal=True,git=True)
        t.atomic(t.TERMINAL,self.raw)
        w.apply_builtin("terminal",w.state["palette"])
        active=t.TERMINAL.read_bytes()
        w.change("follow",True)
        mintty=adapters.ROAM/"mintty/config"
        self.assertIn("Background=",mintty.read_text())
        w.change("follow",False)
        self.assertEqual(t.TERMINAL.read_bytes(),active)
        self.assertTrue(t.prefs()["terminal"])
        self.assertTrue(t.prefs()["git"])
        self.assertIn("ThemeFile=Inhue",mintty.read_text())
        self.assertNotIn("Background=",mintty.read_text())

    def test_no_activation_under_high_contrast_or_pause(self):
        w=self.ready()
        t.atomic(t.TERMINAL,self.raw)
        with patch("targets.high_contrast",return_value=True),patch.object(w.discovery,"scan") as scan:
            w.change("follow",True)
            scan.assert_not_called()
            self.assertIn("暂停",w.updates.queue[-1]["notice"])
        w.change("follow",False)
        w.change("option",("paused",True))
        w.change("follow",True)
        self.assertEqual(t.TERMINAL.read_bytes(),self.raw)
        self.assertFalse(t.Manager().state)

    def test_evidence_separates_background_palette_manual_unknown_and_frame(self):
        win=main.Window.__new__(main.Window)
        opts=dict(t.DEFAULT,scene_follow=True,tint=True,tint_mode="scene",git=True)
        win.state={"options":opts,"status":{"terminal":"仅配色 · 保留原背景设置，待确认"},
            "discovered":{key:dict(name=key,art_status=key,status="待核对",kind="pending" if key=="none" else "plugin")
                          for key in ("written","palette","manual","none")}}
        win.compare_seconds=0
        key="window/example.exe"
        win.wash=SimpleNamespace(entries={key:"example.exe"},counts={},blocked=False,failures={},framed={key:1},reasons={})
        rows={k:desc for k,_,desc in win.detected_rows()}
        self.assertIn("仅配色",rows["terminal"])
        self.assertIn("手动",rows["chromium-manual"])
        self.assertIn("等待",rows["git"])
        self.assertIn("画面已写入",rows["written"])
        self.assertIn("仅配色",rows["palette"])
        self.assertIn("手动",rows["manual"])
        self.assertIn("待适配",rows["none"])
        self.assertIn("不改内容",rows[key])
        self.assertNotIn("%",rows[key])
        win.wash.framed.clear()
        win.wash.reasons[key]="窗口已最大化"
        self.assertIn("最大化",dict((k,v) for k,_,v in win.detected_rows())[key])
