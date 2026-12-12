"""Optional, locally detected themes. No executable or third-party plugin loading."""
from dataclasses import dataclass
from pathlib import Path
from hashlib import sha256
import logging
import json
import re
import tomllib
from xml.etree import ElementTree
import psutil
import adapters as a
from adapter_base import BaseAdapter, Adapter, register, REGISTRY
import targets as t
import palette

@dataclass(frozen=True)
class Target:
    path:Path
    suffix:str=""

    @property
    def key(self):
        return "plugin/"+sha256(str(self.path).casefold().encode()).hexdigest()[:24]

def safe(path):
    if not path.is_absolute() or str(path).startswith("\\\\") or ".." in path.parts:
        return False
    return not t.linked(path) and (not path.exists() or (path.is_file() and path.stat().st_size<=2_000_000))

def existing(*paths):
    return [Target(p) for p in paths if safe(p) and p.is_file()]

class Local(BaseAdapter):
    dynamic=True
    process=None

    def apply(self,manager,p,running):
        return self.run(manager,p,running,True)

    def restore(self,manager,p,running):
        return self.run(manager,p,running,False)

    def run(self,manager,p,running,on):
        target=manager.destination
        owned=any(k.startswith(target.key+"/") for k in manager.state)
        if not on and not owned:
            return "已关闭"
        if self.process and self.process in running:
            return "等待应用自行退出"
        if not safe(target.path):
            return "跳过链接或超限配置"
        edit=Adapter(manager,target.key,p if on else None)
        result=self.modify(edit,target.path,p)
        return (result or ("已同步" if self.live_reload else "重开生效")) if on else "已关闭"

def block(edit,path,start,end,body,anchor=None,create=False,check=None):
    """Insert a single delimited segment and remember only that segment."""
    pattern=re.compile(r"\r?\n"+re.escape(start)+r"\r?\n.*?\r?\n"+re.escape(end)+r"\r?\n",re.S)
    original=path.read_bytes().decode("utf-8-sig") if path.exists() else ""
    nl="\r\n" if "\r\n" in original else "\n"
    def read(s):
        match=pattern.search(s)
        if s.count(start)!=int(bool(match)) or s.count(end)!=int(bool(match)):
            raise RuntimeError("标记已修改")
        return match[0] if match else None
    def write(s,value):
        match=pattern.search(s)
        pos=anchor(s) if anchor and not match else len(s)
        i,j=match.span() if match else (pos,pos)
        out=s[:i]+(value or "")+s[j:]
        if check:
            check(out)
        return out
    if not edit.m.state.get(edit.name+"/block") and read(original):
        raise RuntimeError("已有同名配色")
    value=nl.join(("",start,*body.splitlines(),end,""))
    edit.patch("block",path,read,write,value,create)

def term_colors(p):
    out=palette.terminal(p)
    keys="black red green yellow blue purple cyan white".split()
    return out,[out[k] for k in keys],[out["bright"+k.title()] for k in keys]

@register
class Obsidian(Local):
    id="obsidian"
    label="Obsidian"
    description="库内独立 CSS 片段"
    live_reload=True

    def detect(self):
        settings=a.ROAM/"obsidian/obsidian.json"
        if not safe(settings):
            return []
        results=[]
        for info in t.read_json(settings,{}).get("vaults",{}).values():
            if not isinstance(info,dict) or not info.get("path"):
                continue
            root=Path(info["path"])/".obsidian"
            path=root/"snippets/laketone.css"
            if safe(path) and root.is_dir():
                results.append(Target(path," · "+root.parent.name))
        return results

    def modify(self,edit,path,p):
        data=p[p["mode"]]
        variables={"background-primary":"surface","background-secondary":"panel",
                   "text-normal":"ink","text-muted":"secondary","interactive-accent":"accent",
                   "text-on-accent":"surface","text-accent":"accent","link-color":"accent",
                   "text-selection":"selection","background-modifier-hover":"selection"}
        css="/* LakeTone */\nbody.theme-dark, body.theme-light {\n"
        css+="".join(f"  --{key}: {data[role]};\n" for key,role in variables.items())+"}\n"
        edit.patch("snippet",path,lambda s:s,lambda s,v:v,css,True)
        if edit.on:
            appearance=path.parent.parent/"appearance.json"
            if not safe(appearance) or "laketone" not in t.read_json(appearance,{}).get("enabledCssSnippets",[]):
                return "外观 → CSS 片段启用 laketone"

