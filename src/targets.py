"""Per-user, reversible adapters. The backup contains only fields we own."""
import ctypes as C
import json
import os
import tempfile
import tomllib
import winreg
from pathlib import Path
import tomlkit
import palette

HOME = Path(os.environ["LOCALAPPDATA"])/"LakeTone"
DATA = HOME/"data"
CONFIG = Path(os.environ.get("CODEX_HOME", Path.home()/".codex"))/"config.toml"
TERMINAL = Path(os.environ["LOCALAPPDATA"])/"Packages/Microsoft.WindowsTerminal_8wekyb3d8bbwe/LocalState/settings.json"
DWM = r"Software\Microsoft\Windows\DWM"
ACC = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Accent"
PERSONAL = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
DESK = r"Control Panel\Desktop"
FIELDS = {"appearanceTheme","appearanceDarkChromeTheme","appearanceLightChromeTheme"}
DEFAULT = {"tint_mode":"ambient","window_options":{},"style":"balanced","candidate":0,"desktop_sample":False,"mode":"dark","prefer_engine":True, "windows":True, "codex":True,
           "terminal":True, "frames":True, "paused":False,
           "discover":True, "tint":True,"strength":16,"excluded":[],"app_mode":True}

def read_json(path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text("utf-8-sig"))

def linked(path):
    return any(p.is_symlink() or p.is_junction() for p in (path,*path.parents))

def atomic(path, data, before=None, *, create_only=False):
    if linked(path):
        raise OSError("symbolic link")
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = data if isinstance(data, bytes) else data.encode("utf-8")
    if before is not None and payload == before:
        return
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".laketone-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        if linked(path):
            raise OSError("symbolic link")
        if before is not None and path.read_bytes()!=before:
            raise RuntimeError("设置文件同时被修改，将在下次同步时重试")
        # Use the Win32 replacement call for existing files to retain their ACLs.
        if before is not None:
            replace=C.WinDLL("kernel32",use_last_error=True).ReplaceFileW
            replace.argtypes=[C.c_wchar_p,C.c_wchar_p,C.c_wchar_p,C.c_uint,C.c_void_p,C.c_void_p]
            if not replace(str(path),name,None,0,None,None):
                raise C.WinError(C.get_last_error())
        elif create_only:
            os.rename(name,path)  # Windows refuses to overwrite on rename.
        else:
            os.replace(name,path)
    finally:
        Path(name).unlink(missing_ok=True)

def write_json(path, obj):
    atomic(path, json.dumps(obj,ensure_ascii=False, indent=2)+"\n")

def prefs():
    import adapters
    opts=dict(DEFAULT, **read_json(DATA/"options.json",{}))
    opts.pop("apps",None)
    for name in adapters.LABELS:
        opts.setdefault(name,True)
    return opts

def encode(raw, text):
    return (b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b"")+text.encode("utf-8")

def inline(d):
    node = tomlkit.inline_table()
    for k,v in d.items():
        node[k] = inline(v) if isinstance(v,dict) else v
    return node

def theme(p,variant,current=None):
    d = p[variant]
    return dict(current or {}, accent=d["accent"], accentSource="custom",
                contrast=60 if variant=="dark" else 45,
                fonts=(current or {}).get("fonts",{}), ink=d["ink"],
                opaqueWindows=False, surface=d["surface"],
                semanticColors=dict(diffAdded=d["added"],diffRemoved=d["removed"],skill=d["skill"]))

def codex_values(p, existing):
    result={"appearanceTheme":p["mode"]}
    for variant in ("light","dark"):
        key = "appearance"+variant.title()+"ChromeTheme"
        result[key] = theme(p,variant,existing.get(key))
    return result

def config_slice(text):
    desktop=tomllib.loads(text).get("desktop",{})
    return {k:v for k,v in desktop.items() if k in FIELDS}

def edit_codex(text, target):
    previous=tomllib.loads(text)
    doc=tomlkit.parse(text)
    if "desktop" not in doc:
        doc["desktop"]=tomlkit.table()
    for key in sorted(FIELDS):
        if key not in target:
            doc["desktop"].pop(key,None)
        elif doc["desktop"].get(key)!=target[key]:
            v = target[key]
            doc["desktop"][key]=inline(v) if isinstance(v,dict) else v
    result=tomlkit.dumps(doc)
    desktop=previous.setdefault("desktop",{})
    for key in FIELDS:
        desktop.pop(key,None)
    desktop.update(target)
    if tomllib.loads(result)!=previous:
        raise ValueError("其他配置可能发生变化，已取消写入")
    return result

