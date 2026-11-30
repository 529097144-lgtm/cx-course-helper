# -*- coding: utf-8 -*-
"""极简 WebSocket 客户端（仅客户端，RFC6455），用于 CDP。

目标机器不一定装了 websocket-client，所以内置这一份；接口只实现 cdp.py 用到的
create_connection / send / recv / settimeout / close。
"""
import base64
import hashlib
import os
import socket
import ssl
import struct
import urllib.parse

_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WebSocket(object):
    def __init__(self, url, timeout=30):
        u = urllib.parse.urlsplit(url)
        host = u.hostname
        port = u.port or (443 if u.scheme == "wss" else 80)
        path = u.path or "/"
        if u.query:
            path += "?" + u.query
        raw = socket.create_connection((host, port), timeout=timeout)
        if u.scheme == "wss":
            ctx = ssl.create_default_context()
            raw = ctx.wrap_socket(raw, server_hostname=host)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        raw.sendall(req.encode())
        # 读响应头
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = raw.recv(4096)
            if not chunk:
                raise ConnectionError("handshake failed")
            buf += chunk
        head, _, rest = buf.partition(b"\r\n\r\n")
        status = head.split(b"\r\n")[0]
        if b"101" not in status:
            raise ConnectionError("websocket handshake rejected: " + status.decode("latin1"))
        self.sock = raw
        self._buf = rest
        self._closed = False

    # ---- 底层收发 ----
    def _recv_exact(self, n):
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("socket closed")
            self._buf += chunk
        data, self._buf = self._buf[:n], self._buf[n:]
        return data

    def _send_frame(self, payload, opcode=0x1):
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        mask = os.urandom(4)
        header = bytearray()
        header.append(0x80 | opcode)
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", length)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", length)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def _recv_message(self):
        while True:
            b1, b2 = self._recv_exact(2)
            fin = b1 & 0x80
            opcode = b1 & 0x0F
            masked = b2 & 0x80
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._recv_exact(8))[0]
            mask = self._recv_exact(4) if masked else None
            data = self._recv_exact(length)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if opcode == 0x8:  # close
                self._closed = True
                raise ConnectionError("websocket closed by peer")
            if opcode == 0x9:  # ping -> pong
                self._send_frame(data, opcode=0xA)
                continue
            if opcode == 0xA:  # pong
                continue
            if opcode in (0x1, 0x2, 0x0):
                if fin:
                    return data.decode("utf-8", "replace")
                parts = [data]
                while True:
                    b1, b2 = self._recv_exact(2)
                    fin2 = b1 & 0x80
                    op2 = b1 & 0x0F
                    ln = b2 & 0x7F
                    if ln == 126:
                        ln = struct.unpack(">H", self._recv_exact(2))[0]
                    elif ln == 127:
                        ln = struct.unpack(">Q", self._recv_exact(8))[0]
                    m = self._recv_exact(4) if (b2 & 0x80) else None
                    d2 = self._recv_exact(ln)
                    if m:
                        d2 = bytes(b ^ m[i % 4] for i, b in enumerate(d2))
                    parts.append(d2)
                    if fin2:
                        return b"".join(parts).decode("utf-8", "replace")

    # ---- 对外接口 ----
    def send(self, data):
        self._send_frame(data, opcode=0x1)

    def recv(self):
        return self._recv_message()

    def settimeout(self, t):
        try:
            self.sock.settimeout(t)
        except Exception:
            pass

    def close(self):
        try:
            self._send_frame(b"", opcode=0x8)
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


def create_connection(url, timeout=30):
    return WebSocket(url, timeout=timeout)
