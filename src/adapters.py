"""Theme adapters for programs installed on this PC. Only appearance fields are managed."""
import json
import os
import re
import logging
import hashlib
from pathlib import Path
from xml.etree import ElementTree as ET
import psutil
import yaml
from materialyoucolor.hct.hct import Hct
import palette
import targets as t

LOCAL=Path(os.environ["LOCALAPPDATA"])
ROAM=Path(os.environ["APPDATA"])
USER=Path.home()
LABELS={
    "codex":("ChatGPT / Codex","窗口、文字、强调与差异标记"),
    "terminal":("Windows Terminal","光标、选区与 ANSI 16 色"),
    "obs":("OBS Studio","预览区、停靠面板、按钮与列表"),
    "git":("Git Bash","背景、光标与终端色表"),
    "console":("CMD / Windows PowerShell","经典控制台背景与字符色表"),
    "idle":("Python IDLE","语法高亮、选区、行号与输出"),
    "flclash":("FlClash","Material 主题主色"),
    "verge":("Clash Verge","侧栏、文字、操作色与状态色"),
    "antigravity":("Antigravity","原生背景、文字和强调色"),
    "powertoys":("PowerToys","FancyZones 分区与聚光灯"),
    "chrome":("Google Chrome","系统强调色与窗口叠色"),
    "office":("Word / Excel / PowerPoint","可选的文档配色，不修改现有文件"),
    "windows":("Windows","应用底色、任务栏与系统强调色"),
    "frames":("其他桌面应用","系统绘制的标题栏、文字与边框"),
}
RATIOS={"terminal":(-6,-1,1.03),"console":(-8,1,1.25),"git":(-13,1,1.19),
        "idle":(9,2,1.14),"obs":(4,0,1.06),"verge":(10,1,1.25),
        "antigravity":(-4,0,1.18),"flclash":(-6,0,1.16),"powertoys":(8,0,1.1),
        "office":(0,0,1),"chrome":(0,0,1)}
def tailored(p,name):
    if name.startswith(("auto/","window/")):
        h=hashlib.blake2s(name.casefold().encode(),digest_size=4).digest()
        delta,bias,gain=h[0]/9-14,h[1]%4-1,1+h[2]/640
    elif name not in RATIOS:
        return p
    else:
        delta,bias,gain=RATIOS[name]
    return palette.scheme(p,delta,bias,gain)

def rgb(value):
    return bytes.fromhex(value[1:])

def blend(a,b,amount):
    return "#"+bytes(round(x+(y-x)*amount) for x,y in zip(rgb(a),rgb(b))).hex().upper()

def antigravity_surfaces(p):
    fields={"userSettings.themeMode":"THEME_MODE_"+p["mode"].upper()}
    for mode in ("dark","light"):
        colors=p[mode]
        prefix="userSettings.customThemeSeeds"+mode.title()+"."
        fields[prefix+"background"]=blend(colors["surface"],colors["selection"],.30)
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
    seed=Hct.from_int(0xff000000|int(p["seed"][1:],16))
    dark=p["mode"]=="dark"
    d=p[p["mode"]]
    values={}
    for i,level in enumerate([43,37,32,26,21,15,9,5] if dark else [52,59,70,77,84,90,94,98]):
        values["grey"+str(i+1)]=palette.color(seed,level,17 if seed.chroma>6 else 2,4)
    for i,level in enumerate([96,91,85,77,69] if dark else [12,17,23,31,39]):
        values["white"+str(i+1)]=palette.color(seed,level,10)
    for i,value in enumerate(p["windows"][1:6]):
        values["blue"+str(i+1)]=value
    values.update(bg_window=d["surface"],bg_base=d["panel"],bg_preview=values["grey8"],
                  primary=p["windows"][4],primary_light=p["windows"][3],primary_dark=p["windows"][5],
                  list_item_bg_selected=d["selection"],list_item_bg_hover=values["grey4"],
                  palette_highlight=d["selection"],palette_highlightedText=d["ink"],
                  palette_link=d["accent"],input_border_focus=d["accent"],button_border_focus=d["accent"],
                  text=d["ink"],text_muted=d["secondary"],text_inactive=d["ink"])
    return ("@OBSThemeMeta {\n    name: 'LakeTone';\n    id: 'local.laketone.Yami';\n"
            "    extends: 'com.obsproject.Yami';\n    author: 'LakeTone';\n"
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
    colors={"normal":(f,b),"keyword":(d["skill"],b),"builtin":(d["accent"],b),
            "comment":(d["secondary"],b),"string":(d["added"],b),"definition":(d["accent"],b),
            "hilite":(f,d["selection"]),"break":(b,d["skill"]),"hit":(b,d["accent"]),
            "error":(b,d["removed"]),"context":(f,d["panel"]),
            "linenumber":(d["secondary"],d["panel"]),"stdout":(d["accent"],b),
            "stderr":(d["removed"],b),"console":(d["skill"],b)}
    return ("[LakeTone]\n"+"".join(f"{k}-foreground = {fg}\n{k}-background = {bg}\n"
            for k,(fg,bg) in colors.items())+"cursor-foreground = "+d["accent"]+"\n")

def office(p):
    colors=dict(dk1=p["dark"]["surface"],lt1="#FFFFFF",dk2=p["dark"]["panel"],lt2=p["light"]["panel"],
                accent1=p["windows"][4],accent2=p["light"]["skill"],accent3=p["light"]["added"],
                accent4=p["windows"][2],accent5=p["light"]["removed"],accent6=p["windows"][5],
                hlink=p["light"]["accent"],folHlink=p["light"]["skill"])
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<a:clrScheme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="LakeTone">\n'+
            "".join(f'  <a:{k}><a:srgbClr val="{v[1:]}"/></a:{k}>\n' for k,v in colors.items())+
            '</a:clrScheme>\n')