def term_slice(text):
    cfg=json.loads(text)
    defaults=cfg["profiles"].get("defaults",{})
    return {"scheme":defaults.get("colorScheme"),
            "own":next((s for s in cfg.get("schemes",[]) if s.get("name")=="LakeTone"),None)}

def edit_terminal(text, target):
    cfg=json.loads(text)
    defaults=cfg["profiles"].setdefault("defaults",{})
    if target["scheme"] is None:
        defaults.pop("colorScheme",None)
    else:
        defaults["colorScheme"]=target["scheme"]
    schemes=cfg.setdefault("schemes",[])
    schemes[:]=[s for s in schemes if s.get("name")!="LakeTone"]
    if target["own"] is not None:
        schemes.append(target["own"])
    newline="\r\n" if "\r\n" in text else "\n"
    result=json.dumps(cfg,ensure_ascii=False, indent=4).replace("\n",newline)
    return result+(newline if text.endswith("\n") else "")

def high_contrast():
    class HC(C.Structure):
        _fields_=[("size",C.c_uint),("flags",C.c_uint),("scheme",C.c_void_p)]
    hc=HC()
    hc.size=C.sizeof(hc)
    return bool(C.windll.user32.SystemParametersInfoW(66,hc.size,C.byref(hc),0) and hc.flags&1)

def reg_get(path, name):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,path) as handle:
            value, kind=winreg.QueryValueEx(handle,name)
            return [kind, value.hex() if kind==winreg.REG_BINARY else value]
    except FileNotFoundError:
        return None

def reg_set(path, name, value):
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER,path,0,winreg.KEY_SET_VALUE) as handle:
        if value is None:
            try:
                winreg.DeleteValue(handle,name)
            except FileNotFoundError:
                pass
            return
        kind, data=value
        winreg.SetValueEx(handle,name,0,kind,bytes.fromhex(data) if kind==winreg.REG_BINARY else data)

def dw(x):
    return [winreg.REG_DWORD,x]

def windows_values(p):
    colors=[bytes.fromhex(s[1:]) for s in p["windows"]]
    def abgr(idx):
        return 0xff000000|int.from_bytes(colors[idx],"little")
    argb=0xc4000000|int.from_bytes(colors[3],"big")
    old=reg_get(ACC,"AccentPalette")
    tail=bytes.fromhex(old[1])[28:32] if old and old[0]==winreg.REG_BINARY else b""
    ramp=b"".join(c+b"\0" for c in colors)+(tail if len(tail)==4 else bytes.fromhex("f7630c00"))
    items={(ACC,"AccentPalette"):[winreg.REG_BINARY,ramp.hex()],
           (ACC,"AccentColorMenu"):dw(abgr(3)),(ACC,"StartColorMenu"):dw(abgr(4)),
           (DWM,"AccentColor"):dw(abgr(3)), (DWM,"ColorizationColor"):dw(argb),
           (DWM,"ColorizationAfterglow"):dw(argb), (DWM,"ColorPrevalence"):dw(1),
           (PERSONAL,"ColorPrevalence"):dw(1)}
    auto=reg_get(DESK,"AutoColorization")
    if auto:
        items[DESK,"AutoColorization"]=[auto[0],"0" if auto[0]==winreg.REG_SZ else 0]
    return {k+"|"+v:data for (k,v),data in items.items()}

def broadcast():
    send=C.windll.user32.SendMessageTimeoutW
    send.argtypes=[C.c_void_p,C.c_uint,C.c_size_t,C.c_void_p,C.c_uint,C.c_uint,C.c_void_p]
    send.restype=C.c_ssize_t
    for name in ("ImmersiveColorSet","WindowsThemeElement"):
        text=C.create_unicode_buffer(name)
        send(0xffff,0x001A,0,text,0x0002,180,None)
    color=reg_get(DWM,"ColorizationColor")
    if color:
        send(0xffff,0x0320,color[1],0,0x0002,180,None)

