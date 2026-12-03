"""启动 Agent 运行面板。

用法：PYTHONPATH=src python -m agent_run_panel --port 8765
"""

import argparse
import webbrowser

from .server import PanelServer
from .store import RunStore


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Agent 运行面板：实时工具时间线、人工审批、取消与产物下载。")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认 127.0.0.1")
    parser.add_argument("--port", type=int, default=8765, help="监听端口，默认 8765")
    parser.add_argument("--speed", type=float, default=1.0, help="延迟倍率，越小运行越快")
    parser.add_argument("--open", action="store_true", help="启动后打开浏览器")
    args = parser.parse_args(argv)
    if args.speed <= 0:
        parser.error("--speed 必须大于 0")

    store = RunStore(delay_scale=args.speed)
    server = PanelServer((args.host, args.port), store)
    url = f"http://{args.host}:{server.server_address[1]}/"
    print(f"Agent 运行面板已启动：{url}\n危险工具执行前会等待审批；Ctrl+C 退出。", flush=True)
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭服务…", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
