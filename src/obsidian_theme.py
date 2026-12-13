"""Per-vault Obsidian CSS. Never read notes or change the vault's appearance settings.

https://obsidian.md/help/snippets
https://docs.obsidian.md/Reference/CSS%20variables/Foundations/Colors
"""
from base64 import b64encode
from copy import deepcopy
from functools import lru_cache
from io import BytesIO
import json
import re

from evidence import Result
import palette
import scene
import targets as t

_FIELDS = {
    "background-primary": "surface", "background-secondary": "panel",
    "background-primary-alt": "elevated", "background-secondary-alt": "canvas",
    "background-modifier-border": "border", "background-modifier-hover": "accent_soft",
    "background-modifier-border-focus": "accent", "background-modifier-form-field": "surface",
    "text-normal": "ink", "text-muted": "muted", "text-accent": "accent",
    "text-accent-hover": "tertiary", "text-selection": "selection",
    "text-error": "removed", "text-success": "added", "text-warning": "warning",
    "interactive-accent": "accent", "interactive-accent-hover": "tertiary",
    "text-on-accent": "surface", "link-color": "accent", "link-color-hover": "tertiary",
    "link-external-color": "secondary", "code-background": "canvas",
    "code-normal": "ink", "code-comment": "muted", "code-keyword": "tertiary",
    "code-string": "added", "code-function": "accent", "blockquote-border-color": "secondary",
    "nav-item-color": "secondary", "nav-item-color-active": "ink",
    "nav-item-background-active": "selection", "tab-text-color-active": "ink",
    "tab-background-active": "surface", "divider-color": "border",
    "divider-color-hover": "accent", "caret-color": "accent",
}


def read_flags(config, safe):
    """None means unreadable/unrecognized, not enabled. Never rewrite this file."""
    path = config / "appearance.json"
    try:
        if not safe(path):
            return None
        doc = t.read_json(path, {})
        flags = doc.get("enabledCssSnippets", []) if isinstance(doc, dict) else None
        if not isinstance(flags, list) or not all(isinstance(k, str) for k in flags):
            return None
        return frozenset(flags)
    except (OSError, ValueError, RecursionError):
        return None


def selected(manager, dest, options, safe):
    """Per-vault opt-in. Keep legacy managed vaults and the old exclusion list."""
    if dest.key in options.get("excluded", []):
        return False
    choices = options.get("obsidian_vaults", {})
    if isinstance(choices, dict) and dest.key in choices:
        return choices[dest.key] is True
    if any(dest.key + "/" + k in manager.state for k in ("inhue", "snippet")):
        return True
    # A previously enabled Inhue snippet is an existing user preference. A bare
    # "laketone" flag without an ownership receipt does not identify our file.
    return "inhue" in (read_flags(dest.path.parent.parent, safe) or ())


def _strip(p, mode):
    """Only embed this generated decoration. Never use the user's original file or URI."""
    if not p.get("scene"):
        return ""
    if p.get("_scene_follow") is True:
        import adapters
        red,green,blue=adapters.rgb(p[mode]["surface"])
        return ("  --inhue-scene: "+adapters.scene_uri(dict(p,mode=mode))+";\n"
                f"  --inhue-paper: rgba({red}, {green}, {blue}, 0.57);\n")
    pic = scene.render(dict(p, mode=mode), (480, 112), variant="terminal")
    stream = BytesIO()
    pic.save(stream, format="PNG")
    data = stream.getvalue()
    if len(data) > 65536:
        return ""
    return '  --inhue-scene: url("data:image/png;base64,' + b64encode(data).decode("ascii") + '");\n'


