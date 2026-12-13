"""Click-through per-window colour wash, owned and painted only by Inhue."""
import ctypes as c
from ctypes import wintypes as w
from hashlib import sha256
import logging
import os
import time
import psutil
import palette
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
foreground=api(u,"GetForegroundWindow",P)
shell_window=api(u,"GetShellWindow",P)
get_affinity=api(u,"GetWindowDisplayAffinity",I,P,c.POINTER(D))
class Monitor(c.Structure):
    _fields_=[("size",D),("area",R),("work",R),("flags",D)]
class Class(c.Structure):
    _fields_=[("style",D),("proc",wnd_proc),("cbClsExtra",I),("cbWndExtra",I),
              ("instance",P),("icon",P),("cursor",P),("bg",P),
              ("menu",w.LPCWSTR),("name",w.LPCWSTR)]
_CLASS=overlay.WINDOW_CLASS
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

    def place(self,h,box,color,strength,scene_image=None):
        corners=overlay.radius(h,bool(maximized(h)))
        paint_key=(color,box[2:],strength,self.mode,corners)
        if paint_key!=self.color:
            if scene_image is None:
                overlay.upload(self.h,box,color,self.mode,strength,corners)
            else:
                overlay.upload_scene_overlay(self.h,box,scene_image,self.mode,strength,corners)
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
    """Keep the sky hue, restrain bright skies and fade into the shared soft accent."""
    d=p[p["mode"]]
    end=d["accent_soft"]
    sky=palette.hct(p.get("atmosphere",{}).get("top_glow",end))
    tone=sky.tone*.65+palette.hct(end).tone*.35
    return palette.color(sky,tone,min(sky.chroma,16)),end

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
    if not get_class(h,cls,200) or cls.value in BLOCKED_CLASSES:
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

def frame_asset(p):
    """Only accept the generated, content-addressed Terminal PNG for this theme."""
    import scene
    from PIL import Image
    size = (1440,900)
    inputs = {k:p.get(k) for k in ("seed","secondary","mode","style","scene","dark","light")}
    key = scene._digest([scene._VERSION,inputs,size,"terminal"])
    path = (targets.DATA/"scenes"/f"inhue-{key}.png").absolute()
    if (not p.get("scene") or str(path) != p.get("scene_asset") or targets.linked(path)
            or not path.is_file() or path.stat().st_size > 8_000_000):
        raise ValueError("场景图片未就绪")
    try:
        with Image.open(path,formats=["PNG"]) as image:
            if (image.mode != "RGB" or image.size != size or image.info.get("recipe") != key
                    or sha256(image.tobytes()).hexdigest() != image.info.get("pixels")):
                raise ValueError("场景图片校验失败")
            return image.copy()
    except Image.DecompressionBombError as exc:
        raise ValueError("场景图片超出尺寸限制") from exc


def clear_desktop(h,box,outer,own):
    """Fail closed unless the exterior bands are free of all other windows.

    Return a desktop anchor, *not* the foreground window: the passive
    matte belongs at desktop depth, below neighbouring apps. Never raise
    this layer to the foreground if the shell cannot be identified.
    """
    shell = shell_window()
    shell_pid = shell and handle_pid(shell)
    if not shell_pid:
        return None
    x,y,w,hgt = box
    a,b,ow,oh = outer
    desktop = []
    safe = [True]
    @enum_proc
    def visit(other,_):
        try:
            if other in (h,own) or not visible(other) or minimized(other):
                return True
            hidden = D()
            if get_attr(other,14,c.byref(hidden),4)==0 and hidden.value:
                return True
            r = R()
            if not get_rect(other,c.byref(r)):
                safe[0] = False
                return False
            if (r.right <= r.left or r.bottom <= r.top or r.right <= a or r.left >= a+ow
                    or r.bottom <= b or r.top >= b+oh):
                return True
            if handle_pid(other)==shell_pid:
                cls = c.create_unicode_buffer(160)
                get_class(other,cls,160)
                if cls.value in ("Progman","WorkerW"):
                    if r.left <= a and r.top <= b and r.right >= a+ow and r.bottom >= b+oh:
                        desktop.append(other)
                    return True
            if r.left >= x and r.top >= y and r.right <= x+w and r.bottom <= y+hgt:
                return True  # No intersection with any visible band.
        except (OSError,ValueError):
            pass
        safe[0] = False
        return False
    if not enum(visit,0) or not safe[0] or not desktop:
        return None
    return desktop[0]


