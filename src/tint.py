"""Click-through per-window colour wash, owned and painted only by LakeTone."""
import ctypes as c
from ctypes import wintypes as w
import logging
import os
import time
import psutil
import palette
import adapters
import overlay
import targets
from frames import handle_pid, SKIP

u=c.WinDLL("user32",use_last_error=True)
g=c.WinDLL("gdi32",use_last_error=True)
dwm=c.WinDLL("dwmapi")
k=c.WinDLL("kernel32")
P=c.c_void_p
L=c.c_ssize_t
U=c.c_size_t
I=c.c_int
D=w.DWORD
R=w.RECT
def api(lib,name,result,*args):
    f=getattr(lib,name)
    f.restype=result
    f.argtypes=args
    return f
enum_proc=c.WINFUNCTYPE(I,P,L)
wnd_proc=c.WINFUNCTYPE(L,P,I,U,L)
enum=api(u,"EnumWindows",I,enum_proc,L)
prev=api(u,"GetWindow",P,P,I)
position=api(u,"SetWindowPos",I,P,P,I,I,I,I,I)
visible=api(u,"IsWindowVisible",I,P)
minimized=api(u,"IsIconic",I,P)
maximized=api(u,"IsZoomed",I,P)
style=api(u,"GetWindowLongW",I,P,I)
get_class=api(u,"GetClassNameW",I,P,w.LPWSTR,I)
get_rect=api(u,"GetWindowRect",I,P,c.POINTER(R))
get_attr=api(dwm,"DwmGetWindowAttribute",L,P,D,P,D)
default=api(u,"DefWindowProcW",L,P,I,U,L)
get_module=api(k,"GetModuleHandleW",P,w.LPCWSTR)
register=api(u,"RegisterClassW",w.ATOM,P)
create=api(u,"CreateWindowExW",P,D,w.LPCWSTR,w.LPCWSTR,D,I,I,I,I,P,P,P,P)
close=api(u,"DestroyWindow",I,P)
monitor=api(u,"MonitorFromWindow",P,P,D)
get_info=api(u,"GetMonitorInfoW",I,P,P)
class Monitor(c.Structure):
    _fields_=[("size",D),("area",R),("work",R),("flags",D)]
class Class(c.Structure):
    _fields_=[("style",D),("proc",wnd_proc),("cbClsExtra",I),("cbWndExtra",I),
              ("instance",P),("icon",P),("cursor",P),("bg",P),
              ("menu",w.LPCWSTR),("name",w.LPCWSTR)]
_CLASS="LakeTone.Passive.Wash"
@wnd_proc
def dispatch(h,msg,wp,lp):
    if msg==0x84:
        return -1  # HTTRANSPARENT
    if msg==0x21:
        return 3   # MA_NOACTIVATE
    return default(h,msg,wp,lp)

def make():
    instance=get_module(None)
    cls=Class(proc=dispatch,instance=instance,name=_CLASS)
    if not register(c.byref(cls)) and c.get_last_error()!=1410:
        raise c.WinError(c.get_last_error())
    # WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
    h=create(0x080800A0,_CLASS,"",0x80000000,0,0,1,1,None,None,instance,None)
    if not h:
        raise c.WinError(c.get_last_error())
    return h

def bounds(h):
    if not visible(h) or minimized(h):
        return
    cloaked=D()
    if get_attr(h,14,c.byref(cloaked),4)==0 and cloaked.value:
        return
    r=R()
    if get_attr(h,9,c.byref(r),c.sizeof(r))!=0 and not get_rect(h,c.byref(r)):
        return
    width,height=r.right-r.left,r.bottom-r.top
    if width<235 or height<145:
        return
    zoomed=bool(maximized(h))
    mi=Monitor(size=c.sizeof(Monitor))
    if get_info(monitor(h,2),c.byref(mi)):
        m=mi.area
        # With Lume or an auto-hidden taskbar rcWork may equal rcMonitor.
        # A maximized Chromium frame in that work area is not an F11 window.
        covers=r.left<=m.left and r.top<=m.top and r.right>=m.right and r.bottom>=m.bottom
        if covers and not (zoomed and (style(h,-16)&0x00C00000)==0x00C00000):
            return
        if covers:
            return m.left,m.top,m.right-m.left,m.bottom-m.top
    return r.left,r.top,width,height

def settings(options,ident):
    override=options.get("window_options",{}).get(ident,{})
    mode=override.get("mode",options.get("tint_mode","ambient"))
    strength=override.get("strength",options.get("strength",targets.DEFAULT["strength"]))
    return (mode if mode in overlay.MODES else "ambient",
            max(3,min(24,int(strength))) if isinstance(strength,(float,int)) else 16)