class Manager:
    def __init__(self):
        self.file=DATA/"original.json"
        if linked(self.file):
            raise OSError("symbolic link")
        self.raw=self.file.read_bytes() if self.file.exists() else None
        self.state=json.loads(self.raw.decode("utf-8-sig")) if self.raw else {}
        self.notify=False

    def flush(self):
        raw=(json.dumps(self.state,ensure_ascii=False,indent=2)+"\n").encode()
        atomic(self.file,raw,self.raw,create_only=self.raw is None)
        self.raw=raw

    def save(self, name, old, new):
        record=self.state.setdefault(name,{"original":old})
        record["last"]=new
        self.flush()

    def forget(self,name):
        self.state.pop(name,None)
        self.flush()

    def registry(self,name,values):
        rec=self.state.get(name)
        restoring=values is None
        if values is None and not rec:
            return
        keys=values if values is not None else rec["original"]
        current={k:reg_get(*k.split("|")) for k in keys}
        if values is None:
            values={k:v for k,v in rec["original"].items() if current[k]==rec["last"].get(k)}
        else:
            if rec:
                if any(k in rec["last"] and v not in (rec["last"][k],rec["original"].get(k)) for k,v in current.items()):
                    raise RuntimeError("颜色已被手动修改")
                for k,v in current.items():
                    rec["original"].setdefault(k,v)
            if current!=values or not rec:
                self.save(name,current,values)
        for k,v in values.items():
            if current[k]!=v:
                reg_set(*k.split("|"),v)
                self.notify=True
        if restoring:
            self.forget(name)

    def file_target(self,name,p):
        rec=self.state.get(name)
        if p is None and not rec:
            return
        path, extract, edit=(CONFIG,config_slice,edit_codex) if name=="codex" else (TERMINAL,term_slice,edit_terminal)
        if not path.is_file():
            if rec:
                raise FileNotFoundError("原设置文件已移走")
            return "未安装"
        if linked(path):
            raise OSError("跳过符号链接")
        raw=path.read_bytes()
        text=raw.decode("utf-8-sig")
        current=extract(text)
        if p is None:
            target=dict(current)
            for k,v in rec["last"].items():
                if current.get(k)==v:
                    if k in rec["original"]:
                        target[k]=rec["original"][k]
                    else:
                        target.pop(k,None)
        else:
            if rec and current not in (rec["last"],rec["original"]):
                return "保留手动修改，未覆盖"
            target=codex_values(p,current) if name=="codex" else {"scheme":"LakeTone","own":palette.terminal(p)}
        if current!=target:
            result=edit(text,target)
            if extract(result)!=target:
                raise ValueError("配色校验失败")
            if p is not None:
                self.save(name,current,target)
            atomic(path,encode(raw,result),raw)
        if p is None:
            self.forget(name)

    def sync(self, p, options):
        import adapters
        if p is not None and high_contrast():
            raise RuntimeError("系统已启用高对比度，暂停同步")
        status=adapters.more(self,p,options)
        if self.notify:
            broadcast()
            self.notify=False
        return status

def export(p):
    import adapters
    write_json(DATA/"palette.json",p)
    atomic(DATA/"palette.css",palette.css(p))
    write_json(DATA/"terminal.json",palette.terminal(adapters.tailored(p,"terminal")))
    write_json(DATA/"Chromium"/"manifest.json",adapters.chromium(p))
    write_json(DATA/"themes.json",{k:adapters.tailored(p,k)[p["mode"]] for k in adapters.LABELS})
    import discover
    import yaml
    for mode in ("light","dark"):
        write_json(DATA/("vscode-"+mode+".json"),{discover.FIELD:discover.editor_colors(dict(p,mode=mode))})
    d=p[p["mode"]]
    base={"scheme":"LakeTone "+p.get("style","balanced"),"author":"LakeTone"}
    # Base00-07 are a tonal ramp. 08-0F are semantic syntax slots.
    dark=p["mode"]=="dark"
    main=palette.hct(p["seed"])
    def ramp(tone):
        return palette.color(main,tone if dark else 100-tone,min(14,main.chroma))
    def syntax(hue):
        return palette.readable(palette.color(main,76 if dark else 36,46,hue-main.hue),[d["surface"]],4.5)
    slots=[d["surface"],d["panel"],d["selection"],ramp(51),d["secondary"],d["ink"],
           ramp(97),ramp(100),d["removed"],syntax(55),syntax(95),d["added"],
           syntax(193),d["accent"],d["skill"],syntax(29)]
    base.update({f"base{i:02X}":value[1:] for i,value in enumerate(slots)})
    atomic(DATA/"base16.yaml",yaml.safe_dump(base,sort_keys=False))
    def token(value):
        return {"$type":"color","$value":{"colorSpace":"srgb",
                "components":[round(x/255,6) for x in adapters.rgb(value)],"alpha":1,"hex":value}}
    write_json(DATA/"tokens.json",{key:{role:token(value) for role,value in p[key].items()}
                                 for key in ("light","dark")})
