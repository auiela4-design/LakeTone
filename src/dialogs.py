"""Native Tk sheets for 入画 · Inhue."""
import os
import tkinter as tk
from tkinter import messagebox
import overlay
import targets as t

APP_TITLE="入画 · Inhue"
VERSION="1.3.0"
PRODUCT=f"{APP_TITLE} {VERSION}"

def confirm_follow(root,enable):
    if enable:
        return messagebox.askokcancel("把壁纸画面用到支持的应用？",
            "常驻时，用桌面壁纸生成终端同款背景。自动更新 Windows Terminal 默认背景和配色，以及兼容的 WezTerm、Typora 配置。只读识别应用窗口、软件包和安装登记；新应用保存设置后会再次检测。"
            "\n\n已单独开启的 Git Bash 也会加图。Obsidian 需逐库选择；浏览器需手动加载主题。不自动修改系统配色或启用窗口外框。没有图片接口的应用不会被当成已适配。"
            "\n\n保留原有开关和排除项；临时选图不带入。若已暂停，继续同步后生效。可在“自动适配”逐项关闭或撤销。",parent=root)
    return messagebox.askokcancel("停止自动应用画面？",
        "撤回仅由画面跟随管理的设置；单独开启的应用、兼容主题适配、试映和手动加载的主题保持不变。"
        "应用正在运行时可能需退出后再恢复。",parent=root)


def sheet(window,title):
    d=window.d if hasattr(window,"d") else window.colors
    dlg=tk.Toplevel(window.root,bg=d["canvas"])
    dlg.title(f"{title} · {APP_TITLE}")
    dlg.transient(window.root)
    dlg.resizable(False,False)
    dlg.bind("<Escape>",lambda _:dlg.destroy())
    def label(text,heading=False):
        tk.Label(dlg,text=text,bg=d["canvas"],fg=d["ink"] if heading else d["secondary"],
                 font=("Microsoft YaHei UI",-window.n(16 if heading else 13),"bold" if heading else "normal"),
                 wraplength=window.n(428),justify="left",anchor="w").pack(fill="x",padx=22,pady=(16 if heading else 6,0))
    def button(text,command):
        tk.Button(dlg,text=text,command=command,bg=d["accent"],fg=d["canvas"],
                  activebackground=d["accent_soft"],activeforeground=d["ink"],
                  relief="flat",cursor="hand2",font=("Microsoft YaHei UI",-window.n(13),"bold"),
                  padx=18,pady=7).pack(fill="x",padx=22,pady=18)
    label(title,True)
    return dlg,label,button

def browser(window):
    dlg,label,button=sheet(window,"浏览器主题")
    folders=window.state.get("browsers",{})
    label("   ·   ".join(f"{k}   {len(v)} 个配置" for k,v in folders.items()) or "暂未识别到本地配置")
    for name,profiles in folders.items():
        label(name+"   /   "+", ".join(profiles[:5])+(" …" if len(profiles)>5 else ""))
    label("手动加载 · 新标签页背景与浏览器配色",True)
    label(window.state.get("browser_status","尚未核对导出版本"))
    label("1   选好浏览器和个人资料，打开 chrome://extensions 或 edge://extensions。")
    label("2   如果浏览器允许，在开发者模式选择“加载已解压的扩展程序”，选下方打开的 Chromium 文件夹。")
    label("3   新建标签页核对。换图后请重新加载主题，再打开新标签页。Edge 自带页面可能忽略主题。到外观恢复默认或重新选择原主题。")
    label("浏览器可能不接受本地主题。入画不会自行安装扩展或更改浏览器策略。")
    def open_folder():
        path=t.DATA/"Chromium"
        if not t.linked(path) and (path/"manifest.json").is_file():
            os.startfile(path)
        else:
            messagebox.showinfo(APP_TITLE,"请先完成一次同步以生成主题包。",parent=dlg)
    button("打开 Chromium 主题目录",open_folder)
    return dlg

def override(window,key,name):
    dlg,label,button=sheet(window,name)
    d=window.d
    existing=window.state["options"].get("window_options",{}).get(key,{})
    def choices(text,values,current):
        label(text)
        var=tk.StringVar(dlg,value=str(current))
        row=tk.Frame(dlg,bg=d["canvas"])
        row.pack(fill="x",padx=22,pady=8)
        columns=4 if len(values)>5 else len(values)
        for i,(value,title) in enumerate(values):
            row.columnconfigure(i%columns,weight=1,uniform="choice")
            tk.Radiobutton(row,text=title,variable=var,value=str(value),indicatoron=False,
                font=("Microsoft YaHei UI",-window.n(12)),relief="flat",borderwidth=0,
                bg=d["elevated"],fg=d["ink"],selectcolor=d["selection"],activebackground=d["accent_soft"],
                activeforeground=d["ink"],padx=6,pady=8,cursor="hand2").grid(
                    row=i//columns,column=i%columns,padx=2,pady=2,sticky="ew")
        return var
    mode=choices("窗口效果",[("","跟随全局"),*overlay.MODES.items()],existing.get("mode",""))
    strength=choices("强度 · 叠色透明度（%）或外框宽度档位",[("","跟随全局"),(6,"6"),(10,"10"),(16,"16"),(24,"24")],existing.get("strength",""))
    label("只作用于同名程序。场景外框仅在前台普通窗口四周有空隙时显示，不改变应用内部；强度调节边宽。两项都选“跟随全局”可清除独立设置。")
    def save():
        if not window.busy:
            window.customize(key,mode.get(),strength.get())
            dlg.destroy()
    button("保存窗口偏好",save)
    return dlg


def catalog(window):
    """Read-only snapshot. A registration alone never enables a theme."""
    import app_catalog
    data=window.state.get("catalog")
    if data is None:
        return
    dlg,label,button=sheet(window,"安装登记 · 只读快照")
    label("本次运行中新发现和版本变化的登记排在前面。仅检查传统桌面应用的卸载登记，可能含残留项，不代表主题可用。")
    if data.partial:
        label("部分登记无法读取或超过扫描上限，本次不判断新增。")
    label("搜索名称、版本或范围。新应用请先打开并保存设置，再到自动适配页查看实际支持情况。")
    d=window.d
    query=tk.StringVar(dlg)
    field=tk.Entry(dlg,textvariable=query,bg=d["surface"],fg=d["ink"],
                   insertbackground=d["ink"],font=("Microsoft YaHei UI",-window.n(13)))
    field.pack(fill="x",padx=22,pady=(12,4))
    box=tk.Frame(dlg,bg=d["canvas"])
    box.pack(fill="both",expand=True,padx=22,pady=4)
    result=tk.Listbox(box,height=9,width=52,bg=d["panel"],fg=d["ink"],
                      selectbackground=d["selection"],selectforeground=d["ink"],
                      font=("Microsoft YaHei UI",-window.n(12)),exportselection=False)
    scroll=tk.Scrollbar(box,command=result.yview)
    scroll.pack(side="right",fill="y")
    result.configure(yscrollcommand=scroll.set)
    result.pack(side="left",fill="both",expand=True)
    def update(*_):
        result.delete(0,"end")
        for row in app_catalog.display_rows(data,query.get()):
            result.insert("end",row)
        if not result.size():
            result.insert("end","未找到匹配的登记")
    query.trace_add("write",update)
    update()
    button("关闭",dlg.destroy)
    field.focus_set()
    return dlg


FILTERS={"all":"全部","running":"运行中","installed":"已安装","native":"图片接口","manual":"手动","palette":"仅配色","unknown":"未适配"}


def observations(rows,category="all",query=""):
    """Inventory labels are hints, never permission to launch or alter an application."""
    needle=query.strip().casefold()
    for item in rows:
        source=item["source"]
        if category=="running" and source!="运行中":
            continue
        if category=="installed" and source!="已安装":
            continue
        if category not in ("all","running","installed") and category!=item["capability"]:
            continue
        text=" ".join(item.get(key,"") for key in ("name","status","source","exe"))
        if needle in text.casefold():
            yield item


def explain(item):
    cap=item["capability"]
    route=item.get("route","")
    if cap=="unknown":
        if item.get("exe") in ("chatgpt.exe","chatgpt classic.exe","codex.exe") or "ChatGPT" in item["name"] or "Codex" in item["name"]:
            return "当前桌面版没有已验证的聊天区图片接口。打开跟随、切换滤镜或重试都不能在消息下方显示图片。Codex 外观仅能单独配色。"
        return "识别到应用不代表能更换内部背景。当前没有匹配的主题适配器，不会据此修改配置。"
    if cap=="manual":
        if route=="obsidian":
            return "在自动适配页逐库开启，再到 Obsidian 的外观设置确认启用 CSS 片段。"
        return "仅手动加载浏览器主题，作用于新标签页和配色。请在常驻窗口的偏好设置查看加载说明。"
    if cap=="palette":
        if route=="codex":
            return "仅适配 Codex 配色，不是聊天区背景图。请在应用列表核对单独开关。"
        return "仅支持配色，不会出现终端背景。请核对应用列表里的独立开关或「另启兼容主题适配」。"
    if route=="git":
        return "请在应用列表另开 Git Bash / mintty 和画面跟随。已有自定义背景不会被覆盖。"
    if route=="obsidian":
        return "在自动适配页逐库开启，再到 Obsidian 的外观设置确认启用 CSS 片段。"
    if not item.get("config_ready"):
        return "支持画面，但未确认兼容配置。先在应用内保存一次设置，再到自动适配页重查。"
    return "检测到适配入口。请在常驻窗口开启画面跟随，查看「配置与操作」中的写入或冲突状态。"


def recognition(window,query=""):
    """Search the read-only inventory, including apps with no theme contract."""
    import queue
    import threading
    import app_catalog
    state=getattr(window,"state",{})
    d=window.d if hasattr(window,"d") else window.colors
    dlg,label,button=sheet(window,"应用识别 · 只读")
    label("显示当前用户的应用窗口、已识别的软件包和配置。这里列的是适配能力，不表示已写入。")
    field=tk.StringVar(dlg,value=query)
    category=tk.StringVar(dlg,value="all")
    hint=tk.StringVar(dlg)
    details=tk.StringVar(dlg)
    entry=tk.Entry(dlg,textvariable=field,bg=d["surface"],fg=d["ink"],insertbackground=d["ink"],
                   font=("Microsoft YaHei UI",-window.n(13)))
    entry.pack(fill="x",padx=22,pady=(10,4))
    tabs=tk.Frame(dlg,bg=d["canvas"])
    tabs.pack(fill="x",padx=20,pady=4)
    for key,label_text in FILTERS.items():
        tk.Radiobutton(tabs,text=label_text,variable=category,value=key,indicatoron=False,
            font=("Microsoft YaHei UI",-window.n(12)),relief="flat",borderwidth=0,
            bg=d["elevated"],fg=d["ink"],selectcolor=d["selection"],activebackground=d["accent_soft"],
            activeforeground=d["ink"],padx=6,pady=6,cursor="hand2").pack(side="left",padx=2,fill="x",expand=True)
    def status(variable):
        tk.Label(dlg,textvariable=variable,bg=d["canvas"],fg=d["secondary"],
                 font=("Microsoft YaHei UI",-window.n(12)),wraplength=window.n(425),
                 anchor="w",justify="left").pack(fill="x",padx=22,pady=5)
    status(hint)
    box=tk.Frame(dlg,bg=d["canvas"])
    box.pack(fill="both",expand=True,padx=22,pady=4)
    listing=tk.Listbox(box,height=7,width=52,bg=d["panel"],fg=d["ink"],
        selectbackground=d["selection"],selectforeground=d["ink"],
        font=("Microsoft YaHei UI",-window.n(12)),exportselection=False)
    scroll=tk.Scrollbar(box,command=listing.yview)
    scroll.pack(side="right",fill="y")
    listing.configure(yscrollcommand=scroll.set)
    listing.pack(side="left",fill="both",expand=True)
    status(details)
    rows=state.get("observed",())
    issue=state.get("observe_error","")
    matches=[]
    busy=False
    def select(*_):
        selected=listing.curselection()
        if not selected or selected[0]>=len(matches):
            details.set("")
            return
        item=matches[selected[0]]
        details.set(item["name"]+" · "+item["status"]+"\n"+explain(item))
    def redraw(*_):
        listing.delete(0,"end")
        matches[:]=observations(rows,category.get(),field.get())
        for row in matches:
            listing.insert("end",row["name"]+"   ·   "+row["status"])
        count=sum(row.get("source")=="运行中" for row in rows)
        hint.set("正在识别应用…" if busy else issue or
                 f"共 {len(rows)} 项 · 有窗口 {count} 项（含最小化） · 筛选 {len(matches)} 项")
        if matches:
            listing.selection_set(0)
            select()
        else:
            details.set("" if busy else ("无匹配项，请切换分类或清空搜索。" if rows else
                        "暂未识别到应用。请打开目标应用的主窗口后，再点「重新识别」。"))
    def refresh():
        nonlocal busy
        if busy:
            return
        busy=True
        redraw()
        inbox=queue.Queue()
        def worker():
            try:
                inbox.put((tuple(app_catalog.observe()),""))
            except Exception:
                inbox.put(((),"识别受限 · 请重试"))
        def collect():
            nonlocal busy,rows,issue
            try:
                rows,issue=inbox.get_nowait()
            except queue.Empty:
                dlg.after(80,collect)
                return
            busy=False
            redraw()
        threading.Thread(target=worker,daemon=True).start()
        dlg.after(80,collect)
    category.trace_add("write",redraw)
    field.trace_add("write",redraw)
    listing.bind("<<ListboxSelect>>",select)
    button("重新识别 · 不修改设置",refresh)
    if "observed" in state:
        redraw()
    else:
        refresh()
    entry.focus_set()
    return dlg


def management(window):
    """Keep probes and application actions distinct. Only writer commands enter the worker queue."""
    from tkinter import filedialog,ttk
    import json
    import plugins
    import evidence
    from pathlib import Path
    if getattr(window,"manager_sheet",None) and window.manager_sheet.winfo_exists():
        window.manager_sheet.lift()
        return
    dlg=window.manager_sheet=tk.Toplevel(window.root)
    dlg.title("画面管理 · 入画")
    dlg.transient(window.root)
    dlg.bind("<Escape>",lambda _:dlg.destroy())
    box=ttk.Frame(dlg,padding=14)
    box.pack(fill="both",expand=True)
    box.columnconfigure(0,weight=1)
    box.rowconfigure(1,weight=1)
    ttk.Label(box,text="选择配置查看下一步。刷新只读取线索，显示效果请在应用内确认。",wraplength=430).grid(sticky="w",pady=4)
    tree=ttk.Treeview(box,show="tree",height=10,selectmode="browse")
    tree.column("#0",width=410,minwidth=150)
    tree.grid(row=1,column=0,sticky="nsew",pady=6)
    scroll=ttk.Scrollbar(box,command=tree.yview)
    scroll.grid(row=1,column=1,sticky="ns")
    tree.configure(yscrollcommand=scroll.set)
    detail=tk.StringVar()
    label=ttk.Label(box,textvariable=detail,wraplength=430,justify="left")
    label.grid(row=2,column=0,sticky="ew",pady=5)
    actions=ttk.Frame(box)
    actions.grid(row=3,column=0,sticky="ew")
    for col in range(2):
        actions.columnconfigure(col,weight=1,uniform="button")
    note=tk.StringVar()
    ttk.Label(box,textvariable=note,wraplength=430).grid(row=4,column=0,sticky="ew",pady=4)
    data={}
    def current():
        return data.get(tree.focus(),("","",""))
    def select(*_):
        app,key,info=current()
        extra={"obsidian":"图片会嵌入片段，可能随库同步。请到外观 → CSS 片段，刷新并开启 inhue。",
               "git":"仅适用于 mintty。只启用图片会保留配色，主题可能覆盖图片时停止。",
               "terminal":"编号按设置文件中的顺序（从 1 开始，含隐藏项）。仅配色不会挡图。请在普通配置中新开标签页核对。",
               "typora":"重开 Typora 核对正文。主题专用用户 CSS 可能覆盖此设置。",
               "wezterm":"只支持简单配置。按 Ctrl+Shift+R 重载，复杂配置请手动合并。",
               "chromium":"新标签页需手动加载。Edge 可能使用自己的新标签页。"}
        row=window.state.get("results",{}).get(key,{})
        proof=(" · 上次回读通过，显示待确认" if row.get("write")=="verified" else "")
        help_text=extra.get(app,"")
        if key in ("observed/chatgpt.exe","observed/chatgpt classic.exe","observed/codex.exe"):
            help_text="此桌面版尚无已验证的聊天区图片接口。重试、外框和配色都不能给消息区域加载背景图。"
        detail.set(info+proof+"\n"+help_text)
        dynamic=app in plugins.scene_ids
        ready=bool(app and (not dynamic or key.startswith("plugin/")))
        for btn,enabled in ((locate,dynamic),(grant,dynamic and ready),(retry,ready),
                            (undo,ready and app!="chromium"),(image,app=="git")):
            btn.configure(state="normal" if enabled else "disabled")
    def draw():
        state=window.state
        selected=tree.focus()
        data.clear()
        tree.delete(*tree.get_children())
        def add(app,key,name,info):
            data[key]=(app,key,info)
            tree.insert("","end",iid=key,text=name+"   ·   "+info)
        hints=state.get("hints",{})
        seen=set()
        for key,row in hints.items():
            detail_text=state.get("discovered",{}).get(key,{}).get("status",row["detail"])
            add(row["app"],key,row["label"],detail_text)
            seen.add(row["app"])
        for app in sorted(plugins.scene_ids-seen):
            add(app,app,plugins.REGISTRY[app].label,"请选择目录或刷新识别")
        for app,label_text in (("terminal","Windows Terminal"),("git","Git Bash / mintty")):
            add(app,app,label_text,state.get("status",{}).get(app,"待检查"))
        add("chromium","chromium","Chrome / Edge",state.get("browser_status","待导出"))
        for item in state.get("observed",()) or ():
            if item.get("route") in plugins.scene_ids|{"terminal","git"}:
                continue
            name={"chatgpt.exe":"ChatGPT","codex.exe":"Codex"}.get(item.get("exe"),item["name"])
            add("",item["id"],name,item["status"])
        chosen=selected if selected in data else next(iter(data))
        tree.focus(chosen)
        tree.selection_set(chosen)
        tree.see(chosen)
        select()
    def refresh():
        window.command("inventory")
    def act(kind,choose=False):
        if window.busy:
            return
        app,key,_=current()
        folder=None
        if choose:
            folder=filedialog.askdirectory(parent=dlg,mustexist=True,title={"obsidian":"选择库内的 .obsidian 或自定义配置目录",
                "typora":"选择 Typora 打开的用户 themes 目录","wezterm":"选择 wezterm.lua 所在目录"}[app])
            if not folder:
                return
            try:
                key=plugins.chosen_target(app,Path(folder)).key
            except (OSError,ValueError,TypeError):
                messagebox.showwarning(APP_TITLE,"目录不符合该应用特征，或含链接、格式错误。没有写入。",parent=dlg)
                return
        prompt={"withdraw":"停止此项并恢复仍由入画管理的部分？",
                "image_only":"保留现有配色，此后只管理 Background 图片字段。若无法核实主题优先级，将保留原样。继续？",
                "grant":"允许这个配置持续跟随壁纸？会写入对应的图片与配色设置。",
                "retry":"重新校验并应用这个已授权目标？这可能写入配置。"}[kind]
        if app=="obsidian" and kind!="withdraw":
            prompt+="\n生成的图片会写入此库的 inhue.css，可能随库同步。"
        if messagebox.askokcancel(APP_TITLE,prompt+("\n"+folder if folder else ""),parent=dlg):
            window.command(kind,(app,key,folder))
    def report():
        payload=json.dumps(evidence.report(window.state),indent=2,ensure_ascii=False)
        view=tk.Toplevel(dlg)
        view.title("本机诊断预览 · 不会上传")
        body=tk.Text(view,width=48,height=18,wrap="word")
        body.insert("1.0",payload)
        body.configure(state="disabled")
        body.pack(fill="both",expand=True)
        def save():
            path=filedialog.asksaveasfilename(parent=view,defaultextension=".json",initialfile="Inhue-report.json")
            if path:
                try:
                    t.atomic(Path(path),payload,create_only=True)
                    view.destroy()
                except OSError:
                    messagebox.showwarning(APP_TITLE,"无法创建，请使用新的本地文件名。",parent=view)
        ttk.Button(view,text="另存为新文件",command=save).pack(pady=8)
    def btn(row,col,text,fn):
        b=ttk.Button(actions,text=text,command=fn)
        b.grid(row=row,column=col,sticky="ew",padx=2,pady=2)
        return b
    btn(0,0,"刷新识别（只读）",refresh)
    locate=btn(0,1,"选择目录并确认…",lambda:act("grant",True))
    grant=btn(1,0,"授权此配置…",lambda:act("grant"))
    retry=btn(1,1,"重试已授权目标…",lambda:act("retry"))
    image=btn(2,0,"mintty 只启用图片…",lambda:act("image_only"))
    undo=btn(2,1,"停用并恢复此项…",lambda:act("withdraw"))
    btn(3,0,"查看浏览器加载办法",lambda:browser(window))
    btn(3,1,"预览脱敏诊断",report)
    tree.bind("<<TreeviewSelect>>",select)
    last=None
    def poll():
        nonlocal last
        if not window.busy and last is not window.state:
            last=window.state
            draw()
        note.set("正在检查…" if window.busy else window.state.get("error") or window.state.get("notice",""))
        dlg._poll=dlg.after(250,poll)
    def cancel_poll(event):
        if event.widget==dlg and hasattr(dlg,"_poll"):
            dlg.after_cancel(dlg._poll)
    dlg.bind("<Destroy>",cancel_poll)
    draw()
    refresh()
    poll()
    tree.focus_set()
    return dlg
