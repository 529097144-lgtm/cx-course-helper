# -*- coding: utf-8 -*-
"""从已登录的浏览器里抓课程章节树，生成 chapters_raw.json（首次使用/换课时运行）。

v1.1.4 增强：
- 等待 #coursetree 渲染（最多 ~30 秒，支持点「目录」、刷新重试）
- 树节点少时点开父节点再抓一次（学习通会懒加载子节点）
- 与已有 chapters_raw.json 合并，避免一次抓取不全把好数据覆盖掉
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cdp

WORK = os.environ.get("DSH_CX_WORKDIR") or os.path.dirname(os.path.abspath(__file__))
HOME_URL = os.environ.get("DSH_CX_COURSE_HOME") or ""

SCRAPE_JS = r"""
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
"""

TREE_COUNT_JS = r"""
(() => {
  const tree = document.getElementById('coursetree');
  if (!tree) return -1;
  return tree.querySelectorAll('h4,h5').length;
})()
"""

OPEN_CATALOG_JS = r"""
(() => {
  const els = Array.from(document.querySelectorAll('a,span,div,li,button')).filter(function(e){
    const t = (e.innerText||'').trim();
    const r = e.getBoundingClientRect();
    return t === '目录' && r.width > 0 && r.height > 0;
  });
  if (els.length) { els[0].click(); return 'clicked ' + els.length; }
  return 'none';
})()
"""

EXPAND_JS = r"""
(() => {
  const tree = document.getElementById('coursetree');
  if (!tree) return 'no tree';
  let n = 0;
  tree.querySelectorAll('h4').forEach(function(el){
    try { el.click(); n++; } catch(e) {}
  });
  return 'clicked ' + n;
})()
"""


def _wait_tree(p, seconds):
    end = time.time() + seconds
    while time.time() < end:
        try:
            n = p.eval(TREE_COUNT_JS)
        except Exception:
            n = -1
        if n and n > 0:
            return n
        time.sleep(1.0)
    return 0


def _try_open_catalog(p):
    try:
        return p.eval(OPEN_CATALOG_JS)
    except Exception:
        return "err"


def main():
    pages = [t for t in cdp.list_targets() if t.get("type") == "page"]
    if not pages:
        print("NO_PAGE")
        return 1
    p = cdp.Page(target=pages[0])

    # 1) 当前页已有目录树 → 直接用
    n = _wait_tree(p, 6)
    # 2) 点「目录」按钮把侧栏目录打开
    if not n:
        print("目录未出现，点开目录：", _try_open_catalog(p))
        n = _wait_tree(p, 6)
    # 3) 还没有 → 跳到课程主页
    if not n:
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
            print("ENC_INVALID|页面提示校验失败：请在应用里、浏览器打开课程章节页后点「② 读取课程参数」，再重试。")
            return 5
        n = _wait_tree(p, 15)
        if not n:
            print("主页无目录，点开目录：", _try_open_catalog(p))
            n = _wait_tree(p, 8)
    # 4) 刷新再试一次
    if not n:
        try:
            p.eval("location.reload()")
        except Exception:
            pass
        time.sleep(4)
        n = _wait_tree(p, 15)
    # 5) 仍没有 → 明确报错
    if not n:
        cur = ""
        try:
            cur = p.eval("location.href") or ""
        except Exception:
            pass
        print("NO_TREE|没有找到课程目录（#coursetree）。请在浏览器里打开课程章节页并确认已登录。当前页：" + cur[:120])
        return 2

    data = p.eval(SCRAPE_JS)
    if not data:
        print("NO_TREE|目录存在但没抓到节点")
        return 2

    # 6) 节点偏少 → 点开父节点（懒加载子节点）再抓一次
    if len(data) < 30:
        try:
            print("节点偏少，展开父节点：", p.eval(EXPAND_JS))
        except Exception:
            pass
        time.sleep(2.0)
        data2 = p.eval(SCRAPE_JS)
        if data2 and len(data2) > len(data):
            print(f"展开后节点 {len(data)} → {len(data2)}")
            data = data2

    # 7) 与已有文件合并，避免这次抓不全把好数据覆盖
    os.makedirs(WORK, exist_ok=True)
    path = os.path.join(WORK, "chapters_raw.json")
    merged = []
    seen = set()
    for c in data:
        cid = c.get("chapterId")
        if not cid or cid in seen:
            continue
        seen.add(cid)
        merged.append(c)
    old_count = 0
    try:
        with open(path, encoding="utf-8") as f:
            old = json.load(f) or []
        old_count = len(old)
        for c in old:
            cid = c.get("chapterId")
            if cid and cid not in seen:
                seen.add(cid)
                merged.append(c)
    except Exception:
        pass

    with open(path, "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=1)
    print(f"OK {len(data)}（合并旧数据后 {len(merged)}，旧文件 {old_count}）-> {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
