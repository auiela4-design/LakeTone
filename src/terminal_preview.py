"""Opt-in Windows Terminal preview. Never edit settings.json, even temporarily.

An independent per-user JSON fragment supplies one dedicated profile and scheme:
https://learn.microsoft.com/windows/terminal/json-fragment-extensions
The receipt holds only SHA-256 hashes, never the user's settings or wallpaper.
"""
from hashlib import sha256
import ctypes as C
from ctypes import wintypes as W
import json
from pathlib import Path
import subprocess

from PIL import Image

import discover
import palette
import scene
import targets as t

APP = "Inhue.Preview"
PROFILE = "入画 · 壁纸试映"
SCHEME = "Inhue.Preview.Scene"
# Terminal fragment namespace -> APP -> PROFILE, UUIDv5 over UTF-16LE.
GUID = "{26020565-4f4f-599e-97d6-03cc4d3fb81f}"
SIZE = (1440, 900)


def fragment_path():
    return t.HOME.parent / "Microsoft/Windows Terminal/Fragments" / APP / "wallpaper.json"


def receipt_path():
    # Keep the gallery independent of DATA: creating it would suppress legacy migration.
    return t.HOME / "preview" / "owned.json"


def _read(path, limit):
    if t.linked(path):
        raise RuntimeError("路径包含链接，未改动")
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    if not path.is_file() or stat.st_size > limit:
        raise ValueError("unexpected file")
    raw = path.read_bytes()
    if len(raw) > limit:
        raise ValueError("unexpected file size")
    return raw


def _digest(raw):
    return sha256(raw).hexdigest()


def _owned():
    fragment = _read(fragment_path(), 65536)
    ledger = _read(receipt_path(), 512)
    if fragment is not None:
        hashes = json.loads(ledger) if ledger else []
        if not isinstance(hashes, list) or _digest(fragment) not in hashes:
            raise RuntimeError("试映片段已有其他内容，已保留；请检查 Inhue.Preview")
    return fragment, ledger


def _same_guid(value):
    return str(value).casefold().strip("{}") == GUID.strip("{}")


def _guard_settings(removing=False):
    """Check Store and unpackaged stable settings; never splice either JSONC."""
    found = False
    standalone = t.HOME.parent / "Microsoft/Windows Terminal/settings.json"
    for path in (t.TERMINAL, standalone):
        raw = _read(path, 2_000_000)
        if raw is not None:
            found = True
            _guard_doc(discover.parse(raw.decode("utf-8-sig")), removing)
    if not found and not removing:
        raise RuntimeError("请先打开一次 Windows Terminal 正式版并保存设置，再试映")


def _guard_doc(doc, removing):
    profiles = doc.get("profiles")
    if not isinstance(profiles, dict) or not isinstance(profiles.get("list", []), list):
        raise ValueError("invalid profiles")
    if not removing and APP in doc.get("disabledProfileSources", []):
        raise RuntimeError("Terminal 已禁用试映来源，未更改你的偏好")
    if _same_guid(doc.get("defaultProfile")) or doc.get("defaultProfile") == PROFILE:
        raise RuntimeError("此试映已设为默认，请先在终端切换默认配置")
    for item in [profiles.get("defaults", {}), *profiles.get("list", [])]:
        if not isinstance(item, dict):
            raise ValueError("invalid profile")
        if _same_guid(item.get("guid")) or item.get("name") == PROFILE:
            # Terminal can persist a reference for a dynamically generated profile.
            if (item.get("source") != APP or item.get("hidden")
                    or not _same_guid(item.get("guid"))
                    or item.get("name", PROFILE) != PROFILE
                    or set(item) - {"guid", "source", "name", "hidden"}):
                raise RuntimeError("发现同名或手动定制的配置，已保留；请先检查终端设置")
        selected = item.get("colorScheme")
        if selected == SCHEME or isinstance(selected, dict) and SCHEME in selected.values():
            raise RuntimeError("其他配置正在引用试映配色，请先切换配色")
    for item in doc.get("schemes", []):
        if not isinstance(item, dict):
            raise ValueError("invalid schemes")
        if item.get("name") == SCHEME:
            raise RuntimeError("已有同名配色，未覆盖")


