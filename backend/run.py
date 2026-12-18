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
    from backend.hub.dotenv import load_env
    load_env()  # 加载仓库根 .env（OSS 凭据等本地环境变量，不入库）
    cfg = Config.from_args(argv)
    errors = cfg.validate_access()
    if errors:
        print("=" * 64)
        print("EarLoop Hub 启动失败：访问配置有问题")
        for err in errors:
            print(f"  - {err}")
        print("=" * 64)
        return 2
    srv = HubServer((cfg.host, int(cfg.port)), Handler, cfg)
    port = srv.server_address[1]
    print("=" * 64)
    print(f"EarLoop Hub 已启动 · 访问模式：{cfg.mode_label()}")
    if cfg.public_mode:
        bind_note = ("（仅本机，由反代对外）" if cfg.is_loopback_bind()
                     else "（对外监听，请确认防火墙只放行反代）")
    else:
        bind_note = ("（仅本机；局域网直连请用 --bind 0.0.0.0）"
                     if cfg.is_loopback_bind() else "（局域网可直连）")
    print(f"  监听      {cfg.host}:{port}{bind_note}")
    if cfg.public_mode:
        base = cfg.public_base_url or f"http://{cfg.host}:{port}"
        media = cfg.media_public_base_url or base
        print(f"  对外地址  {base}")
        print(f"  媒体地址  {media}（签名有效期 {cfg.media_ttl}s）")
        print(f"  登录      {base}/auth?token=…（换签名 Cookie，有效期 {cfg.session_ttl}s）")
        print(f"  访问令牌  {'已启用' if cfg.token else '缺失'}"
              f"（{cfg.token_source or '未配置'}）")
        print(f"  限流      每 IP+令牌 {cfg.rate_limit or 0} 次/分，桶容量 {cfg.rate_burst or 0}")
        print(f"  管理台    {'开启' if cfg.features.get('admin') else '已关闭'}")
        print(f"  编辑器    {'开启（--enable-studio）' if cfg.features.get('studio') else '已关闭（公网默认）'}")
        if cfg.token_generated:
            print(f"  首次生成令牌（已写入 {cfg.token_path()}，请妥善保存）：")
            print(f"    {cfg.token}")
    else:
        print(f"  管理台    http://127.0.0.1:{port}/admin/")
        print(f"  编辑器    http://127.0.0.1:{port}/studio/")
        print(f"  令牌      {'已启用' if cfg.token else '未启用（同网段可直接访问）'}")
    print(f"  资源库    {cfg.courses}")
    print(f"  旧接口    /index.json  /api/courses  /api/upload  /api/delete  /api/rescan")
    print(f"  数据目录  {cfg.data}")
    if not cfg.public_mode:
        print("  手机/平板：同一 WiFi 下用下面任一地址")
        for ip in local_ips():
            print(f"    http://{ip}:{port}/")
    for warn in cfg.warnings():
        print(f"  [注意] {warn}")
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
