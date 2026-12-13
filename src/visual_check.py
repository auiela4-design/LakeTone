"""Interactive package QA. Only a fresh synthetic vault below TEMP, never launch a host.
The external tester connects a disposable Obsidian profile and advances three gates.
"""
import os
from pathlib import Path
import tempfile
import time
from PIL import Image,ImageDraw
import adapters as a
import targets as t
import palette
import plugins
import sync

def sample(stage):
    pic=Image.new("RGB",(640,400),"#22406C" if stage=="A" else "#291C45")
    d=ImageDraw.Draw(pic)
    if stage=="A":
        for y,c in [(160,"#305A90"),(202,"#5385A4"),(240,"#0E4255"),(268,"#346590"),(320,"#102038")]:
            d.rectangle((0,y,639,399),c)
        d.ellipse((328,40,418,130),"#FFCF74")
    else:
        for x,c in [(74,"#973058"),(172,"#581E44"),(267,"#AE3057"),(325,"#401B57"),
                    (398,"#A25139"),(455,"#7A2045"),(512,"#E44339")]:
            d.rectangle((x,0,x+40,399),c)
        d.rectangle((270,132,309,247),"#FECA7B")
    return pic

def run():
    base=Path(tempfile.gettempdir())/"Inhue-Visual-1.2.1"
    if t.linked(base):
        raise OSError("unsafe TEMP")
    base.mkdir(exist_ok=False)
    # This entry runs in its own process and exits without entering the resident.
    t.HOME=base/"Inhue"
    t.DATA=t.HOME/"data"
    t.CONFIG=base/"unused.toml"
    t.TERMINAL=base/"unused.json"
    a.USER=a.LOCAL=a.ROAM=base/"empty"
    os.environ.pop("XDG_CONFIG_HOME",None)
    os.environ.pop("WEZTERM_CONFIG_FILE",None)
    root=base/"InhueLab"
    config=root/".obsidian"
    config.mkdir(parents=True)
    css=config/"snippets/inhue.css"
    dest=plugins.Target(css,"",css.with_name("laketone.css"))
    t.prepare_resident()
    class Fixture(sync.Watcher):
        def source(self,prefer):
            return self.wall
        def quick_stamp(self,prefer):
            return self.wall.stamp()
        def emit(self,extra=None):
            pass
    w=Fixture()
    w.options.update(scene_follow=True,prefer_engine=False,mode="dark",style="vibrant",
                     excluded=["terminal"],obsidian_vaults={dest.key:True})
    w.catalog.refresh=lambda *args:False
    # The tester cannot redirect vault registration or supply paths to this program.
    plugins.REGISTRY["obsidian"].detect=lambda:[dest]
    def guard():
        if t.linked(css) or not config.is_dir() or not css.resolve().is_relative_to(base):
            raise OSError("unsafe fixture")
    def gate(name):
        end=time.monotonic()+300
        while not (base/name).is_file():
            if time.monotonic()>end:
                raise TimeoutError("fixture gate timeout")
            time.sleep(.2)
        guard()
    try:
        for stage in ("A","B"):
            gate("show-"+stage)
            wall=base/(stage+".png")
            with wall.open("xb") as stream:
                sample(stage).save(stream,format="PNG")
            w.wall=palette.Wallpaper(wall,"Fixture",stage)
            w.update()
            if w.profiles[dest.key]["art_status"]!="written":
                raise ValueError("snippet not enabled")
            before=css.stat().st_mtime_ns
            w.update()
            if css.stat().st_mtime_ns!=before:
                raise ValueError("unexpected duplicate write")
            t.atomic(base/("ready-"+stage),"ok",create_only=True)
        gate("withdraw")
    finally:
        guard()
        w.change("withdraw",("obsidian",dest.key,None))
    if css.exists() or t.Manager().state:
        raise ValueError("fixture restore pending")
    t.atomic(base/"restored","ok",create_only=True)
