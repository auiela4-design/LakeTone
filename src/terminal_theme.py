"""Windows Terminal settings: one JSONC transaction for packaged and discovered installs.

Only profiles.defaults and our named scheme belong to us.  The running tab and
per-profile settings remain under Terminal/user control; disk evidence is V1.
"""
from pathlib import Path
import json

from discover import cleaned, mask_comments, merge, object_range, parse
import palette
import targets as t

ABSENT = object()
IMAGE = "backgroundImage"
SCHEME = "colorScheme"


def _settings(doc):
    profiles = doc["profiles"]
    if not isinstance(profiles, dict):
        raise ValueError("invalid terminal profiles")
    defaults = profiles.get("defaults", {})
    entries = profiles.get("list", [])
    schemes = doc.get("schemes", [])
    if (not isinstance(defaults, dict) or not isinstance(entries, list)
            or not all(isinstance(x, dict) for x in entries)
            or not isinstance(schemes, list)
            or not all(isinstance(x, dict) and isinstance(x.get("name"), str) for x in schemes)):
        raise ValueError("invalid terminal settings")
    return defaults, entries, schemes


def _normalize(value):
    """Accept both pre-scene receipt formats; never claim pre-existing backgrounds."""
    if "fields" in value:
        return value
    if "own" in value:  # Windows Terminal built-in adapter
        fields = {SCHEME: value["scheme"]} if value["scheme"] is not None else {}
        return dict(fields=fields, scheme=value["own"], hadDefaults=True, hadSchemes=True)
    # Discovered preview/portable variants used a different field layout.
    return dict(fields={SCHEME: value[SCHEME]} if SCHEME in value else {},
                scheme=value["scheme"], hadDefaults=value["hadDefaults"], hadSchemes=value["hadSchemes"])


def _replace_scheme(text, doc, old, new, had_schemes):
    """Splice one array element; preserve comments/trailing commas on other entries."""
    if old == new:
        return text
    encoded = json.dumps(new, ensure_ascii=False, separators=(", ", ": "))
    values = doc.get("schemes", [])
    pair = object_range(text, "schemes")
    if not pair:
        return merge(text, {"schemes": [new]}) if new else text
    if old is not None and not new and len(values) == 1 and not had_schemes:
        return merge(text, {"schemes": None})
    lo, hi = pair
    region = text[lo:hi]
    spans = _array_spans(region, values)
    if old is None:
        at = spans[-1][1] if spans else 1
        region = region[:at] + (", " if spans else "") + encoded + region[at:]
    else:
        idx = values.index(old)
        start, end = spans[idx]
        if new is None:
            commas = mask_comments(region)
            if idx:
                comma = commas.index(",", spans[idx-1][1], start)
            else:
                comma = commas.find(",", end, spans[1][0] if len(spans) > 1 else len(region))
            if comma >= 0:
                region = region[:comma] + " " + region[comma+1:]
            encoded = ""
        region = region[:start] + encoded + region[end:]
    return text[:lo] + region + text[hi:]


def _array_spans(region, values):
    mask = cleaned(region)
    decoder = json.JSONDecoder()
    spans = []
    position = 1
    for _ in values:
        while mask[position].isspace():
            position += 1
        start = position
        _, position = decoder.raw_decode(mask, position)
        spans.append((start, position))
        while mask[position].isspace():
            position += 1
        if mask[position] == ",":
            position += 1
    return spans


LEGACY = "Inhue Preview Test"


def clear_legacy_preview(path):
    if t.linked(path) or not path.is_file() or path.stat().st_size > 2_000_000:
        raise ValueError("unsafe terminal settings")
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig")
    doc = parse(text)
    defaults, entries, schemes = _settings(doc)
    for scheme in schemes.copy():
        if scheme["name"] == LEGACY:
            text = _replace_scheme(text, doc, scheme, None, True)
            schemes.remove(scheme)
    lo, hi = object_range(text, "profiles")
    pro = text[lo:hi]
    if entries:
        i, j = object_range(pro, "list")
        spans = _array_spans(pro[i:j], entries)
        for row, (a, b) in reversed(list(zip(entries, spans))):
            if row.get(SCHEME) == LEGACY:
                pro = pro[:i+a] + merge(pro[i+a:i+b], {SCHEME: None}) + pro[i+b:]
                del row[SCHEME]
    if defaults.get(SCHEME) == LEGACY:
        i, j = object_range(pro, "defaults")
        pro = pro[:i] + merge(pro[i:j], {SCHEME: None}) + pro[j:]
        del defaults[SCHEME]
    result = text[:lo] + pro + text[hi:]
    if parse(result) != doc:
        raise ValueError("unrelated terminal settings changed")
    payload = t.encode(raw, result)
    if payload == raw:
        return False
    t.atomic(path, payload, raw)
    if t.linked(path) or path.read_bytes() != payload:
        raise OSError("terminal readback mismatch")
    return True


