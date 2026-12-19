# -*- coding: utf-8 -*-
"""男女声互转 · 网页版启动入口。

用法：
    python web.py                 # 默认 http://127.0.0.1:8000 ，自动打开浏览器
    python web.py --port 8080
    python web.py --host 0.0.0.0  # 局域网访问（注意：麦克风实时变声在非 localhost 的 HTTP 下会被浏览器禁用）
    python web.py --no-browser

未显式指定端口时，8000 被占用会自动顺延到空闲端口（8001–8020）。
"""
from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser

BASE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.join(BASE, "pylibs"), os.path.join(BASE, "src"), BASE):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _port_available(host: str, port: int) -> bool:
    """尝试真实 bind 一次，判断端口是否可用（Windows 下不设置 SO_REUSEADDR，避免误判）。"""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    s = socket.socket(family, socket.SOCK_STREAM)
    try:
        s.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _open_when_ready(url: str, health_url: str, timeout: float = 15.0) -> None:
    """等健康检查通了再打开浏览器，避免先弹出一个「无法访问」。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(health_url, timeout=1.0) as r:
                if r.status == 200:
                    webbrowser.open(url)
                    return
        except Exception:
            time.sleep(0.3)


def main() -> int:
    parser = argparse.ArgumentParser(description="男女声互转 · 网页版（FastAPI）")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认仅本机）")
    parser.add_argument("--port", type=int, default=None,
                        help="端口（默认 8000；未指定且被占用时自动顺延到 8001–8020）")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--reload", action="store_true", help="开发模式：代码变动自动重载")
    args = parser.parse_args()

    preferred = args.port if args.port is not None else 8000
    if args.port is not None:
        if not _port_available(args.host, args.port):
            print(f"[ERROR] 端口 {args.port} 已被占用，请换一个端口：python web.py --port {args.port + 1}")
            return 1
    elif not _port_available(args.host, preferred):
        found = None
        for p in range(preferred + 1, preferred + 21):
            if _port_available(args.host, p):
                found = p
                break
        if found is None:
            print(f"[ERROR] 端口 {preferred}–{preferred + 20} 都被占用，请用 --port 指定其他端口。")
            return 1
        print(f"[提示] 端口 {preferred} 已被占用，改用 {found}。", flush=True)
        preferred = found
    args.port = preferred

    try:
        import uvicorn
    except Exception as e:  # pragma: no cover
        print("[ERROR] 缺少网页版依赖：", e)
        print("请先运行 安装.bat，或执行：pip install -r requirements.txt --target pylibs")
        return 1

    probe_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    url = f"http://{probe_host}:{args.port}"
    health = f"{url}/api/health"

    if not args.no_browser and not args.reload:
        threading.Thread(
            target=_open_when_ready, args=(url, health), daemon=True
        ).start()

    print("=" * 58)
    print("  男女声互转 · 网页版")
    print(f"  页面地址：{url}")
    print(f"  接口文档：{url}/docs")
    print("  实时麦克风支持：http://127.0.0.1 或 http://localhost 可直接使用")
    print("  按 Ctrl+C 停止服务")
    print("=" * 58, flush=True)

    try:
        uvicorn.run(
            "webapp.app:app",
            host=args.host,
            port=args.port,
            reload=args.reload,
            log_level="info",
        )
    except KeyboardInterrupt:
        pass
    except OSError as e:
        print(f"[ERROR] 无法监听 {args.host}:{args.port}：{e}")
        print("端口可能已被占用，换一个端口：python web.py --port 8001")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