@register
class Typora(Local):
    id="typora"
    label="Typora"
    description="编辑器及侧栏"
    def detect(self):
        folder=a.ROAM/"Typora/themes"
        return [Target(folder/"base.user.css")] if folder.is_dir() and not t.linked(folder) else []

    def modify(self,edit,path,p):
        d=p[p["mode"]]
        css=(":root { --bg-color: %(surface)s; --text-color: %(ink)s; --primary-color: %(accent)s; "
             "--side-bar-bg-color: %(panel)s; --select-text-bg-color: %(selection)s; }\n"
             "body, #write { background-color: %(surface)s; color: %(ink)s; }\n"
             "#write a { color: %(accent)s; }" % d)
        block(edit,path,"/* LakeTone begin */","/* LakeTone end */",css,create=True)

@register
class WezTerm(Local):
    id="wezterm"
    label="WezTerm"
    description="Lua 配色段"
    live_reload=True
    def detect(self):
        return existing(a.USER/".config/wezterm/wezterm.lua",a.USER/".wezterm.lua")[:1]

    def modify(self,edit,path,p):
        def anchor(s):
            match=re.search(r"(?m)^return[ \t]+config[ \t]*;?\s*\Z",s)
            if not match or not re.search(r"(?m)^local\s+config\s*=",s):
                raise ValueError("unsupported Lua shape")
            return match.start()
        d,normal,bright=term_colors(p)
        body=('config.colors = { foreground = "%(foreground)s", background = "%(background)s", '
              'cursor_bg = "%(cursorColor)s", cursor_fg = "%(background)s", '
              'selection_fg = "%(foreground)s", selection_bg = "%(selectionBackground)s", ' % d)
        body+="ansi = {"+", ".join(map(json.dumps,normal))+"}, brights = {"+", ".join(map(json.dumps,bright))+"} }"
        block(edit,path,"-- LakeTone begin","-- LakeTone end",body,anchor)

@register
class Alacritty(Local):
    id="alacritty"
    label="Alacritty"
    description="终端与 ANSI 色表"
    live_reload=True
    def detect(self):
        return existing(a.ROAM/"alacritty/alacritty.toml")

    def modify(self,edit,path,p):
        d,normal,bright=term_colors(p)
        body=('[colors.primary]\nbackground = "%(background)s"\nforeground = "%(foreground)s"\n'
              '[colors.cursor]\ncursor = "%(cursorColor)s"\ntext = "%(background)s"\n'
              '[colors.selection]\nbackground = "%(selectionBackground)s"\ntext = "%(foreground)s"' % d)
        for group,values in (("normal",normal),("bright",bright)):
            body+="\n[colors."+group+"]"
            for name,value in zip("black red green yellow blue magenta cyan white".split(),values):
                body+='\n'+name+' = "'+value+'"'
        if edit.on and not edit.m.state.get(edit.name+"/block") and "colors" in tomllib.loads(path.read_text("utf-8-sig")):
            return "已有内联色表，保留原样"
        block(edit,path,"# LakeTone begin","# LakeTone end",body,check=tomllib.loads)

@register
class Everything(Local):
    id="everything"
    label="Everything"
    description="结果列表与选中项"
    process="everything.exe"

    def detect(self):
        return existing(a.ROAM/"Everything/Everything.ini")

    def modify(self,edit,path,p):
        d=p[p["mode"]]
        colors={"normal_background_color":d["surface"],"normal_foreground_color":d["ink"],
                "selected_background_color":d["selection"],"selected_foreground_color":d["ink"],
                "highlighted_foreground_color":d["accent"]}
        text=path.read_text("utf-8-sig")
        if len(re.findall(r"(?mi)^\[Everything\]\s*$",text))!=1:
            raise ValueError("unknown INI")
        for key in colors:
            if len(re.findall("(?mi)^"+key+"[ \t]*=",text))>1:
                raise ValueError("duplicate INI key")
        for k in (colors if edit.on else reversed(colors)):
            edit.item(path,k,colors[k],"Everything")

