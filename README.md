# 随景 LakeTone

> **景随画动，色随景生。** 一款克制、纯本地、可逆的 Windows 11 壁纸联动主题配色工具。

随景读取你当前的 **Wallpaper Engine** 项目或 **Windows 桌面壁纸**，借助 Material You HCT 色彩引擎与 sRGB 对比度校验，自动为系统界面、终端、编辑器及各类常见桌面应用生成和谐统一的原生主题色，并为普通窗口提供 DWM 窗框配色与事件驱动的顶部氛围微晕。

---

## 核心特性

- **多维壁纸取色引擎**：基于 Celebi 量化、评分与 HCT 色彩模型提取最多 **4 个候选主色**（支持一键切换），协同主色、次主色与点缀色，提供 **自然 / 鲜明 / 柔和 / 高还原** 四种色彩风格，并支持 **深湖 / 晨雾 / 跟随明度（带防抖迟滞阈值）**。
- **sRGB 对比度硬校验**：生成色板时强制校验实际 sRGB 对比度——正文相对表面/面板/选区至少 `7:1`，次要文字与语义色至少 `4.5:1`，确保任何壁纸下都清晰可读。
- **纯本地、字段级可逆**：仅管理与备份自己写入的配置字段（`original.json`），采用 Win32 `ReplaceFileW` 原子替换与并发修改检测；遇到用户手改自动退让，关闭开关或点击「恢复原配色」即可精准还原。
- **双轨生态适配**：
  - **原生主题写入**：内置支持 Codex、Windows Terminal、VS Code 系编辑器、Antigravity、OBS Studio、Git Bash、CMD/PowerShell、Python IDLE、FlClash、Clash Verge、PowerToys、Office 文档配色库、Obsidian、WezTerm、Alacritty、Typora、Everything、Notepad++ 等。
  - **窗口外观与氛围微晕**：通过 Win32 `SetWinEventHook` 事件驱动，为普通窗口实时应用 DWM 标题栏/边框着色与可选的**顶部微晕 / 全窗滤镜**（支持 Win11 圆角裁剪与单应用独立调节）。
- **标准色板导出**：实时导出 `palette.json`、`palette.css`、`tokens.json`、`base16.yaml`、`terminal.json`、`Chromium/manifest.json` 与 `vscode-*.json`，方便外部工具或脚本订阅。

---

## 快速开始

### 方式一：直接运行绿色版（推荐）

1. 前往仓库的 [Releases](../../releases) 页面下载 `LakeTone-Windows-x64.zip`（或独立的 `LakeTone.exe`）。
2. 解压到任意常用目录（例如 `%LOCALAPPDATA%\LakeTone`），双击运行 `LakeTone.exe`。
3. 程序启动后会在系统托盘显示山湖图标，左键单击即可打开控制面板，点击 **立即同步** 即可为已安装应用生成壁纸联动配色。

> **升级旧版本**：在托盘右键「随景」选择「退出随景」，备份原 `LakeTone.exe` 与 `data/` 目录后，用新版 `LakeTone.exe` 覆盖即可，已有配置会自动兼容保留。

### 方式二：从源码构建与测试

