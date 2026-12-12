"""Opt-in, in-memory sampling. Never capture the display or a foreground app."""
import ctypes as C
from ctypes import wintypes as W
from threading import Thread,Lock
from PIL import Image
import psutil
from bitmap import bind,dib,u,P

enum_fn=C.WINFUNCTYPE(W.BOOL,P,W.LPARAM)
enumerate_top=bind(u,"EnumWindows",W.BOOL,enum_fn,W.LPARAM)
children=bind(u,"EnumChildWindows",W.BOOL,P,enum_fn,W.LPARAM)
class_name=bind(u,"GetClassNameW",C.c_int,P,W.LPWSTR,C.c_int)
get_pid=bind(u,"GetWindowThreadProcessId",W.DWORD,P,P)
get_bounds=bind(u,"GetWindowRect",W.BOOL,P,P)
visible=bind(u,"IsWindowVisible",W.BOOL,P)
is_child=bind(u,"IsChild",W.BOOL,P,P)
render=bind(u,"PrintWindow",W.BOOL,P,P,W.UINT)
_guard=Lock()

def eligible(parent,hwnd,engine):
    buf=C.create_unicode_buffer(128)
    class_name(parent,buf,len(buf))
    if buf.value not in {"WorkerW","Progman"} or not is_child(parent,hwnd) or not visible(hwnd):
        return False
    pid=W.DWORD()
    get_pid(hwnd,C.byref(pid))
    try:
        return psutil.Process(pid.value).exe().casefold()==str(engine).casefold()
    except (psutil.Error,OSError):
        return False

def _sample(engine):
    if not engine:
        return
    found=[]
    @enum_fn
    def visit(h,parent):
        rect=W.RECT()
        if (get_bounds(h,C.byref(rect)) and rect.left<=0<rect.right and rect.top<=0<rect.bottom
            and eligible(parent,h,engine)):
            w,hgt=rect.right-rect.left,rect.bottom-rect.top
            if w>=320 and hgt>=180:
                found.append((w*hgt,parent,h,w,hgt))
        return True
    @enum_fn
    def top(h,_):
        name=C.create_unicode_buffer(128)
        class_name(h,name,len(name))
        if name.value in ("WorkerW","Progman"):
            children(h,visit,h)
        return True
    enumerate_top(top,0)
    for _,parent,h,w,height in sorted(found,reverse=True)[:2]:
        with dib(w,height) as (dc,bits):
            if not eligible(parent,h,engine) or not render(h,dc,3) or not eligible(parent,h,engine):
                continue
            im=Image.frombytes("RGB",(w,height),C.string_at(bits,w*height*4),"raw","BGRX")
            im.thumbnail((176,176))
            if max(v for _,v in im.getextrema())>3:
                return im

def capture(engine):
    # PrintWindow can stall on an unresponsive renderer. Allow one in-flight call.
    if not engine or not _guard.acquire(False):
        return
    result=[]
    def run():
        try:
            result.append(_sample(engine))
        except (ValueError,OSError,MemoryError):
            pass
        finally:
            _guard.release()
    thread=Thread(target=run,daemon=True)
    thread.start()
    thread.join(.85)
    return result[0] if result else None
