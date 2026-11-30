# -*- coding: utf-8 -*-
"""学习通视频中间的弹题（视频问答）自动作答。"""
import json
import time

import llm

JS_STATE = """
(() => {
  try {
    const l1 = document.getElementById('iframe');
    if (!l1 || !l1.contentDocument) return {ok: false, why: 'no l1'};
    const vfs = l1.contentDocument.querySelectorAll('iframe.ans-insertvideo-online');
    for (const vf of vfs) {
      let vd;
      try { vd = vf.contentDocument; } catch(e) { continue; }
      if (!vd) continue;
      const tk = vd.querySelector('.tkTopic');
      if (!tk) continue;
      const submit = vd.querySelector('#videoquiz-submit');
      const visible = submit && submit.getBoundingClientRect().width > 0;
      if (!visible) continue;
      const title = (tk.querySelector('.tkTopic_title') || {}).innerText || '';
      const q = (tk.querySelector('.tkItem_title') || {}).innerText || '';
      const opts = Array.from(tk.querySelectorAll('li.ans-videoquiz-opt')).map(function(li){
        const inp = li.querySelector('input');
        return {text: (li.innerText || '').trim(), checked: inp ? !!inp.checked : null};
      });
      return {ok: true, type: title.trim(), question: q.trim(), options: opts};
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
    const vf = l1.contentDocument.querySelector('iframe.ans-insertvideo-online');
    const vd = vf.contentDocument;
    const tk = vd.querySelector('.tkTopic');
    if (!tk) return 'no popup';
    const lis = Array.from(tk.querySelectorAll('li.ans-videoquiz-opt'));
    const res = [];
    lis.forEach(function(li, i){
      const label = li.querySelector('label');
      const inp = li.querySelector('input');
      const want = L.indexOf(i) >= 0;
      if (inp && inp.checked !== want) {
        (label || li).click();
      }
      res.push({i: i, want: want, checked: inp ? inp.checked : null});
    });
    return res;
  } catch (e) { return 'err ' + e.message; }
})()
"""

JS_SUBMIT = """
(() => {
  try {
    const l1 = document.getElementById('iframe');
    const vf = l1.contentDocument.querySelector('iframe.ans-insertvideo-online');
    const vd = vf.contentDocument;
    const btn = vd.querySelector('#videoquiz-submit');
    if (!btn) return 'no submit';
    btn.click();
    return 'clicked';
  } catch (e) { return 'err ' + e.message; }
})()
"""

JS_RESULT = """
(() => {
  try {
    const l1 = document.getElementById('iframe');
    const vf = l1.contentDocument.querySelector('iframe.ans-insertvideo-online');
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
    const vf = l1.contentDocument.querySelector('iframe.ans-insertvideo-online');
    const vd = vf.contentDocument;
    const cont = vd.querySelector('#videoquiz-continue');
    if (cont && cont.getBoundingClientRect().width > 0) { cont.click(); return 'clicked'; }
    return 'none';
  } catch (e) { return 'err ' + e.message; }
})()
"""


def read_popup(page):
    try:
        return page.eval(JS_STATE)
    except Exception as e:
        return {"ok": False, "why": str(e)}


def _prompt(state):
    lines = [f"题型：{state['type']}", f"题目：{state['question']}"]
    for i, o in enumerate(state["options"]):
        lines.append(f"{i}: {o['text']}")
    lines.append("请只输出正确答案的选项序号（0 开始的数组，JSON），例如 [0,2] 或 [1]。")
    return "\n".join(lines)


def answer_via_llm(state):
    txt = _prompt(state)
    out = llm.chat([
        {"role": "system", "content": "你是考试答题助手，只输出 JSON 数组，不要解释。"},
        {"role": "user", "content": txt},
    ])
    s = (out or "").strip()
    if s.startswith("```"):
        s = s.strip("`")
    i, j = s.find("["), s.rfind("]")
    if i >= 0 and j > i:
        s = s[i:j + 1]
    return [int(x) for x in json.loads(s)]


def handle_popup(page, log=print):
    """如果有弹题就作答。返回 True 表示处理了一个弹题。"""
    st = read_popup(page)
    if not st.get("ok"):
        return False
    log(f"视频弹题：{st['type']} {st['question'][:40]}")
    try:
        letters = answer_via_llm(st)
    except Exception as e:
        log(f"弹题 LLM 失败：{e}")
        letters = list(range(len(st["options"]))) if "多选" in st["type"] else [0]
    log(f"弹题答案序号：{letters}")
    page.eval(JS_ANSWER.replace('__L__', json.dumps(letters)))
    time.sleep(0.8)
    page.eval(JS_SUBMIT)
    time.sleep(2.5)
    res = page.eval(JS_RESULT)
    log(f"弹题结果：{res}")
    # 不论对错都点“继续学习”把视频放行
    page.eval(JS_CONTINUE)
    time.sleep(1.0)
    return True
