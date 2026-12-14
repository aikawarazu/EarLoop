#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给局域网资源站挂一个固定名字与自动发现能力（零依赖，只用标准库）。

做两件事：

1. mDNS / Bonjour 广播：让 `langsync.local` 指向本机，
   同时注册 `_lingua._tcp` 服务，macOS / iOS / Windows 浏览器可以直接访问
   http://langsync.local:31366/

2. UDP 广播应答：手机 App 不知道名字也知道 IP 时，往 255.255.255.255:31367
   喊一声 LINGUA_DISCOVER，本服务回一段 JSON（名称 / 端口 / 地址）。
   Android 的 getaddrinfo 对 .local 支持并不可靠，所以 App 走这条路最稳。

端口 5353 被系统（Windows 的 Dnscache、mDNSResponder）占用是常态，
抢不到就安静降级，只保留 UDP 广播，不影响 HTTP 服务本身。
"""

from __future__ import annotations

import json
import socket
import struct
import threading

DNS_A = 1
DNS_PTR = 12
DNS_TXT = 16
DNS_AAAA = 28
DNS_SRV = 33
DNS_ANY = 255
CLASS_IN = 1
CACHE_FLUSH = 0x8000
MDNS_GROUP = "224.0.0.251"
MDNS_PORT = 5353
BEACON_PORT = 31367
BEACON_QUERY = b"LINGUA_DISCOVER/1"


# --------------------------------------------------------------------------- 报文

def encode_name(name: str) -> bytes:
    out = b""
    for label in name.strip(".").split("."):
        if not label:
            continue
        raw = label.encode("utf-8")
        out += bytes([len(raw)]) + raw
    return out + b"\x00"


def decode_name(data: bytes, off: int) -> tuple[str, int]:
    """读取域名，遇到压缩指针就跳过去；返回 (名字, 下一个字节位置)。"""
    parts: list[str] = []
    jumped = False
    end = off
    guard = 0
    while off < len(data) and guard < 128:
        guard += 1
        size = data[off]
        if size == 0:
            off += 1
            if not jumped:
                end = off
            break
        if size & 0xC0 == 0xC0:
            ptr = ((size & 0x3F) << 8) | data[off + 1]
            if not jumped:
                end = off + 2
            off = ptr
            jumped = True
            continue
        off += 1
        parts.append(data[off:off + size].decode("utf-8", "replace"))
        off += size
    return ".".join(parts), (end if jumped else off)


def record(name: str, rtype: int, rdata: bytes, ttl: int = 120, flush: bool = False) -> bytes:
    rclass = CLASS_IN | (CACHE_FLUSH if flush else 0)
    return encode_name(name) + struct.pack(">HHIH", rtype, rclass, ttl, len(rdata)) + rdata


def a_record(host: str, ip: str, ttl: int = 120) -> bytes:
    return record(host, DNS_A, socket.inet_aton(ip), ttl, flush=True)


def ptr_record(service: str, instance: str, ttl: int = 4500) -> bytes:
    return record(service, DNS_PTR, encode_name(instance), ttl)


def srv_record(instance: str, target: str, port: int, ttl: int = 120) -> bytes:
    return record(instance, DNS_SRV, struct.pack(">HHH", 0, 0, port) + encode_name(target), ttl, flush=True)


def txt_record(instance: str, pairs: dict, ttl: int = 4500) -> bytes:
    body = b""
    for k, v in pairs.items():
        item = f"{k}={v}".encode("utf-8")
        body += bytes([min(len(item), 255)]) + item[:255]
    if not body:
        body = b"\x00"
    return record(instance, DNS_TXT, body, ttl, flush=True)


def parse_questions(data: bytes) -> list[tuple[str, int]]:
    try:
        total = struct.unpack(">H", data[4:6])[0]
    except struct.error:
        return []
    if total <= 0 or total > 64:
        return []
    out: list[tuple[str, int]] = []
    off = 12
    for _ in range(total):
        name, off = decode_name(data, off)
        if off + 4 > len(data):
            break
        qtype, _qclass = struct.unpack(">HH", data[off:off + 4])
        off += 4
        out.append((name.lower(), qtype))
    return out


def is_response(data: bytes) -> bool:
    return len(data) >= 4 and bool(data[2] & 0x80)


# --------------------------------------------------------------------------- 广告器

class Advertiser:
    """同时跑 mDNS 响应器与 UDP 广播应答器。

    用法::

        adv = Advertiser(port=31366, ips=["192.168.1.8"])
        adv.start()
        ...
        adv.stop()
    """

    def __init__(self, port: int, ips: list[str], host: str = "langsync.local",
                 site_name: str = "Lingua 资源站", service: str = "_lingua._tcp.local"):
        self.port = port
        self.ips = [ip for ip in ips if self._usable_ip(ip)]
        self.host = self._normalize(host)
        self.site_name = site_name
        self.service = service
        self.instance = f"{site_name}.{service}"
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._mdns_sock: socket.socket | None = None
        self._beacon_sock: socket.socket | None = None
        self.mdns_ok = False
        self.beacon_ok = False
        self.error = ""

    # ---------------------------------------------------------------- 公共
    @staticmethod
    def _usable_ip(ip: str) -> bool:
        return bool(ip) and ip.count(".") == 3 and not ip.startswith("127.")

    @staticmethod
    def _normalize(host: str) -> str:
        h = (host or "langsync").strip().lower().rstrip(".")
        for suffix in (".local",):
            if h.endswith(suffix):
                h = h[: -len(suffix)]
        h = h.split(".")[0] or "langsync"
        return h + ".local"

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/"

    def start(self) -> "Advertiser":
        self._start_mdns()
        self._start_beacon()
        return self

    def stop(self) -> None:
        self._stop.set()
        for sock in (self._mdns_sock, self._beacon_sock):
            if sock is None:
                continue
            try:
                sock.close()
            except Exception:
                pass
        for t in self._threads:
            t.join(timeout=1.5)
        self._threads.clear()

    def describe(self) -> str:
        bits = []
        if self.mdns_ok:
            bits.append(f"mDNS {self.host}")
        if self.beacon_ok:
            bits.append(f"UDP {BEACON_PORT} 自动发现")
        return "、".join(bits) if bits else (self.error or "未启用")

    # ---------------------------------------------------------------- mDNS
    def _records(self) -> list[bytes]:
        out: list[bytes] = []
        for ip in self.ips:
            out.append(a_record(self.host, ip))
        out.append(ptr_record(self.service, self.instance))
        out.append(srv_record(self.instance, self.host, self.port))
        out.append(txt_record(self.instance, {"path": "/", "v": "1", "name": self.site_name}))
        return out

    def _matches(self, qname: str) -> bool:
        qname = qname.lower().rstrip(".")
        targets = {
            self.host.lower().rstrip("."),
            self.service.lower().rstrip("."),
            self.instance.lower().rstrip("."),
        }
        if qname in targets:
            return True
        # _services._dns-sd._udp.local：Bonjour 的服务类型枚举
        return qname == "_services._dns-sd._udp.local" or qname.endswith("." + self.service.lower().rstrip("."))

    def _reply(self, questions: list[tuple[str, int]]) -> bytes | None:
        if not any(self._matches(name) for name, _ in questions):
            return None
        answers = self._records()
        header = struct.pack(">HHHHHH", 0, 0x8400, 0, len(answers), 0, 0)
        return header + b"".join(answers)

    def _start_mdns(self) -> None:
        if not self.ips:
            self.error = "没有可用的局域网 IP"
            return
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
                except OSError:
                    pass
            sock.bind(("", MDNS_PORT))
            mreq = struct.pack("=4sl", socket.inet_aton(MDNS_GROUP), socket.INADDR_ANY)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
            sock.settimeout(0.5)
        except OSError as e:
            self.error = f"mDNS 端口 5353 被占用（{e}），已跳过"
            return

        self._mdns_sock = sock
        self.mdns_ok = True

        def loop() -> None:
            announce_at = [0.0, 1.0, 2.5]
            import time
            start = time.monotonic()
            while not self._stop.is_set():
                # 主动通告几轮，让已经在网里的设备刷新缓存
                while announce_at and time.monotonic() - start >= announce_at[0]:
                    announce_at.pop(0)
                    self._send(sock, self._reply([(self.host, DNS_A), (self.service, DNS_PTR)]))
                try:
                    data, _addr = sock.recvfrom(9000)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if is_response(data):
                    continue
                questions = parse_questions(data)
                if questions:
                    self._send(sock, self._reply(questions))

        thread = threading.Thread(target=loop, name="mdns-advertise", daemon=True)
        thread.start()
        self._threads.append(thread)

    @staticmethod
    def _send(sock: socket.socket, packet: bytes | None) -> None:
        if not packet:
            return
        try:
            sock.sendto(packet, (MDNS_GROUP, MDNS_PORT))
        except OSError:
            pass

    # ---------------------------------------------------------------- UDP 广播
    def _payload(self) -> dict:
        return {
            "kind": "lingua-lan",
            "name": self.site_name,
            "host": self.host,
            "port": self.port,
            "ips": self.ips,
        }

    def _start_beacon(self) -> None:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.bind(("", BEACON_PORT))
            sock.settimeout(0.5)
        except OSError as e:
            self.error = (self.error + "；" if self.error else "") + f"UDP {BEACON_PORT} 不可用（{e}）"
            return

        self._beacon_sock = sock
        self.beacon_ok = True
        body = json.dumps(self._payload(), ensure_ascii=False).encode("utf-8")

        def loop() -> None:
            while not self._stop.is_set():
                try:
                    data, addr = sock.recvfrom(2048)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not data.startswith(BEACON_QUERY[:15]):
                    continue
                try:
                    sock.sendto(body, addr)
                except OSError:
                    pass

        thread = threading.Thread(target=loop, name="udp-beacon", daemon=True)
        thread.start()
        self._threads.append(thread)


def probe(timeout: float = 1.2, port: int = BEACON_PORT) -> list[dict]:
    """反向探测：本机自己扫一遍，用来验证广播是否生效。"""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(timeout)
        sock.sendto(BEACON_QUERY, ("255.255.255.255", port))
    except OSError:
        return []
    found: list[dict] = []
    seen: set[str] = set()
    import time
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            data, _addr = sock.recvfrom(4096)
        except socket.timeout:
            break
        except OSError:
            break
        try:
            item = json.loads(data.decode("utf-8"))
        except Exception:
            continue
        key = f"{item.get('name')}|{item.get('port')}"
        if key in seen:
            continue
        seen.add(key)
        found.append(item)
    sock.close()
    return found
