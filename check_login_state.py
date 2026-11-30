# -*- coding: utf-8 -*-
"""检查 CDP 浏览器是否已登录学习通，输出 OK / NEED_LOGIN。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cdp

URL = os.environ.get("DSH_CX_CHECK_URL") or ""


def main():
    if not URL:
        print("NEED_CONFIG")
        return 4
    try:
        pages = [t for t in cdp.list_targets() if t.get("type") == "page"]
    except Exception:
        print("NO_CDP")
        return 3
    if not pages:
        print("NO_PAGE")
        return 1
    p = cdp.Page(target=pages[0])
    p.navigate(URL, wait=7)
    url = p.eval("location.href") or ""
    title = p.title() or ""
    text = (p.eval("(document.body.innerText||'').slice(0,120)") or "").replace("\n", " ")
    if "passport2.chaoxing.com/login" in url or "用户登录" in title:
        print("NEED_LOGIN")
        return 2
    print("OK|" + title + "|" + text[:60])
    return 0


if __name__ == "__main__":
    sys.exit(main())
