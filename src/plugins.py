"""Optional, locally detected themes. No executable or third-party plugin loading."""
from dataclasses import dataclass
from pathlib import Path
from hashlib import sha256
import logging
import os
import evidence as ev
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
    legacy_path:Path|None=None

    @property
    def key(self):
        # Preserve the exclusion list and ledger identity across a filename change.
        return "plugin/"+sha256(str(self.legacy_path or self.path).casefold().encode()).hexdigest()[:24]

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
            return ev.Result("等待应用自行退出",reason="WAIT_EXIT")
        if not safe(target.path):
            return "跳过链接或超限配置"
        edit=Adapter(manager,target.key,p if on else None)
        result=self.modify(edit,target.path,p)
        if not on:
            return ev.Result("已关闭","restored","RESTORED")
        return result or ev.Result("已同步" if self.live_reload else "重开生效","verified","COLOR_ONLY",art="palette")

def block(edit,path,start,end,body,anchor=None,create=False,check=None,guard=None):
    """Insert one delimited segment. Revalidate the exact bytes being edited."""
    markers=[(start,end),(start.replace("Inhue","LakeTone"),end.replace("Inhue","LakeTone"))]
    pattern=re.compile("|".join(r"\r?\n"+re.escape(left)+r"\r?\n.*?\r?\n"+re.escape(right)+r"\r?\n"
                                for left,right in markers),re.S)
    original=path.read_bytes().decode("utf-8-sig") if path.exists() else ""
    nl="\r\n" if "\r\n" in original else "\n"
    def read(s):
        match=pattern.search(s)
        if sum(s.count(tag) for pair in markers for tag in pair)!=2*bool(match):
            raise RuntimeError("标记已修改")
        return match[0] if match else None
    def write(s,value):
        if s!=original:
            raise RuntimeError("设置文件同时被修改")
        match=pattern.search(s)
        pos=anchor(s) if anchor and not match else len(s)
        i,j=match.span() if match else (pos,pos)
        out=s[:i]+(value or "")+s[j:]
        if check:
            check(out)
        return out
    rec=edit.m.state.get(edit.name+"/block")
    current=read(original)
    if not rec and current:
        raise RuntimeError("已有同名配色")
    if edit.on:
        if rec and current!=rec["last"]:
            raise RuntimeError("标记已修改")
        if guard:
            guard(pattern.sub("",original))
    value=nl.join(("",start,*body.splitlines(),end,""))
    edit.patch("block",path,read,write,value,create,limit=2_000_000)
def term_colors(p):
    out=palette.terminal(p)
    keys="black red green yellow blue purple cyan white".split()
    return out,[out[k] for k in keys],[out["bright"+k.title()] for k in keys]

@register
class Obsidian(Local):
    id="obsidian"
    label="Obsidian"
    description="按库选用 · 独立 CSS 片段"
    live_reload=True

    def detect(self):
        settings=a.ROAM/"obsidian/obsidian.json"
        if not safe(settings):
            raise ValueError("unsafe registry")
        results=[]
        doc=t.read_json(settings,{})
        vaults=doc.get("vaults",{}) if isinstance(doc,dict) else {}
        if not isinstance(vaults,dict):
            raise ValueError("invalid registry")
        for info in vaults.values():
            value=info.get("path") if isinstance(info,dict) else None
            if not isinstance(value,str) or not value or "\x00" in value:
                continue
            root=Path(value)/".obsidian"
            path=root/"snippets/inhue.css"
            try:
                if safe(path) and root.is_dir():
                    results.append(Target(path," · "+root.parent.name,path.with_name("laketone.css")))
            except (OSError,ValueError):
                continue
        return results

    def modify(self,edit,path,p):
        import obsidian_theme
        return obsidian_theme.update(edit,path,p,safe)