def _render(text, doc, patch, old, new, original):
    start, end = object_range(text, "profiles")
    pro = text[start:end]
    loc = object_range(pro, "defaults")
    if loc:
        i, j = loc
        updated = merge(pro[i:j], patch, deletion=ABSENT)
        if not original["hadDefaults"] and not parse(updated):
            pro = merge(pro, {"defaults": None})
        else:
            pro = pro[:i] + updated + pro[j:]
    elif any(v is not ABSENT for v in patch.values()):
        pro = merge(pro, {"defaults": {k: v for k, v in patch.items() if v is not ABSENT}})
    text = text[:start] + pro + text[end:]
    return _replace_scheme(text, doc, old, new, original["hadSchemes"])


def _expected(doc, patch, old, new, original):
    """Verify untouched keys and list members as well as our new values."""
    from copy import deepcopy
    result = deepcopy(doc)
    profiles = result["profiles"]
    defaults = profiles.setdefault("defaults", {})
    for key, value in patch.items():
        if value is ABSENT:
            defaults.pop(key, None)
        else:
            defaults[key] = value
    if not defaults and not original["hadDefaults"]:
        profiles.pop("defaults", None)
    if old != new:
        schemes = result.setdefault("schemes", [])
        if old is None:
            schemes.append(new)
        elif new is None:
            schemes.remove(old)
        else:
            schemes[schemes.index(old)] = new
        if not schemes and not original["hadSchemes"]:
            result.pop("schemes", None)
    return result


def _references(value, name):
    return value == name or isinstance(value, dict) and name in value.values()


from evidence import Result

def _status(doc, asset):
    defaults, entries, _ = _settings(doc)
    overrides=[]
    for index,entry in enumerate(entries,1):
        if entry.get("hidden"):
            continue
        flags=[]
        if asset and entry.get("backgroundImageOpacity",1)==0:
            flags.append("透明度为零")
        if asset and entry.get(IMAGE,asset)!=asset:
            flags.append("独立背景" if entry.get(IMAGE) else "背景留空")
        if entry.get(SCHEME,"Inhue")!="Inhue":
            flags.append("配色" if flags else "仅配色")
        if flags:
            overrides.append(f"#{index} "+"/".join(flags))
    overridden=len(overrides)
    if asset and (defaults.get(IMAGE) != asset or defaults.get("backgroundImageOpacity", 1) == 0):
        return Result("仅配色 · 保留原背景设置，待确认","verified","IMAGE_OVERRIDE",art="palette")
    legacy=any(s.get("name")==LEGACY for s in doc.get("schemes",[]))
    detail=" · 含旧试映" if legacy else ""
    if overridden:
        detail+=" · "+"，".join(overrides[:4])+(" 等" if overridden>4 else "")
    if overridden or legacy:
        return Result(f"默认已写 · {overridden} 个配置有覆盖{detail}，活动项待确认","verified",
                      "CHECK_PROFILE","unknown","written" if asset else "palette")
    return Result("场景已写入 · 效果待确认","verified","CHECK_PROFILE","unknown","written") if asset else Result("已同步","verified","COLOR_ONLY",art="palette")


