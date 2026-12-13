"""Inhue wallpaper sampling, HCT harmonies and accessible theme roles."""
import json
from math import cos, radians
import os
import subprocess
import sys
import scene
import wallpaper_monitors as monitors
from pathlib import Path
from dataclasses import dataclass
from PIL import Image, ImageOps, ImageStat
import psutil
from materialyoucolor.quantize import QuantizeCelebi
from materialyoucolor.score.score import Score
from materialyoucolor.hct.hct import Hct

ASSETS = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
IMAGE_TYPES = {".bmp", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".tiff", ".avif"}

@dataclass(frozen=True)
class Wallpaper:
    path: Path | None
    source: str
    title: str
    desktop: monitors.Desktop | None = None

    def stamp(self):
        st = self.path.stat() if self.path else None
        source = self.source + ":" + self.desktop.fingerprint() if self.desktop else self.source
        return [str(self.path or ""), st.st_mtime_ns if st else 0, st.st_size if st else 0,
                source, self.title]

    def analysis_source(self):
        if self.desktop is None:
            return self.path
        if self.path is None:
            return Image.new("RGB", (16, 16), self.desktop.color)
        return self.desktop.sample(self.path)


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
    desktop = monitors.snapshot(ASSETS)
    if desktop is not None:
        # One shared theme for all apps, sourced from the actual primary monitor.
        selected = desktop.primary.image
        label = "Windows · 主屏" if len(desktop.screens) > 1 else "Windows"
        if selected == "" and desktop.color:
            return Wallpaper(None, label + " · 纯色", desktop.color, desktop)
        file = monitors.usable_file(selected)
        if file:
            return Wallpaper(file, label, file.stem if file.suffix else "桌面壁纸", desktop)
    # Missing/legacy helper, detached display or transient slideshow: never
    # silently use a secondary monitor merely because it was enumerated first.
    import winreg
    file = None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop") as k:
            value = winreg.QueryValueEx(k, "Wallpaper")[0]
        if isinstance(value, str):
            file = monitors.usable_file(os.path.expandvars(value))
    except OSError:
        pass
    if not file and os.environ.get("APPDATA"):
        file = monitors.usable_file(str(Path(os.environ["APPDATA"]) /
                                        "Microsoft/Windows/Themes/TranscodedWallpaper"))
    if not file:
        raise FileNotFoundError("当前没有可读取的桌面壁纸")
    return Wallpaper(file, "Windows · 兼容来源", file.stem if file.suffix else "桌面壁纸")


def sample(path, size=176):
    with Image.open(path) as im:
        im.draft("RGB", (size*2, size*2))
        im.thumbnail((size,size), Image.Resampling.LANCZOS)
        return ImageOps.exif_transpose(im).convert("RGB")


def _hex(hue, tone, chroma):
    n = Hct.from_hct(hue % 360, chroma, tone).to_int()
    return f"#{n & 0xffffff:06X}"


def color(seed, tone, chroma, offset=0):
    return _hex(seed.hue + offset, tone, chroma)


STYLES = {"balanced": "雅致", "vibrant": "灵动", "muted": "素净", "fidelity": "映画"}
MODES = {"dark": "墨夜", "light": "晨宣", "auto": "跟随明度"}

def hct(value):
    return Hct.from_int(0xff000000|int(value[1:],16))


def _delta(hue, target):
    return (target - hue + 180) % 360 - 180


def harmonize(target_hue, seed_hue, tone, chroma, factor=0.22):
    """Rotate along the short arc, limiting the shift to retain semantic identity."""
    shift = max(-15, min(15, _delta(target_hue, seed_hue) * factor))
    return _hex(target_hue + shift, tone, chroma)


def _mood(brightness, chroma, temperature, contrast_level, hue):
    if chroma < 8:
        return "ink", "素墨淡雅"
    if temperature == "cool" and brightness < 40:
        return "night", "清冷幽夜"
    if temperature == "warm":
        if chroma > 32 and (hue < 40 or hue > 320 or contrast_level == "high"):
            return "sunset", "绯霞映彩"
        return "haze", "暖雾微光"
    if contrast_level == "high":
        return "prism", "流光叠彩"
    if 120 <= hue <= 230:
        return "mist", "青岚柔境"
    return "sky", "云影澄空"


