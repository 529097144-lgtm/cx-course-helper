# -*- coding: utf-8 -*-
"""学习通刷课助手 —— 独立桌面应用（tkinter GUI，可用 PyInstaller 打包成 exe）。

功能：
  · 启动专用 Edge（独立 profile + 调试端口），手机扫码登录
  · 一键抓取课程章节树
  · 后台刷课（视频 / 视频弹题 / 章节测验），可停止
  · 进度与日志实时显示
  · 课程参数、Edge 路径、LLM Key 等可视化配置

依赖：仅标准库 + 本目录的 watch_core.py 等模块（打包后全部内置）。
"""
import base64
import ctypes
import ctypes.wintypes as wt
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
import urllib.request

import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext

APP_VERSION = "1.1.0"


def _load_version():
    for path in (os.path.join(getattr(sys, "_MEIPASS", ""), "VERSION"),
                 os.path.join(os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__)), "VERSION")):
        try:
            with open(path, encoding="utf-8") as f:
                v = f.read().strip()
            if v:
                return v
        except Exception:
            pass
    return APP_VERSION


APP_VERSION = _load_version()

FROZEN = getattr(sys, "frozen", False)
APP_DIR = os.path.dirname(os.path.abspath(sys.executable)) if FROZEN else os.path.dirname(os.path.abspath(__file__))
RES_DIR = getattr(sys, "_MEIPASS", APP_DIR)
CONFIG_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "cx-helper")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")

DEFAULTS = {
    "workdir": os.path.join(CONFIG_DIR, "work"),
    "edgePath": r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "cdpPort": 9222,
    "moocHost": "mooc1-3.chaoxing.com",
    # 课程参数留空：首次使用请到「设置」页按自己的课程填写
    "courseId": "",
    "clazzid": "",
    "enc": "",
    "cpi": "",
    "checkChapterId": "",
    "courseHomeUrl": "",
    "loginUrl": "https://passport2.chaoxing.com/login",
    "llmBase": "https://api.deepseek.com/v1",
    "llmModel": "deepseek-chat",
    "llmKey": "",
}


# ---------------------------------------------------------------- 密钥加密（Windows DPAPI）

class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data):
    buf = ctypes.create_string_buffer(data, len(data))
    return _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def dpapi_encrypt(text):
    """用当前 Windows 用户的 DPAPI 加密，返回 dpapi:base64；失败则原样返回。"""
    if not text:
        return ""
    try:
        data = text.encode("utf-8")
        bin_blob, _keep = _blob(data)
        out = _DATA_BLOB()
        if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(bin_blob), None, None, None, None, 0x1, ctypes.byref(out)):
            return text
        try:
            enc = ctypes.string_at(out.pbData, out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(out.pbData)
        return "dpapi:" + base64.b64encode(enc).decode()
    except Exception:
        return text


def dpapi_decrypt(text):
    if not text:
        return ""
    if not str(text).startswith("dpapi:"):
        return text
    try:
        raw = base64.b64decode(str(text)[6:])
        bin_blob, _keep = _blob(raw)
        out = _DATA_BLOB()
        if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(bin_blob), None, None, None, None, 0x1, ctypes.byref(out)):
            return ""
        try:
            dec = ctypes.string_at(out.pbData, out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(out.pbData)
        return dec.decode("utf-8", "replace")
    except Exception:
        return ""


# ---------------------------------------------------------------- 配置


def load_config():
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH, encoding="utf-8-sig") as f:
            data = json.load(f)
        if isinstance(data, dict):
            cfg.update({k: v for k, v in data.items() if v is not None})
            cfg["llmKey"] = dpapi_decrypt(cfg.get("llmKey") or "")
    except Exception:
        pass
    return cfg


def save_config(cfg):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    out = dict(cfg)
    out["llmKey"] = dpapi_encrypt(str(cfg.get("llmKey") or ""))
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, CONFIG_PATH)


