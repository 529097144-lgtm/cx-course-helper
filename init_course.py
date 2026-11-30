# -*- coding: utf-8 -*-
"""从已登录的浏览器里抓课程章节树，生成 chapters_raw.json（首次使用/换课时运行）。"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cdp

WORK = os.environ.get("DSH_CX_WORKDIR") or os.path.dirname(os.path.abspath(__file__))
HOME_URL = os.environ.get("DSH_CX_COURSE_HOME") or (
    "https://mooc1-3.chaoxing.com/mycourse/studentcourse?courseId=266214633"
    "&cpi=598302952&clazzid=158221760&enc=f24762be5aebe6c69264cf44737f0ab2"
)


def main():
    pages = [t for t in cdp.list_targets() if t.get("type") == "page"]
    if not pages:
        print("NO_PAGE")
        return 1
    p = cdp.Page(target=pages[0])
    # 当前页已经有课程树（例如用户已在浏览器里打开课程章节页）就直接抓，不跳转
    try:
        has_tree = p.eval("!!document.getElementById('coursetree')")
    except Exception:
        has_tree = False
    if not has_tree:
        if not HOME_URL:
            print("NEED_CONFIG")
            return 4
        p.navigate(HOME_URL, wait=8)
    body_txt = ""
    try:
        body_txt = (p.eval("(document.body.innerText||'').slice(0,300)") or "")
    except Exception:
        pass
    if "校验失败" in body_txt:
        try:
            cur = p.eval("location.href") or ""
        except Exception:
            cur = ""
        print("ENC_INVALID|页面提示校验失败：请在应用里、浏览器打开课程章节页后点「④ 读取课程参数」，再重试。当前页：" + cur[:120])
        return 5
    data = p.eval(r"""
    (() => {
      const tree = document.getElementById('coursetree');
      if (!tree) return null;
      const out = [];
      tree.querySelectorAll('h4,h5').forEach(function(el){
        const id = (el.id||'').replace(/^cur/, '');
        if (!/^\d+$/.test(id)) return;
        let txt = (el.innerText||'').replace(/\s+/g,' ').trim();
        txt = txt.replace(/^\d+\s+/, '');   // 去掉「未完成任务点数」前缀
        out.push({chapterId: id, text: txt, tag: el.tagName});
      });
      return out;
    })()
    """)
    if not data:
        print("NO_TREE")
        return 2
    os.makedirs(WORK, exist_ok=True)
    path = os.path.join(WORK, "chapters_raw.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print(f"OK {len(data)} -> {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
