# -*- coding: utf-8 -*-
"""学习通 web 端章节测验（work 模块）答题：读题(OCR)+LLM 作答。

页面层级：studentstudy -> #iframe(cards) -> iframe(work/index) -> iframe(api/work)
"""
import base64
import json
import os
import re
import subprocess
import sys
import time

import cdp
import llm

LAST_PROMPT = None
OCR_PS1 = os.environ.get("DSH_CX_OCR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "ocr.ps1")
WORK = os.path.dirname(os.path.abspath(__file__))
SHOTS = os.path.join(WORK, "shots")


def _ocr_image(path):
    lines = []
    for attempt in range(3):
        try:
            os.makedirs(SHOTS, exist_ok=True)
            if not os.path.exists(OCR_PS1):
                return []
            out = os.path.join(SHOTS, "_ocr_out.txt")
            subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                            "-File", OCR_PS1, "-Path", path, "-OutFile", out],
                           capture_output=True, timeout=180)
            for line in open(out, encoding="utf-8"):
                parts = line.rstrip("\n").split("\t")
                if len(parts) >= 2 and parts[0] == "LINE":
                    lines.append(parts[1])
            if lines:
                return lines
        except Exception:
            time.sleep(1.0)
    return lines


# 统一的 JS 包装：拿到最内层 quiz document，然后执行 body（body 里可用 DOC/WIN）
_JS = """
(() => {
  const l1 = document.getElementById('iframe');
  if (!l1 || !l1.contentDocument) return {__err: 'no l1'};
  const l2 = l1.contentDocument.querySelector('iframe');
  if (!l2 || !l2.contentDocument) return {__err: 'no l2'};
  const l3 = l2.contentDocument.querySelector('iframe');
  if (!l3 || !l3.contentDocument) return {__err: 'no l3'};
  const DOC = l3.contentDocument;
  const WIN = l3.contentWindow;
  return (function(DOC, WIN, document, window) {
%s
  })(DOC, WIN, DOC, WIN);
})()
"""


def js(body):
    return _JS % body


JS_FIND_WORK = js("""
  return {ok: true, title: DOC.title, url: WIN.location.href.slice(0, 150),
          text: (DOC.body.innerText || '').slice(0, 80)};
""")


def chain_ok(page):
    return page.eval(JS_FIND_WORK)


def get_questions(page):
    body = """
  const qs = Array.from(DOC.querySelectorAll('.TiMu'));
  return qs.map(function(q, i) {
    const stemEl = q.querySelector('.Zy_TItle .font-cxsecret') || q.querySelector('.Zy_TItle');
    const lis = Array.from(q.querySelectorAll('li'));
    const fills = Array.from(q.querySelectorAll('textarea, input[type=text]')).map(function(el, j) {
      return {j: j, tag: el.tagName, value: (el.value || '')};
    });
    return {
      idx: i,
      kind: fills.length ? 'fill' : (lis.length ? 'choice' : 'unknown'),
      fills: fills,
      stem: stemEl ? stemEl.innerText.trim() : '',
      opts: lis.map(function(li, j) {
        const inp = li.querySelector('input');
        const lbl = li.querySelector('label');
        const aft = li.querySelector('a.after');
        return {
          j: j,
          type: inp ? inp.type : '',
          name: inp ? inp.name : '',
          value: inp ? inp.value : '',
          label: lbl ? lbl.innerText.trim() : '',
          text: aft ? aft.innerText.trim() : (li.innerText || '').trim(),
          checked: inp ? !!inp.checked : false
        };
      })
    };
  });
"""
    return page.eval(js(body))


def _fill_inputs_js(qvar="q"):
    return f"""
      Array.from(%s.querySelectorAll('textarea, input[type=text]')).map(function(el, j) {{
        return {{j: j, tag: el.tagName, value: (el.value || '')}};
      }})
    """ % qvar


def set_fill_value(page, qidx, input_idx, text):
    """把第 qidx 题的填空/简答输入框（第 input_idx 个）填上 text。"""
    body = """
      const qs = Array.from(DOC.querySelectorAll('.TiMu'));
      const q = qs[%d];
      if (!q) return 'no question';
      const fills = Array.from(q.querySelectorAll('textarea, input[type=text]'));
      const el = fills[%d];
      if (!el) return 'no input';
      el.focus();
      try {
        const setter = Object.getOwnPropertyDescriptor(el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype, 'value').set;
        setter.call(el, %s);
      } catch (e) {
        el.value = %s;
      }
      el.dispatchEvent(new Event('input', {bubbles: true}));
      el.dispatchEvent(new Event('change', {bubbles: true}));
      el.dispatchEvent(new KeyboardEvent('keyup', {bubbles: true}));
      return {ok: true, len: (el.value || '').length};
    """ % (qidx, input_idx, repr(text), repr(text))
    return page.eval(js(body))


