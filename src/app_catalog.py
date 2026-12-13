"""Bounded Windows desktop installation hints, never inputs to theme adapters.

Uninstall metadata, visible windows, verified current-user Store packages and
known settings locations are separate hints. Display names do not identify an
executable, establish a theme API, or authorize a write. This session's snapshot
is kept separate from the profile ledger, app settings and diagnostic logs.
"""
from dataclasses import dataclass
import unicodedata

UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
LIMIT_PER_VIEW = 768
INTERVAL = 30


@dataclass(frozen=True)
class Registration:
    scope: str
    name: str
    version: str = ""


@dataclass(frozen=True)
class Snapshot:
    rows: tuple  # (status, Registration); immutable across worker/UI handoff
    partial: bool

    @property
    def changes(self):
        return sum(bool(status) for status, _ in self.rows)


def _text(value, limit):
    if not isinstance(value, str) or len(value) > limit:
        return ""
    # Avoid embedded lines, bidi overrides and unpaired surrogates in Tk.
    return " ".join("".join(c for c in value if not unicodedata.category(c).startswith("C")).split())


def _field(reg, handle, name):
    try:
        return reg.QueryValueEx(handle, name)[0]
    except FileNotFoundError:
        return None


def registrations(reg=None):
    """Enumerate at most 4 * LIMIT_PER_VIEW entries; never open installation paths."""
    if reg is None:
        import winreg as reg
    found = {}
    partial = False
    scopes = (("当前用户", reg.HKEY_CURRENT_USER), ("计算机", reg.HKEY_LOCAL_MACHINE))
    for scope, hive in scopes:
        for view in (reg.KEY_WOW64_64KEY, reg.KEY_WOW64_32KEY):
            access = reg.KEY_READ | view
            try:
                root_handle = reg.OpenKey(hive, UNINSTALL, 0, access)
            except FileNotFoundError:
                continue
            except OSError:
                partial = True
                continue
            with root_handle as root:
                try:
                    count = reg.QueryInfoKey(root)[0]
                except OSError:
                    partial = True
                    continue
                if count > LIMIT_PER_VIEW:
                    partial = True
                for i in range(min(count, LIMIT_PER_VIEW)):
                    try:
                        sub = reg.EnumKey(root, i)
                        # Enumerated subkeys are data, never paths or expressions.
                        if not sub or len(sub) > 255 or "\\" in sub or "\0" in sub:
                            continue
                        with reg.OpenKey(root, sub, 0, reg.KEY_QUERY_VALUE | view) as item:
                            name = _text(_field(reg, item, "DisplayName"), 160)
                            if not name or _field(reg, item, "SystemComponent") in (1, "1"):
                                continue
                            if _field(reg, item, "ParentKeyName"):
                                continue
                            version = _text(_field(reg, item, "DisplayVersion"), 48)
                    except OSError:
                        # One inaccessible or concurrently removed subkey is not fatal.
                        partial = True
                        continue
                    # Shared registry views may return the same record twice.
                    # Different channels and scopes remain distinct. Versions do
                    # not participate in the stable identity.
                    key = (scope, sub.casefold(), name.casefold())
                    found.setdefault(key, Registration(scope, name, version))
    return found, partial


class Catalog:
    """Compare against the previous complete snapshot in this process only."""
    def __init__(self):
        self.snapshot = None
        self._prior = None
        self._recent = {}
        self._next = 0

    def refresh(self, enabled, now, *, force=False):
        """Return whether the view changed. No writable application state here."""
        before = self.snapshot
        if not enabled:
            self.__init__()
            return before is not None
        if not force and now < self._next:
            return False
        self._next = now + INTERVAL
        try:
            current, partial = registrations()
        except (OSError, ImportError, AttributeError, ValueError):
            # Registry access is optional; never prevent a supported target sync.
            current, partial = {}, True
        if not partial:
            self._recent = {k: v for k, v in self._recent.items() if k in current}
            if self._prior is not None:
                for key, app in current.items():
                    prev = self._prior.get(key)
                    if prev is None:
                        self._recent[key] = (now, "新发现")
                    elif prev.version != app.version:
                        self._recent[key] = (now, "版本变化")
            self._prior = current
        rows = sorted(current.items(),
                      key=lambda pair: (-self._recent.get(pair[0], (-1, ""))[0],
                                        pair[1].name.casefold(), pair[1].scope, pair[0]))
        self.snapshot = Snapshot(tuple((self._recent.get(key, (0, ""))[1], item)
                                       for key, item in rows), partial)
        return self.snapshot != before


