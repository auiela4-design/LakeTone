"""Recognition and synchronization must remain separate on a first launch."""
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch,Mock
from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import adapters
import app_catalog
import dialogs
import main
import palette
import preview
import sync
import targets as t
from fixtures import fixture_folder


RealWindow=main.Window


class RecognitionTests(unittest.TestCase):
    def setUp(self):
        self.root=self.enterContext(fixture_folder())
        self.enterContext(patch.multiple(t,HOME=self.root/"Inhue",DATA=self.root/"Inhue/data",
            CONFIG=self.root/"config.toml",TERMINAL=self.root/"wt.json",high_contrast=lambda:False,
            reg_get=lambda *a:None))
        self.enterContext(patch.multiple(adapters,USER=self.root,LOCAL=self.root,ROAM=self.root/"roam"))
        self.enterContext(patch("targets.reg_set",side_effect=AssertionError("unrelated registry writes")))
        self.enterContext(patch("sync.frames.Frames"))
        self.enterContext(patch("psutil.process_iter",return_value=[]))
        self.enterContext(patch("app_catalog.registrations",return_value=({},False)))
        self.enterContext(patch("app_catalog._WindowsView",return_value=object()))
        self.running={"chatgpt.exe":("chatgpt.exe","openai.codex"),
                      "windowsterminal.exe":("windowsterminal.exe","microsoft.windowsterminal"),
                      "chrome.exe":("chrome.exe",""),"my-editor.exe":("my-editor.exe","")}
        self.enterContext(patch("app_catalog._running",return_value=self.running))
        self.enterContext(patch("app_catalog._installed",return_value={"notepad.exe":"microsoft.windowsnotepad"}))

    def ui(self,state):
        win=RealWindow.__new__(RealWindow)
        win.compare_seconds=0
        win.state=state
        win.wash=SimpleNamespace(entries={"window/qq.exe":"qq.exe"},counts={},blocked=False,failures={},framed={},reasons={})
        return win

    def test_double_click_actual_gallery_button_then_follow_keeps_inventory_separate(self):
        # Real main -> open_gallery -> Studio button callbacks and real worker
        # refresh. Only the OS GUI, message loop and signal handles are faked.
        t.write_json(t.TERMINAL,{"profiles":{"list":[]}})
        editor=adapters.ROAM/"Code/User/settings.json"
        t.atomic(editor,"{}")
        t.atomic(t.CONFIG,'model="fixture"\n')
        wall=self.root/"sample.png"
        Image.new("RGB",(60,60),"#357890").save(wall)
        gallery=Mock()
        gallery.winfo_fpixels.return_value=96
        gallery.winfo_screenheight.return_value=1080
        gallery.winfo_screenwidth.return_value=1920
        buttons={}
        def button(*a,**kw):
            buttons[kw["text"]]=kw["command"]
            return Mock()
        def click():
            buttons["识别应用…"]()
            self.assertFalse(t.DATA.exists())
            buttons["把画面用到应用…"]()
        gallery.mainloop.side_effect=click
        seen=[]
        def inspect(studio):
            seen.extend(app_catalog.observe())
        resident=Mock()
        def start():
            w=sync.Watcher()
            w.change("refresh",None)
            result=w.updates.queue[-1]
            rows={k:status for k,_,status in self.ui(result).detected_rows()}
            self.assertIn("场景",rows["terminal"])
            self.assertIn("运行中",rows["observed/chatgpt.exe"])
            self.assertIn("未接入",rows["observed/chatgpt.exe"])
            self.assertNotIn("window/qq.exe",rows)
            self.assertIn("group/adapters",rows)
            self.assertIn("仅配色",next(r["status"] for r in result["observed"] if r["exe"]=="" and r["route"]=="editor"))
            self.assertNotIn("observed",w.state)
            self.assertEqual(set(t.Manager().state),{"terminal"})
            self.assertEqual(t.CONFIG.read_bytes(),b'model="fixture"\n')
            self.assertEqual(editor.read_bytes(),b"{}")
            for path in t.DATA.glob("*.json"):
                self.assertNotIn(b"my-editor.exe",path.read_bytes())
        resident.mainloop.side_effect=start
        with patch.object(sys,"argv",["Inhue.exe"]),patch("main.instance",return_value=1),\
            patch("main.k32"),patch("main.stop_event"),patch("main.Window",wraps=main.Window) as window,\
            patch("tkinter.Tk",side_effect=[gallery,resident]),patch("tkinter.Canvas"),patch("tkinter.Frame"),\
            patch("tkinter.Label"),patch("tkinter.Button",side_effect=button),patch("preview.Studio.start"),\
            patch("dialogs.recognition",side_effect=inspect),patch("dialogs.confirm_follow",return_value=True),\
            patch("sync.configure_log"),patch("palette.source",return_value=palette.Wallpaper(wall,"Windows","Sample")):
            window.return_value=Mock()
            main.k32.OpenEventW.return_value=0
            # Preserve the real class for testing its row binding under OS stubs.
            main.main()
            window.return_value.switch_page.assert_called_once_with("auto")
        self.assertTrue(any(r["name"]=="ChatGPT / Codex" for r in seen))

    def test_explicit_rescan_read_only_without_wallpaper_or_sync_authorization(self):
        t.prepare_resident()
        w=sync.Watcher()
        with patch("targets.write_json",side_effect=AssertionError("unexpected write")),\
            patch.object(w.discovery,"scan",side_effect=AssertionError("unsolicited writable discovery")),\
            patch("targets.Manager.sync",side_effect=AssertionError("unsolicited synchronization")):
            for paused,enabled,reason in ((False,False,"未启用"),(True,True,"暂停"),(False,True,"暂无壁纸")):
                w.options.update(paused=paused,scene_follow=enabled)
                w.change("rescan",None)
                result=w.updates.get_nowait()
                self.assertIn(reason,result["notice"])
                self.assertIn("运行 4",result["notice"])
                self.assertTrue(any(r["name"]=="ChatGPT / Codex" for r in result["observed"]))
                self.assertNotIn("observed",w.state)
        self.assertFalse((t.DATA/"detected.json").exists())

    def test_real_filters_include_running_store_and_incompatible_not_palette_or_success(self):
        items=app_catalog.observe()
        unsupported=list(dialogs.observations(items,"unknown","chatgpt"))
        self.assertEqual(len(unsupported),1)
        self.assertIn("聊天",dialogs.explain(unsupported[0]))
        self.assertFalse(list(dialogs.observations(items,"native","chatgpt")))
        self.assertTrue(list(dialogs.observations(items,"manual","Chrome")))
        self.assertTrue(list(dialogs.observations(items,"unknown","已安装")))
        self.assertTrue(list(dialogs.observations(items,"installed","记事本")))
        self.assertEqual(len(list(dialogs.observations(items,"running"))),4)
        self.assertEqual(len(list(dialogs.observations(items,"native"))),1)

    def test_wallpaper_failure_does_not_block_a_new_application(self):
        t.prepare_resident()
        w=sync.Watcher()
        w.options["scene_follow"]=True
        with patch("palette.source",side_effect=FileNotFoundError()),patch("time.monotonic",return_value=40) as now:
            with self.assertRaises(FileNotFoundError):
                w.change("refresh",None)
            result=w.updates.get_nowait()
            self.assertTrue(result["inventory_only"])
            self.assertTrue(any(r["exe"]=="chatgpt.exe" for r in result["observed"]))
            self.running.pop("chatgpt.exe")
            self.running["newapp.exe"]=("newapp.exe","")
            now.return_value=50
            with self.assertRaises(FileNotFoundError):
                w.change("tick",None)
            more=w.updates.get_nowait()
            self.assertTrue(any(r["exe"]=="newapp.exe" for r in more["observed"]))
            self.assertFalse(any(r["exe"]=="chatgpt.exe" for r in more["observed"]))
        self.assertNotIn("observed",w.state)

    def test_rescan_preserves_current_paused_and_route_states_and_reports_discovery_failure(self):
        t.prepare_resident()
        w=sync.Watcher()
        w.options.update(scene_follow=True,paused=False)
        w.state={"palette":{"stub":True}}
        old=dict(w.options)
        with patch("targets.high_contrast",return_value=True),patch("app_catalog.observe",side_effect=OSError):
            w.change("rescan",None)
            result=w.updates.get_nowait()
            self.assertIn("识别受限",result["notice"])
            self.assertIn("高对比度",result["notice"])
            self.assertFalse(result["observed"])
        self.assertEqual(w.options,old)
