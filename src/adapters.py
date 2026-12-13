"""Theme adapters for programs installed on this PC. Only appearance fields are managed."""
import json
from functools import lru_cache
import os
import re
import logging
from evidence import Result, proof
from pathlib import Path
import psutil
import yaml
import palette
import targets as t

LOCAL=Path(os.environ["LOCALAPPDATA"])
ROAM=Path(os.environ["APPDATA"])
USER=Path.home()
LABELS={
    "codex":("Codex 桌面配色","仅独立配色配置 · 不改 ChatGPT 聊天背景"),
    "terminal":("Windows Terminal","场景背景、光标与 ANSI 16 色"),
    "obs":("OBS Studio","预览区、停靠面板、按钮与列表"),
    "git":("Git Bash / mintty","终端色表 · 开启画面联动后附场景"),
    "console":("CMD / Windows PowerShell","经典控制台背景与字符色表"),
    "idle":("Python IDLE","语法高亮、选区、行号与输出"),
    "flclash":("FlClash","Material 主题主色"),
    "verge":("Clash Verge","侧栏、文字、操作色与状态色"),
    "antigravity":("Antigravity","原生背景、文字和强调色"),
    "powertoys":("PowerToys","FancyZones 分区与聚光灯"),
    "chrome":("Google Chrome","仅系统配色 · 新标签页图片需手动加载主题"),
    "office":("Word / Excel / PowerPoint","可选的文档配色，不修改现有文件"),
    "windows":("Windows","应用底色、任务栏与系统强调色"),
    "frames":("其他桌面应用","系统绘制的标题栏、文字与边框"),
}

def tailored(p,name):
    """All adapters consume the same wallpaper palette."""
    return p

def rgb(value):
    return bytes.fromhex(value[1:])

def blend(a,b,amount):
    return "#"+bytes(round(x+(y-x)*amount) for x,y in zip(rgb(a),rgb(b))).hex().upper()

def antigravity_surfaces(p):
    fields={"userSettings.themeMode":"THEME_MODE_"+p["mode"].upper()}
    for mode in ("dark","light"):
        colors=p[mode]
        prefix="userSettings.customThemeSeeds"+mode.title()+"."
        fields[prefix+"background"]=colors["surface"]
        fields[prefix+"foregroundOverride"]=colors["ink"]
        fields[prefix+"preset"]=""
    return fields

def colorref(value):
    return int.from_bytes(rgb(value),"little")

def console(p):
    a=palette.terminal(p)
    order="background blue green cyan red purple yellow foreground brightBlack brightBlue brightGreen brightCyan brightRed brightPurple brightYellow brightWhite".split()
    colors={f"ColorTable{i:02d}":t.dw(colorref(a[key])) for i,key in enumerate(order)}
    colors.update(ScreenColors=t.dw(7),PopupColors=t.dw(0x17),CursorColor=t.dw(colorref(a["cursorColor"])))
    keys=["Console"]
    for suffix in [r"%SystemRoot%_System32_WindowsPowerShell_v1.0_powershell.exe",
                   r"%SystemRoot%_SysWOW64_WindowsPowerShell_v1.0_powershell.exe"]:
        path="Console\\"+suffix
        if t.reg_get(path,"ScreenColors"):
            keys.append(path)
    return {k+"|"+name:value for k in keys for name,value in colors.items()}

