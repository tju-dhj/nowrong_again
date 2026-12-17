"""Open the local PaperStudy instance, starting it only when the port is free."""

import argparse
from contextlib import contextmanager
from datetime import datetime
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time


HERE = Path(__file__).resolve().parent
HOST = "127.0.0.1"
PYTHON = HERE / ".runtime" / "Scripts" / "python.exe"
LOG_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PaperStudy"
LOG_FILE = LOG_DIR / "server.log"
TIMEOUT = 35


def _probe(port):
    """Recognize our own health response or confirm a free loopback port."""
    conn = http.client.HTTPConnection(HOST, port, timeout=.3)
    try:
        # Windows may wait two seconds before refusing a loopback connection.
        # After a short connection timeout, still require an exclusive bind to
        # succeed before treating the port as idle. A slow server stays protected.
        try:
            conn.connect()
        except (ConnectionRefusedError, TimeoutError):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as check:
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    check.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                check.bind((HOST, port))
            return "free"
        conn.sock.settimeout(1.5)
        conn.request("GET", "/api/health", headers={"Connection": "close"})
        response = conn.getresponse()
        if response.status == 200 and response.headers.get_content_type() == "application/json":
            record = json.loads(response.read(4097))
            if isinstance(record, dict) and record.get("app") == "PaperStudy":
                return "ready"
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        pass
    finally:
        conn.close()
    # Never follow a redirect or assume an unrelated localhost application is ours.
    return "occupied"


@contextmanager
def _startup_lock(port):
    """A double click on two shortcuts must not launch two workers or reset jobs."""
    if os.name != "nt":
        yield
        return
    import msvcrt

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with (LOG_DIR / f"startup-{port}.lock").open("a+b") as lock:
        if not lock.tell():
            lock.write(b"\0")
            lock.flush()
        deadline = time.monotonic() + TIMEOUT
        while True:
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("另一个窗口正在启动戴博士学情系统，请稍后再试。") from None
                time.sleep(.25)
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def _spawn(port):
    if not PYTHON.is_file():
        raise RuntimeError("缺少运行环境，请先运行同目录下的“首次安装.cmd”。")
    if not (HERE / "server.py").is_file() or not (HERE / "static/index.html").is_file():
        raise RuntimeError("启动文件不完整，请先将整个戴博士学情系统文件夹解压到本机。")
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    if LOG_FILE.exists() and LOG_FILE.stat().st_size > 2 * 1024 ** 2:
        LOG_FILE.replace(LOG_DIR / "server.previous.log")
    env = {**os.environ, "PAPERSTUDY_PORT": str(port)}
    # python.exe is deliberate: PDF rendering uses a child interpreter with
    # binary stdin/stdout. CREATE_NO_WINDOW hides the service without pythonw.exe.
    with LOG_FILE.open("ab", buffering=0) as log:
        log.write(f"\n{datetime.now().isoformat(timespec='seconds')} PaperStudy {port}\n".encode())
        return subprocess.Popen(
            [str(PYTHON), "-E", "-s", "-B", "-X", "utf8", "-u", "server.py"],
            cwd=HERE, env=env, shell=False, stdin=subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT, close_fds=True,
            creationflags=(getattr(subprocess, "CREATE_NO_WINDOW", 0)
                           | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)),
            start_new_session=(os.name != "nt"),
        )


def ensure_running(port):
    if _probe(port) == "ready":
        return
    with _startup_lock(port):
        state = _probe(port)
        if state == "ready":
            return
        if state != "free":
            raise RuntimeError(f"本机端口 {port} 已占用，无法确认服务为戴博士学情系统，因此没有打开页面。")
        process = _spawn(port)
        deadline = time.monotonic() + TIMEOUT
        while time.monotonic() < deadline:
            if _probe(port) == "ready":
                return
            if process.poll() is not None:
                raise RuntimeError(f"服务启动失败。请运行“首次安装.cmd”修复依赖，或查看日志 {LOG_FILE}。")
            time.sleep(.25)
        raise RuntimeError(f"戴博士学情系统未能及时启动，请稍后再试。日志位置为 {LOG_FILE}。")


def main():
    parser = argparse.ArgumentParser(description="启动或打开本机学情诊断工作台")
    parser.add_argument("--no-browser", action="store_true", help="仅启动服务，不打开浏览器")
    args = parser.parse_args()
    try:
        port = int(os.environ.get("PAPERSTUDY_PORT") or "17736")
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        print("PAPERSTUDY_PORT 必须为 1 到 65535 之间的整数。", file=sys.stderr)
        return 2
    url = f"http://{HOST}:{port}/"
    try:
        ensure_running(port)
    except (RuntimeError, OSError) as e:
        print(f"戴博士学情系统未启动。{e}", file=sys.stderr)
        return 1
    print(f"戴博士学情系统已就绪  {url}")
    if not args.no_browser:
        try:
            os.startfile(url)
        except (AttributeError, OSError):
            print(f"无法打开默认浏览器。请在浏览器中访问 {url}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