环境要求：**Windows 11 x64**、**Python 3.12+**、Windows 自带的 **.NET Framework 4.x C# 编译器**。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\build.ps1 -Verify -Python "$PWD\.venv\Scripts\python.exe"
```

构建产物位于 `dist\LakeTone.exe`。`-Verify` 会先运行全部单元测试，再使用 `--self-test` 校验独立可执行文件的导出、依赖、窗口绘制与 Tk 初始化。测试全程使用临时文件与内存注册表，不会修改你的本机主题。

---

## 作者自述

> “一直想找一个工具，只要看一眼我当前的桌面壁纸，就能把电脑里常用的软件自动配出一套和谐、耐看、不抢戏的主题色——不注入进程，不强杀软件，借得来也还得回去。”

完整的开发初衷、设计底线与打磨历程请阅读：**[作者自述（AUTHOR.md）](./AUTHOR.md)**。

---

## 壁纸与取色机制

- **多候选主色**：顶部四个圆点按壁纸评分排列，点击即可切换主色，点击右侧色号可复制。图片颜色不足四种时，其余圆点以同色系不同明度补齐，下方显示实际提取的候选数；下次换壁纸会保留所选候选序号。
- **四种色彩风格**：**自然**均衡分配表面与强调色，**鲜明**增强色度，**柔和**降低色度，**高还原**更贴近样本原色；单应用色板以稳定偏移量保留适度差异。
- **明度策略**：「偏好设置」可选深湖（深色）、晨雾（浅色）或跟随明度。仅在跟随明度时，亮度低于 `42` 切至深色、高于 `58` 切至浅色，中间区间保持上次结果以防止闪烁。关闭「Windows 应用底色」可单独还原原有应用明度。
- **壁纸来源与底层采样**：默认通过 Wallpaper Engine 官方 `getWallpaper` 命令查询主屏项目并读取预览图（动态场景按项目换色），退出 Wallpaper Engine 后自动回退到 Windows 静态壁纸。另提供默认关闭的「壁纸底层采样」可选项，仅向桌面宿主下的 Wallpaper Engine 窗口请求绘制自身，不读取任何前台窗口画面。

---

## 自动适配与窗口氛围效果

在主界面打开 **自动适配**，可以查看自动识别的配置和当前发现的普通窗口：

1. **识别兼容主题**：在启动、手动同步、壁纸变化及约每 30 秒检查一次标准用户配置目录（跳过符号链接与大文件），自动识别 VS Code 兼容编辑器、Windows Terminal 兼容终端与 PowerToys 命令面板。
2. **壁纸渐变叠色**：提供 **顶部微晕**（默认，窗口高度约 65% 处自然淡出至完全透明）、**全窗滤镜** 与 **仅窗框** 三种模式；强度可选 `6%`、`10%`、`16%`，并支持针对单个应用点击「调整」独立设置或单独排除。
3. **智能避让与实时性**：采用 Win32 `SetWinEventHook` 监听窗口变化，拖动窗口时自动撤下并在结束时重新贴合；自动跳过系统安全界面、密码管理器、专业修图/影音播放器、无边框全屏及最小化窗口，启用系统高对比度时自动暂停。

### 原生适配支持范围

| 类别 / 应用 | 适配与生效范围 | 生效方式 |
|---|---|---|
| **VS Code 系编辑器** | 用户级 `settings.json` 中的工作台、标题栏、标签页、控件、选区、滚动条与终端 16 色，保留其他自定义键 | 自动重载（部分状态需重开窗口） |
| **ChatGPT / Codex** | 自定义窗口表面、文字、强调色、差异标记与技能颜色，保留字体 | 保存到桌面端配置，未刷新窗口重开生效 |
| **Windows Terminal** | 生成默认方案 `LakeTone`（背景、前景、光标、选区、16 色），保留原方案与字体透明度 | 即时/新标签页生效 |
| **OBS Studio** | 为 Yami 创建 `LakeTone` 变体，分设预览区、面板、输入框、按钮与选区 | 启动时加载 |
| **Git Bash (mintty)** | 生成主题文件、前景、光标及终端色表 | 新开的 Git Bash 窗口 |
| **CMD / PowerShell** | 经典控制台字符色表、光标和背景（Terminal 承载时使用 Terminal 方案） | 新开窗口 |
| **Python IDLE** | 语法高亮、行号、选区、错误与交互输出 | IDLE 启动时加载 |
| **Obsidian** | 从 `obsidian.json` 发现库，仅写入独立 `.obsidian/snippets/laketone.css` | 首次在外观中启用片段后自动监听 |
| **WezTerm / Alacritty** | WezTerm 支持标准 `local config ... return config` 写法；Alacritty 写入独立 `colors` 段 | 保存后重载 |
| **Typora / Everything / Notepad++** | Typora 写入带起止标记的 `base.user.css`；Everything 与 Notepad++ 仅替换已识别的颜色字段 | 等待用户自然退出后写入或重开生效 |
| **FlClash / Clash Verge** | FlClash 写入 Material 主色；Clash Verge 写入主题色板与样式 | 重开应用后读取 |
| **Antigravity** | 原生设置中的深浅主题、背景色、文字颜色、强调色和自定义预设 | 叠色即时更新，原生配色重开生效 |
| **PowerToys** | FancyZones 分区与标签配色、Find My Mouse 聚光灯 | 模块启用时生效 |
| **Chrome / Edge / Chromium** | Chrome 默认配置写入系统色联动，面板提供导出目录与手动加载说明 | 叠色即时更新，浏览器退出后写入偏好 |
| **Office (Word/Excel/PPT)** | 添加名为 `LakeTone` 的文档主题颜色，不修改现有文档 | 在软件「设计/页面布局 → 颜色」中选择 |
| **Windows 系统与普通窗口** | 系统强调色、开始菜单、任务栏、应用底色及 DWM 标题栏/边框 | 实时广播刷新 |

---

## 安全与隐私承诺

- **零网络上传、零进程注入**：不上传壁纸、不收集聊天或窗口内容、不注入任何第三方进程、不强杀任何正在运行的应用。
- **数据透明可控**：所有运行时状态均保存在 `%LOCALAPPDATA%\LakeTone\data`（`options.json` 偏好、`original.json` 字段备份、`status.json` 状态、`sync.log` 本地日志）。
- **完整退出与卸载**：在控制面板点击 **恢复原配色**（取消登录启动并还原托管字段），在托盘退出程序后直接删除程序目录与快捷方式即可。

---

## 源码结构

- `src/palette.py`：壁纸读取、Celebi 量化与 HCT 多主色/风格/sRGB 对比度引擎
- `src/adapter_base.py` & `src/adapters.py` & `src/plugins.py`：注册表式适配器框架、内置软件与扩展软件适配
- `src/discover.py`：VS Code 系编辑器、终端、PowerToys 等用户配置自动发现与无损 JSONC 合并
- `src/targets.py`：字段级备份恢复、`ReplaceFileW` 原子写入与 Windows 注册表/配色导出
- `src/frames.py` & `src/events.py`：Win32 `SetWinEventHook` 事件监听与 DWM 窗框着色
- `src/tint.py` & `src/overlay.py` & `src/bitmap.py`：逐像素 ARGB DIB 渐变微晕层管理与圆角裁剪
- `src/desktop_sample.py`：可选的 Wallpaper Engine 底层窗口采样
- `src/sync.py` & `src/main.py` & `src/dialogs.py`：后台监听循环、托盘与主控制面板界面
- `src/WallpaperQuery.cs`：解决 Wallpaper Engine 控制台输出重定向查询的辅助工具

---

## 开源组件与参考

取色算法基于 [materialyoucolor-python](https://github.com/T-Dynamos/materialyoucolor-python) 3.1.0，第三方依赖许可证详见 [licenses](./licenses) 目录。参考规范包括 [Material Color Utilities](https://github.com/material-foundation/material-color-utilities/blob/main/concepts/color_extraction.md)、[Wallpaper Engine CLI](https://help.wallpaperengine.io/en/functionality/cli.html)、[DwmSetWindowAttribute](https://learn.microsoft.com/windows/win32/api/dwmapi/ne-dwmapi-dwmwindowattribute) 与各开源软件官方主题文档。

## License

本项目采用 [MIT License](./LICENSE) 开源。
