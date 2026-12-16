"""出站 HTTP 守卫：URL 导入不能变成打内网的跳板。

Hub 允许用链接「添加课程」（`/api/v1/ingest`、`/api/v1/import/langstu`），
服务端会主动去下载链接指向的媒体。公网暴露后这是唯一的服务端出站通道，
如果不加限制，任何拿到令牌的人都能让 Hub 去 `http://127.0.0.1:<端口>/…`
或 `http://169.254.169.254/…` 取东西 —— 典型的 SSRF。

策略（见 docs/security/public-exposure-threat-model.md）：

  - 只允许 http/https，其它协议（file:、gopher:、ftp:）一律拒绝；
  - 局域网模式（dev，没有公网入口）保持原行为，方便从 NAS / 本机服务导入；
  - 公网模式下拒绝回环、链路本地（含云元数据 169.254.169.254 / fd00:ec2::254）、
    未指定地址与组播，以及 localhost / *.localhost / metadata 这类名字；
  - 私网段（10/8、172.16/12、192.168/16）仍然放行：家庭 NAS 是最常见的合法来源；
  - 重定向逐跳复查，避免「公网 URL 302 到 127.0.0.1」绕过。

用法：入口处开启限制，之后该线程内的所有出站请求自动生效：

    with local_allowed(not cfg.public_mode):
        ...  # 这里面的 open_url / check 都会按策略校验
"""
from __future__ import annotations

import ipaddress
import socket
import threading
from contextlib import contextmanager
from urllib.parse import urlsplit
from urllib.request import (HTTPRedirectHandler, Request, build_opener)

ALLOWED_SCHEMES = ("http", "https")
# 云厂商元数据服务的名字与地址（IP 部分由地址判定覆盖，这里补名字）
BLOCKED_HOSTS = frozenset({
    "localhost", "metadata", "metadata.google.internal", "instance-data",
    "metadata.tencentyun.com", "100.100.100.200",
})
# IPv6 元数据地址不在链路本地段内，单独列出
BLOCKED_ADDRESSES = frozenset({"fd00:ec2::254"})

_STATE = threading.local()


class UrlBlocked(ValueError):
    """目标地址被出站策略拒绝；消息直接给用户看。"""


def local_allowed() -> bool:
    """当前线程是否允许访问本机/链路本地地址（默认允许，保持 dev 行为）。"""
    return bool(getattr(_STATE, "allow_local", True))


@contextmanager
def local_allowed_scope(flag: bool):
    """在 with 块内临时切换策略；退出时恢复原值。"""
    previous = getattr(_STATE, "allow_local", True)
    _STATE.allow_local = bool(flag)
    try:
        yield
    finally:
        _STATE.allow_local = previous


def _is_local_address(ip) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return _is_local_address(ip.ipv4_mapped)
    return (ip.is_loopback or ip.is_link_local or ip.is_unspecified
            or ip.is_multicast or str(ip) in BLOCKED_ADDRESSES)


def _resolve(host: str, port: int | None) -> list:
    try:
        infos = socket.getaddrinfo(host, port or 0, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError, OSError):
        # 解析不了就交给真正的请求去报错，这里不冒充「被拒绝」
        return []
    out = []
    for info in infos:
        try:
            out.append(ipaddress.ip_address(info[4][0].split("%", 1)[0]))
        except ValueError:
            continue
    return out


def check(url: str) -> str:
    """校验一个出站 URL；不通过抛 UrlBlocked，通过原样返回。"""
    text = str(url or "").strip()
    parts = urlsplit(text)
    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise UrlBlocked("只支持 http:// 或 https:// 链接")
    host = (parts.hostname or "").strip().lower()
    if not host:
        raise UrlBlocked("链接里没有可识别的主机名")
    if local_allowed():
        return text
    if host in BLOCKED_HOSTS or host.endswith(".localhost"):
        raise UrlBlocked("公网模式下不允许导入本机/内网元数据地址；"
                         "请把文件上传到 Hub，或用一台可公开访问的地址")
    try:
        literal = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        literal = None
    addresses = [literal] if literal is not None else _resolve(host, parts.port)
    for ip in addresses:
        if _is_local_address(ip):
            raise UrlBlocked(f"公网模式下不允许导入本机/内网地址（{host} → {ip}）；"
                             "请改用上传文件")
    return text


class _GuardedRedirect(HTTPRedirectHandler):
    """302 也要复查：公网地址跳到 127.0.0.1 是常见的 SSRF 绕过手法。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener():
    return build_opener(_GuardedRedirect)


def open_url(url: str, *, timeout: float = 30, headers: dict | None = None,
             data: bytes | None = None, method: str | None = None):
    """校验后发起请求；返回值与 urllib.request.urlopen 一致。"""
    check(url)
    req = Request(url, data=data, headers=dict(headers or {}), method=method)
    return _opener().open(req, timeout=timeout)
