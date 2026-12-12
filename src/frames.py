"""Windows 11 non-client colours. No hooks, process injection, or window text."""
import ctypes as c
from ctypes import wintypes as w
import os
import psutil
import palette
from adapters import colorref, tailored
import targets as t

u32=c.windll.user32
dwm=c.windll.dwmapi
callback=c.WINFUNCTYPE(w.BOOL,w.HWND,w.LPARAM)
u32.EnumWindows.argtypes=[callback,w.LPARAM]
u32.GetWindowThreadProcessId.argtypes=[w.HWND,c.POINTER(w.DWORD)]
u32.IsWindowVisible.argtypes=[w.HWND]
u32.GetWindowLongW.argtypes=[w.HWND,c.c_int]
u32.GetClassNameW.argtypes=[w.HWND,w.LPWSTR,c.c_int]
dwm.DwmSetWindowAttribute.argtypes=[w.HWND,w.DWORD,c.c_void_p,w.DWORD]
dwm.DwmSetWindowAttribute.restype=c.c_long
SKIP={"logonui.exe","lockapp.exe","credentialuibroker.exe","consent.exe","securityhealthsystray.exe",
      "sechealthui.exe","taskmgr.exe","systemsettings.exe","winlogon.exe","chatgpt.exe",
      "shellexperiencehost.exe","textinputhost.exe","searchhost.exe","startmenuexperiencehost.exe",
      "laketone.exe","applicationframehost.exe","keepass.exe","keepassxc.exe","1password.exe",
      "bitwarden.exe","avpui.exe","avp.exe","kaspersky.exe"}
def handle_pid(h):
    pid=w.DWORD()
    u32.GetWindowThreadProcessId(h,c.byref(pid))
    return pid.value

def set_colors(h,colors):
    success=0
    for attr,value in zip((34,35,36),colors):
        n=w.DWORD(value)
        if dwm.DwmSetWindowAttribute(h,attr,c.byref(n),4)==0:
            success+=1
    return success

class Frames:
    def __init__(self):
        self.assigned={}
        self.cache={}
        self.excluded=set()

    def on_event(self,p,options):
        if p and options.get("frames",True) and not options.get("paused"):
            self.excluded=set(options.get("excluded",[]))
            return self.update(p)
        return 0

    def restore(self):
        for h,(pid,_,_) in self.assigned.items():
            if handle_pid(h)==pid:
                set_colors(h,[0xffffffff]*3)
        self.assigned.clear()

    def update(self,p):
        if not p or t.high_contrast():
            self.restore()
            return 0
        key=palette.signature(p)
        if key!=getattr(self,"key",None):
            self.cache.clear()
            self.key=key
        seen=set()
        @callback
        def visit(h,param):
            try:
                if not u32.IsWindowVisible(h):
                    return True
                style=u32.GetWindowLongW(h,-16)
                if (style & 0x00C00000)!=0x00C00000 or u32.GetWindowLongW(h,-20)&0x80:
                    return True
                cls=c.create_unicode_buffer(160)
                u32.GetClassNameW(h,cls,160)
                if cls.value in ("#32770","WorkerW","Progman","Shell_TrayWnd","Shell_SecondaryTrayWnd"):
                    return True
                pid=handle_pid(h)
                if not pid or pid==os.getpid():
                    return True
                seen.add(h)
                previous=self.assigned.get(h)
                if previous and previous[:2]==(pid,key):
                    return True
                proc=psutil.Process(pid)
                name=proc.name().lower()
                if name in SKIP or proc.username()!=psutil.Process().username():
                    return True
                if name not in self.cache:
                    variant={"explorer.exe":"obs","qq.exe":"git","wechat.exe":"terminal",
                             "weixin.exe":"terminal","code.exe":"idle","chrome.exe":"chrome",
                             "msedge.exe":"antigravity","winword.exe":"office","excel.exe":"git",
                             "powerpnt.exe":"verge"}.get(name,"window/"+name)
                    d=tailored(p,variant)[p["mode"]]
                    self.cache[name]=tuple(colorref(d[x]) for x in ("accent","panel","ink"))
                if "window/"+name in self.excluded:
                    return True
                accepted=set_colors(h,self.cache[name])
                if accepted:
                    self.assigned[h]=(pid,key,accepted)
            except (OSError,psutil.Error,ValueError):
                pass
            return True
        u32.EnumWindows(visit,0)
        for h,(pid,_,_) in list(self.assigned.items()):
            if h not in seen and handle_pid(h)!=pid:
                self.assigned.pop(h,None)
        return len(seen.intersection(self.assigned))
