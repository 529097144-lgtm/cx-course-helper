# -*- coding: utf-8 -*-
"""检查 CDP 浏览器是否已登录学习通。

只有拿到**正向证据**（mooc 课程页 URL + 学生学习页特征）才输出 OK；
登录页 / 错误页 / 空白页一律不判成功。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cdp
from chapter_catalog import course_key_from_url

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
    key = course_key_from_url(URL)
    if not key:
        print("NEED_CONFIG")
        return 4
    target = next((t for t in pages if course_key_from_url(t.get("url")) == key), pages[0])
    p = cdp.Page(target=target)
    # 浏览器已经在课程章节页时直接判断，不再跳到配置里的旧 URL（旧 enc 会踢到错误页）
    try:
        cur_url = p.eval("location.href") or ""
        cur_title = p.title() or ""
        cur_text = p.eval("(document.body.innerText||'').slice(0,300)") or ""
    except Exception:
        cur_url, cur_title, cur_text = "", "", ""
    if (course_key_from_url(cur_url) == key and "/studentstudy" in cur_url
            and ("学生学习" in cur_title or "回到课程" in cur_text)):
        print("OK|已确认学习通课程页")
        return 0
    try:
        p.navigate(URL, wait=8)
    except Exception:
        print("NAV_FAIL|无法打开课程页")
        return 5
    url = (p.eval("location.href") or "")
    title = (p.title() or "")
    text = (p.eval("(document.body.innerText||'').slice(0,300)") or "")
    if "passport2.chaoxing.com/login" in url or "用户登录" in title or "用户登录" in text[:40]:
        print("NEED_LOGIN")
        return 2
    # 会话有效但课程 enc 失效（常见于换电脑/换账号后还带着旧的课程参数）
    if "校验失败" in text or "温馨提示" in title:
        print("OK_ENC_INVALID|" + title[:20] + "|已登录，但课程参数(enc)无效，需要重新读取课程参数")
        return 0
    # 正向证据：课程页 URL + 学生学习页特征（回到课程/目录/任务点）
    url_ok = course_key_from_url(url) == key
    page_ok = ("学生学习" in title) or ("回到课程" in text) or ("任务点" in text) or ("目录" in text)
    locked = "章节未开放" in text
    if url_ok and page_ok:
        print("OK|已确认学习通课程页" + ("（章节未开放）" if locked else ""))
        return 0
    print("UNKNOWN|无法确认学习通登录状态")
    return 6


if __name__ == "__main__":
    sys.exit(main())
