"""Exercise the real Tk canvas without starting the wallpaper watcher or tray."""
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import tkinter as tk

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import main

class StartupTest(TestCase):
    def test_migration_precedes_log_directory_creation(self):
        with patch.object(sys,"argv",["Inhue.exe","--resident"]),patch("main.instance",return_value=1),\
             patch("main.t.migrate_legacy") as migrate,patch("main.t.prepare_resident"),patch("main.sync.configure_log",side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                main.main()
            migrate.assert_called_once_with()

    def test_failed_migration_stops_before_writing_preferences(self):
        with patch.object(sys,"argv",["Inhue.exe","--resident"]),patch("main.instance",return_value=1),\
             patch("main.t.migrate_legacy",side_effect=ValueError("original.json")),\
             patch("main.messagebox.showerror") as error,patch("main.sync.configure_log") as log:
            main.main()
            log.assert_not_called()
            self.assertEqual(error.call_args.args[0],"入画 · Inhue")
            self.assertIn("original.json",error.call_args.args[1])

    def test_control_paths_skip_migration(self):
        with patch("main.t.migrate_legacy") as migrate,patch("main.sync.configure_log") as log,\
             patch("main.instance",return_value=None),patch("main.k32"),patch("main.smoke") as smoke:
            for args in (["--self-test"],["--quit"],["--resident"]):
                with patch.object(sys,"argv",["Inhue.exe",*args]):
                    main.main()
            smoke.assert_called_once_with()
            migrate.assert_not_called()
            log.assert_not_called()

    def test_named_events(self):
        with patch("main.k32") as kernel,patch("main.C.get_last_error",return_value=0):
            main.instance()
            main.stop_event()
            self.assertEqual([c.args[-1] for c in kernel.CreateEventW.call_args_list],
                             [r"Local\Inhue.v1.Show",r"Local\Inhue.v2.Stop"])

    def test_self_test_isolates_export_even_on_failure(self):
        before=main.t.DATA
        def fail_export(p):
            self.assertNotEqual(main.t.DATA,before)
            self.assertTrue(main.t.DATA.is_dir())
            raise OSError("offline export failed")
        with patch("main.t.export",side_effect=fail_export):
            with self.assertRaisesRegex(OSError,"offline export failed"):
                main.smoke()
        self.assertEqual(main.t.DATA,before)

class ResizeTest(TestCase):
    def setUp(self):
        self.root=tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        p=main.palette.palette(main.Image.new("RGB",(24,24),"#224C92"))
        state=dict(palette=p,source="Wallpaper Engine",path=str(Path(main.__file__).with_name("inhue.ico")),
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
                    self.assertEqual(len(self.w.areas),(24 if self.w.settings else 29)+len(main.overlay.MODES))
                    for j,(a,b,c,d,_) in enumerate(self.w.areas):
                        for e,f,g,h,_ in self.w.areas[j+1:]:
                            self.assertTrue(a+c<=e or e+g<=a or b+d<=f or f+h<=b)

    def test_brand_atmosphere_and_harmony(self):
        self.assertEqual(self.root.title(),main.dialogs.PRODUCT)
        p=self.w.state["palette"]
        canvas=self.w.canvas
        for mode in ("dark","light"):
            p["mode"]=mode
            d=p[mode]
            self.size(804,678)
            self.assertEqual(canvas.cget("bg"),d["canvas"])
            texts=[canvas.itemcget(i,"text") for i in canvas.find_all() if canvas.type(i)=="text"]
            self.assertIn(main.palette.MODES[mode]+" · "+p["atmosphere"]["label"],texts)
            with patch.object(self.w,"box") as box:
                self.w.harmony(0,0,110,10)
            self.assertEqual([(c.args[2],c.args[5]) for c in box.call_args_list],
                             [(30,d["canvas"]),(30,d["surface"]),(18,d["accent_soft"]),
                              (12,d["secondary"]),(6,d["accent"]),(4,d["tertiary"])])

    def test_identical_app_chips(self):
        self.w.wash.entries={"window/app.exe":"Example"}
        self.w.state["discovered"]={"plugin/a":{"name":"Typora","kind":"plugin","status":"重开生效"}}
        for automatic,count in ((False,len(main.adapters.LABELS)),(True,2)):
            self.w.automatic=automatic
            self.size(750,500)
            canvas=self.w.canvas
            fills=[canvas.itemcget(i,"fill") for i in canvas.find_withtag("chip")]
            self.assertEqual(fills,[self.w.d[k] for k in ("accent","tertiary","surface")]*count)

    def test_paused_migration_without_cached_palette(self):
        self.w.state={"options":dict(self.w.state["options"],paused=True),"startup":False}
        self.size(400,320)
        canvas=self.w.canvas
        self.assertEqual(canvas.cget("bg"),main.DEFAULT_COLORS["canvas"])
        self.assertFalse(canvas.find_withtag("chip"))
        texts=[canvas.itemcget(i,"text") for i in canvas.find_all() if canvas.type(i)=="text"]
        self.assertIn("已暂停同步",texts)

    def test_reflow_and_clicks(self):
        self.size(440,440)
        self.assertGreater(self.w.page_pixels,440)
        self.assertEqual(self.w.areas[12+len(main.overlay.MODES)][0],self.w.areas[19+len(main.overlay.MODES)][0])
        self.w.canvas.yview_moveto(1)
        offset=self.w.canvas.canvasy(0)
        self.assertGreater(offset,0)
        x,y,w,h,fn=self.w.areas[-1]
        event=SimpleNamespace(x=int(x+w/2),y=int(y+h/2-offset))
        self.assertIs(self.w.locate(event),fn)
        self.size(1550,900)
        self.assertEqual(self.w.page_pixels,900)
        self.assertEqual(self.w.canvas.canvasy(0),0)
        self.assertEqual(self.w.areas[12+len(main.overlay.MODES)][1],self.w.areas[19+len(main.overlay.MODES)][1])

    def test_auto_page(self):
        self.w.automatic=True
        self.w.wash.entries={"window/app%d.exe"%i:"App %d"%i for i in range(26)}
        for size in [(400,320),(804,678),(1550,900)]:
            self.size(*size)
            self.assertEqual(len(self.w.areas),76+len(main.overlay.MODES))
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
            self.assertTrue(dlg.title().endswith("入画 · Inhue"))
            dlg.destroy()
