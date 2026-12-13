"""Field-level transactional edits shared by built-in adapters and plugins."""
import re
import json
from copy import deepcopy
from abc import ABC,abstractmethod
import targets as t

REGISTRY={}

def register(cls):
    if not cls.id or cls.id in REGISTRY:
        raise ValueError("duplicate adapter id")
    REGISTRY[cls.id]=cls()
    return cls

class BaseAdapter(ABC):
    live_reload=False
    dynamic=False
    @abstractmethod
    def detect(self):
        """Return a truthy presence indicator or a collection of safe targets."""

    @abstractmethod
    def apply(self,manager,p,running):
        """Apply one supported appearance transaction."""

    @abstractmethod
    def restore(self,manager,p,running):
        """Restore the fields still owned by this adapter."""


class Adapter:
    """Save field values, never full third-party settings. Restore only values we still own."""
    def __init__(self,manager,name,p):
        self.m=manager
        self.name=name
        self.p=p
        self.on=p is not None
        self.adopting=self.on and name in getattr(manager,"adopt",())

    def patch(self,suffix,path,read,replace,target,create=False,*,exclusive=False,limit=None):
        k=self.name+"/"+suffix
        rec=self.m.state.get(k)
        if not self.on and not rec:
            return
        if t.linked(path):
            raise OSError("symbolic link")
        exists=path.exists()
        if not exists and not create:
            raise FileNotFoundError(path.name)
        if not exists and not self.on:
            self.m.forget(k)
            return
        if exists and (not path.is_file() or path.stat().st_size>(limit or 4_000_000)):
            raise ValueError("unsafe configuration size")
        raw=path.read_bytes() if exists else b""
        text=raw.decode("utf-8-sig")
        old=read(text)
        if self.on:
            if old==target:
                if not rec or rec["last"]!=target:
                    self.m.save(k,old,target)
                return
            if not rec and exclusive and exists and not self.adopting:
                raise RuntimeError("同名主题已存在")
            if rec and old!=rec["last"] and not self.adopting:
                raise RuntimeError("设置已被其他程序修改")
            result=replace(text,target)
            if read(result)!=target:
                raise ValueError("写入前校验未通过")
        else:
            if old!=rec["last"]:
                if old==rec["original"]:
                    self.m.forget(k)
                    return
                raise RuntimeError("设置已被其他程序修改")
            result=replace(text,rec["original"])
        if not self.on and rec.get("created") and not result:
            if t.linked(path) or path.read_bytes()!=raw:
                raise RuntimeError("设置文件同时被修改")
            path.unlink()
        else:
            if not exists and path.exists():
                raise RuntimeError("设置文件已被创建")
            payload=t.encode(raw,result)
            if limit is not None and len(payload)>limit:
                raise ValueError("setting exceeds restore limit")
            prior=deepcopy(rec)
            journaled=False
            try:
                if self.on:
                    # Journal all fields, including creation, in a single durable write.
                    self.m.state[k]=dict(rec or {"original":old},last=target)
                    if not exists:
                        self.m.state[k]["created"]=True
                    self.m.flush()
                    journaled=True
                t.atomic(path,payload,raw if exists else None,create_only=not exists)
            except Exception:
                if self.on:
                    # A failed replacement must not lose the last restorable receipt.
                    if prior is None:
                        self.m.state.pop(k,None)
                    else:
                        self.m.state[k]=prior
                    if journaled:
                        self.m.flush()
                raise
            if (t.linked(path) or path.read_bytes()!=payload or
                    read(payload.decode("utf-8-sig"))!=(target if self.on else rec["original"])):
                raise OSError("settings readback mismatch")
        if not self.on:
            self.m.forget(k)

    def owned(self,suffix,path,code):
        self.patch(suffix,path,lambda s:s,lambda s,v:v,code,True,exclusive=True)

    def retire(self,suffix,path):
        """Restore an old generated file only under its original ledger key."""
        Adapter(self.m,self.name,None).owned(suffix,path,"")

    def item(self,path,field,code,section=None,create=False):
        line=re.compile(r"(?mi)^[ \t]*"+re.escape(field)+r"[ \t]*=[^\r\n]*(?:\r?\n|$)")
        def area(text):
            if not section:
                return 0,len(text)
            header=re.search(r"(?mi)^\["+re.escape(section)+r"\][ \t]*(?:\r?\n|$)",text)
            if not header:
                return -1,-1
            next_section=re.search(r"(?m)^\[",text[header.end():])
            return header.end(),header.end()+next_section.start() if next_section else len(text)
        def read(text):
            a,b=area(text)
            if a>=0 and len(line.findall(text,a,b))>1:
                raise ValueError("duplicate field")
            m=line.search(text,a,b) if a>=0 else None
            return m.group(0).rstrip("\r\n") if m else None
        def write(text,v):
            a,b=area(text)
            nl="\r\n" if "\r\n" in text else "\n"
            if a<0:
                text=text.rstrip()+"\n" if text else ""
                text+="["+section+"]"+nl
                a=b=len(text)
            m=line.search(text,a,b)
            lo,hi=m.span() if m else (a,a)
            result=text[:lo]+(v+nl if v is not None else "")+text[hi:]
            if v is None and section and result.strip()=="["+section+"]":
                return ""
            return result
        self.patch(field,path,read,write,field+"="+code,create)

    def section(self,path,code):
        rec=self.m.state.get(self.name+"/highlight")
        legacy=rec and rec["last"].startswith("[LakeTone]")
        headers="Inhue"
        if legacy:
            headers=r"(?:Inhue|LakeTone)" if self.on else "LakeTone"
        pattern=re.compile(r"(?ms)^\["+headers+r"\]\r?\n.*?(?=^\[|\Z)")
        def read(s):
            matches=pattern.findall(s)
            if len(matches)>1:
                raise RuntimeError("同名主题已存在")
            return matches[0].rstrip() if matches else None
        def replace(s,v):
            if pattern.search(s):
                return pattern.sub(lambda _:(v+"\n" if v else ""),s,1)
            return (s.rstrip()+"\n\n" if s.strip() else "")+v+"\n"
        self.patch("highlight",path,read,replace,code.rstrip(),True)

    def json_fields(self,path,fields,embedded=None,suffix="fields"):
        def get(text):
            outer=json.loads(text)
            root=json.loads(outer[embedded]) if embedded else outer
            return outer,root
        def read(text):
            _,root=get(text)
            result={}
            for key in fields:
                sub=root
                for name in key.split("."):
                    if not isinstance(sub,dict) or name not in sub:
                        break
                    sub=sub[name]
                else:
                    result[key]=sub
            return result
        def write(text,values):
            outer,root=get(text)
            for key in fields:
                sub=root
                names=key.split(".")
                stack=[]
                for name in names[:-1]:
                    stack.append((sub,name))
                    sub=sub.setdefault(name,{})
                if key in values:
                    sub[names[-1]]=values[key]
                else:
                    sub.pop(names[-1],None)
                    for parent,name in reversed(stack):
                        if parent[name]=={} and name.startswith("customThemeSeeds"):
                            parent.pop(name)
            if embedded:
                outer[embedded]=json.dumps(root,separators=(",",":"),ensure_ascii=False)
            pretty="\n" in text
            result=json.dumps(outer,ensure_ascii=False,indent=2 if pretty else None,
                              separators=(",",": ") if pretty else (",",":"))
            if text.endswith("\n"):
                result+="\n"
            return result.replace("\n","\r\n") if "\r\n" in text else result
        self.patch(suffix,path,read,write,fields)
