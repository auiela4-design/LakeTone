"""Click-through DWM overlays. Render straight into a disposable premultiplied BGRA DIB."""
import ctypes as C
from ctypes import wintypes as W
from math import sqrt
from bitmap import bind,u,P,dib

MODES={"ambient":"顶部微晕","wash":"全窗滤镜","frame_only":"仅窗框"}

class Blend(C.Structure):
    _fields_=[(k,W.BYTE) for k in ("operation","flags","opacity","format")]

update=bind(u,"UpdateLayeredWindow",W.BOOL,P,P,P,P,P,P,W.DWORD,P,W.DWORD)
dpi=bind(u,"GetDpiForWindow",W.UINT,P)
attr=bind(C.WinDLL("dwmapi"),"DwmGetWindowAttribute",C.c_long,P,W.DWORD,P,W.DWORD)

def radius(h,zoomed):
    if zoomed:
        return 0
    preference=W.DWORD()
    attr(h,33,C.byref(preference),4)
    return round({1:0,3:4}.get(preference.value,8)*(dpi(h) or 96)/96)

def rows(width,height,colors,mode,strength,radius=0):
    """One uniform span per scanline with subpixel corner coverage."""
    start,end=[bytes.fromhex(v[1:])[::-1] for v in colors]
    limit=min(24,max(0,strength))*2.55
    r=min(radius,width//2,height//2)
    transparent=b'\0'*(width*4)
    for y in range(height):
        f=y/max(1,height-1)
        if mode=="ambient":
            f=min(1,f/.65)
            opacity=limit*(1-f)**2*(1+2*f)
        else:
            opacity=limit if mode=="wash" else 0
        a=round(opacity)
        if not a:
            yield transparent
            continue
        bgr=bytes(round((v+(w-v)*f)*a/255) for v,w in zip(start,end))
        px=bgr+bytes([a])
        edge=min(y,height-1-y)
        if edge>=r:
            yield px*width
        else:
            cut=r-sqrt(r*r-(r-edge-.5)**2)
            n=int(cut)
            partial=bytes(round(v*(1-(cut-n))) for v in px)
            gap=b'\0'*(n*4)
            yield gap+partial+px*(width-2*n-2)+partial+gap

def upload(hwnd,box,colors,mode,strength,corners):
    x,y,w,h=box
    dst,src,size=W.POINT(x,y),W.POINT(),W.SIZE(w,h)
    blend=Blend(0,0,255,1)
    with dib(w,h) as (dc,address):
        for i,row in enumerate(rows(w,h,colors,mode,strength,corners)):
            C.memmove(address+i*w*4,row,len(row))
        if not update(hwnd,None,C.byref(dst),C.byref(size),dc,C.byref(src),0,C.byref(blend),2):
            raise C.WinError(C.get_last_error())
