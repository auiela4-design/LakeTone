"""Passive matte geometry and lifecycle. Win32 calls are mocked, not visual proof."""
from contextlib import contextmanager
import ctypes as C
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch, MagicMock

from PIL import Image,ImageChops

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import overlay
import palette
import scene
import targets as t
import tint


def theme():
    image=Image.new("RGB",(160,100),"#1A3653")
    image.paste("#FFC181",(0,0,160,50))
    return palette.palette(image)


class FrameRenderTests(unittest.TestCase):
    def test_existing_terminal_raster_only(self):
        p=theme()
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(t,"DATA",root))
        path=scene.ensure_asset(p,root/"scenes")
        p["scene_asset"]=str(path)
        with Image.open(path) as im, patch.object(scene,"render",side_effect=AssertionError("re-render")):
            self.assertEqual(tint.frame_asset(p).tobytes(),im.tobytes())
        for change in ({"scene_asset":str(root/"source.png")},{"seed":"#001122"}):
            with self.assertRaises(ValueError):
                tint.frame_asset(dict(p,**change))
        Image.new("RGB",(1440,900),"magenta").save(path)
        with self.assertRaises(ValueError):
            tint.frame_asset(p)

    def test_strips_never_paint_the_window_and_dib_is_zeroed(self):
        width,height,pad=456,342,13
        raw=C.create_string_buffer(b"\xff"*(width*height*4))
        @contextmanager
        def memory(w,h):
            self.assertEqual((w,h),(width,height))
            yield 5,C.addressof(raw)
        pic=scene.render(theme(),(288,180),"terminal")
        with patch.object(overlay,"dib",memory),patch.object(overlay,"update",return_value=1):
            overlay.upload_scene(51,(-200,10,width,height),pic,pad)
        output=Image.frombytes("RGBA",(width,height),raw.raw[:width*height*4],"raw","BGRA")
        client=output.crop((pad,pad*2,width-pad,height-pad))
        self.assertEqual(client.getextrema(),((0,0),)*4)
        self.assertEqual(output.getpixel((0,0)),(0,0,0,0))
        strip=output.crop((pad,0,width-pad,2*pad))
        self.assertEqual(strip.getchannel("A").getextrema(),(255,255))
        expected=pic.resize((width,pad*2),Image.Resampling.LANCZOS).crop((pad,0,width-pad,2*pad))
        self.assertIsNone(ImageChops.difference(strip.convert("RGB"),expected).getbbox())
        self.assertGreater(len(strip.getcolors(maxcolors=width*height)),12)
        with self.assertRaises(ValueError):
            list(overlay.scene_strips(pic,(15,50),20))

    def test_layer_has_no_input_or_activation(self):
        self.assertEqual(tint.dispatch(4,0x84,0,0),-1)
        self.assertEqual(tint.dispatch(4,0x21,0,0),3)
        with patch.multiple(tint,get_module=lambda name:99,register=lambda cls:1), \
                patch.object(tint,"create",return_value=3):
            self.assertEqual(tint.make(),3)
            ex=tint.create.call_args.args[0]
            self.assertEqual(ex & 0x080800A0,0x080800A0)
            self.assertFalse(ex & 8)


class FrameGuardTests(unittest.TestCase):
    box=(80,90,600,400)
    outer=(64,58,632,448)
    def setUp(self):
        def dwm(hwnd,attribute,ptr,n):
            if attribute==9:
                r=ptr._obj
                r.left,r.top,r.right,r.bottom=80,90,680,490
            return 0
        def info(m,ptr):
            ptr._obj.work=tint.R(0,0,1800,1000)
            return 1
        self.enterContext(patch.multiple(tint,foreground=lambda:7,visible=lambda h:1,
            minimized=lambda h:0,maximized=lambda h:0,style=lambda h,i:0x00cf0000 if i==-16 else 0,
            get_attr=dwm,prev=lambda h,n:0,monitor=lambda h,n:1,get_info=info,
            inspect_window=lambda h:(47,"example.exe"),get_affinity=lambda h,p:1,
            clear_desktop=lambda *args:18))
        self.enterContext(patch.object(overlay,"dpi",return_value=96))

    def plan(self):
        return tint.frame_plan(7,47,"example.exe",self.box,16)

    def test_guard_fails_closed(self):
        plan,reason=self.plan()
        self.assertEqual(plan,(self.outer,16,18))
        self.assertFalse(reason)
        def protected(h,ptr):
            ptr._obj.value=17
            return 1
        for func,replacement in [
                ("get_affinity",protected),("get_affinity",lambda h,p:0),
                ("foreground",lambda:4),("maximized",lambda h:1),("prev",lambda h,n:2),
                ("style",lambda h,n:0x00cf0000 if n==-16 else 8),
                ("get_attr",lambda *args:1),("get_info",lambda *a:0),
                ("monitor",lambda *a:0),("inspect_window",lambda h:None),
                ("clear_desktop",lambda *a:None)]:
            with self.subTest(func=func),patch.object(tint,func,replacement):
                plan,reason=self.plan()
                self.assertIsNone(plan)
                self.assertTrue(reason)
        for name in ("consent.exe","1password.exe","lockapp.exe","windowsterminal.exe"):
            with patch.object(tint,"inspect_window",return_value=(47,name)):
                self.assertIsNone(tint.frame_plan(7,47,name,self.box,16)[0])

    def test_depth_is_below_apps_and_never_topmost(self):
        with patch.object(tint,"make",return_value=39):
            layer=tint.Matte()
        plan=self.plan()[0]
        with patch.object(tint,"prev",side_effect=[25,39]),patch.object(tint,"position",return_value=1) as position:
            self.assertTrue(layer.place_at_desktop(7,plan))
            self.assertEqual(position.call_args.args,(39,25,*self.outer,0x0250))
        with patch.object(tint,"style",return_value=8),patch.object(tint,"prev",return_value=25),\
                patch.object(tint,"position") as position:
            self.assertFalse(layer.place_at_desktop(7,plan))
            position.assert_not_called()