def obs(p):
    dark=p["mode"]=="dark"
    d=p[p["mode"]]
    values={}
    # Extend the five shared backgrounds into Yami's eight neutral levels.
    greys=[blend(d["border"],d["ink"],amount) for amount in (.30,.20,.10)]
    greys.extend(d[k] for k in ("border","elevated","panel","surface","canvas"))
    for i,value in enumerate(greys,1):
        values["grey"+str(i)]=value
    for i,amount in enumerate((0,.25,.5,.75,1),1):
        values["white"+str(i)]=blend(d["ink"],d["muted"],amount)
    for i,value in enumerate(p["windows"][1:6],1):
        values["blue"+str(i)]=value
    values.update(bg_window=d["surface"],bg_base=d["panel"],bg_preview=d["canvas"],
                  primary=d["accent"],primary_light=p["windows"][2],primary_dark=p["windows"][5],
                  list_item_bg_selected=d["selection"],list_item_bg_hover=d["accent_soft"],
                  palette_highlight=d["selection"],palette_highlightedText=d["ink"],
                  palette_link=d["tertiary"],input_border_focus=d["accent"],button_border_focus=d["accent"],
                  text=d["ink"],text_muted=d["secondary"],text_inactive=d["muted"])
    return ("@OBSThemeMeta {\n    name: 'Inhue';\n    id: 'local.inhue.Yami';\n"
            "    extends: 'com.obsproject.Yami';\n    author: 'Inhue';\n"
            "    dark: '"+str(dark).lower()+"';\n}\n\n@OBSThemeVars {\n"+
            "".join(f"    --{k}: {v};\n" for k,v in values.items())+"}\n")

def mintty(p):
    a=palette.terminal(p)
    pairs={"ForegroundColour":a["foreground"],"BackgroundColour":a["background"],
           "CursorColour":a["cursorColor"],"HighlightBackgroundColour":a["selectionBackground"]}
    for k in "black red green yellow blue purple cyan white".split():
        key="Magenta" if k=="purple" else k.title()
        pairs[key]=a[k]
        pairs["Bold"+key]=a["bright"+k.title()]
    return "".join(k+"="+",".join(map(str,rgb(v)))+"\n" for k,v in pairs.items())

def idle(p):
    d=p[p["mode"]]
    b,f=d["surface"],d["ink"]
    colors={"normal":(f,b),"keyword":(d["tertiary"],b),"builtin":(d["accent"],b),
            "comment":(d["secondary"],b),"string":(d["added"],b),"definition":(d["accent"],b),
            "hilite":(f,d["selection"]),"break":(b,d["warning"]),"hit":(b,d["accent"]),
            "error":(b,d["removed"]),"context":(f,d["border"]),
            "linenumber":(d["muted"],d["panel"]),"stdout":(d["info"],b),
            "stderr":(d["removed"],b),"console":(d["skill"],b)}
    return ("[Inhue]\n"+"".join(f"{k}-foreground = {fg}\n{k}-background = {bg}\n"
            for k,(fg,bg) in colors.items())+"cursor-foreground = "+d["accent"]+"\n")

def office(p):
    d=p["light"]
    colors=dict(dk1=p["dark"]["canvas"],lt1=d["canvas"],dk2=p["dark"]["panel"],lt2=d["panel"],
                accent1=d["accent"],accent2=d["tertiary"],accent3=d["added"],
                accent4=d["warning"],accent5=d["removed"],accent6=d["info"],
                hlink=d["accent"],folHlink=d["skill"])
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<a:clrScheme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="Inhue">\n'+
            "".join(f'  <a:{k}><a:srgbClr val="{v[1:]}"/></a:{k}>\n' for k,v in colors.items())+
            '</a:clrScheme>\n')

def chromium(p):
    d=p[p["mode"]]
    names={"frame":"canvas","frame_inactive":"surface","toolbar":"panel","tab_text":"ink",
           "tab_background_text":"secondary","bookmark_text":"ink","ntp_background":"canvas",
           "ntp_text":"ink","ntp_link":"accent","toolbar_button_icon":"accent",
           "omnibox_background":"elevated","omnibox_text":"ink","button_background":"accent_soft"}
    return {"manifest_version":3,"version":"1.0","name":"Inhue",
            "theme":{"colors":{k:list(rgb(d[v])) for k,v in names.items()}}}


def native_scene(p):
    """One local, content-addressed master. Never dereference a path supplied by a profile."""
    import scene
    if not p.get("scene"):
        raise ValueError("missing scene")
    root=t.DATA/"scenes"
    if not root.is_absolute() or str(root).startswith("\\\\") or ".." in root.parts:
        raise OSError("nonlocal scene cache")
    path=scene.ensure_asset(p,root,size=(1440,900),variant="terminal")
    if p.get("scene_asset") and Path(p["scene_asset"])!=path:
        raise ValueError("inconsistent scene asset")
    return path


