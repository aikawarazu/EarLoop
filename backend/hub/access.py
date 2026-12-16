"""公网访问模式的安全原语：会话 Cookie、媒体签名、限流、反代头解析。

这里只放纯函数与小状态对象，不依赖 Handler；http.py 负责调用它们并把结果
映射成 HTTP 响应。设计目标：

  - 公网模式只有一条入口：先用全局访问令牌换签名 Cookie，之后浏览器靠 Cookie；
  - 媒体 URL 自带 HMAC 签名与过期时间，可被 <audio>/CDN/播放器直接拉取，
    不需要 Cookie，也不会因为 URL 泄漏而永久可用；
  - 限流按「客户端 IP + 令牌指纹」做令牌桶，超限返回 429 + Retry-After。

所有密钥都由访问令牌派生（HMAC-SHA256 + 用途标签），不落盘、不额外配置：
令牌一换，旧 Cookie 与旧媒体签名同时失效。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import threading
import time
from urllib.parse import quote

SESSION_COOKIE = "lingua_session"
TOKEN_COOKIE = "lingua_token"
SESSION_VERSION = "v1"

MEDIA_LABEL = b"earloop-media-v1"
SESSION_LABEL = b"earloop-session-v1"
RATE_LABEL = b"earloop-rate-v1"

MEDIA_PATH_PREFIX = "/media/"


# ---------------------------------------------------------------- 编码工具

def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + pad).encode("ascii"))


def derive(secret: str, label: bytes) -> bytes:
    """从访问令牌派生用途密钥；令牌为空时退化为进程内空密钥（dev 不启用签名）。"""
    return hmac.new(str(secret or "").encode("utf-8"), label, hashlib.sha256).digest()


def _sign(key: bytes, message: str) -> str:
    return _b64e(hmac.new(key, message.encode("utf-8"), hashlib.sha256).digest())


def _verify(key: bytes, message: str, signature: str) -> bool:
    if not signature:
        return False
    try:
        return hmac.compare_digest(_sign(key, message), str(signature))
    except (TypeError, ValueError):
        return False


def token_tag(token: str) -> str:
    """令牌指纹：只用于限流分桶与日志，不泄漏令牌本身。"""
    if not token:
        return "anon"
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------- 会话 Cookie

def issue_session(key: bytes, ttl: int, now: float | None = None) -> str:
    stamp = int(now if now is not None else time.time())
    payload = {"v": SESSION_VERSION, "iat": stamp, "exp": stamp + int(ttl)}
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    body = _b64e(raw)
    return f"{SESSION_VERSION}.{body}.{_sign(key, SESSION_VERSION + '.' + body)}"


def verify_session(key: bytes, value: str, now: float | None = None) -> dict | None:
    """校验签名与过期时间；通过返回载荷，否则 None。"""
    text = str(value or "")
    parts = text.split(".")
    if len(parts) != 3 or parts[0] != SESSION_VERSION:
        return None
    if not _verify(key, parts[0] + "." + parts[1], parts[2]):
        return None
    try:
        payload = json.loads(_b64d(parts[1]))
    except (ValueError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    stamp = int(now if now is not None else time.time())
    try:
        if int(payload.get("exp") or 0) <= stamp:
            return None
    except (TypeError, ValueError):
        return None
    return payload


# ---------------------------------------------------------------- 媒体签名

def media_message(sid: str, rel: str, expires: int) -> str:
    return f"{MEDIA_PATH_PREFIX}{sid}/{rel}?exp={int(expires)}"


def sign_media(key: bytes, sid: str, rel: str, expires: int) -> str:
    return _sign(key, media_message(sid, rel, expires))


def media_url(base: str, key: bytes, sid: str, rel: str, ttl: int,
              now: float | None = None) -> str:
    """生成带 exp/sig 的绝对媒体地址；rel 里的子目录保持原样。"""
    stamp = int(now if now is not None else time.time())
    expires = stamp + max(1, int(ttl))
    sig = sign_media(key, sid, rel, expires)
    return (f"{str(base).rstrip('/')}{MEDIA_PATH_PREFIX}{quote(str(sid))}"
            f"/{quote(str(rel), safe='/')}?exp={expires}&sig={sig}")


def check_media(key: bytes, sid: str, rel: str, expires, sig: str,
                now: float | None = None) -> str:
    """返回空串表示签名有效；否则返回人类可读的拒绝原因。"""
    try:
        exp = int(str(expires or "0"))
    except (TypeError, ValueError):
        return "媒体签名缺少有效期"
    if exp <= 0:
        return "媒体签名缺少有效期"
    if not sig:
        return "媒体地址缺少签名"
    if not _verify(key, media_message(sid, rel, exp), sig):
        return "媒体签名无效"
    stamp = int(now if now is not None else time.time())
    if exp <= stamp:
        return "媒体签名已过期，请刷新页面重新获取地址"
    return ""


# ---------------------------------------------------------------- 令牌桶限流

class RateLimiter:
    """按 key 的令牌桶：capacity=burst，按 per_minute 匀速回填。

    per_minute <= 0 时 limiter 不应被创建（http.py 里为 None 即关闭）。
    """

    CLEAN_THRESHOLD = 4096
    IDLE_SECONDS = 600.0
    # 桶数量的硬上限：客户端 IP 来自反代头，理论上可以被大量不同的值灌爆
    MAX_BUCKETS = 8192

    def __init__(self, per_minute: int, burst: int = 0) -> None:
        self.per_minute = max(1, int(per_minute or 1))
        self.capacity = max(1, int(burst or self.per_minute))
        self._rate = self.per_minute / 60.0
        self._lock = threading.Lock()
        self._buckets: dict[str, tuple[float, float]] = {}

    def hit(self, key: str, now: float | None = None) -> tuple[bool, float]:
        """消耗一个令牌；返回 (是否放行, 建议的 Retry-After 秒)。"""
        stamp = float(now if now is not None else time.time())
        with self._lock:
            self._maybe_clean(stamp)
            if key not in self._buckets and len(self._buckets) >= self.MAX_BUCKETS:
                # 桶已满：淘汰最久没动的桶。宁可让个别计数归零，也不能因为
                # 桶满就把所有新客户端一并拒掉（那等于自伤式 DoS）。
                oldest = min(self._buckets, key=lambda k: self._buckets[k][1])
                self._buckets.pop(oldest, None)
            tokens, last = self._buckets.get(key, (float(self.capacity), stamp))
            tokens = min(float(self.capacity), tokens + (stamp - last) * self._rate)
            if tokens >= 1.0:
                self._buckets[key] = (tokens - 1.0, stamp)
                return True, 0.0
            self._buckets[key] = (tokens, stamp)
            retry = (1.0 - tokens) / self._rate
            return False, max(0.05, min(float(self.per_minute * 60), retry))

    def _maybe_clean(self, now: float) -> None:
        if len(self._buckets) < self.CLEAN_THRESHOLD:
            return
        stale = [k for k, (_tokens, last) in self._buckets.items()
                 if now - last > self.IDLE_SECONDS]
        for key in stale:
            self._buckets.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


# ---------------------------------------------------------------- 反代头

def _first(value: str) -> str:
    return str(value or "").split(",")[0].strip()


def _last(value: str) -> str:
    """取多段头里最靠右的一段（即最近一跳代理追加的那个值）。"""
    parts = [p.strip() for p in str(value or "").split(",") if p.strip()]
    return parts[-1] if parts else ""


def _host_with_port(host: str, port: str) -> str:
    """X-Forwarded-Host 不带端口时用 X-Forwarded-Port 补齐；默认端口不补。"""
    host = str(host or "").strip()
    if not host or ":" in host.rsplit("]", 1)[-1]:
        return host
    port = str(port or "").strip()
    if not port:
        return host
    if (port == "443") or (port == "80"):
        return host
    return f"{host}:{port}"


def request_meta(headers, remote_ip: str, *, trust_proxy: bool,
                 fallback_host: str = "") -> dict:
    """解析请求的真实外部地址信息。

    trust_proxy 关闭时不读任何 X-Forwarded-*，避免局域网客户端伪造来源。
    开启后：
      - Proto / Host 取第一个值（最靠近客户端的代理写入的）；
      - X-Forwarded-For 取**最后一个**值。客户端可以自带
        `X-Forwarded-For: 1.2.3.4`，反代通常只是在后面追加真实地址，
        取第一个等于让客户端自己决定自己是谁（限流分桶直接失效）。
    """
    scheme = "http"
    host = _first(headers.get("Host") or "") or str(fallback_host or "")
    client_ip = str(remote_ip or "")
    forwarded = False
    if trust_proxy:
        proto = _first(headers.get("X-Forwarded-Proto") or "").lower()
        if proto in ("http", "https"):
            scheme = proto
            forwarded = True
        fwd_host = _first(headers.get("X-Forwarded-Host") or "")
        if fwd_host:
            host = _host_with_port(fwd_host, _first(headers.get("X-Forwarded-Port") or ""))
            forwarded = True
        fwd_ip = _last(headers.get("X-Forwarded-For") or "")
        if fwd_ip:
            client_ip = fwd_ip
            forwarded = True
    if not host:
        host = str(fallback_host or "127.0.0.1")
    return {"scheme": scheme, "host": host, "client_ip": client_ip,
            "trusted": forwarded, "origin": f"{scheme}://{host}"}


def rate_key(ip: str, token: str) -> str:
    return f"{ip or 'unknown'}|{token_tag(token)}"