class FreeSpaceTests(unittest.TestCase):
    def test_neighbor_overlap_unmeasurable_or_unrecognized_shell_blocks_matte(self):
        def run(neighbor,shell_class="WorkerW"):
            def enum(visit,_):
                return all(visit(h,0) for h in (7,9,10,11))
            def rect(h,out):
                if h==9 and not neighbor:
                    return 0
                r=out._obj
                r.left,r.top,r.right,r.bottom=neighbor if h==9 else (-1600,0,0,900)
                return 1
            def getclass(h,out,n):
                out.value=shell_class
                return len(shell_class)
            with patch.multiple(tint,enum=enum,visible=lambda h:1,minimized=lambda h:0,
                    get_attr=lambda *args:0,get_rect=rect,get_class=getclass,shell_window=lambda:11,
                    handle_pid=lambda h:h):
                return tint.clear_desktop(7,(-1400,100,300,200),(-1410,80,320,230),10)
        self.assertEqual(run((-1000,10,-200,300)),11)
        self.assertEqual(run((-1300,150,-1200,250)),11)
        for neighbor in (None,(-1405,101,-1140,130),(-1200,60,-1000,88),
                         (-1210,299,-1100,305),(-1111,270,-1095,280)):
            self.assertIsNone(run(neighbor))
        self.assertIsNone(run((-1000,10,-200,300),"CabinetWClass"))


class FrameLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.p=dict(theme(),scene_asset="asset-1")
        self.options={"tint":True,"tint_mode":"scene","chrome":False}
        self.tide=tint.Tint()
        self.tide.next_scan=float("inf")
        self.tide.tracked={7:(47,"chrome.exe"),8:(48,"editor.exe")}
        self.key="window/chrome.exe"
        self.plan=((64,58,632,448),16,18)
        self.enterContext(patch.object(t,"high_contrast",return_value=False))
        self.enterContext(patch.multiple(tint,foreground=lambda:7,handle_pid=lambda h:h+40,
                    bounds=lambda h:(80,90,600,400),frame_plan=MagicMock(return_value=(self.plan,"")),
                    make=lambda:11,close=MagicMock(),frame_asset=MagicMock(return_value=object())))
        self.enterContext(patch.object(tint.Matte,"place_at_desktop",return_value=True))
        self.upload=self.enterContext(patch.object(overlay,"upload_scene"))
        self.wash=self.enterContext(patch.object(overlay,"upload"))

    def step(self,**updates):
        self.tide.step(self.p,{**self.options,**updates},
            {"x":{"name":"Editor","kind":"editor","status":"已同步"}})

    def test_explicit_only_and_release_on_focus_drag_pause_and_exclusion(self):
        self.assertNotEqual(tint.settings({},self.key)[0],"scene")
        self.step(tint=False)
        self.upload.assert_not_called()
        self.step()
        self.assertEqual(self.tide.framed,{self.key:1})
        self.assertIn("前台",self.tide.reasons["window/editor.exe"])
        self.step()
        self.upload.assert_called_once()
        self.p["scene_asset"]="asset-2"
        self.step()
        self.assertEqual(self.upload.call_count,2)
        with patch.object(tint,"foreground",return_value=8):
            self.step()
            self.assertEqual(self.tide.framed,{"window/editor.exe":1})
        self.tide.moving={99}
        self.step()
        self.assertFalse(self.tide.layers)
        self.tide.moving.clear()
        self.step(excluded=[self.key])
        self.assertFalse(self.tide.layers)
        self.step()
        self.assertTrue(self.tide.layers)
        self.step(paused=True)
        self.assertFalse(self.tide.layers)
        self.assertFalse(self.tide.framed)
        self.wash.assert_not_called()

    def test_race_after_upload_is_not_shown_and_does_not_fallback_to_wash(self):
        tint.frame_plan.side_effect=[(self.plan,""),(None,"周边有遮挡")]
        self.step()
        self.assertEqual(self.tide.reasons[self.key],"周边有遮挡")
        self.assertFalse(self.tide.layers)
        self.assertFalse(self.tide.framed)
        self.assertFalse(self.tide.counts[self.key])
        tint.close.assert_called_once_with(11)
        self.wash.assert_not_called()