def analyze_image(im, histogram=None):
    """Measure the whole image and preserve the original sky and ground colors."""
    if im.mode != "RGB":
        im = im.convert("RGB")
    if histogram is None:
        histogram = QuantizeCelebi(im.get_flattened_data(), 80)
    light = ImageStat.Stat(im.convert("L"))
    brightness = round(light.mean[0] * 100 / 255, 1)
    deviation = light.stddev[0] * 100 / 255
    contrast_level = "low" if deviation < 12 else "high" if deviation > 28 else "medium"

    # Project all clusters on the orange-blue axis. Area and chroma both
    # matter, so a small saturated highlight cannot tint a whole scene.
    chroma = warmth = 0
    for argb, count in histogram.items():
        sample = Hct.from_int(argb)
        chroma += sample.chroma * count
        warmth += sample.chroma * count * cos(radians(sample.hue - 55))
    mean_chroma = round(chroma / sum(histogram.values()), 1)
    temperature = "neutral"
    if mean_chroma >= 8 and abs(warmth) > chroma * .18:
        temperature = "warm" if warmth > 0 else "cool"
    dominant = Hct.from_int(max(histogram, key=histogram.get))
    archetype, label = _mood(brightness, mean_chroma, temperature, contrast_level, dominant.hue)

    height = max(1, round(im.height * .35))
    def band(y):
        region = im.crop((0, y, im.width, y + height))
        return "#" + "".join(f"{round(v):02X}" for v in ImageStat.Stat(region).mean)

    return dict(scene=scene.analyze(im), brightness=brightness, mean_chroma=mean_chroma,
                temperature=temperature, contrast_level=contrast_level,
                atmosphere=dict(top_glow=band(0), bottom_base=band(im.height - height),
                                archetype=archetype, label=label))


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
    bg = [d["canvas"], d["surface"], d["panel"]]
    d["ink"] = readable(d["ink"], bg + [d["selection"]], 7)
    for k in ("secondary", "accent", "tertiary", "skill", "added", "removed", "warning", "info"):
        d[k] = readable(d[k], bg, 4.5)
    d["muted"] = readable(d["muted"], bg, 3.5)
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
    sky = p.get("atmosphere", {})
    return (p["seed"], p["mode"], p.get("secondary"), p.get("tertiary"),
            p.get("style", "balanced"), p.get("temperature"),
            sky.get("top_glow"), sky.get("bottom_base"), sky.get("archetype"), sky.get("label"),
            (p.get("scene") or {}).get("id"))


def _companions(main, candidates, style, temperature):
    """Keep distinct sampled hues. Fill gaps with adjacent or split-complementary hues."""
    # Rotation in degrees and chroma of each reconstructed companion.
    near, far, sub_chroma, trim_chroma = {
        "balanced": (38, 142, 25, 36),
        "vibrant": (46, 152, 32, 52),
        "muted": (34, -44, 17, 22),
        "fidelity": (32, -55, 21, 30),
    }[style]
    direction = -1 if temperature == "cool" else 1
    distinct = []
    for value in candidates:
        other = hct(value)
        if other.chroma >= 12 and abs(_delta(main.hue, other.hue)) >= 24:
            distinct.append((value, other.hue))
    if distinct:
        secondary, sub_hue = distinct[0]
        for value, hue in distinct[1:]:
            if abs(_delta(sub_hue, hue)) >= 24:
                return secondary, value
    else:
        secondary = color(main, 60, sub_chroma, direction * near)
        sub_hue = hct(secondary).hue

    angle = direction * far
    if abs(_delta(sub_hue, main.hue + angle)) < 28:
        angle = -angle
    return secondary, color(main, 65, trim_chroma, angle)


def _base_colors(main, dark):
    roles = ("canvas", "surface", "panel", "elevated", "border")
    tones = (6, 9, 13, 17, 24) if dark else (98, 96, 92, 89, 82)
    colors = {role: color(main, tone, c) for role, tone, c in zip(roles, tones, (5, 6, 7, 8, 10))}
    # At tone 98 some warm hues clip to nearly white in sRGB. Use the
    # nearest side of the available ivory / lavender range for the canvas.
    if not dark and hct(colors["canvas"]).chroma < 3:
        colors["canvas"] = _hex(95 if main.hue < 180 else 310, 98, 5)
    return colors


