"""Desktop recognition and in-content capability must be independent."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import app_catalog as ac
import dialogs
import terminal_theme as wt

class DesktopSignals(unittest.TestCase):
    def test_minimized_window_is_not_a_content_route(self):
        view=ac._WindowsView.__new__(ac._WindowsView)
        view.handles=lambda:[101]
        view.details=lambda *_:None
        view.pid=lambda h:201
        view.minimized=lambda h:True
        view.visible=lambda h:True
        view.package=lambda pid:"openai.codex"
        view.style=lambda h,n:0
        view.owner=lambda *args:0
        def cls(h,buf,n):
            buf.value="Chrome_WidgetWin_1"
            return len(buf.value)
        view.cls=cls
        import ctypes
        view.c=ctypes
        view.attr=lambda *args:0
        from ctypes import wintypes
        view.w=wintypes
        def proc(pid=None):
            return SimpleNamespace(username=lambda:"local",name=lambda:"ChatGPT.exe")
        with patch.object(ac,"_WindowsView",return_value=view),patch("psutil.Process",side_effect=proc), \
                patch.object(ac,"_installed",return_value={"codex.exe":"openai.codex"}), \
                patch.object(ac,"_configured",return_value=set()),patch("targets.atomic",side_effect=AssertionError):
            rows=ac.observe()
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["source"],"运行中")
        self.assertIn("最小化",rows[0]["status"])
        self.assertEqual(rows[0]["capability"],"unknown")
        self.assertEqual(rows[0]["route"],"")
        self.assertIn("不能",dialogs.explain(rows[0]))

    def test_chatgpt_visible_and_codex_package_no_false_duplicate(self):
        with patch.object(ac,"_WindowsView",return_value=object()), \
                patch.object(ac,"_running",return_value={"chatgpt.exe":("chatgpt.exe","")}), \
                patch.object(ac,"_installed",return_value={"codex.exe":"openai.codex"}), \
                patch.object(ac,"_configured",return_value=set()):
            rows=ac.observe()
        self.assertEqual(len([r for r in rows if r["source"]=="运行中"]),1)
        self.assertFalse(any(r["name"]=="ChatGPT / Codex" for r in rows))
        self.assertEqual({r["capability"] for r in rows},{"unknown"})

    def test_terminal_per_profile_evidence(self):
        defaults={"backgroundImage":"test"}
        doc={"profiles":{"defaults":defaults,"list":[
            {"name":"private","colorScheme":"Inhue Preview Test"},
            {"name":"secret","backgroundImageOpacity":0},{"backgroundImage":"custom"},
            {"hidden":True,"backgroundImage":"private"}]}}
        result=wt._status(doc,"test")
        for item in ("#1 仅配色","#2 透明度为零","#3 独立背景"):
            self.assertIn(item,result)
        self.assertNotIn("secret",result)
        self.assertNotIn("private",result)
        self.assertEqual(result.proof.visible,"unknown")
