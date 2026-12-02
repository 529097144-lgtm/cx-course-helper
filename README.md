# CXHelper 2.1.0

桌面学习通课程助手，适用于 Windows 和 macOS。本版采用浅色界面。

## 开始使用

1. 打开「登录与课程」，启动专用浏览器并扫码。在浏览器进入目标课程的一节课，回到应用点「读取课程并抓取」。
2. 回到「课程工作台」。点「同步进度」读取浏览器中新旧目录的完成标记，已确认完成的章节会更新到进度，并从运行队列排除。若网页尚未刷新，请先在专用浏览器中刷新课程目录。按标题或章节 ID 搜索，可筛选未完成、需处理或已勾选的章节。
3. 选择本轮运行范围和时长，点「开始学习」。可在「本轮设置」勾选「优先 2× 播放」，运行中也能切换。只有课程播放器提供可用的 2× 选项时才会生效。工作台显示课程进度和本轮状态，运行日志记录倍速选用结果。
4. 「AI 与 API 设置」里的 API Key 可以留空。选择题和判断题会使用本地选项尝试，填空和简答可先手动填写。填写 OpenAI 兼容地址、模型和 API Key 后可使用 AI 答题。答题默认自动重试，开启「答题异常时人工核对」后，异常时会保留当前浏览器页面。

## 同时使用多个账号

1. 在侧栏打开「多账号」，点击「新增账号」并填写一个备注。已有设置会显示在「默认账号」。
2. 在新开的账号工作台进入「登录与课程」，点击「启动专用浏览器」，登录对应的学习通账号。
3. 在各工作台分别读取课程、勾选章节并点击「开始学习」。在「多账号」可查看当前课程和本轮进度。每个工作台的「停止」只作用于该账号。

每个账号使用独立的登录会话、课程、日志和 API 设置。浏览器调试端口由浏览器在本机自动分配。若升级时旧版专用浏览器仍在运行，退出该浏览器窗口后，从新版工作台重新打开。

旧版用户可在「应用设置」点「导入上一版设置」，把接口、当前课程和可对应的本地数据复制到新位置。Windows 使用系统 DPAPI，macOS 使用登录钥匙串。使用 AI 答题时会将题干和选项发送给所配置的模型服务。

## 打开或构建

- Windows 10/11 x64。打开压缩包中对应的应用。可用 Python 和 PyInstaller 运行 build.ps1 重新构建。
- macOS 13 及以上。打开解压目录中的 .app，或运行同目录的 .command。包内附带 Apple Silicon 和 Intel 运行时。
- macOS 重新打包：使用 Python 3 执行 python3 build_macos.py 原版macOS压缩包 新版macOS压缩包。在非 macOS 系统上还需指定 --rcodesign 和签名工具路径。
- 应用需要 Microsoft Edge 或支持本机调试接口的 Chromium 浏览器。macOS 上可从已有的 Edge、Google Chrome 和 Chromium 中自动选择。

MIT License.

## 界面

浅色版采用大标题、浅蓝选中态、圆角面板和环形课程进度。设计参考 Apple Human Interface Guidelines 的侧栏与色彩原则。

## 下载（按系统分开）

| 系统 | 安装包 | 说明 |
|---|---|---|
| Windows 10/11 x64 | [CXHelper-Light-2.1.0-Windows-x64.zip](https://github.com/529097144-lgtm/cx-course-helper/releases/download/v2.1.0-win/CXHelper-Light-2.1.0-Windows-x64.zip) | 解压后直接运行 exe |
| macOS 13+（Apple Silicon / Intel） | [CXHelper-Light-2.1.0-macOS.zip](https://github.com/529097144-lgtm/cx-course-helper/releases/download/v2.1.0-macos/CXHelper-Light-2.1.0-macOS.zip) | 解压后打开 .app 或 .command，已内置 Python 运行时 |

发布页：https://github.com/529097144-lgtm/cx-course-helper/releases

## 源码结构

```
app.py               # 入口：账号/配置/浏览器会话/刷课编排
desktop_ui.py        # 界面（浅色课程工作台、多账号页）
accounts.py          # 多账号数据与工作台管理
browser_session.py   # 专用浏览器会话（自动分配调试端口）
watch_core.py        # 刷课主循环（视频/弹题/测验/锁定等待）
quiz_web.py          # 章节测验页面操作
quiz_smart.py        # 测验结果确认与错题重答
videoquiz.py         # 视频中途弹题
chapter_catalog.py   # 章节目录按课程/班级保存
platform_progress.py # 读取平台完成标记（同步进度）
playback.py          # 2× 倍速控制
llm.py               # OpenAI 兼容接口
cdp.py / minws.py    # CDP 客户端 + 内置极简 WebSocket
edition.py           # Light / Unslop 构建变体
build.ps1            # Windows PyInstaller 打包脚本
ocr.ps1              # Windows WinRT OCR
```

MIT License.