@register
class Typora(Local):
    id="typora"
    label="Typora"
    description="屏幕场景与编辑区配色"
    def detect(self):
        folder=a.ROAM/"Typora/themes"
        return [Target(folder/"base.user.css")] if folder.is_dir() and not t.linked(folder) else []

    def modify(self,edit,path,p):
        d=p[p["mode"]]
        css=(":root { --bg-color: %(surface)s; --text-color: %(ink)s; --primary-color: %(accent)s; "
             "--side-bar-bg-color: %(panel)s; --select-text-bg-color: %(selection)s; "
             "--item-hover-bg-color: %(accent_soft)s; --border-color: %(border)s; }\n"
             "body, #write { background-color: %(surface)s; color: %(ink)s; }\n"
             "#write pre { background-color: %(elevated)s; }\n"
             "#write blockquote { border-left-color: %(tertiary)s; color: %(secondary)s; }\n"
             "#write a { color: %(accent)s; }" % d)

        full=edit.on and p.get("_scene_follow") is True
        guard=None
        if full:
            # https://support.typora.io/Backgound/ : content is the canvas, #write
            # is the reading surface. Never modify documents or print styling.
            _check_colors(d)
            shade=", ".join(map(str,a.rgb(d["surface"])))
            css=("@media screen and (forced-colors: none) {\n"+css+"\n"
                 "content { background-color: "+d["canvas"]+"; background-image: "+a.scene_uri(p)+";\n"
                 "  background-size: cover; background-position: center; background-repeat: no-repeat; }\n"
                 "#write { background-color: rgba("+shade+", 0.57); }\n}\n")
            def guard(s):
                if re.search(r"(?is)\bbackground(?:-image)?\s*:[^;{}]*\b(?:url|image-set)\s*\(",s):
                    raise RuntimeError("已有自定义背景")
        block(edit,path,"/* Inhue begin */","/* Inhue end */",css,create=True,guard=guard)
        return ev.Result("场景已写入 · 重开 Typora 后确认","verified","CHECK_EDITOR","reopen","written") if full else ev.Result("仅配色 · 重开生效","verified","COLOR_ONLY",art="palette")

@register
class WezTerm(Local):
    id="wezterm"
    label="WezTerm"
    description="原生背景图与终端配色"
    live_reload=True
    def detect(self):
        paths=[a.USER/".config/wezterm/wezterm.lua",a.USER/".wezterm.lua"]
        if os.getenv("XDG_CONFIG_HOME"):
            paths.insert(0,Path(os.environ["XDG_CONFIG_HOME"])/"wezterm/wezterm.lua")
        if os.getenv("WEZTERM_CONFIG_FILE"):
            candidate=Path(os.environ["WEZTERM_CONFIG_FILE"])
            if candidate.name.casefold() not in ("wezterm.lua",".wezterm.lua"):
                raise ValueError("choose custom config")
            paths.insert(0,candidate)
        return existing(*dict.fromkeys(paths))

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
        body+=('split = "%(border)s", scrollbar_thumb = "%(muted)s", tab_bar = { background = "%(canvas)s", '
               'active_tab = { bg_color = "%(elevated)s", fg_color = "%(accent)s" }, '
               'inactive_tab = { bg_color = "%(panel)s", fg_color = "%(secondary)s" } }, ' % p[p["mode"]])
        body+="ansi = {"+", ".join(map(json.dumps,normal))+"}, brights = {"+", ".join(map(json.dumps,bright))+"} }"

        full=edit.on and p.get("_scene_follow") is True
        guard=None
        if full:
            # Official layer schema: https://wezterm.org/config/lua/config/background.html
            # Never run Lua, import the user's modules or accept paths from that file.
            _check_colors(p[p["mode"]])
            _check_colors({k:v for k,v in d.items() if k!="name"})
            image=a.native_scene(p).as_posix()
            if any(ord(c)<32 or ord(c)==127 for c in image):
                raise ValueError("unsupported Lua path")
            body+=('\nconfig.background = {\n  { source = { File = '+json.dumps(image,ensure_ascii=False)+
                   ' },\n    width = "Cover", height = "Cover", horizontal_align = "Center",'
                   ' vertical_align = "Middle",\n    repeat_x = "NoRepeat", repeat_y = "NoRepeat" },\n}')
            def guard(s):
                # Only the documented straight-line config table / config_builder form.
                # Do not take over a hand-selected image or combine old and new APIs.
                anchor(s)
                forms=re.findall(r"(?m)^local[ \t]+config[ \t]*=[ \t]*"
                                 r"(?:\{[ \t]*\}|wezterm\.config_builder\([ \t]*\))"
                                 r"[ \t]*;?[ \t]*(?:--[^\r\n]*)?\r?$",s)
                if (len(forms)!=1 or re.search(r"\[=*\[",s)
                        or len(re.findall(r"(?m)^[ \t]*(?:local\s+)?config\s*=",s))!=1):
                    raise ValueError("unsupported Lua shape")
                if re.search(r"\b(?:background|window_background(?:_image(?:_hsb)?|_opacity|_gradient)|colors)\b"
                             r"""(?:["']\s*\])?\s*=""",s):
                    raise RuntimeError("已有自定义主题")
        def static_only(s):
            if guard:
                guard(s)
            clean=[x.strip() for x in s.splitlines() if x.strip() and not x.strip().startswith("--")]
            if clean and re.fullmatch(r"""local\s+wezterm\s*=\s*require\s*\(?\s*['"]wezterm['"]\s*\)?\s*;?""",clean[0]):
                clean.pop(0)
            if (len(clean)<2 or not re.fullmatch(r"local\s+config\s*=\s*(?:\{\s*\}|wezterm\.config_builder\(\s*\))\s*;?",clean[0])
                    or not re.fullmatch(r"return\s+config\s*;?",clean[-1])
                    or any(not re.fullmatch(r"config\.(?:font_size|initial_cols|initial_rows|line_height)\s*=\s*\d+(?:\.\d+)?\s*;?",x)
                           for x in clean[1:-1]) or re.search(r"\[=*\[",s)):
                raise ValueError("unsupported Lua shape")
        block(edit,path,"-- Inhue begin","-- Inhue end",body,anchor,guard=static_only)
        return ev.Result("场景已写入 · 等待 WezTerm 重载","verified","CHECK_RELOAD","reload","written") if full else ev.Result("仅配色 · 等待重载","verified","COLOR_ONLY",art="palette")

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
        body+=('\n[colors.search.matches]\nbackground = "%(accent_soft)s"\nforeground = "%(ink)s"\n'
               '[colors.search.focused_match]\nbackground = "%(tertiary)s"\nforeground = "%(surface)s"' % p[p["mode"]])
        for group,values in (("normal",normal),("bright",bright)):
            body+="\n[colors."+group+"]"
            for name,value in zip("black red green yellow blue magenta cyan white".split(),values):
                body+='\n'+name+' = "'+value+'"'
        if edit.on and not edit.m.state.get(edit.name+"/block") and "colors" in tomllib.loads(path.read_text("utf-8-sig")):
            return "已有内联色表，保留原样"
        block(edit,path,"# Inhue begin","# Inhue end",body,check=tomllib.loads)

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
                "selected_background_color":d["accent_soft"],"selected_foreground_color":d["ink"],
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
                "Line number margin":{"fgColor":"muted","bgColor":"panel"},
                "Current line background colour":{"bgColor":"elevated"},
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

