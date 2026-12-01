# -*- coding: utf-8 -*-
"""学习通视频中间的弹题（视频问答）自动作答。"""
import json
import time

import llm
from quiz_choices import choice_candidates

JS_STATE = """
(() => {
  try {
    const l1 = document.getElementById('iframe');
    if (!l1 || !l1.contentDocument) return {ok: false, why: 'no l1'};
    const vfs = l1.contentDocument.querySelectorAll('iframe.ans-insertvideo-online');
    for (const [frame, vf] of Array.from(vfs).entries()) {
      let vd;
      try { vd = vf.contentDocument; } catch(e) { continue; }
      if (!vd) continue;
      const tk = vd.querySelector('.tkTopic');
      if (!tk) continue;
      const submit = vd.querySelector('#videoquiz-submit');
      const visible = submit && submit.getBoundingClientRect().width > 0 &&
        vd.defaultView.getComputedStyle(submit).visibility === 'visible';
      if (!visible) continue;
      const title = (tk.querySelector('.tkTopic_title') || {}).innerText || '';
      const q = (tk.querySelector('.tkItem_title') || {}).innerText || '';
      const opts = Array.from(tk.querySelectorAll('li.ans-videoquiz-opt')).map(function(li){
        const inp = li.querySelector('input');
        return {text: (li.innerText || '').trim(), checked: inp ? !!inp.checked : null,
                type: inp ? inp.type : ''};
      });
      return {ok: true, frame, type: title.trim(), question: q.trim(), options: opts};
    }
    return {ok: false, why: 'none'};
  } catch (e) { return {ok: false, why: String(e)}; }
})()
"""

JS_ANSWER = """
(() => {
  const L = __L__;
  try {
    const l1 = document.getElementById('iframe');
    const vf = l1.contentDocument.querySelectorAll('iframe.ans-insertvideo-online')[__FRAME__];
    const vd = vf.contentDocument;
    const tk = vd.querySelector('.tkTopic');
    if (!tk) return 'no popup';
    const lis = Array.from(tk.querySelectorAll('li.ans-videoquiz-opt'));
    lis.forEach(function(li, i){
      const label = li.querySelector('label');
      const inp = li.querySelector('input');
      const want = L.indexOf(i) >= 0;
      if (inp && inp.checked !== want) {
        (label || li).click();
      }
    });
    return lis.map(function(li, i){
      const inp = li.querySelector('input');
      return {i: i, checked: inp ? !!inp.checked : null};
    });
  } catch (e) { return 'err ' + e.message; }
})()
"""

JS_SUBMIT = """
(() => {
  try {
    const l1 = document.getElementById('iframe');
    const vf = l1.contentDocument.querySelectorAll('iframe.ans-insertvideo-online')[__FRAME__];
    const vd = vf.contentDocument;
    const btn = vd.querySelector('#videoquiz-submit');
    if (!btn || btn.closest('[disabled], [aria-disabled="true"], [inert]') ||
        !btn.getClientRects().length || vd.defaultView.getComputedStyle(btn).visibility !== 'visible' ||
        vd.defaultView.getComputedStyle(btn).pointerEvents === 'none') return 'no submit';
    btn.click();
    return 'clicked';
  } catch (e) { return 'err ' + e.message; }
})()
"""

JS_RESULT = """
(() => {
  try {
    const l1 = document.getElementById('iframe');
    const vf = l1.contentDocument.querySelectorAll('iframe.ans-insertvideo-online')[__FRAME__];
    const vd = vf.contentDocument;
    const vis = (el) => { if (!el) return false; const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
    return {
      correct: vis(vd.getElementById('spanHas')),
      wrong: vis(vd.getElementById('spanNot')) || vis(vd.getElementById('spanNotBack')) || vis(vd.getElementById('spanNotBackPoint')),
      continueBtn: vis(vd.querySelector('#videoquiz-continue')),
      popup: !!vd.querySelector('.tkTopic')
    };
  } catch (e) { return {err: String(e)}; }
})()
"""

JS_CONTINUE = """
(() => {
  try {
    const l1 = document.getElementById('iframe');
    const vf = l1.contentDocument.querySelectorAll('iframe.ans-insertvideo-online')[__FRAME__];
    const vd = vf.contentDocument;
    const cont = vd.querySelector('#videoquiz-continue');
    if (cont && cont.getBoundingClientRect().width > 0) { cont.click(); return 'clicked'; }
    return 'none';
  } catch (e) { return 'err ' + e.message; }
})()
"""


