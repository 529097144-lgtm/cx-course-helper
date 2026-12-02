# -*- coding: utf-8 -*-
"""学习通 web 端《上海市大学生安全教育》自动刷课：
   逐章：看视频（任务点1）→ 做学习测验（任务点2）→ 下一章。
   必修（1.x）刷完后继续选修（2.x）到指定任务点数。

用法: python course_watch.py [--phase required|elective|both] [--max-hours N]
"""
import argparse
import base64
import json
import os
import re
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cdp
import llm
from chapter_catalog import chapter_kind, chapter_number, completed_ids, course_file, course_key, course_key_from_url, load_catalog
from workspace_data import write_object
from platform_progress import sync_catalog
from playback import PlaybackPreference
from urllib.parse import urlencode
import quiz_web
import quiz_smart
import videoquiz

WORK = os.environ.get("DSH_CX_WORKDIR") or os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(WORK, "run.log")
SHOTS = os.path.join(WORK, "shots")
COURSE = {
    "courseId": os.environ.get("DSH_CX_COURSE_ID", ""),
    "clazzid": os.environ.get("DSH_CX_CLAZZID", ""),
    "enc": os.environ.get("DSH_CX_ENC", ""),
    "cpi": os.environ.get("DSH_CX_CPI", ""),
    "host": os.environ.get("DSH_CX_MOOC_HOST", "mooc1-3.chaoxing.com"),
}
COURSE_KEY = course_key(COURSE["host"], COURSE["courseId"], COURSE["clazzid"])
STATE = course_file(WORK, COURSE_KEY, "state.json") if COURSE_KEY else None
REVIEW_ON_ANSWER_ERROR = os.environ.get("DSH_CX_REVIEW_ON_ANSWER_ERROR") == "1"


LOG_FN = None
STOP = {"flag": False}
STOP_FILE = os.environ.get("CXHELPER_STOP_FILE")


def should_stop():
    return bool(STOP.get("flag") or (STOP_FILE and os.path.isfile(STOP_FILE)))


def wait_between_chapters(seconds):
    if not STOP_FILE:
        time.sleep(seconds)
        return
    until = time.monotonic() + seconds
    while not should_stop():
        remaining = until - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(0.3, remaining))


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    if LOG_FN:
        try:
            LOG_FN(line)
        except Exception:
            pass


def _empty_state():
    return {"required_done": [], "elective_done": [], "failed": [],
            "other_done": [], "pending_verify": [], "empty": [], "taskpoints": 0}


