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
from functools import partial
import base64
import ctypes
import ctypes.wintypes as wt
import json
import os
import plistlib
import shutil
import queue
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
from uuid import uuid4
from urllib.parse import urlencode

import tkinter as tk
from tkinter import messagebox
from pathlib import Path

import llm
from chapter_catalog import (chapter_kind, chapter_number, completed_ids, course_file, course_key,
                             course_key_from_url, course_url_parts, load_catalog)
from desktop_ui import DesktopView
from edition import EDITION, EDITION_LABEL, CDP_PORT
from workspace_data import COURSE_FIELDS, copy_previous_course, course_records, read_object, remember_course, write_object

APP_VERSION = "2.0.3"


def _load_version():
    source = os.path.dirname(os.path.abspath(__file__))
    for directory in (getattr(sys, "_MEIPASS", source), source):
        try:
            with open(os.path.join(directory, "VERSION"), encoding="utf-8") as f:
                v = f.read().strip()
            if v:
                return v
        except OSError:
            pass
    return APP_VERSION


APP_VERSION = _load_version()

FROZEN = getattr(sys, "frozen", False)
IS_MAC = sys.platform == "darwin"
APP_DIR = os.path.dirname(os.path.abspath(sys.executable)) if FROZEN else os.path.dirname(os.path.abspath(__file__))
RES_DIR = getattr(sys, "_MEIPASS", APP_DIR)
LEGACY_DIR = (os.path.expanduser("~/Library/Application Support/CXHelper") if IS_MAC
              else os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "cx-helper"))
PREVIOUS_DIR = LEGACY_DIR + (" 2" if IS_MAC else "-2")
CONFIG_DIR = PREVIOUS_DIR + (f" {EDITION}" if IS_MAC else f"-{EDITION.lower()}")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")


def default_mac_browser():
    for name in ("Microsoft Edge.app", "Google Chrome.app", "Chromium.app"):
        for folder in ("/Applications", os.path.expanduser("~/Applications")):
            candidate = os.path.join(folder, name)
            if os.path.isdir(candidate):
                return candidate
    return ""


def default_windows_browser():
    for folder in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        if folder:
            browser = Path(folder) / "Microsoft/Edge/Application/msedge.exe"
            if browser.is_file():
                return str(browser)
    return shutil.which("msedge.exe") or r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"


DEFAULTS = {
    "workdir": os.path.join(CONFIG_DIR, "work"),
    "edgePath": default_mac_browser() if IS_MAC else default_windows_browser(),
    "cdpPort": CDP_PORT,
    "moocHost": "mooc1-3.chaoxing.com",
    # 课程参数留空：首次使用请到「设置」页按自己的课程填写
    "courseId": "",
    "courseName": "",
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
    "preferDoubleSpeed": False,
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
            cfg["llmKey"] = "" if IS_MAC else dpapi_decrypt(cfg.get("llmKey") or "")
    except Exception:
        pass
    if IS_MAC and (not cfg["edgePath"] or str(cfg["edgePath"]).lower().endswith(".exe")):
        cfg["edgePath"] = default_mac_browser()
    return cfg


def save_config(cfg, *, previous_key=None):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    out = dict(cfg)
    if IS_MAC:
        out.pop("llmKey", None)
    else:
        out["llmKey"] = dpapi_encrypt(str(cfg.get("llmKey") or "")) if sys.platform == "win32" else ""
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=CONFIG_DIR, delete=False) as f:
            tmp = f.name
            json.dump(out, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        if IS_MAC and previous_key is not None:
            import mac_keychain
            mac_keychain.write_key(cfg["llmKey"])
            try:
                os.replace(tmp, CONFIG_PATH)
            except OSError:
                mac_keychain.write_key(previous_key)
                raise
        else:
            os.replace(tmp, CONFIG_PATH)
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)


def config_course_key(cfg):
    return course_key(cfg.get("moocHost"), cfg.get("courseId"), cfg.get("clazzid"))


