"""Foreground snapshot viewer. No resident watcher or global sync until opt-in."""
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import messagebox

from PIL import Image, ImageTk

import dialogs
import palette
import scene
import targets as t
import terminal_preview as terminal


@dataclass
class Study:
    source: str
    original: Image.Image
    theme: dict
    master: Image.Image
    terminal: Image.Image


def generate(path=None, *, mode="dark", style="vibrant", prefer_engine=True):
    """Render two outputs from the same composition, in memory."""
    if path is None:
        wall = palette.source(prefer_engine)
    else:
        path = Path(path)
        if not path.is_absolute() or str(path).startswith(("\\\\", "//")) or t.linked(path):
            raise ValueError("select a local file")
        wall = palette.Wallpaper(path, "自选图片", path.stem)
    stamp = wall.stamp()
    if wall.desktop and wall.path:
        original = wall.desktop.sample(wall.path, edge=1080)
    elif wall.path:
        original = palette.sample(wall.path, size=1080)
    else:
        original = wall.analysis_source()
    theme = palette.palette(wall.analysis_source(), mode, style)
    if stamp != wall.stamp():
        raise RuntimeError("壁纸正在更新，请重新读取")
    source = "Wallpaper Engine · 静态来源" if wall.source == "Wallpaper Engine" else wall.source
    return Study(source, original, theme,
                 scene.render(theme, (1920, 1080), "preview"),
                 scene.render(theme, terminal.SIZE, "terminal"))


def save_image(image, path):
    """Save a new PNG without replacing a picture or changing the wallpaper."""
    path = Path(path)
    if (path.suffix.casefold() != ".png" or not path.is_absolute()
            or str(path).startswith(("\\\\", "//")) or t.linked(path)):
        raise ValueError("local PNG only")
    stream = BytesIO()
    image.save(stream, format="PNG")
    t.atomic(path, stream.getvalue(), create_only=True)


def _options():
    path = t.DATA / "options.json"
    try:
        if not t.linked(path) and path.is_file() and path.stat().st_size <= 65536:
            obj = t.read_json(path, {})
            if isinstance(obj, dict):
                return obj
    except (ValueError, OSError, RecursionError):
        pass
    return {}


