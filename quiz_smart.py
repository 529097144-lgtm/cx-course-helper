# -*- coding: utf-8 -*-
"""带自纠错的章节测验：LLM 先答，提交后读 ✓/✗，再按候选组合逐个改错题重提。

关键改进（2026-11-30）：
- 多选题不再「反复全选」：第一次由 LLM 作答，之后按 选项数-1 → 1 的组合逐个尝试
  （全选放最后兜底），且逐个题目记录已试过的组合，跨多次「重做」也不会从头再来。
- 「重做」后如果拿不到 ✓/✗ 标记，就按候选表推进，而不是重复同一个答案。
"""
import hashlib
import itertools
import time

import quiz_web

# key -> {"tried": set(frozenset), "cands": [[j,...], ...], "ptr": 0}
_STATE = {}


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
            return (l3.contentDocument.body.innerText||'').slice(0, 800);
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


def _js_click_confirm(page):
    """用 DOM click 点掉弹窗里的 确定/确认（不依赖坐标，避免按钮在视口外点不到）。"""
    try:
        return page.eval(quiz_web.js("""
          let n = 0;
          const cands = Array.from(DOC.querySelectorAll('a,button,span,div')).filter(function(el){
            const t = (el.innerText || '').trim();
            return (t === '确定' || t === '确认');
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
          return t === '提交' && r.width > 0 && r.height > 0;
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
              return t === '确定' && r.width > 0 && r.height > 0;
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
        if "未达到及格线" not in txt and "请重做" not in txt:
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
              return t === '确定' && r.width > 0 && r.height > 0;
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


# ---------------- 候选答案 ----------------

def _qkey(q):
    h = hashlib.md5((q.get("stem") or "").encode("utf-8")).hexdigest()[:12]
    return f"{h}:{len(q.get('opts') or [])}"


def _is_judge(q):
    opts = q.get("opts") or []
    return len(opts) == 2 and all(o.get("type") == "radio" for o in opts) \
        and {o.get("label") for o in opts} == {"对", "错"}


def _is_multi(q):
    opts = q.get("opts") or []
    return bool(opts) and opts[0].get("type") == "checkbox"


def _build_cands(q):
    n = len(q.get("opts") or [])
    if _is_judge(q):
        return [[0], [1]]
    if _is_multi(q):
        cands = []
        # 先按「选 k 个」从 n-1 递减到 1（LLM 已经试过全选，这里不再重复）
        for k in range(n - 1, 0, -1):
            for comb in itertools.combinations(range(n), k):
                cands.append(list(comb))
        cands.append(list(range(n)))  # 全选兜底
        return cands
    return [[j] for j in range(n)]


def _state_for(q):
    key = _qkey(q)
    st = _STATE.get(key)
    if st is None:
        cur = frozenset(o["j"] for o in (q.get("opts") or []) if o.get("checked"))
        st = {"tried": {cur} if cur else set(), "cands": _build_cands(q), "ptr": 0}
        _STATE[key] = st
    return st


def _next_combo(q):
    """返回下一个没试过的组合；试完了就从头再来一圈。"""
    st = _state_for(q)
    cands = st["cands"]
    for _ in range(len(cands) + 1):
        if st["ptr"] >= len(cands):
            st["ptr"] = 0
            st["tried"] = set()
        c = cands[st["ptr"]]
        st["ptr"] += 1
        fs = frozenset(c)
        if fs not in st["tried"]:
            st["tried"].add(fs)
            return c
    return cands[0]


def _apply_combo(page, q, want):
    want = set(want)
    changed = 0
    for o in q.get("opts") or []:
        should = o["j"] in want
        if bool(o.get("checked")) != bool(should):
            quiz_web.click_option_real(page, q["idx"], o["j"], want=should)
            changed += 1
    return changed


def _adjust(page, questions, marks):
    """按 ✓/✗ 推进错题；没有标记信息时也推进（避免重复同一答案）。"""
    wrong = set()
    for m in marks or []:
        if not m.get("ok"):
            wrong.add(m.get("idx"))
    # 填空/简答题单独处理：换 LLM 答案重填
    fill_wrong = [q for q in questions if q.get("kind") == "fill" and q.get("idx") in wrong]
    changed = _retry_fill(page, fill_wrong, log=None)
    for q in questions:
        if q.get("kind") == "fill":
            continue
        idx = q.get("idx")
        if marks and idx not in wrong:
            continue  # 标记说这题对了，不动
        if not marks:
            # 没有标记：只推进多选题/判断题这类「容易全选错」的，单选保持
            if not (_is_multi(q) or _is_judge(q)):
                continue
        if not q.get("opts"):
            continue
        want = _next_combo(q)
        changed += _apply_combo(page, q, want)
    return changed


def _retry_fill(page, wrong_questions, log=None):
    """填空/简答题被判错后，让 LLM 换一个答案重填。返回改动数。"""
    import llm
    if not wrong_questions:
        return 0
    base_prompt = getattr(quiz_web, "LAST_PROMPT", None) or ""
    if not base_prompt:
        # 本进程还没走过 solve_quiz（比如续做/重试）：现场 OCR 一遍重建提示词
        try:
            questions_now = quiz_web.get_questions(page)
            _path, lines = quiz_web.ocr_quiz(page, tag="refill")
            base_prompt = quiz_web.build_quiz_prompt(questions_now, lines)
        except Exception:
            return 0
    hint = "\n\n注意：以下题目上次的答案被判错了，请换一个答案重新作答（只输出 JSON 数组）：\n"
    for q in wrong_questions:
        prev = [f.get("value") or "" for f in (q.get("fills") or [])]
        hint += f"第{q['idx']+1}题 上次答案：{prev}\n"
    try:
        answers = llm.answer_quiz(base_prompt + hint)
    except Exception as e:
        if log:
            log(f"填空重答失败：{e}")
        return 0
    changed = 0
    for a in answers or []:
        try:
            idx = int(a.get("no")) - 1
        except Exception:
            continue
        q = next((x for x in wrong_questions if x["idx"] == idx), None)
        if not q:
            continue
        ans = [str(x).strip() for x in (a.get("ans") or []) if str(x).strip()]
        for j, text in enumerate(ans[:len(q.get("fills") or [])]):
            try:
                quiz_web.set_fill_value(page, q["idx"], j, text)
                changed += 1
            except Exception:
                pass
    return changed


def reset_state():
    _STATE.clear()


def do_quiz_smart(page, tag="", max_attempts=12, log=None):
    """返回 (ok, score, note)。ok=已完成/通过。"""
    log = log or (lambda m: None)
    for attempt in range(max_attempts):
        qs = quiz_web.get_questions(page)
        if not qs:
            return False, None, "no questions"
        has_sel = any(o.get("checked") for q in qs for o in (q.get("opts") or []))
        marks0 = read_marks(page) if attempt == 0 else []
        resumed = bool(has_sel) or bool(marks0) or any(_qkey(q) in _STATE for q in qs)
        if attempt == 0 and not resumed:
            ok, info = quiz_web.solve_quiz(page, tag=f"{tag}_a0")
            if not ok:
                return False, None, f"solve failed: {info}"
        else:
            dismiss_modal(page)
            time.sleep(0.6)
            qs = quiz_web.get_questions(page) or qs
            marks = read_marks(page)
            changed = _adjust(page, qs, marks)
            log(f"{tag} 第{attempt + 1}次：按候选表调整了 {changed} 个选项（{'有' if marks else '无'}对错标记）")
            time.sleep(0.6)
        if not click_submit(page):
            return False, None, "no submit button"
        time.sleep(3.5)
        text = page_state_text(page)
        if "未达到及格线" in text or "请重做" in text:
            log(f"{tag} 第{attempt + 1}次未通过")
            dismiss_modal(page)
            time.sleep(0.8)
            continue
        score = _parse_score(text)
        if "已完成" in text or (score is not None and score >= 60):
            return True, score, "已完成"
        return True, score, (text[:80] or "submitted")
    return False, None, "attempts exhausted"