@register
class Notepad(Local):
    id="notepad"
    label="Notepad++"
    description="当前本地主题的编辑器颜色"
    process="notepad++.exe"

    def detect(self):
        root=a.ROAM/"Notepad++"
        config=root/"config.xml"
        if config.is_file() and safe(config):
            doc=ElementTree.parse(config)
            item=doc.find(".//GUIConfig[@name='stylerTheme']")
            if item is not None and item.get("path"):
                path=Path(item.get("path"))
                if path.parent in (root,root/"themes") and path.suffix.lower()==".xml":
                    return existing(path)
                return []
        return existing(root/"stylers.xml")

    def modify(self,edit,path,p):
        styles={"Default Style":{"fgColor":"ink","bgColor":"surface"},
                "Selected text colour":{"bgColor":"selection"},
                "Line number margin":{"fgColor":"secondary","bgColor":"panel"},
                "Current line background colour":{"bgColor":"panel"},
                "Caret colour":{"fgColor":"accent"}}
        def fields(s):
            doc=ElementTree.fromstring(s)
            if doc.find(".//GlobalStyles") is None:
                raise ValueError("unrecognized XML")
            seen=set()
            for m in re.finditer(r'<!--.*?-->|<WidgetStyle\b[^>]*>',s,re.S):
                if m[0].startswith("<!--"):
                    continue
                key=re.search(r'\bname="([^"]+)"',m[0])
                if not key or key[1] not in styles:
                    continue
                for attr,role in styles[key[1]].items():
                    v=re.search(r'\b'+attr+r'="([0-9a-fA-F]{6})"',m[0])
                    if v:
                        field=key[1]+"/"+attr
                        if field in seen:
                            raise ValueError("duplicate style")
                        seen.add(field)
                        yield field,role,v[1],m.start()+v.start(1)
        def read(s):
            return {key:value for key,role,value,i in fields(s)}
        def write(s,values):
            for key,role,value,i in fields(s):
                s=s[:i]+values[key]+s[i+6:]
            return s
        text=path.read_bytes().decode("utf-8-sig")
        values={key:p[p["mode"]][role][1:] for key,role,value,i in fields(text)}
        if "Default Style/bgColor" not in values:
            raise ValueError("unsupported style")
        edit.patch("styles",path,read,write,values)

def scan(manager,p,options):
    result={}
    running={(x.info["name"] or "").lower() for x in psutil.process_iter(["name"])}
    for plugin in tuple(REGISTRY.values()):
        if not plugin.dynamic:
            continue
        try:
            destinations=plugin.detect()
        except (ValueError,OSError,TypeError,AttributeError,ElementTree.ParseError) as exc:
            logging.warning("Detection skipped %s (%s)",plugin.id,type(exc).__name__)
            continue
        for destination in destinations:
            key=destination.key
            if key in result:
                continue
            on=bool(p and options.get("discover",True) and key not in options.get("excluded",[]))
            manager.destination=destination
            try:
                q=a.tailored(p,"auto/"+key) if on else None
                if not on and any(k.startswith(key+"/") for k in manager.state):
                    # Restorers read their actual values exclusively from the ledger.
                    # A missing export must not prevent restoration.
                    q=p or palette.scheme(dict(seed="#606060",mode="dark"))
                state=(plugin.apply if on else plugin.restore)(manager,q,running)
            except Exception as exc:
                state=a.failure(exc)
                logging.warning("%s: %s",plugin.id,state)
            result[key]=dict(id=key,name=plugin.label+destination.suffix,kind="plugin",
                             status=state,live=plugin.live_reload,plugin=plugin.id)
    return result
