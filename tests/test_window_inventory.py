"""Read-only current-user observations; no Win32 calls target real applications."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, Mock
import ctypes
from ctypes import wintypes
import os
import sys
import unittest
import psutil
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import adapters as a
import app_catalog as apps
import targets as t
from fixtures import fixture_folder


class FakeDesktop:
    def __init__(self):
        self.windows={}
        self.children={}
        self.pids={}
        self.packages={}
        self.active=set()
        self.lookups=[]

    def window(self,h,pid,name,cls="Chrome_WidgetWin_1",aux=False,user="self",package="",parent=None):
        self.pids[pid]=(name,user)
        self.windows[h]=(pid,cls,aux)
        self.packages[pid]=package
        self.children.setdefault(parent,[]).append(h)

    def handles(self,parent=None):
        return self.children.get(parent,[])

    def details(self,h,child=False):
        return self.windows.get(h)

    def pid(self,h):
        return self.windows[h][0]

    def package(self,pid):
        return self.packages[pid]

    def installed(self,id):
        self.lookups.append(id)
        return id in self.active

    def process(self,pid=None):
        if pid is None:
            return SimpleNamespace(username=lambda:"self")
        if pid not in self.pids:
            raise psutil.NoSuchProcess(pid)
        name,user=self.pids[pid]
        return SimpleNamespace(username=lambda:user,name=lambda:name)


class ReadOnlyInventory(unittest.TestCase):
    def setUp(self):
        root=self.enterContext(fixture_folder())
        self.enterContext(patch.multiple(a,LOCAL=root/"Local",ROAM=root/"Roam",USER=root))
        self.enterContext(patch.multiple(t,CONFIG=root/".codex/config.toml",TERMINAL=a.LOCAL/"stable.json",
                                         DATA=root/"data"))
        self.view=FakeDesktop()
        self.enterContext(patch.object(apps,"_WindowsView",return_value=self.view))
        self.enterContext(patch("psutil.Process",side_effect=self.view.process))
        self.enterContext(patch("psutil.process_iter",side_effect=AssertionError("full process scan")))
        self.enterContext(patch("os.getpid",return_value=9000))

    def observe(self):
        # All writes, settings reads, title access and tint decisions remain out of scope.
        for target in ("targets.atomic","targets.reg_set","targets.read_json","targets.Manager",
                       "adapters.more","pathlib.Path.read_text","pathlib.Path.read_bytes"):
            self.enterContext(patch(target,side_effect=AssertionError(target)))
        return apps.observe()

    def test_chatgpt_companion_under_codex_store_package_is_independent_of_cli(self):
        t.atomic(t.CONFIG,"[desktop]\n")
        identity="OpenAI.Codex_123456789abcd"
        (a.LOCAL/"Packages"/identity).mkdir(parents=True)
        self.view.active.add(identity)
        self.view.window(3,33,"ChatGPT.exe",aux=True,package="openai.codex")
        self.view.window(4,33,"ChatGPT.exe",package="openai.codex")
        [row]=self.observe()
        self.assertEqual(row["name"],"ChatGPT / Codex")
        self.assertEqual(row["exe"],"chatgpt.exe")
        self.assertEqual(row["source"],"运行中")
        self.assertTrue(row["packaged"])
        self.assertFalse(row["config_ready"])
        self.assertEqual(row["route"],"")
        self.assertIn("未接入聊天背景图",row["status"])
        self.assertEqual(row["capability"],"unknown")
        self.assertTrue(all("123456789abcd" not in str(v) for v in row.values()))
        self.assertFalse(t.DATA.exists())

    def test_running_uses_only_actual_current_user_windows(self):
        for h,name in enumerate(("foo.exe","Chrome.exe","Codex.exe","ChatGPT.exe","QQ.exe"),start=1):
            self.view.window(h,h,name)
        self.view.window(6,2,"Chrome.exe")
        self.view.window(7,7,"Bitwarden.exe")
        self.view.window(8,8,"Colleague.exe",user="other")
        self.view.window(9,9,"Explorer.exe",cls="Progman")
        self.view.window(10,10,"Unsafe/Path.exe")
        self.view.window(11,11,"another\u202e.exe")
        self.view.window(12,12,"Panel.exe",aux=True)
        self.view.window(13,13,"Invisible.exe")
        self.view.windows[13]=None
        self.view.window(14,14,"Stale.exe")
        del self.view.pids[14]
        self.view.window(15,9000,"Inhue-test.exe")
        self.view.window(16,16,"WindowReused.exe")
        pid=self.view.pid
        self.view.pid=lambda h:888 if h==16 else pid(h)
        rows=self.observe()
        self.assertEqual(rows[0]["name"],"ChatGPT")
        self.assertEqual({r["exe"] for r in rows},{"foo.exe","chrome.exe","codex.exe","chatgpt.exe","qq.exe"})
        self.assertEqual(len(rows),5)
        self.assertEqual(next(r["capability"] for r in rows if r["exe"]=="chrome.exe"),"manual")
        self.assertTrue(all(r["source"]=="运行中" for r in rows))
        self.view.children.clear()
        self.assertFalse(apps.observe())

    def test_desktop_hint_cannot_be_established_by_a_cli_or_stale_package_directory(self):
        self.view.pids[2]=("ChatGPT.exe","self")
        self.view.window(3,3,"codex.exe",cls="ConsoleWindowClass")
        t.atomic(t.CONFIG,"[desktop]\n")
        base=a.LOCAL/"Packages"
        known="OpenAI.Codex_123456789abcd"
        for x in [known,"OpenAI.Codex.Test_123456789abcd","Unknown_123456789abcd","OpenAI.Codex_fake"]:
            (base/x).mkdir(parents=True)
        self.assertFalse(self.observe())
        self.assertEqual(self.view.lookups,[known])
        self.view.active.add(known)
        [row]=apps.observe()
        self.assertEqual(row["source"],"已安装")
        self.assertEqual(row["exe"],"")
        self.assertFalse(row["config_ready"])
        self.view.active.clear()
        self.assertFalse(apps.observe())

    def test_uwp_container_requires_independent_known_child_identity(self):
        self.view.window(1,1,"ApplicationFrameHost.exe",cls="ApplicationFrameWindow")
        self.view.window(2,2,"UnknownChild.exe",cls="Windows.UI.Core.CoreWindow",parent=1)
        self.view.window(3,3,"CalculatorApp.exe",cls="Windows.UI.Core.CoreWindow",parent=1,
                         package="microsoft.windowscalculator")
        self.view.window(4,4,"WindowsTerminal.exe",package="microsoft.windowsterminalpreview")
        rows=self.observe()
        self.assertEqual({r["name"] for r in rows},{"计算器","Windows Terminal Preview"})
        self.assertTrue(all(r["packaged"] for r in rows))

    def test_no_settings_content_needed_and_installed_is_not_inferred_from_settings(self):
        t.atomic(a.ROAM/"Code/User/settings.json","not parsed")
        t.atomic(a.ROAM/"obsidian/obsidian.json","not parsed")
        t.atomic(a.USER/".wezterm.lua","not executed")
        t.atomic(a.LOCAL/"Microsoft/Windows Terminal/settings.json","not parsed")
        self.view.window(1,1,"Wezterm-gui.exe")
        self.view.window(2,2,"Typora.exe")
        rows={r["route"]:r for r in self.observe()}
        self.assertEqual(set(rows),{"editor","obsidian","terminal","wezterm","typora"})
        self.assertEqual(rows["editor"]["source"],"配置已识别")
        self.assertEqual(rows["editor"]["capability"],"palette")
        self.assertEqual(rows["wezterm"]["source"],"运行中")
        self.assertTrue(rows["wezterm"]["config_ready"])
        self.assertFalse(rows["typora"]["config_ready"])
        with patch("targets.linked",return_value=True):
            self.assertEqual({r["route"] for r in apps.observe()},{"wezterm","typora"})
            self.assertFalse(any(r["config_ready"] for r in apps.observe()))

    def test_partial_source_failure_does_not_mask_other_sources(self):
        self.view.window(1,1,"ChatGPT.exe")
        self.view.package=Mock(side_effect=PermissionError())
        with patch.object(apps,"_configured",side_effect=PermissionError()), \
                patch.object(apps,"_installed",side_effect=PermissionError()):
            [row]=self.observe()
        self.assertEqual(row["name"],"ChatGPT")
        self.assertFalse(row["packaged"])
        self.assertTrue(row["status"].startswith("运行中"))


class WindowMetadataTests(unittest.TestCase):
    def setUp(self):
        self.v=v=apps._WindowsView.__new__(apps._WindowsView)
        v.c=ctypes
        v.w=wintypes
        def bounds(h,ptr):
            ptr._obj.right=780
            ptr._obj.bottom=340
            return True
        def readclass(h,buf,size):
            buf.value="Chrome_WidgetWin_1"
            return len(buf.value)
        v.rect=bounds
        v.cls=readclass
        v.visible=lambda h:True
        v.minimized=lambda h:False
        v.style=lambda h,flag:0
        v.owner=lambda h,flag:0
        v.pid=lambda h:42
        v.attr=lambda *a:0

    def test_independent_picker_accepts_plain_frameless_windows_but_not_hidden_or_cloaked(self):
        v=self.v
        self.assertEqual(v.details(1),(42,"Chrome_WidgetWin_1",False))
        v.style=lambda h,flag:0x80 if flag==-20 else 0
        self.assertEqual(v.details(1),(42,"Chrome_WidgetWin_1",True))
        for attr,fn in (("style",lambda h,flag:0x40000000),("minimized",lambda h:True),
                        ("visible",lambda h:False),("attr",lambda *a:-1)):
            with patch.object(v,attr,fn):
                self.assertIsNone(v.details(1))
        def cloak(h,tag,ptr,size):
            ptr._obj.value=1
            return 0
        v.attr=cloak
        self.assertIsNone(v.details(1))

    def test_win32_only_queries_limited_package_metadata(self):
        v=self.v
        def package(handle,size,buf):
            buf.value="OpenAI.Codex_123456789abcd"
            return 0
        def count(family,n,names,size,buf):
            self.assertIsNone(names)
            self.assertIsNone(buf)
            n._obj.value=1
            size._obj.value=50
            return 122
        v.query=Mock(return_value=33)
        v.close=Mock()
        v.family=package
        v.packages=count
        self.assertTrue(v.installed("OpenAI.Codex_123456789abcd"))
        self.assertEqual(v.package(9),"openai.codex")
        v.query.assert_called_once_with(0x1000,False,9)
        v.close.assert_called_once_with(33)
        v.query.return_value=0
        self.assertEqual(v.package(11),"")
        v.packages=lambda *args:0
        self.assertFalse(v.installed("OpenAI.Codex_123456789abcd"))


    def test_missing_store_exports_are_optional(self):
        kernel=SimpleNamespace(OpenProcess=Mock(),CloseHandle=Mock())
        with patch("ctypes.WinDLL",side_effect=[Mock(),kernel,Mock()]):
            v=apps._WindowsView()
        self.assertFalse(v.installed("OpenAI.Codex_123456789abcd"))
        self.assertFalse(v.package(4))
        kernel.OpenProcess.assert_not_called()
        self.assertTrue(callable(v.handles))
