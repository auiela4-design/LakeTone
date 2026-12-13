"""Per-user, reversible adapters. The backup contains only fields we own."""
import ctypes as C
import json
import os
import shutil
import tempfile
from contextlib import contextmanager
from uuid import uuid4
import tomllib
import winreg
from pathlib import Path
import tomlkit
import palette

HOME = Path(os.environ["LOCALAPPDATA"])/"Inhue"
DATA = HOME/"data"
CONFIG = Path(os.environ.get("CODEX_HOME", Path.home()/".codex"))/"config.toml"
TERMINAL = Path(os.environ["LOCALAPPDATA"])/"Packages/Microsoft.WindowsTerminal_8wekyb3d8bbwe/LocalState/settings.json"
DWM = r"Software\Microsoft\Windows\DWM"
ACC = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Accent"
PERSONAL = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
DESK = r"Control Panel\Desktop"
FIELDS = {"appearanceTheme","appearanceDarkChromeTheme","appearanceLightChromeTheme"}
DEFAULT = {"scene_follow":False,"tint_mode":"ambient","window_options":{},"style":"balanced","candidate":0,"desktop_sample":False,"mode":"dark","prefer_engine":True, "windows":True, "codex":True,
           "terminal":True, "frames":True, "paused":False,
           "discover":True, "tint":True,"strength":16,"excluded":[],"app_mode":True}

def read_json(path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text("utf-8-sig"))

def fingerprint(path,limit=2_000_000):
    from hashlib import blake2s
    if linked(path) or path.stat().st_size>limit:
        return None
    with path.open("rb") as f:
        return blake2s(f.read(limit+1),digest_size=16).digest()

def linked(path):
    if str(path).startswith("\\\\") or ".." in path.parts:
        return True
    return any(p.is_symlink() or p.is_junction() for p in (path,*path.parents))

@contextmanager
def temporary_folder(parent=None):
    """Use the parent directory's inherited Windows ACL, including sandbox access."""
    folder=Path(parent or tempfile.gettempdir())/(".inhue-"+uuid4().hex)
    folder.mkdir()
    try:
        yield folder
    finally:
        if folder.exists():
            shutil.rmtree(folder)

def migrate_legacy():
    """Publish preferences and the restore ledger together on the first normal run."""
    legacy=HOME.parent/"LakeTone"/"data"
    if DATA.exists() or not legacy.is_dir():
        return False
    if linked(legacy) or linked(DATA):
        raise OSError("symbolic link")
    HOME.mkdir(parents=True,exist_ok=True)
    # Derived palettes and status caches refer to obsolete roles. Regenerate those.
    with temporary_folder(HOME) as staged:
        for name in ("options.json","original.json"):
            source=legacy/name
            if linked(source):
                raise OSError("symbolic link")
            if not source.exists():
                continue
            data=read_json(source,None)
            if not isinstance(data,dict):
                raise ValueError(f"无效的旧版配置 {name}")
            write_json(staged/name,data)
        try:
            staged.rename(DATA)  # Windows refuses to overwrite a concurrent first run.
        except FileExistsError:
            return False
    return True

def replace_existing(path, name):
    """Replace a file while retaining its Windows ACLs."""
    replace=C.WinDLL("kernel32",use_last_error=True).ReplaceFileW
    replace.argtypes=[C.c_wchar_p,C.c_wchar_p,C.c_wchar_p,C.c_uint,C.c_void_p,C.c_void_p]
    if not replace(str(path),name,None,0,None,None):
        raise C.WinError(C.get_last_error())

def atomic(path, data, before=None, *, create_only=False):
    if linked(path):
        raise OSError("symbolic link")
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = data if isinstance(data, bytes) else data.encode("utf-8")
    if before is not None and payload == before:
        return
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".inhue-", suffix=".tmp")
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
            replace_existing(path,name)
        elif create_only:
            if os.name=="nt":
                os.rename(name,path)  # Windows refuses to overwrite on rename.
            else:
                os.link(name,path)  # POSIX rename would silently clobber a concurrent creator.
        else:
            os.replace(name,path)
    finally:
        Path(name).unlink(missing_ok=True)

