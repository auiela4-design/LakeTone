"""Local-only wallpaper sampling and Material You palettes."""
import json
import os
import subprocess
import sys
import winreg
from pathlib import Path
from dataclasses import dataclass
from PIL import Image, ImageFilter, ImageOps, ImageStat
import psutil
from materialyoucolor.quantize import QuantizeCelebi
from materialyoucolor.score.score import Score
from materialyoucolor.hct.hct import Hct

ASSETS = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
IMAGE_TYPES = {".bmp", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".tiff", ".avif"}

@dataclass(frozen=True)
class Wallpaper:
    path: Path
    source: str
    title: str

    def stamp(self):
        st = self.path.stat()
        return [str(self.path), st.st_mtime_ns, st.st_size, self.source, self.title]


def engine_path():
    for process in psutil.process_iter(["name"]):
        if (process.info["name"] or "").lower() in ("wallpaper32.exe", "wallpaper64.exe"):
            try:
                p = Path(process.exe())
                if p.parent.name.lower() == "wallpaper_engine" and (p.parent/"config.json").is_file():
                    return p
            except psutil.Error:
                pass


def engine_active(engine):
    helper = ASSETS/"WallpaperQuery.exe"
    if not helper.exists():
        helper = ASSETS.parent.parent.parent/"work/build/WallpaperQuery.exe"
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0
    if helper.exists():
        try:
            result = subprocess.run([helper, engine], startupinfo=startup, capture_output=True,
                                    creationflags=subprocess.CREATE_NEW_CONSOLE, timeout=5)
            for value in result.stdout.decode("utf-8", errors="replace").splitlines():
                path = Path(value.strip().strip('"'))
                if path.is_absolute() and not str(path).startswith("\\\\") and path.is_file():
                    return path
        except (OSError, subprocess.TimeoutExpired):
            pass
    config = json.loads((engine.parent/"config.json").read_text("utf-8-sig"))
    general = config.get(os.environ.get("USERNAME"), {}).get("general", {})
    selected = general.get("wallpaperconfig", {}).get("selectedwallpapers", {})
    path = Path((selected.get("Monitor0") or {}).get("file") or "")
    if path.is_absolute() and not str(path).startswith("\\\\") and path.is_file():
        return path


def preview(path):
    root = path.parent
    info = {}
    try:
        info = json.loads((root/"project.json").read_text("utf-8-sig"))
    except (ValueError, OSError):
        pass
    title = str(info.get("title") or root.name).strip()[:72]
    name = Path(str(info.get("preview") or "preview.jpg")).name
    candidates = [path, root/name, *sorted(root.glob("preview.*"))]
    for candidate in candidates:
        if candidate.suffix.lower() in IMAGE_TYPES and candidate.is_file():
            return Wallpaper(candidate, "Wallpaper Engine", title)


def source(prefer_engine=True):
    if prefer_engine:
        try:
            engine = engine_path()
            active = engine and engine_active(engine)
            wall = active and preview(active)
            if wall:
                return wall
        except (ValueError, OSError, TypeError, AttributeError, psutil.Error):
            pass
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop") as k:
        file = Path(os.path.expandvars(winreg.QueryValueEx(k, "Wallpaper")[0]))
    if not file.is_file():
        file = Path(os.environ["APPDATA"])/"Microsoft/Windows/Themes/TranscodedWallpaper"
    if not file.is_file():
        raise FileNotFoundError("当前没有可读取的桌面壁纸")
    return Wallpaper(file, "Windows", file.stem if file.suffix else "桌面壁纸")


def sample(path, size=176):
    with Image.open(path) as im:
        im.draft("RGB", (size*2, size*2))
        im.thumbnail((size,size), Image.Resampling.LANCZOS)
        return ImageOps.exif_transpose(im).convert("RGB")


def color(seed, tone, chroma, offset=0):
    n = Hct.from_hct((seed.hue+offset) % 360, chroma, tone).to_int()
    return f"#{n & 0xffffff:06X}"


STYLES={"balanced":"自然","vibrant":"鲜明","muted":"柔和","fidelity":"高还原"}
MODES={"dark":"深湖","light":"晨雾","auto":"跟随明度"}

def hct(value):
    return Hct.from_int(0xff000000|int(value[1:],16))

def luminance(value):
    def linear(v):
        v/=255
        return v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4
    return sum(linear(c)*w for c,w in zip(bytes.fromhex(value[1:]),(.2126,.7152,.0722)))

def contrast(a,b):
    lo,hi=sorted((luminance(a),luminance(b)))
    return (hi+.05)/(lo+.05)

def readable(fg,backgrounds,minimum):
    """Smallest sufficient HCT tone change, measured on actual sRGB output."""
    def passed(value):
        return all(contrast(value,b)>=minimum for b in backgrounds)
    if passed(fg):
        return fg
    seed=hct(fg)
    end=100 if luminance(backgrounds[0])<.18 else 0
    best=color(seed,end,seed.chroma)
    if not passed(best):
        raise ValueError("背景明度不兼容")
    bad,good=seed.tone,end
    for _ in range(10):
        mid=(bad+good)/2
        trial=color(seed,mid,seed.chroma)
        if passed(trial):
            good,best=mid,trial
        else:
            bad=mid
    return best

def validate(d):
    bg=[d["surface"],d["panel"]]
    d["ink"]=readable(d["ink"],bg+[d["selection"]],7)
    for k in ("secondary","accent","skill","added","removed"):
        d[k]=readable(d[k],bg,4.5)
    return d

def resolve_mode(mode,brightness,previous=None):
    if mode!="auto":
        return "light" if mode=="light" else "dark"
    if brightness<42:
        return "dark"
    if brightness>58:
        return "light"
    return "light" if previous=="light" else "dark"

