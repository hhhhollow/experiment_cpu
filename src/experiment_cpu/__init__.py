"""Entrypoint for the Computer Organization Chapter 3 Virtual Circuit Board."""

from __future__ import annotations

import argparse
import threading
import time
import webbrowser

from .server import create_server


def main() -> None:
    parser = argparse.ArgumentParser(
        description="计算机组成原理第三章虚拟实验箱（A/B/C 三板仿真器）"
    )
    parser.add_argument("--host", default="127.0.0.1", help="监听地址 (默认 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="监听端口 (默认 8765)")
    parser.add_argument("--eeprom", default=None, help="2816 EEPROM 持久化文件路径 (默认 ~/.experiment_cpu/cm_2816_eeprom.json)")
    parser.add_argument("--no-browser", action="store_true", help="启动时不自动打开浏览器")
    args = parser.parse_args()

    kwargs = {"eeprom_path": args.eeprom} if args.eeprom is not None else {}
    httpd, actual_port = create_server(host=args.host, port=args.port, **kwargs)
    url = f"http://{args.host}:{actual_port}"
    print("=" * 64)
    print("  计算机组成原理 · 第三章交互式电路板实验箱 已启动")
    print(f"  访问地址: {url}")
    print("  按 Ctrl+C 停止服务")
    print("=" * 64)

    if not args.no_browser:
        def _open() -> None:
            time.sleep(0.4)
            webbrowser.open(url)
        threading.Thread(target=_open, daemon=True).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭实验箱服务...")
    finally:
        httpd.server_close()
