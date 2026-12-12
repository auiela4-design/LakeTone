"""Short lived top-down 32-bit DIB. Select out before deletion, including on error."""
import ctypes as C
from ctypes import wintypes as W
from contextlib import contextmanager
import struct

P=C.c_void_p
g=C.WinDLL("gdi32",use_last_error=True)
u=C.WinDLL("user32",use_last_error=True)

def bind(lib,name,result,*args):
    fn=getattr(lib,name)
    fn.restype=result
    fn.argtypes=args
    return fn

_dc=bind(g,"CreateCompatibleDC",P,P)
_create=bind(g,"CreateDIBSection",P,P,P,W.UINT,P,P,W.DWORD)
_select=bind(g,"SelectObject",P,P,P)
_delete=bind(g,"DeleteObject",W.BOOL,P)
_close=bind(g,"DeleteDC",W.BOOL,P)

@contextmanager
def dib(width,height):
    if width<=0 or height<=0 or width*height>36_000_000:
        raise ValueError("窗口尺寸超限")
    header=struct.pack("<IiiHH6I",40,width,-height,1,32,0,0,0,0,0,0)
    dc=_dc(None)
    if not dc:
        raise C.WinError(C.get_last_error())
    bits=P()
    image=old=None
    try:
        image=_create(dc,header,0,C.byref(bits),None,0)
        if not image or not bits.value:
            raise C.WinError(C.get_last_error())
        old=_select(dc,image)
        if not old:
            raise C.WinError(C.get_last_error())
        yield dc,bits.value
    finally:
        if old:
            _select(dc,old)
        if image:
            _delete(image)
        _close(dc)
