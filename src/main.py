"""LakeTone · 随景. Windows tray controller."""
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
import targets as t
import palette
import adapters
import tint
import events
import overlay
import dialogs

k32=C.WinDLL("kernel32",use_last_error=True)
k32.CreateEventW.argtypes=[C.c_void_p,W.BOOL,W.BOOL,W.LPCWSTR]
k32.CreateEventW.restype=W.HANDLE
k32.SetEvent.argtypes=[W.HANDLE]
k32.WaitForSingleObject.argtypes=[W.HANDLE,W.DWORD]

def instance():
    event=k32.CreateEventW(None,False,False,r"Local\LakeTone.v1.Show")
    if not event:
        raise C.WinError(C.get_last_error())
    if C.get_last_error()==183:
        if "--background" not in sys.argv:
            k32.SetEvent(event)
        return None
    return event

def stop_event():
    event=k32.CreateEventW(None,False,False,r"Local\LakeTone.v2.Stop")
    if not event:
        raise C.WinError(C.get_last_error())
    return event

def icon_image(accent="#A5C1FF",base="#0D1424"):
    im=Image.new("RGBA",(256,256),(0,0,0,0))
    d=ImageDraw.Draw(im)
    d.rounded_rectangle((3,3,252,252),57,fill=base)
    d.ellipse((55,46,201,192),fill=accent)
    d.polygon([(30,149),(107,91),(139,126),(170,106),(220,148),(220,212),(30,212)],fill=base)
    for y,left,right in [(151,39,217),(174,63,188),(197,95,159)]:
        d.rounded_rectangle((left,y,right,y+10),5,fill=accent)
    return im.resize((128,128),Image.Resampling.LANCZOS)

