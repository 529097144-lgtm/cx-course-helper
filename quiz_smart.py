# -*- coding: utf-8 -*-
"""章节测验的答题、结果确认和错题重答。"""
import time

import llm
import quiz_web


def read_marks(page):
    """返回 [{"idx","ok","wrong"}, ...]，从 review 页的 i.fr.dui / i.fr.cuo 读。"""
    return page.eval(quiz_web.js("""
    const qs = Array.from(DOC.querySelectorAll('.TiMu'));
    return qs.map(function(q, i){
      const dui = q.querySelector('i.fr.dui');
      const cuo = q.querySelector('i.fr.cuo');
      return {idx: i, ok: !!dui, wrong: !!cuo};
    });
    """)) or []


def page_state_text(page):
    try:
        return page.eval("""
        (() => {
          try {
            const l1 = document.getElementById('iframe');
            const l2 = l1.contentDocument.querySelector('iframe');
            const l3 = l2.contentDocument.querySelector('iframe');
            const d = l3.contentDocument;
            const walker = d.createTreeWalker(d.body, NodeFilter.SHOW_TEXT);
            const visible = [];
            for (let node = walker.nextNode(); node; node = walker.nextNode()) {
              const parent = node.parentElement;
              if (parent && !parent.closest('.TiMu') && parent.getClientRects().length
                  && d.defaultView.getComputedStyle(parent).visibility === 'visible') {
                const text = node.textContent.trim();
                if (text) visible.push(text);
              }
            }
            return visible.join(String.fromCharCode(10)).slice(0, 2000);
          } catch(e) { return ''; }
        })()
        """) or ""
    except Exception:
        return ""


def _parse_score(text):
    import re
    m = re.search(r"本次成绩[:：]\s*([0-9.]+)", text or "")
    if m:
        try:
            return float(m.group(1))
        except Exception:
            return None
    return None


def _is_failed(text):
    return "未达到及格线" in text or "请重做" in text


def _js_click_confirm(page):
    """用 DOM click 点掉弹窗里的 确定/确认（不依赖坐标，避免按钮在视口外点不到）。"""
    try:
        return page.eval(quiz_web.js("""
          let n = 0;
          const cands = Array.from(DOC.querySelectorAll('a,button,span,div')).filter(function(el){
            const t = (el.innerText || '').trim();
            return !el.closest('.TiMu') && (t === '确定' || t === '确认');
          });
          cands.forEach(function(el){
            if (el.getBoundingClientRect().width > 0) { try { el.click(); n++; } catch(e) {} }
          });
          return n;
        """))
    except Exception:
        return 0


def click_submit(page):
    """真实点击可见的 提交 按钮，再点确认弹窗的 确定。"""
    pos = page.eval("""
    (() => {
      try {
        const l1 = document.getElementById('iframe');
        const l2 = l1.contentDocument.querySelector('iframe');
        const l3 = l2.contentDocument.querySelector('iframe');
        const d = l3.contentDocument;
        const cands = Array.from(d.querySelectorAll('a')).filter(function(el){
          const t = (el.innerText||'').trim();
          const r = el.getBoundingClientRect();
          return !el.closest('.TiMu') && t === '提交' && r.width > 0 && r.height > 0;
        });
        if (!cands.length) return null;
        const el = cands[cands.length-1];
        el.scrollIntoView({block:'center'});
        const r1 = l1.getBoundingClientRect(), r2 = l2.getBoundingClientRect(), r3 = l3.getBoundingClientRect();
        const rr = el.getBoundingClientRect();
        return {x: r1.x+r2.x+r3.x+rr.x+rr.width/2, y: r1.y+r2.y+r3.y+rr.y+rr.height/2};
      } catch(e) { return null; }
    })()
    """)
    if not pos:
        return False
    quiz_web.real_click(page, pos["x"], pos["y"])
    time.sleep(1.8)
    for _ in range(3):
        if _js_click_confirm(page):
            time.sleep(1.0)
        conf = page.eval("""
        (() => {
          try {
            const l1 = document.getElementById('iframe');
            const l2 = l1.contentDocument.querySelector('iframe');
            const l3 = l2.contentDocument.querySelector('iframe');
            const d = l3.contentDocument;
            const cands = Array.from(d.querySelectorAll('a')).filter(function(el){
              const t = (el.innerText||'').trim();
              const r = el.getBoundingClientRect();
              return !el.closest('.TiMu') && t === '确定' && r.width > 0 && r.height > 0;
            });
            if (!cands.length) return null;
            const el = cands[cands.length-1];
            const r1 = l1.getBoundingClientRect(), r2 = l2.getBoundingClientRect(), r3 = l3.getBoundingClientRect();
            const rr = el.getBoundingClientRect();
            return {x: r1.x+r2.x+r3.x+rr.x+rr.width/2, y: r1.y+r2.y+r3.y+rr.y+rr.height/2};
          } catch(e) { return null; }
        })()
        """)
        if not conf:
            break
        quiz_web.real_click(page, conf["x"], conf["y"])
        time.sleep(1.2)
    return True