def frame_plan(h,pid,name,box,strength,own=None):
    """Only normal foreground windows have a candidate exterior frame.

    No content capture, window titles, new hooks, target style changes,
    focus changes or topmost placement. Unverifiable protection, geometry
    or z-order means no frame, not a fallback wash on the client.
    """
    if foreground()!=h:
        return None,"切到前台后检查外框"
    if maximized(h):
        return None,"最大化时隐藏外框"
    flags,ext = style(h,-16),style(h,-20)
    if (name in SKIP or name in AVOID or name in NATIVE or prev(h,4)
            or flags & (0x80000000|0x40000000|0x08000000)
            or flags & 0x00C00000 != 0x00C00000
            or ext & (0x08|0x80|0x20|0x08000000|0x200000)
            or inspect_window(h)!=(pid,name)):
        return None,"仅支持普通主窗口"
    affinity,cloaked = D(),D()
    if (not get_affinity(h,c.byref(affinity)) or affinity.value or
            get_attr(h,14,c.byref(cloaked),4)!=0 or cloaked.value):
        return None,"窗口受保护或状态未知"
    r = R()
    if (get_attr(h,9,c.byref(r),c.sizeof(r))!=0 or
            (r.left,r.top,r.right-r.left,r.bottom-r.top)!=box):
        return None,"窗口边界待确认"
    mi = Monitor(size=c.sizeof(Monitor))
    screen = monitor(h,0)
    if not screen or not get_info(screen,c.byref(mi)):
        return None,"显示区域待确认"
    pad = min(40,max(5,round(strength*(overlay.dpi(h) or 96)/96)))
    x,y,w,hgt = box
    outer = x-pad,y-2*pad,w+2*pad,hgt+3*pad
    workspace = mi.work
    if (x-pad < workspace.left or x+w+pad > workspace.right or
            y-2*pad < workspace.top or y+hgt+pad > workspace.bottom or
            outer[2]*outer[3] > 10_000_000):
        return None,"窗口周边空间不足"
    desktop = clear_desktop(h,box,outer,own)
    if not desktop:
        return None,"周边有遮挡或桌面不可确认"
    return (outer,pad,desktop),""


class Matte(Layer):
    """Upload hidden, validate again, then insert immediately above desktop."""
    def place_at_desktop(self,h,plan):
        outer,_,desktop = plan
        anchor = prev(desktop,3)
        if foreground()!=h or not anchor or style(anchor,-20)&8:
            return False
        if anchor!=self.h:
            # SWP_NOOWNERZORDER | SWP_SHOWWINDOW | SWP_NOACTIVATE
            if not position(self.h,anchor,*outer,0x0250):
                raise c.WinError(c.get_last_error())
        return (foreground()==h and visible(self.h) and not style(self.h,-20)&8
                and prev(desktop,3)==self.h)