# These IDs support rendered artwork, not just a background color setting.
scene_ids=frozenset({"wezterm","typora","obsidian"})


def _check_colors(d):
    if not all(isinstance(v,str) and re.fullmatch(r"#[0-9a-fA-F]{6}",v) for v in d.values()):
        raise ValueError("invalid color")


def _restore_needed(plugin,manager):
    # A restricted artwork session does not inspect unrelated palette profiles.
    if plugin.id=="notepad":
        return any(k.startswith("plugin/") and k.endswith("/styles") for k in manager.state)
    paths={"alacritty":"alacritty/alacritty.toml","everything":"Everything/Everything.ini"}
    if plugin.id in paths:
        key=Target(a.ROAM/paths[plugin.id]).key+"/"
        return any(k.startswith(key) for k in manager.state)
    return False


def chosen_target(kind,folder):
    """Only folders explicitly picked via host UI, no traversal of vault contents."""
    folder=Path(folder)
    if (not folder.is_absolute() or ".." in folder.parts or t.linked(folder)
            or not folder.is_dir() or not folder.name):
        raise ValueError("unsafe folder")
    if kind=="typora":
        if folder.name.casefold()!="themes" or not any(
                safe(folder/f) and (folder/f).is_file()
                for f in ("github.css","night.css","base.user.css","newsprint.css")):
            raise ValueError("not a Typora user themes folder")
        target=Target(folder/"base.user.css"," · "+folder.parent.name)
    elif kind=="obsidian":
        marker=folder/"app.json"
        if (not folder.name.startswith(".") or not safe(marker) or not marker.is_file()
                or not isinstance(t.read_json(marker,None),dict)):
            raise ValueError("not a vault configuration folder")
        path=folder/"snippets/inhue.css"
        target=Target(path," · "+folder.parent.name,path.with_name("laketone.css"))
    elif kind=="wezterm":
        path=folder/"wezterm.lua"
        if not path.is_file():
            raise ValueError("not a WezTerm config folder")
        target=Target(path," · "+folder.name)
    else:
        raise ValueError("unknown application")
    if not safe(target.path):
        raise ValueError("unsafe destination")
    return target

def destinations(plugin,options):
    try:
        targets={d.key:d for d in plugin.detect()}
    except (ValueError,OSError):
        if not any(r.get("app")==plugin.id for r in options.get("locations",{}).values()):
            raise
        targets={}
    for key,entry in options.get("locations",{}).items():
        if entry.get("app")!=plugin.id:
            continue
        try:
            dest=chosen_target(plugin.id,entry["folder"])
            if dest.key!=key or str(Path(entry["folder"]).stat().st_ino)!=entry.get("inode"):
                raise ValueError("location identity changed")
        except (OSError,ValueError):
            targets.pop(key,None)
            continue
        targets[key]=dest
    return list(targets.values())