def chromium(p):
    d=p[p["mode"]]
    names={"frame":"surface","frame_inactive":"selection","toolbar":"panel","tab_text":"ink",
           "tab_background_text":"secondary","bookmark_text":"ink","ntp_background":"surface",
           "ntp_text":"ink","ntp_link":"accent","toolbar_button_icon":"accent",
           "omnibox_background":"surface","omnibox_text":"ink","button_background":"selection"}
    return {"manifest_version":3,"version":"1.0","name":"LakeTone",
            "theme":{"colors":{k:list(rgb(d[v])) for k,v in names.items()}}}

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

    def modify(self,edit,p,running):
        base=ROAM/"mintty"
        edit.owned("theme",base/"themes/LakeTone",mintty(p))
        edit.item(base/"config","ThemeFile","LakeTone",create=True)
        return "已写入主题"

@register
class Obs(Builtin):
    id="obs"
    def config(self):
        return ROAM/"obs-studio/user.ini"

    def modify(self,edit,p,running):
        base=ROAM/"obs-studio"
        edit.owned("theme",base/"themes/LakeTone.ovt",obs(p))
        edit.item(base/"user.ini","Theme","local.laketone.Yami","Appearance")
        return "已写入主题"

@register
class Idle(Builtin):
    id="idle"

    def modify(self,edit,p,running):
        base=USER/".idlerc"
        edit.section(base/"config-highlight.cfg",idle(p))
        items=[("default","0"),("name","LakeTone")]
        for key,value in items if edit.on else reversed(items):
            edit.item(base/"config-main.cfg",key,value,"Theme",True)
        return "已写入主题"

@register
class Office(Builtin):
    id="office"

    def modify(self,edit,p,running):
        edit.owned("office",ROAM/"Microsoft/Templates/Document Themes/Theme Colors/LakeTone.xml",office(p))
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
            return "等待应用自行退出"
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
        props=dict(primary_color=d["accent"],secondary_color=d["skill"],primary_text=d["ink"],
                   secondary_text=d["secondary"],success_color=d["added"],error_color=d["removed"],
                   info_color=d["accent"],css_injection="body, #root, main { background-color: "+d["surface"]+" !important; } .MuiPaper-root, aside { background-color: "+d["panel"]+" !important; }")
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
        if edit.on and "verge/theme" not in edit.m.state and read(path.read_text("utf-8-sig"))[1].strip()!="theme_setting: null":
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
            return "等待浏览器退出"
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
        fields={"zoneHighlightColor":p["windows"][3],"zoneColor":d["panel"],"zoneBorderColor":d["accent"],
                "zoneNumberColor":d["ink"],"layoutNameLabelTextColor":d["ink"],
                "layoutNameLabelBackgroundColor":d["surface"],"systemTheme":False}
        edit.json_fields(base/"FancyZones/settings.json",{"properties.fancyzones_"+k+".value":v for k,v in fields.items()},suffix="zones")
        edit.json_fields(base/"FindMyMouse/settings.json",{"properties.background_color.value":"#80"+p["dark"]["surface"][1:],
                         "properties.spotlight_color.value":"#80"+p["light"]["panel"][1:]},suffix="mouse")
        return "已写入主题"

def failure(exc):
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

def more(manager,p,options):
    manager.options=options
    result={}
    running={(proc.info["name"] or "").lower() for proc in psutil.process_iter(["name"])}
    for name,plugin in REGISTRY.items():
        if plugin.dynamic:
            continue
        enabled=bool(p and options.get(name,name not in ("codex","terminal","windows")))
        owned=any(k==name or k.startswith(name+"/") for k in manager.state)
        if not enabled and not owned and not (name=="windows" and "app_mode" in manager.state):
            result[name]="已关闭"
            continue
        try:
            if not owned and enabled and not plugin.detect():
                result[name]="跳过符号链接" if plugin.config() and t.linked(plugin.config()) else "未找到配置"
                continue
            q=tailored(p or t.read_json(t.DATA/"palette.json",{}),name)
            status=(plugin.apply if enabled else plugin.restore)(manager,q,running)
            result[name]=status if enabled or status.startswith("等待") else "已关闭"
        except FileNotFoundError:
            result[name]="未找到配置"
        except Exception as err:
            result[name]=failure(err)
            logging.warning("Adapter %s: %s",name,result[name])
    return result
