"""Click-through DWM overlays. Render straight into a disposable premultiplied BGRA DIB."""
import ctypes as C
from ctypes import wintypes as W
from math import sqrt
from PIL import Image, ImageDraw, ImageOps
from bitmap import bind,u,P,dib

WINDOW_CLASS="Inhue.Passive.Wash"
MODES={"scene_ambient":"顶部画境","scene_wash":"全窗画境",
       "ambient":"顶部微晕","wash":"全窗滤镜","frame_only":"仅窗框","scene":"场景外框"}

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
            # Ease the hue transition and opacity together at the top and fade-out.
            f=f*f*(3-2*f)
            opacity=limit*(1-f)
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


def upload_scene_overlay(hwnd,box,scene_image,mode,strength,corners):
    x,y,w,h=box
    dst,src,size=W.POINT(x,y),W.POINT(),W.SIZE(w,h)
    blend=Blend(0,0,255,1)
    with dib(w,h) as (dc,address):
        image=ImageOps.fit(scene_image,(w,h),method=Image.Resampling.LANCZOS)
        limit=min(24,max(0,strength))*2.55
        alpha=Image.new("L",(1,h),round(limit))
        if mode=="scene_ambient":
            for i in range(h):
                f=max(0,1-i/(max(1,h-1)*.65))
                alpha.putpixel((0,i),round(limit*f*f*(3-2*f)))
        alpha=alpha.resize((w,h),Image.Resampling.NEAREST)
        r=min(corners,w//2,h//2)
        for i in range(r):
            cut=r-sqrt(r*r-(r-i-.5)**2)
            n=int(cut)
            for j in (i,h-1-i):
                partial=round(alpha.getpixel((n,j))*(1-(cut-n)))
                if n:
                    alpha.paste(0,(0,j,n,j+1))
                    alpha.paste(0,(w-n,j,w,j+1))
                alpha.putpixel((n,j),partial)
                alpha.putpixel((w-1-n,j),partial)
        image.putalpha(alpha)
        data=image.convert("RGBa").tobytes("raw","BGRa")
        C.memmove(address,data,len(data))
        if not update(hwnd,None,C.byref(dst),C.byref(size),dc,C.byref(src),0,C.byref(blend),2):
            raise C.WinError(C.get_last_error())


def scene_strips(image, size, pad):
    """Four narrow pieces of the same Terminal asset. No client pixels.

    The top frieze spans the whole scene, the other three sides pick up
    their corresponding edge colours. The interior is never painted.
    """
    w,h = size
    sw,sh = image.size
    if pad < 1 or w <= 2*pad or h <= 3*pad or w*h > 10_000_000:
        raise ValueError("场景外框尺寸超限")
    side = max(1,sw//16)
    for x,y,tw,th,region in (
            (0,0,w,2*pad,(0,0,sw,sh)),
            (0,2*pad,pad,h-3*pad,(0,0,side,sh)),
            (w-pad,2*pad,pad,h-3*pad,(sw-side,0,sw,sh)),
            (0,h-pad,w,pad,(0,sh*3//4,sw,sh))):
        piece = image.resize((tw,th),Image.Resampling.LANCZOS,box=region).convert("RGBA")
        if y == 0 or y == h-pad:
            # Binary corner mask retains exact premultiplication: each
            # nontransparent pixel is opaque, everything else is BGRA 0.
            mask = Image.new("1",piece.size)
            top = 0 if y == 0 else -pad
            ImageDraw.Draw(mask).rounded_rectangle((0,top,w-1,top+2*pad-1),pad,fill=1)
            piece = Image.composite(piece,Image.new("RGBA",piece.size),mask)
        yield x,y,piece


def upload_scene(hwnd, box, image, pad):
    x,y,w,h = box
    dst,src,size = W.POINT(x,y),W.POINT(),W.SIZE(w,h)
    blend = Blend(0,0,255,1)
    with dib(w,h) as (dc,address):
        # Do not depend on recycled DIB memory being zero-initialized.
        C.memset(address,0,w*h*4)
        for ox,oy,piece in scene_strips(image,(w,h),pad):
            row = piece.width*4
            data = piece.tobytes("raw","BGRA")
            if row == w*4:
                C.memmove(address+oy*row,data,len(data))
            else:
                for j in range(piece.height):
                    C.memmove(address+((oy+j)*w+ox)*4,data[j*row:(j+1)*row],row)
        if not update(hwnd,None,C.byref(dst),C.byref(size),dc,C.byref(src),0,C.byref(blend),2):
            raise C.WinError(C.get_last_error())