@lru_cache(maxsize=4)
def _scene_uri(key):
    """Prefer true colour, with a bounded indexed fallback for CSS surfaces."""
    import scene
    from PIL import Image
    from io import BytesIO
    from base64 import b64encode
    # Recreate from the same recipe; never embed a path, a copied source picture
    # or arbitrary bytes from a writable cache into a synced vault.
    master=scene.render(json.loads(key),size=(1440,900),variant="terminal")
    small=master.resize((960,600),Image.Resampling.LANCZOS)
    buf=BytesIO()
    small.save(buf,format="PNG",optimize=True)
    if buf.tell()>620000:
        # Pillow applies error diffusion when mapping to an explicit palette.
        indexed=small.quantize(palette=small.quantize(colors=256),dither=Image.Dither.FLOYDSTEINBERG)
        buf=BytesIO()
        indexed.save(buf,format="PNG")
    if len(buf.getvalue())>620000:
        raise ValueError("CSS scene too large")
    return 'url("data:image/png;base64,'+b64encode(buf.getvalue()).decode("ascii")+'")'


def scene_uri(p):
    keys=("seed","secondary","mode","style","scene","dark","light")
    if not p.get("scene"):
        raise ValueError("missing scene")
    return _scene_uri(json.dumps({k:p.get(k) for k in keys},sort_keys=True,allow_nan=False))


def export_chromium(p,folder):
    """A local MV3 theme, never an installed extension. Publish PNG before manifest.

    https://developer.chrome.com/docs/extensions/develop/ui/themes
    """
    from hashlib import sha256
    if folder!=t.DATA/"Chromium" or t.linked(folder):
        raise OSError("unsafe theme folder")
    manifest=folder/"manifest.json"
    if t.linked(manifest):
        raise OSError("symbolic link")
    old=manifest.read_bytes() if manifest.is_file() else None
    data=chromium(p)
    name=None
    if p.get("scene"):
        asset=native_scene(p)
        raw=asset.read_bytes()
        name="inhue-"+sha256(raw).hexdigest()+".png"
        dest=folder/name
        if t.linked(dest):
            raise OSError("symbolic link")
        if not dest.exists():
            t.atomic(dest,raw,create_only=True)
        if dest.stat().st_size!=len(raw) or dest.read_bytes()!=raw:
            raise RuntimeError("浏览器图像已被手动修改")
        data["version"]="1.2."+str(int(name[6:10],16))+"."+str(int(name[10:14],16))
        data["theme"]["images"]={"theme_ntp_background":name}
        data["theme"]["properties"]={"ntp_background_alignment":"center",
                                       "ntp_background_repeat":"no-repeat"}
    payload=(json.dumps(data,ensure_ascii=False,indent=2)+"\n").encode("utf-8")
    if payload==old:
        return
    t.atomic(manifest,payload,old,create_only=old is None)
    if manifest.read_bytes()!=payload:
        raise OSError("manifest readback mismatch")
    # Retire only the superseded, byte-identical generated copy in our own folder.
    if old:
        try:
            before=json.loads(old)
            prev=before["theme"]["images"]["theme_ntp_background"]
            if (before.get("name")=="Inhue" and isinstance(prev,str) and prev!=name
                    and re.fullmatch(r"inhue-[0-9a-f]{64}\.png",prev)):
                path=folder/prev
                if (not t.linked(path) and path.is_file() and path.stat().st_size<5_000_000
                        and sha256(path.read_bytes()).hexdigest()==prev[6:-4]):
                    path.unlink()
        except (OSError,TypeError,ValueError,KeyError,RecursionError):
            pass


from adapter_base import BaseAdapter,register,REGISTRY,Adapter

