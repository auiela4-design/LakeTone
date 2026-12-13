# 入画 Inhue 1.3.0

入画（原名随景 LakeTone）从 Windows 桌面壁纸或 Wallpaper Engine 可读的静态画面提取颜色，生成一幅与壁纸呼应的场景。你可以把它叠在普通窗口上，也可以让支持背景图的应用在内容区显示它。

[下载 Windows x64 单文件版](https://github.com/auiela4-design/LakeTone/releases/download/v1.3.0/Inhue-1.3.0-x64.exe) · [发布说明与校验值](https://github.com/auiela4-design/LakeTone/releases/tag/v1.3.0) · [作者自述](AUTHOR.md)

## 先试哪个效果

| 想看到的效果 | 操作 | 怎么确认 |
| --- | --- | --- |
| 在普通窗口看到画面 | 在常驻面板开启「窗口效果」，选「顶部画境」或「全窗画境」，从「柔和」开始 | 点「隐藏窗口效果 5 秒」，观察画面是否消失、再出现 |
| 在支持的应用里显示背景 | 打开「画面管理」，核对范围后启用「跟随壁纸 · 把画面用到应用」 | 关闭窗口效果，检查应用正文下方是否仍有图片。再换壁纸，确认图案随之更新 |
| 只调整色彩或边框 | 选择「顶部微晕」「全窗滤镜」「仅窗框」或「场景外框」 | 场景外框需要前台窗口周围留有空隙，最大化时会隐藏 |

**ChatGPT / Codex 桌面版**可尝试窗口画境。画境通过可穿透点击的半透明窗口叠在内容上方，文字也会受叠色影响。聊天正文下方的原生背景没有改变。应用已识别、配色变化和配置写入都不能证明图片已经显示。

## 升级与恢复

1. 从旧版托盘菜单退出，再启动 `Inhue-1.3.0-x64.exe`。升级会沿用本机偏好。进入常驻前请核对已经启用的适配范围。
2. 在「窗口效果」列表里按应用调整模式和强度。看不到效果时，先检查是否暂停、是否排除了该窗口，以及系统是否开启高对比度。
3. 在「配置与操作」里检查写入结果。遇到手动修改时，先查看差异，确认愿意交给入画管理后再点「接管」。本版也提供 Windows Terminal 的「清理旧试映」，以及 Git Bash / mintty 保留自定义 ThemeFile 的图片模式。
4. 关闭「窗口效果」可撤下叠层。关闭画面跟随会撤回由它管理的设置，单独启用的适配和试映需分别处理。要停止同步并恢复入画管理的背景与颜色，选择「恢复原主题」，检查是否存在需手动处理的冲突。

本机设置与恢复记录保存在 `%LOCALAPPDATA%\Inhue\data`。旧版迁移还可能使用 `%LOCALAPPDATA%\LakeTone\data`。请在确认恢复完成前保留这些目录。

## 构建与测试

在 Windows 11 x64、Python 3.12 x64 和 PowerShell 环境中，从仓库根目录运行以下命令。构建需要系统自带的 .NET Framework 64 位 C# 编译器。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\build.ps1 -Python .\.venv\Scripts\python.exe -Verify
```

输出为 `dist\Inhue.exe`。本次发布在 Windows 环境中运行 213 项单元测试，212 项通过，1 项因系统限制创建目录符号链接而跳过。发布文件通过 `--self-test` 离线自检。该自检不覆盖第三方应用中的实际显示效果。

项目采用 [MIT 许可](LICENSE)，第三方许可见 [licenses](licenses)。
