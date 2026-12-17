"""Outbound bridge for the private PaperStudy mobile client."""
from __future__ import annotations

from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import closing
from dataclasses import dataclass, field
import hashlib
import http.client as http
import json
import re
import threading
from urllib.parse import urlsplit
from urllib.request import getproxies, proxy_bypass
from typing import Callable


_HOST = "127.0.0.1"
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_SITE = re.compile(rf"https://((?:{_LABEL}\.)+chatgpt\.site)/?", re.I | re.ASCII)
_MAX_UPLOAD = 97 * 1024**2
_MAX_JSON = 5_000_000
_MAX_RESULT = 96 * 1024**2
_NET_ERRORS = (http.HTTPException, OSError, ValueError, OverflowError)
_JSON_TYPE = re.compile(r'application/json(?:\s*;\s*charset\s*=\s*"?utf-8"?)?', re.I)
_MULTIPART = re.compile(
    r"""multipart/form-data\s*;\s*boundary=(["]?)[a-zA-Z0-9'()+_,./:=?-]{1,70}\1""", re.I)
_RESULT_TYPES = {"application/json", "application/pdf", "application/zip", "image/jpeg"}
_ID = r"[0-9a-f]{32}"
_PAPER = rf"/api/papers/{_ID}"
_ROUTES = {
    "GET": re.compile(
        rf"/api/(?:health|status|papers)|{_PAPER}(?:/pages/{_ID}(?:\?thumb)?)?"
    ),
    "PATCH": re.compile(_PAPER),
    "DELETE": re.compile(_PAPER),  # The owner's UI obtains confirmation first.
    "POST": re.compile(
        rf"/api/(?:upload|period)|{_PAPER}/(?:pages|analyze|cancel|copy"
        r"|export/(?:report|original|variant|key|all))"
    ),
}


def allowed(method: str, path: str) -> bool:
    """Check the complete request target before sending anything to localhost."""
    return (isinstance(method, str) and method in _ROUTES
            and isinstance(path, str) and _ROUTES[method].fullmatch(path) is not None)


@dataclass(frozen=True)
class _Task:
    id: str
    method: str
    path: str
    content_type: str
    body: bytes | None = field(repr=False)


class _AuthError(Exception):
    pass


class _TooLarge(ValueError):
    pass


def _read(response, limit):
    length = response.getheader("Content-Length")
    if length is not None and not 0 <= int(length) <= limit:
        raise _TooLarge()
    raw = response.read(limit + 1)
    if len(raw) > limit:
        raise _TooLarge()
    if length is not None and len(raw) != int(length):
        raise ValueError("响应不完整")
    return raw


def _local(port, method, path, body=None, headers=None, *, timeout=5, limit=64 * 1024):
    # Only the validated MIME type is propagated. No remote authentication or cookies.
    with closing(http.HTTPConnection(_HOST, port, timeout=timeout)) as conn:
        conn.request(method, path, body=body, headers=headers or {})
        with conn.getresponse() as res:
            return res.status, res.getheader("Content-Type", ""), _read(res, limit)


def _alive(port):
    try:
        code, _, raw = _local(port, "GET", "/api/health")
        data = json.loads(raw)
        return code == 200 and isinstance(data, dict) and data.get("app") == "PaperStudy"
    except (*_NET_ERRORS, RecursionError):
        return False


def _token(port):
    if _alive(port):
        try:
            code, _, raw = _local(port, "GET", "/")
            m = re.search(rb'<meta name="token" content="([a-zA-Z0-9_-]{40})">', raw)
            if code == 200 and m:
                return m[1].decode("ascii")
        except _NET_ERRORS:
            pass
    return None


def _error(status, message):
    return status, "application/json", json.dumps({"error": message}, ensure_ascii=False).encode()


def _forward(port, token, task):
    if not allowed(task.method, task.path):
        return _error(403, "移动端不允许此操作。")
    if task.body is None:
        return _error(413, "内容过大，请分批提交。")
    headers = {}
    content_type = task.content_type
    if not content_type.isascii() or any(ord(c) < 32 or ord(c) == 127 for c in content_type):
        return _error(400, "请求类型无效。")
    if task.method in ("GET", "DELETE"):
        if task.body:
            return _error(400, "请求中不应包含正文。")
    else:
        pattern = _MULTIPART if task.path == "/api/upload" else _JSON_TYPE
        if not pattern.fullmatch(content_type):
            return _error(415, "请检查上传或编辑内容的格式。")
        headers["Content-Type"] = content_type
    if task.method != "GET":
        headers["X-PaperStudy"] = token
    try:
        status, mime, raw = _local(port, task.method, task.path, task.body, headers,
                                   timeout=420, limit=_MAX_RESULT)
        if (not 200 <= status < 600 or 300 <= status < 400
                or mime not in _RESULT_TYPES and not _JSON_TYPE.fullmatch(mime)
                or any(ord(c) < 32 or ord(c) > 126 for c in mime)
                or token.encode() in raw):
            return _error(502, "本机返回了无法安全传输的内容。")
        return status, mime, raw
    except _TooLarge:
        return _error(413, "文件过大，请在电脑上下载或分册导出。")
    except _NET_ERRORS:
        return _error(502, "无法连接本机戴博士学情系统，请检查电脑端工作台。")


