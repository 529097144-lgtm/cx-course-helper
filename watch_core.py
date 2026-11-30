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
import quiz_web
import quiz_smart
import videoquiz

WORK = os.environ.get("DSH_CX_WORKDIR") or os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(WORK, "state.json")
LOG = os.path.join(WORK, "run.log")
SHOTS = os.path.join(WORK, "shots")
COURSE = {
    "courseId": os.environ.get("DSH_CX_COURSE_ID", ""),
    "clazzid": os.environ.get("DSH_CX_CLAZZID", ""),
    "enc": os.environ.get("DSH_CX_ENC", ""),
    "cpi": os.environ.get("DSH_CX_CPI", ""),
    "host": os.environ.get("DSH_CX_MOOC_HOST", "mooc1-3.chaoxing.com"),
}


LOG_FN = None
STOP = {"flag": False}


def should_stop():
    return bool(STOP.get("flag"))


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
            "pending_verify": [], "empty": [], "taskpoints": 0}


def load_state():
    """读进度；文件损坏时备份为 .corrupt 并返回空进度（不让损坏文件被当成空进度静默覆盖）。"""
    st = _empty_state()
    if os.path.exists(STATE):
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
    """原子写：先写临时文件再替换，避免写一半断电留下坏文件。"""
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, STATE)