def display_rows(snapshot, query=""):
    needle = query.strip().casefold()
    for status, item in snapshot.rows:
        description = "  ·  ".join(x for x in (status, item.name, item.version, item.scope) if x)
        if needle in description.casefold():
            yield description

# Observation is deliberately separate from the drawing and settings adapters.
# These are affordance hints, never a path, process, or grant to a writer.
@dataclass(frozen=True)
class _App:
    name: str
    capability: str = "unknown"
    route: str = ""


_APPS = {
    "chatgpt.exe": _App("ChatGPT"),
    "chatgpt classic.exe": _App("ChatGPT Classic"),
    "codex.exe": _App("Codex"),
    "windowsterminal.exe": _App("Windows Terminal", "native", "terminal"),
    "windowsterminalpreview.exe": _App("Windows Terminal Preview", "native", "terminal-preview"),
    "wezterm-gui.exe": _App("WezTerm", "native", "wezterm"),
    "typora.exe": _App("Typora", "native", "typora"),
    "obsidian.exe": _App("Obsidian", "native", "obsidian"),
    "mintty.exe": _App("Git Bash / mintty", "native", "git"),
    "chrome.exe": _App("Google Chrome", "manual", "chrome"),
    "msedge.exe": _App("Microsoft Edge", "manual", "edge"),
    "code.exe": _App("Visual Studio Code", "palette", "editor"),
    "code - insiders.exe": _App("Visual Studio Code Insiders", "palette", "editor"),
    "vscodium.exe": _App("VSCodium", "palette", "editor"),
    "cursor.exe": _App("Cursor", "palette", "editor"),
    "windsurf.exe": _App("Windsurf", "palette", "editor"),
    "trae.exe": _App("Trae", "palette", "editor"),
    "antigravity.exe": _App("Antigravity", "palette", "antigravity"),
    "everything.exe": _App("Everything", "palette", "everything"),
    "notepad++.exe": _App("Notepad++", "palette", "notepad"),
    "alacritty.exe": _App("Alacritty", "palette", "alacritty"),
    "obs64.exe": _App("OBS Studio", "palette", "obs"),
    "flclash.exe": _App("FlClash", "palette", "flclash"),
    "clash-verge.exe": _App("Clash Verge", "palette", "verge"),
    "powertoys.exe": _App("PowerToys", "palette", "powertoys"),
    "winword.exe": _App("Word", "palette", "office"),
    "excel.exe": _App("Excel", "palette", "office"),
    "powerpnt.exe": _App("PowerPoint", "palette", "office"),
    "notepad.exe": _App("记事本"),
    "calc.exe": _App("计算器"),
    "explorer.exe": _App("文件资源管理器"),
    "wechat.exe": _App("微信"), "weixin.exe": _App("微信"),
    "qq.exe": _App("腾讯 QQ"), "qqguild.exe": _App("QQ 频道"),
    "ms-teams.exe": _App("Microsoft Teams"), "spotify.exe": _App("Spotify"),
    "whatsapp.exe": _App("WhatsApp"),
}
_ALIASES = {"wezterm.exe":"wezterm-gui.exe", "obs32.exe":"obs64.exe",
            "calculatorapp.exe":"calc.exe", "calculator.exe":"calc.exe"}
_FAMILIES = {
    "openai.codex":"codex.exe", "openai.chatgpt-desktop":"chatgpt.exe",
    "openai.chatgpt":"chatgpt.exe", "microsoft.windowsterminal":"windowsterminal.exe",
    "microsoft.windowsterminalpreview":"windowsterminalpreview.exe",
    "microsoft.windowsnotepad":"notepad.exe", "microsoft.windowscalculator":"calc.exe",
    "msteams":"ms-teams.exe", "spotifyab.spotifymusic":"spotify.exe",
    "5319275a.whatsappdesktop":"whatsapp.exe",
}
_SHELL = {"#32770", "WorkerW", "Progman", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
          "XamlExplorerHostIslandWindow", "NotifyIconOverflowWindow", "TaskListThumbnailWnd",
          "Windows.UI.Composition.DesktopWindowContentBridge", "Inhue.Passive.Wash"}
_HIDDEN = {"dwm.exe", "sihost.exe", "msedgewebview2.exe", "openconsole.exe",
           "conhost.exe", "screenclippinghost.exe", "searchapp.exe", "runtimebroker.exe",
           "backgroundtaskhost.exe", "windowsinternal.composableshell.experiences.textinput.inputapp.exe"}
_OPENAI = frozenset({"chatgpt.exe","chatgpt classic.exe","codex.exe"})


