"""VS Code User-scope colors, syntax and semantic rules, never workspace files.

Only keys we own are saved, not user settings files. Runtime state can differ from
these files: workspace, remote and named profiles can override this default scope.
"""
from copy import deepcopy
import json
import re

import adapters
import palette
import targets as t

WORKBENCH = "workbench.colorCustomizations"
SYNTAX = "editor.tokenColorCustomizations"
SEMANTIC = "editor.semanticTokenColorCustomizations"
MISSING = object()


def layers(p):
    """Public VS Code theme-color IDs; translucent decorations must not hide tokens."""
    d = p[p["mode"]]
    groups = {
        "border": "editorIndentGuide.background1 editorRuler.foreground panelSection.border "
                  "notifications.border settings.textInputBorder editorBracketMatch.border",
        "accent": "editorIndentGuide.activeBackground1 panelTitle.activeBorder "
                  "list.highlightForeground editorSuggestWidget.highlightForeground "
                  "settings.focusedRowBorder editor.findMatchBorder",
        "muted": "editorWhitespace.foreground panelTitle.inactiveForeground",
        "ink": "panelTitle.activeForeground editorSuggestWidget.selectedForeground "
               "quickInputList.focusForeground notifications.foreground settings.textInputForeground",
        "selection": "quickInputList.focusBackground editorSuggestWidget.selectedBackground",
        "elevated": "notifications.background settings.textInputBackground",
        "added": "gitDecoration.addedResourceForeground gitDecoration.untrackedResourceForeground",
        "removed": "gitDecoration.deletedResourceForeground notificationsErrorIcon.foreground",
        "info": "gitDecoration.modifiedResourceForeground notificationsInfoIcon.foreground",
        "warning": "gitDecoration.conflictingResourceForeground notificationsWarningIcon.foreground",
    }
    result = {key: d[role] for role, names in groups.items() for key in names.split()}
    for role, opacity, names in (
        ("accent", "10", "editor.lineHighlightBackground"),
        ("accent", "31", "editor.wordHighlightBackground editor.selectionHighlightBackground"),
        ("tertiary", "35", "editor.wordHighlightStrongBackground editorBracketMatch.background"),
        ("warning", "42", "editor.findMatchBackground"),
        ("warning", "26", "editor.findMatchHighlightBackground searchEditor.findMatchBackground"),
        ("added", "20", "diffEditor.insertedLineBackground"),
        ("removed", "20", "diffEditor.removedLineBackground"),
        ("added", "34", "diffEditor.insertedTextBackground"),
        ("removed", "34", "diffEditor.removedTextBackground"),
    ):
        result.update({key: d[role] + opacity for key in names.split()})
    return result


def tokens(p):
    d = p[p["mode"]]
    # Use the actual background and selected text surfaces, not palette hue alone.
    bg = [d[role] for role in ("surface", "selection", "accent_soft")]
    roles = {"comments":"muted", "strings":"added", "numbers":"warning",
             "keywords":"accent", "types":"tertiary", "functions":"info", "variables":"ink"}
    syntax = {key: palette.readable(d[role], bg, 4.5) for key, role in roles.items()}
    groups = {"types":"type class interface enum struct typeParameter", "functions":"function method",
              "keywords":"keyword modifier", "strings":"string", "numbers":"number",
              "comments":"comment", "variables":"variable parameter property"}
    rules = {key: syntax[role] for role, names in groups.items() for key in names.split()}
    return syntax, rules


def _object(data, key):
    obj = data.get(key, {})
    if not isinstance(obj, dict):
        raise ValueError("invalid VS Code color customization")
    return obj


def _edit(text, edits, newline=None):
    """Splice one object in one pass. Preserve comments, BOM (caller), CRLF and siblings."""
    from discover import cleaned, mask_comments, parse
    if not edits:
        return text
    expected = parse(text)
    masked = mask_comments(text)
    plain = cleaned(text)
    skip_space = re.compile(r"\s*").match
    dec = json.JSONDecoder()
    def skip(pos):
        return skip_space(plain, pos).end()
    start = skip(0) + 1
    pos = skip(start)
    operations = []
    previous_comma = None
    live = 0
    for _ in range(len(expected)):
        begin = pos
        key, pos = dec.raw_decode(plain, pos)
        key_end = pos
        colon = skip(pos)
        value_start = skip(colon + 1)
        _, end = dec.raw_decode(plain, value_start)
        pos = skip_space(masked, end).end()
        comma = pos if masked[pos] == "," else None
        if comma is not None:
            pos = skip(comma + 1)
        if key in edits and edits[key] is MISSING:
            # Delete the managed key, colon and value separately so a comment
            # between the three survives even if this key was added by Inhue.
            if masked[begin:end] == text[begin:end]:
                # Remove the indentation added for a generated property so a
                # repeated on/off cycle cannot bloat an existing settings file.
                for indent in ("\r\n  ", "\n  "):
                    if text[:begin].endswith(indent):
                        begin -= len(indent)
                        break
                operations.append((begin, end, ""))
            else:
                operations.extend([(begin, key_end, ""), (colon, colon+1, ""), (value_start, end, "")])
            if comma is not None:
                operations.append((comma, comma+1, ""))
            elif previous_comma is not None:
                operations.append((previous_comma, previous_comma+1, ""))
            del expected[key]
        else:
            previous_comma = comma
            live += 1
            if key in edits and edits[key] != expected[key]:
                operations.append((value_start, end, json.dumps(edits[key], ensure_ascii=False)))
                expected[key] = edits[key]
    additions = {k:v for k,v in edits.items() if v is not MISSING and k not in expected}
    if additions:
        newline = newline or ("\r\n" if "\r\n" in text else "\n")
        parts = [json.dumps(k) + ": " + json.dumps(v, ensure_ascii=False) for k,v in additions.items()]
        prefix = newline + "  "
        operations.append((start, start, prefix + ("," + prefix).join(parts) + ("," if live else "")))
        expected.update(additions)
    # Descending ranges keep offsets valid when earlier text changes.
    for i,j,replacement in sorted(operations, reverse=True):
        text = text[:i] + replacement + text[j:]
    if parse(text) != expected:
        raise ValueError("unrelated VS Code settings changed")
    return text


