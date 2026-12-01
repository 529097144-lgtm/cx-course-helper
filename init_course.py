# -*- coding: utf-8 -*-
"""从已登录的浏览器读取并保存当前课程的章节目录。"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cdp
from chapter_catalog import chapter_rows, course_key_from_url
from platform_progress import CATALOG_JS, save_scanned_catalog, sync_catalog

WORK = os.environ.get("DSH_CX_WORKDIR") or os.path.dirname(os.path.abspath(__file__))
HOME_URL = os.environ.get("DSH_CX_COURSE_HOME") or ""
CHECK_URL = os.environ.get("DSH_CX_CHECK_URL") or ""

SCRAPE_JS = CATALOG_JS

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
        if r and r.get("data"):
            best = r
            if r.get("h5") or not r.get("h4"):
                return r
        time.sleep(1.0)
    return best


def main():
    key = course_key_from_url(CHECK_URL)
    if not key:
        print("NEED_CONFIG|请先读取当前课程参数")
        return 4
    pages = [t for t in cdp.list_targets() if t.get("type") == "page"]
    if not pages:
        print("NO_PAGE")
        return 1
    target = next((t for t in pages if course_key_from_url(t.get("url")) == key), None)
    if not target:
        print("WRONG_COURSE|请先在专用浏览器中打开对应的课程页，再重新抓取")
        return 4
    p = cdp.Page(target=target)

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
        except Exception:
            print("跳旧版章节页失败")

    # 3b) 还没有 → 跳课程主页
    if not r:
        p.navigate(HOME_URL if course_key_from_url(HOME_URL) == key else CHECK_URL, wait=8)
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
    # 5) 只有父级没有子级 → 点开展开图标，反复几次取节点最多的一次
    best = r or {}
    for i in range(3):
        if not best or best.get("h5"):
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

    data = chapter_rows(best.get("data"))
    if not data:
        # 兜底：直接扫页面里的章节元素/链接
        try:
            fb = chapter_rows(p.eval(FALLBACK_JS))
        except Exception:
            fb = []
        if fb:
            print("目录树不可用，改用页面元素兜底抓取：", len(fb), "条")
            data = fb
        else:
            print("NO_TREE|没有抓到章节，请确认浏览器已登录并打开当前课程的目录")
            return 2

    if course_key_from_url(p.eval("location.href")) != key:
        print("WRONG_COURSE|抓取期间页面切换到了其他课程，请重新抓取")
        return 4
    count = save_scanned_catalog(WORK, key, data)
    print(f"OK 已抓取 {len(data)} 节，读到 {count} 条平台进度")
    return 0


def sync_main():
    key = course_key_from_url(CHECK_URL)
    if not key:
        print("SYNC_FAIL|请先读取课程参数")
        return 4
    targets = [t for t in cdp.list_targets() if t.get("type") == "page"
               and course_key_from_url(t.get("url")) == key]
    if not targets:
        print("SYNC_FAIL|请在专用浏览器打开这门课的章节页")
        return 4
    for target in targets:
        page = cdp.Page(target=target)
        try:
            count = sync_catalog(page, WORK, key)
        finally:
            page.close()
        if count:
            print(f"SYNC_OK|已同步 {count} 条平台进度")
            return 0
    print("SYNC_FAIL|目录未显示可识别的进度标记，请在浏览器打开或刷新课程目录")
    return 2


if __name__ == "__main__":
    sys.exit(main())