class Layer:
    def __init__(self):
        self.h=make()
        self.geometry=None
        self.color=None
        self.mode="ambient"

    def dispose(self):
        if self.h:
            close(self.h)
            self.h=None

    def place(self,h,box,color,strength):
        corners=overlay.radius(h,bool(maximized(h)))
        paint_key=(color,box[2:],strength,self.mode,corners)
        if paint_key!=self.color:
            overlay.upload(self.h,box,color,self.mode,strength,corners)
        reference=prev(h,3)  # GW_HWNDPREV, never raise above unrelated windows
        already=reference==self.h
        top=bool(style(h,-20)&8)
        wrong_band=bool(style(self.h,-20)&8)!=top
        if wrong_band:
            if not position(self.h,-1 if top else -2,0,0,0,0,0x0213):
                raise c.WinError(c.get_last_error())
            reference=prev(h,3)
            already=reference==self.h
        if not already and (not reference or (style(reference,-20)&8 and not top)):
            reference=-1 if top else None
        if not already or self.geometry!=box or not visible(self.h) or wrong_band:
            if not position(self.h,reference,*box,0x0250|(4 if already else 0)):
                raise c.WinError(c.get_last_error())
        self.geometry=box
        self.color=paint_key

NATIVE={"windowsterminal.exe","windowsterminalpreview.exe","obs64.exe","obs32.exe",
        "mintty.exe","conhost.exe","openconsole.exe","clash-verge.exe",
        "microsoft.cmdpal.ui.exe","microsoft.commandpalette.exe"}
# A primary colour or a system accent alone does not style the client area.
PARTIAL={"chrome.exe":"chrome","antigravity.exe":"antigravity","flclash.exe":"flclash"}
DISPLAY={"chrome.exe":"Google Chrome","msedge.exe":"Microsoft Edge","qq.exe":"腾讯 QQ",
         "antigravity.exe":"Antigravity · 反重力","qqguild.exe":"QQ 频道","flclash.exe":"FlClash",
         "wechat.exe":"微信","weixin.exe":"微信","explorer.exe":"文件资源管理器"}
AVOID={"dwm.exe","textinputhost.exe","startmenuexperiencehost.exe","photos.exe",
       "microsoft.photos.exe","photoshop.exe","lightroom.exe","snippingtool.exe","mspaint.exe",
       "colorpicker.exe","powertoys.colorpickerui.exe","davinciresolve.exe","resolve.exe",
       "mpv.exe","vlc.exe","wmplayer.exe","microsoft.media.player.exe","mediaplayer.exe",
       "lumeshell.exe","wallpaper32.exe","wallpaper64.exe","screenclippinghost.exe",
       "gamebar.exe","shellexperiencehost.exe","sihost.exe","lockapp.exe","msedgewebview2.exe"}
BLOCKED_CLASSES={"#32770","WorkerW","Progman","Shell_TrayWnd","Shell_SecondaryTrayWnd","Windows.UI.Core.CoreWindow",
                 "XamlExplorerHostIslandWindow","NotifyIconOverflowWindow","TaskListThumbnailWnd",
                 "Windows.UI.Composition.DesktopWindowContentBridge",_CLASS}
def normalize(name):
    return "".join(ch for ch in name.lower().removesuffix(".exe") if ch.isalnum())

def appcolor(p,ident):
    q=adapters.tailored(p,ident)
    # Use the application's own hue. Mixing a pale accent and a muted
    # selection first used to produce a near-grey layer at low opacity.
    seed=adapters.Hct.from_int(0xff000000|int(q["light"]["accent"][1:],16))
    chroma=4 if seed.chroma<10 else min(82,seed.chroma*1.27)
    return (adapters.palette.color(seed,55,chroma,-5),
            adapters.palette.color(palette.hct(q["light"]["skill"]),34,chroma*.93,2))

def window_style(name,cls,flags,extended):
    if flags&0x40000000 or extended&(0x20|0x08000000) or cls in BLOCKED_CLASSES:
        return False
    # The classic Tencent panel is a layered, sometimes topmost WS_POPUP.
    # Limit the exception to the main panel and its sizeable chat windows.
    qq=name in ("qq.exe","tim.exe") and cls=="TXGuiFoundation"
    if qq:
        return bool(flags&0x40000 or (flags&0x80000000 and extended&0x100 and not extended&0x80))
    if extended&(0x80|0x08):
        return False
    if flags&(0xC00000|0x40000):
        return True
    # Self-drawn Electron, Qt and Flutter windows often only set APPWINDOW.
    return bool(extended&0x40000 or (flags&0x80000000 and
        (cls in ("Chrome_WidgetWin_1","FLUTTER_RUNNER_WIN32_WINDOW") or
         (cls.startswith("Qt") and cls.endswith("QWindowIcon")))))