def _section(text, key, edits, original):
    from discover import object_range, parse, mask_comments
    if not edits:
        return text
    newline = "\r\n" if "\r\n" in text else "\n"
    loc = object_range(text, key)
    part = text[slice(*loc)] if loc else "{}"
    if key == SEMANTIC:
        rules = object_range(part, "rules")
        inner = part[slice(*rules)] if rules else "{}"
        rendered = _edit(inner, edits, newline)
        if not original["rulesExisted"] and not parse(rendered) and mask_comments(rendered) == rendered:
            updated = _edit(part, {"rules": MISSING})
        elif rules:
            updated = part[:rules[0]] + rendered + part[rules[1]:]
        else:
            updated = _edit(part, {"rules": parse(rendered)}, newline)
    else:
        updated = _edit(part, edits, newline)
    if not original["existed"] and not parse(updated) and mask_comments(updated) == updated:
        return _edit(text, {key:MISSING})
    if loc:
        return text[:loc[0]] + updated + text[loc[1]:]
    return _edit(text, {key:parse(updated)})


def _section_state(receipt, key):
    # The first format stored only {"colors":..., "existed":...}.
    return receipt if key == WORKBENCH else receipt.get(key, {})


def _scope_status(doc, protected, profile):
    notices = []
    if any(any(k.startswith("[") for k in _object(doc, name))
           for name in (WORKBENCH, SYNTAX, SEMANTIC)):
        notices.append("有主题专属规则")
    if doc.get("window.autoDetectColorScheme"):
        notices.append("跟随系统")
    variants = profile.path.parent / "profiles"
    if not t.linked(variants) and variants.is_dir():
        notices.append("其他 Profile 未改")
    if protected:
        notices.append("保留自定义规则")
    suffix = (" · " + "、".join(notices)) if notices else ""
    return "默认用户配色 · 待确认" + suffix


def apply(manager, profile, text, p, base_colors):
    """Patch only default User settings. Named profiles must be selected separately."""
    from discover import parse
    path = profile.path
    if (path.parent.parent.parent != adapters.ROAM or path.parent.name != "User"
            or path.parent.parent.name.casefold() not in {"code","code - insiders"}
            or path.name != "settings.json" or t.linked(path)):
        raise ValueError("unexpected VS Code scope")
    key = profile.key
    rec = manager.state.get(key)
    if not p and not rec:
        return "已关闭"
    raw = path.read_bytes()
    if len(raw) > 2_000_000 or raw.decode("utf-8-sig") != text:
        raise RuntimeError("VS Code settings changed")
    doc = parse(text)
    result = text
    before = deepcopy(rec["original"]) if rec else {}
    last = deepcopy(rec["last"]) if rec else {}
    syntax, rules = tokens(p) if p else ({},{})
    new = {WORKBENCH:{**base_colors, **layers(p)} if p else {}, SYNTAX:syntax, SEMANTIC:rules}
    protected = conflict = False
    for section, desired in new.items():
        old = _section_state(last, section).get("colors", {})
        if not p and not old:
            continue
        custom = _object(doc, section)
        existing = _object(custom, "rules") if section == SEMANTIC else custom
        original = before if section == WORKBENCH else before.setdefault(section,{})
        original.setdefault("existed", section in doc)
        original.setdefault("colors", {})
        if section == SEMANTIC:
            original.setdefault("rulesExisted", "rules" in custom)
        changes = {}
        if p:
            if any(existing.get(k,MISSING) != value for k,value in old.items()):
                return "检测到手动配色，保留原样"
            managed = dict(old)
            for k,value in desired.items():
                if k not in old and k in existing:
                    # Existing user syntax, object/font styles and advanced rules are never ours.
                    if k not in base_colors or section != WORKBENCH:
                        protected = True
                        continue
                    if isinstance(existing[k], (dict,list)):
                        raise ValueError("invalid workbench color")
                    original["colors"][k] = existing[k]
                if existing.get(k,MISSING) != value:
                    changes[k] = value
                managed[k] = value
            if section == WORKBENCH:
                last.update(colors=managed,existed=True)
            else:
                last[section] = dict(colors=managed,existed=True)
        else:
            for k,value in old.items():
                original_value = original["colors"].get(k, MISSING)
                current = existing.get(k, MISSING)
                if current == value:
                    if current != original_value:
                        changes[k] = original_value
                elif current != original_value:
                    conflict = True
        result = _section(result, section, changes, original)
    if text != result:
        data = t.encode(raw, result)
        if len(data) > 2_000_000:
            raise ValueError("oversized VS Code settings")
        if p:
            manager.state[key] = dict(original=before, last=last)
            try:
                manager.flush()
            except Exception:
                if rec:
                    manager.state[key] = rec
                else:
                    manager.state.pop(key, None)
                raise
        try:
            t.atomic(path, data, raw)
        except Exception:
            if p and not t.linked(path) and path.is_file() and path.read_bytes() != data:
                if rec:
                    manager.state[key] = rec
                    manager.flush()
                else:
                    manager.forget(key)
            raise
        if path.read_bytes() != data:
            raise OSError("VS Code readback mismatch")
    if not p:
        manager.forget(key)
        return "保留手动修改，其余已恢复" if conflict else "已关闭"
    return _scope_status(doc, protected, profile)