def script_env(cfg):
    env = dict(os.environ)
    env.update({
        "DSH_CX_WORKDIR": cfg["workdir"],
        "DSH_CX_CDP_PORT": str(cfg["cdpPort"]),
        "DSH_CX_OCR": os.path.join(RES_DIR, "ocr.ps1"),
        "DSH_CX_LLM_KEY": str(cfg.get("llmKey") or ""),
        "DSH_CX_LLM_BASE": cfg.get("llmBase") or DEFAULTS["llmBase"],
        "DSH_CX_LLM_MODEL": cfg.get("llmModel") or DEFAULTS["llmModel"],
        "DSH_CX_COURSE_ID": str(cfg.get("courseId") or ""),
        "DSH_CX_CLAZZID": str(cfg.get("clazzid") or ""),
        "DSH_CX_ENC": str(cfg.get("enc") or ""),
        "DSH_CX_CPI": str(cfg.get("cpi") or ""),
        "DSH_CX_MOOC_HOST": cfg.get("moocHost") or DEFAULTS["moocHost"],
        "DSH_CX_COURSE_HOME": cfg.get("courseHomeUrl") or "",
        "DSH_CX_CHECK_URL": (
            f"https://{cfg.get('moocHost') or DEFAULTS['moocHost']}/mooc-ans/mycourse/studentstudy?"
            f"chapterId={cfg.get('checkChapterId') or ''}"
            f"&courseId={cfg.get('courseId') or ''}"
            f"&clazzid={cfg.get('clazzid') or ''}"
            f"&enc={cfg.get('enc') or ''}"
        ),
        "PYTHONIOENCODING": "utf-8",
    })
    return env


# ---------------------------------------------------------------- 运行能力


def self_base_cmd():
    if FROZEN:
        return [sys.executable]
    return [sys.executable, os.path.abspath(__file__)]


def cdp_up(port, timeout=2.5):
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=timeout).read()
        return True
    except Exception:
        return False


def launch_browser(cfg):
    """启动专用 Edge（独立 profile），返回提示文本。"""
    profile = os.path.join(cfg["workdir"], "edge-profile")
    os.makedirs(profile, exist_ok=True)
    args = [
        cfg["edgePath"],
        f"--user-data-dir={profile}",
        f"--remote-debugging-port={cfg['cdpPort']}",
        "--remote-allow-origins=*",
        "--no-first-run",
        "--no-default-browser-check",
        cfg.get("loginUrl") or DEFAULTS["loginUrl"],
    ]
    try:
        subprocess.Popen(args, close_fds=True)
    except Exception as e:
        return False, f"启动失败：{e}\n请检查 Edge 路径是否正确。"
    for _ in range(40):
        time.sleep(0.8)
        if cdp_up(cfg["cdpPort"], 1.0):
            return True, f"浏览器已就绪（调试端口 {cfg['cdpPort']}）。如果窗口停在登录页，请用手机学习通扫码。"
    return False, "浏览器已启动，但调试端口没通：检查 9222 是否被占用。"