def script_env(cfg, include_llm=False):
    env = dict(os.environ)
    env.update({
        "DSH_CX_WORKDIR": cfg["workdir"],
        "DSH_CX_CDP_PORT": str(cfg["cdpPort"]),
        "DSH_CX_OCR": os.path.join(RES_DIR, "mac_ocr.js" if IS_MAC else "ocr.ps1"),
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
    if FROZEN and IS_MAC:
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


# ---------------------------------------------------------------- 运行能力


def self_base_cmd():
    if FROZEN:
        return [sys.executable]
    return [sys.executable, os.path.abspath(__file__)]


def cdp_up(port, timeout=2.5):
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/json/version", timeout=timeout) as response:
            version = json.load(response)
            return isinstance(version, dict) and bool(version.get("webSocketDebuggerUrl"))
    except Exception:
        return False


def launch_browser(cfg):
    """使用独立浏览器配置和本机调试端口启动学习通。"""
    port = cfg["cdpPort"]
    if cdp_up(port, timeout=0.6):
        return True, "专用浏览器已就绪。请在浏览器中打开课程。"
    try:
        executable = cfg["edgePath"]
        profile_name = "edge-profile"
        launch_options = {}
        if IS_MAC:
            executable = mac_browser_executable(executable or default_mac_browser())
            launch_options = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                              "stderr": subprocess.DEVNULL}
        name = os.path.basename(executable).lower()
        if "edge" not in name:
            profile_name = "chrome-profile" if "chrome" in name else "chromium-profile"
        profile = os.path.join(cfg["workdir"], profile_name)
        os.makedirs(profile, exist_ok=True)
        subprocess.Popen([
            executable, f"--user-data-dir={profile}", f"--remote-debugging-port={port}",
            "--remote-debugging-address=127.0.0.1", "--no-first-run",
            "--no-default-browser-check", cfg.get("loginUrl") or DEFAULTS["loginUrl"],
        ], close_fds=True, **launch_options)
    except Exception as e:
        return False, f"启动失败：{e}\n请检查浏览器路径。"
    for _ in range(40):
        time.sleep(0.8)
        if cdp_up(port, 1.0):
            return True, f"浏览器已就绪（调试端口 {port}）。如果窗口停在登录页，请用手机学习通扫码。"
    return False, f"浏览器已启动，但调试端口没通。请检查 {port} 是否被占用。"


def mac_browser_executable(path):
    path = os.path.expanduser(path)
    if path.lower().endswith(".app"):
        contents = os.path.join(path, "Contents")
        with open(os.path.join(contents, "Info.plist"), "rb") as file:
            name = plistlib.load(file).get("CFBundleExecutable")
        if not isinstance(name, str) or not name or os.path.basename(name) != name or name in (".", ".."):
            raise OSError("浏览器应用包缺少有效的可执行文件。")
        path = os.path.join(contents, "MacOS", name)
    if not os.path.isfile(path) or not os.access(path, os.X_OK):
        raise OSError("请在「设置」中选择 Microsoft Edge、Google Chrome 或 Chromium。")
    return path


def open_local_path(path):
    if IS_MAC:
        subprocess.Popen(["/usr/bin/open", path])
    else:
        os.startfile(path)


def stop_mac_watch(proc):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=2.5)
            return
        except subprocess.TimeoutExpired:
            pass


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
        with open(os.path.join(workdir, "run.log"), "rb") as f:
            start = max(0, f.seek(0, os.SEEK_END) - 131072)
            f.seek(start)
            if start:
                f.readline()
            lines = f.read().decode("utf-8", errors="replace").splitlines()
        return "\n".join(lines[-n:])
    except Exception:
        return "（还没有日志）"


# ---------------------------------------------------------------- 子进程模式（打包后复用同一个 exe）


def current_course_tab(cdp):
    fallback = None
    for target in cdp.list_targets():
        parts = course_url_parts(target.get("url"))
        if target.get("type") != "page" or not parts or not parts[1].get("enc"):
            continue
        page = None
        try:
            page = cdp.Page(target=target)
            current = page.eval("""(() => {
                const el = document.querySelector('#courseName, .courseName, .course-name');
                return {url: location.href, title: (el && el.innerText) || document.title || '',
                        visible: document.visibilityState === 'visible'};
            })()""", timeout=5)
            parts = course_url_parts(current.get("url")) if isinstance(current, dict) else None
            if not parts or not parts[1].get("enc"):
                continue
            if current.get("visible"):
                return current
            fallback = fallback or current
        except Exception:
            continue
        finally:
            if page:
                page.close()
    return fallback


def open_saved_course(cdp, url):
    key = course_key_from_url(url)
    if not key:
        return False
    pages = [page for page in cdp.list_targets() if page.get("type") == "page"]
    if not pages:
        return False
    existing = next((page for page in pages if course_key_from_url(page.get("url")) == key), None)
    page = cdp.Page(target=existing or pages[0])
    try:
        if existing:
            result = page.send("Page.bringToFront")
            return not result.get("error")
        result = page.send("Target.createTarget", {"url": url})
        return bool(result.get("result", {}).get("targetId"))
    finally:
        page.close()


