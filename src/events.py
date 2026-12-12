"""Out-of-context WinEvents on the Tk message-loop thread, without injection."""
import ctypes as C
from ctypes import wintypes as W
from collections import deque
from dataclasses import dataclass,field
import time
from bitmap import u,bind,P

FOREGROUND,START,END,MIN_START,MIN_END=3,10,11,22,23
DESTROY,SHOW,HIDE,LOCATION,CLOAK,UNCLOAK=0x8001,0x8002,0x8003,0x800b,0x8017,0x8018
RANGES=((FOREGROUND,FOREGROUND),(START,END),(MIN_START,MIN_END),
        (DESTROY,HIDE),(LOCATION,LOCATION),(CLOAK,UNCLOAK))
proc=C.WINFUNCTYPE(None,P,W.DWORD,P,W.LONG,W.LONG,W.DWORD,W.DWORD)
hook=bind(u,"SetWinEventHook",P,W.DWORD,W.DWORD,P,proc,W.DWORD,W.DWORD,W.DWORD)
unhook=bind(u,"UnhookWinEvent",W.BOOL,P)
ancestor=bind(u,"GetAncestor",P,P,W.UINT)

@dataclass
class Batch:
    dirty:set=field(default_factory=set)
    scan:bool=False
    frames:bool=False

class Events:
    def __init__(self):
        self.handles=[]
        self.queue=deque(maxlen=2048)
        self.callback=proc(self._receive)
        self.moving={}

    def start(self):
        if not self.handles:
            for lo,hi in RANGES:
                # WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS
                handle=hook(lo,hi,None,self.callback,0,0,2)
                if handle:
                    self.handles.append(handle)
        return len(self.handles)==len(RANGES)

    def stop(self):
        for handle in self.handles:
            unhook(handle)
        self.handles.clear()
        self.queue.clear()
        self.moving.clear()

    def _receive(self,handle,event,h,obj,child,thread,tick):
        if h and obj==0 and child==0:
            self.queue.append((event,h))

    def drain(self,now=None):
        now=time.monotonic() if now is None else now
        result=Batch()
        if len(self.queue)==self.queue.maxlen:
            result.scan=result.frames=True
        accepted={}
        while self.queue:
            event,h=self.queue.popleft()
            if event not in (DESTROY,HIDE,CLOAK):
                if h not in accepted:
                    accepted[h]=ancestor(h,2)==h
                if not accepted[h]:
                    continue
            if event==START:
                self.moving[h]=now
            elif event in (END,DESTROY,HIDE,CLOAK,MIN_START):
                self.moving.pop(h,None)
            elif event==LOCATION and h in self.moving:
                self.moving[h]=now
                continue
            result.dirty.add(h)
            result.scan |= event in (SHOW,UNCLOAK,FOREGROUND,MIN_END,END,DESTROY)
            result.frames |= event in (SHOW,UNCLOAK,FOREGROUND,MIN_END,END)
        # If a renderer disappears mid-drag Windows can omit the matching END.
        for h,stamp in list(self.moving.items()):
            if now-stamp>2:
                self.moving.pop(h,None)
                result.scan=result.frames=True
                result.dirty.add(h)
        return result
