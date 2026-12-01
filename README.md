# cx-course-helper

当前版本：**v1.2.0**（更新记录见 [CHANGELOG.md](CHANGELOG.md)）

> 学习通（超星）网课辅助工具，**独立桌面应用**：双击 exe 即用，不需要 Python、不需要 DeepSeek Harness。
>
> 自动播视频（分段视频播到真正结束）、自动答**视频中途弹题**、自动做**章节测验**
> （必要时进行本机 OCR，填写并复核模型答案）、「章节未开放」自动等待重试。

> ⚠️ **免责声明**：本项目仅用于**个人学习流程的自动化辅助**。使用者应自行遵守学习通/学校的
> 用户协议与学术规范；公开课平台通常禁止自动化刷课，使用本项目可能导致**学习记录被判无效或
> 账号受限**，风险由使用者自负。作者不提供、不内置任何课程内容，不对使用后果承担责任。
> 请勿用于代刷、买卖学分等违规用途。

---

## 下载（按系统分开）

| 系统 | 安装包 | 说明 |
|---|---|---|
| Windows | [CXHelper-1.2.0-windows.zip](https://github.com/529097144-lgtm/cx-course-helper/releases/download/v1.2.0-win/CXHelper-1.2.0-windows.zip) | 解压双击 `CXHelper.exe`，无需安装 Python |
| macOS | [CXHelper-1.2.0-macOS.zip](https://github.com/529097144-lgtm/cx-course-helper/releases/download/v1.2.0-macos/CXHelper-1.2.0-macOS.zip) | 解压双击「启动 CXHelper.command」，已内置 Python 运行环境（包内 VERSION 显示 1.1.8 属打包时未同步，代码为 1.2.0） |

发布页：https://github.com/529097144-lgtm/cx-course-helper/releases

## 功能

- 独立 Edge 浏览器（专用 profile + CDP 调试端口），手机学习通扫码登录
- 一键抓取课程章节树
- 在「刷课」页点「单独选择」，可勾选任意一节或几节课，按目录顺序运行
- 后台刷课：视频 → 视频弹题 → 章节测验 → 下一节
- 章节锁定自动探测（每 3 分钟）
- 进度/日志实时显示，可随时停止
- 独立「API 设置」页可填写接口 (Base URL)、模型和 API Key，并测试连接

## 使用

1. 下载/构建 `CXHelper.exe`，双击打开
2. 在「登录与课程」页点「① 启动专用浏览器」，用学习通扫码登录，在浏览器里打开课程章节页。
3. 点「② 读取课程参数」，应用会自动抓取章节。需要重新抓取时点「③ 抓取课程章节」。
4. 在「API 设置」填写 API 地址、模型和 Key，测试连接后保存。AI 答题会把题干和选项发给所配置的模型服务。答题异常默认自动重试；需要自己处理时，可勾选并保存「答题异常时人工核对」。开启后，遇到异常会停止本轮并保留浏览器页面，核对后可重新开始。
5. 回到「刷课」页，点「单独选择」、勾选章节并确认，再点「开始刷课」。点「清除选择」可切回按必修或选修运行。

升级后请重新抓取一次。新目录和本地进度按学习通主机、课程和班级单独保存，平台已有的学习进度可在课程页面查看。

## 构建 exe

```powershell
pip install pyinstaller
.\build.ps1
# 产物 dist\CXHelper.exe（约 12 MB，自带 Python 运行时）
```

## 结构

```
app.py               # tkinter GUI：设置/登录/刷课/日志，子进程模式复用同一个 exe
watch_core.py        # 刷课主循环（视频/弹题/测验/锁定等待，可停止）
quiz_web.py          # 章节测验：截图 OCR、字体加密、选项 DOM 点击
quiz_smart.py        # 确认测验结果，按平台标记重答错题
videoquiz.py         # 视频中途弹题作答
cdp.py / minws.py    # CDP 客户端 + 内置极简 WebSocket（免第三方依赖）
llm.py               # 大模型接口（OpenAI 兼容，默认 DeepSeek）
check_login_state.py # 登录态检查
init_course.py       # 抓课程章节树
chapter_catalog.py   # 按课程和班级保存章节目录
ocr.ps1              # Windows WinRT OCR
build.ps1            # PyInstaller 打包脚本
```

## 注意事项

- 专用浏览器窗口不能关：登录态是会话级 cookie，关了要重新扫码
- 断电/重启后需要重新扫码
- 章节是否开放由课程设置决定，工具只能等待
- 建议刷课时手机端退出该课程，避免被判「多终端异常学习」

## 依赖

- Windows 10/11（OCR 用系统 WinRT 中文 OCR）
- Microsoft Edge
- 大模型 API Key（OpenAI 兼容接口；默认 DeepSeek，也可填其它兼容网关）

MIT License.

## 更新记录

### 1.0.1（按代码审查修复）
- **进度不再误报**：章节只有确认完成才写入进度；`failed/unknown` 记入 `pending_verify`，下次重试；新增 `empty` 记录父章节/空页避免反复尝试；state.json 改为原子写，损坏时备份为 `.corrupt`
- **GUI 的 LLM 配置真正生效**：`llm.py` 优先读 `DSH_CX_LLM_KEY/BASE/MODEL`（GUI 注入），不再只认旧凭据文件
- **截图路径修复**：运行标签里的 `/` 会被清洗成 `_`，截图目录与写入失败都会显式报错（之前 OCR 拿不到输入）
- **章节筛选**：两级编号章节也纳入处理；「全部」不再截断选修（只有「只刷选修」保留 10 章上限）；章节数据为空时启动会提示先抓取
- **登录检查**：必须拿到正向证据（mooc 课程页 URL + 学生学习页特征）才判 OK，错误页/空白页不再误报已登录
- **停止确认**：点停止后确认进程真的退出，否则提示失败；不再假报「已停止」
- **API Key**：输入框掩码显示，保存时用 Windows DPAPI 加密（`dpapi:` 前缀）
- **build.ps1**：改用参数数组传参并检查退出码（原 `^` 续行是 cmd 写法，PowerShell 不认）