def scheme(p):
    """Build both modes from one wallpaper harmony shared by every app."""
    style = p.get("style", "balanced")
    if style not in STYLES:
        style = "balanced"
    main = hct(p["seed"])
    pool = [p[k] for k in ("secondary", "tertiary") if k in p]
    # Only actual clusters count. ranked() pads the UI with tonal variants.
    pool.extend(p.get("candidates", [])[:p.get("sampled_count")])
    secondary, tertiary = _companions(main, pool, style, p.get("temperature"))
    sub, trim = hct(secondary), hct(tertiary)
    q = dict(p, style=style, secondary=secondary, tertiary=tertiary)

    c = main.chroma
    intensity = {"balanced": min(64, max(33, c + 6)),
                 "vibrant": min(100, max(60, c * 1.35)),
                 "muted": min(29, 11 + c * .22),
                 "fidelity": c}[style]
    if c < 6:
        intensity = 5
    scale = {"balanced": 1, "vibrant": 1.2, "muted": .7, "fidelity": .9}[style]
    q["windows"] = [color(main, t, intensity) for t in (87, 74, 61, 48, 41, 30, 19)]
    for key in ("dark", "light"):
        dark = key == "dark"
        accent_tone = {"balanced": 79 if dark else 37,
                       "vibrant": 73 if dark else 40,
                       "muted": 76 if dark else 35,
                       "fidelity": max(64, min(90, main.tone)) if dark else min(44, max(17, main.tone))}[style]

        # 60% low-chroma foundation, 30% text and interactive states,
        # 10% accents, highlights and semantic colors.
        colors = _base_colors(main, dark)
        colors.update(
            ink=color(main, 95 if dark else 12, 5),
            muted=color(main, 60 if dark else 48, 9),
            secondary=color(sub, 74 if dark else 38, min(28, sub.chroma) * scale),
            accent_soft=color(main, 19 if dark else 90, 14),
            selection=color(sub, 26 if dark else 82, 24),
            accent=color(main, accent_tone, intensity),
            tertiary=color(trim, 80 if dark else 36, min(48, trim.chroma) * scale),
            skill=color(trim, 71 if dark else 41, min(56, trim.chroma + 8) * scale),
        )
        for role, hue, chroma in (("added", 150, 44), ("removed", 23, 54),
                                  ("warning", 78, 50), ("info", 225, 42)):
            colors[role] = harmonize(hue, main.hue, 77 if dark else 38, chroma * scale)
        q[key] = validate(colors)
    return q


def palette(path, mode="dark", style="balanced", candidate=0, previous=None):
    im = path.convert("RGB") if isinstance(path, Image.Image) else sample(path)
    histogram = QuantizeCelebi(im.get_flattened_data(), 80)
    candidates, count = ranked(histogram)
    analysis = analyze_image(im, histogram)
    return choose(candidates, count, analysis["brightness"], mode, style, candidate, previous, analysis)


def choose(candidates, count, brightness, mode, style, candidate, previous, analysis=None):
    idx = candidate if isinstance(candidate, int) and 0 <= candidate < len(candidates) else 0
    seed = candidates[idx]
    analysis = analysis or {}
    fields = ("mean_chroma", "temperature", "contrast_level")
    sky = analysis.get("atmosphere") or {}
    metadata = {k: analysis[k] for k in fields if k in analysis}
    if len(metadata) != len(fields) or not {"top_glow", "bottom_base", "archetype", "label"} <= sky.keys():
        # Older caches may have only part of the original image analysis.
        fallback = analyze_image(Image.new("RGB", (1, 1), seed))
        for k in fields:
            metadata.setdefault(k, fallback[k])
        sky = {**fallback["atmosphere"], **sky}
    metadata["atmosphere"] = sky
    if analysis.get("scene"):
        metadata["scene"] = analysis["scene"]
    return scheme(dict(seed=seed, candidates=candidates, sampled_count=count,
                       candidate=idx, brightness=brightness, **metadata,
                       mode=resolve_mode(mode, brightness, previous), style=style))


def terminal(p):
    d = p[p["mode"]]
    dark = p["mode"] == "dark"
    seed = hct(p["seed"])
    backgrounds = [d[k] for k in ("canvas", "surface", "panel", "selection")]
    result = dict(name="Inhue", background=d["surface"], foreground=d["ink"],
                  cursorColor=d["accent"], selectionBackground=d["selection"])
    # Neutral endpoints also carry the seed hue. All sixteen slots must be
    # usable as foreground text, even on a selected line.
    slots = (("black", seed.hue, 7), ("red", 23, 56), ("green", 150, 47),
             ("yellow", 94, 51), ("blue", 265, 49), ("purple", 318, 46),
             ("cyan", 202, 41), ("white", seed.hue, 6))
    for bright in (False, True):
        if dark:
            black, chromatic, white = (76, 87, 96) if bright else (70, 78, 89)
        else:
            black, chromatic, white = (23, 27, 30) if bright else (15, 35, 36)
        for name, hue, chroma in slots:
            tone = {"black": black, "white": white}.get(name, chromatic)
            value = harmonize(hue, seed.hue, tone, chroma)
            key = "bright" + name.title() if bright else name
            result[key] = readable(value, backgrounds, 4.5)
    return result


def css(p):
    sheets = []
    for variant, selector in [(p["mode"], ":root"), ("dark", '[data-theme="dark"]'), ("light", '[data-theme="light"]')]:
        lines = [f"  --inhue-{k}: {v};" for k, v in p[variant].items()]
        sheets.append(selector + " {\n" + "\n".join(lines) + "\n}")
    return "\n".join(sheets) + "\n"