def read_state(workdir):
    try:
        with open(os.path.join(workdir, "state.json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def tail_log(workdir, n=40):
    try:
        with open(os.path.join(workdir, "run.log"), encoding="utf-8") as f:
            lines = f.read().splitlines()
        return "\n".join(lines[-n:])
    except Exception:
        return "（还没有日志）"


def pid_alive(pid):
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- 子进程模式（打包后复用同一个 exe）


def child_mode():
    args = sys.argv[1:]
    if not args:
        return False
    mode = args[0]
    try:
        if mode == "--run-watch":
            phase = args[1] if len(args) > 1 else "required"
            hours = float(args[2]) if len(args) > 2 else 20.0
            start_text = ""
            if len(args) > 4 and args[3] == "--start-text":
                start_text = args[4]
            import watch_core
            watch_core.run(phase=phase, max_hours=hours, start_text=start_text)
            return True
        if mode == "--check-login":
            import check_login_state
            code = check_login_state.main()
            print("RESULT_CODE", code)
            return True
        if mode == "--read-course":
            import cdp
            pages = [t for t in cdp.list_targets() if t.get("type") == "page"]
            if not pages:
                print("NO_PAGE")
                return True
            p = cdp.Page(target=pages[0])
            print("URL|" + (p.eval("location.href") or ""))
            return True
        if mode == "--init-course":
            import init_course
            code = init_course.main()
            print("RESULT_CODE", code)
            return True
    except Exception:
        traceback.print_exc()
        return True
    return False


# ---------------------------------------------------------------- GUI


class App:
    def __init__(self, root):
        self.root = root
        self.cfg = load_config()
        self._prepare_workdir()
        self.proc = None
        self.msgq = queue.Queue()
        self._build()
        self._tick_status()
        self._tick_msgq()

    def _prepare_workdir(self):
        """确保工作目录存在，并把随包的默认章节数据放进去（首次使用）。"""
        try:
            wd = self.cfg.get("workdir") or os.path.join(CONFIG_DIR, "work")
            os.makedirs(wd, exist_ok=True)
            ch = os.path.join(wd, "chapters_raw.json")
            bundled = os.path.join(RES_DIR, "chapters_raw.json")
            if not os.path.exists(ch) and os.path.exists(bundled):
                import shutil
                shutil.copyfile(bundled, ch)
        except Exception:
            pass

    def refresh_chapters(self):
        """把工作目录里的章节列表填进「起始章节」下拉。"""
        wd = self.vars["workdir"].get().strip() if hasattr(self, "vars") else self.cfg.get("workdir", "")
        path = os.path.join(wd or self.cfg.get("workdir", ""), "chapters_raw.json")
        items = ["从第一个未完成章节开始"]
        try:
            with open(path, encoding="utf-8") as f:
                chs = json.load(f) or []
        except Exception:
            chs = []
        if not chs:
            # 用随包默认数据兜底，保证列表可用
            for cand in (os.path.join(RES_DIR, "chapters_raw.json"),
                         os.path.join(getattr(sys, "_MEIPASS", ""), "chapters_raw.json")):
                try:
                    with open(cand, encoding="utf-8") as f:
                        chs = json.load(f) or []
                    if chs:
                        break
                except Exception:
                    continue
        try:
            done = set(read_state(wd).get("required_done") or []) | set(read_state(wd).get("elective_done") or [])
            for c in chs:
                if c.get("chapterId") and c["chapterId"] not in done:
                    items.append(str(c.get("text") or "")[:40])
        except Exception:
            pass
        if hasattr(self, "start_choice"):
            self.start_choice.configure(values=items)
            self.status.set(f"章节列表已刷新（共 {len(items)-1} 个未完成章节）")

    # ---- UI
    def _build(self):
        root = self.root
        root.title("学习通刷课助手 v" + APP_VERSION)
        root.geometry("940x680")
        try:
            root.iconbitmap(default="")
        except Exception:
            pass

        nb = ttk.Notebook(root)
        nb.pack(fill="both", expand=True, padx=8, pady=8)
        self.nb = nb

        # Tab1 刷课
        t1 = ttk.Frame(nb)
        nb.add(t1, text=" 刷课 ")
        bar = ttk.Frame(t1)
        bar.pack(fill="x", padx=8, pady=8)
        ttk.Label(bar, text="刷哪部分：").pack(side="left")
        self.phase = ttk.Combobox(bar, values=["必修", "选修", "全部"], state="readonly", width=8)
        self.phase.set("必修")
        self.phase.pack(side="left", padx=(0, 12))
        ttk.Label(bar, text="最长运行（小时）：").pack(side="left")
        self.hours = ttk.Spinbox(bar, from_=1, to=48, width=6)
        self.hours.set(20)
        self.hours.pack(side="left", padx=(0, 16))
        self.btn_start = ttk.Button(bar, text="▶ 开始刷课", command=self.on_start)
        self.btn_start.pack(side="left", padx=4)
        self.btn_stop = ttk.Button(bar, text="■ 停止", command=self.on_stop, state="disabled")
        self.btn_stop.pack(side="left", padx=4)

        bar2 = ttk.Frame(t1)
        bar2.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Label(bar2, text="起始章节：").pack(side="left")
        self.start_choice = ttk.Combobox(bar2, values=["从第一个未完成章节开始"], state="readonly", width=42)
        self.start_choice.set("从第一个未完成章节开始")
        self.start_choice.pack(side="left", padx=(0, 8))
        ttk.Button(bar2, text="刷新章节列表", command=self.refresh_chapters).pack(side="left")

        stat = ttk.LabelFrame(t1, text="运行状态")
        stat.pack(fill="x", padx=8, pady=(0, 8))
        self.lb_proc = ttk.Label(stat, text="进程：未运行")
        self.lb_proc.pack(anchor="w", padx=10, pady=2)
        self.lb_prog = ttk.Label(stat, text="已完成章节：-")
        self.lb_prog.pack(anchor="w", padx=10, pady=2)
        self.lb_cur = ttk.Label(stat, text="当前：-")
        self.lb_cur.pack(anchor="w", padx=10, pady=2)

        ttk.Label(t1, text="最近日志：").pack(anchor="w", padx=10)
        self.logview = scrolledtext.ScrolledText(t1, height=16, state="disabled", font=("Consolas", 9))
        self.logview.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        # Tab2 登录 / 课程
        t2 = ttk.Frame(nb)
        nb.add(t2, text=" 登录与课程 ")
        ttk.Label(t2, text="第一次使用按顺序做这三步：", font=("", 10, "bold")).pack(anchor="w", padx=12, pady=(12, 4))
        ttk.Label(t2, text="1) 启动专用浏览器 → 在窗口里用手机「学习通 App」扫码登录\n"
                          "2) 点「检查登录」确认 OK\n"
                          "3) 换课程时先点「抓取课程章节」，再回「刷课」页开始",
                  justify="left").pack(anchor="w", padx=12)
        row = ttk.Frame(t2)
        row.pack(fill="x", padx=12, pady=14)
        self.btn_browser = ttk.Button(row, text="① 启动专用浏览器", command=self.on_browser)
        self.btn_browser.pack(side="left", padx=(0, 10))
        self.btn_login = ttk.Button(row, text="④ 检查登录", command=self.on_check_login)
        self.btn_login.pack(side="left", padx=(0, 10))
        self.btn_init = ttk.Button(row, text="③ 抓取课程章节", command=self.on_init_course)
        self.btn_init.pack(side="left", padx=(0, 10))
        self.btn_read = ttk.Button(row, text="② 读取课程参数", command=self.on_read_course)
        self.btn_read.pack(side="left")
        self.lb_login = ttk.Label(t2, text="登录状态：未知", font=("", 10))
        self.lb_login.pack(anchor="w", padx=12, pady=6)
        self.t2out = scrolledtext.ScrolledText(t2, height=14, state="disabled", font=("Consolas", 9))
        self.t2out.pack(fill="both", expand=True, padx=12, pady=(4, 12))

        # Tab3 设置
        t3 = ttk.Frame(nb)
        nb.add(t3, text=" 设置 ")
        self.vars = {}
        fields = [
            ("workdir", "工作目录"),
            ("edgePath", "Edge 路径"),
            ("cdpPort", "调试端口"),
            ("moocHost", "mooc 主机（如 mooc1.chaoxing.com）"),
            ("courseId", "课程ID"),
            ("clazzid", "班级ID"),
            ("enc", "enc"),
            ("cpi", "cpi"),
            ("checkChapterId", "任一可打开章节的 chapterId"),
            ("courseHomeUrl", "课程主页 URL"),
            ("llmBase", "LLM 接口"),
            ("llmModel", "LLM 模型"),
            ("llmKey", "LLM Key"),
        ]
        for i, (k, label) in enumerate(fields):
            ttk.Label(t3, text=label + "：").grid(row=i, column=0, sticky="e", padx=8, pady=3)
            v = tk.StringVar(value=str(self.cfg.get(k, "")))
            self.vars[k] = v
            ent = ttk.Entry(t3, textvariable=v, width=72,
                            show="\u2022" if k == "llmKey" else "")
            ent.grid(row=i, column=1, sticky="we", padx=8, pady=3)
            if k in ("workdir", "edgePath"):
                ttk.Button(t3, text="浏览…", width=7,
                           command=lambda kk=k: self._pick_path(kk)).grid(row=i, column=2, padx=4)
        t3.columnconfigure(1, weight=1)
        srow = ttk.Frame(t3)
        srow.grid(row=len(fields), column=0, columnspan=3, sticky="w", padx=8, pady=12)
        ttk.Button(srow, text="保存设置", command=self.on_save).pack(side="left", padx=(0, 10))
        ttk.Button(srow, text="打开工作目录", command=self.on_open_workdir).pack(side="left", padx=(0, 10))
        ttk.Button(srow, text="打开日志", command=self.on_open_log).pack(side="left")

        # Tab4 完整日志
        t4 = ttk.Frame(nb)
        nb.add(t4, text=" 完整日志 ")
        top = ttk.Frame(t4)
        top.pack(fill="x", padx=8, pady=6)
        self.auto_refresh = tk.BooleanVar(value=True)
        ttk.Checkbutton(top, text="自动刷新", variable=self.auto_refresh).pack(side="left")
        ttk.Button(top, text="刷新", command=self.refresh_full_log).pack(side="left", padx=8)
        self.full_log = scrolledtext.ScrolledText(t4, state="disabled", font=("Consolas", 9))
        self.full_log.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        # 状态栏
        self.status = tk.StringVar(value="v" + APP_VERSION + " 就绪")
        ttk.Label(root, textvariable=self.status, relief="sunken", anchor="w").pack(fill="x", side="bottom")

    # ---- helpers
    def _pick_path(self, key):
        from tkinter import filedialog
        if key == "workdir":
            p = filedialog.askdirectory(initialdir=self.vars[key].get() or os.path.expanduser("~"))
        else:
            p = filedialog.askopenfilename(filetypes=[("可执行文件", "*.exe"), ("所有文件", "*.*")])
        if p:
            self.vars[key].set(p)

    def _cfg_from_ui(self):
        cfg = dict(self.cfg)
        for k, v in self.vars.items():
            cfg[k] = v.get().strip()
        try:
            cfg["cdpPort"] = int(cfg["cdpPort"] or 9222)
        except Exception:
            cfg["cdpPort"] = 9222
        return cfg

    def on_save(self):
        self.cfg = self._cfg_from_ui()
        save_config(self.cfg)
        self.status.set("设置已保存：" + CONFIG_PATH)

    def on_open_workdir(self):
        wd = self.vars["workdir"].get().strip()
        os.makedirs(wd, exist_ok=True)
        os.startfile(wd)

    def on_open_log(self):
        p = os.path.join(self.vars["workdir"].get().strip(), "run.log")
        if os.path.exists(p):
            os.startfile(p)
        else:
            messagebox.showinfo("提示", "还没有日志文件")

    def _emit(self, text):
        self.msgq.put(text)

    def _set_out(self, widget, text, append=True):
        widget.configure(state="normal")
        if not append:
            widget.delete("1.0", "end")
        widget.insert("end", text + "\n")
        widget.see("end")
        widget.configure(state="disabled")

    # ---- 操作
    def on_browser(self):
        self.cfg = self._cfg_from_ui()
        save_config(self.cfg)
        self.status.set("正在启动专用浏览器…")

        def work():
            ok, msg = launch_browser(self.cfg)
            self._emit(("t2", msg))
            self._emit(("status", msg.split("\n")[0]))
        threading.Thread(target=work, daemon=True).start()

    def on_check_login(self):
        self.cfg = self._cfg_from_ui()
        save_config(self.cfg)
        self.lb_login.configure(text="登录状态：检查中…")
        self.status.set("正在检查登录…")

        def work():
            try:
                p = subprocess.run(self_base_cmd() + ["--check-login"], env=script_env(self.cfg),
                                   capture_output=True, text=True, timeout=120)
                out = (p.stdout or "") + (p.stderr or "")
                if "OK_ENC_INVALID" in out:
                    self._emit(("login", "登录状态：✅ 已登录（⚠ 但课程 enc 无效 → 请打开你的课程页后点「④ 读取课程参数」）"))
                elif "OK|" in out:
                    self._emit(("login", "登录状态：✅ 已登录"))
                elif "NEED_LOGIN" in out:
                    self._emit(("login", "登录状态：❌ 未登录（请在专用浏览器里扫码）"))
                else:
                    self._emit(("login", "登录状态：⚠ 检查失败，看下方输出"))
                self._emit(("t2", out.strip()[-1200:]))
            except Exception as e:
                self._emit(("login", f"登录状态：检查出错 {e}"))
        threading.Thread(target=work, daemon=True).start()

    def on_read_course(self):
        """从浏览器当前页面读取 courseId/clazzid/enc/cpi，填进设置（换电脑/换账号必用）。"""
        self.cfg = self._cfg_from_ui()
        save_config(self.cfg)
        self.status.set("正在读取浏览器里的课程参数…")

        def work():
            try:
                env = script_env(self.cfg)
                p = subprocess.run(self_base_cmd() + ["--read-course"], env=env,
                                   capture_output=True, text=True, timeout=60)
                out = ((p.stdout or "") + (p.stderr or "")).strip()
                line = [x for x in out.splitlines() if x.startswith("URL|")]
                if not line:
                    self._emit(("t2", "读取失败：没有拿到页面地址。\n" + out[-500:]))
                    self._emit(("status", "读取课程参数失败"))
                    return
                url = line[0][4:].strip()
                import urllib.parse
                qs = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
                need = ["courseId", "clazzid", "enc"]
                if not all(qs.get(k) for k in need):
                    self._emit(("t2", "当前页面不是课程页：请在专用浏览器里打开课程（进入学习）后，再点这个按钮。\n当前地址：" + url[:120]))
                    self._emit(("status", "当前页不是课程页"))
                    return
                self.root.after(0, lambda: self._apply_course_params(url, qs))
            except Exception as e:
                self._emit(("t2", f"读取出错：{e}"))
        threading.Thread(target=work, daemon=True).start()

    def _apply_course_params(self, url, qs):
        import urllib.parse
        host = urllib.parse.urlsplit(url).netloc or "mooc1-3.chaoxing.com"
        self.vars["courseId"].set(qs.get("courseId", ""))
        self.vars["clazzid"].set(qs.get("clazzid", ""))
        self.vars["enc"].set(qs.get("enc", ""))
        self.vars["cpi"].set(qs.get("cpi", ""))
        if qs.get("chapterId"):
            self.vars["checkChapterId"].set(qs.get("chapterId"))
        if host:
            self.vars["moocHost"].set(host)
        # 抓章节只需要一个「能打开且带有效 enc 的页面」：
        # 如果当前就是章节页(studentstudy)，直接用它；但新版章节页没有目录树，规范成旧版 /mooc-ans 地址
        if qs.get("chapterId") and "studentstudy" in url:
            home = url
            if "/mooc-ans/" not in home:
                home = re.sub(r"^(https?://[^/]+)/mycourse/studentstudy",
                              r"\1/mooc-ans/mycourse/studentstudy", home)
            if qs.get("enc"):
                if "enc=" not in home:
                    home += ("&" if "?" in home else "?") + "enc=" + qs["enc"]
        else:
            scheme = "https"
            home = (f"{scheme}://{host}/mycourse/studentcourse?courseId={qs.get('courseId','')}"
                    f"&cpi={qs.get('cpi','')}&clazzid={qs.get('clazzid','')}&enc={qs.get('enc','')}")
        self.vars["courseHomeUrl"].set(home)
        self.cfg = self._cfg_from_ui()
        save_config(self.cfg)
        msg = ("已读取课程参数：\n"
               f"courseId={qs.get('courseId','')}\nclazzid={qs.get('clazzid','')}\n"
               f"enc={qs.get('enc','')[:24]}…\ncpi={qs.get('cpi','')}\n"
               "下一步：点「③ 抓取课程章节」，再回「刷课」页开始。")
        self._emit(("t2", msg))
        self._emit(("status", "课程参数已更新，正在自动抓取章节…"))
        self.root.after(300, self.on_init_course)

    def on_init_course(self):
        self.cfg = self._cfg_from_ui()
        save_config(self.cfg)
        self.status.set("正在抓取课程章节…")

        def work():
            try:
                os.makedirs(self.cfg["workdir"], exist_ok=True)
                p = subprocess.run(self_base_cmd() + ["--init-course"], env=script_env(self.cfg),
                                   capture_output=True, text=True, timeout=180)
                out = ((p.stdout or "") + (p.stderr or "")).strip()
                self._emit(("t2", out[-1500:]))
                if "OK " in out:
                    self.root.after(200, self.refresh_chapters)
                    self._emit(("status", "章节抓取完成，已刷新起始章节列表"))
                else:
                    self._emit(("status", "章节抓取失败"))
            except Exception as e:
                self._emit(("t2", f"出错：{e}"))
        threading.Thread(target=work, daemon=True).start()

    def on_start(self):
        self.cfg = self._cfg_from_ui()
        save_config(self.cfg)
        wd = self.cfg["workdir"]
        os.makedirs(wd, exist_ok=True)
        ch_path = os.path.join(wd, "chapters_raw.json")
        ch_list = None
        if os.path.exists(ch_path):
            try:
                with open(ch_path, encoding="utf-8") as f:
                    ch_list = json.load(f)
            except Exception:
                ch_list = None
        if not ch_list:
            if not messagebox.askyesno(
                    "没有章节数据",
                    "工作目录里还没有可用的章节数据（chapters_raw.json 不存在或为空）。\n"
                    "先启动浏览器登录，然后点「③ 抓取课程章节」。\n\n现在就去抓取吗？"):
                return
            self.on_init_course()
            return
        if not (self.cfg.get("enc") or "").strip():
            messagebox.showwarning("缺少课程参数", "enc 等课程参数为空。\n请先登录，在「登录与课程」页点「④ 读取课程参数」。")
            return
        if not cdp_up(self.cfg["cdpPort"]):
            messagebox.showwarning("浏览器未就绪", "专用浏览器没在运行，请先到「登录与课程」页启动。")
            return
        phase_map = {"必修": "required", "选修": "elective", "全部": "both"}
        phase = phase_map.get(self.phase.get(), "required")
        try:
            hours = float(self.hours.get())
        except Exception:
            hours = 20.0
        env = script_env(self.cfg)
        # 清空旧日志，便于阅读
        try:
            open(os.path.join(wd, "run.log"), "w", encoding="utf-8").close()
        except Exception:
            pass
        start_text = ""
        try:
            sel = self.start_choice.get().strip()
        except Exception:
            sel = ""
        if sel and not sel.startswith("从第一个"):
            start_text = sel
        try:
            cmd = self_base_cmd() + ["--run-watch", phase, str(hours)]
            if start_text:
                cmd += ["--start-text", start_text]
            self.proc = subprocess.Popen(cmd,
                                         env=env, cwd=wd,
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception as e:
            messagebox.showerror("启动失败", str(e))
            return
        self.btn_start.configure(state="disabled")
        self.btn_stop.configure(state="normal")
        self.status.set(f"刷课已启动（pid {self.proc.pid}）")
        self.nb.select(0)

    def on_stop(self):
        proc = self.proc
        if proc is None or proc.poll() is not None:
            self.status.set("当前没有在运行的刷课进程")
            return
        pid = proc.pid
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, text=True, timeout=20)
        except Exception as e:
            self.status.set(f"停止命令执行失败：{e}")
        for _ in range(20):
            if proc.poll() is not None:
                break
            time.sleep(0.25)
        if proc.poll() is None:
            self.status.set(f"⚠ 进程 {pid} 仍未退出，请手动结束")
            messagebox.showwarning("停止失败", f"进程 {pid} 没有退出，请在任务管理器里结束，或重试。")
            return
        self.btn_start.configure(state="normal")
        self.btn_stop.configure(state="disabled")
        self.status.set("已停止（进程已退出）")

    # ---- 定时刷新
    def _tick_status(self):
        try:
            wd = self.vars["workdir"].get().strip() or self.cfg["workdir"]
            alive = self.proc is not None and self.proc.poll() is None
            if alive:
                self.lb_proc.configure(text="进程：运行中（pid %s）" % self.proc.pid)
            else:
                self.lb_proc.configure(text="进程：未运行")
            st = read_state(wd)
            req = len(st.get("required_done") or [])
            ele = len(st.get("elective_done") or [])
            fail = len(st.get("failed") or [])
            pend = len(st.get("pending_verify") or [])
            self.lb_prog.configure(
                text=f"已完成章节：必修 {req} / 选修 {ele} / 未确认 {pend} / 失败 {fail}")
            tail = tail_log(wd, 200)
            lines = [x for x in tail.splitlines() if x.strip()]
            cur = ""
            for line in reversed(lines):
                if "开始：" in line or "探测：" in line or "完成：" in line:
                    cur = line
                    break
            self.lb_cur.configure(text="当前：" + (cur[:90] if cur else "-"))
            if not alive and self.proc is not None:
                self.btn_start.configure(state="normal")
                self.btn_stop.configure(state="disabled")
            self._set_out(self.logview, "\n".join(lines[-18:]), append=False)
        except Exception:
            pass
        self.root.after(2000, self._tick_status)

    def _tick_msgq(self):
        try:
            while True:
                kind, text = self.msgq.get_nowait()
                if kind == "t2":
                    self._set_out(self.t2out, text)
                elif kind == "login":
                    self.lb_login.configure(text=text)
                elif kind == "status":
                    self.status.set(text)
        except queue.Empty:
            pass
        self.root.after(200, self._tick_msgq)

    def refresh_full_log(self):
        wd = self.vars["workdir"].get().strip() or self.cfg["workdir"]
        text = ""
        try:
            with open(os.path.join(wd, "run.log"), encoding="utf-8") as f:
                text = f.read()
        except Exception:
            text = "（还没有日志）"
        self._set_out(self.full_log, text[-20000:], append=False)


def main():
    if child_mode():
        return
    os.makedirs(CONFIG_DIR, exist_ok=True)
    root = tk.Tk()
    try:
        ttk.Style().theme_use("vista")
    except Exception:
        pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
