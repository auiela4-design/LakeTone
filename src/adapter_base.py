"""Field-level transactional edits shared by built-in adapters and plugins."""
import re
import json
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

    def patch(self,suffix,path,read,replace,target,create=False):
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
        raw=path.read_bytes() if exists else b""
        text=raw.decode("utf-8-sig")
        old=read(text)
        if self.on:
            if old==target:
                return
            if rec and old!=rec["last"] and old!=rec["original"]:
                raise RuntimeError("设置已被其他程序修改")
            if not rec and create and exists and suffix in ("theme","office","snippet"):
                raise RuntimeError("同名主题已存在")
            result=replace(text,target)
            if read(result)!=target:
                raise ValueError("写入前校验未通过")
            self.m.save(k,old,target)
            if not exists:
                self.m.state[k]["created"]=True
                self.m.flush()
        else:
            if old!=rec["last"]:
                if old==rec["original"]:
                    self.m.forget(k)
                    return
                raise RuntimeError("设置已被其他程序修改")
            result=replace(text,rec["original"])
        if not self.on and rec.get("created") and not result.strip():
            if t.linked(path) or path.read_bytes()!=raw:
                raise RuntimeError("设置文件同时被修改")
            path.unlink()
        else:
            if not exists and path.exists():
                raise RuntimeError("设置文件已被创建")
            t.atomic(path,t.encode(raw,result),raw if exists else None,create_only=not exists)
        if not self.on:
            self.m.forget(k)

    def owned(self,suffix,path,code):
        self.patch(suffix,path,lambda s:s,lambda s,v:v,code,True)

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
        pattern=re.compile(r"(?ms)^\[LakeTone\]\r?\n.*?(?=^\[|\Z)")
        def read(s):
            m=pattern.search(s)
            return m.group(0).rstrip() if m else None
        def replace(s,v):
            if pattern.search(s):
                return pattern.sub((v+"\n" if v else ""),s)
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

