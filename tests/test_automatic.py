import tempfile
import unittest
import json
from pathlib import Path
import sys
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import discover
import targets as t
import adapters as a
import tint
import palette
from PIL import Image

class Automatic(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.b=b=Path(folder.name)
        for obj in (patch.multiple(a,USER=b,ROAM=b/'roaming',LOCAL=b/'local'),patch.object(t,'DATA',b/'data')):
            obj.start()
            self.addCleanup(obj.stop)
        Image.new("RGB",(35,35),"#3768ad").save(b/"blue.png")
        Image.new("RGB",(35,35),"#be4531").save(b/"red.png")
        self.p=palette.palette(b/"blue.png")
        self.alt=palette.palette(b/"red.png")
        self.reader=discover.Discovery()
        self.editor=a.ROAM/"NewIDE/User/settings.json"
        self.terminal=a.LOCAL/"Packages/MyTerminal/LocalState/settings.json"
        self.cmd=a.LOCAL/"Packages/AnotherPalette/LocalState/settings.json"

    def scan(self,p,**opts):
        return self.reader.scan(p,opts,True)

    def test_new_editor_comments_and_rollback(self):
        self.assertEqual(self.scan(self.p),{})
        text='{\r\n  // keep this\r\n  "editor.fontSize": 18, "q":"https://example.com",\r\n  "workbench.colorCustomizations": { /*a*/"editor.foreground":"#ABCDE0", "extra":"#123456",},\r\n}'
        t.atomic(self.editor,text)
        result=self.scan(self.p)
        self.assertEqual(len(result),1)
        doc=discover.parse(self.editor.read_text())
        self.assertEqual(doc[discover.FIELD]["extra"],"#123456")
        self.assertIn("// keep this",self.editor.read_text())
        self.assertIn("/*a*/",self.editor.read_text())
        self.assertIn("editor.background",doc[discover.FIELD])
        stamp=self.editor.stat().st_mtime_ns
        self.reader.scan(self.p,{},False)
        self.assertEqual(self.editor.stat().st_mtime_ns,stamp)
        self.scan(self.alt)
        self.assertNotEqual(discover.parse(self.editor.read_text())[discover.FIELD]["editor.background"],doc[discover.FIELD]["editor.background"])
        self.scan(self.alt,excluded=list(result))
        self.assertEqual(discover.parse(self.editor.read_text()),discover.parse(text))
        self.assertEqual(t.Manager().state,{})

    def test_new_terminal_rollback(self):
        initial={"defaultProfile":"x","profiles":{"list":[],"defaults":{"padding":"6","colorScheme":"Other"}},"schemes":[{"name":"Other"}]}
        t.write_json(self.terminal,initial)
        self.assertEqual(len(self.scan(self.p)),1)
        self.assertEqual(t.read_json(self.terminal,{})["profiles"]["defaults"]["colorScheme"],"LakeTone")
        self.scan(self.alt)
        self.scan(None)
        self.assertEqual(t.read_json(self.terminal,{}),initial)

    def test_skip_ambiguous_unrelated_and_symlinks(self):
        t.atomic(self.editor,'{"theme": "dark"}')
        t.atomic(self.terminal,'{"profiles":[]}')
        self.assertFalse(self.scan(self.p))
        t.atomic(self.editor,'{"editor.size":7,"editor.size":8}')
        self.assertFalse(self.scan(self.p))
        self.assertEqual(self.editor.read_text(),'{"editor.size":7,"editor.size":8}')

    def test_new_compatible_color_settings(self):
        sample=dict(ColorizationMode="None",CustomThemeColorIntensity=100,
                    CustomThemeColor=dict(A=0,R=255,G=255,B=255),BackdropStyle="Acrylic",unrelated=42)
        t.write_json(self.cmd,sample)
        self.assertEqual(len(self.scan(self.p)),1)
        self.assertEqual(t.read_json(self.cmd,{})["ColorizationMode"],"CustomColor")
        self.assertEqual(t.read_json(self.cmd,{})["unrelated"],42)
        self.scan(None)
        self.assertEqual(t.read_json(self.cmd,{}),sample)

    def test_edited_colors_not_overwritten(self):
        t.write_json(self.editor,{"workbench.colorTheme":"Dark"})
        self.scan(self.p)
        d=t.read_json(self.editor,{})
        d[discover.FIELD]["editor.foreground"]="#FFAACC"
        t.write_json(self.editor,d)
        result=self.scan(self.alt)
        self.assertIn("手动",next(iter(result.values()))["status"])
        self.assertEqual(t.read_json(self.editor,{}),d)

    def test_distinct_and_stable(self):
        def fn(k):
            return tint.appcolor(self.p,"window/"+k)
        self.assertEqual(fn("myapp.exe"),fn("myapp.exe"))
        self.assertNotEqual(fn("myapp.exe"),fn("other.exe"))
        self.assertNotEqual(fn("myapp.exe"),tint.appcolor(self.alt,"window/myapp.exe"))

    def test_tint_lifecycle(self):
        tide=tint.Tint()
        from unittest.mock import MagicMock
        fake=MagicMock()
        fake.h=6789
        funcs=(patch.object(tint,'handle_pid',return_value=333),
               patch.object(tint,'visible',return_value=1),patch.object(tint,'prev',return_value=6789),
               patch.object(tint,'style',return_value=0),patch.object(tint,'bounds',return_value=(0,1,2,3)),
               patch.object(tint,'Layer',return_value=fake),patch.object(t,'high_contrast',return_value=False))
        for fn in funcs:
            fn.start()
            self.addCleanup(fn.stop)
        tide.tracked={7:(333,"newapp.exe")}
        tide.next_scan=float("inf")
        tide.step(self.p,{}, {})
        self.assertEqual(tide.counts,{"window/newapp.exe":1})
        first=tide.layers[7]
        tide.step(self.p,{"excluded":["window/newapp.exe"]},{})
        first.dispose.assert_called_once()
        self.assertFalse(tide.layers)
        tide.step(self.alt,{}, {})
        self.assertTrue(tide.layers)
        tide.step(self.p,{"paused":True},{})
        self.assertFalse(tide.layers)

    def test_lume_desktop_maximize_is_not_fullscreen(self):
        def area(h,out):
            out._obj.area=tint.R(0,0,2560,1600)
            out._obj.work=tint.R(0,0,2560,1600)
            return 1
        def extent(h,attribute,out,size):
            if attribute==9:
                out._obj.right=2560
                out._obj.bottom=1600
            return 0
        with patch.multiple(tint,visible=lambda h:1,minimized=lambda h:0,
                            get_attr=extent,monitor=lambda h,n:1,get_info=area,
                            maximized=lambda h:1,style=lambda h,i:0x17cf0000):
            self.assertEqual(tint.bounds(123),(0,0,2560,1600))
            with patch.object(tint,'maximized',return_value=0):
                self.assertIsNone(tint.bounds(123))
            with patch.object(tint,'style',return_value=0x90000000):
                self.assertIsNone(tint.bounds(123))

    def test_blocked_window_does_not_loop_or_disable_others(self):
        from unittest.mock import MagicMock
        fake=MagicMock()
        fake.h=5555
        def place(h,*args):
            if h==1:
                raise PermissionError(5,"access denied")
        fake.place.side_effect=place
        tide=tint.Tint()
        tide.next_scan=float("inf")
        tide.tracked={1:(123,"restricted.exe"),2:(321,"qq.exe")}
        with patch.multiple(tint,handle_pid=lambda h:tide.tracked[h][0],
                            visible=lambda h:1,prev=lambda h,n:5555,Layer=lambda:fake,
                            bounds=lambda h:(1,1,300,400)),patch.object(t,'high_contrast',return_value=False),\
             patch("tint.time.monotonic",return_value=100) as now:
            with self.assertLogs(level="WARNING") as logs:
                tide.step(self.p,{}, {})
            self.assertIn("restricted.exe",logs.output[0])
            self.assertEqual(tide.counts["window/qq.exe"],1)
            self.assertIn("权限受限",tide.failures["window/restricted.exe"])
            self.assertNotIn(1,tide.layers)
            fake.place.reset_mock()
            now.return_value=105
            tide.step(self.p,{}, {})
            self.assertEqual(fake.place.call_count,1)
            fake.place.side_effect=None
            now.return_value=131
            tide.step(self.p,{}, {})
            self.assertEqual(tide.failures,{})
            self.assertEqual(tide.counts["window/restricted.exe"],1)

    def test_real_window_styles(self):
        for name in ("chrome.exe","msedge.exe","antigravity.exe"):
            self.assertNotIn(name,tint.NATIVE)
            self.assertTrue(tint.window_style(name,"Chrome_WidgetWin_1",0x17cf0000,0x200100))
        self.assertTrue(tint.window_style("qq.exe","TXGuiFoundation",0x960c0000,0x80308))
        self.assertTrue(tint.window_style("qq.exe","TXGuiFoundation",0x96000000,0x80308))
        self.assertFalse(tint.window_style("qq.exe","TXGuiFoundation",0x96000000,0x80288))
        self.assertFalse(tint.window_style("qq.exe","TXGuiFoundation",0x960c0000,0x80328))
        self.assertFalse(tint.window_style("unrelated.exe","TXGuiFoundation",0x960c0000,0x80308))
        self.assertTrue(tint.window_style("another.exe","Chrome_WidgetWin_1",0x90000000,0x100))

    def test_partial_fallback_and_controls(self):
        from unittest.mock import MagicMock
        fake=MagicMock()
        fake.h=6789
        tide=tint.Tint()
        tide.tracked={i:(24,name) for i,name in enumerate(["chrome.exe","msedge.exe","antigravity.exe","qq.exe"])}
        tide.next_scan=float("inf")
        with patch.multiple(tint,handle_pid=lambda h:24,visible=lambda h:1,prev=lambda h,n:6789,
                            Layer=lambda:fake,bounds=lambda h:(1,2,300,400)),patch.object(t,'high_contrast',return_value=False):
            tide.step(self.p,{},{"x":{"name":"Antigravity","kind":"editor","status":"已同步"}})
            self.assertEqual(len(tide.layers),4)
            tide.step(self.p,{"chrome":False,"excluded":["window/qq.exe"]},{})
            self.assertEqual(set(tide.layers),{1,2})
            with patch.object(tint,"prev",return_value=8765):
                tide.step(self.p,{}, {})
                self.assertFalse(tide.layers)
                self.assertFalse(any(tide.counts.values()))
