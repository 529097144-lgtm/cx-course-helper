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
import argparse
import base64
import ctypes
import ctypes.wintypes as wt
import json
import os
import queue
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from urllib.parse import urlencode

import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext

import llm
from chapter_catalog import completed_ids, course_file, course_key, course_url_parts, load_catalog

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
    "reviewOnAnswerError": False,
}


# ---------------------------------------------------------------- 密钥加密（Windows DPAPI）

class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data):
    buf = ctypes.create_string_buffer(data, len(data))
    return _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def dpapi_encrypt(text):
    """用当前 Windows 用户的 DPAPI 加密。"""
    if not text:
        return ""
    try:
        data = text.encode("utf-8")
        bin_blob, _keep = _blob(data)
        out = _DATA_BLOB()
        if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(bin_blob), None, None, None, None, 0x1, ctypes.byref(out)):
            raise OSError("Windows DPAPI 加密失败")
        try:
            enc = ctypes.string_at(out.pbData, out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(out.pbData)
        return "dpapi:" + base64.b64encode(enc).decode()
    except Exception as exc:
        raise OSError("无法加密 API Key，设置未保存") from exc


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
    out["llmKey"] = dpapi_encrypt(str(cfg.get("llmKey") or "")) if sys.platform == "win32" else ""
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, CONFIG_PATH)


def config_course_key(cfg):
    return course_key(cfg.get("moocHost"), cfg.get("courseId"), cfg.get("clazzid"))


def script_env(cfg, include_llm=False):
    env = dict(os.environ)
    env.update({
        "DSH_CX_WORKDIR": cfg["workdir"],
        "DSH_CX_CDP_PORT": str(cfg["cdpPort"]),
        "DSH_CX_OCR": os.path.join(RES_DIR, "ocr.ps1"),
        "DSH_CX_COURSE_ID": str(cfg.get("courseId") or ""),
        "DSH_CX_CLAZZID": str(cfg.get("clazzid") or ""),
        "DSH_CX_ENC": str(cfg.get("enc") or ""),
        "DSH_CX_CPI": str(cfg.get("cpi") or ""),
        "DSH_CX_MOOC_HOST": cfg.get("moocHost") or DEFAULTS["moocHost"],
        "DSH_CX_COURSE_HOME": cfg.get("courseHomeUrl") or "",
        "DSH_CX_CHECK_URL": (
            f"https://{cfg.get('moocHost') or DEFAULTS['moocHost']}/mooc-ans/mycourse/studentstudy?"
            + urlencode({"chapterId": cfg.get("checkChapterId") or "",
                         **{k: cfg.get(k) or "" for k in ("courseId", "clazzid", "enc")}})
        ) if config_course_key(cfg) else "",
        "PYTHONIOENCODING": "utf-8",
    })
    if include_llm:
        env["DSH_CX_REVIEW_ON_ANSWER_ERROR"] = "1" if cfg.get("reviewOnAnswerError") is True else "0"
    else:
        env.pop("DSH_CX_REVIEW_ON_ANSWER_ERROR", None)
    for config_name, env_name in (("llmKey", "DSH_CX_LLM_KEY"), ("llmBase", "DSH_CX_LLM_BASE"),
                                  ("llmModel", "DSH_CX_LLM_MODEL")):
        if include_llm:
            env[env_name] = cfg.get(config_name) or DEFAULTS[config_name]
        else:
            env.pop(env_name, None)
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
        "--remote-debugging-address=127.0.0.1",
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