def ranked(histogram):
    ordered=sorted(histogram,key=histogram.get,reverse=True)
    chosen=Score.score(histogram,desired=4,fallback_color_argb=ordered[0])
    real=[]
    for n in [*chosen,*ordered]:
        value=f"#{n&0xffffff:06X}"
        if value not in real:
            real.append(value)
        if len(real)==4:
            break
    count=len(real)
    base=hct(real[0])
    # A solid image has no more clusters. Expose the distinction to the UI.
    for level in (65,35,82,18,50):
        if len(real)==4:
            break
        value=color(base,level,base.chroma)
        if value not in real:
            real.append(value)
    return real,count

def signature(p):
    return (p["seed"],p["mode"],p.get("secondary"),p.get("tertiary"),p.get("style","balanced"))

def scheme(p,delta=0,bias=0,gain=1):
    """Same semantic roles for the global palette and every app variant."""
    style=p.get("style","balanced")
    main=hct(p["seed"])
    sub=hct(p.get("secondary",p["seed"]))
    trim=hct(p.get("tertiary",p["seed"]))
    def intensity(seed):
        c=seed.chroma
        if c<6:
            return min(c,4)
        return {"balanced":min(64,max(33,c+6)),
                "vibrant":min(105,max(60,c*1.48+14)),
                "muted":min(29,11+c*.22),
                "fidelity":c}[style]
    base,other,detail=map(intensity,(main,sub,trim))
    if style=="fidelity":
        delta*=.15
    scale={"balanced":.32,"vibrant":.46,"muted":.25,"fidelity":.38}[style]
    q=dict(p)
    def paint(seed,tone,c):
        return color(seed,tone,min(120,c*gain),delta)
    q["windows"]=[paint(main,t,base) for t in (87,74,61,48,41,30,19)]
    for key in ("dark","light"):
        dark=key=="dark"
        offset={"balanced":0,"vibrant":-2,"muted":3,"fidelity":(main.tone-50)/22}[style]
        floor=(7+bias+offset if dark else 97-bias-offset*.55)
        tone=79 if dark else 37
        if style=="fidelity":
            tone=max(64,min(90,main.tone)) if dark else min(44,max(17,main.tone))
        elif style=="vibrant":
            tone=73 if dark else 40
        elif style=="muted":
            tone=76 if dark else 35
        colors=dict(
            surface=paint(main,floor,base*scale),
            panel=paint(sub,floor+(7 if dark else -6),other*scale*1.10),
            ink=paint(main,95 if dark else 12,base*.17),
            secondary=paint(sub,74 if dark else 38,other*.32),
            accent=paint(main,tone,base),
            skill=paint(trim,81 if dark else 37,detail),
            selection=paint(sub,30 if dark else 82,other*.71),
            added="#79DEC0" if dark else "#007353",
            removed="#FFA2AE" if dark else "#B52F4B")
        q[key]=validate(colors)
    return q

def palette(path,mode="dark",style="balanced",candidate=0,previous=None):
    im=path.convert("RGB") if isinstance(path,Image.Image) else sample(path)
    histogram=QuantizeCelebi(im.get_flattened_data(),80)
    candidates,count=ranked(histogram)
    brightness=round(ImageStat.Stat(im.convert("L")).mean[0]/255*100,1)
    return choose(candidates,count,brightness,mode,style,candidate,previous)

def choose(candidates,count,brightness,mode,style,candidate,previous):
    idx=candidate if isinstance(candidate,int) and 0<=candidate<4 else 0
    seed=candidates[idx]
    rest=[v for v in candidates if v!=seed]
    # Give the most prominent remaining cluster the panel role. Prefer
    # a chromatic, hue-separated third cluster for small details.
    secondary=rest[0]
    primary=hct(seed)
    def difference(v):
        other=hct(v)
        return abs((other.hue-primary.hue+180)%360-180)*min(other.chroma,40)
    tertiary=max(rest[1:],key=difference)
    return scheme(dict(seed=seed,secondary=secondary,tertiary=tertiary,candidates=candidates,
                       sampled_count=count,candidate=idx,brightness=brightness,
                       mode=resolve_mode(mode,brightness,previous),
                       style=style if style in STYLES else "balanced"))


def terminal(p):
    d = p[p["mode"]]
    dark = p["mode"] == "dark"
    ansi = (["#5C6981",d["removed"],d["added"],"#F0CE8B",d["accent"],"#D3B4FF","#83DDE9","#D8E5F6",
             "#91A1B8","#FFC1C6","#AEF2D1","#FFE5AA","#BBD9FF","#E4C9FF","#ACF3FA","#FAFBFF"]
            if dark else
            ["#141B27",d["removed"],d["added"],"#905A11",d["accent"],"#74459D","#006975","#687387",
             "#586577","#9C2336","#096143","#79510E","#1F4C97","#63358E","#005C6E","#445262"])
    keys = "black red green yellow blue purple cyan white brightBlack brightRed brightGreen brightYellow brightBlue brightPurple brightCyan brightWhite".split()
    return dict(name="LakeTone", background=d["surface"], foreground=d["ink"],
                cursorColor=d["accent"], selectionBackground=d["selection"], **dict(zip(keys,ansi)))


def css(p):
    sheets = []
    for variant, selector in [(p["mode"],":root"),("dark",'[data-theme="dark"]'),("light",'[data-theme="light"]')]:
        lines = [f"  --lake-{k}: {v};" for k,v in p[variant].items()]
        sheets.append(selector+" {\n"+"\n".join(lines)+"\n}")
    return "\n".join(sheets)+"\n"
