"""mintty user config + private colour file. No command line inspection or shell."""
from hashlib import sha256
from pathlib import Path
import re
from uuid import uuid4
import targets as t
from evidence import Result

TX="git/transaction"
THEME="git/inhue"

class Conflict(RuntimeError):
    pass

def locations():
    import adapters as a
    return (a.ROAM/"mintty/config",a.USER/".config/mintty/config",a.USER/".minttyrc")

def read(path):
    if t.linked(path) or str(path).startswith("\\\\"):
        raise OSError("symbolic link")
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size>2_000_000:
        raise ValueError("unsafe config")
    return path.read_bytes()

def digest(raw):
    return sha256(raw).hexdigest() if raw is not None else None

def put(path,before,after):
    if read(path)!=before:
        raise Conflict("写前检测到并发修改")
    if before==after:
        return
    if after is None:
        path.unlink()
    else:
        t.atomic(path,after,before,create_only=before is None)
    if read(path)!=after:
        raise Conflict("写后回读不一致")

def recover(m,paths,theme):
    tx=m.state.get(TX)
    if not tx:
        return
    path=paths[tx["index"]]
    config_hash=digest(read(path))
    active=read(theme)
    if config_hash==tx["after"] and digest(active)==tx["painted"]:
        for key,value in tx["changes"].items():
            if key not in (THEME,"git/ThemeFile","git/Background"):
                raise ValueError("invalid receipt")
            if value is None:
                m.state.pop(key,None)
            else:
                m.state[key]=value
    elif config_hash==tx["before"] and digest(active) in (tx["prior"],tx["painted"]):
        if digest(active)!=tx["prior"]:
            saved=m.state.get(THEME,{}).get("last")
            original=saved.encode() if saved is not None else None
            if digest(original)!=tx["prior"]:
                raise Conflict("部分完成 · 主题待恢复")
            put(theme,active,original)
    else:
        raise Conflict("部分完成 · 本轮文件已变化，请核对后恢复")
    m.forget(TX)

def line(text,key):
    rows=list(re.finditer(r"(?mi)^[ \t]*"+key+r"[ \t]*=[^\r\n]*(?:\r?\n|$)",text))
    if len(rows)>1:
        raise Conflict(key+" 重复 · 未写背景")
    return rows[0] if rows else None