def write_json(path, obj):
    atomic(path, json.dumps(obj,ensure_ascii=False, indent=2)+"\n")

def prepare_resident():
    """Fresh installs export artwork, but do not opt the user into external writes.

    Called after legacy migration, never for the gallery, --quit or --self-test.
    Preserve existing settings and ownership receipts without rewriting them.
    """
    import adapters
    path=DATA/"options.json"
    if any(linked(DATA/name) for name in ("options.json","original.json","status.json","sync.log")):
        raise OSError("linked app data")
    if path.exists():
        choices=read_json(path,None)
        if not isinstance(choices,dict):
            raise ValueError("invalid preferences")
        for key in (*adapters.LABELS,"scene_follow","tint","discover","app_mode","paused","desktop_sample",
                    "prefer_engine","restore_pending"):
            if key in choices and not isinstance(choices[key],bool):
                raise ValueError("invalid switch")
        if not isinstance(choices.get("excluded",[]),list) or not all(
                isinstance(k,str) for k in choices.get("excluded",[])):
            raise ValueError("invalid exclusions")
        for key in ("locations","chosen","obsidian_vaults"):
            if not isinstance(choices.get(key,{}),dict):
                raise ValueError("invalid scope")
        for entry in choices.get("locations",{}).values():
            if not isinstance(entry,dict) or not isinstance(entry.get("folder"),str):
                raise ValueError("invalid custom path")
        if not isinstance(choices.get("window_options",{}),dict):
            raise ValueError("invalid window preferences")
    if (DATA/"original.json").exists():
        ledger=read_json(DATA/"original.json",None)
        if not isinstance(ledger,dict) or not all(isinstance(v,dict) for v in ledger.values()):
            raise ValueError("invalid backup")
    if not path.exists():
        options=dict(DEFAULT,**{key:False for key in adapters.LABELS})
        options.update(tint=False,discover=False,app_mode=False,style="vibrant")
        # A previous build may have receipts even without a preferences file.
        # Never initiate its restoration without a deliberate action.
        options["paused"]=(DATA/"original.json").exists()
        atomic(path,json.dumps(options,ensure_ascii=False,indent=2)+"\n",create_only=True)


def prefs():
    import adapters
    saved=read_json(DATA/"options.json",None)
    opts=dict(DEFAULT, **(saved or {}))
    opts.pop("apps",None)
    for name in adapters.LABELS:
        opts.setdefault(name,True)
    if saved is not None:
        # A partially specified or older preference file is not opt-in for a
        # newly added adapter. Pause if an omitted switch has an older receipt.
        missing={k for k in (*adapters.LABELS,"tint","discover","app_mode") if k not in saved}
        opts.update({key:False for key in missing})
        if missing:
            ledger=read_json(DATA/"original.json",{})
            if any(key.split("/")[0] in missing or
                   ("discover" in missing and key.startswith(("auto/","plugin/"))) for key in ledger):
                opts["paused"]=True
    return opts

def detecting(options):
    """Picture routes and palette discovery are independent permissions."""
    return bool(options.get("scene_follow") or options.get("discover",True))


def routes(options):
    """Compute effective routes without turning automatic consent into manual consent."""
    if "terminal" in options.get("excluded",()):
        return dict(options,terminal=False)
    if options.get("scene_follow") and "terminal" not in options.get("excluded",()):
        return dict(options,terminal=True)
    return options


def terminal_choice(options,enabled):
    """A deliberate opt-out survives master off/on, wallpaper changes and restarts."""
    excluded=set(options.get("excluded",()))
    if enabled:
        excluded.discard("terminal")
    else:
        excluded.add("terminal")
    options["excluded"]=sorted(excluded)
    if not enabled or not options.get("scene_follow"):
        options["terminal"]=bool(enabled)


def encode(raw, text):
    return text.encode("utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8")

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