class Tint:
    """Called only by Tk's GUI thread. Keeps no title, contents or screenshot."""
    def __init__(self):
        self.tracked={}
        self.layers={}
        self.entries={"window/"+name:name for name in ("chrome.exe","msedge.exe","antigravity.exe","qq.exe")}
        self.colors=None
        self.key=None
        self.next_scan=0
        self.counts={}
        self.framed={}
        self.reasons={}
        self.moving=set()
        self.event_driven=False
        self.issues=set()
        self.failures={}
        self.retry={}
        self.classes={}
        self.blocked=False
        self.asset_key=self.asset_image=None

    def reset(self):
        self.asset_key=self.asset_image=None
        for layer in self.layers.values():
            layer.dispose()
        self.layers.clear()
        self.tracked.clear()
        self.classes.clear()
        self.next_scan=0
        self.counts={}
        self.framed={}
        self.reasons={}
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

    def place_frame(self,h,pid,name,box,p,strength):
        layer=self.layers.get(h)
        plan,reason=frame_plan(h,pid,name,box,strength,layer.h if layer else None)
        if not plan:
            return reason
        outer,pad,desktop=plan
        key=(p.get("scene_asset"),outer,pad,desktop,pid)
        if layer is None or not isinstance(layer,Matte) or layer.color!=key:
            if layer:
                self.layers.pop(h).dispose()
            asset=frame_asset(p)
            layer=self.layers[h]=Matte()
            layer.mode="scene"
            overlay.upload_scene(layer.h,outer,asset,pad)
            layer.color=key
            # Decoding and uploading can outlast a focus, position or monitor change.
            check,reason=frame_plan(h,pid,name,box,strength,layer.h)
            if check!=plan:
                return reason or "显示区域变化，待重试"
        if not layer.place_at_desktop(h,plan):
            return "桌面层级变化，待重试"
        return ""

    def step(self,p,options,discovered):
        self.blocked=targets.high_contrast()
        if not p or options.get("paused") or self.blocked:
            self.reset()
            return

        signature=palette.signature(p)
        if self.key!=signature:
            self.colors=appcolor(p,None)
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
        reasons={}
        framed={}
        asset_key=None
        for h,layer in list(self.layers.items()):
            if isinstance(layer,Matte) and (h!=foreground() or self.moving):
                self.layers.pop(h).dispose()
        for h,(pid,name) in list(self.tracked.items()):
            if name in SKIP or name in AVOID or handle_pid(h)!=pid:
                continue
            if h in self.classes and not window_style(name,self.classes[h],style(h,-16),style(h,-20)):
                continue
            ident="window/"+name
            mode,strength=settings(options,ident)
            scene_mode=mode=="scene"
            box=bounds(h)
            if not box:
                if scene_mode and h==foreground():
                    reasons[ident]="全屏、隐藏或窗口过小"
                continue
            if not scene_mode and name not in PARTIAL and normalize(name) in matched:
                continue
            self.entries[ident]=name
            counts.setdefault(ident,0)
            if (h in self.moving or mode=="frame_only" or ident in ids or not options.get("tint",True)
                    or (not scene_mode and not options.get(PARTIAL.get(name),True))):
                self.retry.pop(h,None)
                continue
            if scene_mode and options.get("tint") is not True:
                continue
            if scene_mode and (self.moving or h!=foreground()):
                reasons.setdefault(ident,"移动时隐藏外框" if self.moving else "切到前台后检查外框")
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
                if scene_mode:
                    reason=self.place_frame(h,pid,name,box,p,strength)
                    if reason:
                        reasons[ident]=reason
                    else:
                        framed[ident]=1
                        counts[ident]+=1
                        active.add(h)
                    continue
                if isinstance(self.layers.get(h),Matte):
                    self.layers.pop(h).dispose()
                if h not in self.layers:
                    self.layers[h]=Layer()
                layer=self.layers[h]
                layer.mode=mode
                if mode in ("scene_ambient","scene_wash"):
                    if asset_key is None:
                        path=p.get("scene_asset")
                        if not path:
                            raise ValueError("场景图片未就绪")
                        key=(path,os.stat(path).st_mtime_ns)
                        if key!=self.asset_key:
                            self.asset_image=frame_asset(p)
                            self.asset_key=key
                        asset_key=key
                    layer.place(h,box,asset_key,strength,self.asset_image)
                else:
                    layer.place(h,box,self.colors,strength)
                if not visible(layer.h) or prev(h,3)!=layer.h:
                    failures[ident]="窗口层级变化，正在重试"
                    continue
                active.add(h)
                counts[ident]+=1
            except (OSError,ValueError,psutil.Error) as exc:
                code=getattr(exc,"winerror",None) or getattr(exc,"errno",None)
                denied=code==5 or isinstance(exc,PermissionError)
                reason="权限受限，未叠色" if denied else "暂时无法叠色，正在重试"
                if scene_mode:
                    reason="无法显示场景外框，稍后重试"
                failures[ident]=reason
                # Avoid creating/destroying an HWND on every frame for restricted windows.
                self.retry[h]=(pid,now+(30 if denied else 2),reason)
                if (name,code) not in self.issues:
                    logging.warning("Window tint unavailable: %s (%s)",name,code)
                    self.issues.add((name,code))
        for h in set(self.layers)-active:
            self.layers.pop(h).dispose()
        self.counts=counts
        self.framed=framed
        self.reasons={key:value for key,value in reasons.items() if key not in framed}
        self.failures=failures
