"""入画 · Inhue. Windows tray controller."""
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import os
import sys
import queue
import threading
import time
import logging
import tkinter as tk
from tkinter import messagebox

from PIL import Image, ImageDraw, ImageOps, ImageTk
import pystray
from pystray import MenuItem as Item, Menu
import sync
import evidence as ev
import targets as t
import palette
import adapters
import tint
import events
import overlay
import dialogs
import preview

k32=C.WinDLL("kernel32",use_last_error=True)
k32.CreateEventW.argtypes=[C.c_void_p,W.BOOL,W.BOOL,W.LPCWSTR]
k32.CreateEventW.restype=W.HANDLE
k32.SetEvent.argtypes=[W.HANDLE]
k32.WaitForSingleObject.argtypes=[W.HANDLE,W.DWORD]
k32.OpenEventW.argtypes=[W.DWORD,W.BOOL,W.LPCWSTR]
k32.OpenEventW.restype=W.HANDLE
k32.CloseHandle.argtypes=[W.HANDLE]
RELEASE_MARKER=r"Local\Inhue.Resident."+dialogs.VERSION

FOLLOW_EVENT=RELEASE_MARKER+".Manage"

def request_follow():
    """Navigation only. The resident requests its own explicit permission."""
    handle=k32.OpenEventW(0x0002,False,FOLLOW_EVENT)  # EVENT_MODIFY_STATE
    if not handle:
        return False
    try:
        return bool(k32.SetEvent(handle))
    finally:
        k32.CloseHandle(handle)


def current_release_running():
    marker=k32.OpenEventW(0x00100000,False,RELEASE_MARKER)  # SYNCHRONIZE
    if not marker:
        return False
    k32.CloseHandle(marker)
    return True

def instance():
    event=k32.CreateEventW(None,False,False,r"Local\Inhue.v1.Show")
    if not event:
        raise C.WinError(C.get_last_error())
    if C.get_last_error()==183:
        try:
            if "--background" not in sys.argv:
                if current_release_running():
                    k32.SetEvent(event)
                else:
                    messagebox.showinfo(dialogs.PRODUCT,
                        "已有其他版本的入画正在常驻，未启动第二个同步进程。\n"
                        "请先从旧版托盘菜单选择“退出入画”，再打开本版。"
                        "如有旧版登录启动项，请先在旧版中关闭。")
        finally:
            k32.CloseHandle(event)
        return None
    return event

def stop_event():
    event=k32.CreateEventW(None,False,False,r"Local\Inhue.v2.Stop")
    if not event:
        raise C.WinError(C.get_last_error())
    return event

DEFAULT_COLORS=palette.scheme(dict(seed="#597BA4",mode="dark"))["dark"]

def icon_image(accent=DEFAULT_COLORS["accent"],base=DEFAULT_COLORS["canvas"]):
    im=Image.new("RGBA",(256,256),(0,0,0,0))
    d=ImageDraw.Draw(im)
    d.rounded_rectangle((3,3,252,252),57,fill=base)
    d.ellipse((55,46,201,192),fill=accent)
    d.polygon([(30,149),(107,91),(139,126),(170,106),(220,148),(220,212),(30,212)],fill=base)
    for y,left,right in [(151,39,217),(174,63,188),(197,95,159)]:
        d.rounded_rectangle((left,y,right,y+10),5,fill=accent)
    return im.resize((128,128),Image.Resampling.LANCZOS)

