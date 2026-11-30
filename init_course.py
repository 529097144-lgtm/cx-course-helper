# -*- coding: utf-8 -*-
"""从已登录的浏览器里抓课程章节树，生成 chapters_raw.json。

v1.1.5：
- 目录树可能默认折叠（只有 h4 父级、没有 h5 子级）：先检测，必要时点开所有展开图标
  （学习通是 i.knowledgeOpenBtn），点完重新数节点；取节点最多的一次
- 结果与「已有文件 / 随包默认数据 / .bak-full 备份」合并去重，避免一次抓不全把好数据覆盖
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cdp

WORK = os.environ.get("DSH_CX_WORKDIR") or os.path.dirname(os.path.abspath(__file__))
HOME_URL = os.environ.get("DSH_CX_COURSE_HOME") or ""
CHECK_URL = os.environ.get("DSH_CX_CHECK_URL") or ""
DATA_PATH = os.path.join(WORK, "chapters_raw.json")
BAK_PATH = os.path.join(WORK, "chapters_raw.bak-full.json")

SCRAPE_JS = r"""
(() => {
  const tree = document.getElementById('coursetree');
  if (!tree) return {err: 'no tree'};
  const out = [];
  tree.querySelectorAll('h4,h5').forEach(function(el){
    const id = (el.id||'').replace(/^cur/, '');
    if (!/^\d+$/.test(id)) return;
    let txt = (el.innerText||'').replace(/\s+/g,' ').trim();
    txt = txt.replace(/^\d+\s+/, '');   // 去掉「未完成任务点数」前缀
    out.push({chapterId: id, text: txt, tag: el.tagName});
  });
  return {data: out, h4: tree.querySelectorAll('h4').length, h5: tree.querySelectorAll('h5').length};
})()
"""

EXPAND_JS = r"""
(() => {
  const tree = document.getElementById('coursetree');
  if (!tree) return 'no tree';
  let n = 0;
  tree.querySelectorAll('i').forEach(function(el){
    const c = String(el.className || '');
    if (/knowledgeOpenBtn|knowledgeCloseBtn|expand|plus/i.test(c)) {
      try { el.click(); n++; } catch(e) {}
    }
  });
  return 'clicked ' + n;
})()
"""

FALLBACK_JS = r"""
(() => {
  const out = [];
  const seen = new Set();
  function add(id, text, tag) {
    if (!/^\d{6,}$/.test(String(id || ""))) return;
    if (seen.has(id)) return;
    let t = String(text || "").replace(/\s+/g, " ").trim();
    t = t.replace(/^\d+\s+/, "").replace(/[\u2713\u2714\u2717\u2718]/g, "").trim();
    if (t.length < 2) return;
    seen.add(id);
    out.push({chapterId: String(id), text: t, tag: tag});
  }
  document.querySelectorAll("[id^=cur]").forEach(function(el){
    add(String(el.id || "").replace(/^cur/, ""), el.innerText, el.tagName);
  });
  document.querySelectorAll("[onclick]").forEach(function(el){
    const oc = el.getAttribute("onclick") || "";
    const m = oc.match(/chapterId["'=:]+(\d{6,})/);
    if (m) add(m[1], el.innerText, el.tagName);
  });
  document.querySelectorAll('a[href*="chapterId="]').forEach(function(a){
    try {
      const u = new URL(a.href, location.href);
      add(u.searchParams.get("chapterId"), a.innerText, "A");
    } catch (e) {}
  });
  return out;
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


def _scrape(p):
    try:
        r = p.eval(SCRAPE_JS)
    except Exception:
        return None
    if not isinstance(r, dict) or r.get("err"):
        return None
    return r


def _wait_tree(p, seconds):
    end = time.time() + seconds
    best = None
    while time.time() < end:
        r = _scrape(p)
        if r and r.get("h4"):
            best = r
            if r.get("h5"):
                return r
        time.sleep(1.0)
    return best


def _load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            v = json.load(f)
        return v if isinstance(v, list) else []
    except Exception:
        return []


def _bundled_data():
    """随包带的默认章节数据（_MEIPASS 或脚本目录）。"""
    cands = []
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        cands.append(os.path.join(meipass, "chapters_raw.json"))
    cands.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "chapters_raw.json"))
    for c in cands:
        v = _load_json(c)
        if v:
            return v
    return []


def main():
    pages = [t for t in cdp.list_targets() if t.get("type") == "page"]
    if not pages:
        print("NO_PAGE")
        return 1
    p = cdp.Page(target=pages[0])

    # 1) 当前页先看有没有树
    r = _wait_tree(p, 6)
    # 2) 没有就点「目录」按钮
    if not r:
        print("目录未出现，点开目录：", (p.eval(OPEN_CATALOG_JS) if True else ""))
        r = _wait_tree(p, 6)
    # 3) 还没有 → 优先跳「旧版章节页」（新版章节页没有 #coursetree）
    if not r and CHECK_URL:
        try:
            print("当前页没有目录树（可能是新版章节页），改跳旧版章节页")
            p.navigate(CHECK_URL, wait=8)
            r = _wait_tree(p, 15)
            if not r:
                print("旧版页也没目录，点开目录：", p.eval(OPEN_CATALOG_JS))
                r = _wait_tree(p, 8)
        except Exception as e:
            print("跳旧版章节页失败：", e)

    # 3b) 还没有 → 跳课程主页
    if not r:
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
            print("ENC_INVALID|页面提示校验失败：请在浏览器课程章节页点「② 读取课程参数」后重试。")
            return 5
        r = _wait_tree(p, 15)
        if not r:
            p.eval(OPEN_CATALOG_JS)
            r = _wait_tree(p, 8)
    # 4) 刷新再试
    if not r:
        try:
            p.eval("location.reload()")
        except Exception:
            pass
        time.sleep(4)
        r = _wait_tree(p, 15)
    if not r:
        cur = ""
        try:
            cur = p.eval("location.href") or ""
        except Exception:
            pass
        print("NO_TREE|没有找到课程目录（#coursetree）。请在浏览器里打开课程章节页并确认已登录。当前页：" + cur[:120])
        return 2

    # 5) 只有父级没有子级 → 点开展开图标，反复几次取节点最多的一次
    best = r
    for i in range(3):
        if best.get("h5"):
            break
        try:
            print("只有父级(h4=%d, h5=0)，展开：%s" % (best.get("h4", 0), p.eval(EXPAND_JS)))
        except Exception as e:
            print("展开失败：", e)
            break
        time.sleep(2.0)
        r2 = _wait_tree(p, 8)
        if r2 and len(r2.get("data") or []) > len(best.get("data") or []):
            best = r2
        else:
            # 可能点反了（收起了），再点一次
            try:
                p.eval(EXPAND_JS)
            except Exception:
                pass
            time.sleep(2.0)
            r3 = _wait_tree(p, 8)
            if r3 and len(r3.get("data") or []) > len(best.get("data") or []):
                best = r3

    data = best.get("data") or []
    if not data:
        # 兜底：直接扫页面里的章节元素/链接
        try:
            fb = p.eval(FALLBACK_JS) or []
        except Exception:
            fb = []
        if fb:
            print("目录树不可用，改用页面元素兜底抓取：", len(fb), "条")
            data = fb
        else:
            print("NO_TREE|目录存在但没抓到节点（h4=%s h5=%s）" % (best.get("h4"), best.get("h5")))
            return 2

    # 6) 合并：本次抓取 + 已有文件 + 随包默认 + .bak-full
    merged, seen = [], set()

    def _add(items, why):
        n = 0
        for c in items or []:
            cid = c.get("chapterId")
            if not cid or cid in seen:
                continue
            seen.add(cid)
            merged.append(c)
            n += 1
        return n

    n_new = _add(data, "scraped")
    n_old = _add(_load_json(DATA_PATH), "existing")
    n_bund = _add(_bundled_data(), "bundled")
    n_bak = _add(_load_json(BAK_PATH), "bak")
    primary = _load_json(DATA_PATH)
    if len(primary) > len(data):
        merged.sort(key=lambda c: 0)  # 保持插入顺序即可

    os.makedirs(WORK, exist_ok=True)
    with open(DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=1)
    # 数量够多时留一份干净备份，供以后抓不全时兜底
    if len(merged) >= 50:
        with open(BAK_PATH, "w", encoding="utf-8") as f:
            json.dump(merged, f, ensure_ascii=False, indent=1)
    note = ""
    if len(data) < 100:
        note = "（本次抓取偏少，已用随包/旧数据补全）"
    print(f"OK 本次 {len(data)}（h4={best.get('h4')} h5={best.get('h5')}）"
          f" | 新增 {n_new} 旧文件 {n_old} 随包 {n_bund} 备份 {n_bak} | 合并后 {len(merged)}{note} -> {DATA_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