def apply(manager, key, path, p, *, expected_text=None):
    record = manager.state.get(key)
    if not record and not p:
        return "已关闭"
    if t.linked(path):
        raise OSError("symbolic link")
    if path.stat().st_size > 2_000_000:
        raise ValueError("oversized settings")
    raw = path.read_bytes()
    if len(raw) > 2_000_000:
        raise ValueError("oversized settings")
    text = raw.decode("utf-8-sig")
    if expected_text is not None and text != expected_text:
        raise RuntimeError("设置文件同时被修改")
    doc = parse(text)
    defaults, entries, schemes = _settings(doc)
    last = _normalize(record["last"]) if record else None
    original = _normalize(record["original"]) if record else dict(
        fields={SCHEME: defaults[SCHEME]} if SCHEME in defaults else {}, scheme=None,
        hadDefaults="defaults" in doc["profiles"], hadSchemes="schemes" in doc)
    name = ((last or {}).get("scheme") or {}).get("name", "Inhue")
    matches = [s for s in schemes if s["name"] == name]
    if len(matches) > 1:
        raise ValueError("duplicate terminal scheme")
    owned = matches[0] if matches else None
    fields = last["fields"] if last else {}
    patch = {}
    conflict = False
    if p:
        adopting = key in getattr(manager, "adopt", ())
        if (not record or name != "Inhue") and any(s["name"] == "Inhue" for s in schemes):
            if not adopting or record:
                return "已有同名主题，未覆盖"
            original["scheme"] = owned
        new = palette.terminal(p)
        target = dict(fields, colorScheme="Inhue")
        asset = p.get("scene_asset")
        if asset and (IMAGE in fields or IMAGE not in defaults):
            file = Path(asset)
            if (not file.is_absolute() or not file.is_relative_to(t.DATA / "scenes")
                    or ".." in file.parts or t.linked(file) or not file.is_file()):
                raise OSError("invalid scene asset")
            target[IMAGE] = str(file)
            # Do not claim independent user preferences such as custom image opacity.
            for k, value in (("backgroundImageOpacity", 1.0), ("backgroundImageStretchMode", "uniformToFill")):
                if k in fields or k not in defaults:
                    target[k] = value
        if last and not adopting:
            changed = ["scheme"] if owned not in (last["scheme"], new) else []
            changed.extend(k for k in fields if defaults.get(k, ABSENT) not in (fields[k], target[k]))
            if changed:
                return Result("保留手动修改，未覆盖 · "+", ".join(changed),"conflict","PROFILE_CHANGED")
        patch = {k: v for k, v in target.items() if defaults.get(k, ABSENT) != v}
        receipt = dict(fields=target, scheme=new, hadDefaults=True, hadSchemes=True)
    else:
        for k, value in fields.items():
            current = defaults.get(k, ABSENT)
            before = original["fields"].get(k, ABSENT)
            if current == value:
                if current != before:
                    patch[k] = before
            elif current != before:
                conflict = True
        # A user may have explicitly chosen our scheme on a profile since application.
        # Do not orphan that reference or delete a user-edited scheme.
        new = original["scheme"]
        will_select = patch.get(SCHEME, defaults.get(SCHEME))
        if owned != last["scheme"] or (new is None and (_references(will_select, name)
                or any(_references(row.get(SCHEME), name) for row in entries))):
            conflict = True
            new = owned
    if patch or new != owned:
        result = _render(text, doc, patch, owned, new, original)
        expected = _expected(doc, patch, owned, new, original)
        if parse(result) != expected:
            raise ValueError("terminal patch changed unrelated fields")
        payload = t.encode(raw, result)
        if p:
            manager.state[key] = dict(original=record["original"] if record else original, last=receipt)
            try:
                manager.flush()
            except Exception:
                # Do not let a later adapter flush an uncommitted receipt.
                if record:
                    manager.state[key] = record
                else:
                    manager.state.pop(key, None)
                raise
        try:
            t.atomic(path, payload, raw)
        except Exception:
            # A rejected replacement (including a concurrent external edit) must
            # not displace the receipt of the last successfully written theme.
            if p and not t.linked(path) and path.is_file() and path.read_bytes() != payload:
                if record:
                    manager.state[key] = record
                    manager.flush()
                else:
                    manager.forget(key)
            raise
        doc = parse(path.read_bytes().decode("utf-8-sig"))
        if doc != expected:
            raise OSError("terminal readback mismatch")
    elif p and record and last != receipt:
        manager.save(key, original, receipt)
    if not p:
        manager.forget(key)
        return "保留手动修改，其余已恢复" if conflict else "已关闭"
    return _status(doc, asset)