def click_option(page, qidx, opt_idx):
    body = """
  const qs = Array.from(DOC.querySelectorAll('.TiMu'));
  const q = qs[%d];
  if (!q) return 'no question';
  const lis = Array.from(q.querySelectorAll('li'));
  const li = lis[%d];
  if (!li) return 'no option';
  li.scrollIntoView({block: 'center'});
  li.click();
  const inp = li.querySelector('input');
  return {checked: inp ? !!inp.checked : null};
""" % (qidx, opt_idx)
    return page.eval(js(body))


def iframe_pos(page):
    return page.eval("""
    (() => {
      const l1 = document.getElementById('iframe');
      const l2 = l1.contentDocument.querySelector('iframe');
      const l3 = l2.contentDocument.querySelector('iframe');
      const r1 = l1.getBoundingClientRect();
      const r2 = l2.getBoundingClientRect();
      const r3 = l3.getBoundingClientRect();
      return {x: r1.x + r2.x + r3.x, y: r1.y + r2.y + r3.y, w: r3.width, h: r3.height};
    })()
    """)


def ocr_quiz(page, tag="quiz"):
    """把 quiz 区域分片截取并 OCR，返回 (路径, 文本行列表)。"""
    # tag 里可能含 /（如 1.4.2/q1），直接拼文件名会变成多级目录写不进去
    safe = re.sub(r"[^0-9A-Za-z_.-]+", "_", str(tag)) or "quiz"
    os.makedirs(SHOTS, exist_ok=True)
    try:
        page.eval("window.scrollTo(0, 0); 'ok'")
    except Exception:
        pass
    time.sleep(0.4)
    pos = iframe_pos(page)
    x = max(0, pos["x"])
    y = max(0, pos["y"])
    w = pos["w"]
    h = min(pos["h"], 4200)
    lines = []
    part = 620
    y0 = 0
    first_path = None
    while y0 < h:
        ph = min(part, h - y0)
        try:
            shot = page.send("Page.captureScreenshot", {
                "format": "png",
                "captureBeyondViewport": True,
                "clip": {"x": x, "y": y + y0, "width": w, "height": ph, "scale": 2}})
        except Exception:
            break
        path = os.path.join(SHOTS, f"{safe}_{int(time.time())}_{y0}.png")
        if first_path is None:
            first_path = path
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(base64.b64decode(shot["result"]["data"]))
        except Exception as e:
            print(f"截图写入失败：{path}: {e}", file=sys.stderr)
            y0 += ph
            continue
        lines.extend(_ocr_image(path))
        y0 += ph
    return first_path, lines


def build_quiz_prompt(questions, ocr_lines):
    parts = ["以下是 OCR 出的测验原文（可能有小错，供理解题干）：\n" + "\n".join(ocr_lines) + "\n"]
    parts.append("题目与选项（选项文字来自网页，可靠）：")
    for q in questions:
        parts.append(f"\n第{q['idx']+1}题 题干(网页文字是加密字体乱码，请以上面的 OCR 原文为准)：{q['stem']}")
        if q.get("kind") == "fill":
            n = len(q.get("fills") or [])
            parts.append(f"  （填空/简答题：共 {n} 个空，按空顺序给答案，每空一个字符串，如 [\"答案1\", \"答案2\"]；简答写要点即可）")
            continue
        for o in q["opts"]:
            parts.append(f"  {o['label']} {o['text']}")
        if all(o["type"] == "radio" and o["label"] in ("对", "错") for o in q["opts"]):
            parts.append("  （判断题：答案写 对/错）")
    parts.append("\n请给出每题答案，只输出 JSON 数组。")
    return "\n".join(parts)



def option_screen_pos(page, qidx, opt_idx):
    """返回某选项在顶层页面坐标里的中心点（先滚动到可见）。"""
    return page.eval("""
    (() => {
      const l1 = document.getElementById('iframe');
      const l2 = l1.contentDocument.querySelector('iframe');
      const l3 = l2.contentDocument.querySelector('iframe');
      const DOC = l3.contentDocument;
      const qs = Array.from(DOC.querySelectorAll('.TiMu'));
      const q = qs[%d];
      if (!q) return null;
      const lis = Array.from(q.querySelectorAll('li'));
      const li = lis[%d];
      if (!li) return null;
      try { DOC.documentElement.style.scrollBehavior = 'auto'; } catch(e) {}
      li.scrollIntoView({block: 'center', behavior: 'instant'});
      const r1 = l1.getBoundingClientRect();
      const r2 = l2.getBoundingClientRect();
      const r3 = l3.getBoundingClientRect();
      const rr = li.querySelector('input') ? li.querySelector('input').getBoundingClientRect() : li.getBoundingClientRect();
      return {x: r1.x + r2.x + r3.x + rr.x + rr.width/2,
              y: r1.y + r2.y + r3.y + rr.y + rr.height/2,
              top: r1.y + r2.y + r3.y + rr.y,
              bottom: r1.y + r2.y + r3.y + rr.y + rr.height,
              vh: window.innerHeight};
    })()
    """ % (qidx, opt_idx))