class Builtin(BaseAdapter):
    @property
    def label(self):
        return LABELS[self.id][0]

    @property
    def description(self):
        return LABELS[self.id][1]

    def detect(self):
        path=self.config()
        return path is None or (not t.linked(path) and path.is_file())

    def config(self):
        return None

    def apply(self,manager,p,running):
        return self.modify(Adapter(manager,self.id,p),p,running)

    def restore(self,manager,p,running):
        return self.modify(Adapter(manager,self.id,None),p,running)

class FileTarget(Builtin):
    live_reload=True

    def modify(self,edit,p,running):
        return edit.m.file_target(self.id,p if edit.on else None) or "已同步"

@register
class Codex(FileTarget):
    id="codex"
    def config(self):
        return t.CONFIG

@register
class Terminal(FileTarget):
    id="terminal"
    def config(self):
        return t.TERMINAL

@register
class Windows(Builtin):
    id="windows"
    live_reload=True

    def modify(self,edit,p,running):
        edit.m.registry("windows",t.windows_values(p) if edit.on else None)
        edit.m.registry("app_mode",{t.PERSONAL+"|AppsUseLightTheme":t.dw(int(p["mode"]=="light"))}
                        if edit.on and edit.m.options.get("app_mode",True) else None)
        return "已同步"

@register
class Git(Builtin):
    id="git"

    def config(self):
        return ROAM/"mintty/config"

    def detect(self):
        # Resident sessions require an existing user file. See Watcher.run.
        return True

    def modify(self,edit,p,running):
        import mintty_route
        return mintty_route.modify(edit,p,running)

@register
class Obs(Builtin):
    id="obs"
    def config(self):
        return ROAM/"obs-studio/user.ini"

    def modify(self,edit,p,running):
        base=ROAM/"obs-studio"
        edit.owned("inhue",base/"themes/Inhue.ovt",obs(p))
        edit.item(base/"user.ini","Theme","local.inhue.Yami","Appearance")
        edit.retire("theme",base/"themes/LakeTone.ovt")
        return "已写入主题"

@register
class Idle(Builtin):
    id="idle"

    def modify(self,edit,p,running):
        base=USER/".idlerc"
        edit.section(base/"config-highlight.cfg",idle(p))
        items=[("default","0"),("name","Inhue")]
        for key,value in items if edit.on else reversed(items):
            edit.item(base/"config-main.cfg",key,value,"Theme",True)
        return "已写入主题"

@register
class Office(Builtin):
    id="office"

    def modify(self,edit,p,running):
        base=ROAM/"Microsoft/Templates/Document Themes/Theme Colors"
        edit.owned("inhue",base/"Inhue.xml",office(p))
        edit.retire("office",base/"LakeTone.xml")
        return "已添加至文档配色库"

@register
class Console(Builtin):
    id="console"

    def modify(self,edit,p,running):
        edit.m.registry("console",console(p) if edit.on else None)
        return "已写入主题"

@register
class Flclash(Builtin):
    id="flclash"
    def config(self):
        return ROAM/"com.follow/clash/shared_preferences.json"

    def modify(self,edit,p,running):
        path=ROAM/"com.follow/clash/shared_preferences.json"
        if "flclash.exe" in running:
            return Result("等待应用自行退出",reason="WAIT_EXIT")
        edit.json_fields(path,{"themeProps.primaryColor":0xff000000|int(p["windows"][3][1:],16)},"flutter.config")
        return "已写入主色"