def _family(value):
    """Only a fixed app identity and a syntactically complete package-family name."""
    import re
    if not isinstance(value,str):
        return ""
    name,_,publisher=value.casefold().partition("_")
    return name if name in _FAMILIES and re.fullmatch("[a-z0-9]{13}",publisher) else ""


def _safe_exe(value):
    if (not isinstance(value,str) or len(value)>150 or len(value)<5 or
            not value.casefold().endswith(".exe") or value!=_text(value,150) or
            any(c in value for c in '/\\:*?"<>|') or value.startswith(".")):
        return ""
    return value.casefold()


class _WindowsView:
    """Read-only Win32 observations: no titles, executable paths or window contents.

    https://learn.microsoft.com/windows/win32/api/winuser/nf-winuser-enumwindows
    https://learn.microsoft.com/windows/win32/api/appmodel/nf-appmodel-getpackagefamilyname
    https://learn.microsoft.com/windows/win32/api/appmodel/nf-appmodel-getpackagesbypackagefamily
    """
    def __init__(self):
        import ctypes as c
        from ctypes import wintypes as w
        self.c,self.w=c,w
        u,k,d=c.WinDLL("user32"),c.WinDLL("kernel32"),c.WinDLL("dwmapi")
        self.cb=c.WINFUNCTYPE(w.BOOL,w.HWND,w.LPARAM)
        def bind(lib,name,result,*args):
            f=getattr(lib,name)
            f.restype=result
            f.argtypes=args
            return f
        self.enum=bind(u,"EnumWindows",w.BOOL,self.cb,w.LPARAM)
        self.children=bind(u,"EnumChildWindows",w.BOOL,w.HWND,self.cb,w.LPARAM)
        self.visible=bind(u,"IsWindowVisible",w.BOOL,w.HWND)
        self.minimized=bind(u,"IsIconic",w.BOOL,w.HWND)
        self.style=bind(u,"GetWindowLongW",w.LONG,w.HWND,c.c_int)
        self.cls=bind(u,"GetClassNameW",c.c_int,w.HWND,w.LPWSTR,c.c_int)
        self.owner=bind(u,"GetWindow",w.HWND,w.HWND,w.UINT)
        self.rect=bind(u,"GetWindowRect",w.BOOL,w.HWND,c.POINTER(w.RECT))
        self.process=bind(u,"GetWindowThreadProcessId",w.DWORD,w.HWND,c.POINTER(w.DWORD))
        self.attr=bind(d,"DwmGetWindowAttribute",w.LONG,w.HWND,w.DWORD,c.c_void_p,w.DWORD)
        self.query=bind(k,"OpenProcess",w.HANDLE,w.DWORD,w.BOOL,w.DWORD)
        self.close=bind(k,"CloseHandle",w.BOOL,w.HANDLE)
        # A missing package API must not disable ordinary window recognition.
        try:
            self.family=bind(k,"GetPackageFamilyName",w.LONG,w.HANDLE,c.POINTER(w.DWORD),w.LPWSTR)
        except (OSError,AttributeError):
            self.family=None
        try:
            self.packages=bind(k,"GetPackagesByPackageFamily",w.LONG,w.LPCWSTR,c.POINTER(w.DWORD),
                               c.POINTER(w.LPWSTR),c.POINTER(w.DWORD),w.LPWSTR)
        except (OSError,AttributeError):
            self.packages=None

    def installed(self,family):
        if self.packages is None:
            return False
        count=self.w.DWORD()
        size=self.w.DWORD()
        # Count-only query; no package file, install location or other user.
        result=self.packages(family,self.c.byref(count),None,self.c.byref(size),None)
        return result in (0,122) and count.value>0 and size.value>0

    def package(self,pid):
        # Query limited package identity on our own user's relevant GUI process.
        if self.family is None:
            return ""
        process=self.query(0x1000,False,pid)
        if not process:
            return ""
        try:
            size=self.w.DWORD(128)
            buf=self.c.create_unicode_buffer(size.value)
            if self.family(process,self.c.byref(size),buf)==0:
                return _family(buf.value)
            return ""
        finally:
            self.close(process)

    def handles(self,parent=None):
        handles=[]
        limit=512 if parent is None else 32
        @self.cb
        def collect(h,_):
            handles.append(h)
            return len(handles)<limit
        if parent is None:
            self.enum(collect,0)
        else:
            self.children(parent,collect,0)
        return handles

    def pid(self,h):
        p=self.w.DWORD()
        self.process(h,self.c.byref(p))
        return p.value

    def minimized_details(self,h):
        """A minimized top-level window is activity evidence only. Never send it to a painter."""
        if not self.visible(h) or not self.minimized(h):
            return
        cls=self.c.create_unicode_buffer(160)
        if not self.cls(h,cls,160) or cls.value in _SHELL:
            return
        if self.style(h,-16)&0x40000000:
            return
        ext=self.style(h,-20)
        if ext&(0x20|0x08000000|0x80) or (not ext&0x40000 and self.owner(h,4)):
            return
        cloak=self.w.DWORD()
        if self.attr(h,14,self.c.byref(cloak),self.c.sizeof(cloak))!=0 or cloak.value:
            return
        return self.pid(h),cls.value,False

    def details(self,h,child=False):
        if not self.visible(h) or self.minimized(h):
            return
        cls=self.c.create_unicode_buffer(160)
        if not self.cls(h,cls,160) or cls.value in _SHELL:
            return
        if child and cls.value!="Windows.UI.Core.CoreWindow":
            return
        if not child:
            cloaked=self.w.DWORD()
            if self.attr(h,14,self.c.byref(cloaked),self.c.sizeof(cloaked))!=0 or cloaked.value:
                return
            if self.style(h,-16)&0x40000000:
                return
        ext=self.style(h,-20)
        if ext&(0x20|0x08000000):
            return
        rect=self.w.RECT()
        if (not self.rect(h,self.c.byref(rect)) or rect.right-rect.left<96
                or rect.bottom-rect.top<48):
            return
        auxiliary=not child and (bool(ext&0x80) or (not ext&0x40000 and bool(self.owner(h,4))))
        return self.pid(h),cls.value,auxiliary