def inspect_window(h):
    if not visible(h) or minimized(h):
        return
    extended=style(h,-20)
    if extended&(0x20|0x08000000):
        return
    flags=style(h,-16)
    if flags&0x40000000:
        return
    cls=c.create_unicode_buffer(200)
    get_class(h,cls,200)
    if cls.value in BLOCKED_CLASSES:
        return
    pid=handle_pid(h)
    if not pid or pid==os.getpid():
        return
    proc=psutil.Process(pid)
    name=proc.name().lower()
    if not window_style(name,cls.value,flags,extended):
        return
    if name in SKIP or name in AVOID or name in NATIVE or proc.username()!=psutil.Process().username():
        return
    if name=="explorer.exe" and cls.value not in ("CabinetWClass","ExploreWClass"):
        return
    if not bounds(h):
        return
    return pid,name

class Tint:
    """Called only by Tk's GUI thread. Keeps no title, contents or screenshot."""
    def __init__(self):
        self.tracked={}
        self.layers={}
        self.entries={"window/"+name:name for name in ("chrome.exe","msedge.exe","antigravity.exe","qq.exe")}
        self.colors={}
        self.key=None
        self.next_scan=0
        self.counts={}
        self.moving=set()
        self.event_driven=False
        self.issues=set()
        self.failures={}
        self.retry={}
        self.classes={}
        self.blocked=False

    def reset(self):
        for layer in self.layers.values():
            layer.dispose()
        self.layers.clear()
        self.tracked.clear()
        self.classes.clear()
        self.next_scan=0
        self.counts={}
        self.failures={}
        self.retry.clear()

    def scan(self):
        found={}
        @enum_proc
        def visit(h,_):
            try:
                old=self.tracked.get(h)
                if old and handle_pid(h)==old[0] and visible(h) and not minimized(h):
                    found[h]=old
                else:
                    data=inspect_window(h)
                    if data:
                        found[h]=data
            except (OSError,psutil.Error,ValueError):
                pass
            return True
        enum(visit,0)
        self.tracked=found
        self.retry={h:r for h,r in self.retry.items() if h in found and r[0]==found[h][0]}
        classes={}
        for h in found:
            cls=c.create_unicode_buffer(200)
            get_class(h,cls,200)
            classes[h]=cls.value
        self.classes=classes

    def step(self,p,options,discovered):
        self.blocked=targets.high_contrast()
        if not p or options.get("paused") or self.blocked:
            self.reset()
            return

        signature=palette.signature(p)
        if self.key!=signature:
            self.colors.clear()
            self.key=signature
        now=time.monotonic()
        if now>=self.next_scan:
            self.scan()
            self.next_scan=now+(8 if self.event_driven else 1.8)
        ids=set(options.get("excluded",[]))
        matched={normalize(e["name"]) for e in discovered.values()
                 if e["kind"]=="editor" and e.get("status")=="已同步"}
        active=set()
        counts={}
        failures={}
        for h,(pid,name) in list(self.tracked.items()):
            if handle_pid(h)!=pid:
                continue
            if h in self.classes and not window_style(name,self.classes[h],style(h,-16),style(h,-20)):
                continue
            box=bounds(h)
            if not box or (name not in PARTIAL and normalize(name) in matched):
                continue
            ident="window/"+name
            if ident not in self.colors:
                self.colors[ident]=appcolor(p,ident)
            self.entries[ident]=name
            counts.setdefault(ident,0)
            mode,strength=settings(options,ident)
            if h in self.moving or mode=="frame_only" or ident in ids or not options.get("tint",True) or not options.get(PARTIAL.get(name),True):
                self.retry.pop(h,None)
                continue
            blocked=self.retry.get(h)
            if blocked and blocked[0]==pid and now<blocked[1]:
                failures[ident]=blocked[2]
                continue
            self.retry.pop(h,None)
            if h not in self.layers and len(self.layers)>=32:
                failures[ident]="达到 32 个窗口上限"
                continue
            try:
                if h not in self.layers:
                    self.layers[h]=Layer()
                layer=self.layers[h]
                layer.mode=mode
                layer.place(h,box,self.colors[ident],strength)
                if not visible(layer.h) or prev(h,3)!=layer.h:
                    failures[ident]="窗口层级变化，正在重试"
                    continue
                active.add(h)
                counts[ident]+=1
            except OSError as exc:
                code=getattr(exc,"winerror",None) or exc.errno
                denied=code==5 or isinstance(exc,PermissionError)
                reason="权限受限，未叠色" if denied else "暂时无法叠色，正在重试"
                failures[ident]=reason
                # Avoid creating/destroying an HWND on every frame for restricted windows.
                self.retry[h]=(pid,now+(30 if denied else 2),reason)
                if (name,code) not in self.issues:
                    logging.warning("Window tint unavailable: %s (%s)",name,code)
                    self.issues.add((name,code))
        for h in set(self.layers)-active:
            self.layers.pop(h).dispose()
        self.counts=counts
        self.failures=failures
