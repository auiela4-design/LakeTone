"""Wallpaper watcher, control queue and startup preference."""
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys
import time
import queue
import subprocess
import winreg

import palette
import targets as t
import frames
import psutil
import discover

RUN=r"Software\Microsoft\Windows\CurrentVersion\Run"
EXE=Path(sys.executable).resolve()

def configure_log():
    t.DATA.mkdir(parents=True,exist_ok=True)
    handler=RotatingFileHandler(t.DATA/"sync.log",maxBytes=128000,backupCount=1,encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    logging.basicConfig(level=logging.INFO,handlers=[handler])

def launch_cmd():
    args=[str(EXE)] if getattr(sys,"frozen",False) else [str(EXE.with_name("pythonw.exe")), str(Path(__file__).with_name("main.py"))]
    return subprocess.list2cmdline([*args,"--background"])

def autostart():
    value=t.reg_get(RUN,"LakeTone")
    commands={launch_cmd()}
    if getattr(sys,"frozen",False):
        commands.add(f'"{EXE}" --background')
    return bool(value and value[1] in commands)

def startup(enable):
    value=t.reg_get(RUN,"LakeTone")
    if value and not autostart():
        if enable:
            raise RuntimeError("已存在其他版本的登录启动项")
        return
    if bool(value)!=enable:
        t.reg_set(RUN,"LakeTone",[winreg.REG_SZ,launch_cmd()] if enable else None)

def fast_stamp(prefer):
    engine=palette.engine_path() if prefer else None
    we_time=None
    if engine:
        we_time=(engine.parent/"config.json").stat().st_mtime_ns
    try:
        win=palette.source(False).stamp()
    except OSError:
        win=None
    return (engine,we_time,win)

class Watcher:
    def __init__(self):
        self.options=t.prefs()
        self.commands=queue.Queue()
        self.updates=queue.Queue()
        self.state=t.read_json(t.DATA/"status.json",{})
        self.last=None
        self.last_fast=None
        self.last_full=0
        self.sample_at=0
        self.sample_image=None
        self.fail=False
        self.frames=frames.Frames()
        self.discovery=discover.Discovery()
        self.profiles={}
        self.browsers={}
        self.next_browser_scan=0
        self.was_running=set()
        self.pending_restore=self.options.get("restore_pending",False)

    def emit(self, extra=None):
        result=dict(self.state, options=self.options.copy(), startup=autostart(),error="",discovered=self.profiles,browsers=self.browsers)
        if extra:
            result.update(extra)
        self.updates.put(result)

    def message(self, kind, value=None):
        self.commands.put((kind,value))

    def scan_profiles(self,p,force):
        if p and t.high_contrast():
            return
        latest=self.discovery.scan(p,self.options,force)
        changed=False
        if force or time.monotonic()>=self.next_browser_scan:
            folders=discover.browsers()
            changed=folders!=self.browsers
            self.browsers=folders
            self.next_browser_scan=time.monotonic()+30
        if changed or latest!=self.profiles:
            for ident,entry in latest.items():
                if self.profiles.get(ident)!=entry:
                    logging.info("Discovery %s %s",entry.get("plugin",entry["kind"]),entry["status"])
            self.profiles=latest
            t.write_json(t.DATA/"detected.json",list(latest.values()))
            if not force:
                self.emit()

    def update(self,force=False):
        if self.options["paused"]:
            if self.pending_restore:
                self.state["status"]=t.Manager().sync(None,{})
                self.scan_profiles(None,True)
                self.pending_restore=self.deferred()
                if not self.pending_restore:
                    self.options.pop("restore_pending",None)
                    t.write_json(t.DATA/"options.json",self.options)
                t.write_json(t.DATA/"status.json",self.state)
                self.emit()
            elif force:
                self.emit()
            return
        if t.high_contrast():
            self.frames.restore()
            self.fail=True
            self.emit({"error":"高对比度模式，已暂停配色"})
            return
        quick=fast_stamp(self.options["prefer_engine"])
        now=time.monotonic()
        if not force and self.last:
            self.scan_profiles(self.state.get("palette"),False)
        running={(p.info["name"] or "").lower() for p in psutil.process_iter(["name"])}
        closed=self.was_running-running
        self.was_running=running
        if closed.intersection({"flclash.exe","chrome.exe","clash-verge.exe","obs64.exe","antigravity.exe","everything.exe","notepad++.exe"}):
            force=True
        if not force and not self.fail and self.last_fast==quick and now-self.last_full<30:
            if self.options["frames"]:
                self.frames.update(self.state.get("palette"))
            return
        sampled=False
        if self.options.get("desktop_sample") and self.options["prefer_engine"]:
            if force or now>=self.sample_at or quick!=self.last_fast:
                import desktop_sample
                self.sample_at=now+60
                self.sample_image=desktop_sample.capture(palette.engine_path())
            sampled=self.sample_image is not None
        else:
            self.sample_image=None
        try:
            wall=palette.source(self.options["prefer_engine"])
        except FileNotFoundError:
            if not sampled:
                raise
            wall=None
        stamp=wall.stamp() if wall else []
        if sampled:
            from hashlib import blake2s
            stamp=[*stamp,blake2s(self.sample_image.tobytes(),digest_size=8).hexdigest()]
        self.last_fast,self.last_full=quick,now
        if not force and not self.fail and self.last==stamp:
            if self.options["frames"]:
                self.frames.update(self.state.get("palette"))
            return
        prior=self.state.get("palette",{})
        p=palette.palette(self.sample_image if sampled else wall.path,self.options["mode"],
                          self.options.get("style","balanced"),self.options.get("candidate",0),
                          prior.get("mode"))
        if sampled and not force and not self.fail and self.last and palette.signature(prior)==palette.signature(p):
            self.last=stamp
            return
        if wall and wall.stamp()!=stamp[:5]:
            raise RuntimeError("壁纸正在更新")
        metadata={"path":str(wall.path) if wall else "",
                  "source":"桌面底层采样" if sampled else wall.source,
                  "sample_fallback":bool(self.options.get("desktop_sample") and not sampled),
                  "title":wall.title if wall else "动态壁纸"}
        self.commit(p,metadata)
        self.last=stamp

    def commit(self,p,metadata):
        status=t.Manager().sync(p,self.options)
        self.scan_profiles(p,True)
        self.frames.excluded=set(self.options.get("excluded",[]))
        count=self.frames.update(p if self.options["frames"] else None)
        status["frames"]=f"已提交 {count} 个窗口的外观" if self.options["frames"] else "已关闭"
        self.fail=any(x.startswith("失败") for x in status.values())
        t.export(p)
        self.state=dict(metadata,palette=p,status=status,time=time.strftime("%H:%M:%S"))
        t.write_json(t.DATA/"status.json",self.state)
        self.emit()
        logging.info("%s %s %s %s",self.state["source"],p["mode"],p["windows"][3],status)

    def deferred(self):
        states=list(self.state.get("status",{}).values())+[r["status"] for r in self.profiles.values()]
        return any(s.startswith("等待") for s in states)

    def change(self,kind,value):
        if kind=="startup":
            startup(value)
            self.emit()
            return
        if kind=="restore":
            self.options["paused"]=True
            t.write_json(t.DATA/"options.json",self.options)
            startup(False)
            self.frames.restore()
            self.state["status"]=t.Manager().sync(None,{})
            self.scan_profiles(None,True)
            self.pending_restore=self.deferred()
            self.options["restore_pending"]=self.pending_restore
            t.write_json(t.DATA/"options.json",self.options)
            self.state["status"]["frames"]="已关闭"
            self.state["time"]=time.strftime("%H:%M:%S")
            t.write_json(t.DATA/"status.json",self.state)
            self.last=None
            self.emit()
            logging.info("Restored %s",self.state["status"])
            return
        if kind=="option":
            k,v=value
            if k=="excluded" and hasattr(self.frames,"excluded"):
                self.frames.restore()
                self.frames.excluded=set(v)
            self.options[k]=v
            if not self.options["paused"]:
                self.pending_restore=False
                self.options.pop("restore_pending",None)
            t.write_json(t.DATA/"options.json",self.options)
            prior=self.state.get("palette",{})
            if (k in ("mode","style","candidate") and self.last and not self.options["paused"]
                    and prior.get("candidates") and not t.high_contrast()):
                p=palette.choose(prior["candidates"],prior["sampled_count"],prior["brightness"],
                                 self.options["mode"],self.options["style"],self.options["candidate"],prior["mode"])
                self.commit(p,self.state)
                return
            if k in ("strength","tint","tint_mode","window_options"):
                self.emit()
                return
            if k in ("excluded","discover") and not self.options["paused"] and self.last:
                p=self.state["palette"]
                self.scan_profiles(p,True)
                if self.options.get("frames"):
                    self.frames.update(p)
                self.emit()
                return
        self.update(force=kind!="tick")

    def run(self):
        kind,value="refresh",None
        while kind!="quit":
            try:
                self.change(kind,value)
            except Exception as exc:
                self.fail=True
                logging.warning("Could not complete %s (%s)",kind,type(exc).__name__)
                self.emit({"error":str(exc) if isinstance(exc,RuntimeError) else "暂时无法同步，稍后将重试"})
            try:
                delay=30 if self.options["paused"] or self.fail else 6
                deadline=time.monotonic()+delay
                while True:
                    left=deadline-time.monotonic()
                    if left<=0:
                        raise queue.Empty
                    kind,value=self.commands.get(timeout=left)
                    if kind!="frames":
                        break
                    try:
                        self.frames.on_event(self.state.get("palette"),self.options)
                    except Exception as exc:
                        logging.warning("Window event: %s",type(exc).__name__)
            except queue.Empty:
                kind,value="tick",None
        self.frames.restore()
        logging.info("Exited normally")
        self.updates.put({"stopped":True})