def _running(view):
    import os
    import psutil
    import frames
    user=psutil.Process().username()
    if not user:
        return {}
    own=os.getpid()
    results={}
    cache={}
    skipped=(frames.SKIP-{"chatgpt.exe","codex.exe","applicationframehost.exe"})|_HIDDEN

    minimized_keys=set()
    def inspect(h,child=False):
        try:
            detail=view.details(h,child)
            iconic=False
            if not detail and not child and hasattr(view,"minimized_details"):
                detail=view.minimized_details(h)
                iconic=bool(detail)
            if not detail:
                return
            pid,cls,auxiliary=detail
            if not pid or pid==own:
                return
            if pid not in cache:
                proc=psutil.Process(pid)
                name=_safe_exe(proc.name())
                if not name or name in skipped or proc.username()!=user:
                    cache[pid]=None
                else:
                    package=""
                    if name in _OPENAI or child or name=="windowsterminal.exe":
                        try:
                            package=view.package(pid)
                        except (OSError,ValueError,AttributeError):
                            pass
                    cache[pid]=(name,package)
            if not cache[pid] or view.pid(h)!=pid:
                return
            name,package=cache[pid]
            if name=="applicationframehost.exe":
                if not child and cls=="ApplicationFrameWindow":
                    for sub in view.handles(h):
                        inspect(sub,True)
                return
            if auxiliary and name not in _OPENAI:
                return
            if name=="explorer.exe" and cls not in ("CabinetWClass","ExploreWClass"):
                return
            if name=="codex.exe" and cls in ("ConsoleWindowClass","CASCADIA_HOSTING_WINDOW_CLASS"):
                return
            if child and package not in _FAMILIES:
                return
            canonical=_ALIASES.get(name,name)
            if child or (name=="windowsterminal.exe" and package=="microsoft.windowsterminalpreview"):
                canonical=_FAMILIES[package]
            # A process alone (including the CLI) cannot reach this point.
            if iconic:
                if canonical not in _APPS or canonical in results:
                    return
                minimized_keys.add(canonical)
            else:
                minimized_keys.discard(canonical)
            results[canonical]=(name,package)
        except (OSError,psutil.Error,ValueError,AttributeError):
            return
    for h in view.handles():
        inspect(h)
    if hasattr(view,"minimized_details"):
        view.minimized_keys=minimized_keys
    return results


def _local(path):
    import targets as t
    return (path.is_absolute() and not str(path).startswith(("\\\\","//"))
            and ".." not in path.parts and not t.linked(path))


def _installed(view):
    """Directory names are hints only; require OS confirmation for current user."""
    import adapters as a
    base=a.LOCAL/"Packages"
    found={}
    if _local(base) and base.is_dir():
        for index,entry in enumerate(base.iterdir()):
            if index>=768:
                break
            family=_family(entry.name)
            if not family:
                continue
            try:
                if _local(entry) and entry.is_dir() and view.installed(entry.name):
                    found[_FAMILIES[family]]=family
            except (OSError,ValueError):
                continue
    return found