@register
class Verge(Builtin):
    id="verge"
    def config(self):
        return ROAM/"io.github.clash-verge-rev.clash-verge-rev/verge.yaml"

    def modify(self,edit,p,running):
        d=p[p["mode"]]
        path=ROAM/"io.github.clash-verge-rev.clash-verge-rev/verge.yaml"
        if t.linked(path):
            raise OSError("symbolic link")
        css=("body, #root { background-color: %(canvas)s !important; } "
             "main { background-color: %(surface)s !important; } "
             ".MuiPaper-root, aside { background-color: %(panel)s !important; "
             "border-color: %(border)s !important; }" % d)
        if edit.on and getattr(edit.m,"options",{}).get("scene_follow") and p.get("scene"):
            surface=d["surface"]
            css+=(f" main {{ background-image: linear-gradient({surface}99, {surface}cc), "
                  f"{scene_uri(p)} !important; background-size: cover; background-position: center; "
                  "background-attachment: fixed; }")
        props=dict(primary_color=d["accent"],secondary_color=d["tertiary"],primary_text=d["ink"],
                   secondary_text=d["secondary"],success_color=d["added"],error_color=d["removed"],
                   info_color=d["info"],css_injection=css)
        pattern=re.compile(r"(?m)^theme_setting:[^\r\n]*(?:\r?\n[ \t]+[^\r\n]*)*")
        mode=re.compile(r"(?m)^theme_mode:[^\r\n]+")
        previous=edit.m.state.get("verge/theme",{}).get("last")
        def read(s):
            current=[mode.search(s).group(0),pattern.search(s).group(0)]
            if previous and current!=previous:
                # Clash Verge serializes the same mapping back in block form on exit.
                def meaning(lines):
                    value=yaml.safe_load("\n".join(lines))
                    props=value.get("theme_setting")
                    if isinstance(props,dict):
                        value["theme_setting"]={k:v for k,v in props.items() if v is not None}
                    return value
                if meaning(current)==meaning(previous):
                    return previous
            return current
        def write(s,v):
            return pattern.sub(lambda m:v[1],mode.sub(lambda m:v[0],s,1),1)
        if edit.on and not edit.adopting and "verge/theme" not in edit.m.state and read(path.read_text("utf-8-sig"))[1].strip()!="theme_setting: null":
            raise RuntimeError("已有独立主题")
        edit.patch("theme",path,read,write,["theme_mode: "+p["mode"],"theme_setting: "+json.dumps(props)])
        return "已写入主题"

@register
class Antigravity(Builtin):
    id="antigravity"
    def config(self):
        return USER/".gemini/config/config.json"

    def modify(self,edit,p,running):
        config=USER/".gemini/config/config.json"
        edit.json_fields(config,
            {"userSettings.customThemeSeedsDark.primary":p["dark"]["accent"],
             "userSettings.customThemeSeedsLight.primary":p["light"]["accent"]})
        # Keep the v1 accent backup independent of the new appearance fields.
        edit.json_fields(config,antigravity_surfaces(p),suffix="surfaces")
        return "已写入原生主题"

@register
class Chrome(Builtin):
    id="chrome"
    def config(self):
        return LOCAL/"Google/Chrome/User Data/Default/Preferences"

    def modify(self,edit,p,running):
        path=LOCAL/"Google/Chrome/User Data/Default/Preferences"
        if "chrome.exe" in running:
            return Result("等待浏览器退出",reason="WAIT_EXIT")
        edit.json_fields(path,{"browser.theme.follows_system_colors":True})
        return "已设置系统色联动"

@register
class Powertoys(Builtin):
    id="powertoys"
    def config(self):
        return LOCAL/"Microsoft/PowerToys/FancyZones/settings.json"

    def modify(self,edit,p,running):
        d=p[p["mode"]]
        base=LOCAL/"Microsoft/PowerToys"
        fields={"zoneHighlightColor":d["accent"],"zoneColor":d["panel"],"zoneBorderColor":d["border"],
                "zoneNumberColor":d["ink"],"layoutNameLabelTextColor":d["ink"],
                "layoutNameLabelBackgroundColor":d["elevated"],"systemTheme":False}
        edit.json_fields(base/"FancyZones/settings.json",{"properties.fancyzones_"+k+".value":v for k,v in fields.items()},suffix="zones")
        edit.json_fields(base/"FindMyMouse/settings.json",{"properties.background_color.value":"#80"+p["dark"]["panel"][1:],
                         "properties.spotlight_color.value":"#80"+p["light"]["elevated"][1:]},suffix="mouse")
        return "已写入主题"