def child_mode():
    args = sys.argv[1:]
    if not args or args[0] not in ("--run-watch", "--check-login", "--read-course", "--init-course", "--open-course", "--sync-progress"):
        return False
    # Windows 独立打包程序可能忽略 PYTHONIOENCODING。界面统一按 UTF-8 读取管道。
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    mode = args[0]
    report = None
    try:
        if mode == "--run-watch":
            parser = argparse.ArgumentParser(prog="--run-watch")
            parser.add_argument("phase", nargs="?", default="required", choices=("required", "elective", "both"))
            parser.add_argument("hours", nargs="?", type=float, default=20.0)
            parser.add_argument("--start-text", default="")
            parser.add_argument("--chapter-ids", type=lambda value: value.split(","))
            options = parser.parse_args(args[1:])
            import watch_core
            run_path = os.environ.get("CXHELPER_RUN_STATUS")
            report = partial(write_object, run_path) if run_path else None
            watch_core.run(phase=options.phase, max_hours=options.hours, start_text=options.start_text,
                           chapter_ids=options.chapter_ids, progress_fn=report)
            return True
        if mode == "--check-login":
            import check_login_state
            code = check_login_state.main()
            print("RESULT_CODE", code)
            return True
        if mode == "--read-course":
            import cdp
            selected = current_course_tab(cdp)
            if not selected:
                print("NO_PAGE")
                return True
            print("URL|" + selected["url"])
            title = selected.get("title")
            if title:
                print("TITLE|" + " ".join(str(title).split())[:100])
            return True
        if mode == "--open-course":
            import cdp
            print("OPENED" if open_saved_course(cdp, os.environ.get("DSH_CX_CHECK_URL", "")) else "NO_PAGE")
            return True
        if mode in ("--init-course", "--sync-progress"):
            import init_course
            code = init_course.sync_main() if mode == "--sync-progress" else init_course.main()
            print("RESULT_CODE", code)
            return True
    except Exception:
        if report is not None:
            try:
                report({"stage": "blocked", "message": "学习进程遇到错误，请查看运行日志"})
            except OSError:
                pass
        traceback.print_exc()
        return True
    return False


# ---------------------------------------------------------------- GUI