def real_click(page, x, y):
    page.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
    page.send("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1})
    page.send("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1})


def _option_checked(page, qidx, opt_idx):
    qs = get_questions(page)
    if qidx < len(qs) and opt_idx < len(qs[qidx]["opts"]):
        return bool(qs[qidx]["opts"][opt_idx]["checked"])
    return None


def click_option_real(page, qidx, opt_idx, want=None):
    """点击第 qidx 题的第 opt_idx 个选项，并把状态改成 want（None=切换）。

    优先用 DOM click（不受页面滚动/坐标换算影响），校验状态；失败再退回真实鼠标点击。
    多选题「取消勾选」也必须能生效——旧实现只校验「变成已选」，取消永远失败。
    """
    cur = _option_checked(page, qidx, opt_idx)
    target = (not cur) if want is None else bool(want)
    if cur == target:
        return {"checked": cur, "skipped": True}
    js_body = """
      const qs = Array.from(DOC.querySelectorAll('.TiMu'));
      const q = qs[%d];
      if (!q) return 'no q';
      const lis = Array.from(q.querySelectorAll('li'));
      const li = lis[%d];
      if (!li) return 'no li';
      const inp = li.querySelector('input');
      const before = inp ? inp.checked : null;
      try { if (inp) inp.click(); } catch(e) {}
      let after = inp ? inp.checked : null;
      if (before === after) { try { li.click(); } catch(e) {} }
      return {before: before, after: inp ? inp.checked : null};
    """ % (qidx, opt_idx)
    for attempt in range(4):
        try:
            page.eval(js(js_body))
        except Exception:
            pass
        time.sleep(0.35)
        if _option_checked(page, qidx, opt_idx) == target:
            return {"checked": target, "how": "js", "attempt": attempt + 1}
        # 退回真实鼠标
        try:
            pos = option_screen_pos(page, qidx, opt_idx)
            if pos:
                real_click(page, pos["x"], pos["y"])
                time.sleep(0.35)
                if _option_checked(page, qidx, opt_idx) == target:
                    return {"checked": target, "how": "mouse", "attempt": attempt + 1}
        except Exception:
            pass
        time.sleep(0.2)
    return {"checked": _option_checked(page, qidx, opt_idx), "err": "not reached", "want": target}


def solve_quiz(page, tag="quiz"):
    """读题+作答（不提交）。返回 (ok, info)。"""
    if not chain_ok(page).get("ok"):
        return False, f"no quiz chain: {chain_ok(page)}"
    questions = get_questions(page)
    if not questions:
        return False, "no questions"
    shot_path, ocr_lines = ocr_quiz(page, tag)
    prompt = build_quiz_prompt(questions, ocr_lines)
    answers = llm.answer_quiz(prompt)
    ans_map = {}
    for a in answers:
        ans_map[int(a["no"])] = [str(x).strip() for x in a["ans"]]
    clicked = []
    global LAST_PROMPT
    LAST_PROMPT = prompt
    for q in questions:
        target = ans_map.get(q["idx"] + 1, [])
        if q.get("kind") == "fill":
            answers = [str(x).strip() for x in target if str(x).strip()]
            for j, ans in enumerate(answers[:len(q.get("fills") or [])]):
                try:
                    r = set_fill_value(page, q["idx"], j, ans)
                    clicked.append((q["idx"] + 1, f"fill{j+1}", r))
                except Exception as e:
                    clicked.append((q["idx"] + 1, f"fill{j+1}", str(e)))
            continue
        for t in target:
            t = t.strip().upper()
            for o in q["opts"]:
                if o["type"] == "radio":
                    match = (o["label"] == t) or (o["value"] == "true" and t in ("对", "TRUE", "T")) or (
                        o["value"] == "false" and t in ("错", "FALSE", "F"))
                else:
                    match = (o["label"].upper() == t)
                if match:
                    r = click_option_real(page, q["idx"], o["j"], want=True)
                    clicked.append((q["idx"] + 1, o["label"], r))
                    break
    time.sleep(0.8)
    # 校验每题所选与答案一致；不一致就补点/取消
    for attempt in range(3):
        after = get_questions(page)
        bad = []
        for q in after:
            want = set(x.upper() for x in ans_map.get(q["idx"] + 1, []))
            sel = set()
            for o in q["opts"]:
                if o["checked"]:
                    sel.add(o["label"].upper() if o["type"] != "radio" else o["value"])
            if q["opts"] and all(o["type"] == "radio" and o["label"] in ("对", "错") for o in q["opts"]):
                want = set(("TRUE" if x in ("对", "对的对") else "FALSE") for x in want)
            if want != sel:
                bad.append((q["idx"], want, sel))
        if not bad:
            break
        for qidx, want, sel in bad:
            q = after[qidx]
            for o in q["opts"]:
                key = o["label"].upper() if o["type"] != "radio" else o["value"].upper()
                should = key in want
                if o["checked"] != should:
                    click_option_real(page, qidx, o["j"], want=should)
                    time.sleep(0.3)
        time.sleep(0.6)
    after = get_questions(page)
    def _q_answered(q):
        if q.get("kind") == "fill":
            return any((f.get("value") or "").strip() for f in (q.get("fills") or []))
        return any(o["checked"] for o in q["opts"])

    missing = [q["idx"] + 1 for q in after if not _q_answered(q)]
    return True, {"shot": shot_path, "answers": answers, "clicked": clicked, "missing": missing,
                  "questions": after}


def _find_submit_pos(page):
    return page.eval("""
    (() => {
      const l1 = document.getElementById('iframe');
      const l2 = l1.contentDocument.querySelector('iframe');
      const l3 = l2.contentDocument.querySelector('iframe');
      const DOC = l3.contentDocument;
      const r1 = l1.getBoundingClientRect();
      const r2 = l2.getBoundingClientRect();
      const r3 = l3.getBoundingClientRect();
      const cands = Array.from(DOC.querySelectorAll('a,button,[class*=btn]')).filter(function(el){
        const t = (el.innerText || '').trim();
        return t === '提交' || t === '提 交';
      });
      if (!cands.length) return null;
      const el = cands[0];
      el.scrollIntoView({block: 'center'});
      const rr = el.getBoundingClientRect();
      return {x: r1.x + r2.x + r3.x + rr.x + rr.width/2,
              y: r1.y + r2.y + r3.y + rr.y + rr.height/2,
              cls: String(el.className)};
    })()
    """)


def submit_quiz(page):
    """点“提交”，处理确认弹窗，返回提交后状态。"""
    pos = _find_submit_pos(page)
    if not pos:
        return {"ok": False, "err": "no submit button"}
    real_click(page, pos["x"], pos["y"])
    time.sleep(1.5)
    # 可能的确认框：在 iframe 内或顶层；先看 iframe 里有没有“确定”
    info = page.eval("""
    (() => {
      const out = [];
      try {
        const l1 = document.getElementById('iframe');
        const l2 = l1.contentDocument.querySelector('iframe');
        const l3 = l2.contentDocument.querySelector('iframe');
        const d = l3.contentDocument;
        d.querySelectorAll('a,button,span,div').forEach(function(el){
          const t = (el.innerText || '').trim();
          if (t === '确定' || t === '确认' || t === '提交') {
            const r = el.getBoundingClientRect();
            if (r.width > 0 && r.height > 0) out.push({text: t, x: r.x, y: r.y, w: r.width, h: r.height});
          }
        });
      } catch (e) {}
      const outer = [];
      document.querySelectorAll('a,button,span,div').forEach(function(el){
        const t = (el.innerText || '').trim();
        if (t === '确定' || t === '确认') {
          const r = el.getBoundingClientRect();
          if (r.width > 0 && r.height > 0 && r.top < window.innerHeight) outer.push({text: t, x: r.x, y: r.y, w: r.width, h: r.height});
        }
      });
      return {inner: out, outer: outer};
    })()
    """)
    return {"ok": True, "pos": pos, "dialogs": info}


def submit_current(page, timeout=90):
    """对当前已作答的测验点提交并确认，返回 (text, score)。"""
    page.eval(js("""
      try {
        if (typeof WIN.btnBlueSubmit === 'function') { WIN.btnBlueSubmit(); return 'called'; }
        const el = DOC.querySelector('.Btn_blue_1');
        if (el) { el.click(); return 'clicked'; }
        return 'not found';
      } catch(e) { return 'err ' + e.message; }
    """))
    time.sleep(1.6)
    page.eval(js("""
      const btns = Array.from(DOC.querySelectorAll('a,button,span,div')).filter(function(el){
        const t = (el.innerText || '').trim();
        return (t === '确定' || t === '确认') && el.getBoundingClientRect().width > 0;
      });
      if (btns.length) { btns[btns.length-1].click(); return 'confirmed'; }
      return 'no confirm';
    """))
    end = time.time() + timeout
    text = ""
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
            text = t
            import re
            m = re.search(r"本次成绩[:：]\s*([0-9.]+)", t)
            return text, (float(m.group(1)) if m else None)
        if t:
            text = t
        time.sleep(2)
    return text, None