def failure(exc):
    import mintty_route
    if isinstance(exc,mintty_route.Conflict):
        if "部分完成" in str(exc):
            return Result(str(exc),"partial","RECOVERY_REQUIRED")
        reason=next((k for k in ("Background","ThemeFile","themes/Inhue","ThemeDark") if k in str(exc)),"CONFIG")
        return Result(str(exc),"conflict","CONFLICT_"+reason)
    if "readback" in str(exc):
        return Result("失败 · 回读不一致","failed","READBACK")
    if isinstance(exc,RuntimeError):
        return Result(_label(exc),"conflict","CHANGED")
    return Result(_label(exc),"failed","PERMISSION" if isinstance(exc,PermissionError) else
                  "IO" if isinstance(exc,OSError) else "FORMAT")

def _label(exc):
    import mintty_route
    if isinstance(exc,mintty_route.Conflict):
        return str(exc)
    if "readback" in str(exc):
        return "失败 · 写后回读不一致"
    if "同时被修改" in str(exc):
        return "保留并发修改 · 请重新检测"
    if isinstance(exc,PermissionError):
        return "失败 · 权限受限"
    if isinstance(exc,RuntimeError) and "修改" in str(exc):
        return "保留手动修改，未覆盖"
    if isinstance(exc,RuntimeError) and "同名" in str(exc):
        return "已有同名主题，未覆盖"
    if isinstance(exc,RuntimeError) and "已有" in str(exc):
        return "已有自定义主题，未覆盖"
    if "symbolic link" in str(exc):
        return "跳过符号链接"
    if isinstance(exc,(ValueError,KeyError,TypeError)):
        return "失败 · 配置格式异常"
    return "失败 · "+type(exc).__name__

def config_stamps(options):
    """Cheap metadata for known file targets, independent of wallpaper changes."""
    result={}
    for name,plugin in REGISTRY.items():
        if plugin.dynamic or not options.get(name):
            continue
        path=plugin.config()
        if path is None:
            continue
        try:
            if name=="git":
                import mintty_route as mt
                result[name]=tuple(mt.digest(mt.read(f)) for f in (*mt.locations(),path.parent/"themes/Inhue"))
            elif t.linked(path):
                result[name]="linked"
            else:
                st=path.stat()
                result[name]=(st.st_mtime_ns,st.st_size,st.st_ino,t.fingerprint(path))
        except (OSError,ValueError) as exc:
            result[name]=type(exc).__name__
    return result

def more(manager,p,options,*,only=None):
    manager.options=options
    result={}
    colors=p
    running={(proc.info["name"] or "").lower() for proc in psutil.process_iter(["name"])}
    for name,plugin in REGISTRY.items():
        if plugin.dynamic or (only is not None and name not in only):
            continue
        # A narrow scene-only request never implies consent to edit any other app.
        enabled=bool(p and options.get(name) is True and name not in options.get("excluded",()))
        owned=any(k==name or k.startswith(name+"/") for k in manager.state)
        if not enabled and not owned and not (name=="windows" and "app_mode" in manager.state):
            result[name]="已关闭"
            continue
        try:
            if not owned and enabled and not plugin.detect():
                result[name]="跳过符号链接" if plugin.config() and t.linked(plugin.config()) else "未找到配置"
                continue
            # A migrated ledger can be restored before any new palette is saved.
            # Restore operations use their ledger values, never these placeholder colors.
            if not colors:
                colors=palette.scheme(dict(seed="#606060",mode="dark"))
            q=tailored(colors,name)
            status=(plugin.apply if enabled else plugin.restore)(manager,q,running)
            result[name]=status if enabled or proof(status).reason=="WAIT_EXIT" or proof(status).write in ("conflict","partial") or status=="保留手动修改，其余已恢复" else Result("已关闭","restored","RESTORED")
        except FileNotFoundError:
            result[name]="未找到配置"
        except Exception as err:
            result[name]=failure(err)
            logging.warning("Adapter %s: %s",name,result[name])
    return result