def _configured():
    """Check existence at fixed user locations only. Never load a setting or a note."""
    import adapters as a
    import targets as t
    local,roam,user=a.LOCAL,a.ROAM,a.USER
    paths={
        "windowsterminal.exe":(t.TERMINAL,local/"Microsoft/Windows Terminal/settings.json"),
        "windowsterminalpreview.exe":(local/"Packages/Microsoft.WindowsTerminalPreview_8wekyb3d8bbwe/LocalState/settings.json",),
        "wezterm-gui.exe":(user/".config/wezterm/wezterm.lua",user/".wezterm.lua"),
        "obsidian.exe":(roam/"obsidian/obsidian.json",),
        "typora.exe":(roam/"Typora/themes",),
        "mintty.exe":(roam/"mintty/config",),
        "everything.exe":(roam/"Everything/Everything.ini",),
        "notepad++.exe":(roam/"Notepad++/config.xml",roam/"Notepad++/stylers.xml"),
        "alacritty.exe":(roam/"alacritty/alacritty.toml",),
        "code.exe":(roam/"Code/User/settings.json",),
        "code - insiders.exe":(roam/"Code - Insiders/User/settings.json",),
        "vscodium.exe":(roam/"VSCodium/User/settings.json",),
        "cursor.exe":(roam/"Cursor/User/settings.json",),
        "windsurf.exe":(roam/"Windsurf/User/settings.json",),
        "trae.exe":(roam/"Trae/User/settings.json",),
        "antigravity.exe":(roam/"Antigravity/User/settings.json",user/".gemini/config/config.json"),
        "obs64.exe":(roam/"obs-studio/user.ini",),
        "flclash.exe":(roam/"com.follow/clash/shared_preferences.json",),
        "clash-verge.exe":(roam/"io.github.clash-verge-rev.clash-verge-rev/verge.yaml",),
        "powertoys.exe":(local/"Microsoft/PowerToys/FancyZones/settings.json",),
    }
    ready=set()
    for key,targets in paths.items():
        for path in targets:
            try:
                if _local(path) and (path.is_dir() if key=="typora.exe" else
                                     path.is_file() and path.stat().st_size<=2_000_000):
                    ready.add(key)
                    break
            except (OSError,ValueError):
                continue
    return ready


def _hint(key,app,configured):
    if key in _OPENAI:
        return "未接入聊天背景图 · 桌面版"
    if app.capability=="native":
        if not configured:
            return "图片适配需先保存用户设置"
        return {"obsidian":"可用图片 · 请逐库选用片段",
                "git":"图片需另开 Git Bash"}.get(app.route,"有图片接口 · 待核对配置")
    if app.capability=="manual":
        return "新标签页主题需手动加载"
    if app.capability=="palette":
        return "仅配色 · 不含背景图"
    return "暂无应用内图片适配"


def observe():
    """In-memory advisory rows, independent of tint eligibility or sync consent."""
    import psutil
    errors=(OSError,ValueError,ImportError,AttributeError,psutil.Error)
    try:
        view=_WindowsView()
    except errors:
        view=None
    try:
        running=_running(view) if view else {}
    except errors:
        running={}
    try:
        installed=_installed(view) if view else {}
    except errors:
        installed={}
    try:
        configured=_configured()
    except errors:
        configured=set()
    active_families={family for _,family in running.values() if family}
    # A modern ChatGPT.exe may have the Store family OpenAI.Codex. Never use
    # a CLI configuration file as proof of a GUI, image support, or consent.
    keys=set(running)|set(configured)|{key for key,family in installed.items() if family not in active_families}
    rows=[]
    for key in keys:
        name,family=running.get(key,("",installed.get(key,"")))
        app=_APPS.get(key,_App(key))
        source="运行中" if key in running else "已安装" if key in installed else "配置已识别"
        display="ChatGPT / Codex" if family=="openai.codex" else app.name
        if family=="openai.codex" and key not in running and "chatgpt.exe" in running:
            display="Codex（安装包）"
        minimized=key in getattr(view,"minimized_keys",())
        activity="运行中（最小化）" if minimized else source
        rows.append(dict(id="observed/"+key,name=display,exe=name,source=source,
                         capability=app.capability,route=app.route,packaged=bool(family),
                         minimized=minimized,config_ready=key in configured,status=activity+" · "+_hint(key,app,key in configured)))
    return tuple(sorted(rows,key=lambda r:(r["source"]!="运行中",r["id"].removeprefix("observed/") not in _OPENAI,
                                          r["source"]!="已安装",r["name"].casefold(),r["id"])))
