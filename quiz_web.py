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
import tempfile
import time

import cdp
import llm
from quiz_choices import choice_candidates

OCR_NAME = "mac_ocr.js" if sys.platform == "darwin" else "ocr.ps1"
OCR_SCRIPT = os.environ.get("DSH_CX_OCR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), OCR_NAME)


def _ocr_image(path):
    if sys.platform == "darwin":
        try:
            result = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", OCR_SCRIPT, path],
                                    capture_output=True, encoding="utf-8", timeout=45, check=True)
            lines = json.loads(result.stdout)
            if not isinstance(lines, list) or any(not isinstance(line, str) for line in lines):
                raise ValueError("invalid OCR output")
            return lines
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise llm.LLMError("macOS Vision 文字识别失败") from exc
    out = path + ".txt"
    try:
        subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-File", OCR_SCRIPT, "-Path", path, "-LangTag", "zh-Hans-CN", "-OutFile", out],
                       capture_output=True, check=True, timeout=45)
        with open(out, encoding="utf-8-sig") as file:
            return [line.rstrip("\n").split("\t", 2)[1] for line in file if line.startswith("LINE\t")]
    except (OSError, subprocess.SubprocessError) as exc:
        raise llm.LLMError("题目 OCR 失败，请检查 Windows 中文 OCR 组件") from exc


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
      encrypted: !!(q.closest('.font-cxsecret') || q.querySelector('.font-cxsecret')),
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
      }).filter(o => o.type === 'radio' || o.type === 'checkbox')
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
    """ % (qidx, input_idx, json.dumps(text), json.dumps(text))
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


def ocr_quiz(page):
    """截取测验区域并在本机识别，临时文件用完即清理。"""
    page.eval("window.scrollTo(0, 0)")
    time.sleep(0.4)
    pos = iframe_pos(page)
    if not pos or pos["w"] <= 0 or pos["h"] <= 0:
        raise llm.LLMError("无法定位待识别的题目区域")
    if pos["h"] > 12_000 or pos["w"] > 3_000:
        raise llm.LLMError("待识别的题目区域过大")
    x = max(0, pos["x"])
    y = max(0, pos["y"])
    height = pos["h"]
    lines = []
    with tempfile.TemporaryDirectory(prefix="cx-ocr-") as folder:
        for offset in range(0, int(height) + 1, 620):
            part_height = min(620, height - offset)
            if part_height <= 0:
                break
            shot = page.send("Page.captureScreenshot", {
                "format": "png",
                "captureBeyondViewport": True,
                "clip": {"x": x, "y": y + offset, "width": pos["w"], "height": part_height, "scale": 2}})
            encoded = shot.get("result", {}).get("data")
            if not encoded:
                raise llm.LLMError("OCR 截图失败")
            path = os.path.join(folder, f"{offset}.png")
            with open(path, "wb") as file:
                file.write(base64.b64decode(encoded))
            lines.extend(_ocr_image(path))
    if not lines:
        raise llm.LLMError("OCR 未读到题目文字")
    return lines


def _option_label(option):
    label = option["label"].strip().upper()
    if option["value"].lower() in ("true", "false"):
        return "对" if option["value"].lower() == "true" else "错"
    return label


def build_quiz_prompt(questions, ocr_lines, previous):
    parts = []
    if ocr_lines:
        parts.append("以下是页面 OCR 文本，按题号对应加密题目：\n" + "\n".join(ocr_lines))
    for q in questions:
        no = q["idx"] + 1
        stem = "请参照 OCR 同题号文本" if q.get("encrypted") else q["stem"]
        parts.append(f"第{no}题：{stem}")
        if q["kind"] == "fill":
            parts.append(f"填空或简答，共 {len(q['fills'])} 个输入框，每个输入框对应一个字符串。")
        else:
            parts.extend(f"{_option_label(o)} {o['text']}" for o in q["opts"])
            parts.append("多选" if q["opts"][0]["type"] == "checkbox" else "单选或判断")
        if no in previous:
            parts.append(f"上一轮测验未通过，本题当时填写：{json.dumps(previous[no], ensure_ascii=False)}")
    parts.append("仅回答上面列出的题号。无法确定时将该题答案写成空数组。")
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
    if not isinstance(qs, list) or qidx >= len(qs):
        return None
    return next((bool(o["checked"]) for o in qs[qidx]["opts"] if o["j"] == opt_idx), None)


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


def _answer_plan(questions, answers):
    """校验全量答案，再生成按题号寻址的填写计划。"""
    by_no = {q["idx"] + 1: q for q in questions}
    plan = {}
    for row in answers:
        if not isinstance(row, dict) or type(row.get("no")) is not int:
            raise ValueError("题号须为整数")
        no, choices = row["no"], row.get("ans")
        if no not in by_no or no in plan or not isinstance(choices, list):
            raise ValueError(f"第 {no} 题的题号重复、超出范围或答案格式有误")
        if not choices or any(not isinstance(choice, str) or not choice.strip() for choice in choices):
            raise ValueError(f"第 {no} 题缺少有效答案")
        q = by_no[no]
        choices = [choice.strip() for choice in choices]
        if q["kind"] == "fill":
            if len(choices) != len(q["fills"]):
                raise ValueError(f"第 {no} 题的答案数量与输入框数量不同")
            plan[no] = choices
            continue
        labels = {_option_label(o): o["j"] for o in q["opts"]}
        aliases = {"TRUE": "对", "FALSE": "错"} if set(labels) == {"对", "错"} else {}
        normalized = [aliases.get(choice.upper(), choice.upper()) for choice in choices]
        if (any(choice not in labels for choice in normalized)
                or len(set(normalized)) != len(normalized)
                or (q["opts"][0]["type"] == "radio" and len(normalized) != 1)):
            raise ValueError(f"第 {no} 题的选项或数量无效")
        plan[no] = {labels[choice] for choice in normalized}
    missing = sorted(by_no.keys() - plan.keys())
    if missing:
        raise ValueError(f"模型漏答题号 {missing}")
    return plan


def _question_layout(q):
    return (q["idx"], q["stem"], q["kind"], len(q["fills"]),
            [(o["j"], o["type"], o["value"], o["label"], o["text"]) for o in q["opts"]])


def current_answers(questions):
    return {
        q["idx"] + 1: ([f["value"] for f in q["fills"]] if q["kind"] == "fill"
                       else [_option_label(o) for o in q["opts"] if o["checked"]])
        for q in questions
    }


def _local_answer_plan(questions, rejected, *, has_marks):
    rows = []
    for q in questions:
        no = q["idx"] + 1
        if q["kind"] == "fill":
            values = [field["value"].strip() for field in q["fills"]]
            rejected_text = has_marks and any(
                values == [value.strip() for value in answers.get(no, [])] for answers in rejected)
            if not values or not all(values) or rejected_text:
                raise ValueError(f"第 {no} 题是填空或简答，请手动填写")
        else:
            seen = {frozenset(answers[no]) for answers in rejected if answers.get(no)}
            options = q["opts"]
            multiple = options[0]["type"] == "checkbox"
            selected = tuple(_option_label(o) for o in options if o["checked"])
            valid = bool(selected) and (multiple or len(selected) == 1)
            if valid and frozenset(selected) not in seen:
                values = selected
            else:
                labels = [_option_label(o) for o in options]
                values = next((candidate for candidate in choice_candidates(labels, multiple=multiple)
                               if frozenset(candidate) not in seen), None)
                if values is None:
                    if has_marks or not valid:
                        raise ValueError(f"第 {no} 题可尝试的选项已用完")
                    values = selected
        rows.append({"no": no, "ans": list(values)})
    return _answer_plan(questions, rows)


def solve_quiz(page, tag="quiz", *, only=None, previous=None, earlier_answers=None):
    """读取、填写并复核答案。由调用者决定是否提交。"""
    questions = get_questions(page)
    if not isinstance(questions, list) or not questions:
        return False, "未读到测验题目"
    targets = questions if only is None else [q for q in questions if q["idx"] in only]
    if not targets or (only is not None and {q["idx"] for q in targets} != only):
        return False, "错题与当前页面的题号不匹配"
    use_api = earlier_answers is None and llm.has_quiz_api()
    for q in targets:
        labels = [_option_label(o) for o in q["opts"]]
        if (q["kind"] == "unknown" or (use_api and not q["stem"] and not q.get("encrypted"))
                or (q["kind"] == "choice" and (not labels or "" in labels
                                               or len(labels) != len(set(labels))
                                               or len({o["type"] for o in q["opts"]}) != 1))):
            return False, f"无法识别第 {q['idx'] + 1} 题的题干或选项"
    try:
        if use_api:
            lines = ocr_quiz(page) if any(q.get("encrypted") for q in targets) else []
            prompt = build_quiz_prompt(targets, lines, previous or {})
            plan = llm.answer_quiz(prompt, validate=lambda answers: _answer_plan(targets, answers))
        else:
            plan = _local_answer_plan(targets, [*(earlier_answers or []), previous or {}],
                                      has_marks=only is not None)
    except (llm.LLMError, ValueError) as exc:
        return False, str(exc)
    layout = [_question_layout(q) for q in questions]
    current = get_questions(page)
    if not isinstance(current, list) or [_question_layout(q) for q in current] != layout:
        return False, "答题期间题目已变化"
    before = current_answers(current)
    for q in current:
        no = q["idx"] + 1
        if no not in plan:
            continue
        want = plan[no]
        if q["kind"] == "fill":
            for f, answer in zip(q["fills"], want):
                if f["value"].strip() != answer:
                    set_fill_value(page, q["idx"], f["j"], answer)
        else:
            for o in q["opts"]:
                selected = o["j"] in want
                if (selected or o["type"] == "checkbox") and bool(o["checked"]) != selected:
                    click_option_real(page, q["idx"], o["j"], want=selected)
    current = get_questions(page)
    if not isinstance(current, list) or [_question_layout(q) for q in current] != layout:
        return False, "填写期间题目已变化"
    after = current_answers(current)
    missing = []
    for q in current:
        no = q["idx"] + 1
        want = plan.get(no)
        if want is None:
            verified = after[no] == before[no] and all(after[no]) and bool(after[no])
        elif q["kind"] == "fill":
            verified = [f["value"].strip() for f in q["fills"]] == want
        else:
            verified = {o["j"] for o in q["opts"] if o["checked"]} == want
        if not verified:
            missing.append(no)
    if missing:
        return False, f"以下题目的填写结果未通过复核：{missing}"
    return True, {"answers": after, "missing": [], "changed": before != after}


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
