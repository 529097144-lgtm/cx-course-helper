# -*- coding: utf-8 -*-
"""极简 CDP 客户端：连到 Edge 的 9222 端口，操作一个 page target。"""
import json
import os
import time
import urllib.request
from urllib.parse import urlsplit

PORT = int(os.environ.get("DSH_CX_CDP_PORT", "9222"))

try:
    import websocket
except Exception:
    import minws as websocket


def _http_json(path):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f"http://127.0.0.1:{PORT}{path}", timeout=8) as r:
        return json.loads(r.read().decode("utf-8"))


def list_targets():
    return _http_json("/json/list")


def find_page(url_part=None, title_part=None):
    for t in list_targets():
        if t.get("type") != "page":
            continue
        if url_part and url_part not in (t.get("url") or ""):
            continue
        if title_part and title_part not in (t.get("title") or ""):
            continue
        return t
    return None


class Page:
    def __init__(self, target=None, url_part=None, title_part=None):
        t = target or find_page(url_part, title_part)
        if not t:
            raise RuntimeError("no matching page target")
        self.target = t
        endpoint = t["webSocketDebuggerUrl"]
        address = urlsplit(endpoint)
        if (address.scheme != "ws" or address.hostname not in ("localhost", "127.0.0.1", "::1")
                or address.port != PORT or address.username is not None):
            raise RuntimeError("调试连接的地址不是当前本机端口")
        try:
            # Chromium 新版默认拒绝带 Origin 的 DevTools WebSocket（403 Forbidden）；
            # suppress_origin 让 websocket-client 根本不发 Origin，就不再需要 --remote-allow-origins
            self.ws = websocket.create_connection(endpoint, timeout=30, suppress_origin=True)
        except TypeError:
            self.ws = websocket.create_connection(endpoint, timeout=30)
        self._id = 0
        self.send("Page.enable")
        self.send("Runtime.enable")

    def _recv(self, want_id, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            self.ws.settimeout(max(0.5, end - time.time()))
            try:
                msg = json.loads(self.ws.recv())
            except Exception:
                continue
            if msg.get("id") == want_id:
                return msg
        raise TimeoutError(f"cdp id {want_id} timeout")

    def send(self, method, params=None, timeout=30):
        self._id += 1
        mid = self._id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        return self._recv(mid, timeout)

    def eval(self, expr, timeout=30, await_promise=True):
        r = self.send("Runtime.evaluate", {
            "expression": expr,
            "returnByValue": True,
            "awaitPromise": await_promise,
            "userGesture": True,
        }, timeout=timeout)
        res = r.get("result", {})
        if "exceptionDetails" in res:
            raise RuntimeError(f"JS error: {res['exceptionDetails']}")
        return res.get("result", {}).get("value")

    def navigate(self, url, wait=3.0):
        self.send("Page.navigate", {"url": url})
        time.sleep(wait)
        return self.eval("document.readyState + '|' + location.href")

    def title(self):
        return self.eval("document.title")

    def text(self, limit=4000):
        return self.eval(f"document.body ? document.body.innerText.slice(0,{limit}) : ''")

    def click(self, selector, index=0):
        js = f"""
        (() => {{
            const els = document.querySelectorAll({json.dumps(selector)});
            const el = els[{index}];
            if (!el) return 'not found';
            el.scrollIntoView({{block:'center'}});
            el.click();
            return 'clicked';
        }})()
        """
        return self.eval(js)

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass
