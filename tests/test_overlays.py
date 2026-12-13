import ctypes as C
from pathlib import Path
import sys
import unittest
from unittest.mock import patch,MagicMock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import overlay as o
import events as e
import tint

class LayerTests(unittest.TestCase):
    colors=("#FF6600","#2478FF")

    def test_gradient(self):
        ambient=list(o.rows(17,100,self.colors,"ambient",20))
        self.assertEqual(ambient[0][:4],bytes((0,20,51,51)))
        alpha=[r[3] for r in ambient]
        self.assertEqual(alpha,sorted(alpha,reverse=True))
        self.assertEqual(sum(alpha[65:]),0)
        for mode in o.MODES:
            for row in o.rows(17,20,self.colors,mode,16,8):
                self.assertEqual(len(row),68)
                for b,g,r,a in zip(*[iter(row)]*4):
                    self.assertLessEqual(max(b,g,r),a)
                    if mode=="frame_only":
                        self.assertEqual(a,0)
        wash=list(o.rows(24,36,self.colors,"wash",16,8))
        self.assertEqual(wash[0][3],0)
        self.assertEqual(wash[0][12*4+3],41)
        self.assertEqual(wash[-1][12*4+3],41)
        self.assertEqual(wash[15][3],41)

    def test_scene_pixels(self):
        image=o.Image.new("RGB",(60,20),"red")
        image.paste("blue",(0,0,19,20))
        data=C.create_string_buffer(20*20*4)
        with patch.object(o,"dib") as dib,patch.object(o,"update",return_value=True):
            dib.return_value.__enter__.return_value=(0,C.addressof(data))
            for mode in ("scene_ambient","scene_wash"):
                o.upload_scene_overlay(1,(0,0,20,20),image,mode,20,6)
                self.assertEqual(data.raw[:4],bytes(4))
                self.assertEqual(data.raw[40:44],bytes((0,0,51,51)))
                alpha=data.raw[43::80]
                if mode=="scene_ambient":
                    f=1-6/(19*.65)
                    self.assertEqual(alpha[6],round(51*f*f*(3-2*f)))
                    self.assertFalse(any(alpha[13:]))
                else:
                    self.assertEqual(set(alpha),{51})
                    self.assertEqual(data.raw[800:804],bytes((0,0,51,51)))

    def test_update_real_invisible_layer(self):
        h=tint.make()
        try:
            for mode in ("ambient","wash"):
                o.upload(h,(-100,-100,50,50),self.colors,mode,10,6)
                self.assertFalse(tint.visible(h))
        finally:
            tint.close(h)

    def test_override(self):
        opts={"tint_mode":"wash","strength":10,"window_options":{"window/qq.exe":{"mode":"frame_only"},
                    "window/editor.exe":{"strength":6}}}
        self.assertEqual(tint.settings(opts,"window/qq.exe"),("frame_only",10))
        self.assertEqual(tint.settings(opts,"window/editor.exe"),("wash",6))
        self.assertEqual(tint.settings({},"window/new.exe")[0],"ambient")

    def test_events_debounce_and_drag(self):
        events=e.Events()
        def send(k,obj=0):
            events._receive(0,k,34,obj,0,12,0)
        with patch.object(e,"ancestor",return_value=34):
            send(e.LOCATION,1)
            self.assertFalse(events.drain().dirty)
            send(e.SHOW)
            for _ in range(250):
                send(e.LOCATION)
            b=events.drain()
            self.assertEqual(b.dirty,{34})
            self.assertTrue(b.frames and b.scan)
            send(e.START)
            events.drain(10)
            send(e.LOCATION)
            self.assertFalse(events.drain(11).dirty)
            self.assertIn(34,events.moving)
            send(e.END)
            self.assertTrue(events.drain(12).scan)
            self.assertFalse(events.moving)
            send(e.START)
            events.drain(12)
            self.assertTrue(events.drain(16).scan)
            send(e.CLOAK)
            self.assertIn(34,events.drain().dirty)
            send(e.UNCLOAK)
            self.assertTrue(events.drain().scan)
            with patch.object(e,"ancestor",return_value=99):
                send(e.SHOW)
                self.assertFalse(events.drain().dirty)

    def test_hook_lifetime(self):
        ev=e.Events()
        with patch.object(e,"hook",side_effect=[0]+[10]*(len(e.RANGES)-1)) as install,patch.object(e,"unhook") as close:
            self.assertFalse(ev.start())
            self.assertEqual(install.call_args.args[-1],2)
            ev.stop()
            self.assertEqual(close.call_count,len(e.RANGES)-1)
        self.assertFalse(ev.handles)