def load_state():
    """读进度；文件损坏时备份为 .corrupt 并返回空进度（不让损坏文件被当成空进度静默覆盖）。"""
    st = _empty_state()
    if STATE and os.path.exists(STATE):
        try:
            with open(STATE, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                st.update(data)
            for k in ("required_done", "elective_done", "failed", "pending_verify", "empty"):
                st.setdefault(k, [])
            return st
        except Exception:
            try:
                os.replace(STATE, STATE + ".corrupt")
                log("进度文件损坏，已备份为 state.json.corrupt，按空进度继续")
            except Exception:
                pass
    return st


def save_state(st):
    write_object(STATE, st)


def chapter_url(chid):
    query = urlencode({"chapterId": chid, **{key: COURSE[key] for key in ("courseId", "clazzid", "enc")}})
    return f"https://{COURSE['host']}/mooc-ans/mycourse/studentstudy?{query}"


# ---------- 页面操作 ----------

JS_TABS = """
(() => {
  const out = [];
  for (let i = 1; i <= 9; i++) {
    const el = document.getElementById('dct' + i);
    if (!el) break;
    out.push({i: i, text: (el.innerText || '').trim()});
  }
  return out;
})()
"""


def wait_page_ready(page, timeout=40):
    """等到 #iframe 里出现内容（视频/测验/文档任一）。"""
    end = time.time() + timeout
    while time.time() < end:
        st = page.eval("""
        (() => {
          const l1 = document.getElementById('iframe');
          if (!l1 || !l1.contentDocument) return {ready:false, why:'no l1'};
          const d = l1.contentDocument;
          if (!d.body) return {ready:false, why:'no body'};
          const txt = (d.body.innerText || '').trim();
          const hasVideo = !!d.querySelector('iframe.ans-insertvideo-online');
          const hasModule = !!d.querySelector('iframe');
          return {ready: (hasVideo || hasModule || txt.length > 10), why: 'ok',
                  hasVideo: hasVideo, hasModule: hasModule, len: txt.length,
                  title: document.title, chapterTitle: (document.querySelector('.chaptit, .chapterTitle, .ml10, span')||{innerText:''}).innerText.slice(0,30)};
        })()
        """)
        if st and st.get("ready"):
            return st
        time.sleep(1.2)
    return None


def count_videos(page):
    return page.eval("""
    (() => {
      const l1 = document.getElementById('iframe');
      if (!l1 || !l1.contentDocument) return 0;
      return l1.contentDocument.querySelectorAll('iframe.ans-insertvideo-online').length;
    })()
    """)


def video_state(page, idx=0):
    return page.eval("""
    (() => {
      const l1 = document.getElementById('iframe');
      if (!l1 || !l1.contentDocument) return null;
      const vfs = l1.contentDocument.querySelectorAll('iframe.ans-insertvideo-online');
      const vf = vfs[%d];
      if (!vf || !vf.contentDocument) return null;
      const v = vf.contentDocument.querySelector('video');
      if (!v) return null;
      return {t: v.currentTime, dur: v.duration, paused: v.paused, ended: v.ended, rs: v.readyState,
              rate: v.playbackRate, source: v.currentSrc};
    })()
    """ % idx)


def video_play(page, idx=0):
    return page.eval("""
    (() => {
      const l1 = document.getElementById('iframe');
      const vfs = l1.contentDocument.querySelectorAll('iframe.ans-insertvideo-online');
      const vf = vfs[%d];
      if (!vf || !vf.contentDocument) return 'no iframe';
      const v = vf.contentDocument.querySelector('video');
      if (!v) return 'no video';
      v.muted = true;
      try { v.play(); } catch(e) { return 'play err ' + e.message; }
      return 'ok';
    })()
    """ % idx)


def watch_videos(page, tag=""):
    """把当前 tab 里的视频都播完，返回播放的时长列表。"""
    n = count_videos(page)
    durs = []
    for k in range(n):
        st = video_state(page, k)
        if st is None:
            # video 元素还没渲染：点一下任务点图标并等一会儿
            for _ in range(12):
                try:
                    page.eval("""
                    (() => {
                      const l1 = document.getElementById('iframe');
                      const d = l1 && l1.contentDocument;
                      const icon = d && d.querySelector('.ans-job-icon, .videoContainer');
                      if (icon) icon.click();
                      return 'ok';
                    })()
                    """)
                except Exception:
                    pass
                time.sleep(1.5)
                st = video_state(page, k)
                if st is not None:
                    break
        if st is None:
            log(f"{tag} 视频{k+1} 元素未出现，跳过")
            continue
        r = video_play(page, k)
        log(f"{tag} 视频{k+1}/{n} 开始播放 ({r})")
        started = time.time()
        preference = PlaybackPreference(k)
        last_t = -1
        stall = 0
        completed_duration = None
        while True:
            if should_stop():
                log(f"{tag} 收到停止指令，放弃当前视频")
                return durs
            time.sleep(3.5)
            st = video_state(page, k)
            if st is None:
                break
            t, dur = st.get("t") or 0, st.get("dur")
            if st.get("ended"):
                # 可能是分段视频：等几秒看是否自动切到下一段
                time.sleep(3.5)
                st2 = video_state(page, k)
                if st2 and not st2.get("ended") and (st2.get("t") or 0) < ((st2.get("dur") or 1e9) - 1):
                    last_t = st2.get("t") or 0
                    stall = 0
                    continue
                completed_duration = dur
                break
            if videoquiz.handle_popup(page, log=log, max_attempts=1 if REVIEW_ON_ANSWER_ERROR else 3):
                time.sleep(1.0)
                continue
            preference.apply(page, st, lambda message: log(f"{tag} 视频{k+1} {message}"))
            if st.get("paused"):
                video_play(page, k)
            if abs(t - last_t) < 0.3:
                stall += 1
                if stall >= 12:  # ~42 秒没动
                    log(f"{tag} 视频{k+1} 卡住，重新加载")
                    try:
                        page.eval("document.getElementById('iframe').contentWindow.location.reload()")
                    except Exception:
                        pass
                    time.sleep(4)
                    break
            else:
                stall = 0
            last_t = t
            if time.time() - started > 3600:
                log(f"{tag} 视频{k+1} 超过 1 小时，放弃")
                break
        if completed_duration:
            durs.append(completed_duration)
            log(f"{tag} 视频{k+1} 完成：{int(completed_duration // 60)}分{int(completed_duration % 60)}秒")
        time.sleep(1.5)
    return durs



def dismiss_dialogs(page):
    """关掉各种“任务点已完成/确定”小弹窗。"""
    try:
        r = page.eval("""
        (() => {
          const btns = [...document.querySelectorAll('a,button,span,div')].filter(function(el){
            const t = (el.innerText || '').trim();
            if (!(t === '确定' || t === '关闭' || t === '知道了' || t === '继续学习')) return false;
            const r = el.getBoundingClientRect();
            return r.width > 0 && r.height > 0 && r.top >= 0 && r.top < window.innerHeight;
          });
          if (btns.length) { btns[btns.length-1].click(); return 'clicked ' + btns.length; }
          return 'none';
        })()
        """)
        return r
    except Exception:
        return 'err'


def open_tab(page, i):
    return page.eval(f"(() => {{ const el = document.getElementById('dct{i}'); if(!el) return 'no tab'; el.click(); return 'ok'; }})()")


def switch_tab(page, idx, tries=4):
    """切到第 idx 个任务点 tab，并确认它真的变成当前 tab。"""
    want = "dct%d" % idx
    for _ in range(tries):
        info = page.eval("""
        (() => {
          const out = [];
          for (let i = 1; i <= 9; i++) {
            const el = document.getElementById('dct' + i);
            if (!el) break;
            out.push({id: el.id, cls: String(el.className), text: (el.innerText||'').trim()});
          }
          return out;
        })()
        """) or []
        cur = [x for x in info if "currents" in (x.get("cls") or "")]
        if cur and cur[0].get("id") == want:
            return True
        open_tab(page, idx)
        time.sleep(1.4)
    return False


def click_tab_any(page):
    """点开第一个任务点标签（内容只在点开标签后才加载）。"""
    try:
        r = page.eval("""
        (() => {
          for (let i = 1; i <= 9; i++) {
            const el = document.getElementById('dct' + i);
            if (!el) break;
            el.click();
            return 'clicked ' + i + ' ' + (el.innerText||'').trim();
          }
          return 'no tab';
        })()
        """)
        return r
    except Exception:
        return "err"


def quiz_result_text(page, timeout=90):
    """提交后等待出成绩。返回 (text, score)。"""
    end = time.time() + timeout
    last = ""
    while time.time() < end:
        t = page.eval("""
        (() => {
          try {
            const l1 = document.getElementById('iframe');
            const l2 = l1.contentDocument.querySelector('iframe');
            const l3 = l2.contentDocument.querySelector('iframe');
            if (!l3 || !l3.contentDocument) return '';
            return (l3.contentDocument.body.innerText || '').slice(0, 600);
          } catch(e) { return ''; }
        })()
        """)
        if t and ("本次成绩" in t or "已完成" in t):
            last = t
            import re
            m = re.search(r"本次成绩[:：]\s*([0-9.]+)", t)
            return t, (float(m.group(1)) if m else None)
        if t:
            last = t
        time.sleep(2)
    return last, None


def do_quiz(page, tag=""):
    """完成学习测验。返回 (ok, score, note)。"""
    chain = None
    for _ in range(20):
        chain = page.eval(quiz_web.JS_FIND_WORK)
        if isinstance(chain, dict):
            # 已批阅/已完成：直接算过，不再走答题流程（已批阅页面解析会出错）
            _t = str(chain.get("title") or "") + str(chain.get("text") or "")
            if ("已批阅" in _t) or ("已完成" in _t):
                return True, 100, "已完成（已批阅）"
            if chain.get("ok"):
                break
        time.sleep(1.2)
    if not chain or not isinstance(chain, dict) or not chain.get("ok"):
        return False, None, f"no quiz chain: {chain}"
    try:
        ok, info = quiz_web.solve_quiz(page, tag=tag)
    except Exception as e:
        return False, None, f"solve err: {e}"
    if not ok:
        return False, None, str(info)
    if info["missing"]:
        return False, None, f"unanswered: {info['missing']}"
    # 提交
    page.eval(quiz_web.js("""
      try {
        if (typeof WIN.btnBlueSubmit === 'function') { WIN.btnBlueSubmit(); return 'called'; }
        const el = DOC.querySelector('.Btn_blue_1');
        if (el) { el.click(); return 'clicked'; }
        return 'not found';
      } catch(e) { return 'err ' + e.message; }
    """))
    time.sleep(1.6)
    # 确认弹窗
    page.eval(quiz_web.js("""
      const btns = Array.from(DOC.querySelectorAll('a,button,span,div')).filter(function(el){
        const t = (el.innerText || '').trim();
        return (t === '确定' || t === '确认') && el.getBoundingClientRect().width > 0;
      });
      if (btns.length) { btns[btns.length-1].click(); return 'confirmed'; }
      return 'no confirm';
    """))
    text, score = quiz_result_text(page)
    ok = bool(text and ("已完成" in text or (score is not None and score >= 60)))
    return ok, score, text[:120]


def handle_chapter(page, chid, title, tag=""):
    """处理一章。返回 (status, info)。

    status:
      done    任务点已确认完成（可以写进度）
      locked  章节未开放（等解锁）
      empty   页面/任务点不存在（父章节等，记下后不再反复尝试）
      manual  答题异常，停止本轮等待人工核对
      answer_failed  自动尝试未完成，本轮继续处理后续章节
      failed  明确失败
      unknown 结果无法确认（不写进度，下次再试）
    """
    if not cdp.INSTANCE:
        page.send("Page.bringToFront")
    time.sleep(2)
    page.navigate(chapter_url(chid), wait=5.5)
    # 章节未开放：快速跳过（记到 locked 列表，稍后重试）
    st = wait_page_ready(page, timeout=20)
    if not st:
        # 任务点内容只有在点开标签后才加载：先点第一个标签再等一次
        log(f"{tag} 页面无内容，尝试点开任务点标签：{click_tab_any(page)}")
        time.sleep(2.5)
        st = wait_page_ready(page, timeout=20)
    if not st:
        txt = ""
        try:
            txt = page.eval("(document.body.innerText||'').slice(0,80)")
        except Exception:
            pass
        if "章节未开放" in (txt or ""):
            log(f"{tag} 章节未开放，跳过（稍后重试）")
            return "locked", "章节未开放"
        if "校验失败" in (txt or "") or "enc" in (txt or "").lower():
            log(f"{tag} ⚠ enc 校验失败：课程参数可能过期（换电脑/换账号后需重新读取课程参数）")
            return "failed", "enc 校验失败，请重新读取课程参数"
        page.eval("location.reload()")
        time.sleep(3)
        st = wait_page_ready(page, timeout=20)
        if not st:
            log(f"{tag} 重载后仍无内容，再点标签：{click_tab_any(page)}")
            time.sleep(2.5)
            st = wait_page_ready(page, timeout=20)
    if not st:
        # 页面本身可能已经加载，只是 #iframe 里没内容：用任务点 tab 判断是不是父章节（目录页）
        txt = ""
        try:
            txt = page.eval("(document.body.innerText||'').slice(0,300)") or ""
        except Exception:
            pass
        if "章节未开放" in txt:
            log(f"{tag} 章节未开放，跳过（稍后重试）")
            return "locked", "章节未开放"
        tabs_probe = page.eval(JS_TABS) or []
        title = ""
        try:
            title = page.title() or ""
        except Exception:
            pass
        if not tabs_probe and "学生学习" in title:
            time.sleep(2.0)
            tabs_probe2 = page.eval(JS_TABS) or []
            if not tabs_probe2:
                return "empty", "no task tabs（目录页/父章节）"
        # 页面没加载出来通常是限流/网络抖动，不能当成「空章节」永久跳过
        return "unknown", "page not ready"
    time.sleep(1.0)
    tabs = page.eval(JS_TABS)
    log(f"{tag} 章节 {title} 任务点标签: {[t['text'] for t in tabs]}")
    if not tabs:
        return "empty", "no tabs"
    if all(not str(t.get("text") or "").strip() for t in tabs):
        return "empty", "标签为空（目录页/父章节）"
    total_dur = 0.0
    results = []
    problems = []
    for tb in tabs:
        if should_stop():
            return "stopped", ""
        name = tb["text"]
        if not switch_tab(page, tb["i"]):
            results.append((name, "tab switch failed"))
            problems.append(f"{name}:切换任务点失败")
            continue
        time.sleep(1.6)
        st = wait_page_ready(page, timeout=25)
        if not st:
            results.append((name, "page not ready"))
            problems.append(f"{name}:页面未就绪")
            continue
        # 视频 iframe 渲染可能慢，最多等 6 秒再判定「没有视频」
        for _ in range(6):
            if count_videos(page) > 0:
                break
            time.sleep(1.0)
        videos = count_videos(page)
        if videos > 0:
            try:
                durs = watch_videos(page, tag=f"{tag}/{name}")
            except llm.LLMError as exc:
                return ("manual" if REVIEW_ON_ANSWER_ERROR else "answer_failed"), str(exc)
            if should_stop():
                return "stopped", ""
            total_dur += sum(durs)
            results.append((name, f"video x{len(durs)} {int(sum(durs))}s"))
            if len(durs) != videos:
                problems.append(f"{name}:视频未确认播完")
            dismiss_dialogs(page)
            time.sleep(1.0)
        else:
            txt = page.eval("""
            (() => { const l1 = document.getElementById('iframe');
              return l1 && l1.contentDocument ? (l1.contentDocument.body.innerText||'').slice(0,60) : ''; })()
            """)
            results.append((name, f"no video: {txt[:30]}"))
    quiz_ok, quiz_score, quiz_note = None, None, ""
    quiz_status = "none"
    for tb in tabs:
        if should_stop():
            return "stopped", ""
        if "测验" not in tb["text"]:
            continue
        if not switch_tab(page, tb["i"]):
            problems.append("切换测验标签失败")
            continue
        time.sleep(1.6)
        quiz_ok, quiz_score, quiz_note = quiz_smart.do_quiz_smart(
            page, tag=tag, log=log, review_on_error=REVIEW_ON_ANSWER_ERROR)
        if not quiz_ok:
            return ("manual" if REVIEW_ON_ANSWER_ERROR else "answer_failed"), quiz_note
        quiz_status = "done"
        results.append((tb["text"], quiz_note))
    info = {"results": results, "duration": total_dur,
            "quiz_score": quiz_score, "quiz_status": quiz_status, "problems": problems}
    if problems:
        return "unknown", info
    return "done", info


def reconnect_page(page):
    """CDP 连接断开后重新连接当前课程的标签页。"""
    target = None
    try:
        target = page.target
    except Exception:
        target = None
    try:
        page.ws.close()
    except Exception:
        pass
    # 目标还在就用原标签页
    try:
        pages = [t for t in cdp.list_targets() if t.get("type") == "page"
                 and course_key_from_url(t.get("url")) == COURSE_KEY]
    except Exception:
        pages = []
    matching = next((t for t in pages if target and t.get("id") == target.get("id")), None)
    if matching:
        return cdp.Page(target=matching)
    if pages:
        return cdp.Page(target=pages[0])
    raise RuntimeError("重连失败：没有可用的浏览器标签页")


def _is_conn_error(err):
    s = repr(err)
    return any(k in s for k in ("ConnectionAborted", "ConnectionReset", "ConnectionError",
                               "WebSocket", "cdp id", "timeout", "TimeoutError", "socket"))


def handle_chapter_safe(page, chid, title, tag=""):
    """带重连重试的 handle_chapter。返回 (status, info, page)。"""
    try:
        status, info = handle_chapter(page, chid, title, tag=tag)
        return status, info, page
    except Exception as e:
        if not _is_conn_error(e):
            raise
        log(f"{tag} 连接中断（{type(e).__name__}），重连后重试一次")
        try:
            page = reconnect_page(page)
        except Exception as e2:
            log(f"{tag} 重连失败：{e2!r}")
            return "failed", f"reconnect failed: {e2!r}", page
        try:
            status, info = handle_chapter(page, chid, title, tag=tag)
            return status, info, page
        except Exception as e3:
            log(f"{tag} 重试仍失败：{e3!r}")
            return "failed", f"retry failed: {e3!r}", page


def run(phase="required", max_hours=20, start_index=0, log_fn=None, start_text="", chapter_ids=None, progress_fn=None):
    global LOG_FN
    LOG_FN = log_fn
    args = argparse.Namespace(phase=phase, max_hours=max_hours, start_index=start_index, slow=True)
    todo = []
    attempted = set()
    confirmed = set()

    def report(stage, chapter=None, message=""):
        if progress_fn:
            try:
                progress_fn({"stage": stage, "current": chapter.get("text", "") if chapter else "",
                             "message": message, "total": len(todo), "attempted": len(attempted),
                             "confirmed": len(confirmed)})
            except OSError:
                pass

    os.makedirs(SHOTS, exist_ok=True)
    log(f"工作目录：{WORK}")
    chs = load_catalog(WORK, COURSE_KEY)
    if not chs:
        note = "当前课程没有章节，请先读取课程并抓取目录"
        log(note)
        report("blocked", message=note)
        return
    for chapter in chs:
        title, number = chapter_number(chapter.get("text"))
        chapter["text"] = title or "未命名章节"
        chapter["no"] = number
        chapter["kind"] = chapter_kind(number)
    required = [c for c in chs if c["kind"] == "required"]
    elective = [c for c in chs if c["kind"] == "elective"]
    log(f"章节数：必修 {len(required)}，选修 {len(elective)}")

    st = load_state()
    done = completed_ids(st, chs)
    empty = set(st.get("empty") or [])
    todo = []
    if chapter_ids is not None:
        selected = set(chapter_ids)
        if not selected or selected.difference(c["chapterId"] for c in chs):
            note = "所选章节为空或章节目录已有变化，请重新单独选择"
            log(note)
            report("blocked", message=note)
            return
        todo = [c for c in chs if c["chapterId"] in selected]
        log(f"单独选择了 {len(todo)} 节，按目录顺序运行")
    elif args.phase in ("required", "both"):
        todo += [c for c in required if c["chapterId"] not in done and c["chapterId"] not in empty]
    if chapter_ids is None and args.phase in ("elective", "both"):
        elect = [c for c in elective if c["chapterId"] not in done and c["chapterId"] not in empty]
        # 「只刷选修」时按需求只取前 10 章；「全部」时不截断
        todo += elect[:10] if args.phase == "elective" else elect
    if chapter_ids is None and start_text:
        idx = None
        st_clean = re.sub(r"^\s*\d+\s+", "", str(start_text)).strip()
        for i, c in enumerate(todo):
            if str(c.get("text") or "").startswith(st_clean):
                idx = i
                break
        if idx is not None:
            todo = todo[idx:]
            log(f"从「{start_text}」开始，跳过前 {idx} 个章节")
        else:
            log(f"没找到起始章节「{start_text}」，从头开始")
    elif chapter_ids is None and start_index > 0:
        todo = todo[start_index:]
        log(f"跳过前 {start_index} 个章节")
    log(f"待处理章节 {len(todo)} 个")
    if not todo:
        log("没有需要处理的章节")
        report("done", message="没有需要处理的章节")
        return

    target = next((t for t in cdp.list_targets() if t.get("type") == "page"
                   and course_key_from_url(t.get("url")) == COURSE_KEY), None)
    if not target:
        note = "请先在专用浏览器中打开选定课程，再开始学习"
        log(note)
        report("blocked", message=note)
        return
    page = cdp.Page(target=target)
    # 读取当前浏览器目录，避免用尚未同步的本地列表重新运行已完成章节。
    try:
        sync_catalog(page, WORK, COURSE_KEY)
    except (OSError, RuntimeError):
        pass
    latest = load_catalog(WORK, COURSE_KEY)
    observed_done = completed_ids(load_state(), latest)
    todo = [chapter for chapter in todo if chapter["chapterId"] not in observed_done]
    if not todo:
        report("done", message="平台已确认所选章节完成")
        log("平台已确认所选章节完成")
        return

    retry_at = {}
    failures = {}
    finished = set()
    deadline = time.monotonic() + args.max_hours * 3600

    def is_active():
        return not should_stop() and time.monotonic() < deadline

    def record(chapter, status, detail, tag):
        cid = chapter["chapterId"]
        state = load_state()
        state["pending_verify"] = [entry for entry in state.get("pending_verify") or []
                                   if isinstance(entry, dict) and entry.get("chapterId") != cid]
        state["locked"] = [locked for locked in state.get("locked") or [] if locked != cid]
        note = (detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False))[:300]
        if status == "done":
            key = f"{chapter['kind']}_done"
            if cid not in state[key]:
                state[key].append(cid)
            if not isinstance(state.get("completed_at"), dict):
                state["completed_at"] = {}
            state["completed_at"][cid] = time.time()
            state["taskpoints"] = len(completed_ids(state, latest))
            confirmed.add(cid)
            finished.add(cid)
            log(f"{tag} 完成：{note}")
        elif status == "empty":
            if cid not in state["empty"]:
                state["empty"].append(cid)
            finished.add(cid)
            log(f"{tag} 本节无任务点")
        elif status == "locked":
            state["locked"].append(cid)
            retry_at[cid] = time.monotonic() + 180
            log(f"{tag} 章节未开放，3 分钟后再试")
        else:
            state["pending_verify"].append({
                "chapterId": cid, "text": chapter["text"], "status": status,
                "ts": time.strftime("%Y-%m-%d %H:%M:%S"), "info": note,
            })
            if status in ("answer_failed", "manual"):
                finished.add(cid)
            else:
                failures[cid] = failures.get(cid, 0) + 1
                retry_at[cid] = time.monotonic() + min(120, 15 * failures[cid])
            log(f"{tag} 未确认完成：{note}")
        save_state(state)
        if status == "manual":
            report("manual", chapter, note or "请在浏览器核对后重新开始")
            log("等待人工核对。请在专用浏览器处理当前题目，然后重新开始。")
        return status

    def process(chapter, tag):
        nonlocal page
        cid = chapter["chapterId"]
        report("running", chapter)
        log(f"{tag} 开始：{chapter['text']}")
        try:
            status, detail, page = handle_chapter_safe(page, cid, chapter["text"], tag=tag)
        except Exception as error:
            log(f"{tag} 异常：{type(error).__name__}")
            with open(os.path.join(WORK, "crash.log"), "a", encoding="utf-8") as file:
                file.write(f"{tag} {traceback.format_exc()}\n")
            status, detail = "failed", "处理章节时出现错误"
        if should_stop():
            return "stopped"
        attempted.add(cid)
        return record(chapter, status, detail, tag)

    log("开始学习")
    for index, chapter in enumerate(todo):
        if not is_active():
            break
        tag = f"[{index + 1}/{len(todo)} {chapter['no']}]"
        if process(chapter, tag) == "manual":
            return
        if index + 1 < len(todo) and is_active():
            wait_between_chapters(max(0, min(30, deadline - time.monotonic())))

    while is_active():
        pending = [c for c in todo if c["chapterId"] not in finished]
        if not pending:
            break
        now = time.monotonic()
        ready = next((c for c in pending if retry_at.get(c["chapterId"], 0) <= now), None)
        if ready:
            if process(ready, f"[重试 {ready['no']}]") == "manual":
                return
        else:
            next_time = min(retry_at[c["chapterId"]] for c in pending)
            report("waiting", message=f"{len(pending)} 节等待重试")
            wait_between_chapters(max(0, min(5, next_time - now, deadline - now)))

    if should_stop():
        report("stopped", message="已收到停止指令")
    else:
        unconfirmed = len(todo) - len(confirmed)
        note = f"确认完成 {len(confirmed)} 节"
        if unconfirmed:
            note += f"，其余 {unconfirmed} 节可在工作台查看状态"
        if not is_active():
            note = f"已到运行时长上限。{note}"
        report("done", message=note)
    log("本轮结束")


def _cli_main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", default="required", choices=["required", "elective", "both"])
    ap.add_argument("--max-hours", type=float, default=20)
    ap.add_argument("--start-index", type=int, default=0)
    ap.add_argument("--start-text", default="")
    ap.add_argument("--chapter-ids", type=lambda value: value.split(","))
    ap.add_argument("--slow", action="store_true")
    a = ap.parse_args()
    run(phase=a.phase, max_hours=a.max_hours, start_index=a.start_index, start_text=a.start_text,
        chapter_ids=a.chapter_ids)


if __name__ == "__main__":
    _cli_main()