def term_slice(text, name="Inhue"):
    from discover import parse
    cfg=parse(text)
    defaults=cfg["profiles"].get("defaults",{})
    matches=[s for s in cfg.get("schemes",[]) if s.get("name")==name]
    if len(matches)>1:
        raise ValueError("重复的终端配色方案")
    return {"scheme":defaults.get("colorScheme"),
            "own":next(iter(matches),None)}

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
        self.adopt=frozenset()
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
                owner="windows" if name=="app_mode" else name
                if owner not in self.adopt and any(
                        k in rec["last"] and v not in (values[k],rec["last"][k],rec["original"].get(k))
                        for k,v in current.items()):
                    raise RuntimeError("颜色已被手动修改")
                for k,v in current.items():
                    rec["original"].setdefault(k,v)
            if current!=values or not rec or rec["last"]!=values:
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
        path=CONFIG if name=="codex" else TERMINAL
        if not path.is_file():
            if rec:
                raise FileNotFoundError("原设置文件已移走")
            return "未安装"
        if linked(path):
            raise OSError("跳过符号链接")
        if name=="terminal":
            import terminal_theme
            return terminal_theme.apply(self,name,path,p)
        raw=path.read_bytes()
        text=raw.decode("utf-8-sig")
        current=config_slice(text)
        if p is None:
            target=dict(current)
            for k,v in rec["last"].items():
                if current.get(k)==v:
                    if k in rec["original"]:
                        target[k]=rec["original"][k]
                    else:
                        target.pop(k,None)
        else:
            target=codex_values(p,current)
            if current==target:
                if not rec or rec["last"]!=target:
                    self.save(name,current,target)
                return
            if rec and current!=rec["last"] and name not in self.adopt:
                return "保留手动修改，未覆盖"
        if current!=target:
            result=edit_codex(text,target)
            updated=config_slice(result)
            if updated!=target:
                raise ValueError("配色校验失败")
            from copy import deepcopy
            prior=deepcopy(rec)
            try:
                if p is not None:
                    self.save(name,current,target)
                atomic(path,encode(raw,result),raw)
            except Exception:
                if p is not None:
                    if prior is None:
                        self.state.pop(name,None)
                    else:
                        self.state[name]=prior
                    self.flush()
                raise
            if config_slice(path.read_bytes().decode("utf-8-sig"))!=target:
                raise OSError("settings readback mismatch")
        if p is None:
            self.forget(name)

    def sync(self, p, options, *, only=None, adopt=()):
        import adapters
        if p is not None and high_contrast():
            raise RuntimeError("系统已启用高对比度，暂停同步")
        try:
            self.adopt=frozenset(adopt) if p is not None else frozenset()
            status=adapters.more(self,p,options,only=only)
        finally:
            self.adopt=frozenset()
        if self.notify:
            broadcast()
            self.notify=False
        return status

def export(p, *, browser=True):
    import adapters
    write_json(DATA/"palette.json",p)
    atomic(DATA/"palette.css",palette.css(p))
    write_json(DATA/"terminal.json",palette.terminal(p))
    if browser:
        adapters.export_chromium(p,DATA/"Chromium")
    d=p[p["mode"]]
    write_json(DATA/"themes.json",{k:d for k in adapters.LABELS})
    import discover
    import yaml
    for mode in ("light","dark"):
        write_json(DATA/("vscode-"+mode+".json"),{discover.FIELD:discover.editor_colors(dict(p,mode=mode))})
    base={"scheme":"Inhue "+p.get("style","balanced"),"author":"Inhue"}
    # Base00-07 cover backgrounds, comments and foregrounds, 08-0F syntax.
    ink=palette.hct(d["ink"])
    highlights=(98,100) if p["mode"]=="dark" else (6,0)
    slots=[d[k] for k in ("canvas","panel","selection","muted","secondary","ink")]
    slots.extend(palette.color(ink,tone,ink.chroma) for tone in highlights)
    slots.extend(d[k] for k in ("removed","tertiary","warning","added","info","accent","skill","secondary"))
    base.update({f"base{i:02X}":value[1:] for i,value in enumerate(slots)})
    atomic(DATA/"base16.yaml",yaml.safe_dump(base,sort_keys=False))
    def token(value):
        return {"$type":"color","$value":{"colorSpace":"srgb",
                "components":[round(x/255,6) for x in adapters.rgb(value)],"alpha":1,"hex":value}}
    write_json(DATA/"tokens.json",{key:{role:token(value) for role,value in p[key].items()}
                                 for key in ("light","dark")})
