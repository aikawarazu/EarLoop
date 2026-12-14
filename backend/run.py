"""EarLoop Hub 入口：python backend/run.py --data ./data --port 31366"""
from __future__ import annotations

import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.hub.config import Config  # noqa: E402
from backend.hub.http import Handler, HubServer  # noqa: E402


def local_ips() -> list[str]:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
        finally:
            s.close()
        if ip and not ip.startswith("127."):
            return [ip]
    except OSError:
        pass
    return ["127.0.0.1"]


def start_mdns(cfg: Config, port: int):
    if cfg.no_mdns:
        return None
    try:
        tools = ROOT / "lingua-android" / "tools" / "webserve"
        if str(tools) not in sys.path:
            sys.path.insert(0, str(tools))
        from mdns import Advertiser
        adv = Advertiser(port=port, ips=local_ips(), host=cfg.mdns_name,
                         site_name="EarLoop 资源中心")
        adv.start()
        return adv
    except Exception as e:
        print(f"  mDNS 未启动：{e}")
        return None


def main(argv=None) -> int:
    cfg = Config.from_args(argv)
    srv = HubServer((cfg.host, int(cfg.port)), Handler, cfg)
    port = srv.server_address[1]
    print("=" * 64)
    print("EarLoop 资源中心已启动（局域网只读/写入均无账号）")
    print(f"  管理台    http://127.0.0.1:{port}/admin/")
    print(f"  资源库    {cfg.courses}")
    print(f"  编辑器    http://127.0.0.1:{port}/studio/")
    print(f"  旧接口    /index.json  /api/courses  /api/upload  /api/delete  /api/rescan")
    print(f"  数据目录  {cfg.data}")
    print("  手机/平板：同一 WiFi 下用下面任一地址")
    for ip in local_ips():
        print(f"    http://{ip}:{port}/")
    adv = start_mdns(cfg, port)
    if adv is not None:
        print(f"  固定地址：{adv.url}")
    print("=" * 64)

    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if adv is not None:
            try:
                adv.stop()
            except Exception:
                pass
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