class Window:
    width=804
    height=678

    def __init__(self,root,event):
        self.root=root
        self.event=event
        self.worker=sync.Watcher()
        self.jobs=queue.Queue()
        self.busy=False
        self.closing=False
        self.ready=False
        self.notice=""
        self.settings=False
        self.automatic=False
        self.wash=tint.Tint()
        self.wash.entries.clear()  # Never present built-in example names as detected apps.
        self.next_inspect=0
        self.show_original=False
        self.compare_until=0
        self.compare_seconds=0
        self.state=dict(self.worker.state,options=self.worker.options.copy(),startup=sync.autostart())
        root.title(dialogs.PRODUCT)
        root.resizable(True,True)
        root.protocol("WM_DELETE_WINDOW",root.withdraw)
        root.bind("<Escape>",lambda _:root.withdraw())
        self.scale=min(root.winfo_fpixels("1i")/96,(root.winfo_screenheight()-115)/self.height,
                       (root.winfo_screenwidth()-40)/self.width)
        self.base_scale=self.scale
        self.n=lambda v:round(v*self.scale)
        root.minsize(self.n(400),self.n(320))
        self.viewport=(self.n(self.width),self.n(self.height))
        self.resize_job=None
        self.art_key=self.mark_key=None
        x=(root.winfo_screenwidth()-self.n(self.width))//2
        y=max(18,(root.winfo_screenheight()-self.n(self.height))//2-32)
        root.geometry(f"{self.n(self.width)}x{self.n(self.height)}+{x}+{y}")
        self.canvas=tk.Canvas(root,highlightthickness=0,bg=DEFAULT_COLORS["canvas"],takefocus=0)
        self.canvas.pack(fill="both",expand=True)
        self.scroll=tk.Scrollbar(root,command=self.canvas.yview,takefocus=0)
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.canvas.bind("<Configure>",self.resize)
        root.bind("<MouseWheel>",self.wheel)
        root.bind("<Prior>",lambda e:self.canvas.yview_scroll(-1,"pages"))
        root.bind("<Next>",lambda e:self.canvas.yview_scroll(1,"pages"))
        root.bind("<Home>",lambda e:self.canvas.yview_moveto(0))
        root.bind("<End>",lambda e:self.canvas.yview_moveto(1))
        self.canvas.bind("<Motion>",self.motion)
        self.canvas.bind("<ButtonRelease-1>",self.clicked)
        root.bind("<Tab>",lambda e:self.focus_next(1))
        root.bind("<Shift-Tab>",lambda e:self.focus_next(-1))
        root.bind("<Return>",self.enter)
        root.bind("<space>",self.enter)
        self.idx=-1
        self.photo=None
        self.photo_key=None
        self.tray=pystray.Icon("Inhue",icon_image(),dialogs.APP_TITLE+" · 正在读取壁纸",Menu(
            Item("打开入画",lambda:self.jobs.put("show"),default=True),
            Item("壁纸试映",lambda:self.jobs.put("preview")),
            Item("管理画面跟随",lambda:self.jobs.put("manage")),
            Item("自动适配",lambda:self.jobs.put("auto")),
            Item(lambda item:"关闭窗口效果" if self.state["options"].get("tint",True) else "开启窗口效果",
                 lambda:self.jobs.put("tint")),
            Item("立即同步",lambda:self.jobs.put("refresh")),
            Item(lambda item:"继续同步" if self.state["options"]["paused"] else "暂停同步",
                 lambda:self.jobs.put("pause")),
            Menu.SEPARATOR,
            Item("打开配色文件夹",lambda:self.jobs.put("data")),
            Item("恢复原主题…",lambda:self.jobs.put("restore")),
            Item("退出入画",lambda:self.jobs.put("quit"))))
        threading.Thread(target=self.tray.run,daemon=True).start()
        threading.Thread(target=self.worker.run,daemon=True).start()
        self.render()
        root.after(100,self.poll)
        self.events=events.Events()
        # Install only after entering the Tk message loop.
        self.layer_deadline=0
        self.frame_event_at=0
        self.frame_due=False
        root.after(1,self.start_events)

    def start_events(self):
        if self.closing:
            return
        self.wash.event_driven=self.events.start()
        if not self.wash.event_driven:
            logging.warning("WinEvent unavailable, using polling fallback")
        self.repaint_layers()

    def compare(self):
        if self.compare_until:
            self.compare_until=0
        elif self.state["options"].get("tint",True) and not self.state["options"]["paused"] and not self.wash.blocked:
            self.compare_until=time.monotonic()+5
        self.update_layers()

    def update_layers(self):
        old=(self.wash.counts,self.wash.blocked,self.wash.failures,self.compare_seconds,getattr(self.wash,"reasons",{}),getattr(self.wash,"framed",{}))
        options=self.state["options"]
        remaining=self.compare_until-time.monotonic()
        if remaining<=0 or options["paused"] or not options.get("tint",True):
            self.compare_until=0
        self.compare_seconds=min(5,int(remaining)+1) if self.compare_until else 0
        if self.compare_seconds:
            options=dict(options,tint=False)
        if self.ready:
            self.wash.step(self.state.get("palette"),options,self.state.get("discovered",{}))
        if (self.automatic and self.root.winfo_viewable() and
                old!=(self.wash.counts,self.wash.blocked,self.wash.failures,self.compare_seconds,getattr(self.wash,"reasons",{}),getattr(self.wash,"framed",{}))):
            self.render()

    def repaint_layers(self):
        if self.closing:
            self.wash.reset()
            return
        try:
            now=time.monotonic()
            batch=self.events.drain(now)
            self.frame_due |= batch.frames
            if self.ready and self.frame_due and now>=self.frame_event_at:
                self.frame_due=False
                self.frame_event_at=now+.12
                if not self.worker.commands.qsize():
                    self.worker.message("frames")
            self.wash.moving=set(self.events.moving)
            if batch.scan:
                self.wash.next_scan=0
            if batch.dirty or batch.scan or now>=self.layer_deadline:
                self.update_layers()
                self.layer_deadline=now+(.2 if self.compare_seconds else 1.0 if self.wash.event_driven else .125)
        except Exception as exc:
            self.wash.reset()
            logging.warning("Tint paused: %s",type(exc).__name__)
        finally:
            self.root.after(18 if self.wash.event_driven else 100,self.repaint_layers)

    def resize(self,event):
        if event.width<2 or event.height<2:
            return
        self.viewport=(event.width,event.height)
        if self.resize_job is None:
            self.resize_job=self.root.after(24,self.redraw)

    def redraw(self):
        self.resize_job=None
        w,h=self.viewport
        self.scale=max(self.base_scale,min(self.base_scale*1.55,w/950,h/770))
        self.render()

    def wheel(self,event):
        if event.delta:
            self.canvas.yview_scroll(-int(event.delta/120) or (-1 if event.delta>0 else 1),"units")
        return "break"

    def command(self,cmd,value=None):
        if self.busy or self.closing:
            return
        self.busy=True
        self.compare_until=0
        self.notice=""
        self.idx=-1
        self.worker.message(cmd,value)
        self.render()

    def act(self,job):
        if job=="show":
            self.state["startup"]=sync.autostart()
            self.render()
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        elif job=="quit":
            self.events.stop()
            self.wash.reset()
            self.closing=True
            self.root.withdraw()
            self.worker.message("quit")
        elif job=="chromium":
            path=t.DATA/"Chromium"
            if not t.linked(path) and (path/"manifest.json").is_file():
                os.startfile(path)
            else:
                messagebox.showinfo(dialogs.APP_TITLE,"请先同步一次以生成浏览器主题。",parent=self.root)
        elif job=="data":
            os.startfile(t.DATA)
        elif job=="preview":
            studio=getattr(self,"studio",None)
            if studio is not None and studio.root.winfo_exists():
                studio.root.deiconify()
                studio.root.lift()
            else:
                def navigate():
                    self.jobs.put("manage")
                    return True
                self.studio=preview.Studio(tk.Toplevel(self.root),resident=True,request_follow=navigate)
        elif job=="manage":
            self.act("auto")
            if not self.state["options"].get("scene_follow"):
                self.toggle_follow()
        elif job=="auto":
            self.act("show")
            self.switch_page("auto")
        elif job=="tint":
            self.command("option",("tint",not self.state["options"].get("tint",True)))
        elif job=="restore":
            self.act("show")
            if not self.busy and messagebox.askokcancel("恢复原主题 · "+dialogs.APP_TITLE,
                "恢复由入画接管的背景和颜色，同时暂停同步并取消登录启动。\n其他设置保持不变。",parent=self.root):
                self.command("restore")
        elif job=="pause":
            self.command("option",("paused",not self.state["options"]["paused"]))
        elif job=="rescan":
            dialogs.management(self)
        elif job=="refresh":
            if self.state["options"]["paused"]:
                self.command("option",("paused",False))
            else:
                self.command("refresh")

    def toggle_follow(self):
        if self.busy or self.closing:
            return
        enable=not self.state["options"].get("scene_follow",False)
        if dialogs.confirm_follow(self.root,enable):
            self.command("follow",enable)

    def poll(self):
        if getattr(self,"manage_event",None) and not self.closing and k32.WaitForSingleObject(self.manage_event,0)==0:
            self.act("manage")
        if getattr(self,"stop_event",None) and k32.WaitForSingleObject(self.stop_event,0)==0:
            self.act("quit")
        if k32.WaitForSingleObject(self.event,0)==0 and not self.closing:
            self.act("show")
        while not self.jobs.empty():
            self.act(self.jobs.get_nowait())
        while not self.worker.updates.empty():
            result=self.worker.updates.get_nowait()
            if result.get("stopped"):
                self.tray.stop()
                self.root.destroy()
                return
            if result.get("inventory_only"):
                self.state.update(observed=result["observed"],observe_error=result["observe_error"])
                if self.automatic:
                    self.render()
                continue
            self.state=result
            self.notice=result.get("notice","")
            self.layer_deadline=0
            self.wash.next_scan=0
            if result["options"]["paused"] or not result["options"].get("tint",True):
                self.wash.reset()
            self.busy=False
            self.ready=True
            p=result.get("palette")
            if p:
                d=p[p["mode"]]
                self.tray.icon=icon_image(d["accent"],d["canvas"])
                label="已暂停" if result["options"]["paused"] else p["atmosphere"]["label"]
                self.tray.title=f'{dialogs.APP_TITLE} · {result["title"][:32]} · {label}'
            else:
                label="已暂停" if result["options"]["paused"] else "等待同步"
                self.tray.title=f"{dialogs.APP_TITLE} · {label}"
            self.tray.update_menu()
            self.render()
        now=time.monotonic()
        if (self.automatic and not self.busy and not self.closing and self.root.winfo_viewable()
                and now>=self.next_inspect and not self.worker.commands.qsize()):
            self.worker.message("inspect","visible")
            self.next_inspect=now+7
        self.root.after(170 if self.root.winfo_viewable() else 650,self.poll)

    def box(self,x,y,w,h,r,c,outline=""):
        n=self.n
        if r==0:
            self.canvas.create_rectangle(n(x),n(y),n(x+w),n(y+h),fill=c,outline=outline)
            return
        points=(x+r,y,x+w-r,y,x+w,y,x+w,y+r,x+w,y+h-r,x+w,y+h,x+w-r,y+h,
                x+r,y+h,x,y+h,x,y+h-r,x,y+r,x,y)
        self.canvas.create_polygon(*map(n,points),smooth=True,splinesteps=20,fill=c,outline=outline)

    def txt(self,x,y,s,px,color,b=False,anchor="w",latin=False):
        family="Segoe UI" if latin else "Microsoft YaHei UI"
        self.canvas.create_text(self.n(x),self.n(y),text=s,anchor=anchor,fill=color,
                                font=(family,-self.n(px),"bold" if b else "normal"))

    def hit(self,x,y,w,h,fn):
        self.areas.append((x,y,w,h,fn))

    def button(self,x,y,w,h,label,fn,solid=False):
        d=self.d
        self.box(x,y,w,h,10,d["accent"] if solid else d["elevated"],"" if solid else d["border"])
        self.txt(x+w/2,y+h/2,label,13,d["canvas"] if solid else d["ink"],True,"center")
        self.hit(x,y,w,h,fn)

    def focus_next(self,offset):
        self.idx=(self.idx+offset)%len(self.areas)
        self.render()
        _,y,_,h,_=self.areas[self.idx]
        top=self.canvas.canvasy(0)
        bottom=top+self.viewport[1]
        if self.n(y-4)<top:
            self.canvas.yview_moveto(self.n(y-4)/self.page_pixels)
        elif self.n(y+h+4)>bottom:
            self.canvas.yview_moveto((self.n(y+h+4)-self.viewport[1])/self.page_pixels)
        return "break"

    def enter(self,e):
        if 0<=self.idx<len(self.areas):
            self.areas[self.idx][-1]()

    def locate(self,e):
        px=self.canvas.canvasx(e.x)/self.scale
        py=self.canvas.canvasy(e.y)/self.scale
        for x,y,w,h,fn in self.areas:
            if x<=px<=x+w and y<=py<=y+h:
                return fn

    def motion(self,e):
        self.canvas.config(cursor="hand2" if self.locate(e) else "")

    def clicked(self,e):
        self.idx=-1
        fn=self.locate(e)
        if fn:
            fn()

    def copied(self,color):
        self.root.clipboard_clear()
        self.root.clipboard_append(color)
        self.notice="已复制 "+color
        self.render()
        self.root.after(2400,self.clear_notice)

    def clear_notice(self):
        self.notice=""
        self.render()

    def switch_art(self):
        self.show_original=not self.show_original
        self.render()

    def preview(self,path,x,y,w,h):
        size=(self.n(w),self.n(h))
        source=(str(path),path.stat().st_mtime_ns)
        key=(source,size,self.n(16))
        if key!=self.photo_key:
            if source!=self.art_key:
                with Image.open(path) as f:
                    f.draft("RGB",(1920,1200))
                    f.thumbnail((2048,1600))
                    self.art=f.convert("RGB")
                self.art_key=source
            img=ImageOps.fit(self.art,size,centering=(.5,.52))
            mask=Image.new("L",size,0)
            ImageDraw.Draw(mask).rounded_rectangle((0,0,size[0]-1,size[1]-1),self.n(16),fill=255)
            img.putalpha(mask)
            self.photo=ImageTk.PhotoImage(img)
            self.photo_key=key
        self.canvas.create_image(self.n(x),self.n(y),image=self.photo,anchor="nw")

    def toggle(self,x,y,w,title,value,fn,sub=None,failed=False):
        d=self.d
        self.txt(x,y-(7 if sub else 0),title,13.5,d["ink"],True)
        if sub:
            self.txt(x,y+12,sub,11.5,d["removed"] if failed else d["muted"])
        self.box(x+w-38,y-11,38,22,11,d["accent"] if value else d["muted"])
        self.box(x+w-(19 if value else 35),y-8,16,16,8,d["canvas"])
        self.hit(x-3,y-19,w+6,38,fn)

    def switch_page(self,page="settings"):
        self.settings=page=="settings"
        self.automatic=page=="auto"
        if self.automatic:
            self.next_inspect=time.monotonic()+7
            self.worker.message("inspect")
        self.idx=-1
        self.canvas.yview_moveto(0)
        self.render()

    def exclusions(self,key):
        entry=self.state.get("discovered",{}).get(key,{})
        if "vault_selected" in entry:
            prior=self.state["options"].get("obsidian_vaults",{})
            choices=dict(prior) if isinstance(prior,dict) else {}
            choices[key]=not entry["vault_selected"]
            if choices[key] and entry.get("plugin")=="obsidian":
                if not messagebox.askokcancel(dialogs.APP_TITLE,"为此库写入 inhue.css？衍生图片可能随库同步。请在外观 → CSS 片段中启用 inhue。",parent=self.root):
                    return
                self.command("grant",("obsidian",key,None))
                return
            self.command("option",("obsidian_vaults",choices))
            return
        disabled=set(self.state["options"].get("excluded",[]))
        disabled.symmetric_difference_update([key])
        self.command("option",("excluded",sorted(disabled)))

    def customize(self,key,mode,strength):
        values=dict(self.state["options"].get("window_options",{}))
        item={}
        if mode in overlay.MODES:
            item["mode"]=mode
        if str(strength) in ("6","10","16","24"):
            item["strength"]=int(strength)
        if item:
            values[key]=item
        else:
            values.pop(key,None)
        self.command("option",("window_options",values))

    def segmented(self,left,top,width,key,labels,default,columns=None):
        selected=self.state["options"].get(key,default)
        columns=columns or len(labels)
        w=(width-4*(columns-1))/columns
        d=self.d
        for i,(value,label) in enumerate(labels.items()):
            x=left+(i%columns)*(w+4)
            y=top+(i//columns)*41
            chosen=selected==value
            self.box(x,y,w,33,9,d["selection"] if chosen else d["elevated"],
                     d["accent"] if chosen else d["border"])
            self.txt(x+w/2,y+16.5,label,12.5,d["ink"] if chosen else d["secondary"],chosen,"center")
            self.hit(x,y,w,33,lambda v=value:self.command("option",(key,v)))

    def chips(self,x,y):
        n=self.n
        for j,role in enumerate(("accent","tertiary","surface")):
            a=x+15*j
            self.canvas.create_oval(n(a),n(y-5),n(a+10),n(y+5),fill=self.d[role],
                                    outline=self.d["border"],width=1,tags="chip")

    def harmony(self,x,y,width,height):
        # 60% base, 30% soft layers, 10% detail. Keep seed choices separate.
        slots=(("canvas",30),("surface",30),("accent_soft",18),("secondary",12),("accent",6),("tertiary",4))
        space=width-2*(len(slots)-1)
        for role,share in slots:
            w=space*share/100
            self.box(x,y,w,height,3,self.d[role])
            x+=w+2

    def detected_rows(self):
        rows=[]
        opts=self.state["options"]
        if opts.get("scene_follow"):
            st=self.state.get("status",{}).get("terminal","等待首次同步")
            if opts.get("paused"):
                st="同步暂停 · 等待继续"
            elif not t.routes(opts).get("terminal"):
                st="已排除 · 不修改默认配置"
            elif st=="已同步":
                st="仅配色 · 待确认"
            rows.append(("terminal","Windows Terminal",st))
            if opts.get("git"):
                git=self.state.get("status",{}).get("git","等待首次同步")
                if opts.get("paused"):
                    git="同步暂停 · 等待继续"
                rows.append(("git","Git Bash / mintty",git))
        for key,entry in self.state.get("discovered",{}).items():
            status=entry["status"]
            art=entry.get("art_status")
            if entry.get("permission")=="excluded":
                status="已排除 · "+status
            elif entry.get("scope")=="header" and entry.get("write")=="verified":
                status="仅顶栏 · 整页未授权"
            elif art=="written":
                status=status if entry.get("write")=="verified" or entry.get("kind")=="terminal" else "画面已写入 · 显示待确认"
            elif art=="manual":
                status="手动启用 · "+status
            elif status=="重开生效":
                status="仅配色 · 请重开确认"
            elif art=="palette" or status=="已同步":
                status="仅配色 · 待确认"
            elif entry["kind"]=="pending":
                status="待适配 · "+status
            elif not entry.get("scene_capable") and not opts.get("discover",True) and status=="已关闭":
                status="无图片适配 · 配色未启用"
            rows.append((key,entry["name"],status))
        if opts.get("scene_follow"):
            rows.append(("chromium-manual","Chrome / Edge",self.state.get("browser_status","新标签页背景 · 需手动加载主题")))
        observed=self.state.get("observed")
        disabled=set(self.state["options"].get("excluded",[]))
        windows=dict(self.wash.entries)
        if observed is not None:
            # The wash keeps default examples and a history; these are not
            # evidence that any such application is running or installed.
            windows={k:v for k,v in windows.items() if k in self.wash.counts or
                     k in getattr(self.wash,"reasons",{}) or k in opts.get("window_options",{})}
            top=[(r["id"],r["name"],r["status"]) for r in observed[:4]]
            if not top:
                top=[("group/empty",self.state.get("observe_error") or "尚未识别到应用","打开应用主窗口后再重查")]
            if rows:
                top.append(("group/adapters","配置与操作","开关仅针对下列适配入口"))
            rows=top+rows
        for k in disabled:
            if k.startswith("window/"):
                windows[k]=k[7:]
        if windows and observed is not None:
            rows.append(("group/windows","窗口效果","与应用内部背景分开控制"))
        for key,name in windows.items():
            count=self.wash.counts.get(key,0)
            opts=self.state["options"]
            linked=tint.PARTIAL.get(name)
            problem=self.wash.failures.get(key)
            mode,strength=tint.settings(opts,key)
            framed=getattr(self.wash,"framed",{}).get(key,0)
            reason=getattr(self.wash,"reasons",{}).get(key)
            state=("已排除" if key in disabled else
                   "已暂停" if opts["paused"] else
                   "高对比度模式，暂停窗口效果" if self.wash.blocked else
                   "未启用窗口效果 · 不改内容" if mode=="scene" and not opts.get("tint",True) else
                   "对比中 · 暂时隐藏外框" if mode=="scene" and self.compare_seconds else
                   f"场景外框 · {framed} 窗 · 不改内容" if mode=="scene" and framed else
                   (reason or problem or "仅外框 · 等待有空隙的前台窗口") if mode=="scene" else
                   "未启用窗口效果 · 可选外框" if opts.get("scene_follow") and not opts.get("tint",True) else
                   "请先开启应用列表中的开关" if linked and not opts.get(linked,True) else
                   ("仅窗框 · 不叠色" if opts.get("frames") else "窗框已关闭") if mode=="frame_only" else
                   "叠色已关闭" if not opts.get("tint",True) else
                   "对比中 · 暂时隐藏叠色" if self.compare_seconds and key in self.wash.counts else
                   f"{count} 个窗口已叠色，部分未生效" if count and problem else
                   problem if problem else
                   f"{overlay.MODES[mode]} · {count} 个窗口 · {strength}%" if count else
                   "当前窗口未能叠色" if key in self.wash.counts else "等待窗口显示")
            rows.append((key,tint.DISPLAY.get(name,name),state))
        return rows

    def auto_panel(self,rows,left,x2,top,top2,span,panel):
        d=self.d
        ink,soft=d["ink"],d["muted"]
        o=self.state["options"]
        disabled=set(o.get("excluded",[]))
        self.txt(left,top+23,"自动适配",16,ink,True)
        self.button(left+span-94,top+8,94,29,"画面管理",lambda:self.act("rescan"))
        self.toggle(left,top+61,span,"跟随壁纸 · 把画面用到应用",o.get("scene_follow",False),
                    self.toggle_follow,"只写兼容的背景配置 · 新应用保存设置后检测")
        self.toggle(left,top+111,span,"另启兼容主题适配",o.get("discover",True),
                    lambda:self.command("option",("discover",not o.get("discover",True))),
                    "包括编辑器配色 · 不保证有背景图")
        frame=o.get("tint_mode")=="scene"
        self.toggle(left,top+161,span,"场景外框 · 不改内容" if frame else "窗口效果 · 叠色或外框",
                    o.get("tint",True),lambda:self.act("tint"),
                    "仅有周边空隙的前台普通窗口 · 下方调边宽" if frame else "与原生背景分开控制 · 在上方选择模式")
        bw=(span-16)/3
        for i,(strength,label) in enumerate([(6,"柔和"),(10,"标准"),(16,"浓郁")]):
            x=left+i*(bw+8)
            chosen=o.get("strength",t.DEFAULT["strength"])==strength
            self.box(x,top+196,bw,38,9,d["selection"] if chosen else d["elevated"],
                     d["accent"] if chosen else d["border"])
            self.txt(x+bw/2,top+215,label if frame else f"{label} {strength}%",12,ink,True,"center")
            self.hit(x,top+196,bw,38,lambda v=strength:self.command("option",("strength",v)))
        if o.get("tint",True) and not o["paused"] and not self.wash.blocked:
            label=f"恢复窗口效果 · {self.compare_seconds} 秒" if self.compare_seconds else "隐藏窗口效果 5 秒"
            self.button(left,top+249,span,36,label,self.compare,True)
        else:
            self.txt(left,top+267,"关闭窗口效果不影响应用内的背景图。",12.5,soft)
        catalog=self.state.get("catalog")
        if catalog is not None:
            count=f"本次变化 {catalog.changes}" if catalog.changes else f"{len(catalog.rows)} 项"
            title="安装登记 · "+count+("（部分）" if catalog.partial else "")
            self.button(left,top+293,span,31,title,lambda:dialogs.catalog(self))
        else:
            self.txt(left,top+306,"点「调整」可单独设置窗口模式和强度。",12.5,soft)
        x=x2+20
        observed=self.state.get("observed")
        total=len(observed or ())
        running=sum(r["source"]=="运行中" for r in (observed or ()))
        title="识别中…" if observed is None else f"识别 {total} · 有窗口 {running}"
        self.txt(x,top2+27,self.fit(title,span-118,15,True),15,ink,True)
        self.button(x+span-112,top2+11,112,31,"筛选 / 看全部",lambda:dialogs.recognition(self),True)
        if not rows:
            self.txt(x,top2+77,"正在等待兼容配置或新的桌面窗口",13,soft)
        for i,(key,name,desc) in enumerate(rows):
            is_window=key.startswith("window/")
            y=top2+74+i*50
            failed=((key in self.wash.failures and key not in disabled and not self.compare_seconds)
                    or any(x in desc for x in ("失败","跳过","未覆盖","保留")))
            entry=self.state.get("discovered",{}).get(key,{})
            if key.startswith("group/"):
                self.txt(x,y-7,self.fit(name,span,14,True),14,d["accent"],True)
                self.txt(x,y+12,self.fit(desc,span,11.5),11.5,soft)
                continue
            if key.startswith("observed/"):
                self.txt(x,y-7,self.fit(name,span-58,13.5,True),13.5,ink,True)
                self.txt(x,y+12,self.fit(desc,span-58,11.5),11.5,soft)
                if key in ("observed/chatgpt.exe","observed/chatgpt classic.exe","observed/codex.exe"):
                    item=next((row for row in observed or () if row["id"]==key),None)
                    self.button(x+span-50,y-14,50,28,"原因",lambda v=item:messagebox.showinfo(
                        dialogs.PRODUCT,v["status"]+"\n\n"+dialogs.explain(v),parent=self.root))
                else:
                    self.button(x+span-50,y-14,50,28,"详情",lambda v=name:dialogs.recognition(self,v))
                continue
            if key=="chromium-manual":
                self.txt(x,y-7,name,13.5,ink,True)
                self.txt(x,y+12,self.fit(desc,span-71,11.5),11.5,soft)
                self.button(x+span-64,y-15,64,30,"说明",lambda:dialogs.browser(self))
                continue
            if key.startswith("pending/") or (entry and not entry.get("scene_capable") and not o.get("discover",True)):
                self.txt(x,y-7,self.fit(name,span,13.5,True),13.5,ink,True)
                self.txt(x,y+12,self.fit(desc,span,11.5),11.5,soft)
                continue
            width=span-55 if is_window else span
            title=self.fit(name,width-99,13.5,True)
            info=self.fit(desc,width-49,11.5)
            if is_window:
                self.box(x+span-44,y-14,44,28,8,d["accent_soft"],d["border"])
                self.txt(x+span-22,y,"调整",12,d["ink"],True,"center")
                self.hit(x+span-44,y-14,44,28,lambda k=key,v=name:dialogs.override(self,k,v))
            if self.state.get("palette"):
                self.chips(x+width-89,y-6)
            enabled=entry.get("vault_selected",key not in disabled)
            if key in ("terminal","git"):
                enabled=t.routes(o)[key]
                self.toggle(x,y,width,title,enabled,
                            lambda k=key,v=enabled:self.command("option",(k,not v)),info,failed)
            else:
                self.toggle(x,y,width,title,enabled,
                            lambda k=key:self.exclusions(k),info,failed)

    def fit(self,text,width,px,bold=False):
        # Limit by rendered width, including wide characters in app and vault names.
        text=" ".join(text.splitlines())
        font=("Microsoft YaHei UI",-self.n(px),"bold" if bold else "normal")
        def fits(s):
            return int(self.root.tk.call("font","measure",font,s))<=self.n(width)
        if fits(text):
            return text
        lo,hi=0,len(text)
        while hi-lo>1:
            mid=(lo+hi)//2
            if fits(text[:mid]+"…"):
                lo=mid
            else:
                hi=mid
        return text[:lo]+"…"

    def render(self):
        self.areas=[]
        c=self.canvas
        c.delete("all")
        s=self.state
        o=s["options"]
        p=s.get("palette")
        d=self.d=p[p["mode"]] if p else DEFAULT_COLORS
        ink,soft,accent=d["ink"],d["muted"],d["accent"]
        c.config(bg=d["canvas"])
        vw,vh=self.viewport
        height=vh/self.scale
        # Reserve the scroll gutter only when the content exceeds the viewport.
        # Decide the column count before reserving it to avoid feedback at the breakpoint.
        narrow=vw/self.scale<750
        gap=14 if narrow else 18
        head=68 if narrow else 72
        foot=99 if narrow else 77
        extra=128 if narrow else 0
        wrap_modes=vw/self.scale < (470 if narrow else 900)
        controls=(88 if narrow else 45)+(41 if wrap_modes else 0)
        copies=2 if narrow else 1
        rows=self.detected_rows() if self.automatic else []
        overflow=max(0,60+50*len(rows)-330)
        minimum=head+extra+controls+gap*copies+foot+126+330*copies+overflow
        scrolling=height<minimum
        if scrolling:
            self.scroll.place(relx=1,rely=0,relheight=1,anchor="ne")
        else:
            self.scroll.place_forget()
        width=(vw-(self.scroll.winfo_reqwidth() if scrolling else 0))/self.scale
        margin=max(16 if narrow else 24,(width-1420)/2)
        right=width-margin
        inner=right-margin
        col=inner if narrow else (inner-14)/2
        x2=margin if narrow else right-col
        page=max(minimum,height)
        self.page_pixels=max(vh,round(page*self.scale))
        c.configure(scrollregion=(0,0,vw,self.page_pixels))
        if not scrolling:
            c.yview_moveto(0)
        available=page-head-foot-gap*copies-extra-controls
        hero=min(330,126+(available-330*copies-126-overflow)*.48)
        panel=(available-hero-overflow)/copies
        row=(panel-15)/7
        top=head+hero+extra+gap+controls
        top2=top+panel+gap if narrow else top
        image_y=head+hero+8 if narrow else head
        image_h=120 if narrow else hero
        logo_key=(accent,d["canvas"],self.n(38))
        if logo_key!=self.mark_key:
            icon=icon_image(accent,d["canvas"])
            self.logo=ImageTk.PhotoImage(icon)
            self.root.iconphoto(True,self.logo)
            self.mark=ImageTk.PhotoImage(icon.resize((self.n(38),self.n(38)),Image.Resampling.LANCZOS))
            self.mark_key=logo_key
        c.create_image(self.n(margin-5),self.n(13),image=self.mark,anchor="nw")
        self.txt(margin+40,31,"入画",19,ink,True)
        if inner>=455:
            self.txt(margin+86,33,"· Inhue",14,d["tertiary"],True,latin=True)
        paused=o["paused"]
        status=s.get("status",{})
        problems={"failed","conflict","partial"}
        failed=(any(ev.proof(v).write in problems for v in status.values()) or s.get("error")
                or any(v.get("write") in problems for v in s.get("discovered",{}).values())
                or ev.proof(s.get("browser_status")).write in problems)
        dot=d["removed"] if failed else (soft if paused else d.get("added",accent))
        ready="已开启跟随" if o.get("scene_follow") else "壁纸已读取"
        label="正在同步" if self.busy or not self.ready else ("需检查" if failed else ("已暂停" if paused else ready))
        if inner>=602:
            self.box(right-405,28,8,8,4,dot)
            self.txt(right-389,31,label,13,soft,True)
        else:
            self.box(margin+(151 if inner>=455 else 86),28,8,8,4,dot)
        bw=74 if inner<455 else 89
        self.button(right-3*bw-16,14,bw,35,"应用列表" if self.automatic else "自动适配",
                    lambda:self.switch_page("home" if self.automatic else "auto"))
        self.button(right-2*bw-8,14,bw,35,"应用列表" if self.settings else "偏好设置",
                    lambda:self.switch_page("home" if self.settings else "settings"))
        self.button(right-bw,14,bw,35,"继续同步" if paused else "暂停同步",lambda:self.act("pause"))
        self.box(margin,head,col,hero,16,d["panel"],d["border"])
        left=margin+20
        span=col-40
        source="采样不可用 · 已回退" if s.get("sample_fallback") else s.get("source","Windows").upper()
        self.txt(left,head+hero*.15,self.fit(source,span-124,12,True),12,d["tertiary"],True)
        title=s.get("title","已暂停同步" if paused else "暂时无法同步" if failed else "正在读取壁纸")
        self.txt(left,head+hero*.355,self.fit(title,span,22,True),22,ink,True)
        if p:
            mood=palette.MODES[p["mode"]]+" · "+p["atmosphere"]["label"]
            self.txt(left+span,head+hero*.15,mood,12,accent,True,"e")
            cy=head+hero*.64
            n=self.n
            for i,color in enumerate(p["candidates"]):
                cx=left+16+37*i
                active=p.get("candidate",0)==i
                c.create_oval(n(cx-14),n(cy-14),n(cx+14),n(cy+14),fill=color,
                              outline=ink if active else soft,width=2 if active else 1)
                if active:
                    c.create_oval(n(cx-10),n(cy-10),n(cx+10),n(cy+10),outline=d["surface"],width=2)
                self.hit(cx-16,cy-16,32,32,lambda v=i:self.command("option",("candidate",v)))
            self.txt(left+span,cy-7,p["seed"],14,ink,True,"e",True)
            self.txt(left+span,cy+10,"点击复制 · "+str(p.get("sampled_count",4))+" 色取样",11,soft,False,"e")
            self.hit(left+span-113,cy-17,113,34,lambda:self.copied(p["seed"]))
            band=min(18,hero*.09)
            self.harmony(left,head+hero*.865-band/2,span,band)
            try:
                asset=p.get("scene_asset")
                can_compare=bool(asset and s.get("path") and s.get("source")!="桌面底层采样")
                generated=bool(asset and not (self.show_original and can_compare))
                if asset and can_compare:
                    # Keep a route back even if the original was moved after generation.
                    self.hit(x2,image_y,col,image_h,self.switch_art)
                self.preview(Path(asset if generated else s["path"]),x2,image_y,col,image_h)
                if asset:
                    label=("生成背景 · 点看原图" if generated else "原图 · 点看生成背景") if can_compare else "生成背景"
                    self.box(x2+10,image_y+10,128 if can_compare else 76,25,8,d["panel"],d["border"])
                    self.txt(x2+20,image_y+22,label,11.5,ink,True)
            except (OSError,ValueError,Image.DecompressionBombError,KeyError):
                self.txt(x2+col/2,image_y+image_h/2,"预览暂不可用",14,soft,False,"center")
        switches=head+hero+extra+12
        self.segmented(margin,switches,col,"style",palette.STYLES,"balanced")
        self.segmented(x2,switches+(44 if narrow else 0),col,"tint_mode",overlay.MODES,"ambient",
                       columns=3 if wrap_modes else None)
        def change(key):
            return lambda:self.command("option",(key,not t.routes(o)[key]))
        self.box(margin,top,col,panel,16,d["panel"],d["border"])
        self.box(x2,top2,col,panel+overflow,16,d["panel"],d["border"])
        if self.automatic:
            self.auto_panel(rows,left,x2,top,top2,span,panel)
        elif not self.settings:
            for i,(key,(title,desc)) in enumerate(adapters.LABELS.items()):
                x=left if i<7 else x2+20
                y=(top if i<7 else top2)+7.5+row*(i%7+.5)
                st=status.get(key,"")
                proof=ev.proof(st)
                saved=s.get("results",{}).get(key,{})
                conflict=(proof.write=="conflict" or saved.get("write")=="conflict"
                          or st.startswith(("保留手动修改","已有自定义主题","已有同名主题"))
                          or "冲突" in st or "点接管" in st)
                error=conflict or st.startswith(("失败","跳过","保留","已有"))
                tag="已写入 · 待确认" if st else "等待同步"
                if key=="office":
                    tag="手动选择"
                if key=="chrome":
                    tag="叠色生效" if self.wash.counts.get("window/chrome.exe") else "系统联动"
                if error or st.startswith(("等待","重开","未找到","未安装")):
                    desc=st
                elif not t.routes(o)[key]:
                    desc="未接管默认配置 · 可单独试映" if key=="terminal" else "已关闭"
                elif key in ("terminal","git") and st:
                    desc="配色已写入 · 效果待确认" if st=="已同步" else st
                elif key=="frames" and st:
                    desc=st
                else:
                    desc=tag+" · "+desc
                width=span
                if key=="terminal" and "旧试映" in st:
                    width-=94
                    self.button(x+width+8,y-15,86,30,"清理旧试映",
                                lambda:self.command("clear_terminal_preview","terminal"))
                if key=="git" and not o.get("mintty_image_only") and (
                        proof.reason=="THEMEFILE_CHANGED" or saved.get("reason")=="THEMEFILE_CHANGED"
                        or "ThemeFile" in st or "主题文件" in st):
                    width-=70
                    self.button(x+width+8,y-15,62,30,"仅图片",
                                lambda:self.command("image_only",("git","git",None)))
                if conflict:
                    width-=56
                    self.button(x+width+8,y-15,48,30,"接管",lambda k=key:self.command("adopt",k))
                if p and width==span:
                    self.chips(x+span-89,y-6)
                title_width=width-(99 if p and width==span else 48)
                self.toggle(x,y,width,self.fit(title,title_width,13.5,True),t.routes(o)[key],change(key),self.fit(desc,width-48,11.5),error)
        else:
            def py(offset):
                return top+offset*panel/358
            self.txt(left,py(28),"明暗与壁纸源",16,ink,True)
            self.segmented(left,py(53),span,"mode",palette.MODES,"dark")
            self.txt(left,py(106),"自动模式在明度 42 至 58 之间保持当前外观",12,soft)
            self.toggle(left,py(145),span,"优先使用 Wallpaper Engine",o["prefer_engine"],change("prefer_engine"))
            self.toggle(left,py(196),span,"壁纸底层采样",o.get("desktop_sample",False),
                        lambda:self.command("option",("desktop_sample",not o.get("desktop_sample",False))),
                        "仅动态壁纸窗口 · 每分钟一次 · 失败回退")
            self.toggle(left,py(255),span,"Windows 应用底色",o.get("app_mode",True),
                        lambda:self.command("option",("app_mode",not o.get("app_mode",True))),
                        "墨夜用深色，晨宣用浅色")
            self.toggle(left,py(312),span,"登录时启动",s["startup"],lambda:self.command("startup",not s["startup"]))
            rx=x2+20
            self.txt(rx,py(28)+top2-top,"浏览器与配色文件",16,ink,True)
            groups=s.get("browsers",{})
            summary="     ".join(f"{name} × {len(items)}" for name,items in groups.items())
            self.txt(rx,py(66)+top2-top,summary or "尚未识别到浏览器配置",13,soft)
            self.button(rx,py(91)+top2-top,span,36,"主题目录与加载说明",lambda:dialogs.browser(self),True)
            self.button(rx,py(142)+top2-top,span,36,"打开 Chromium 主题目录",lambda:self.act("chromium"))
            for i,line in enumerate(("浏览器主题需要手动加载。","自动适配页可以单独关闭窗口着色。","配色文件含 Base16、CSS 和 JSON。","关闭主窗口后，入画会保留在托盘。")):
                self.txt(rx,py(215+i*33)+top2-top,line,12.5,soft)
        info=self.notice or s.get("error") or ("部分应用未同步，请检查设置文件" if failed else
              ("已暂停，继续后应用新偏好" if paused else "上次同步  "+s.get("time","—")+"    ·    点圆点换主色"))
        self.txt(margin+1,page-(76 if narrow else 38),info[:26],12.5,d["removed"] if failed else soft)
        by=page-58
        self.button(right-328,by,100,40,"壁纸试映",lambda:self.act("preview"))
        self.button(right-218,by,108,40,"恢复原主题",lambda:self.act("restore"))
        self.button(right-100,by,100,40,"继续同步" if paused else "立即同步",lambda:self.act("refresh"),True)
        if 0<=self.idx<len(self.areas):
            x,y,w,h,_=self.areas[self.idx]
            c.create_rectangle(self.n(x-1),self.n(y-1),self.n(x+w+1),self.n(y+h+1),outline=accent,width=2)

def smoke():
    """Offline build verification. Never enter the resident lifecycle or use live preferences."""
    import discover
    import desktop_sample
    with t.temporary_folder() as tmp:
        data=t.DATA
        try:
            t.DATA=tmp
            p=palette.palette(Image.new("RGB",(48,48),"#317AAC"))
            t.export(p)
            if not (t.DATA/"tokens.json").is_file() or len(adapters.REGISTRY)<19:
                raise RuntimeError("incomplete bundle")
        finally:
            t.DATA=data
        if getattr(sys,"frozen",False) and not (palette.ASSETS/"WallpaperQuery.exe").is_file():
            raise RuntimeError("missing query helper")
        h=tint.make()
        try:
            overlay.upload(h,(0,0,32,32),tint.appcolor(p,"window/test.exe"),"ambient",10,8)
        finally:
            tint.close(h)
        root=tk.Tk()
        root.withdraw()
        root.destroy()

def main():
    if "--version" in sys.argv:
        if sys.stdout is not None:
            print(dialogs.PRODUCT)
        else:
            messagebox.showinfo(dialogs.APP_TITLE,dialogs.PRODUCT)
        return
    if sys.argv[1:]==["--self-test-scenes"]:
        import visual_check
        visual_check.run()
        return
    if "--self-test" in sys.argv:
        smoke()
        return
    if "--quit" in sys.argv:
        k32.SetEvent(stop_event())
        return
    # A fresh foreground launch must show this binary's artwork even when an
    # older resident already owns the named event. No global writes on preview.
    choice=None
    if "--background" not in sys.argv and "--resident" not in sys.argv:
        try:
            C.windll.shcore.SetProcessDpiAwareness(1)
        except OSError:
            pass
        choice=preview.open_gallery(request_follow)
        if not choice:
            return
    event=instance()
    if not event:
        return
    # configure_log creates DATA, so publish any legacy settings first.
    try:
        t.migrate_legacy()
    except (OSError,ValueError) as exc:
        messagebox.showerror(dialogs.APP_TITLE,
            "无法迁移旧版设置。为保护原配色备份，入画已停止启动。\n"
            "请检查旧版数据目录中的 options.json、original.json 和访问权限。\n\n"+str(exc))
        return
    try:
        t.prepare_resident()
        if choice=="follow":
            # The gallery has already obtained consent. No implicit opt-in on
            # upgrade, background startup, navigation or a duplicate launch.
            options=t.prefs()
            t.write_json(t.DATA/"options.json",dict(options,scene_follow=True))
        sync.configure_log()
    except (OSError,ValueError,TypeError,RecursionError):
        messagebox.showerror(dialogs.PRODUCT,
            "无法安全读取入画设置或备份，已停止常驻同步。请检查数据目录权限、options.json 与 original.json。"
            "\n请不要删除原配色备份；仍可重新打开壁纸试映。")
        return
    try:
        C.windll.shcore.SetProcessDpiAwareness(1)
    except OSError:
        pass
    root=tk.Tk()
    root.report_callback_exception=lambda typ,val,tb:logging.error("UI callback error: %s",typ.__name__)
    root.withdraw()
    try:
        # Hold a version marker for the lifetime of the resident process.
        marker=k32.CreateEventW(None,False,False,RELEASE_MARKER)
        if not marker:
            raise C.WinError(C.get_last_error())
        win=Window(root,event)
        win.stop_event=stop_event()
        win.manage_event=k32.CreateEventW(None,False,False,FOLLOW_EVENT)
        if choice in ("follow","manage"):
            win.switch_page("auto")
        if "--background" not in sys.argv:
            root.deiconify()
        root.mainloop()
    except Exception:
        logging.exception("Main loop")
        raise

if __name__=="__main__":
    main()