class Studio:
    def __init__(self, root, resident=False, request_follow=None):
        self.root = root
        self.resident = resident
        self.request_follow = request_follow
        self.proceed = False
        self.study = self.path = self.pending = self.redraw = None
        self.terminal_view = self.busy = False
        opts = _options()
        self.prefer_engine = opts.get("prefer_engine", True) is not False
        self.mode = opts.get("mode") if opts.get("mode") in ("dark", "light", "auto") else "dark"
        self.style = opts.get("style") if opts.get("style") in tuple(palette.STYLES) else "vibrant"
        scale = min(max(1., root.winfo_fpixels("1i") / 96),
                    (root.winfo_screenheight()-78)/580, (root.winfo_screenwidth()-32)/880)
        n = self.n = lambda v: max(1, round(v*scale))
        width = min(root.winfo_screenwidth()-28, n(1060))
        height = min(root.winfo_screenheight()-78, n(660))
        root.title(dialogs.PRODUCT+" · 壁纸试映")
        root.geometry(f"{width}x{height}")
        root.minsize(n(800), n(500))
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda _: self.close())
        root.grid_columnconfigure(0, weight=1)
        root.grid_rowconfigure(2, weight=1)
        self.labels, self.frames, self.buttons = [], [], []

        def row(y, gap=4):
            frame = tk.Frame(root)
            frame.grid(row=y, column=0, sticky="ew", padx=n(24), pady=n(gap))
            self.frames.append(frame)
            return frame

        def title(frame, text, size=13, bold=False, color="ink"):
            label = tk.Label(frame, text=text, justify="left", anchor="w",
                             font=("Microsoft YaHei UI", -n(size), "bold" if bold else "normal"))
            label.pack(side="left")
            self.labels.append((label, color))
            return label

        def action(frame, text, fn, primary=False, side="right"):
            button = tk.Button(frame, text=text, command=fn, cursor="hand2", takefocus=True,
                               padx=n(13), pady=n(8), relief="flat", bd=0, highlightthickness=1,
                               font=("Microsoft YaHei UI", -n(13), "bold"))
            button.pack(side=side, padx=n(4))
            self.buttons.append((button, primary))
            return button

        head = row(0, 14)
        title(head, "入画", 26, True)
        title(head, "   /   壁纸试映", 16, True, "secondary")
        title(head, "    "+dialogs.VERSION, 12, False, "tertiary")
        action(head, "返回常驻窗口" if resident else "进入常驻同步…", self.continue_to_tray)
        self.follow_btn = action(head, "管理画面跟随…" if opts.get("scene_follow") else "把画面用到应用…",
                                 self.follow, True)
        self.read = action(head, "读取当前壁纸", lambda: self.start(None))
        self.choose = action(head, "选一张图", self.pick)
        self.caption = title(row(1), "正在读取壁纸…", 13, True, "tertiary")
        self.canvas = tk.Canvas(root, highlightthickness=0, width=1, height=1)
        self.canvas.grid(row=2, column=0, sticky="nsew", padx=n(24), pady=n(8))
        self.canvas.bind("<Configure>", self.resize)
        controls = row(3)
        self.variant = action(controls, "看终端背景", self.toggle, side="left")
        self.mode_btn = action(controls, "明暗 · "+palette.MODES[self.mode], self.cycle_mode, side="left")
        self.style_btn = action(controls, "风格 · "+palette.STYLES[self.style], self.cycle_style, side="left")
        self.save_btn = action(controls, "另存成图", self.save)
        self.inspect_btn = action(controls, "识别应用…", self.inspect)
        self.feedback = title(row(4), "", 13, False, "secondary")
        self.feedback.configure(wraplength=n(738))
        foot = row(5, 14)
        self.apply_btn = action(foot, "仅在 Windows Terminal 试映…", self.apply)
        self.remove_btn = action(foot, "撤销试映…", self.remove)
        title(foot, "只看图不会启动同步。自动跟随使用实际桌面壁纸。", 12, False, "secondary")
        self.paint(palette.scheme({"mode":"dark", "seed":"#77B8C4"})["dark"])
        self.start(None)

    def paint(self, d):
        self.colors = d
        for widget in (self.root, self.canvas, *self.frames):
            widget.configure(bg=d["canvas"])
        for widget, color in self.labels:
            widget.configure(bg=d["canvas"], fg=d[color])
        for button, solid in self.buttons:
            button.configure(bg=d["accent" if solid else "elevated"], fg=d["canvas" if solid else "ink"],
                             activebackground=d["selection"], activeforeground=d["ink"],
                             disabledforeground=d["muted"], highlightcolor=d["tertiary"],
                             highlightbackground=d["canvas"])

    def load_state(self, busy):
        self.busy = busy
        for button in (self.read, self.choose, self.mode_btn, self.style_btn):
            button.configure(state="disabled" if busy else "normal")
        for button in (self.apply_btn, self.variant, self.save_btn):
            button.configure(state="disabled" if busy or self.study is None else "normal")

    def start(self, path):
        if self.busy:
            return
        self.path = path
        self.study = None
        self.canvas.delete("all")
        self.caption.configure(text="正在提取光影与构图…")
        self.feedback.configure(text="仅在本地生成，不修改应用配置。")
        self.load_state(True)
        inbox = queue.Queue()
        args = dict(mode=self.mode, style=self.style, prefer_engine=self.prefer_engine)

        def worker():
            try:
                inbox.put(generate(path, **args))
            except Exception as exc:
                inbox.put(type(exc).__name__)

        def collect():
            self.pending = None
            try:
                result = inbox.get_nowait()
            except queue.Empty:
                self.pending = self.root.after(60, collect)
                return
            if not isinstance(result, Study):
                self.caption.configure(text="无法生成当前画面")
                self.feedback.configure(text="请重新读取壁纸，或选择一张本地图片。未修改任何配置。")
            else:
                self.study = result
                p = result.theme
                self.paint(p[p["mode"]])
                self.feedback.configure(text="右上角可将终端同款背景用于支持的应用。下方试映只创建单独的 Terminal 配置。")
                self.draw()
            self.load_state(False)

        threading.Thread(target=worker, daemon=True).start()
        self.pending = self.root.after(60, collect)

    def resize(self, _):
        if self.redraw is not None:
            self.root.after_cancel(self.redraw)
        self.redraw = self.root.after(70, self.draw)

    def draw(self):
        if self.redraw is not None:
            self.root.after_cancel(self.redraw)
            self.redraw = None
        if not self.study:
            return
        p, d = self.study.theme, self.colors
        n, c = self.n, self.canvas
        self.caption.configure(text=self.study.source+"    /    "+p["atmosphere"]["label"]
                               +"    ·    "+palette.MODES[p["mode"]])
        self.variant.configure(text="看全彩母图" if self.terminal_view else "看终端背景")
        self.save_btn.configure(text="另存终端背景" if self.terminal_view else "另存全彩母图")
        c.delete("all")
        width, height = c.winfo_width(), c.winfo_height()
        if width <= n(100) or height <= n(90):
            return
        self.photos = []
        split = round(width * .345)
        choices = [(0, split-n(8), self.study.original, "01   /   源图"),
                   (split+n(8), width, self.study.terminal if self.terminal_view else self.study.master,
                    "02   /   终端背景原图 · 非窗口截图" if self.terminal_view else "02   /   生成画面 · 全彩母图")]
        for left, right, image, label in choices:
            w, h = right-left, height-n(39)
            c.create_rectangle(left, 0, right, h, fill=d["panel"], outline="")
            scale = min(w / image.width, h / image.height)
            size = (max(1, round(image.width*scale)), max(1, round(image.height*scale)))
            photo = ImageTk.PhotoImage(image.resize(size, Image.Resampling.LANCZOS), master=self.root)
            self.photos.append(photo)
            c.create_image((left+right)//2, h//2, image=photo, anchor="center")
            c.create_text(left, height-n(18), text=label, fill=d["ink"], anchor="w",
                          font=("Microsoft YaHei UI", -n(13), "bold"))

    def toggle(self):
        self.terminal_view = not self.terminal_view
        self.draw()

    def cycle_style(self):
        styles = list(palette.STYLES)
        self.style = styles[(styles.index(self.style)+1) % len(styles)]
        self.style_btn.configure(text="风格 · "+palette.STYLES[self.style])
        self.start(self.path)

    def cycle_mode(self):
        self.mode = "light" if self.study and self.study.theme["mode"] == "dark" else "dark"
        self.mode_btn.configure(text="明暗 · "+palette.MODES[self.mode])
        self.start(self.path)

    def pick(self):
        path = self.root.tk.call("tk_getOpenFile", "-parent", self.root._w, "-title", "选择本地图片",
                                 "-filetypes", (("图片", tuple("*"+ext for ext in sorted(palette.IMAGE_TYPES))),))
        if path:
            self.start(Path(str(path)))

    def save(self):
        image = self.study.terminal if self.terminal_view else self.study.master
        name = "Inhue-Terminal.png" if self.terminal_view else "Inhue-Art.png"
        path = self.root.tk.call("tk_getSaveFile", "-parent", self.root._w, "-title", "另存为新的 PNG",
                                 "-defaultextension", ".png", "-initialfile", name,
                                 "-filetypes", (("PNG", ("*.png",)),))
        if path:
            try:
                save_image(image, str(path))
                self.feedback.configure(text=f"已保存 {image.width} × {image.height} PNG，未改变桌面壁纸。")
            except FileExistsError:
                self.feedback.configure(text="未覆盖已有文件。请另选一个新文件名。")
            except (OSError, ValueError, RuntimeError):
                self.feedback.configure(text="未能另存，请使用可写目录中的新 PNG 文件名。")

    def apply(self):
        if self.busy or not self.study:
            return
        self.terminal_view = True
        self.draw()
        self.root.update_idletasks()
        if not messagebox.askokcancel("添加并打开终端试映？",
                "仅添加或更新独立配置「入画 · 壁纸试映」和专用色表，并尝试打开新的终端窗口（命令提示符）。"
                "\n\n不改默认配置和其他应用。试映是本次画面的快照，保留到你点“撤销试映”或手动移除。",
                parent=self.root):
            return
        try:
            terminal.install(self.study.theme, self.study.terminal)
            requested = terminal.launch()
            status = ("已请求打开，效果待确认。" if requested else "未能自动打开。")
            self.feedback.configure(text="配置已写入。" + status +
                                    "如未显示，请重开 Terminal，在下拉菜单选「入画 · 壁纸试映」。")
        except (RuntimeError, OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
            self.problem(exc)

    def remove(self):
        if not messagebox.askokcancel("撤销终端试映？",
                "只移除入画添加的独立试映配置与专用色表（含预览版）。不会关闭标签页、删除生成图或手动测试配置。",
                parent=self.root):
            return
        try:
            done = terminal.remove()
            self.feedback.configure(text="已撤销，请重开 Terminal 确认。现有标签页不会被关闭。" if done else "没有可撤销的试映片段。")
        except (RuntimeError, OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
            self.problem(exc)

    def problem(self, exc):
        msg = str(exc) if type(exc) is RuntimeError else "未能完成操作，请检查终端配置、权限或剩余空间。"
        self.feedback.configure(text=msg)

    def inspect(self):
        # An entirely read-only path from the first launch. No tray required.
        return dialogs.recognition(self)

    def follow(self):
        # A running resident owns its own confirmation dialog. A navigation
        # request from another instance never authorizes writes by itself.
        if self.request_follow and self.request_follow():
            self.close()
            return
        if _options().get("scene_follow"):
            if not messagebox.askokcancel("管理画面跟随？",
                    "将以保存的偏好启动常驻，继续跟随实际桌面壁纸，并打开自动适配页。",parent=self.root):
                return
            self.proceed = "manage"
        else:
            if not dialogs.confirm_follow(self.root,True):
                return
            self.proceed = "follow"
        self.close()

    def continue_to_tray(self):
        if not self.resident:
            if not messagebox.askokcancel("进入常驻同步？",
                    "已有设置会继续生效，可能修改已启用的应用与系统外观。首次使用默认只生成主题文件，应用适配需自行开启。"
                    "\n\n此处自选图片和试映选项不会设为常驻偏好。如只想试用终端，请留在此页。",
                    parent=self.root):
                return
            self.proceed = True
        self.close()

    def close(self):
        for task in (self.redraw, self.pending):
            if task is not None:
                self.root.after_cancel(task)
        self.root.destroy()


def open_gallery(request_follow=None):
    root = tk.Tk()
    studio = Studio(root, request_follow=request_follow)
    root.mainloop()
    return studio.proceed