@lru_cache(maxsize=4)
def _render(payload):
    p = json.loads(payload)
    css = ["/* Inhue · generated workspace accent; no source image or external URLs */\n",
           "@media screen and (forced-colors: none) {\n"]
    for mode in ("dark", "light"):
        d = dict(p[mode])
        if not all(isinstance(d[k], str) and re.fullmatch(r"#[0-9a-fA-F]{6}", d[k])
                   for k in set(_FIELDS.values())):
            raise ValueError("invalid theme color")
        d["muted"] = palette.readable(d["muted"], [d[k] for k in ("surface", "panel", "canvas")], 4.5)
        css.append("body.theme-" + mode + " {\n")
        css.extend(f"  --{key}: {d[role]};\n" for key, role in _FIELDS.items())
        css.append(_strip(p, mode))
        css.append("}\n")
    # The legacy opt-in decorates chrome only. Whole-page decoration is separately
    # opt-in, screen-only, and deliberately avoids !important and all embeds.
    if p.get("scene"):
        if not p.get("_scene_follow"):
            css.append("""body.theme-dark .workspace .workspace-tab-header-container,
body.theme-light .workspace .workspace-tab-header-container {
  background-image: var(--inhue-scene, none);
  background-position: center;
  background-size: cover;
  background-repeat: no-repeat;
}
""")
        if p.get("_scene_follow") is True:
            css.append("""body .workspace-leaf-content[data-type="markdown"] > .view-content {
  background-color: var(--background-primary);
  background-image: var(--inhue-scene, none);
  background-position: center;
  background-size: cover;
  background-repeat: no-repeat;
}
body .workspace-leaf-content[data-type="markdown"] > .view-content > .markdown-source-view,
body .workspace-leaf-content[data-type="markdown"] > .view-content > .markdown-reading-view {
  background-color: var(--inhue-paper, var(--background-primary));
}
body .workspace-leaf-content[data-type="markdown"] > .view-content > .markdown-reading-view > .markdown-preview-view,
body .workspace-leaf-content[data-type="markdown"] > .view-content > .markdown-source-view > .cm-editor {
  background-color: transparent;
}
""")
    css.append("}\n")
    return "".join(css)


def snippet(p):
    keys = ("seed", "secondary", "tertiary", "style", "scene", "dark", "light", "_scene_follow")
    return _render(json.dumps({k: p[k] for k in keys if k in p}, sort_keys=True, allow_nan=False))


def update(edit, path, p, safe):
    """Keep the previous receipt on failed writes; never re-create a user deletion."""
    key = edit.name + "/inhue"
    prior = deepcopy(edit.m.state.get(key))
    css = snippet(p) if edit.on else ""
    if edit.on and prior:
        if not path.exists() or path.read_bytes().decode("utf-8-sig") != prior["last"]:
            raise RuntimeError("设置已被其他程序修改")
    try:
        edit.owned("inhue", path, css)
    except Exception:
        if edit.on and edit.m.state.get(key) != prior:
            if prior is None:
                edit.m.state.pop(key, None)
            else:
                edit.m.state[key] = prior
            edit.m.flush()
        raise
    if edit.on and (not safe(path) or path.read_bytes().decode("utf-8-sig") != css):
        raise OSError("snippet readback mismatch")
    # Only an owned snippet can be retired. A separately authored LakeTone
    # snippet is not ours, even if its name matches.
    old = edit.m.destination.legacy_path
    if old and edit.name + "/snippet" in edit.m.state:
        if not safe(old):
            raise OSError("symbolic link or oversized legacy snippet")
        edit.retire("snippet", old)
    if not edit.on:
        return
    flags = read_flags(path.parent.parent, safe)
    full=p.get("_scene_follow") is True
    art="manual" if full else "none"
    if flags is None:
        return Result("片段已写入 · 外观设置待核对","verified","FLAGS_UNKNOWN","unknown",art)
    if "inhue" not in flags:
        return Result("外观 → CSS 片段启用 inhue","verified","ENABLE_SNIPPET","manual",art)
    if not full:
        return Result("旧版顶栏片段 · 效果待确认","verified","HEADER_ONLY","enabled")
    return Result("整页已写入 · 片段开关已启用，显示待确认","verified","CHECK_NOTE","enabled","written")