def dismiss_modal(page):
    """关掉“未达到及格线，请重做”弹窗（点确定）。"""
    for _ in range(3):
        txt = page_state_text(page)
        if not _is_failed(txt):
            return False
        if _js_click_confirm(page):
            time.sleep(1.2)
            continue
        p2 = page.eval("""
        (() => {
          try {
            const l1 = document.getElementById('iframe');
            const l2 = l1.contentDocument.querySelector('iframe');
            const l3 = l2.contentDocument.querySelector('iframe');
            const d = l3.contentDocument;
            const cands = Array.from(d.querySelectorAll('a')).filter(function(el){
              const t = (el.innerText||'').trim();
              const r = el.getBoundingClientRect();
              return !el.closest('.TiMu') && t === '确定' && r.width > 0 && r.height > 0;
            });
            if (!cands.length) return null;
            const el = cands[cands.length-1];
            const r1 = l1.getBoundingClientRect(), r2 = l2.getBoundingClientRect(), r3 = l3.getBoundingClientRect();
            const rr = el.getBoundingClientRect();
            return {x: r1.x+r2.x+r3.x+rr.x+rr.width/2, y: r1.y+r2.y+r3.y+rr.y+rr.height/2};
          } catch(e) { return null; }
        })()
        """)
        if not p2:
            return False
        quiz_web.real_click(page, p2["x"], p2["y"])
        time.sleep(1.2)
    return True


def _wrong_indices(page):
    marks = read_marks(page)
    return ({m["idx"] for m in marks if m.get("wrong")} or None) if isinstance(marks, list) else None


def do_quiz_smart(page, tag="", max_attempts=3, log=None, *, review_on_error=False):
    """按已配置的答题方式尝试测验，并等待平台给出结果。"""
    log = log or (lambda message: None)
    attempts = 1 if review_on_error else max_attempts
    text = page_state_text(page)
    score = _parse_score(text)
    rejected = _is_failed(text) or (score is not None and score < 60)
    if not rejected and ("已完成" in text or score is not None):
        return True, score, "平台已确认结果"
    earlier_answers = None if llm.has_quiz_api() else []
    if earlier_answers is not None:
        log(f"{tag} 未配置 API Key，使用本地答题")
    wrong = _wrong_indices(page)
    previous = None
    if rejected or wrong:
        if review_on_error:
            return False, score, "上一次测验未通过"
        questions = quiz_web.get_questions(page)
        if isinstance(questions, list) and questions:
            previous = quiz_web.current_answers(questions)
        dismiss_modal(page)

    reason = "未完成测验"
    for attempt in range(attempts):
        if attempt:
            log(f"{tag} 测验第 {attempt + 1}/{attempts} 次尝试，上次结果：{reason}")
            time.sleep(0.8)
        ok, info = quiz_web.solve_quiz(page, tag=tag, only=wrong, previous=previous,
                                       earlier_answers=earlier_answers)
        if not ok:
            reason = str(info)
            continue
        if earlier_answers is not None and info["answers"] in [*earlier_answers, previous]:
            reason = "当前答卷没有可用的新答案"
            continue
        if earlier_answers is None and previous == info["answers"]:
            reason = "AI 返回了和上次相同的答案"
            continue
        if not click_submit(page):
            reason = "找不到测验提交按钮"
            continue
        for _ in range(12):
            time.sleep(0.75)
            text = page_state_text(page)
            score = _parse_score(text)
            if _is_failed(text) or "已完成" in text or score is not None:
                break
        if not _is_failed(text) and not (score is not None and score < 60):
            if "已完成" in text or score is not None:
                return True, score, "平台已确认结果"
            return False, score, "提交后未收到平台结果"
        reason = "测验未通过"
        if attempt + 1 == attempts:
            break
        wrong = _wrong_indices(page)
        if earlier_answers is not None and previous is not None:
            earlier_answers.append(previous)
        previous = info["answers"]
        dismiss_modal(page)
    return False, score, reason if review_on_error else f"测验尝试结束：{reason}"