def probe(options):
    """Read-only hints. No receipts, asset generation or application writes."""
    rows={}
    for key in sorted(scene_ids):
        plugin=REGISTRY[key]
        try:
            targets=destinations(plugin,options)
            if any(row.get("app")==key and saved not in {d.key for d in targets}
                   for saved,row in options.get("locations",{}).items()):
                rows[key]=dict(app=key,label=plugin.label,detail="已选目录失效 · 请重新选择")
                if not targets:
                    continue
            if targets:
                for dest in targets:
                    rows[dest.key]=dict(app=key,label=plugin.label+dest.suffix,
                                       detail="候选配置 · 等待选择" if len(targets)>1 and key!="obsidian" else "已找到配置 · 未试写")
                continue
            hint={"typora":"偏好设置 → 外观 → 打开主题文件夹",
                  "obsidian":"打开测试库，选择配置目录 · 图片可能随库同步",
                  "wezterm":"先保存配置，或选择 wezterm.lua 所在目录"}[key]
        except (ValueError,OSError,TypeError,AttributeError):
            hint="配置访问受限或格式异常 · 检查路径和权限"
        rows[key]=dict(app=key,label=plugin.label,detail=hint)
    return rows



def scan(manager,p,options,*,only=None):
    result={}
    running={(x.info["name"] or "").lower() for x in psutil.process_iter(["name"])}
    art=options.get("scene_follow") is True
    general=options.get("discover",not art) is True
    for plugin in tuple(REGISTRY.values()):
        if not plugin.dynamic or (only and only[0]!=plugin.id):
            continue
        capable=plugin.id in scene_ids
        active=general or (art and capable)
        if not active and not capable and not _restore_needed(plugin,manager):
            continue
        try:
            items=destinations(plugin,options)
        except (ValueError,OSError,TypeError,AttributeError,ElementTree.ParseError) as exc:
            logging.warning("Detection skipped %s (%s)",plugin.id,type(exc).__name__)
            continue
        for destination in items:
            key=destination.key
            if (only and only[1]!=key) or key in result:
                continue
            if not active and not any(k.startswith(key+"/") for k in manager.state):
                continue
            on=bool(p and active and key not in options.get("excluded",[]))
            if plugin.id in ("typora","wezterm") and (len(items)>1 or plugin.id in options.get("chosen",{})) and on:
                choice=options.get("chosen",{}).get(plugin.id)
                if choice!=key:
                    result[key]=dict(id=key,name=plugin.label+" · "+destination.path.parent.name,kind="plugin",
                                     plugin=plugin.id,status="多个配置 · 请在画面管理中选择",live=False,
                                     scene_capable=True,**ev.fields(ev.Result("",reason="CHOOSE"),None,"editor",False))
                    continue
            manager.destination=destination
            vault_selected=None
            whole=art
            try:
                if plugin.id=="obsidian":
                    import obsidian_theme
                    legacy=obsidian_theme.selected(manager,destination,options,safe)
                    choices=options.get("obsidian_vaults",{})
                    if options.get("strict_identity") and not any(k.startswith(key+"/") for k in manager.state):
                        legacy=isinstance(choices,dict) and choices.get(key) is True and key not in options.get("excluded",[])
                    explicit=key not in options.get("excluded",[]) and isinstance(choices,dict) and choices.get(key) is True
                    # A legacy header receipt / stale enabled snippet is not a
                    # grant to embed a full-page image into a synchronized vault.
                    whole=art and explicit
                    vault_selected=explicit if art else legacy
                    on=bool(on and (whole or (general and legacy)))
                q=p if on else None
                if on and capable:
                    if whole and not p.get("scene"):
                        raise ValueError("missing scene")
                    q=dict(p,_scene_follow=whole)
                if not on and any(k.startswith(key+"/") for k in manager.state):
                    # Restorers read their actual values exclusively from the ledger.
                    # A missing export must not prevent restoration.
                    q=p or palette.scheme(dict(seed="#606060",mode="dark"))
                state=(plugin.apply if on else plugin.restore)(manager,q,running)
            except Exception as exc:
                state=a.failure(exc)
                logging.warning("%s: %s",plugin.id,state)
            scope={"obsidian":"note" if whole and on else "header","typora":"editor",
                   "wezterm":"terminal"}.get(plugin.id,"palette")
            row=ev.fields(state,p,scope,on)
            if key in options.get("excluded",[]):
                row.update(permission="excluded")
            if plugin.id=="obsidian" and not vault_selected and not any(k.startswith(key+"/") for k in manager.state) and not on and p:
                row.update(reason="EXCLUDED" if row["permission"]=="excluded" else "SELECT_VAULT")
            result[key]=dict(id=key,name=plugin.label+destination.suffix,kind="plugin",
                             status=state,live=plugin.live_reload,plugin=plugin.id,
                             scene_capable=capable,**row)
            if vault_selected is not None:
                result[key]["vault_selected"]=vault_selected
                if state=="已关闭" and not vault_selected and p and active:
                    result[key]["status"]="未选用此库 · 开启后安装片段"
                elif on and art and not whole and row["write"]=="verified":
                    result[key].update(status="旧版顶栏片段 · 勾选此库后同步整页",art_status="none")
    return result
