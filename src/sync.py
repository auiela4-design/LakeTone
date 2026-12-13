"""Wallpaper watcher, control queue and startup preference."""
import logging
import errno
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys
import time
import queue
import subprocess
import winreg

import adapters
import evidence as ev
import palette
import targets as t
import frames
import psutil
import discover
import app_catalog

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
    value=t.reg_get(RUN,"Inhue")
    commands={launch_cmd()}
    if getattr(sys,"frozen",False):
        commands.add(f'"{EXE}" --background')
    return bool(value and value[1] in commands)

def startup(enable):
    value=t.reg_get(RUN,"Inhue")
    if value and not autostart():
        if enable:
            raise RuntimeError("已存在其他版本的登录启动项")
        return
    if bool(value)!=enable:
        t.reg_set(RUN,"Inhue",[winreg.REG_SZ,launch_cmd()] if enable else None)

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
        self.options["strict_identity"]=True
        self.commands=queue.Queue()
        self.updates=queue.Queue()
        # status.json is derived data, not the preference or rollback ledger.
        # A damaged/obsolete cache must never prevent the user reaching restore.
        try:
            state=t.read_json(t.DATA/"status.json",{})
            if not isinstance(state,dict) or not isinstance(state.get("status",{}),dict):
                raise ValueError("stale status")
            if not all(isinstance(v,str) for v in state.get("status",{}).values()):
                raise ValueError("stale adapter state")
            cached=state.get("palette")
            if "palette" in state:
                if not isinstance(cached,dict) or not isinstance(cached.get("candidates"),list):
                    raise ValueError("stale palette")
                if not isinstance(cached.get("atmosphere"),dict) or "label" not in cached["atmosphere"]:
                    raise ValueError("stale atmosphere")
                if cached.get("mode") not in ("dark","light") or not isinstance(cached.get(cached["mode"]),dict):
                    raise ValueError("stale mode")
                roles=cached[cached["mode"]]
                if ("seed" not in cached or not {"canvas","surface","panel","elevated","border","accent",
                        "ink","muted","secondary","tertiary","selection","accent_soft","removed"} <= roles.keys()):
                    raise ValueError("incomplete theme")
                if not isinstance(state.get("title"),str) or not isinstance(state.get("source"),str):
                    raise ValueError("stale source")
            # Never accept observation hints from a saved status cache.
            for field in ("observed","observe_error","catalog","inventory_only"):
                state.pop(field,None)
            self.state=state
            if "terminal" in state.get("status",{}) and not self.options.get("terminal"):
                state["status"]["terminal"]="独立开关已关闭 · 画面跟随待核对" if t.routes(self.options).get("terminal") else "已关闭"
        except (ValueError,TypeError,RecursionError):
            self.state={}
        self.last=None
        self.last_fast=None
        self.last_full=0
        self.sample_at=0
        self.sample_image=None
        self.fail=False
        self.frames=frames.Frames()
        self.discovery=discover.Discovery()
        self.catalog=app_catalog.Catalog()
        self.observed=None
        self.observe_error=""
        self.observe_due=0
        self.profiles={}
        self.browsers={}
        self.next_browser_scan=0
        self.app_stamps={}
        self.next_target_scan=0
        self.was_running=set()
        self.history={}
        self.hints={}
        self.browser_status="尚未核对本轮导出"
        self.last_digest=None
        self.pending_restore=self.options.get("restore_pending",False)

    def emit(self, extra=None):
        result=dict(self.state, options=self.options.copy(), startup=autostart(),error="",discovered=self.profiles,browsers=self.browsers)
        # Installation hints are memory-only. Do not merge with the writable
        # profile list, cached status file, or adapter selection.
        if t.detecting(self.options) and not self.options.get("paused"):
            result["catalog"]=self.catalog.snapshot
        if self.observed is not None:
            result.update(observed=self.observed,observe_error=self.observe_error)
        result.update(results=dict(self.history),hints=dict(self.hints),browser_status=self.browser_status)
        if extra:
            result.update(extra)
        self.updates.put(result)

    def message(self, kind, value=None):
        self.commands.put((kind,value))

    def observe(self,force=False):
        """Read-only inventory; no image, setting or writable adapter required."""
        now=time.monotonic()
        if not force and now<self.observe_due:
            return False
        self.observe_due=now+6
        previous=(self.observed,self.observe_error)
        try:
            self.observed=tuple(app_catalog.observe())
            self.observe_error=""
        except Exception:
            # Don't preserve stale "running" badges or prevent a supported sync.
            self.observed=()
            self.observe_error="识别受限 · 请重查"
        return previous!=(self.observed,self.observe_error)

    def scan_profiles(self,p,force):
        if p and t.high_contrast():
            return
        inventory_changed=self.catalog.refresh(
            bool(p and t.detecting(self.options) and not self.options.get("paused")),
            time.monotonic())
        if (not t.detecting(self.options) and
                not any(key.startswith(("auto/","plugin/")) for key in t.Manager().state)):
            # Off means no inspection of unrelated user profiles on a clean start.
            changed=bool(self.profiles or self.browsers or inventory_changed)
            self.profiles={}
            self.browsers={}
            if changed and not force:
                self.emit()
            return
        prior_scan=self.discovery.last
        latest=self.discovery.scan(p,self.options,force)
        if self.discovery.last!=prior_scan or force:
            self.remember(latest)
        latest={**latest,**self.discovery.pending}
        changed=False
        if force or time.monotonic()>=self.next_browser_scan:
            folders=discover.browsers() if p and self.options.get("discover",True) else {}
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
        elif inventory_changed and not force:
            self.emit()

    def reconcile_apps(self,now):
        """Recheck built-in targets even when neither the wallpaper nor its colors changed."""
        p=self.state.get("palette")
        if not p:
            return
        if self.options.get("paused") or t.high_contrast():
            return
        self.scan_profiles(p,False)
        if now<self.next_target_scan:
            return
        self.next_target_scan=now+12
        stamps=adapters.config_stamps(t.routes(self.options))
        changed={key for key,value in stamps.items() if self.app_stamps.get(key)!=value}
        if not changed:
            return
        # Keep the read-only probe independent from image analysis, theme export and
        # registry adapters. A missing config may first appear after the user's first launch.
        result=self.sync_builtin(p,only=changed)
        for name,value in result.items():
            self.record(name,value,p)
        self.app_stamps=adapters.config_stamps(t.routes(self.options))
        old=self.state.get("status",{})
        status={**old,**result}
        if old!=status:
            self.state=dict(self.state,status=status,time=time.strftime("%H:%M:%S"))
            t.write_json(t.DATA/"status.json",self.state)
            self.emit()
        self.fail=False

    def quick_stamp(self,prefer):
        return fast_stamp(prefer)

    def source(self,prefer):
        return palette.source(prefer)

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
        quick=self.quick_stamp(self.options["prefer_engine"])
        now=time.monotonic()
        running={(p.info["name"] or "").lower() for p in psutil.process_iter(["name"])}
        closed=self.was_running-running
        self.was_running=running
        if closed.intersection({"flclash.exe","chrome.exe","clash-verge.exe","obs64.exe","antigravity.exe","everything.exe","notepad++.exe"}):
            force=True
        if not force and not self.fail and self.last_fast==quick and now-self.last_full<30:
            self.reconcile_apps(now)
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
            wall=self.source(self.options["prefer_engine"])
        except FileNotFoundError:
            if not sampled:
                raise
            wall=None
        stamp=wall.stamp() if wall else []
        if sampled:
            from hashlib import blake2s
            stamp=[*stamp,blake2s(self.sample_image.tobytes(),digest_size=8).hexdigest()]
        self.last_fast,self.last_full=quick,now
        digest=t.fingerprint(wall.path,32_000_000) if wall and wall.path and not sampled else None
        if not force and not self.fail and self.last==stamp and self.last_digest==digest:
            self.reconcile_apps(now)
            if self.options["frames"]:
                self.frames.update(self.state.get("palette"))
            return
        prior=self.state.get("palette",{})
        p=palette.palette(self.sample_image if sampled else wall.analysis_source(),self.options["mode"],
                          self.options.get("style","balanced"),self.options.get("candidate",0),
                          prior.get("mode"))
        if sampled and not force and not self.fail and self.last and palette.signature(prior)==palette.signature(p):
            self.reconcile_apps(now)
            self.last=stamp
            return
        if wall and (wall.stamp()!=stamp[:5] or (digest and t.fingerprint(wall.path,32_000_000)!=digest)):
            raise RuntimeError("壁纸正在更新")
        metadata={"path":str(wall.path) if wall and wall.path else "",
                  "source":"桌面底层采样" if sampled else wall.source,
                  "sample_fallback":bool(self.options.get("desktop_sample") and not sampled),
                  "title":wall.title if wall else "动态壁纸"}
        self.commit(p,metadata)
        self.last_digest=digest
        self.last=stamp

    def commit(self,p,metadata):
        if p.get("scene"):
            import scene
            # Publish complete, versioned assets before linking any application to them.
            # Failure leaves the current palette/Terminal configuration and references intact.
            try:
                path=scene.ensure_asset(p,t.DATA/"scenes",size=(1440,900),variant="terminal")
            except (OSError,ValueError) as exc:
                reason="场景存储空间不足" if getattr(exc,"errno",None)==errno.ENOSPC else "场景生成失败"
                raise RuntimeError(reason+"，已保留原主题") from exc
            p=dict(p,scene_asset=str(path))
        if self.options.get("paused") or t.high_contrast():
            raise RuntimeError("暂缓应用 · 暂停或高对比度")
        status=self.sync_builtin(p)
        for name in ("terminal","git"):
            if name in status:
                self.record(name,status[name],p)
        self.app_stamps=adapters.config_stamps(t.routes(self.options))
        self.next_target_scan=time.monotonic()+12
        self.scan_profiles(p,True)
        self.frames.excluded=set(self.options.get("excluded",[]))
        count=self.frames.update(p if self.options["frames"] else None)
        status["frames"]=f"已提交 {count} 个窗口的外观" if self.options["frames"] else "已关闭"
        self.fail=False
        self.export_browser(p)
        try:
            t.export(p,browser=False)
        except (ValueError,OSError,RuntimeError) as exc:
            status["export"]=adapters.failure(exc)
        self.state=dict(metadata,palette=p,status=status,time=time.strftime("%H:%M:%S"))
        t.write_json(t.DATA/"status.json",self.state)
        self.emit()
        logging.info("%s %s %s %s",self.state["source"],p["mode"],p["windows"][3],status)

    def deferred(self):
        states=list(self.state.get("status",{}).values())+[r["status"] for r in self.profiles.values()]
        return any(ev.proof(s).reason=="WAIT_EXIT" for s in states)

    def follow(self,enable):
        """Only apply/withdraw picture routes; never blanket-enable other apps."""
        if bool(self.options.get("scene_follow"))==enable:
            self.emit()
            return
        amended=dict(self.options,scene_follow=enable)
        t.write_json(t.DATA/"options.json",amended)
        self.options=amended
        p=self.state.get("palette")
        if enable and not amended["paused"]:
            self.observe(force=True)
        if enable and (amended["paused"] or t.high_contrast()):
            self.emit({"notice":"已设置 · 解除暂停或高对比度后生效"})
            return
        if enable and (not self.last or not p or not p.get("scene_asset")):
            # No valid active snapshot: normal sync uses existing preferences.
            self.update(force=True)
            return
        active=bool(p and not amended["paused"] and not t.high_contrast())
        if not amended.get("terminal"):
            self.apply_builtin("terminal",p if enable else None)
        # This switch only adds/removes the picture. Preserve the original,
        # separately selected mintty palette when leaving scene mode.
        if amended.get("git") and active:
            self.apply_builtin("git",p)
        if not enable and not amended.get("discover",True):
            # Withdrawal must remain possible while paused or in high contrast.
            self.scan_profiles(None,True)
        elif active:
            self.scan_profiles(p,True)
        notice="画面跟随已开启 · 请查看各项状态" if enable else "已关闭画面跟随 · 独立开关保持不变"
        if not active and not enable and (amended.get("discover") or amended.get("git")):
            notice="已关闭画面跟随 · 下次同步再更新独立主题"
        self.emit({"notice":notice})

    def sync_builtin(self,p,*,only=None,adopt=()):
        routing=t.routes(self.options)
        if adopt:
            result=t.Manager().sync(p,routing,only=only,adopt=adopt)
        else:
            result=t.Manager().sync(p,routing,only=only)
        if p and "terminal" in result and routing.get("terminal") and not self.options.get("terminal"):
            status=result["terminal"]
            proof=ev.proof(status)
            if proof.write=="verified":
                result["terminal"]=ev.Result("独立开关已关闭 · 画面跟随 · "+status,
                                             proof.write,proof.reason,proof.load,proof.art)
        return result

    def apply_builtin(self,key,p,*,adopt=()):
        routing=t.routes(self.options)
        result=self.sync_builtin(p,only={key},adopt=adopt)
        self.record(key,result[key],p)
        self.state["status"]={**self.state.get("status",{}),**result}
        self.app_stamps.pop(key,None)
        self.app_stamps.update(adapters.config_stamps({key:routing.get(key,False)}))
        t.write_json(t.DATA/"status.json",self.state)

    def record(self,key,state,p):
        scope={"terminal":"terminal","git":"terminal","chromium":"new_tab"}.get(key,"palette")
        allowed=bool(p and (key=="chromium" or t.routes(self.options).get(key)))
        ev.record(self.history,key,key,ev.fields(state,p,scope,allowed))

    def remember(self,rows):
        for key,row in rows.items():
            if "write" in row:
                fields={k:row[k] for k in ("write","scope","reason","load","visible","permission","scene_id","art_status")}
                ev.record(self.history,key,row.get("plugin",row["kind"]),fields)

    def manage(self,command,value):
        """One queue, one target. Probing and cancelling never touch the ledger."""
        import plugins
        if command=="inventory":
            self.observe(force=True)
            self.hints=plugins.probe(self.options)
            self.emit({"notice":self.observe_error or "已刷新识别 · 只读，未应用"})
            return
        app,key,folder=value
        if app not in plugins.scene_ids|{"terminal","git","chromium"}:
            raise ValueError("unrecognized route")
        restore=command=="withdraw"
        opts=dict(self.options)
        p=self.state.get("palette")
        if not restore:
            if self.fail:
                self.emit({"notice":"请先重新同步壁纸，已停止重放旧画面"})
                return
            if opts["paused"] or t.high_contrast():
                self.emit({"notice":"已暂停或处于高对比度 · 未写入"})
                return
            if not self.last or not p or not p.get("scene_asset"):
                self.emit({"notice":"请先同步当前壁纸，未重用历史场景"})
                return
            if app!="chromium" and not opts.get("scene_follow"):
                self.emit({"notice":"请先开启画面跟随"})
                return
            if app in ("terminal","git") and not t.routes(opts).get(app):
                self.emit({"notice":"请先打开对应应用开关"})
                return
            if key in opts.get("excluded",()) and command!="grant":
                self.emit({"notice":"已排除 · 未写入"})
                return
            if self.last_digest and self.state.get("path"):
                current=self.source(opts["prefer_engine"])
                if (current.stamp()!=self.last[:5] or not current.path or
                        t.fingerprint(current.path,32_000_000)!=self.last_digest):
                    self.emit({"notice":"壁纸已变，请等待新场景生成后重试"})
                    return
            adapters.native_scene(p)
        if app in plugins.scene_ids:
            if folder and command=="grant":
                target=plugins.chosen_target(app,folder)
                if target.key!=key:
                    raise ValueError("destination changed")
                locations=dict(opts.get("locations",{}))
                locations[key]=dict(app=app,folder=folder,inode=str(Path(folder).stat().st_ino))
                opts["locations"]=locations
            targets=plugins.destinations(plugins.REGISTRY[app],opts)
            if not any(d.key==key for d in targets):
                self.emit({"notice":"配置已移动或不可用 · 请刷新识别"})
                return
            if command=="grant" and not folder:
                dest=next(d for d in targets if d.key==key)
                if app=="obsidian" and (dest.path.parent.parent/"app.json").is_file():
                    config=dest.path.parent.parent
                    if plugins.chosen_target(app,config).key!=key:
                        raise ValueError("identity changed")
                    opts["locations"]={**opts.get("locations",{}),key:dict(app=app,folder=str(config),inode=str(config.stat().st_ino))}
            if command=="grant" or restore:
                excluded=set(opts.get("excluded",()))
                if restore:
                    excluded.add(key)
                else:
                    excluded.discard(key)
                opts["excluded"]=sorted(excluded)
                if app=="obsidian":
                    opts["obsidian_vaults"]={**opts.get("obsidian_vaults",{}),key:not restore}
                elif not restore:
                    opts["chosen"]={**opts.get("chosen",{}),app:key}
            if app=="obsidian" and not restore and opts.get("obsidian_vaults",{}).get(key) is not True:
                self.emit({"notice":"未获该库许可 · 请先授权"})
                return
        elif key!=app:
            raise ValueError("invalid action")
        elif app=="git" and command=="image_only":
            opts["mintty_image_only"]=True
        elif restore and app=="terminal":
            t.terminal_choice(opts,False)
        elif restore and app=="git":
            opts.update(git=False,mintty_image_only=False)
        if not restore and (opts.get("paused") or t.high_contrast()):
            self.emit({"notice":"暂停期间未应用"})
            return
        if opts!=self.options:
            t.write_json(t.DATA/"options.json",opts)
            self.options=opts
        if app in plugins.scene_ids:
            rows=plugins.scan(t.Manager(),None if restore else p,opts,only=(app,key))
            if key not in rows:
                self.emit({"notice":"未找到可操作配置，请重新识别"})
                return
            self.remember(rows)
            self.profiles={**self.profiles,**rows}
            self.discovery.listing.update(rows)
            msg=rows[key]["status"]
            self.hints=plugins.probe(opts)
        elif app=="chromium":
            msg=self.export_browser(p)
        else:
            self.apply_builtin(key,None if restore else p)
            msg=self.state["status"][key]
        self.emit({"notice":"本次仅检查所选项 · "+msg})

    def export_browser(self,p):
        try:
            adapters.export_chromium(p,t.DATA/"Chromium")
            status=ev.Result("主题已导出 · 需手动加载","exported","MANUAL_IMPORT","manual","manual")
        except Exception as exc:
            status=adapters.failure(exc)
        self.record("chromium",status,p)
        self.browser_status=status
        return status


    def change(self,kind,value):
        if kind=="adopt":
            p=self.state.get("palette")
            if (value not in adapters.LABELS or t.routes(self.options).get(value) is not True
                    or value in self.options.get("excluded",()) or self.options.get("paused")
                    or self.fail or not self.last or not p or t.high_contrast()):
                self.emit({"notice":"未接管 · 请先启用目标并同步当前壁纸"})
                return
            self.apply_builtin(value,p,adopt={value})
            self.emit({"notice":self.state["status"][value]})
            return
        if kind=="clear_terminal_preview":
            import terminal_theme
            changed=terminal_theme.clear_legacy_preview(t.TERMINAL)
            if changed:
                status="待重新核对" if t.routes(self.options).get("terminal") else "已关闭"
                self.state.setdefault("status",{})["terminal"]=status
                self.history.pop("terminal",None)
                self.app_stamps.pop("terminal",None)
                t.write_json(t.DATA/"status.json",self.state)
            self.emit({"notice":"已清理旧试映" if changed else "未发现旧试映"})
            return
        if kind in ("inventory","retry","withdraw","grant","image_only"):
            self.manage(kind,value)
            return
        if kind=="follow":
            self.follow(bool(value))
            return
        if kind=="inspect":
            # Opening the automatic page must not edit any application.
            if self.observe(force=value!="visible") or value!="visible":
                self.emit({"inventory_only":True})
            return
        if kind=="rescan":
            self.observe(force=True)
            count=sum(row.get("source")=="运行中" for row in self.observed)
            prefix=f"已重查 · 运行 {count} · " if not self.observe_error else "已重查 · 识别受限 · "
            reason=("暂停中" if self.options["paused"] else "未启用同步" if not t.detecting(self.options)
                    else "暂无壁纸" if not self.state.get("palette") else "高对比度" if t.high_contrast() else "")
            if reason:
                self.emit({"notice":prefix+"只读（"+reason+"）"})
                return
            # Skip the time gates, not the unchanged-file checks. No global
            # wallpaper regeneration or replay of unrelated registry adapters.
            now=time.monotonic()
            self.catalog.refresh(True,now,force=True)
            self.discovery.last=None
            self.next_target_scan=0
            self.reconcile_apps(now)
            self.emit({"notice":prefix+"已检查获准配置 · 显示待确认"})
            return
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
            for name in ("terminal","git"):
                if name in self.state["status"]:
                    self.record(name,self.state["status"][name],None)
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
            if k=="git" and not v:
                self.options["mintty_image_only"]=False
            if k=="terminal":
                t.terminal_choice(self.options,v)
            else:
                self.options[k]=v
            if (k=="discover" and not t.detecting(self.options)) or (k=="paused" and v):
                self.catalog.refresh(False,time.monotonic())
            if not self.options["paused"]:
                self.pending_restore=False
                self.options.pop("restore_pending",None)
            t.write_json(t.DATA/"options.json",self.options)
            prior=self.state.get("palette",{})
            if k in ("terminal","git") and (not v or self.last and prior and not self.options["paused"]):
                self.apply_builtin(k,prior if v else None)
                self.emit()
                return
            if (k in ("mode","style","candidate") and self.last and not self.options["paused"]
                    and prior.get("candidates") and not t.high_contrast()):
                p=palette.choose(prior["candidates"],prior["sampled_count"],prior["brightness"],
                                 self.options["mode"],self.options["style"],self.options["candidate"],prior["mode"],
                                 analysis=prior)
                self.commit(p,self.state)
                return
            if k in ("strength","tint","tint_mode","window_options"):
                self.emit()
                return
            if k=="obsidian_vaults" and self.options["paused"]:
                import plugins
                for key,allowed in v.items():
                    if allowed is False and self.profiles.get(key,{}).get("vault_selected"):
                        rows=plugins.scan(t.Manager(),None,self.options,only=("obsidian",key))
                        self.profiles.update(rows)
                        self.remember(rows)
                self.emit()
                return
            if k in ("excluded","discover","obsidian_vaults") and not self.options["paused"] and self.last:
                p=self.state["palette"]
                self.scan_profiles(p,True)
                if self.options.get("frames"):
                    self.frames.update(p)
                self.emit()
                return
        if (kind in ("tick","refresh") and t.detecting(self.options)
                and not self.options["paused"] and self.observe(force=kind=="refresh")):
            # New/missing applications remain observable even if wallpaper
            # analysis fails, or if no configuration stamp has changed.
            self.emit({"inventory_only":True})
        self.update(force=kind!="tick")

    def run(self):
        # No unattended initialization of absent mintty configurations.
        self.options["mintty_existing_only"]=True
        kind,value="refresh",None
        while kind!="quit":
            try:
                self.change(kind,value)
            except Exception as exc:
                if kind in ("refresh","tick","option","follow"):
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
                    if kind=="inspect":
                        # A read-only view must not postpone sync/restore deadlines.
                        if self.observe(force=value!="visible") or value!="visible":
                            self.updates.put(dict(inventory_only=True,observed=self.observed,
                                                  observe_error=self.observe_error))
                        continue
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
