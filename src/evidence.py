"""Machine evidence is emitted by the writer, independently of localized UI text."""
from dataclasses import dataclass, asdict
from typing import Literal
import time

@dataclass(frozen=True)
class Proof:
    write: Literal["verified","skipped","failed","conflict","restored","partial","exported"]
    reason: str
    load: str = "unknown"
    visible: str = "unknown"
    art: Literal["written","manual","palette","none"] = "none"

class Result(str):
    """Preserve the old status-string API for the tray and existing ledgers."""
    def __new__(cls,label,write="skipped",reason="UNCONFIRMED",load="unknown",art="none"):
        obj=super().__new__(cls,label)
        obj.proof=Proof(write,reason,load,art=art)
        return obj

def proof(status):
    if isinstance(status,Result):
        return status.proof
    if status=="已关闭":
        return Proof("skipped","OFF")
    if status=="未找到配置":
        return Proof("skipped","NO_CONFIG")
    return Proof("skipped","UNCONFIRMED")

def fields(status,p,scope,allowed):
    result=asdict(proof(status))
    art=result.pop("art")
    return dict(result,scope=scope,permission="allowed" if allowed else "off",
                scene_id=(p.get("scene") or {}).get("id") if p and allowed else None,
                art_status=art if allowed else "none")

def report(state):
    """Allowlist only. Never serialize host names, labels, raw exceptions or stable IDs."""
    import dialogs
    rows=[]
    scenes={}
    for index,(key,row) in enumerate(state.get("results",{}).items(),1):
        scene=row.get("scene_id")
        if scene:
            scenes.setdefault(scene,len(scenes)+1)
        fields=("app","scope","permission","attempt","write","reason","load","visible","time","last_ok")
        rows.append(dict({k:row[k] for k in fields if k in row},target=index,scene=scenes.get(scene)))
    return dict(version=dialogs.VERSION,os="Windows",paused=bool(state.get("options",{}).get("paused")),
                count=len(rows),targets=rows)

def record(history,key,app,fields):
    now=int(time.time())
    last=history.get(key,{})
    good=fields["write"] in ("verified","exported")
    history[key]=dict(fields,app=app,time=now,attempt=last.get("attempt",0)+1,
                      last_ok=now if good else last.get("last_ok"),
                      last_scene=fields["scene_id"] if good else last.get("last_scene"))