DEFAULT_COLORS={"surface":"#0D1424","ink":"#EAEDFE","accent":"#A5C1FF",
                "panel":"#172035","secondary":"#B1B8D0","selection":"#2E487B","removed":"#FFA2AE"}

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
        self.compare_until=0
        self.compare_seconds=0
        self.state=dict(self.worker.state,options=self.worker.options.copy(),startup=sync.autostart())
        root.title("随景  ·  LakeTone")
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
        self.art_key=self.mark_key=self.colors_key=None
        x=(root.winfo_screenwidth()-self.n(self.width))//2
        y=max(18,(root.winfo_screenheight()-self.n(self.height))//2-32)
        root.geometry(f"{self.n(self.width)}x{self.n(self.height)}+{x}+{y}")
        self.canvas=tk.Canvas(root,highlightthickness=0,bg=DEFAULT_COLORS["surface"],takefocus=0)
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
        self.logo=ImageTk.PhotoImage(icon_image())
        root.iconphoto(True,self.logo)
        self.tray=pystray.Icon("LakeTone",icon_image(),"随景 · 正在读取壁纸",Menu(
            Item("打开随景",lambda:self.jobs.put("show"),default=True),
            Item("自动适配",lambda:self.jobs.put("auto")),
            Item(lambda item:"关闭窗口叠色" if self.state["options"].get("tint",True) else "开启窗口叠色",
                 lambda:self.jobs.put("tint")),
            Item("立即同步",lambda:self.jobs.put("refresh")),
            Item(lambda item:"继续同步" if self.state["options"]["paused"] else "暂停同步",
                 lambda:self.jobs.put("pause")),
            Menu.SEPARATOR,
            Item("打开配色文件夹",lambda:self.jobs.put("data")),
            Item("恢复原配色…",lambda:self.jobs.put("restore")),
            Item("退出随景",lambda:self.jobs.put("quit"))))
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
        old=(self.wash.counts,self.wash.blocked,self.wash.failures,self.compare_seconds)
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
                old!=(self.wash.counts,self.wash.blocked,self.wash.failures,self.compare_seconds)):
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
                messagebox.showinfo("随景","请先同步一次以生成浏览器主题。",parent=self.root)
        elif job=="data":
            os.startfile(t.DATA)
        elif job=="auto":
            self.act("show")
            self.switch_page("auto")
        elif job=="tint":
            self.command("option",("tint",not self.state["options"].get("tint",True)))
        elif job=="restore":
            self.act("show")
            if not self.busy and messagebox.askokcancel("恢复原配色",
                "恢复随景接管前的颜色，同时暂停同步并取消登录启动。\n其他设置保持不变。",parent=self.root):
                self.command("restore")
        elif job=="pause":
            self.command("option",("paused",not self.state["options"]["paused"]))
        elif job=="refresh":
            if self.state["options"]["paused"]:
                self.command("option",("paused",False))
            else:
                self.command("refresh")

    def poll(self):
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
            self.state=result
            self.layer_deadline=0
            self.wash.next_scan=0
            if result["options"]["paused"] or not result["options"].get("tint",True):
                self.wash.reset()
            self.busy=False
            self.ready=True
            p=result.get("palette")
            if p:
                self.tray.icon=icon_image(p["dark"]["accent"],p["dark"]["surface"])
                label="已暂停" if result["options"]["paused"] else p["windows"][3]
                self.tray.title=f'随景 · {result["title"][:32]} · {label}'
            self.tray.update_menu()
            self.render()
        self.root.after(170 if self.root.winfo_viewable() else 650,self.poll)

    def box(self,x,y,w,h,r,c):
        n=self.n
        if r==0:
            self.canvas.create_rectangle(n(x),n(y),n(x+w),n(y+h),fill=c,outline="")
            return
        points=(x+r,y,x+w-r,y,x+w,y,x+w,y+r,x+w,y+h-r,x+w,y+h,x+w-r,y+h,
                x+r,y+h,x,y+h,x,y+h-r,x,y+r,x,y)
        self.canvas.create_polygon(*map(n,points),smooth=True,splinesteps=20,fill=c,outline="")

    def txt(self,x,y,s,px,color,b=False,anchor="w",latin=False):
        family="Segoe UI" if latin else "Microsoft YaHei UI"
        self.canvas.create_text(self.n(x),self.n(y),text=s,anchor=anchor,fill=color,
                                font=(family,-self.n(px),"bold" if b else "normal"))

    def hit(self,x,y,w,h,fn):
        self.areas.append((x,y,w,h,fn))

    def button(self,x,y,w,h,label,fn,solid=False):
        d=self.d
        self.box(x,y,w,h,10,d["accent"] if solid else d["panel"])
        self.txt(x+w/2,y+h/2,label,13,d["surface"] if solid else d["ink"],True,"center")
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
            self.txt(x,y+12,sub,11.5,d["removed"] if failed else d["secondary"])
        self.box(x+w-38,y-11,38,22,11,d["accent"] if value else d["secondary"])
        self.box(x+w-(19 if value else 35),y-8,16,16,8,d["surface"] if value else d["panel"])
        self.hit(x-3,y-19,w+6,38,fn)

    def switch_page(self,page="settings"):
        self.settings=page=="settings"
        self.automatic=page=="auto"
        self.idx=-1
        self.canvas.yview_moveto(0)
        self.render()

    def exclusions(self,key):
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

    def segmented(self,left,top,width,key,labels,default):
        selected=self.state["options"].get(key,default)
        w=(width-4*(len(labels)-1))/len(labels)
        d=self.d
        for i,(value,label) in enumerate(labels.items()):
            x=left+i*(w+4)
            chosen=selected==value
            self.box(x,top,w,33,9,d["selection"] if chosen else d["panel"])
            self.txt(x+w/2,top+16.5,label,12.5,d["ink"] if chosen else d["secondary"],chosen,"center")
            self.hit(x,top,w,33,lambda v=value:self.command("option",(key,v)))

    def chips(self,x,y,colors):
        n=self.n
        for j,color in enumerate(colors):
            a=x+15*j
            self.canvas.create_oval(n(a),n(y-5),n(a+10),n(y+5),fill=color,
                                    outline=self.d["secondary"],width=1)

    def detected_rows(self):
        rows=[]
        for key,entry in self.state.get("discovered",{}).items():
            kind={"editor":"编辑器主题","terminal":"终端色表","color":"自定义配色","plugin":"本地主题"}[entry["kind"]]
            status=entry["status"]
            if status=="已同步":
                status="实时生效" if entry.get("live",entry["kind"]!="color") else "已写入配置"
            rows.append((key,entry["name"],kind+" · "+status))
        disabled=set(self.state["options"].get("excluded",[]))
        windows=dict(self.wash.entries)
        for k in disabled:
            if k.startswith("window/"):
                windows[k]=k[7:]
        for key,name in windows.items():
            count=self.wash.counts.get(key,0)
            opts=self.state["options"]
            linked=tint.PARTIAL.get(name)
            problem=self.wash.failures.get(key)
            mode,strength=tint.settings(opts,key)
            state=("已排除" if key in disabled else
                   "已暂停" if opts["paused"] else
                   "高对比度模式，暂停叠色" if self.wash.blocked else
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
        ink,soft=d["ink"],d["secondary"]
        o=self.state["options"]
        disabled=set(o.get("excluded",[]))
        self.txt(left,top+27,"新应用自动适配",16,ink,True)
        self.toggle(left,top+74,span,"识别兼容主题",o.get("discover",True),
                    lambda:self.command("option",("discover",not o.get("discover",True))),
                    "编辑器、终端和命令面板")
        self.toggle(left,top+128,span,"壁纸渐变叠色",o.get("tint",True),
                    lambda:self.act("tint"),"关闭可对比原色，保留原生主题")
        self.txt(left,top+176,"叠色强度",13,ink,True)
        bw=(span-16)/3
        for i,(strength,label) in enumerate([(6,"柔和"),(10,"标准"),(16,"浓郁")]):
            x=left+i*(bw+8)
            self.box(x,top+196,bw,38,9,d["selection"] if o.get("strength",t.DEFAULT["strength"])==strength else d["surface"])
            self.txt(x+bw/2,top+215,f"{label} {strength}%",12,ink,True,"center")
            self.hit(x,top+196,bw,38,lambda v=strength:self.command("option",("strength",v)))
        if o.get("tint",True) and not o["paused"] and not self.wash.blocked:
            label=f"恢复叠色  ·  {self.compare_seconds} 秒" if self.compare_seconds else "隐藏叠色 5 秒，查看原色"
            self.button(left,top+249,span,36,label,self.compare,True)
        else:
            self.txt(left,top+267,"叠色暂停时仍保留应用自身的主题。",12.5,soft)
        self.txt(left,top+306,"点「调整」可单独设置窗口模式和强度。",12.5,soft)
        x=x2+20
        self.txt(x,top2+27,"应用与实时状态",16,ink,True)
        self.txt(x+span,top2+27,str(len(rows))+" 项",13,soft,True,"e")
        if not rows:
            self.txt(x,top2+77,"正在等待兼容配置或新的桌面窗口",13,soft)
        for i,(key,name,desc) in enumerate(rows):
            is_window=key.startswith("window/")
            y=top2+74+i*50
            failed=((key in self.wash.failures and key not in disabled and not self.compare_seconds)
                    or any(x in desc for x in ("失败","跳过","未覆盖","保留")))
            width=span-55 if is_window else span
            title=self.fit(name,width-96,13.5,True)
            info=self.fit(desc,width-49,11.5)
            if is_window:
                self.box(x+span-44,y-14,44,28,8,d["surface"])
                self.txt(x+span-22,y,"调整",12,d["accent"],True,"center")
                self.hit(x+span-44,y-14,44,28,lambda k=key,v=name:dialogs.override(self,k,v))
            if self.state.get("palette"):
                p=self.state["palette"]
                if self.colors_key is not p:
                    self.colors_key=p
                    self.swatches={}
                if key not in self.swatches:
                    ident="auto/"+key if key.startswith("plugin/") else key
                    self.swatches[key]=adapters.tailored(p,ident)[p["mode"]]
                q=self.swatches[key]
                self.chips(x+width-83,y-6,(q["accent"],q["surface"]))
            self.toggle(x,y,width,title,key not in disabled,
                        lambda k=key:self.exclusions(k),info,failed)

    def fit(self,text,width,px,bold=False):
        # Limit by rendered width, including wide characters in app and vault names.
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
        ink,soft,accent=d["ink"],d["secondary"],d["accent"]
        c.config(bg=d["surface"])
        vw,vh=self.viewport
        height=vh/self.scale
        # Reserve the scroll gutter only when the content exceeds the viewport.
        # Decide the column count before reserving it to avoid feedback at the breakpoint.
        narrow=vw/self.scale<750
        gap=14 if narrow else 18
        head=68 if narrow else 72
        foot=99 if narrow else 77
        extra=128 if narrow else 0
        controls=88 if narrow else 45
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
        logo_key=(accent,d["surface"],self.n(38))
        if logo_key!=self.mark_key:
            self.mark=ImageTk.PhotoImage(icon_image(accent,d["surface"]).resize((self.n(38),self.n(38)),Image.Resampling.LANCZOS))
            self.mark_key=logo_key
        c.create_image(self.n(margin-5),self.n(13),image=self.mark,anchor="nw")
        self.txt(margin+40,31,"随景",19,ink,True)
        if inner>=510:
            self.txt(margin+90,33,"LakeTone",14,soft,True,latin=True)
        paused=o["paused"]
        status=s.get("status",{})
        failed=(any(v.startswith("失败") for v in status.values()) or s.get("error")
                or any(v["status"].startswith("失败") for v in s.get("discovered",{}).values()))
        dot=d["removed"] if failed else (soft if paused else d.get("added",accent))
        label="正在同步" if self.busy or not self.ready else ("需检查" if failed else ("已暂停" if paused else "跟随壁纸"))
        if inner>=602:
            self.box(right-405,28,8,8,4,dot)
            self.txt(right-389,31,label,13,soft,True)
        else:
            self.box(margin+86,28,8,8,4,dot)
        bw=74 if inner<455 else 89
        self.button(right-3*bw-16,14,bw,35,"应用列表" if self.automatic else "自动适配",
                    lambda:self.switch_page("home" if self.automatic else "auto"))
        self.button(right-2*bw-8,14,bw,35,"应用列表" if self.settings else "偏好设置",
                    lambda:self.switch_page("home" if self.settings else "settings"))
        self.button(right-bw,14,bw,35,"继续同步" if paused else "暂停同步",lambda:self.act("pause"))
        self.box(margin,head,col,hero,16,d["panel"])
        left=margin+20
        span=col-40
        source="采样不可用 · 已回退" if s.get("sample_fallback") else s.get("source","Windows").upper()
        self.txt(left,head+hero*.19,source,12,accent,True)
        title=s.get("title","正在读取壁纸")
        self.txt(left,head+hero*.44,self.fit(title,span,22,True),22,ink,True)
        if p:
            mood=palette.MODES.get(p["mode"],"深湖")
            if o.get("mode")=="auto":
                mood="自动 · "+mood
            self.txt(left+span,head+hero*.19,mood,12,soft,True,"e")
            colors=p.get("candidates",[p["seed"],p["windows"][3],p["windows"][1],p["windows"][5]])
            cy=head+hero*.76
            n=self.n
            for i,color in enumerate(colors):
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
            try:
                self.preview(Path(s["path"]),x2,image_y,col,image_h)
            except (OSError,ValueError,Image.DecompressionBombError,KeyError):
                self.txt(x2+col/2,image_y+image_h/2,"预览暂不可用",14,soft,False,"center")
        switches=head+hero+extra+12
        self.segmented(margin,switches,col,"style",palette.STYLES,"balanced")
        self.segmented(x2,switches+(44 if narrow else 0),col,"tint_mode",overlay.MODES,"ambient")
        def change(key):
            return lambda:self.command("option",(key,not o[key]))
        self.box(margin,top,col,panel,16,d["panel"])
        self.box(x2,top2,col,panel+overflow,16,d["panel"])
        if self.automatic:
            self.auto_panel(rows,left,x2,top,top2,span,panel)
        elif not self.settings:
            if p and (self.colors_key is not p or "windows" not in self.swatches):
                self.swatches={key:adapters.tailored(p,key)[p["mode"]] for key in adapters.LABELS}
                self.colors_key=p
            for i,(key,(title,desc)) in enumerate(adapters.LABELS.items()):
                x=left if i<7 else x2+20
                y=(top if i<7 else top2)+7.5+row*(i%7+.5)
                st=status.get(key,"")
                error=st.startswith(("失败","跳过","保留","已有"))
                plugin=adapters.REGISTRY.get(key)
                tag="实时生效" if not plugin or plugin.live_reload else "重开生效"
                if key=="office":
                    tag="手动选择"
                if key=="chrome":
                    tag="叠色生效" if self.wash.counts.get("window/chrome.exe") else "系统联动"
                if not o[key]:
                    desc="已关闭"
                elif error or st.startswith(("等待","重开","未找到","未安装")):
                    desc=st
                else:
                    desc=tag+" · "+desc
                if p:
                    q=self.swatches[key]
                    self.chips(x+span-82,y-6,(q["accent"],q["surface"]))
                self.toggle(x,y,span,self.fit(title,span-92,13.5,True),o[key],change(key),self.fit(desc,span-48,11.5),error)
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
                        "深湖用深色，晨雾用浅色")
            self.toggle(left,py(312),span,"登录时启动",s["startup"],lambda:self.command("startup",not s["startup"]))
            rx=x2+20
            self.txt(rx,py(28)+top2-top,"浏览器与配色文件",16,ink,True)
            groups=s.get("browsers",{})
            summary="     ".join(f"{name} × {len(items)}" for name,items in groups.items())
            self.txt(rx,py(66)+top2-top,summary or "尚未识别到浏览器配置",13,soft)
            self.button(rx,py(91)+top2-top,span,36,"主题目录与加载说明",lambda:dialogs.browser(self),True)
            self.button(rx,py(142)+top2-top,span,36,"打开 Chromium 主题目录",lambda:self.act("chromium"))
            for i,line in enumerate(("浏览器主题需要手动加载。","自动适配页可以单独关闭窗口着色。","配色文件含 Base16、CSS 和 JSON。","关闭主窗口后，随景会保留在托盘。")):
                self.txt(rx,py(215+i*33)+top2-top,line,12.5,soft)
        info=self.notice or s.get("error") or ("部分应用未同步，请检查设置文件" if failed else
              ("已暂停，继续后应用新偏好" if paused else "上次同步  "+s.get("time","—")+"    ·    点圆点换主色"))
        self.txt(margin+1,page-(76 if narrow else 38),info[:26],12.5,d["removed"] if failed else soft)
        by=page-58
        self.button(right-328,by,100,40,"配色文件",lambda:self.act("data"))
        self.button(right-218,by,108,40,"恢复原配色",lambda:self.act("restore"))
        self.button(right-100,by,100,40,"继续同步" if paused else "立即同步",lambda:self.act("refresh"),True)
        if 0<=self.idx<len(self.areas):
            x,y,w,h,_=self.areas[self.idx]
            c.create_rectangle(self.n(x-1),self.n(y-1),self.n(x+w+1),self.n(y+h+1),outline=accent,width=2)

def smoke():
    """Offline build verification. Never enter the resident lifecycle or use live preferences."""
    import tempfile
    import discover
    import desktop_sample
    with tempfile.TemporaryDirectory() as tmp:
        t.DATA=Path(tmp)
        p=palette.palette(Image.new("RGB",(48,48),"#317AAC"))
        t.export(p)
        if not (t.DATA/"tokens.json").is_file() or len(adapters.REGISTRY)<19:
            raise RuntimeError("incomplete bundle")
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
    if "--self-test" in sys.argv:
        smoke()
        return
    if "--quit" in sys.argv:
        k32.SetEvent(stop_event())
        return
    event=instance()
    if not event:
        return
    sync.configure_log()
    try:
        C.windll.shcore.SetProcessDpiAwareness(1)
    except OSError:
        pass
    root=tk.Tk()
    root.report_callback_exception=lambda typ,val,tb:logging.error("UI callback error: %s",typ.__name__)
    root.withdraw()
    try:
        win=Window(root,event)
        win.stop_event=stop_event()
        if "--background" not in sys.argv:
            root.deiconify()
        root.mainloop()
    except Exception:
        logging.exception("Main loop")
        raise

if __name__=="__main__":
    main()