class App(DesktopView):
    version = APP_VERSION
    edition_label = EDITION_LABEL
    secret_note = ("AI 答题会把题干和选项发给所配置的模型服务。"
                   + ("API Key 由 macOS 钥匙串保存。" if IS_MAC else
                      "API Key 在 Windows 上由系统加密保存。"))

    def __init__(self, root):
        self.root = root
        self.cfg = load_config()
        keychain_warning = ""
        if IS_MAC:
            import mac_keychain
            try:
                self.cfg["llmKey"] = mac_keychain.read_key()
            except OSError as exc:
                keychain_warning = str(exc)
        self.proc = None
        self.run_cfg = None
        self.run_token = None
        self.stop_pending = False
        self.closing = False
        self.msgq = queue.Queue()
        self.selected_chapters = set()
        self.selection_scope = None
        self.chapters = []
        self.chapter_state = {}
        self.visible_ids = []
        self.saved_courses = {}
        self.course_keys = []
        self.connect_busy = False
        self._build()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        if keychain_warning:
            self.api_status.set(keychain_warning)
        self.refresh_chapters()
        self._tick_status()
        self._tick_msgq()

    def _selection_path(self):
        wd, key = self.selection_scope
        return course_file(wd, key, "selection.json") if key else None

    def refresh_chapters(self):
        cfg = self._cfg_from_ui()
        wd, key = cfg["workdir"], config_course_key(cfg)
        self.chapters = load_catalog(wd, key)
        self.chapter_state = read_state(wd, key)
        if self.selection_scope != (wd, key):
            self.selection_scope = (wd, key)
            path = self._selection_path()
            saved = read_object(path) if path else {}
            ids = saved.get("ids")
            self.selected_chapters = {cid for cid in ids if isinstance(cid, str)} if isinstance(ids, list) else set()
            self.phase.current(1 if self.selected_chapters else 0)
        self.refresh_course_picker(cfg, key)
        self.render_chapters()
        self.status.set(f"已读取 {len(self.chapters)} 节课" if self.chapters else
                        "请先在「登录与课程」读取课程并抓取目录")

    def refresh_course_picker(self, cfg, key):
        self.saved_courses = course_records(cfg["workdir"])
        if key:
            self.saved_courses[key] = {field: cfg.get(field, "") for field in COURSE_FIELDS}
        self.course_keys = list(self.saved_courses)
        names = []
        for record in self.saved_courses.values():
            name = record.get("courseName") or "课程 " + record["courseId"]
            names.append(f"{name}  ·  班级 {record['clazzid']}")
        self.course_picker.configure(values=names)
        if key:
            self.course_picker.current(self.course_keys.index(key))
        else:
            self.course_picker.set("请选择或添加课程")
        self.course_total.set(f"{len(self.chapters)} 节课" if self.chapters else "")

    def on_switch_course(self, _event=None):
        index = self.course_picker.current()
        if index < 0 or self.connect_busy or self.proc is not None:
            return
        record = self.saved_courses[self.course_keys[index]]
        current = self._cfg_from_ui()
        try:
            remember_course(current)
        except OSError:
            self.refresh_course_picker(current, config_course_key(current))
            self.status.set("无法保存当前课程，请检查数据目录后重试")
            return
        cfg = {**current, **record}
        if self._commit_config(cfg):
            self._apply_fields(cfg)
            self.search.set("")
            self.filter_chapters.current(0)
            self.refresh_chapters()

    def _apply_fields(self, cfg):
        for key, variable in self.vars.items():
            variable.set(str(cfg.get(key, "")))

    def render_chapters(self):
        focus = self.chapter_tree.focus()
        position = self.chapter_tree.yview()
        existing = self.chapter_tree.get_children()
        if existing:
            self.chapter_tree.delete(*existing)
        done = completed_ids(self.chapter_state, self.chapters)
        empty = set(self.chapter_state.get("empty") or [])
        locked = set(self.chapter_state.get("locked") or [])
        pending = {x.get("chapterId") for x in self.chapter_state.get("pending_verify") or []
                   if isinstance(x, dict)}
        query = self.search.get().strip().casefold()
        filt = self.filter_chapters.current()
        self.visible_ids = []
        for chapter in self.chapters:
            cid = chapter["chapterId"]
            title = str(chapter.get("text") or "未命名章节")
            if query and query not in title.casefold() and query not in cid:
                continue
            if filt == 1 and cid in done | empty:
                continue
            if filt == 2 and cid not in done:
                continue
            if filt == 3 and (cid in done or (cid not in pending | locked
                                                  and chapter.get("platformStatus") != "locked")):
                continue
            if filt == 4 and cid not in self.selected_chapters:
                continue
            observed = chapter.get("platformStatus")
            status = ("已完成" if cid in done else "需处理" if cid in pending else
                      "未开放" if cid in locked or observed == "locked" else
                      "待学习" if observed == "pending" else
                      "无任务" if cid in empty else "未同步")
            tags = ["alternate"] if len(self.visible_ids) % 2 else []
            if cid in done:
                tags.append("done")
            elif status in ("需处理", "未开放"):
                tags.append("pending")
            self.chapter_tree.insert("", "end", iid=cid, tags=tags,
                                     values=("☑" if cid in self.selected_chapters else "☐", title, status))
            self.visible_ids.append(cid)
        if focus and self.chapter_tree.exists(focus):
            self.chapter_tree.selection_set(focus)
            self.chapter_tree.focus(focus)
        if position:
            self.chapter_tree.yview_moveto(position[0])
        if self.visible_ids:
            self.empty_chapters.place_forget()
        else:
            self.empty_chapters.configure(text="没有匹配的章节" if self.chapters else
                                          "读取课程目录后，章节会显示在这里")
            self.empty_chapters.place(relx=0.5, rely=0.52, anchor="center")
        self.update_selection_label()

    def _platform_ids(self):
        return {chapter["chapterId"] for chapter in self.chapters if chapter.get("platformStatus")}

    def _available_ids(self):
        return {c["chapterId"] for c in self.chapters}

    def _queue_ids(self):
        mode = self.phase.current()
        done = completed_ids(self.chapter_state, self.chapters)
        empty = set(self.chapter_state.get("empty") or [])
        wanted = {2: "required", 3: "elective"}.get(mode)
        result = []
        for chapter in self.chapters:
            cid = chapter["chapterId"]
            if mode == 1:
                if cid in self.selected_chapters and cid not in done:
                    result.append(cid)
            elif cid not in done and cid not in empty:
                if not wanted or chapter_kind(chapter_number(chapter.get("text"))[1]) == wanted:
                    result.append(cid)
        return result

    def update_selection_label(self):
        selected = len(self.selected_chapters & self._available_ids())
        if self.chapters:
            label = f"显示 {len(self.visible_ids)} 节 · 已选 {selected} 节"
        else:
            label = "当前没有章节"
        self.chapter_count.set(label)
        count_in_queue = len(self._queue_ids())
        self.queue_summary.set(f"本轮将处理 {count_in_queue} 节")
        active = self.proc is not None
        self.btn_start.configure(state="normal" if count_in_queue and not active and not self.connect_busy
                                 else "disabled")
        self.selection_all.configure(state="normal" if self.visible_ids else "disabled")
        self.selection_clear.configure(state="normal" if self.selected_chapters else "disabled")
        self.selection_from.configure(state="normal" if self.chapter_tree.focus() else "disabled")
        self.open_course_btn.configure(state="normal" if self.selection_scope and self.selection_scope[1]
                                       and not active and not self.connect_busy else "disabled")
        total = len(self.chapters)
        completed_ids_set = completed_ids(self.chapter_state, self.chapters)
        count = len(completed_ids_set & self._available_ids())
        if total:
            states = [("done" if c["chapterId"] in completed_ids_set else c.get("platformStatus", "")
                       or "unknown") for c in self.chapters]
        else:
            states = []
        self.course_progress.paint(states, count)
        self.course_progress_text.set(f"已完成 {count} / {total} 节" if total else "暂无课程进度")
        self.sync_btn.configure(state="normal" if self.selection_scope and self.selection_scope[1]
                                and not active and not self.connect_busy else "disabled")
        self.sync_label.set(f"已核对 {len(self._platform_ids())} 节平台状态" if self._platform_ids() else
                            "平台进度尚未同步")

    def _save_selection(self):
        path = self._selection_path()
        if path:
            try:
                write_object(path, {"ids": sorted(self.selected_chapters)})
            except OSError:
                self.status.set("勾选可在本轮使用，但本机记录保存失败")

    def _toggle_chapter(self, cid):
        if cid in self.selected_chapters:
            self.selected_chapters.remove(cid)
        else:
            self.selected_chapters.add(cid)
            self.phase.current(1)
        self._save_selection()
        self.render_chapters()

    def on_chapter_click(self, event):
        cid = self.chapter_tree.identify_row(event.y)
        if cid and self.chapter_tree.identify_column(event.x) == "#1":
            self.chapter_tree.focus(cid)
            self.chapter_tree.focus_set()
            self._toggle_chapter(cid)
            return "break"
        return None

    def on_chapter_space(self, _event=None):
        cid = self.chapter_tree.focus()
        if cid:
            self._toggle_chapter(cid)
        return "break"

    def on_chapter_focus(self, _event=None):
        self.selection_from.configure(state="normal" if self.chapter_tree.focus() else "disabled")
        if self.proc is not None:
            return
        cid = self.chapter_tree.focus()
        item = next((chapter for chapter in self.chapters if chapter["chapterId"] == cid), None)
        if item:
            self.run_current.set(f"当前查看：{item.get('text') or cid}")

    def select_visible(self):
        if self.visible_ids:
            self.selected_chapters.update(self.visible_ids)
            self.phase.current(1)
            self._save_selection()
            self.render_chapters()

    def select_from_current(self):
        current = self.chapter_tree.focus()
        ids = [chapter["chapterId"] for chapter in self.chapters]
        if current in ids:
            done = completed_ids(self.chapter_state, self.chapters)
            self.selected_chapters = set(ids[ids.index(current):]) - done - set(self.chapter_state.get("empty") or [])
            self.phase.current(1)
            self._save_selection()
            self.render_chapters()

    def clear_selection(self):
        self.selected_chapters.clear()
        self.phase.current(0)
        self._save_selection()
        self.render_chapters()

    def on_import_legacy(self):
        if self.proc is not None or self.connect_busy:
            self.status.set("请等待本轮任务结束后导入")
            return
        old_root = next((folder for folder in (PREVIOUS_DIR, LEGACY_DIR)
                         if (Path(folder) / "config.json").is_file()), PREVIOUS_DIR)
        old = read_object(Path(old_root) / "config.json")
        if not old:
            messagebox.showinfo("没有找到上一版设置", "此电脑上还没有可读取的上一版配置。", parent=self.root)
            return
        cfg = self._cfg_from_ui()
        for field in (*COURSE_FIELDS, "llmBase", "llmModel", "edgePath", "reviewOnAnswerError"):
            if old.get(field) is not None:
                cfg[field] = old[field]
        try:
            if IS_MAC:
                import mac_keychain
                service = mac_keychain.PREVIOUS_SERVICE if old_root == PREVIOUS_DIR else mac_keychain.LEGACY_SERVICE
                imported = mac_keychain.read_key(service=service)
            else:
                imported = dpapi_decrypt(old.get("llmKey") or "")
            previous_key = cfg["llmKey"]
            if imported:
                cfg["llmKey"] = imported
            if not self._commit_config(cfg, previous_key=previous_key if imported else None):
                return
            key = config_course_key(cfg)
            copy_previous_course(old.get("workdir") or os.path.join(old_root, "work"), cfg["workdir"], key)
            remember_course(cfg)
        except OSError as exc:
            messagebox.showerror("导入未完成", str(exc), parent=self.root)
            return
        self._apply_fields(cfg)
        for field, variable in self.api_vars.items():
            variable.set(cfg[field])
        self.review_on_answer_error.set(cfg.get("reviewOnAnswerError") is True)
        self.refresh_chapters()
        self.show_page("course")
        self.status.set("已导入上一版的接口与课程设置")

    # ---- helpers
    def _pick_path(self, key):
        from tkinter import filedialog
        if key == "workdir":
            p = filedialog.askdirectory(initialdir=self.vars[key].get() or os.path.expanduser("~"))
        elif IS_MAC:
            p = filedialog.askopenfilename(parent=self.root, title="选择浏览器应用",
                                           initialdir="/Applications",
                                           filetypes=[("浏览器应用", "*.app"), ("所有文件", "*")])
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
            cfg["cdpPort"] = int(cfg["cdpPort"] or DEFAULTS["cdpPort"])
        except Exception:
            cfg["cdpPort"] = DEFAULTS["cdpPort"]
        return cfg

    def _commit_config(self, cfg, *, previous_key=None):
        if not 1024 <= cfg["cdpPort"] <= 65535:
            messagebox.showerror("调试端口无效", "请输入 1024 至 65535 之间的端口。", parent=self.root)
            return False
        protected = set()
        for location in (LEGACY_DIR, PREVIOUS_DIR):
            legacy = read_object(Path(location) / "config.json")
            protected.update((Path(location).resolve(), Path(location, "work").resolve()))
            if isinstance(legacy.get("workdir"), str) and legacy["workdir"]:
                protected.add(Path(legacy["workdir"]).expanduser().resolve())
        if Path(cfg["workdir"]).resolve() in protected:
            messagebox.showerror("请选择新版数据目录", "这个位置仍由上一版使用。请为新版选择另一目录。", parent=self.root)
            return False
        try:
            save_config(cfg, previous_key=previous_key)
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
        if cfg["llmKey"]:
            llm.completion_url(cfg["llmBase"])
        return cfg

    def on_save_api(self):
        try:
            cfg = self._api_config()
        except llm.LLMError as exc:
            self.api_status.set(str(exc))
            return
        previous_key = self.cfg["llmKey"] if IS_MAC and self.cfg["llmKey"] != cfg["llmKey"] else None
        if self._commit_config({**self.cfg, **cfg, "reviewOnAnswerError": self.review_on_answer_error.get()},
                               previous_key=previous_key):
            self.api_status.set("API 设置已保存" if cfg["llmKey"] else "已保存，当前使用本地答题")

    def on_test_api(self):
        try:
            cfg = self._api_config()
        except llm.LLMError as exc:
            self.api_status.set(str(exc))
            return
        if not cfg["llmKey"]:
            self.api_status.set("填写 API Key 后可测试连接")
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
        wd = self._cfg_from_ui()["workdir"]
        try:
            os.makedirs(wd, exist_ok=True)
            open_local_path(wd)
        except OSError as exc:
            messagebox.showerror("打开工作目录失败", str(exc), parent=self.root)

    def on_open_log(self):
        p = os.path.join(self._cfg_from_ui()["workdir"], "run.log")
        if os.path.exists(p):
            try:
                open_local_path(p)
            except OSError as exc:
                messagebox.showerror("打开日志失败", str(exc), parent=self.root)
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

    def _update_controls(self):
        blocked = self.connect_busy or self.proc is not None
        for control in (self.btn_browser, self.btn_read, self.btn_init, self.btn_login, self.import_button):
            control.configure(state="disabled" if blocked else "normal")
        self.course_picker.configure(state="disabled" if blocked else "readonly")
        self.btn_stop.configure(state="normal" if self.proc is not None and not self.stop_pending else "disabled")
        self.update_selection_label()

    def _connection(self, message, action):
        if self.connect_busy or self.proc is not None:
            return
        cfg = self._cfg_from_ui()
        if not self._commit_config(cfg):
            return
        self.connect_busy = True
        self._update_controls()
        self.status.set(message)

        def work():
            try:
                result = action(cfg)
                for event in result:
                    self._emit(event)
            except (OSError, ValueError, subprocess.SubprocessError):
                self._emit(("t2", "浏览器操作失败或超时。请确认专用浏览器已打开。"))
                self._emit(("status", "浏览器操作失败"))
            finally:
                self._emit(("connection_done", None))

        threading.Thread(target=work, daemon=True).start()

    def on_browser(self):
        def start(cfg):
            ok, detail = launch_browser(cfg)
            return [("t2", detail), ("status", "浏览器已就绪" if ok else "浏览器启动失败")]
        self._connection("正在启动专用浏览器…", start)

    def on_open_course(self):
        def browse(cfg):
            _, output, _ = self._school_command("--open-course", cfg, 25)
            if "OPENED" in output.splitlines():
                return [("status", "已在浏览器中打开当前课程")]
            return [("status", "无法打开课程，请在「登录与课程」启动专用浏览器并检查登录")]
        self._connection("正在打开当前课程…", browse)

    def _school_command(self, mode, cfg, timeout):
        process = subprocess.run(self_base_cmd() + [mode], env=script_env(cfg),
                                 capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
        return process.returncode, (process.stdout or ""), (process.stderr or "")

    def on_check_login(self):
        def check(cfg):
            _, output, _ = self._school_command("--check-login", cfg, 110)
            if "OK_ENC_INVALID" in output:
                status = "已登录。课程参数需要刷新，请重新读取课程。"
            elif "OK|" in output:
                status = "登录状态已确认"
            elif "NEED_LOGIN" in output:
                status = "请先在专用浏览器中扫码登录"
            else:
                status = "暂时无法确认登录状态，请打开课程的一节课后重试"
            return [("login", status), ("t2", status), ("status", status)]
        self._connection("正在检查登录…", check)

    def on_read_course(self):
        def read(cfg):
            _, output, _ = self._school_command("--read-course", cfg, 55)
            lines = output.splitlines()
            url = next((line[4:] for line in lines if line.startswith("URL|")), "")
            title = next((line[6:] for line in lines if line.startswith("TITLE|")), "")
            parts = course_url_parts(url)
            if not parts or not parts[1].get("enc"):
                text = "未找到课程参数。请在专用浏览器中打开课程的一节课再重试。"
                return [("t2", text), ("status", text)]
            return [("course", (*parts, title))]
        self._connection("正在读取浏览器中的课程…", read)

    def _apply_course_params(self, host, qs, title):
        cfg = self._cfg_from_ui()
        cfg.update({field: qs.get(field, "") for field in ("courseId", "clazzid", "enc", "cpi")})
        cfg["checkChapterId"] = qs.get("chapterId", "")
        cfg["moocHost"] = host
        cfg["courseName"] = "" if title in ("学生学习", "学习通", "课程学习") else title
        query = urlencode({key: qs[key] for key in ("courseId", "clazzid", "enc", "cpi") if key in qs})
        cfg["courseHomeUrl"] = f"https://{host}/mycourse/studentcourse?{query}"
        self.cfg["courseName"] = cfg["courseName"]
        self._apply_fields(cfg)
        self.refresh_chapters()
        self._set_out(self.t2out, f"已读取课程 {qs['courseId']}，班级 {qs['clazzid']}")

    def on_init_course(self):
        cfg = self._cfg_from_ui()
        if not config_course_key(cfg) or not cfg.get("enc"):
            self.status.set("请先打开课程章节页，再读取课程参数")
            return

        def scrape(current):
            code, output, _ = self._school_command("--init-course", current, 180)
            success = code == 0 and "RESULT_CODE 0" in output.splitlines()
            if success:
                try:
                    remember_course(current)
                except OSError:
                    self._emit(("t2", "章节已保存。课程列表暂时无法更新。"))
            return [("t2", output.strip()[-1500:]), ("scraped", success)]
        self._connection("正在抓取课程目录…", scrape)

    def on_sync_progress(self):
        def sync(cfg):
            _, output, _ = self._school_command("--sync-progress", cfg, 45)
            for line in output.splitlines():
                if line.startswith("SYNC_OK|"):
                    return [("sync_result", line.split("|", 1)[1])]
                if line.startswith("SYNC_FAIL|"):
                    return [("status", line.split("|", 1)[1])]
            return [("status", "暂未同步，请确认专用浏览器已打开当前课程的目录")]
        self._connection("正在读取浏览器中的完成标记…", sync)

    def on_toggle_double_speed(self):
        enabled = self.prefer_double_speed.get()
        previous = self.cfg.get("preferDoubleSpeed") is True
        control_path = self.run_token.with_suffix(".playback.json") if self.proc is not None else None
        if control_path:
            try:
                write_object(control_path, {"preferDoubleSpeed": enabled})
            except OSError:
                self.prefer_double_speed.set(previous)
                self.status.set("暂时无法更新本轮的倍速设置")
                return
        if self._commit_config({**self.cfg, "preferDoubleSpeed": enabled}):
            self.status.set("已开启优先 2×。播放器提供该选项时会使用" if enabled else "已关闭优先 2×")
        else:
            self.prefer_double_speed.set(previous)
            if control_path:
                try:
                    write_object(control_path, {"preferDoubleSpeed": previous})
                except OSError:
                    self.status.set("保存失败，本轮倍速设置可能仍已更新")

    def on_start(self):
        if self.connect_busy or self.proc is not None:
            return
        cfg = self._cfg_from_ui()
        wd, key = cfg["workdir"], config_course_key(cfg)
        if not key or not cfg.get("enc"):
            self.show_page("connect")
            self.status.set("请在专用浏览器打开课程，再读取参数")
            return
        if self.selection_scope != (wd, key):
            self.refresh_chapters()
            self.status.set("已切换课程，请确认本轮范围后开始")
            return
        self.chapters = load_catalog(wd, key)
        self.chapter_state = read_state(wd, key)
        ids = self._queue_ids()
        if not ids:
            self.render_chapters()
            self.status.set("没有符合当前范围的章节")
            return
        try:
            hours = float(self.hours.get())
            if not 1 <= hours <= 48:
                raise ValueError
        except ValueError:
            self.status.set("运行时长应在 1 至 48 小时之间")
            self.hours.focus_set()
            return
        if not cdp_up(cfg["cdpPort"], timeout=0.6):
            self.show_page("connect")
            self.status.set("专用浏览器尚未就绪，请先启动并打开目标课程")
            return
        if not self._commit_config(cfg):
            return
        token = uuid4().hex
        run_path = Path(wd) / "runs" / (token + ".json")
        control_path = run_path.with_suffix(".playback.json")
        env = script_env(cfg, include_llm=True)
        env["CXHELPER_RUN_STATUS"] = str(run_path)
        env["CXHELPER_PLAYBACK_CONTROL"] = str(control_path)
        try:
            write_object(run_path, {"stage": "starting", "total": len(ids), "message": "正在连接课程"})
            write_object(control_path, {"preferDoubleSpeed": self.prefer_double_speed.get()})
            cmd = self_base_cmd() + ["--run-watch", "both", str(hours), "--chapter-ids", ",".join(ids)]
            self.proc = subprocess.Popen(cmd, env=env, cwd=wd, start_new_session=IS_MAC,
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as exc:
            messagebox.showerror("启动学习失败", str(exc), parent=self.root)
            run_path.unlink(missing_ok=True)
            control_path.unlink(missing_ok=True)
            return
        self.run_cfg = cfg
        self.run_token = run_path
        self._update_controls()
        self.status.set(f"已启动 · 本轮 {len(ids)} 节")
        self.run_state.set("正在准备")
        self.run_current.set("正在连接当前课程")

    def on_stop(self):
        proc = self.proc
        if proc is None or proc.poll() is not None or self.stop_pending:
            return
        self.stop_pending = True
        self.run_state.set("正在停止")
        self._update_controls()

        def stop():
            try:
                if IS_MAC:
                    stop_mac_watch(proc)
                else:
                    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                   capture_output=True, timeout=12,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                proc.wait(timeout=3)
            except (OSError, subprocess.SubprocessError):
                self._emit(("stop_check", proc))
        threading.Thread(target=stop, daemon=True).start()

    def on_close(self):
        if self.proc is not None and self.proc.poll() is None:
            self.closing = True
            self.on_stop()
        else:
            self.root.destroy()

    def _tick_status(self):
        cfg = self.run_cfg if self.proc is not None else self._cfg_from_ui()
        key = config_course_key(cfg)
        if self.selection_scope == (cfg["workdir"], key):
            state = read_state(cfg["workdir"], key)
            if state != self.chapter_state:
                self.chapter_state = state
                self.render_chapters()

        if self.proc is not None:
            latest = load_catalog(cfg["workdir"], key)
            if latest != self.chapters:
                self.chapters = latest
                self.render_chapters()
            info = read_object(self.run_token)
            if not self.stop_pending:
                stage = info.get("stage")
                self.run_state.set({"starting": "正在准备", "running": "学习中", "waiting": "等待重试",
                                    "manual": "等待人工核对", "blocked": "需要处理",
                                    "done": "本轮结束", "stopped": "已停止"}.get(stage, "正在准备"))
                current = str(info.get("current") or "")
                count = info.get("total", 0)
                handled = info.get("attempted", 0)
                message = str(info.get("message") or "")
                self.run_current.set("\n".join(part for part in (f"已处理 {handled}/{count} 节" if count else "",
                                                               current, message) if part))
            if self.proc.poll() is not None:
                status = ("已停止" if self.stop_pending else
                          {"manual": "等待人工核对", "blocked": "需要处理", "done": "本轮结束",
                           "stopped": "已停止"}.get(info.get("stage"), "学习进程已退出"))
                self.run_state.set(status)
                self.status.set(status if not info.get("message") else f"{status} · {info['message']}")
                self.proc = None
                self.run_cfg = None
                self.stop_pending = False
                try:
                    self.run_token.with_suffix(".playback.json").unlink(missing_ok=True)
                except OSError:
                    pass
                self._update_controls()
                if self.closing:
                    self.root.destroy()
                    return
        if self.current_page == "logs":
            self.refresh_full_log()
        self.root.after(1000, self._tick_status)

    def _tick_msgq(self):
        try:
            while True:
                kind, value = self.msgq.get_nowait()
                if kind == "t2":
                    self._set_out(self.t2out, value)
                elif kind == "login":
                    self.lb_login.configure(text=value)
                elif kind == "status":
                    self.status.set(value)
                elif kind == "api":
                    self.api_status.set(value)
                    self.api_test.configure(state="normal")
                elif kind == "course":
                    self._apply_course_params(*value)
                    self.root.after(200, self.on_init_course)
                elif kind == "sync_result":
                    self.refresh_chapters()
                    self.status.set(value)
                elif kind == "scraped":
                    if value:
                        self.refresh_chapters()
                        self.show_page("course")
                    else:
                        self.status.set("抓取未完成，请查看登录与课程页的记录")
                elif kind == "connection_done":
                    self.connect_busy = False
                    self._update_controls()
                elif kind == "stop_check" and self.proc is value and value.poll() is None:
                    self.stop_pending = False
                    self.closing = False
                    self.status.set("停止未完成，可再次点「停止」")
                    self._update_controls()
        except queue.Empty:
            pass
        self.root.after(200, self._tick_msgq)

    def refresh_full_log(self):
        text = tail_log(self._cfg_from_ui()["workdir"], 300)
        if self.log_filter.current() == 1:
            words = ("失败", "异常", "重试", "未确认", "未通过", "核对", "需要处理")
            text = "\n".join(line for line in text.splitlines() if any(word in line for word in words))
            text = text or "最近记录中没有异常"
        if getattr(self, "_last_log_text", None) != text:
            self._set_out(self.full_log, text, append=False)
            self._last_log_text = text

    def copy_visible_log(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.full_log.get("1.0", "end-1c"))
        self.status.set("已复制当前显示的日志")


def main():
    if child_mode():
        return
    os.makedirs(CONFIG_DIR, exist_ok=True)
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
