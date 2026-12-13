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
def mask_comments(text):
    def remove(m):
        s=m[0]
        return s if s.startswith('"') else re.sub(r"[^\r\n]"," ",s)
    return re.sub(r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*.*?\*/',remove,text,flags=re.S)

def cleaned(text):
    masked=mask_comments(text)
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

def merge(text,mapping,*,deletion=None):
    """Replace only the requested keys; retain JSONC comments and other formatting."""
    for field,new in mapping.items():
        old=parse(text)
        pair=object_range(text,field)
        if new is deletion:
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

EDITORS={
    "code","code - insiders","cursor","windsurf","trae","antigravity","vscodium"
}

def pending_entry(path, reason):
    """A candidate in a supported location is not proof of a writable theme API."""
    name=path.parent.parent.name
    if path.parent.name=="LocalState":
        if not name.casefold().startswith("microsoft.windowsterminal"):
            return None
        name=name.split("_")[0]
    elif path.parent.name!="User":
        name=path.parent.name
    key="pending/"+Profile(name,"pending",path).key.split("/")[1]
    return dict(id=key,name=name,kind="pending",status=reason,scene_capable=False,art_status="none")

def identify(path,doc):
    folder=path.parent.parent
    name=folder.name.split("_")[0]
    if path.parent.name=="User":
        # A globalStorage directory or a generic "editor.*" key is not a theme contract.
        evidence=("workbench.colorTheme" in doc or "workbench.colorCustomizations" in doc
                  or "editor.tokenColorCustomizations" in doc)
        if folder.name.casefold() in EDITORS or evidence:
            return Profile(name,"editor",path)
    if path.parent.name=="LocalState" or name=="Microsoft":
        if (isinstance(doc.get("profiles"),dict) and isinstance(doc["profiles"].get("list"),list)
            and isinstance(doc.get("schemes",[]),list)
            and (path in _terminal_paths() or "defaultProfile" in doc or "terminal" in str(doc.get("$schema","")).lower())):
            return Profile(path.parent.name if name=="Microsoft" else name,"terminal",path)
        if ("ColorizationMode" in doc and "CustomThemeColorIntensity" in doc
                and set(doc.get("CustomThemeColor") or {})==set("ARGB")
                and "BackdropStyle" in doc):
            return Profile(name,"color",path)

def _terminal_paths():
    """Official extra channels only; stable Store installation is a separate switch.

    https://learn.microsoft.com/windows/terminal/install#settings-json-file
    """
    return (a.LOCAL/"Packages/Microsoft.WindowsTerminalPreview_8wekyb3d8bbwe/LocalState/settings.json",
            a.LOCAL/"Microsoft/Windows Terminal/settings.json")


def _paths(general,follow,manager):
    if general:
        yield from candidates()
        return
    seen=set()
    names={Profile("","",path).key for path in _terminal_paths()}
    for path in _terminal_paths():
        if path==t.TERMINAL or not (follow or Profile("","",path).key in manager.state):
            continue
        try:
            if not t.linked(path) and path.is_file() and path.stat().st_size<=2_000_000:
                seen.add(path)
                yield path
        except OSError:
            continue
    # Promote no unknown profiles while reconciling a previously broader session.
    if any(k.startswith("auto/") and k not in names for k in manager.state):
        for path in candidates():
            if path not in seen and Profile("","",path).key in manager.state:
                yield path


def _art_status(manager,prof,state,p):
    from evidence import proof
    if not p:
        return "none"
    if prof.kind=="terminal":
        return proof(state).art
    return "palette" if state=="已同步" or prof.key in manager.state and "待确认" in state else "none"


def editor_colors(p):
    d=p[p["mode"]]
    groups={
        "canvas":"activityBar.background titleBar.activeBackground titleBar.inactiveBackground",
        "surface":"editor.background terminal.background tab.activeBackground button.foreground badge.foreground",
        "panel":("sideBar.background statusBar.background panel.background tab.inactiveBackground "
                 "editorGroupHeader.tabsBackground sideBarSectionHeader.background breadcrumb.background "
                 "button.secondaryBackground"),
        "elevated":("input.background dropdown.background dropdown.listBackground editorWidget.background "
                    "editorSuggestWidget.background editorHoverWidget.background menu.background quickInput.background"),
        "border":("widget.border input.border dropdown.border panel.border sideBar.border tab.border "
                  "activityBar.border titleBar.border statusBar.border editorGroup.border menu.border "
                  "editorGroupHeader.tabsBorder sideBarSectionHeader.border terminal.border "
                  "editorWidget.border editorSuggestWidget.border editorHoverWidget.border"),
        "ink":("editor.foreground terminal.foreground activityBar.foreground sideBar.foreground statusBar.foreground "
               "titleBar.activeForeground list.activeSelectionForeground tab.activeForeground tab.hoverForeground "
               "input.foreground dropdown.foreground editorWidget.foreground menu.foreground list.hoverForeground "
               "menu.selectionForeground quickInput.foreground editorHoverWidget.foreground editorSuggestWidget.foreground "
               "list.inactiveSelectionForeground button.secondaryForeground breadcrumb.focusForeground"),
        "secondary":"breadcrumb.foreground descriptionForeground",
        "muted":("editorLineNumber.foreground input.placeholderForeground activityBar.inactiveForeground "
                 "tab.inactiveForeground tab.unfocusedInactiveForeground titleBar.inactiveForeground"),
        "selection":"editor.selectionBackground list.activeSelectionBackground list.focusBackground terminal.selectionBackground",
        "accent_soft":("list.hoverBackground tab.hoverBackground tab.unfocusedHoverBackground button.secondaryHoverBackground "
                       "list.inactiveSelectionBackground editor.inactiveSelectionBackground menu.selectionBackground"),
        "accent":("focusBorder editorCursor.foreground terminalCursor.foreground activityBar.activeBorder tab.activeBorder "
                  "textLink.foreground button.background inputOption.activeBorder tab.activeBorderTop list.focusOutline"),
        "tertiary":"badge.background breadcrumb.activeSelectionForeground textLink.activeForeground editorLineNumber.activeForeground",
        "added":"editorGutter.addedBackground",
        "removed":"editorGutter.deletedBackground editorError.foreground",
        "warning":"editorWarning.foreground",
        "info":"editorInfo.foreground editorGutter.modifiedBackground",
    }
    colors={k:d[role] for role,keys in groups.items() for k in keys.split()}
    colors.update({"scrollbarSlider."+k:d["muted"]+v for k,v in
                   (("background","55"),("hoverBackground","88"),("activeBackground","BB"))})
    colors["button.hoverBackground"]=d["tertiary"]
    ansi=palette.terminal(p)
    for prefix in ("","bright"):
        for key in "black red green yellow blue purple cyan white".split():
            name=prefix+key.title() if prefix else key
            suffix=("Bright" if prefix else "")+("Magenta" if key=="purple" else key.title())
            colors["terminal.ansi"+suffix]=ansi[name]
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
    return {k:doc[k] for k in ("CustomThemeColor","ColorizationMode","CustomThemeColorIntensity")}

def apply_profile(m,profile,doc,text,p):
    key=profile.key
    rec=m.state.get(key)
    if not rec and not p:
        return "已关闭"
    if profile.kind=="terminal":
        import terminal_theme
        return terminal_theme.apply(m,key,profile.path,p,expected_text=text)
    if profile.kind=="editor":
        if profile.path.parent.name!="User":
            return "非默认用户配置 · 未改设置"
        if profile.path.parent.parent.name.casefold() in {"code","code - insiders"}:
            import vscode_theme
            return vscode_theme.apply(m,profile,text,p,editor_colors(p) if p else {})
    current=extract(profile,doc)
    if profile.kind=="editor":
        colors=editor_colors(p) if p else {}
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
    else:
        if p:
            r,g,b=a.rgb(p[p["mode"]]["selection"])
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
    if parse(profile.path.read_bytes().decode("utf-8-sig"))!=parse(result):
        raise OSError("profile readback mismatch")
    if not p:
        m.forget(key)
    return "已同步" if p else "已关闭"

class Discovery:
    def __init__(self):
        self.known={}
        self.listing={}
        self.pending={}
        self.last=None

    def scan(self,p,options,force=False):
        import time
        if p and t.high_contrast():
            return self.listing
        if not force and self.last is not None and time.monotonic()-self.last<25:
            return self.listing
        self.last=time.monotonic()
        follow=options.get("scene_follow") is True
        general=options.get("discover",not follow) is True
        active=bool(p and (general or follow))
        disabled=set(options.get("excluded",[]))
        result={}
        m=t.Manager()
        pending={}
        seen=set()
        for path in _paths(general,follow,m):
            seen.add(path)
            prof=None
            try:
                stat=path.stat()
                stamp=stat.st_mtime_ns,stat.st_size,t.fingerprint(path)
                if not force and path in self.known and self.known[path][0]==stamp:
                    entry=self.known[path][1]
                    if entry:
                        output=pending if entry["kind"]=="pending" else result
                        output[entry["id"]]=entry
                    continue
                text=path.read_bytes().decode("utf-8-sig")
                doc=parse(text)
                prof=identify(path,doc)
                if not prof:
                    entry=pending_entry(path,"未确认主题接口 · 未改配置")
                    if entry:
                        pending[entry["id"]]=entry
                    self.known[path]=(stamp,entry)
                    continue
                if options.get("strict_identity") and prof.key not in m.state and (
                        prof.kind=="terminal" and path not in _terminal_paths() or
                        prof.kind=="editor" and path.parent.parent.name.casefold() not in EDITORS or
                        prof.kind=="color"):
                    entry=pending_entry(path,"配置匹配但产品未确认 · 不写入")
                    if entry:
                        pending[entry["id"]]=entry
                    continue
                capable=prof.kind=="terminal"
                allowed=general or (follow and capable and path in _terminal_paths())
                if not allowed and prof.key not in m.state:
                    continue
                enable=active and allowed and prof.key not in disabled
                if enable and not general and not p.get("scene_asset"):
                    raise ValueError("missing scene asset")
                state=apply_profile(m,prof,doc,text,p if enable else None)
                entry={"name":prof.name,"kind":prof.kind,"id":prof.key,"status":state,
                       "scene_capable":capable,"art_status":_art_status(m,prof,state,p if enable else None)}
                if capable:
                    import evidence as ev
                    entry.update(ev.fields(state,p,"terminal",enable))
                    entry["plugin"]="terminal"
                result[prof.key]=entry
                stat=path.stat()
                self.known[path]=((stat.st_mtime_ns,stat.st_size,t.fingerprint(path)),entry)
            except (OSError,ValueError,RuntimeError,TypeError,IndexError,KeyError,AttributeError,RecursionError) as exc:
                self.known.pop(path,None)
                if prof:
                    result[prof.key]=dict(id=prof.key,name=prof.name,kind=prof.kind,status=a.failure(exc),
                                          scene_capable=prof.kind=="terminal",art_status="none")
                    logging.warning("Profile %s: %s",prof.kind,a.failure(exc))
                else:
                    entry=pending_entry(path,"配置无法读取 · 请检查格式或权限")
                    if entry:
                        pending[entry["id"]]=entry
                    logging.debug("Skipped incompatible settings (%s)",type(exc).__name__)
        self.known={path:item for path,item in self.known.items() if path in seen}
        # A known editor installed but not initialized yet: show the next step, never
        # create its directory. Respect the same junction checks as normal detection.
        if general and a.ROAM.is_dir() and not t.linked(a.ROAM):
            for folder in a.ROAM.glob("*/User"):
                path=folder/"settings.json"
                if (folder.parent.name.casefold() in EDITORS and not t.linked(path)
                        and folder.is_dir() and not path.exists()):
                    entry=pending_entry(path,"请先在应用内保存用户设置")
                    pending[entry["id"]]=entry
        self.pending=pending if active else {}
        result.update(plugins.scan(t.Manager(),p,options))
        self.listing=result
        return result