def modify(edit,p,running):
    import adapters as a
    m=edit.m
    opts=getattr(m,"options",{})
    paths=locations()
    theme=paths[0].parent/"themes/Inhue"
    old=theme.with_name("LakeTone")
    recover(m,paths,theme)
    on=edit.on
    full=on and opts.get("scene_follow") is True
    image_only=on and opts.get("mintty_image_only") is True
    rec=m.state.get(THEME)
    prior=read(theme)
    notes=[]
    changes={}
    found=[i for i,f in enumerate(paths) if not t.linked(f) and f.is_file()]
    index=next((m.state[k].get("index",0) for k in ("git/ThemeFile","git/Background") if k in m.state),None)
    if index is None:
        index=found[-1] if found else 0
    if on and (len(found)>1 or (found and index not in found) or any(t.linked(f) for f in paths)):
        raise Conflict("多个或不安全的 mintty 配置 · 请核对实际入口，未写背景")
    path=paths[index]
    raw=read(path)
    text=(raw or b"").decode("utf-8-sig")
    nl="\r\n" if "\r\n" in text else "\n"
    painted=prior
    if not image_only:
        if prior is not None and not rec and on:
            raise Conflict("同名 themes/Inhue · 未写背景")
        if rec and (prior is None or prior.decode("utf-8-sig")!=rec["last"]):
            if on:
                raise Conflict("保留手改 themes/Inhue · 未写背景")
            notes.append("themes/Inhue")
        elif on:
            code=a.mintty(p)
            painted=code.encode()
            changes[THEME]=dict(rec or dict(original="",created=True),last=code)
        elif rec:
            painted=None if rec.get("created") else rec["original"].encode()
            changes[THEME]=None
            if "git/ThemeFile" not in m.state and line(text,"ThemeFile") and line(text,"ThemeFile")[0].partition("=")[2].strip()=="Inhue":
                # Never remove a file now used by a setting we do not own.
                changes.pop(THEME)
                painted=prior
                notes.append("ThemeFile 引用")
    if on and raw is None and (opts.get("mintty_existing_only") or rec or "git/ThemeFile" in m.state):
        return Result("未找到配置 · 请在 mintty 保存一次设置",reason="NO_CONFIG")
    if full and not image_only and line(text,"ThemeDark"):
        raise Conflict("存在 ThemeDark 覆盖 · 未写背景")
    if image_only and full:
        for field in ("ThemeFile","ThemeDark"):
            selector=line(text,field)
            name=selector[0].partition("=")[2].strip().strip('"') if selector else ""
            if not name or name.startswith(("\\","//")):
                continue
            ref=Path(name)
            if ref.drive and not ref.is_absolute():
                continue
            for candidate in dict.fromkeys((path.parent/"themes"/ref,theme.parent/ref,path.parent/ref)):
                try:
                    content=read(candidate)
                except (ValueError,OSError):
                    continue
                if content is not None:
                    bg=line(content.decode("utf-8-sig",errors="replace"),"Background")
                    if bg and bg[0].partition("=")[2].strip() not in ("","_"+a.native_scene(p).as_posix()):
                        raise Conflict("保留主题文件中的 Background · 未写背景")
                    break
    legacy=m.state.get("git/theme")
    if on and not image_only and legacy and read(old) is not None and read(old).decode("utf-8-sig")!=legacy["last"]:
        raise Conflict("保留手改 themes/LakeTone · 未写背景")
    created=False
    for field in ("ThemeFile","Background"):
        if image_only and field=="ThemeFile":
            continue
        key="git/"+field
        r=m.state.get(key)
        match=line(text,field)
        current=match[0] if match else None
        def value(s):
            return s.partition("=")[2].strip() if s is not None else None
        active=full if field=="Background" else on
        if r and value(current)!=value(r["last"]) and not (active and edit.adopting):
            if active:
                if field=="ThemeFile" and not line(text,"Background"):
                    return Result("主题文件 ThemeFile 有手改，未写背景 · 可切至仅图片模式或点接管",
                                  "conflict","THEMEFILE_CHANGED")
                raise Conflict("保留 "+field+" 修改或旧收据 · 未写背景")
            notes.append(field)
            if field=="ThemeFile" and current and "Inhue" in current:
                painted=prior
                changes.pop(THEME,None)
            continue
        if active:
            if field=="Background":
                if value(current) and not r and not edit.adopting:
                    notes.append("原背景 Background")
                    continue
                picture=a.native_scene(p).as_posix()
                if any(ord(c)<32 or c=="," for c in picture):
                    raise Conflict("路径含逗号或控制字符 · 未写背景")
                target="Background=_"+picture+nl
            else:
                target="ThemeFile=Inhue"+nl
            if current is not None and value(current)==value(target):
                continue
            original=current
            if field=="ThemeFile" and current is not None:
                original=current.rstrip("\r\n")
            changes[key]=dict(r or {"original":original,"created":raw is None and field=="ThemeFile"},
                              last=target.rstrip("\r\n") if field=="ThemeFile" else target,index=index)
            if field=="ThemeFile":
                changes[key]["ending"]=r.get("ending",nl) if r else current[len(original):] if current else nl
        elif r:
            target=r["original"] or ""
            if target and field=="ThemeFile":
                target+=r.get("ending",nl)
            changes[key]=None
            created|=r.get("created",False)
        else:
            continue
        lo,hi=match.span() if match else (0,0)
        text=text[:lo]+target+text[hi:]
    after=None if not text and (created or raw is None) else t.encode(raw or b"",text)
    if after!=raw or painted!=prior or any(m.state.get(k)!=v for k,v in changes.items()):
        m.state[TX]=dict(id=uuid4().hex,phase="prepared",index=index,changes=changes,
                         before=digest(raw),after=digest(after),prior=digest(prior),painted=digest(painted))
        try:
            m.flush()
            put(theme,prior,painted)
            m.state[TX]["phase"]="theme_verified"
            m.flush()
            put(path,raw,after)
            recover(m,paths,theme)
        except Exception:
            # Compensate only a byte-identical theme when config has not committed.
            try:
                if TX in m.state:
                    recover(m,paths,theme)
            except Exception:
                raise Conflict("部分完成 · 请重试恢复") from None
            raise
    if legacy and not image_only:
        try:
            edit.retire("theme",old)
        except (OSError,ValueError,RuntimeError) as exc:
            raise Conflict("部分完成 · 旧主题待恢复") from exc
    if notes:
        return Result(("仅配色 · " if on else "")+"保留"+"、".join(notes),"conflict","PRESERVED")
    if not on:
        return "已关闭"
    if full:
        return Result("场景已写入 · "+("重开 mintty 后确认" if "mintty.exe" in running else "未确认 mintty 宿主，请核对实际终端"),"verified","CHECK_HOST","reopen","written")
    if image_only:
        return Result("仅图片模式 · 背景已撤回","restored","RESTORED")
    return Result("已写入配色","verified","COLOR_ONLY",art="palette")