def chapter_url(chid):
    return (f"https://{COURSE.get('host') or 'mooc1-3.chaoxing.com'}/mooc-ans/mycourse/studentstudy?chapterId={chid}"
            f"&courseId={COURSE['courseId']}&clazzid={COURSE['clazzid']}&enc={COURSE['enc']}")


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
      return {t: v.currentTime, dur: v.duration, paused: v.paused, ended: v.ended, rs: v.readyState};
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
      if (!v.__autoResume) {
        v.__autoResume = true;
        v.addEventListener('pause', function(){
          if (!v.ended && v.currentTime < (v.duration || 1e9) - 1) {
            setTimeout(function(){ try { v.play(); } catch(e) {} }, 200);
          }
        });
      }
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
        last_t = -1
        stall = 0
        while True:
            if should_stop():
                log(f"{tag} 收到停止指令，放弃当前视频")
                return durs
            time.sleep(3.5)
            st = video_state(page, k)
            if st is None:
                break
            t, dur = st.get("t") or 0, st.get("dur")
            if st.get("ended") or (dur and t >= dur - 0.8):
                # 可能是分段视频：等几秒看是否自动切到下一段
                time.sleep(3.5)
                st2 = video_state(page, k)
                if st2 and not st2.get("ended") and (st2.get("t") or 0) < ((st2.get("dur") or 1e9) - 1):
                    last_t = st2.get("t") or 0
                    stall = 0
                    continue
                break
            try:
                if videoquiz.handle_popup(page, log=log):
                    time.sleep(1.0)
                    continue
            except Exception as e:
                log(f"{tag} 弹题处理异常：{e!r}")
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
        st = video_state(page, k)
        if st and st.get("dur"):
            durs.append(st["dur"])
            log(f"{tag} 视频{k+1} 完成：{int(st['dur']//60)}分{int(st['dur']%60)}秒")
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
      failed  明确失败
      unknown 结果无法确认（不写进度，下次再试）
    """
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
        if count_videos(page) > 0:
            durs = watch_videos(page, tag=f"{tag}/{name}")
            total_dur += sum(durs)
            results.append((name, f"video x{len(durs)} {int(sum(durs))}s"))
            if not durs:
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
    if any("测验" in t["text"] for t in tabs):
        quiz_status = "failed"
        for attempt in range(3):
            for tb in tabs:
                if "测验" in tb["text"]:
                    switch_tab(page, tb["i"])
                    time.sleep(1.6)
                    break
            dismiss_dialogs(page)
            quiz_ok, quiz_score, quiz_note = quiz_smart.do_quiz_smart(
                page, tag=f"{tag}/q{attempt+1}", max_attempts=14, log=log)
            results.append(("测验", f"try{attempt+1} ok={quiz_ok} score={quiz_score} {quiz_note[:50]}"))
            if quiz_ok and (quiz_score is None or quiz_score >= 60):
                quiz_status = "done"
                break
            log(f"{tag} 测验未通过（score={quiz_score}），重做")
            time.sleep(2)
        if quiz_status != "done":
            problems.append(f"测验未确认通过（score={quiz_score}）")
    info = {"results": results, "duration": total_dur,
            "quiz_score": quiz_score, "quiz_status": quiz_status, "problems": problems}
    if problems:
        return "unknown", info
    return "done", info


def reconnect_page(page):
    """CDP 连接断了之后重新连上同一个标签页（找不到就随便挑一个 page）。"""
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
        pages = [t for t in cdp.list_targets() if t.get("type") == "page"]
    except Exception:
        pages = []
    if target and any(t.get("id") == target.get("id") for t in pages):
        return cdp.Page(target=target)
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


def run(phase="required", max_hours=20, start_index=0, log_fn=None, start_text=""):
    global LOG_FN
    LOG_FN = log_fn
    args = argparse.Namespace(phase=phase, max_hours=max_hours, start_index=start_index, slow=True)

    os.makedirs(SHOTS, exist_ok=True)
    log(f"工作目录：{WORK}")
    chapters = json.loads(open(os.path.join(WORK, "chapters_raw.json"), encoding="utf-8").read())
    if not chapters:
        log("章节数据为空：请先在「登录与课程」页点「③ 抓取课程章节」")
        return
    # 去重、按顺序
    seen = set()
    chs = []
    for c in chapters:
        if not c.get("chapterId") or c["chapterId"] in seen:
            continue
        seen.add(c["chapterId"])
        chs.append(c)
    for c in chs:
        # 学习通左侧树里的节点文字带「未完成任务点数」前缀，如 "2 1.5.4 初起火灾扑救的原则"
        # 不清掉会把 "2" 当成章节编号，导致分类错误、起始章节也匹配不到
        raw_text = str(c.get("text") or "")
        t = re.sub(r"^\s*\d+\s+", "", raw_text).strip()
        if t:
            c["text"] = t
        m = re.search(r"(\d+(?:\.\d+)*)", t)
        c["no"] = m.group(1) if m else ""
        parts = c["no"].split(".") if c["no"] else []
        c["kind"] = "other"
        # 两级编号也可能是真章节（不同课程层级不同），只要带编号且以 1/2 开头就先纳入
        if len(parts) >= 2:
            if parts[0] == "1":
                c["kind"] = "required"
            elif parts[0] == "2":
                c["kind"] = "elective"
    required = [c for c in chs if c["kind"] == "required"]
    elective = [c for c in chs if c["kind"] == "elective"]
    log(f"章节数：必修 {len(required)}，选修 {len(elective)}")

    st = load_state()
    done = set(st["required_done"]) | set(st["elective_done"])
    empty = set(st.get("empty") or [])
    todo = []
    if args.phase in ("required", "both"):
        todo += [c for c in required if c["chapterId"] not in done and c["chapterId"] not in empty]
    if args.phase in ("elective", "both"):
        elect = [c for c in elective if c["chapterId"] not in done and c["chapterId"] not in empty]
        # 「只刷选修」时按需求只取前 10 章；「全部」时不截断
        todo += elect[:10] if args.phase == "elective" else elect
    if start_text:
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
    elif start_index > 0:
        todo = todo[start_index:]
        log(f"跳过前 {start_index} 个章节")
    log(f"待处理章节 {len(todo)} 个")
    if not todo:
        log("没有需要处理的章节（可能已全部完成或章节数据不对）")
        return

    # 选一个专用标签页（优先已有 studentstudy/studentcourse 页）
    page = None
    for key in ("studentstudy", "studentcourse?courseId="):
        t = cdp.find_page(url_part=key)
        if t:
            page = cdp.Page(target=t)
            break
    if page is None:
        for t in cdp.list_targets():
            if t.get("type") == "page":
                page = cdp.Page(target=t)
                break
    if page is None:
        raise SystemExit("no page target")
    log("专用标签页: " + str(page.target.get("id")) + " url=" + str(page.target.get("url"))[:80])

    def _mark_done(c):
        key = "required_done" if c["kind"] == "required" else "elective_done"
        cur = load_state()
        if c["chapterId"] not in cur[key]:
            cur[key].append(c["chapterId"])
        cur["pending_verify"] = [x for x in (cur.get("pending_verify") or [])
                                 if x.get("chapterId") != c["chapterId"]]
        if c["chapterId"] in (cur.get("locked") or []):
            cur["locked"].remove(c["chapterId"])
        cur["taskpoints"] = len(cur["required_done"]) + len(cur["elective_done"])
        save_state(cur)
        return cur

    def _mark_pending(c, status, info):
        cur = load_state()
        cur.setdefault("pending_verify", [])
        cur["pending_verify"] = [x for x in cur["pending_verify"] if x.get("chapterId") != c["chapterId"]]
        cur["pending_verify"].append({
            "chapterId": c["chapterId"], "text": c["text"], "status": status,
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "info": json.dumps(info, ensure_ascii=False)[:300] if not isinstance(info, str) else info[:300],
        })
        save_state(cur)

    log("开始刷课")
    start = time.time()
    for i, c in enumerate(todo):
        if should_stop():
            log("收到停止指令，退出")
            return
        if time.time() - start > args.max_hours * 3600:
            log("达到最大运行时长，停止")
            break
        tag = f"[{i+1}/{len(todo)} {c['no']}]"
        log(f"{tag} 开始：{c['text']}")
        try:
            status, info, page = handle_chapter_safe(page, c["chapterId"], c["text"], tag=tag)
        except Exception as e:
            log(f"{tag} 异常：{e!r}")
            with open(os.path.join(WORK, "crash.log"), "a", encoding="utf-8") as f:
                f.write(f"{tag} {traceback.format_exc()}\n")
            status, info = "failed", "exception"
        if status == "locked":
            cur = load_state()
            cur.setdefault("locked", [])
            if c["chapterId"] not in cur["locked"]:
                cur["locked"].append(c["chapterId"])
            save_state(cur)
            log(f"{tag} 已加入待重试（锁定），本轮先停，转入等待循环")
            break
        if status == "done":
            cur = _mark_done(c)
            log(f"{tag} 完成：{json.dumps(info, ensure_ascii=False)[:200]}")
        elif status == "empty":
            cur = load_state()
            cur.setdefault("empty", [])
            if c["chapterId"] not in cur["empty"]:
                cur["empty"].append(c["chapterId"])
            save_state(cur)
            log(f"{tag} 无任务点内容（父章节/空页），记下跳过")
        else:
            _mark_pending(c, status, info)
            log(f"{tag} {status}（未确认完成，未写入进度）：{str(info)[:200]}")
        save_state(load_state())
        gap = 30
        log(f"{tag} 等待 {gap}s 再进入下一节")
        time.sleep(gap)
    # 一轮结束：按课程顺序等待下一个未完成章节开放（每 3 分钟探测一次）
    fail_count = {}
    while time.time() - start < args.max_hours * 3600:
        if should_stop():
            log("收到停止指令，退出等待循环")
            return
        st = load_state()
        done_ids = set(st["required_done"]) | set(st["elective_done"])
        empty_ids = set(st.get("empty") or [])
        pending = [c for c in todo if c["chapterId"] not in done_ids and c["chapterId"] not in empty_ids]
        if not pending:
            break
        # 轮转：优先试没连续失败过的章节，避免死磕一个不加载的章节
        c = None
        for cand in pending:
            if fail_count.get(cand["chapterId"], 0) < 2:
                c = cand
                break
        if c is None:
            fail_count.clear()
            c = pending[0]
        tag = f"[wait {c['no']}]"
        log(f"{tag} 探测：{c['text']}")
        try:
            status, info, page = handle_chapter_safe(page, c["chapterId"], c["text"], tag=tag)
        except Exception as e:
            log(f"{tag} 异常：{e!r}")
            time.sleep(30)
            continue
        if status == "locked":
            log(f"{tag} 未开放，3 分钟后再试")
            time.sleep(180)
            continue
        if status == "empty":
            cur = load_state()
            cur.setdefault("empty", [])
            if c["chapterId"] not in cur["empty"]:
                cur["empty"].append(c["chapterId"])
            save_state(cur)
            log(f"{tag} 无任务点内容，跳过")
            continue
        if status == "done":
            cur = _mark_done(c)
            log(f"{tag} 完成（累计必修 {len(cur['required_done'])} 节）")
        else:
            _mark_pending(c, status, info)
            fail_count[c["chapterId"]] = fail_count.get(c["chapterId"], 0) + 1
            log(f"{tag} {status}（未确认完成）：{str(info)[:120]}，换下一节再试")
            time.sleep(5)
    log("本轮结束")


def _cli_main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", default="required", choices=["required", "elective", "both"])
    ap.add_argument("--max-hours", type=float, default=20)
    ap.add_argument("--start-index", type=int, default=0)
    ap.add_argument("--start-text", default="")
    ap.add_argument("--slow", action="store_true")
    a = ap.parse_args()
    run(phase=a.phase, max_hours=a.max_hours, start_index=a.start_index, start_text=a.start_text)


if __name__ == "__main__":
    _cli_main()