def read_popup(page):
    try:
        return page.eval(JS_STATE) or {}
    except Exception as e:
        return {"ok": False, "why": str(e)}


def _prompt(state):
    lines = [f"题型：{state['type']}", f"题目：{state['question']}"]
    for i, o in enumerate(state["options"]):
        lines.append(f"{i}: {o['text']}")
    lines.append("请只输出正确答案的选项序号（0 开始的数组，JSON），例如 [0,2] 或 [1]。")
    return "\n".join(lines)


def answer_via_llm(state, previous=None):
    options = state["options"]
    types = {option.get("type", "") for option in options}
    if not state["question"] or types not in ({"radio"}, {"checkbox"}) or any(
            not option["text"] for option in options):
        raise llm.LLMError("未完整识别视频弹题")

    def validate(indices):
        if (any(type(i) is not int or not 0 <= i < len(options) for i in indices)
                or len(set(indices)) != len(indices)
                or (types == {"radio"} and len(indices) != 1)):
            raise ValueError("弹题选项序号或数量无效")
        return indices

    prompt = _prompt(state)
    if previous is not None:
        prompt += f"\n平台判定这组选项错误：{previous}。请重新分析并给出不同的答案。"
    return llm.request_array("根据题干和选项答题，只返回从 0 开始的选项序号 JSON 数组。",
                             prompt, validate)


def _same_popup(expected, actual):
    return (actual.get("ok") and all(actual.get(key) == expected[key] for key in ("frame", "question", "type"))
            and [o["text"] for o in actual["options"]] == [o["text"] for o in expected["options"]])


def handle_popup(page, log=print, *, max_attempts=3):
    """自动处理可作答的弹题，提交后等平台给出结果。"""
    st = read_popup(page)
    if not st.get("ok"):
        return False
    frame = st["frame"]
    if type(frame) is not int or frame < 0:
        raise llm.LLMError("无法定位视频弹题")
    log(f"检测到视频弹题（{st['type']}）")
    use_api = llm.has_quiz_api()
    if not use_api:
        options = st["options"]
        types = {option.get("type") for option in options}
        if types not in ({"radio"}, {"checkbox"}):
            raise llm.LLMError("无法识别视频弹题的选项，请手动作答")
        candidates = choice_candidates(range(len(options)), multiple=types == {"checkbox"}, all_first=True)
        log("未配置 API Key，使用本地答题")
    previous = None
    reason = "未完成视频弹题"
    for attempt in range(max_attempts):
        if attempt:
            if not _same_popup(st, read_popup(page)):
                raise llm.LLMError(f"{reason}，当前弹题已关闭或无法重答")
            log(f"视频弹题第 {attempt + 1}/{max_attempts} 次尝试，上次结果：{reason}")
            time.sleep(0.8)
        try:
            if use_api:
                indices = answer_via_llm(st, previous=previous)
            else:
                candidate = next(candidates, None)
                if candidate is None:
                    raise llm.LLMError("视频弹题可尝试的选项已用完")
                indices = list(candidate)
        except llm.LLMError as exc:
            reason = str(exc)
            continue
        if previous is not None and set(indices) == set(previous):
            reason = "AI 返回了和上次相同的选项"
            continue
        if not _same_popup(st, read_popup(page)):
            raise llm.LLMError("答题期间视频弹题已变化")
        result = page.eval(JS_ANSWER.replace("__FRAME__", str(frame)).replace("__L__", json.dumps(indices)))
        if (not isinstance(result, list) or len(result) != len(st["options"])
                or any(o["checked"] is not (o["i"] in indices) for o in result)):
            reason = "视频弹题填写结果未通过复核"
            continue
        if page.eval(JS_SUBMIT.replace("__FRAME__", str(frame))) != "clicked":
            reason = "未找到视频弹题的提交按钮"
            continue
        for _ in range(8):
            time.sleep(0.5)
            result = page.eval(JS_RESULT.replace("__FRAME__", str(frame)))
            if isinstance(result, dict) and result.get("wrong"):
                previous = indices
                reason = "视频弹题未通过"
                break
            if isinstance(result, dict) and result.get("correct"):
                if result.get("continueBtn"):
                    page.eval(JS_CONTINUE.replace("__FRAME__", str(frame)))
                return True
        else:
            raise llm.LLMError("提交后未收到视频弹题结果")
    raise llm.LLMError(reason)