def read_state(workdir, key):
    if not key:
        return {}
    try:
        with open(course_file(workdir, key, "state.json"), encoding="utf-8") as f:
            state = json.load(f)
            return state if isinstance(state, dict) else {}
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
    if not args or args[0] not in ("--run-watch", "--check-login", "--read-course", "--init-course"):
        return False
    # Windows 独立打包程序可能忽略 PYTHONIOENCODING。界面统一按 UTF-8 读取管道。
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    mode = args[0]
    try:
        if mode == "--run-watch":
            parser = argparse.ArgumentParser(prog="--run-watch")
            parser.add_argument("phase", nargs="?", default="required", choices=("required", "elective", "both"))
            parser.add_argument("hours", nargs="?", type=float, default=20.0)
            parser.add_argument("--start-text", default="")
            parser.add_argument("--chapter-ids", type=lambda value: value.split(","))
            options = parser.parse_args(args[1:])
            import watch_core
            watch_core.run(phase=options.phase, max_hours=options.hours, start_text=options.start_text,
                           chapter_ids=options.chapter_ids)
            return True
        if mode == "--check-login":
            import check_login_state
            code = check_login_state.main()
            print("RESULT_CODE", code)
            return True
        if mode == "--read-course":
            import cdp
            pages = [t for t in cdp.list_targets()
                     if t.get("type") == "page" and course_url_parts(t.get("url"))]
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
        self.proc = None
        self.msgq = queue.Queue()
        self.selected_chapters = ()
        self.selection_scope = None
        self.scraping = False
        self._build()
        self.refresh_chapters()
        self._tick_status()
        self._tick_msgq()

    def refresh_chapters(self):
        """把工作目录里的章节列表填进「起始章节」下拉。"""
        cfg = self._cfg_from_ui()
        wd, key = cfg["workdir"], config_course_key(cfg)
        chapters = load_catalog(wd, key)
        done = completed_ids(read_state(wd, key))
        items = ["从第一个未完成章节开始"]
        items.extend(str(c.get("text") or "")[:40] for c in chapters if c["chapterId"] not in done)
        if self.selection_scope and (self.selection_scope != (wd, key)
                                     or set(self.selected_chapters).difference(c["chapterId"] for c in chapters)):
            self.selection_text.set("请重新选择")
        elif self.selected_chapters:
            self.selection_text.set(f"已选 {len(self.selected_chapters)} 节")
        self.start_choice.configure(values=items)
        if self.start_choice.get() not in items:
            self.start_choice.current(0)
        self.status.set(f"当前课程已抓取 {len(chapters)} 节")

    def clear_selection(self):
        self.selected_chapters = ()
        self.selection_scope = None
        self.selection_text.set("")
        self.selection_clear.configure(state="disabled")
        self.phase.configure(state="readonly")
        self.start_choice.configure(state="readonly")

    def on_select_chapters(self):
        cfg = self._cfg_from_ui()
        wd, key = cfg["workdir"], config_course_key(cfg)
        chapters = load_catalog(wd, key)
        if not chapters:
            messagebox.showinfo("没有章节", "请先在「登录与课程」页抓取当前课程的章节。", parent=self.root)
            return
        dlg = tk.Toplevel(self.root)
        dlg.title("单独选择章节")
        dlg.geometry("680x510")
        dlg.transient(self.root)
        ttk.Label(dlg, text="点击任意一节或几节课。确认后按课程目录顺序运行。").pack(anchor="w", padx=12, pady=10)
        body = ttk.Frame(dlg)
        body.pack(fill="both", expand=True, padx=12)
        listing = tk.Listbox(body, selectmode="multiple", exportselection=False)
        scroll = ttk.Scrollbar(body, orient="vertical", command=listing.yview)
        listing.configure(yscrollcommand=scroll.set)
        listing.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        previous = set(self.selected_chapters) if self.selection_scope == (wd, key) else set()
        done = completed_ids(read_state(wd, key))
        for index, chapter in enumerate(chapters):
            cid = chapter["chapterId"]
            status = "  已完成" if cid in done else ""
            listing.insert("end", f"{chapter.get('text') or '未命名章节'}  [{cid}]{status}")
            if cid in previous:
                listing.selection_set(index)
        actions = ttk.Frame(dlg)
        actions.pack(fill="x", padx=12, pady=10)
        count = tk.StringVar(value=f"已选 {len(listing.curselection())} 节")
        ttk.Label(actions, textvariable=count).pack(side="left")

        def apply():
            self.selected_chapters = tuple(chapters[i]["chapterId"] for i in listing.curselection())
            self.selection_scope = (wd, key)
            self.selection_text.set(f"已选 {len(self.selected_chapters)} 节")
            self.selection_clear.configure(state="normal")
            self.phase.configure(state="disabled")
            self.start_choice.configure(state="disabled")
            dlg.destroy()

        confirm = ttk.Button(actions, text="确认选择", command=apply,
                             state="normal" if listing.curselection() else "disabled")
        confirm.pack(side="right")
        ttk.Button(actions, text="取消", command=dlg.destroy).pack(side="right", padx=8)

        def update_selection(_event):
            total = len(listing.curselection())
            count.set(f"已选 {total} 节")
            confirm.configure(state="normal" if total else "disabled")

        listing.bind("<<ListboxSelect>>", update_selection)
        dlg.bind("<Escape>", lambda _event: dlg.destroy())
        dlg.grab_set()
        listing.focus_set()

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
        ttk.Button(bar2, text="单独选择", command=self.on_select_chapters).pack(side="left", padx=8)
        self.selection_text = tk.StringVar()
        ttk.Label(bar2, textvariable=self.selection_text).pack(side="left")
        self.selection_clear = ttk.Button(bar2, text="清除选择", command=self.clear_selection, state="disabled")
        self.selection_clear.pack(side="left", padx=8)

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
        ttk.Label(t2, text="在专用浏览器中扫码登录并打开课程章节页，然后读取课程参数。\n"
                          "应用会自动抓取章节；需要更新目录时可再次点「抓取课程章节」。",
                  justify="left").pack(anchor="w", padx=12)
        row = ttk.Frame(t2)
        row.pack(fill="x", padx=12, pady=14)
        self.btn_browser = ttk.Button(row, text="① 启动专用浏览器", command=self.on_browser)
        self.btn_browser.pack(side="left", padx=(0, 10))
        self.btn_read = ttk.Button(row, text="② 读取课程参数", command=self.on_read_course)
        self.btn_read.pack(side="left", padx=(0, 10))
        self.btn_init = ttk.Button(row, text="③ 抓取课程章节", command=self.on_init_course)
        self.btn_init.pack(side="left", padx=(0, 10))
        self.btn_login = ttk.Button(row, text="④ 检查登录", command=self.on_check_login)
        self.btn_login.pack(side="left")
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
        ]
        for i, (k, label) in enumerate(fields):
            ttk.Label(t3, text=label + "：").grid(row=i, column=0, sticky="e", padx=8, pady=3)
            v = tk.StringVar(value=str(self.cfg.get(k, "")))
            self.vars[k] = v
            ent = ttk.Entry(t3, textvariable=v, width=72,
                            show="\u2022" if k == "enc" else "")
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

        api = ttk.Frame(nb)
        nb.add(api, text=" API 设置 ")
        self.api_vars = {}
        for i, (key, label) in enumerate((("llmBase", "API 地址"), ("llmModel", "模型"),
                                          ("llmKey", "API Key"))):
            ttk.Label(api, text=label).grid(row=i, column=0, sticky="e", padx=12, pady=(10, 0))
            var = tk.StringVar(value=self.cfg[key])
            self.api_vars[key] = var
            ttk.Entry(api, textvariable=var, show="\u2022" if key == "llmKey" else "").grid(
                row=i, column=1, sticky="ew", padx=(0, 12), pady=(10, 0))
        api.columnconfigure(1, weight=1)
        note = "AI 答题会将题干和选项发送给所配置的模型服务。"
        if sys.platform != "win32":
            note += " API Key 仅在本次运行期间保留。"
        ttk.Label(api, text=note, wraplength=700).grid(
            row=3, column=1, sticky="w", padx=(0, 12), pady=(10, 0))
        self.review_on_answer_error = tk.BooleanVar(value=self.cfg.get("reviewOnAnswerError") is True)
        ttk.Checkbutton(api, text="答题异常时人工核对", variable=self.review_on_answer_error).grid(
            row=4, column=1, sticky="w", pady=(10, 0))
        ttk.Label(api, text="默认自动重试。勾选后，答题异常时停止本轮并保留当前页面。").grid(
            row=5, column=1, sticky="w", pady=(4, 0))
        api_actions = ttk.Frame(api)
        api_actions.grid(row=6, column=1, sticky="w", pady=12)
        ttk.Button(api_actions, text="保存 API 设置", command=self.on_save_api).pack(side="left")
        self.api_test = ttk.Button(api_actions, text="测试连接", command=self.on_test_api)
        self.api_test.pack(side="left", padx=8)
        self.api_status = tk.StringVar()
        ttk.Label(api, textvariable=self.api_status, wraplength=700).grid(row=7, column=1, sticky="w")

        # 完整日志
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
        cfg["workdir"] = os.path.abspath(os.path.expanduser(cfg["workdir"] or DEFAULTS["workdir"]))
        try:
            cfg["cdpPort"] = int(cfg["cdpPort"] or 9222)
        except Exception:
            cfg["cdpPort"] = 9222
        return cfg

    def _commit_config(self, cfg):
        try:
            save_config(cfg)
        except OSError as exc:
            messagebox.showerror("保存设置失败", str(exc), parent=self.root)
            return False
        self.cfg = cfg
        return True

    def on_save(self):
        if self._commit_config(self._cfg_from_ui()):
            self.refresh_chapters()
            self.status.set("设置已保存")

    def _api_config(self):
        cfg = {key: var.get().strip() or DEFAULTS[key] for key, var in self.api_vars.items()}
        llm.completion_url(cfg["llmBase"])
        return cfg

    def on_save_api(self):
        try:
            cfg = self._api_config()
        except llm.LLMError as exc:
            self.api_status.set(str(exc))
            return
        if self._commit_config({**self.cfg, **cfg, "reviewOnAnswerError": self.review_on_answer_error.get()}):
            self.api_status.set("API 设置已保存")

    def on_test_api(self):
        try:
            cfg = self._api_config()
        except llm.LLMError as exc:
            self.api_status.set(str(exc))
            return
        self.api_test.configure(state="disabled")
        self.api_status.set("正在测试模型连接…")

        def work():
            try:
                llm.chat([{"role": "user", "content": "请只回复 OK。"}],
                         base=cfg["llmBase"], model=cfg["llmModel"], key=cfg["llmKey"],
                         timeout=15, max_tokens=64)
                self._emit(("api", "连接成功，模型已返回响应"))
            except Exception as exc:
                self._emit(("api", str(exc) if isinstance(exc, llm.LLMError) else "连接测试失败"))

        threading.Thread(target=work, daemon=True).start()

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
        cfg = self._cfg_from_ui()
        if not self._commit_config(cfg):
            return
        self.status.set("正在启动专用浏览器…")

        def work():
            ok, msg = launch_browser(cfg)
            self._emit(("t2", msg))
            self._emit(("status", msg.split("\n")[0]))
        threading.Thread(target=work, daemon=True).start()

    def on_check_login(self):
        if self.scraping or (self.proc is not None and self.proc.poll() is None):
            self.status.set("请等待当前任务结束后再检查登录")
            return
        cfg = self._cfg_from_ui()
        if not self._commit_config(cfg):
            return
        self.lb_login.configure(text="登录状态：检查中…")
        self.status.set("正在检查登录…")

        def work():
            try:
                p = subprocess.run(self_base_cmd() + ["--check-login"], env=script_env(cfg),
                                   capture_output=True, encoding="utf-8", errors="replace", timeout=120)
                out = (p.stdout or "") + (p.stderr or "")
                if "OK_ENC_INVALID" in out:
                    self._emit(("login", "登录状态：✅ 已登录（⚠ 但课程 enc 无效 → 请打开你的课程页后点「② 读取课程参数」）"))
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
        if self.scraping or (self.proc is not None and self.proc.poll() is None):
            return
        cfg = self._cfg_from_ui()
        if not self._commit_config(cfg):
            return
        self.status.set("正在读取浏览器里的课程参数…")

        def work():
            try:
                env = script_env(cfg)
                p = subprocess.run(self_base_cmd() + ["--read-course"], env=env,
                                   capture_output=True, encoding="utf-8", errors="replace", timeout=60)
                out = ((p.stdout or "") + (p.stderr or "")).strip()
                line = [x for x in out.splitlines() if x.startswith("URL|")]
                if not line:
                    self._emit(("t2", "读取失败：请在专用浏览器中打开课程章节页。"))
                    self._emit(("status", "读取课程参数失败"))
                    return
                url = line[0][4:].strip()
                parts = course_url_parts(url)
                if not parts or not parts[1].get("enc"):
                    self._emit(("t2", "请在专用浏览器中打开含课程参数的章节页。"))
                    self._emit(("status", "当前页不是课程页"))
                    return
                self._emit(("course", parts))
            except Exception as e:
                self._emit(("t2", f"读取出错：{e}"))
        threading.Thread(target=work, daemon=True).start()

    def _apply_course_params(self, host, qs):
        self.vars["courseId"].set(qs.get("courseId", ""))
        self.vars["clazzid"].set(qs.get("clazzid", ""))
        self.vars["enc"].set(qs.get("enc", ""))
        self.vars["cpi"].set(qs.get("cpi", ""))
        self.vars["checkChapterId"].set(qs.get("chapterId", ""))
        self.vars["moocHost"].set(host)
        query = urlencode({key: qs[key] for key in ("courseId", "clazzid", "enc", "cpi") if key in qs})
        self.vars["courseHomeUrl"].set(f"https://{host}/mycourse/studentcourse?{query}")
        self.refresh_chapters()
        self._set_out(self.t2out, f"已读取课程 {qs['courseId']}，班级 {qs['clazzid']}")
        self.on_init_course()

    def on_init_course(self):
        if self.scraping or (self.proc is not None and self.proc.poll() is None):
            self.status.set("请等待当前任务结束后再抓取章节")
            return
        cfg = self._cfg_from_ui()
        if not config_course_key(cfg) or not cfg.get("enc"):
            self.status.set("请先在专用浏览器中打开课程并读取课程参数")
            return
        if not self._commit_config(cfg):
            return
        self.scraping = True
        self.btn_init.configure(state="disabled")
        self.status.set("正在抓取课程章节…")

        def work():
            try:
                p = subprocess.run(self_base_cmd() + ["--init-course"], env=script_env(cfg),
                                   capture_output=True, encoding="utf-8", errors="replace", timeout=180)
                out = ((p.stdout or "") + (p.stderr or "")).strip()
                self._emit(("t2", out[-1500:]))
                self._emit(("scraped", p.returncode == 0
                            and any(line == "RESULT_CODE 0" for line in out.splitlines())))
            except Exception as e:
                self._emit(("t2", f"出错：{e}"))
                self._emit(("scraped", False))
        threading.Thread(target=work, daemon=True).start()

    def on_start(self):
        if self.scraping or (self.proc is not None and self.proc.poll() is None):
            return
        cfg = self._cfg_from_ui()
        wd, key = cfg["workdir"], config_course_key(cfg)
        if not key or not cfg.get("enc"):
            messagebox.showwarning("缺少课程参数", "请在专用浏览器打开课程，再点「② 读取课程参数」。")
            return
        chapters = load_catalog(wd, key)
        if not chapters:
            if not messagebox.askyesno(
                    "没有章节数据",
                    "当前课程还没有可用的章节目录。\n\n现在就去抓取吗？"):
                return
            self.on_init_course()
            return
        if self.selected_chapters and (
                self.selection_scope != (wd, key)
                or set(self.selected_chapters).difference(c["chapterId"] for c in chapters)):
            messagebox.showwarning("需要重新选择", "课程或目录已变更，请重新点「单独选择」。")
            return
        if not cdp_up(cfg["cdpPort"]):
            messagebox.showwarning("浏览器未就绪", "专用浏览器没在运行，请先到「登录与课程」页启动。")
            return
        phase_map = {"必修": "required", "选修": "elective", "全部": "both"}
        phase = phase_map.get(self.phase.get(), "required")
        try:
            hours = float(self.hours.get())
            if not 1 <= hours <= 48:
                raise ValueError
        except Exception:
            messagebox.showwarning("运行时间无效", "请输入 1 到 48 小时之间的数字。")
            return
        if not self._commit_config(cfg):
            return
        env = script_env(cfg, include_llm=True)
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
            if self.selected_chapters:
                cmd += ["--chapter-ids", ",".join(self.selected_chapters)]
            elif start_text:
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
            cfg = self._cfg_from_ui()
            wd = cfg["workdir"]
            alive = self.proc is not None and self.proc.poll() is None
            if alive:
                self.lb_proc.configure(text="进程：运行中（pid %s）" % self.proc.pid)
            else:
                self.lb_proc.configure(text="进程：未运行")
            st = read_state(wd, config_course_key(cfg))
            req = len(st.get("required_done") or [])
            ele = len(st.get("elective_done") or [])
            other = len(st.get("other_done") or [])
            fail = len(st.get("failed") or [])
            pend = len(st.get("pending_verify") or [])
            self.lb_prog.configure(
                text=f"已完成章节：必修 {req} / 选修 {ele} / 其他 {other} / 未确认 {pend} / 失败 {fail}")
            tail = tail_log(wd, 200)
            lines = [x for x in tail.splitlines() if x.strip()]
            cur = ""
            for line in reversed(lines):
                if "开始：" in line or "探测：" in line or "完成：" in line:
                    cur = line
                    break
            self.lb_cur.configure(text="当前：" + (cur[:90] if cur else "-"))
            if not alive and self.proc is not None:
                self.proc = None
                self.btn_start.configure(state="normal")
                self.btn_stop.configure(state="disabled")
                if lines and "等待人工核对" in lines[-1]:
                    self.status.set("等待人工核对，请在专用浏览器中处理")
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
                elif kind == "api":
                    self.api_status.set(text)
                    self.api_test.configure(state="normal")
                elif kind == "course":
                    self._apply_course_params(*text)
                elif kind == "scraped":
                    self.scraping = False
                    self.btn_init.configure(state="normal")
                    if text:
                        self.refresh_chapters()
                    else:
                        self.status.set("章节抓取失败")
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
