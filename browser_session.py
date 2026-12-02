"""从该账号的 Chromium 数据目录发现并验证本机调试会话。"""
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import re
from urllib.parse import urlsplit


INSTANCE_PATH = re.compile(r"/devtools/browser/[0-9a-zA-Z-]+")


def debugger_json(port, path, timeout=4):
    connection = HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        connection.request("GET", path)
        with connection.getresponse() as response:
            if response.status != 200:
                raise OSError(f"本机浏览器调试接口返回 HTTP {response.status}")
            return json.loads(response.read(4_000_000))
    except (HTTPException, ValueError) as exc:
        raise OSError("无法读取本机浏览器调试接口") from exc
    finally:
        connection.close()


def matches_browser(port, instance, timeout=0.6):
    try:
        version = debugger_json(port, "/json/version", timeout)
        address = urlsplit(version.get("webSocketDebuggerUrl", ""))
        return (address.scheme == "ws" and address.hostname in ("localhost", "127.0.0.1", "::1")
                and address.port == port and address.path == instance and address.username is None)
    except (AttributeError, OSError, ValueError):
        return False


def read_browser_session(profile, timeout=0.6):
    try:
        with (Path(profile) / "DevToolsActivePort").open(encoding="ascii") as file:
            port = int(file.readline(12).strip())
            instance = file.readline(128).strip()
    except (OSError, ValueError):
        return None
    if 0 < port <= 65535 and INSTANCE_PATH.fullmatch(instance) and matches_browser(port, instance, timeout):
        return port, instance
    return None
