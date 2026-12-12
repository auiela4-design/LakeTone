"""Small native Tk sheets belonging only to LakeTone."""
import os
import tkinter as tk
from tkinter import messagebox
import overlay
import targets as t

def sheet(window,title):
    d=window.d
    dlg=tk.Toplevel(window.root,bg=d["surface"])
    dlg.title(title+"  ·  随景")
    dlg.transient(window.root)
    dlg.resizable(False,False)
    dlg.bind("<Escape>",lambda _:dlg.destroy())
    def label(text,heading=False):
        tk.Label(dlg,text=text,bg=d["surface"],fg=d["ink"] if heading else d["secondary"],
                 font=("Microsoft YaHei UI",-window.n(16 if heading else 13),"bold" if heading else "normal"),
                 wraplength=window.n(428),justify="left",anchor="w").pack(fill="x",padx=22,pady=(16 if heading else 6,0))
    def button(text,command):
        tk.Button(dlg,text=text,command=command,bg=d["accent"],fg=d["surface"],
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
    label("在需要的浏览器配置中分别安装",True)
    label("1   打开 chrome://extensions 或 edge://extensions。")
    label("2   如果浏览器允许，在开发者模式选择“加载已解压的扩展程序”，选下方打开的 Chromium 文件夹。")
    label("3   换壁纸后主题包自动更新。未刷新的浏览器可重新加载。要撤销，在浏览器外观设置中恢复默认主题。")
    label("浏览器可能不接受本地主题。随景不会自行安装扩展或更改浏览器策略。")
    def open_folder():
        path=t.DATA/"Chromium"
        if not t.linked(path) and (path/"manifest.json").is_file():
            os.startfile(path)
        else:
            messagebox.showinfo("随景","请先完成一次同步以生成主题包。",parent=dlg)
    button("打开 Chromium 主题目录",open_folder)
    return dlg

def override(window,key,name):
    dlg,label,button=sheet(window,name)
    d=window.d
    existing=window.state["options"].get("window_options",{}).get(key,{})
    def choices(text,values,current):
        label(text)
        var=tk.StringVar(dlg,value=str(current))
        row=tk.Frame(dlg,bg=d["surface"])
        row.pack(fill="x",padx=22,pady=8)
        for value,title in values:
            tk.Radiobutton(row,text=title,variable=var,value=str(value),indicatoron=False,
                font=("Microsoft YaHei UI",-window.n(12)),relief="flat",borderwidth=0,
                bg=d["panel"],fg=d["ink"],selectcolor=d["selection"],activebackground=d["selection"],
                activeforeground=d["ink"],padx=10,pady=8,cursor="hand2").pack(side="left",padx=2,fill="x",expand=True)
        return var
    mode=choices("叠色方式",[("","跟随全局"),*overlay.MODES.items()],existing.get("mode",""))
    strength=choices("叠色强度",[("","跟随全局"),(6,"6%"),(10,"10%"),(16,"16%"),(24,"24%")],existing.get("strength",""))
    label("仅作用于同名程序的窗口。两项都选“跟随全局”可清除独立设置。仅窗框需要开启“其他桌面应用”。")
    def save():
        if not window.busy:
            window.customize(key,mode.get(),strength.get())
            dlg.destroy()
    button("保存窗口偏好",save)
    return dlg
