"""Exercise the real Tk canvas without starting the wallpaper watcher or tray."""
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import tkinter as tk

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import main

class ResizeTest(TestCase):
    def setUp(self):
        self.root=tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        colors=dict(main.DEFAULT_COLORS,added="#79DEC0")
        p=dict(seed="#224C92",dark=colors,light=colors,mode="dark",windows=["#123456"]*7)
        state=dict(palette=p,source="Wallpaper Engine",path=str(Path(main.__file__).with_name("laketone.ico")),
                   title="Galaxy Lake",time="12:34:56")
        options={key:True for key in main.adapters.LABELS}
        options.update(paused=False,prefer_engine=True,mode="dark")
        with patch("main.sync.Watcher",return_value=SimpleNamespace(state=state,options=options,run=None)),\
             patch("main.sync.autostart",return_value=True),patch("main.pystray.Icon"),\
             patch("main.threading.Thread"),patch.object(self.root,"after"):
            self.w=main.Window(self.root,None)
        self.w.base_scale=1
        self.assertTrue(all(map(int,self.root.resizable())))

    def size(self,width,height):
        self.w.viewport=(width,height)
        self.w.redraw()

    def test_preference_display_accepts_installed_shortcut(self):
        with patch.object(sys,'frozen',True,create=True):
            for command in (main.sync.launch_cmd(),f'"{main.sync.EXE}" --background'):
                with patch("targets.reg_get",return_value=[1,command]):
                    self.assertTrue(main.sync.autostart())

    def test_bounds(self):
        for width,height in [(400,320),(475,950),(749,640),(750,500),(804,678),(1200,750),(2560,1600)]:
            for self.w.settings in (True,False):
                with self.subTest(width=width,height=height,settings=self.w.settings):
                    self.size(width,height)
                    x,y,x2,y2=self.w.canvas.bbox("all")
                    self.assertGreaterEqual(min(x,y),0)
                    self.assertLessEqual(x2,width)
                    self.assertLessEqual(y2,self.w.page_pixels)
                    self.assertEqual(len(self.w.areas),27 if self.w.settings else 32)
                    for j,(a,b,c,d,_) in enumerate(self.w.areas):
                        for e,f,g,h,_ in self.w.areas[j+1:]:
                            self.assertTrue(a+c<=e or e+g<=a or b+d<=f or f+h<=b)

    def test_reflow_and_clicks(self):
        self.size(440,440)
        self.assertGreater(self.w.page_pixels,440)
        self.assertEqual(self.w.areas[15][0],self.w.areas[22][0])
        self.w.canvas.yview_moveto(1)
        offset=self.w.canvas.canvasy(0)
        self.assertGreater(offset,0)
        x,y,w,h,fn=self.w.areas[-1]
        event=SimpleNamespace(x=int(x+w/2),y=int(y+h/2-offset))
        self.assertIs(self.w.locate(event),fn)
        self.size(1550,900)
        self.assertEqual(self.w.page_pixels,900)
        self.assertEqual(self.w.canvas.canvasy(0),0)
        self.assertEqual(self.w.areas[15][1],self.w.areas[22][1])

    def test_auto_page(self):
        self.w.automatic=True
        self.w.wash.entries={"window/app%d.exe"%i:"App %d"%i for i in range(26)}
        for size in [(400,320),(804,678),(1550,900)]:
            self.size(*size)
            self.assertEqual(len(self.w.areas),76)
            x,y,x2,y2=self.w.canvas.bbox("all")
            self.assertLessEqual(x2,size[0])
            self.assertLessEqual(y2,self.w.page_pixels)

    def test_temporary_comparison_does_not_save_options(self):
        self.w.automatic=True
        self.w.ready=True
        before=self.w.state["options"].copy()
        with patch("main.time.monotonic",return_value=100) as now,patch.object(self.w.wash,"step") as step:
            self.w.compare()
            self.assertFalse(step.call_args.args[1]["tint"])
            self.assertEqual(self.w.compare_seconds,5)
            now.return_value=105.1
            self.w.update_layers()
            self.assertTrue(step.call_args.args[1].get("tint",True))
            self.assertEqual(self.w.compare_seconds,0)
            self.w.compare()
            self.w.compare()
            self.assertEqual(self.w.compare_seconds,0)
        self.assertEqual(self.w.state["options"],before)


    def test_new_controls(self):
        self.size(804,678)
        with patch.object(self.w,"command") as command:
            for index in range(4):
                self.w.areas[3+index][-1]()
                command.assert_called_with("option",("candidate",index))
            for i,name in enumerate(main.palette.STYLES):
                self.w.areas[8+i][-1]()
                command.assert_called_with("option",("style",name))
            for i,name in enumerate(main.overlay.MODES):
                self.w.areas[12+i][-1]()
                command.assert_called_with("option",("tint_mode",name))
            key="window/qq.exe"
            self.w.customize(key,"wash","10")
            command.assert_called_with("option",("window_options",{key:{"mode":"wash","strength":10}}))
            self.w.customize(key,"","")
            command.assert_called_with("option",("window_options",{}))

    def test_dialogs_and_mixed_rows(self):
        self.w.automatic=True
        self.w.state["discovered"]={"plugin/a":{"name":"Typora","kind":"plugin","status":"重开生效"}}
        self.w.state["browsers"]={"Chrome":["Default","Profile 2"],"Edge":["Default"]}
        for size in ((400,340),(750,600),(804,678),(1550,900)):
            self.size(*size)
            for j,(x,y,w,h,_) in enumerate(self.w.areas):
                for a,b,u,v,_ in self.w.areas[j+1:]:
                    self.assertTrue(x+w<=a or a+u<=x or y+h<=b or b+v<=y)
        for dlg in (main.dialogs.override(self.w,"window/qq.exe","QQ"),main.dialogs.browser(self.w)):
            self.assertTrue(dlg.winfo_exists())
            dlg.destroy()