def _payload(p, image):
    scheme = dict(palette.terminal(p), name=SCHEME)
    profile = dict(guid=GUID, name=PROFILE, hidden=False,
                   commandline=r"%SystemRoot%\System32\cmd.exe /d",
                   backgroundImage=str(image), backgroundImageOpacity=1.0,
                   backgroundImageStretchMode="uniformToFill",
                   colorScheme=SCHEME, useAcrylic=False, opacity=100,
                   tabColor=p[p["mode"]]["accent"])
    return (json.dumps(dict(profiles=[profile], schemes=[scheme]),
                       ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _write_receipt(hashes, before):
    raw = json.dumps(hashes).encode()
    t.atomic(receipt_path(), raw, before, create_only=before is None)
    return raw


def install(p, displayed):
    """Publish exactly the terminal image seen in the gallery, not the vivid master."""
    if t.high_contrast():
        raise RuntimeError("系统处于高对比度模式，已暂停试映")
    _guard_settings()
    before, ledger = _owned()
    asset = scene.ensure_asset(p, t.HOME / "preview/scenes", size=SIZE, variant="terminal")
    with Image.open(asset, formats=["PNG"]) as actual:
        if (displayed.mode != "RGB" or displayed.size != SIZE
                or actual.size != SIZE or actual.tobytes() != displayed.tobytes()):
            raise RuntimeError("预览与生成文件不一致，未更改试映配置")
    payload = _payload(p, asset)
    if payload == before:
        return
    pending = [_digest(payload)]
    if before is not None:
        # Either complete version is recoverable if the app exits between writes.
        pending.append(_digest(before))
    journal = _write_receipt(pending, ledger)
    path = fragment_path()
    t.atomic(path, payload, before, create_only=before is None)
    if _read(path, 65536) != payload:
        raise RuntimeError("试映片段回读不一致，未打开终端")
    if len(pending) > 1:
        _write_receipt(pending[:1], journal)


def remove():
    """Withdraw only unmodified, owned profile and scheme. Never close user tabs."""
    before, ledger = _owned()
    if before is None:
        return False
    _guard_settings(removing=True)
    path = fragment_path()
    if _read(path, 65536) != before:
        raise RuntimeError("试映片段已被修改，未移除")
    path.unlink()
    # The old bytes are no longer ours if someone recreates them later.
    # Keep the image itself available to older, still-open tabs.
    _write_receipt([], ledger)
    return True


def _app_alias(exe):
    # lstat can resolve non-symlink reparse points. The directory entry
    # itself exposes a Windows app-execution link tag without executing it.
    kernel = C.WinDLL("kernel32", use_last_error=True)
    first, close = kernel.FindFirstFileW, kernel.FindClose
    first.argtypes, first.restype = [W.LPCWSTR, C.POINTER(W.WIN32_FIND_DATAW)], W.HANDLE
    close.argtypes, close.restype = [W.HANDLE], W.BOOL
    data = W.WIN32_FIND_DATAW()
    handle = first(str(exe), C.byref(data))
    if not handle or handle == C.c_void_p(-1).value:
        return False
    try:
        return bool(data.dwFileAttributes & 0x400 and data.dwReserved0 == 0x8000001B)
    finally:
        close(handle)


def launch():
    """Request a separate window. Success means requested, not visually verified."""
    # Don't run an arbitrary wt.exe from a working directory or PATH.
    apps = t.HOME.parent / "Microsoft/WindowsApps"
    if t.linked(apps):
        return False
    for folder in (apps / "Microsoft.WindowsTerminal_8wekyb3d8bbwe", apps):
        exe = folder / "wt.exe"
        try:
            if t.linked(folder) or not _app_alias(exe):
                continue  # Windows IO_REPARSE_TAG_APPEXECLINK only.
            subprocess.Popen([str(exe), "-w", "new", "new-tab", "-p", PROFILE], shell=False)
            return True
        except OSError:
            continue
    return False
