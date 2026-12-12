"""Discover supported theme schemas in per-user app settings. No executable loading."""
from pathlib import Path
from dataclasses import dataclass
import json
import re
import hashlib
import logging
import adapters as a
import targets as t
import palette
import plugins

@dataclass(frozen=True)
class Profile:
    name:str
    kind:str
    path:Path

    @property
    def key(self):
        return "auto/"+hashlib.sha256(str(self.path).lower().encode()).hexdigest()[:24]

def candidates():
    """Check fixed shallow paths. Ignore junctions, other users and workspaces."""
    for root,pattern in ((a.ROAM,"*/User/settings.json"),
                         (a.LOCAL/"Packages","*/LocalState/settings.json"),
                         (a.LOCAL,"Microsoft/Windows Terminal*/settings.json")):
        if not root.is_dir() or t.linked(root):
            continue
        for path in root.glob(pattern):
            try:
                if path==t.TERMINAL or not path.is_file():
                    continue
                sub=path
                while sub!=root:
                    if sub.is_symlink() or sub.is_junction():
                        break
                    sub=sub.parent
                else:
                    if path.stat().st_size<=2_000_000:
                        yield path
            except OSError:
                continue

# Retain comment positions when looking up JSONC members. Reject ambiguous objects.
def cleaned(text):
    def remove(m):
        s=m[0]
        return s if s.startswith('"') else re.sub(r"[^\r\n]"," ",s)
    masked=re.sub(r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*.*?\*/',remove,text,flags=re.S)
    return re.sub(r'"(?:\\.|[^"\\])*"|,(?=\s*[}\]])',lambda m:" " if m[0]=="," else m[0],masked)

def parse(text):
    def unique(items):
        d=dict(items)
        if len(d)!=len(items):
            raise ValueError("duplicate setting")
        return d
    obj=json.loads(cleaned(text),object_pairs_hook=unique)
    if not isinstance(obj,dict):
        raise ValueError("not settings")
    return obj

def object_range(text,field):
    plain=cleaned(text)
    dec=json.JSONDecoder()
    def skip(i):
        return re.compile(r"\s*").match(plain,i).end()
    start=skip(0)
    i=skip(start+1)
    while plain[i]!="}":
        key,i=dec.raw_decode(plain,i)
        begin=skip(skip(i)+1)
        value,i=dec.raw_decode(plain,begin)
        if key==field:
            return begin,i
        i=skip(i)
        if plain[i]==",":
            i=skip(i+1)
    return None

def merge(text,mapping):
    """Replace only the requested keys; retain JSONC comments and other formatting."""
    for field,new in mapping.items():
        old=parse(text)
        pair=object_range(text,field)
        if new is None:
            if not pair:
                continue
            # Remove only a named property, preserving all neighbouring comments.
            start,end=pair
            plain=cleaned(text)
            tokens=list(re.finditer(r'"(?:\\.|[^"\\])*"\s*:\s*$',plain[:start]))
            begin=tokens[-1].start()
            tail=re.match(r'\s*,',text[end:])
            if tail:
                end+=tail.end()
            else:
                prev=plain[:begin].rstrip()
                if prev.endswith(","):
                    text=text[:len(prev)-1]+" "+text[len(prev):]
            text=text[:begin]+text[end:]
            old.pop(field)
        else:
            value=json.dumps(new,ensure_ascii=False,separators=(", ",": "))
            if pair:
                text=text[:pair[0]]+value+text[pair[1]:]
            else:
                pos=cleaned(text).index("{")+1
                nl="\r\n" if "\r\n" in text else "\n"
                text=text[:pos]+nl+"  "+json.dumps(field)+": "+value+("," if old else "")+text[pos:]
            old[field]=new
        if parse(text)!=old:
            raise ValueError("unrelated settings changed")
    return text

def identify(path,doc):
    folder=path.parent.parent
    name=folder.name.split("_")[0]
    if path.parent.name=="User":
        evidence=any(k.startswith(("workbench.","editor.","terminal.integrated.","files.autoSave")) for k in doc)
        if name.casefold() in {"code","code - insiders","cursor","windsurf","trae","antigravity","vscodium"} or evidence or (path.parent/"globalStorage/storage.json").is_file() or (path.parent/"globalStorage/state.vscdb").is_file():
            return Profile(name,"editor",path)
    if path.parent.name=="LocalState" or name=="Microsoft":
        if (isinstance(doc.get("profiles"),dict) and isinstance(doc["profiles"].get("list"),list)
            and isinstance(doc.get("schemes",[]),list)
            and ("defaultProfile" in doc or "terminal" in str(doc.get("$schema","")).lower())):
            return Profile(path.parent.name if name=="Microsoft" else name,"terminal",path)
        if ("ColorizationMode" in doc and "CustomThemeColorIntensity" in doc
                and set(doc.get("CustomThemeColor") or {})==set("ARGB")
                and "BackdropStyle" in doc):
            return Profile(name,"color",path)

def editor_colors(p):
    d=p[p["mode"]]
    groups={
        "surface":"editor.background terminal.background activityBar.background titleBar.activeBackground",
        "ink":"editor.foreground terminal.foreground activityBar.foreground sideBar.foreground statusBar.foreground titleBar.activeForeground list.activeSelectionForeground",
        "panel":"sideBar.background statusBar.background panel.background tab.inactiveBackground",
        "selection":"editor.selectionBackground list.activeSelectionBackground list.hoverBackground",
        "accent":"focusBorder editorCursor.foreground terminalCursor.foreground activityBar.activeBorder tab.activeBorder textLink.foreground",
        "secondary":"editorLineNumber.foreground",
        "added":"editorGutter.addedBackground",
        "removed":"editorGutter.deletedBackground",
    }
    additions={
        "surface":"tab.activeBackground input.background dropdown.background dropdown.listBackground editorWidget.background menu.background button.foreground titleBar.inactiveBackground",
        "panel":"tab.hoverBackground tab.unfocusedHoverBackground editorGroupHeader.tabsBackground sideBarSectionHeader.background badge.foreground breadcrumb.background button.secondaryBackground list.inactiveSelectionBackground",
        "ink":"tab.activeForeground tab.hoverForeground input.foreground dropdown.foreground editorWidget.foreground menu.foreground list.hoverForeground list.inactiveSelectionForeground button.secondaryForeground breadcrumb.focusForeground",
        "secondary":"tab.inactiveForeground tab.unfocusedInactiveForeground titleBar.inactiveForeground input.placeholderForeground breadcrumb.foreground descriptionForeground",
        "accent":"button.background badge.background breadcrumb.activeSelectionForeground inputOption.activeBorder tab.activeBorderTop terminalCursor.foreground list.focusOutline textLink.activeForeground",
        "selection":"button.secondaryHoverBackground list.focusBackground editor.inactiveSelectionBackground terminal.selectionBackground widget.border input.border dropdown.border panel.border",
    }
    colors={k:d[role] for role,keys in groups.items() for k in keys.split()}
    colors.update({k:d[role] for role,keys in additions.items() for k in keys.split()})
    colors.update({"scrollbarSlider."+k:d["secondary"]+v for k,v in
                   (("background","55"),("hoverBackground","88"),("activeBackground","BB"))})
    colors["button.hoverBackground"]=a.blend(d["accent"],d["ink"],.2)
    ansi=palette.terminal(p)
    for prefix in ("","bright"):
        for key in "black red green yellow blue purple cyan white".split():
            name=prefix+key.title() if prefix else key
            colors["terminal.ansi"+name[0].upper()+name[1:].replace("Purple","Magenta")]=ansi[name]
    colors["terminal.ansiMagenta"]=colors.pop("terminal.ansiPurple")
    return colors

def browsers():
    result={}
    for label,root in (("Chrome","Google/Chrome"),("Edge","Microsoft/Edge"),("Chromium","Chromium")):
        base=a.LOCAL/root/"User Data"
        if t.linked(base) or not base.is_dir():
            continue
        folders=[]
        try:
            for d in base.iterdir():
                if re.fullmatch(r"Default|Profile [0-9]+",d.name) and not t.linked(d/"Preferences") and (d/"Preferences").is_file():
                    folders.append(d.name)
        except OSError:
            logging.warning("Browser profile directory unavailable: %s",label)
        if folders:
            result[label]=sorted(folders)
    return result

FIELD="workbench.colorCustomizations"
def extract(profile,doc):
    if profile.kind=="editor":
        custom=doc.get(FIELD,{})
        if not isinstance(custom,dict):
            raise ValueError("custom theme")
        return {FIELD:custom} if FIELD in doc else {}
    if profile.kind=="terminal":
        return {"defaults":doc["profiles"].get("defaults",{}),
                "scheme":next((s for s in doc.get("schemes",[]) if s["name"]=="LakeTone"),None),
                "hadDefaults":"defaults" in doc["profiles"],"hadSchemes":"schemes" in doc}
    return {k:doc[k] for k in ("CustomThemeColor","ColorizationMode","CustomThemeColorIntensity")}

def apply_profile(m,profile,doc,text,p):
    key=profile.key
    rec=m.state.get(key)
    if not rec and not p:
        return "已关闭"
    current=extract(profile,doc)
    if p:
        q=a.tailored(p,profile.key)
    if profile.kind=="editor":
        colors=editor_colors(q) if p else {}
        keys=list(colors or rec["last"]["colors"])
        custom=current.get(FIELD,{})
        prior={k:custom[k] for k in keys if k in custom}
        if rec and p:
            # Older versions backed up a smaller set. Adopt only additions and
            # keep original values of all previously managed colors intact.
            known=set(rec["last"]["colors"])
            if {k:v for k,v in prior.items() if k in known}!=rec["last"]["colors"]:
                return "检测到手动配色，保留原样"
            extra={k:v for k,v in prior.items() if k not in known}
            rec["original"]["colors"].update(extra)
            rec["last"]["colors"].update(extra)
        current={"existed":FIELD in doc,"colors":prior}
        target={"existed":True,"colors":colors} if p else rec["original"]
        if not p:
            # Undo untouched members even after the user changed a single color.
            owned={k for k in keys if prior.get(k)==rec["last"]["colors"].get(k)}
            merged={k:v for k,v in prior.items() if k not in owned}
            merged.update({k:v for k,v in target["colors"].items() if k in owned})
            target={"existed":bool(merged) or (target["existed"] and FIELD in doc),"colors":merged}
        output={k:target["colors"].get(k) for k in keys if prior.get(k)!=target["colors"].get(k)}
        if FIELD in doc:
            start,end=object_range(text,FIELD)
            result=merge(text[start:end],output)
            if not target["existed"] and not parse(result):
                result=merge(text,{FIELD:None})
            else:
                result=text[:start]+result+text[end:]
        else:
            result=merge(text,{FIELD:colors}) if p else text
        if parse(result).get(FIELD,{})!={**{k:v for k,v in custom.items() if k not in keys},**target["colors"]}:
            raise ValueError("editor validation")
    elif profile.kind=="terminal":
        defaults=current.pop("defaults")
        if "colorScheme" in defaults:
            current["colorScheme"]=defaults["colorScheme"]
        if p and not rec and current["scheme"]:
            raise ValueError("preexisting scheme")
        target=dict(colorScheme="LakeTone",scheme=palette.terminal(q),hadDefaults=True,hadSchemes=True) if p else rec["original"]
        schemes=[x for x in doc.get("schemes",[]) if x["name"]!="LakeTone"]
        if target["scheme"]:
            schemes.append(target["scheme"])
        start,end=object_range(text,"profiles")
        pro=text[start:end]
        if "defaults" in doc["profiles"]:
            i,j=object_range(pro,"defaults")
            changed=merge(pro[i:j],{"colorScheme":target.get("colorScheme")})
            pro=(pro[:i]+changed+pro[j:] if target["hadDefaults"] or parse(changed) else merge(pro,{"defaults":None}))
        else:
            pro=merge(pro,{"defaults":{"colorScheme":target["colorScheme"]}})
        result=merge(text[:start]+pro+text[end:],{"schemes":schemes if target["hadSchemes"] or schemes else None})
    else:
        if p:
            r,g,b=a.rgb(q[q["mode"]]["selection"])
            target={"CustomThemeColor":dict(A=255,R=r,G=g,B=b),"ColorizationMode":"CustomColor","CustomThemeColorIntensity":72}
        else:
            target=rec["original"]
        result=merge(text,target)
    if current==target:
        if not p:
            m.forget(key)
        return "已同步" if p else "已关闭"
    if rec and (p or profile.kind!="editor") and current not in (rec["last"],rec["original"]):
        return "检测到手动配色，保留原样"
    raw=profile.path.read_bytes()
    if raw.decode("utf-8-sig")!=text:
        raise RuntimeError("file changed")
    if p:
        m.save(key,current,target)
    t.atomic(profile.path,t.encode(raw,result),raw)
    if not p:
        m.forget(key)
    return "已同步" if p else "已关闭"

class Discovery:
    def __init__(self):
        self.known={}
        self.listing={}
        self.last=None

    def scan(self,p,options,force=False):
        import time
        if p and t.high_contrast():
            return self.listing
        if not force and self.last is not None and time.monotonic()-self.last<25:
            return self.listing
        self.last=time.monotonic()
        active=p and options.get("discover",True)
        disabled=set(options.get("excluded",[]))
        result={}
        m=t.Manager()
        for path in candidates():
            prof=None
            try:
                stat=path.stat()
                stamp=stat.st_mtime_ns,stat.st_size
                if not force and path in self.known and self.known[path][0]==stamp:
                    entry=self.known[path][1]
                    if entry:
                        result[entry["id"]]=entry
                    continue
                text=path.read_bytes().decode("utf-8-sig")
                doc=parse(text)
                prof=identify(path,doc)
                if not prof:
                    self.known[path]=(stamp,None)
                    continue
                enable=active and prof.key not in disabled
                state=apply_profile(m,prof,doc,text,p if enable else None)
                entry={"name":prof.name,"kind":prof.kind,"id":prof.key,"status":state}
                result[prof.key]=entry
                stat=path.stat()
                self.known[path]=((stat.st_mtime_ns,stat.st_size),entry)
            except (OSError,ValueError,RuntimeError,TypeError,IndexError,KeyError,AttributeError,RecursionError) as exc:
                self.known.pop(path,None)
                if prof:
                    result[prof.key]=dict(id=prof.key,name=prof.name,kind=prof.kind,status=a.failure(exc))
                    logging.warning("Profile %s: %s",prof.kind,a.failure(exc))
                else:
                    logging.debug("Skipped incompatible settings (%s)",type(exc).__name__)
        result.update(plugins.scan(t.Manager(),p,options))
        self.listing=result
        return result