class _Relay:
    """Every request uses a fresh, TLS-verified connection to the pinned origin."""

    def __init__(self, site, bearer):
        match = _SITE.fullmatch(site) if isinstance(site, str) else None
        if not match or len(match[1]) > 253:
            raise ValueError("请使用 ChatGPT Site 的 HTTPS 根地址。")
        if not isinstance(bearer, str) or not re.fullmatch(r"[!-~]{18,2400}", bearer):
            raise ValueError("手机连接凭据无效。")
        self.host = match[1].lower()
        self._headers = {
            "OAI-Sites-Authorization": "Bearer " + bearer,
            "X-Study-Client": hashlib.sha256(("zhijuan-relay-auth-v1|" + bearer).encode()).hexdigest(),
        }

    def _connection(self):
        # Respect the workstation's regular HTTPS settings. CONNECT sends the
        # destination only. Service headers are sent inside the verified TLS session.
        proxy = getproxies().get("https")
        if proxy and not proxy_bypass(self.host):
            url = urlsplit(proxy if "://" in proxy else "http://" + proxy)
            if url.scheme != "http" or not url.hostname or url.username is not None:
                raise ValueError("不支持的系统网络配置。")
            conn = http.HTTPSConnection(url.hostname, url.port or 80, timeout=45)
            conn.set_tunnel(self.host, 443)
            return conn
        return http.HTTPSConnection(self.host, timeout=45)

    def _request(self, method, path, body=None, headers=None):
        # http.client does not follow redirects. Do not share headers with _local.
        with closing(self._connection()) as conn:
            conn.request(method, path, body=body, headers={**self._headers, **(headers or {})})
            with conn.getresponse() as res:
                if res.status in (401, 403):
                    raise _AuthError()
                if res.status == 204:
                    return None
                if method == "POST" and res.status in (200, 410):
                    return None
                if method != "GET" or res.status != 200:
                    raise ValueError("中继站请求失败")
                task_id = res.getheader("X-Task-Id", "")
                if not re.fullmatch(_ID, task_id):
                    raise ValueError("任务编号无效")
                path = res.getheader("X-Task-Path", "")
                method = res.getheader("X-Task-Method", "")
                mime = res.getheader("X-Task-Type", "")
                if not allowed(method, path):
                    return _Task(task_id, "", "", "", b"")
                try:
                    raw = _read(res, _MAX_UPLOAD if path == "/api/upload" else _MAX_JSON)
                except _TooLarge:
                    raw = None
                return _Task(task_id, method, path, mime, raw)

    def take(self):
        return self._request("GET", "/relay/take")

    def submit(self, task_id, result):
        status, mime, raw = result
        bearer = self._headers["OAI-Sites-Authorization"].removeprefix("Bearer ")
        if bearer.encode() in raw or self._headers["X-Study-Client"].encode() in raw:
            status, mime, raw = _error(502, "本机返回了无法安全传输的内容。")
        return self._request("POST", "/relay/result/" + task_id, raw, {
            "Content-Type": mime, "X-Task-Status": str(status),
        })


def _process(relay, port, token, task, stop):
    # Retry delivery only. Repeating a local upload, edit or deletion is unsafe.
    result = _forward(port, token, task)
    for delay in (1, 2, 4, 0):
        if stop.is_set():
            return
        try:
            relay.submit(task.id, result)
            return
        except _NET_ERRORS:
            if not delay or stop.wait(delay):
                return


def run(site: str, bearer: str, port: int = 17736,
        event_callback: Callable[[str], None] | None = None) -> None:
    """Poll while the local app is running. Only non-sensitive events reach the caller."""
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("本机端口无效。")
    relay = _Relay(site, bearer)
    notify = event_callback or (lambda state: None)
    token = _token(port)
    if not token:
        notify("stopped")
        return

    stop = threading.Event()
    pending = set()
    recent = deque(maxlen=256)
    delay = 1
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="paper-mobile") as pool:
        try:
            while _alive(port):
                if pending:
                    done, pending = wait(pending, timeout=1 if len(pending) >= 4 else 0,
                                         return_when=FIRST_COMPLETED)
                    for future in done:
                        future.result()
                    if len(pending) >= 4:
                        continue
                try:
                    task = relay.take()
                except _NET_ERRORS:
                    notify("offline")
                    stop.wait(delay)
                    delay = min(delay * 2, 30)
                    continue
                notify("online")
                delay = 1
                if task is None:
                    continue
                if task.id not in recent:
                    recent.append(task.id)
                    pending.add(pool.submit(_process, relay, port, token, task, stop))
        except _AuthError:
            notify("unauthorized")
            return
        finally:
            stop.set()
    notify("stopped")
