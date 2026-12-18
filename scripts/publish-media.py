#!/usr/bin/env python3
"""把课程媒体发布到 S3 兼容对象存储，供 CDN 直接对公网播放。

为什么需要：`mediaPublicBaseUrl` 只是把课程包里的媒体地址改成 CDN 域名，
媒体文件本身还得有人放到 CDN 能取到的地方。这个脚本用标准库实现 SigV4，
把 `data/courses/<sid>/media|subtitles|content/` 逐个上传，并把「对象键」
和「签名 URL 的路径」钉死成同一个值：

    签名 URL  http://cdn.example.com/media/<sid>/media/t-audio.abc.exact.m4a?exp=&sig=
    对象键               media/<sid>/media/t-audio.abc.exact.m4a

即「URL 路径去掉开头的 /」就是对象键；`mediaPublicBaseUrl` 带路径前缀
（如 `https://cdn.example.com/earloop`）时，键也带上同样的前缀。这样
Hub 生成的签名 URL 换成 CDN 域名后不需要改写任何路径。

用法（仓库根执行）：

    # 先看要传什么（不需要凭据）
    python scripts/publish-media.py --dry-run

    # 只传一门课
    python scripts/publish-media.py --course demo-course

    # 全量，4 并发，失败重试 4 次
    python scripts/publish-media.py --jobs 4 --retries 4

    # 上传后核对 CDN 是否真能取到（需要公网模式的 Hub 在跑）
    python scripts/publish-media.py --verify http://127.0.0.1:31366 --token "$TOKEN"

凭据只从环境变量取（缺任何一个都直接给出中文提示并退出，不打印堆栈）：

    S3_ENDPOINT       https://<account>.r2.cloudflarestorage.com / https://s3.us-east-1.amazonaws.com
    S3_BUCKET         桶名
    S3_ACCESS_KEY_ID  访问密钥（也认 AWS_ACCESS_KEY_ID）
    S3_SECRET_ACCESS_KEY 私有密钥（也认 AWS_SECRET_ACCESS_KEY）
    S3_REGION         区域，默认 auto（R2 用 auto，AWS 用真实区域）
    S3_SESSION_TOKEN  可选，临时凭据用
    S3_PREFIX         可选，对象键前缀（等价 --prefix）

实现说明：
  - 单次 PUT 上限 5 GiB，>100 MB 文件直接整包流式上传，不做内存缓冲；
  - 上传前 HEAD 一次，ETag（单 PUT 即 MD5）与大小都一致就跳过，可安全重跑；
  - 429/5xx/连接错误按指数退避重试，403 立即失败并给出排查提示；
  - `*.mp3` 不直接外发：有 `.exact.m4a` 副本的跳过，没有的提示先跑
    `python backend/check_audio.py --fix`。
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import http.client
import json
import mimetypes
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ALGORITHM = "AWS4-HMAC-SHA256"
SERVICE = "s3"
UNSIGNED_PAYLOAD = "UNSIGNED-PAYLOAD"
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
MAX_PUT = 5 * 1024 ** 3
RETRY_STATUS = frozenset({408, 429, 500, 502, 503, 504})
DEFAULT_ASSETS = ("media", "subtitles", "content")
IMMUTABLE = "public, max-age=31536000, immutable"

EXTRA_TYPES = {
    ".m4a": "audio/mp4",
    ".m4b": "audio/mp4",
    ".mp4": "video/mp4",
    ".m4s": "video/iso.segment",
    ".m3u8": "application/vnd.apple.mpegurl",
    ".ts": "video/mp2t",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".opus": "audio/ogg",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
    ".lrc": "text/plain; charset=utf-8",
    ".srt": "text/plain; charset=utf-8",
    ".vtt": "text/vtt; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".png": "image/png",
    ".svg": "image/svg+xml",
}

class ConfigError(RuntimeError):
    """配置不完整/不合法：打印提示后以退出码 2 结束。"""


class UploadError(RuntimeError):
    """单次上传失败；带状态码，便于区分 403 与 5xx。"""

    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------- SigV4

def quote(value: str, safe: str = "") -> str:
    return urllib.parse.quote(str(value), safe=safe)


def canonical_uri(path: str) -> str:
    """规范 URI：只保留 A-Za-z0-9-_.~ 与 '/'，其余按 UTF-8 逐字节百分号编码。

    传进来的路径必须是「已解码」的，且不做二次编码（S3 与路径式端点一致）。
    """
    return urllib.parse.quote(str(path or "/"), safe="/-_.~")


def canonical_query(query: dict | None) -> str:
    if not query:
        return ""
    pairs = sorted((quote(k), quote(v)) for k, v in query.items()
                   if v is not None)
    return "&".join(f"{k}={v}" for k, v in pairs)


def canonical_headers(headers: dict) -> tuple[str, str]:
    """返回 (规范头, SignedHeaders)；名字转小写，值折叠多余空白。"""
    items = []
    for name, value in headers.items():
        key = str(name).strip().lower()
        text = " ".join(str(value).split())
        if key and text:
            items.append((key, text))
    items.sort()
    block = "".join(f"{k}:{v}\n" for k, v in items)
    return block, ";".join(k for k, _ in items)


def canonical_request(method: str, encoded_path: str, query: dict | None,
                      headers: dict, payload_hash: str) -> tuple[str, str]:
    """encoded_path 必须是已经规范编码过的路径（只编码一次）。"""
    block, signed = canonical_headers(headers)
    text = "\n".join([
        str(method).upper(),
        str(encoded_path) or "/",
        canonical_query(query),
        block,
        signed,
        payload_hash,
    ])
    return text, signed


def signing_key(secret: str, date: str, region: str, service: str = SERVICE) -> bytes:
    k_date = hmac.new(("AWS4" + secret).encode("utf-8"), date.encode("utf-8"),
                      hashlib.sha256).digest()
    k_region = hmac.new(k_date, region.encode("utf-8"), hashlib.sha256).digest()
    k_service = hmac.new(k_region, service.encode("utf-8"), hashlib.sha256).digest()
    return hmac.new(k_service, b"aws4_request", hashlib.sha256).digest()


def signature(canonical: str, secret: str, date: str, region: str,
              stamp: str) -> tuple[str, str]:
    """返回 (签名, 凭据作用域)。stamp 形如 20130524T000000Z。"""
    scope = f"{date}/{region}/{SERVICE}/aws4_request"
    to_sign = "\n".join([ALGORITHM, stamp, scope,
                         hashlib.sha256(canonical.encode("utf-8")).hexdigest()])
    digest = hmac.new(signing_key(secret, date, region), to_sign.encode("utf-8"),
                      hashlib.sha256).hexdigest()
    return digest, scope


def sign_headers(method: str, encoded_path: str, query: dict | None, headers: dict,
                 *, key_id: str, secret: str, region: str,
                 payload_hash: str, stamp: str) -> dict:
    """给请求头补上 x-amz-date / x-amz-security-token / Authorization。

    encoded_path 必须与真正发出去的请求行完全一致（只编码一次）。
    """
    date = stamp[:8]
    all_headers = dict(headers)
    all_headers["x-amz-date"] = stamp
    canonical, signed = canonical_request(method, encoded_path, query,
                                          all_headers, payload_hash)
    digest, scope = signature(canonical, secret, date, region, stamp)
    all_headers["Authorization"] = (
        f"{ALGORITHM} Credential={key_id}/{scope}, "
        f"SignedHeaders={signed}, Signature={digest}")
    return all_headers


def amz_stamp(now: float | None = None) -> str:
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now if now else time.time()))


# ---------------------------------------------------------------- 配置

@dataclass
class Endpoint:
    scheme: str
    host: str
    path: str

    @classmethod
    def parse(cls, raw: str) -> "Endpoint":
        text = str(raw or "").strip()
        if not text:
            raise ConfigError("S3_ENDPOINT 不能为空")
        if "://" not in text:
            text = "https://" + text
        parts = urllib.parse.urlsplit(text)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ConfigError(f"S3_ENDPOINT 不是合法的 http(s) 地址：{raw}")
        host = parts.netloc
        return cls(parts.scheme, host, parts.path.rstrip("/"))


@dataclass
class Credentials:
    access_key: str
    secret_key: str
    session_token: str = ""
    source: str = "环境变量"


@dataclass
class Target:
    endpoint: Endpoint
    bucket: str
    region: str
    prefix: str
    creds: Credentials

    def object_key(self, sid: str, rel: str) -> str:
        parts = [p for p in (self.prefix, "media", sid, rel) if p]
        return "/".join(parts)

    def public_url(self, base: str, sid: str, rel: str) -> str:
        """CDN 上的完整地址：路径去掉开头的 / 就是对象键。"""
        path = f"/media/{quote(sid)}/{quote(rel, safe='/')}"
        return str(base or "").rstrip("/") + path


def first_env(names: tuple[str, ...]) -> str:
    for name in names:
        value = str(os.environ.get(name) or "").strip()
        if value:
            return value
    return ""


def normalize_prefix(value: str) -> str:
    return "/".join(p for p in str(value or "").strip().strip("/").split("/") if p)


def key_for_url(url: str) -> str:
    """把 CDN 媒体地址还原成对象键：URL 路径去掉开头的 /（先解码）。"""
    return urllib.parse.unquote(urllib.parse.urlsplit(str(url)).path).lstrip("/")


def keys_match(target: Target, sid: str, rel: str, url: str,
               base: str = "") -> bool:
    """签名 URL 与对象键是否指向同一个对象（也校验 base 的 origin/前缀）。"""
    parts = urllib.parse.urlsplit(str(url))
    root = urllib.parse.urlsplit(str(base or ""))
    if root.netloc and (parts.scheme, parts.netloc) != (root.scheme, root.netloc):
        return False
    expected_prefix = "/" + (target.prefix + "/" if target.prefix else "")
    if root.path and not parts.path.startswith(expected_prefix):
        return False
    return key_for_url(url) == target.object_key(sid, rel)


def prefix_of_base(base: str) -> str:
    if not base:
        return ""
    return normalize_prefix(urllib.parse.urlsplit(str(base)).path)


def load_media_base(config_path: Path, profile: str = "") -> str:
    """从 lingua.config.json 读 mediaPublicBaseUrl（可指定 profile 覆盖）。"""
    try:
        data = json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    base = str(data.get("mediaPublicBaseUrl") or "")
    if profile:
        overlay = (data.get("profiles") or {}).get(profile) or {}
        base = str(overlay.get("mediaPublicBaseUrl") or base)
    return base.strip().rstrip("/")


def resolve_target(args, *, require_creds: bool = True) -> Target:
    endpoint_raw = (args.endpoint or first_env(("S3_ENDPOINT", "AWS_ENDPOINT_URL_S3",
                                                "ENDPOINT_URL")))
    missing = []
    if require_creds and not endpoint_raw:
        missing.append("S3_ENDPOINT（对象存储端点）")
    bucket = str(args.bucket or first_env(("S3_BUCKET", "BUCKET")) or "").strip()
    if require_creds and not bucket:
        missing.append("S3_BUCKET（桶名）")
    key_id = str(first_env(("S3_ACCESS_KEY_ID", "AWS_ACCESS_KEY_ID")))
    secret = str(first_env(("S3_SECRET_ACCESS_KEY", "AWS_SECRET_ACCESS_KEY")))
    if require_creds:
        if not key_id:
            missing.append("S3_ACCESS_KEY_ID（或 AWS_ACCESS_KEY_ID）")
        if not secret:
            missing.append("S3_SECRET_ACCESS_KEY（或 AWS_SECRET_ACCESS_KEY）")
    if missing:
        raise ConfigError(
            "缺少对象存储凭据：" + "、".join(missing) + "\n"
            "凭据只从环境变量读取，示例：\n"
            "  export S3_ENDPOINT=https://<account>.r2.cloudflarestorage.com\n"
            "  export S3_BUCKET=earloop-media\n"
            "  export S3_ACCESS_KEY_ID=…\n"
            "  export S3_SECRET_ACCESS_KEY=…\n"
            "  export S3_REGION=auto\n"
            "只想先看要传哪些文件，用 --dry-run（不需要凭据）。")
    if not endpoint_raw:
        endpoint_raw = "https://s3.invalid"
    if not bucket:
        bucket = "（未配置）"
    region = str(args.region or first_env(("S3_REGION", "AWS_DEFAULT_REGION"))
                 or "auto").strip()
    token = str(first_env(("S3_SESSION_TOKEN", "AWS_SESSION_TOKEN")))
    prefix = normalize_prefix(args.prefix or os.environ.get("S3_PREFIX") or "")
    base_prefix = prefix_of_base(args.media_public_base_url or "")
    if prefix and base_prefix and prefix != base_prefix:
        raise ConfigError(
            f"前缀不一致：--prefix={prefix}，而 mediaPublicBaseUrl 的路径是 "
            f"/{base_prefix}。对象键必须等于签名 URL 路径去掉开头的 /，"
            "两者写同一个前缀（或都不写）。")
    if not prefix and base_prefix:
        prefix = base_prefix
    return Target(Endpoint.parse(endpoint_raw), bucket, region, prefix,
                  Credentials(key_id, secret, token))


# ---------------------------------------------------------------- HTTP

class Response:
    def __init__(self, status: int, headers: dict, body: bytes = b"") -> None:
        self.status = status
        self.headers = headers
        self.body = body

    def header(self, name: str, default: str = "") -> str:
        return self.headers.get(str(name).lower(), default)


class S3Client:
    """最小 S3 客户端：HEAD / PUT 就够用，单 PUT 直传（≤5 GiB）。"""

    def __init__(self, target: Target, *, timeout: float = 60.0,
                 retries: int = 4, verbose: bool = False) -> None:
        self.target = target
        self.timeout = max(1.0, float(timeout))
        self.retries = max(0, int(retries))
        self.verbose = verbose

    # ---- 连接：一次请求一条连接，避免 keep-alive 下响应未读完导致状态错乱
    def _conn(self):
        host = self.target.endpoint.host
        hostname, port = host, None
        if host.startswith("["):
            hostname, _, rest = host.partition("]")
            hostname += "]"
            port = rest.lstrip(":") or None
        elif ":" in host:
            hostname, port = host.rsplit(":", 1)
        cls = (http.client.HTTPSConnection if self.target.endpoint.scheme == "https"
               else http.client.HTTPConnection)
        return cls(hostname, int(port) if port else None, timeout=self.timeout)

    def path_for(self, key: str) -> str:
        """未编码的请求路径；编码只发生一次（canonical_uri）。"""
        base = self.target.endpoint.path
        return f"{base}/{self.target.bucket}/{key}"

    # ---- 签名
    def _headers(self, method: str, encoded_path: str, query: dict | None,
                 extra: dict, payload_hash: str) -> dict:
        headers = {"Host": self.target.endpoint.host}
        headers.update(extra)
        headers["x-amz-content-sha256"] = payload_hash
        if self.target.creds.session_token:
            headers["x-amz-security-token"] = self.target.creds.session_token
        return sign_headers(method, encoded_path, query,
                            headers,
                            key_id=self.target.creds.access_key,
                            secret=self.target.creds.secret_key,
                            region=self.target.region,
                            payload_hash=payload_hash,
                            stamp=amz_stamp())

    # ---- 单次请求（不重试）
    def _once(self, method: str, key: str, *, query: dict | None = None,
              body_path: Path | None = None, body: bytes | None = None,
              extra: dict | None = None) -> Response:
        encoded_path = canonical_uri(self.path_for(key))
        payload_hash = UNSIGNED_PAYLOAD if body_path is not None else EMPTY_SHA256
        headers = self._headers(method, encoded_path, query, dict(extra or {}),
                                payload_hash)
        target_path = encoded_path
        if query:
            target_path += "?" + canonical_query(query)
        send = {k: v for k, v in headers.items() if k.lower() != "host"}
        sender = self._conn()
        try:
            sender.request(method, target_path, body=None, headers=send)
            if body_path is not None:
                with open(body_path, "rb") as f:
                    left = body_path.stat().st_size
                    while left > 0:
                        chunk = f.read(min(1024 * 1024, left))
                        if not chunk:
                            break
                        sender.send(chunk)
                        left -= len(chunk)
            elif body:
                sender.send(body)
            resp = sender.getresponse()
            data = resp.read() if method != "HEAD" else b""
            return Response(resp.status, {k.lower(): v for k, v in resp.getheaders()},
                            data)
        finally:
            try:
                sender.close()
            except OSError:
                pass

    # ---- 重试包装
    def request(self, method: str, key: str, **kwargs) -> Response:
        attempt = 0
        while True:
            try:
                resp = self._once(method, key, **kwargs)
            except (OSError, TimeoutError) as exc:
                if attempt >= self.retries:
                    raise UploadError(f"{method} {key} 连接失败：{exc}") from exc
                self._sleep(attempt, 0.0)
                attempt += 1
                continue
            if resp.status < 300 or method == "HEAD" and resp.status in (200, 404):
                return resp
            if resp.status in RETRY_STATUS and attempt < self.retries:
                retry_after = 0.0
                try:
                    retry_after = float(resp.header("retry-after", "0") or 0)
                except ValueError:
                    retry_after = 0.0
                self._sleep(attempt, retry_after)
                attempt += 1
                continue
            detail = resp.body[:300].decode("utf-8", "replace").strip()
            raise UploadError(
                f"{method} {key} 失败：HTTP {resp.status}"
                + (f"（{detail}）" if detail else "")
                + self._hint(resp.status), status=resp.status)

    def _hint(self, status: int) -> str:
        if status == 403:
            return ("\n  403 说明凭据没有写权限，或桶/端点/区域不匹配。检查：\n"
                    "  - S3_BUCKET 是否拼错；R2 的桶必须属于当前 Access Key；\n"
                    "  - S3_REGION 是否与端点一致（R2 用 auto，AWS 用真实区域）；\n"
                    "  - 该密钥是否有 s3:PutObject / s3:GetObject / s3:HeadObject 权限。")
        if status == 404:
            return "\n  404 通常是桶不存在，或 endpoint 写成了 S3 的 website 域名。"
        return ""

    def _sleep(self, attempt: int, retry_after: float) -> None:
        delay = retry_after if retry_after > 0 else min(8.0, 0.4 * (2 ** attempt))
        delay += random.uniform(0, 0.15)
        if self.verbose:
            print(f"  … 第 {attempt + 1} 次重试，{delay:.2f}s 后继续")
        time.sleep(delay)

    # ---- 语义操作
    def head(self, key: str) -> Response:
        return self.request("HEAD", key)

    def put(self, key: str, path: Path, *, content_type: str,
            cache_control: str) -> Response:
        size = path.stat().st_size
        if size > MAX_PUT:
            raise UploadError(f"{path.name} 超过 5 GiB，单次 PUT 不支持；"
                              "请先切片或改用 multipart 上传")
        extra = {
            "Content-Length": str(size),
            "Content-Type": content_type,
            "Cache-Control": cache_control,
        }
        return self.request("PUT", key, body_path=path, extra=extra)


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- 收集文件

@dataclass
class Asset:
    sid: str
    rel: str
    path: Path
    key: str
    size: int

    @property
    def label(self) -> str:
        return f"{self.sid}/{self.rel}"


@dataclass
class Outcome:
    asset: Asset
    action: str          # upload / skip / fail / planned
    detail: str = ""
    attempts: int = 0


@dataclass
class Report:
    outcomes: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    @property
    def counts(self) -> dict:
        out = {"upload": 0, "skip": 0, "fail": 0, "planned": 0}
        for item in self.outcomes:
            out[item.action] = out.get(item.action, 0) + 1
        return out


def content_type_of(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in EXTRA_TYPES:
        return EXTRA_TYPES[ext]
    return mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def cache_control_of(path: Path) -> str:
    """文件名里带内容 sha 的可以长缓存；其余用 1 小时，便于改名后及时失效。"""
    stem = path.stem
    if re.search(r"[.\-][0-9a-f]{8,}(\.|$)", stem) or re.search(r"[0-9a-f]{16,}", stem):
        return IMMUTABLE
    return "public, max-age=3600"


def skip_media_file(name: str, names: set[str]) -> str:
    """返回空串表示要上传，否则返回跳过原因（不直接暴露 mp3）。"""
    low = name.lower()
    if low.endswith(".mp3"):
        stem = name[:-4]
        if f"{stem}.exact.m4a" in names:
            return "已有 .exact.m4a 副本"
        return "裸 mp3 不外发，先跑 python backend/check_audio.py --fix"
    return ""


def collect_assets(target: Target, data_dir: Path, courses: list[str],
                   includes: tuple[str, ...], report: Report) -> list[Asset]:
    root = Path(data_dir) / "courses"
    if not root.is_dir():
        raise ConfigError(f"课程目录不存在：{root}\n先用 Hub 导入课程，或检查 --data。")
    wanted = {str(c) for c in courses if str(c).strip()}
    assets: list[Asset] = []
    for course_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        sid = course_dir.name
        if wanted and sid not in wanted:
            continue
        for sub in includes:
            base = course_dir / sub
            if not base.is_dir():
                continue
            names = {p.name for p in base.iterdir() if p.is_file()}
            for path in sorted(p for p in base.rglob("*") if p.is_file()):
                if not path.is_file():
                    continue
                if any(part.startswith(".") for part in path.relative_to(course_dir).parts):
                    continue
                if path.suffix.lower() in (".tmp", ".part") or path.name.endswith(
                        (".tmp", ".part", ".tmp.json")):
                    continue
                rel = path.relative_to(course_dir).as_posix()
                if sub == "media":
                    reason = skip_media_file(path.name, names)
                    if reason:
                        report.warnings.append(f"{sid}/{rel}: 跳过（{reason}）")
                        continue
                assets.append(Asset(sid=sid, rel=rel, path=path,
                                    key=target.object_key(sid, rel),
                                    size=path.stat().st_size))
    if not assets:
        raise ConfigError(
            "没有找到要上传的文件"
            + (f"（课程 {', '.join(sorted(wanted))}）" if wanted else "")
            + f"；检查 {root} 下是否有 media/ 目录。")
    return assets


# ---------------------------------------------------------------- 上传

def upload_one(client: S3Client | None, asset: Asset, *, dry_run: bool,
               verbose: bool) -> Outcome:
    if client is None:
        return Outcome(asset, "planned", "无凭据，未检查远端")
    try:
        head = client.head(asset.key)
    except UploadError as exc:
        return Outcome(asset, "fail", str(exc), attempts=1)
    if head.status == 404:
        if dry_run:
            return Outcome(asset, "planned", "对象不存在，待上传")
        try:
            client.put(asset.key, asset.path, content_type=content_type_of(asset.path),
                       cache_control=cache_control_of(asset.path))
        except UploadError as exc:
            return Outcome(asset, "fail", str(exc), attempts=1)
        return Outcome(asset, "upload", f"{asset.size} B")

    remote_etag = (head.header("etag") or "").strip().strip('"')
    remote_size = head.header("content-length")
    local_etag = md5_file(asset.path)
    same = remote_etag == local_etag and (
        not remote_size or str(remote_size) == str(asset.size))
    if same:
        return Outcome(asset, "skip", "ETag 一致")
    if dry_run:
        return Outcome(asset, "planned", "内容已变更，待上传")
    try:
        client.put(asset.key, asset.path, content_type=content_type_of(asset.path),
                   cache_control=cache_control_of(asset.path))
    except UploadError as exc:
        return Outcome(asset, "fail", str(exc), attempts=1)
    return Outcome(asset, "upload", f"{asset.size} B（ETag 变化）")


def run_upload(client: S3Client | None, assets: list[Asset], *, jobs: int,
               dry_run: bool, verbose: bool) -> Report:
    report = Report()
    if jobs <= 1:
        for asset in assets:
            outcome = upload_one(client, asset, dry_run=dry_run, verbose=verbose)
            report.outcomes.append(outcome)
            _print_outcome(outcome, verbose)
        return report
    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        futures = {pool.submit(upload_one, client, a, dry_run=dry_run,
                               verbose=verbose): a for a in assets}
        for future in as_completed(futures):
            outcome = future.result()
            report.outcomes.append(outcome)
            _print_outcome(outcome, verbose)
    report.outcomes.sort(key=lambda o: o.asset.label)
    return report


def _print_outcome(outcome: Outcome, verbose: bool) -> None:
    mark = {"upload": "↑", "skip": "=", "fail": "!", "planned": "?"}.get(
        outcome.action, "-")
    if outcome.action in ("skip", "planned") and not verbose:
        return
    print(f"  [{mark}] {outcome.asset.label} · {outcome.action} · {outcome.detail}")


# ---------------------------------------------------------------- 校验

def urls_of(payload) -> list[str]:
    """递归收集 JSON 里的 http(s) 地址。"""
    found: list[str] = []

    def walk(node):
        if isinstance(node, dict):
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
        elif isinstance(node, str) and node.startswith(("http://", "https://")):
            found.append(node)

    walk(payload)
    return found


def http_json(url: str, token: str = "", timeout: float = 15.0):
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    if token:
        req.add_header("X-Lingua-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.load(resp)
    except urllib.error.HTTPError as exc:
        return exc.code, {}
    except (OSError, ValueError) as exc:
        raise ConfigError(f"请求 {url} 失败：{exc}") from exc


def verify_cdn(target: Target, client: S3Client, hub: str, token: str,
               courses: list[str], base: str, verbose: bool = False) -> tuple[int, list[str]]:
    """核对 course.json / index.json / library 里的媒体地址都能被 CDN 取到。"""
    hub = hub.rstrip("/")
    errors: list[str] = []
    checked = 0
    media_root = urllib.parse.urlsplit(base)
    media_path_prefix = "/" + (target.prefix + "/" if target.prefix else "")

    def check_url(url: str) -> None:
        nonlocal checked
        parts = urllib.parse.urlsplit(url)
        if (parts.scheme, parts.netloc) != (media_root.scheme, media_root.netloc):
            return
        if not parts.path.startswith(media_path_prefix):
            return
        key = urllib.parse.unquote(parts.path).lstrip("/")
        checked += 1
        try:
            head = client.head(key)
        except UploadError as exc:
            errors.append(f"{url}：HEAD 失败 {exc}")
            return
        if head.status == 404:
            errors.append(f"{url} → 对象键 {key} 不存在")
        elif head.status >= 300:
            errors.append(f"{url} → 对象键 {key} 返回 {head.status}")
        elif verbose:
            print(f"  [ok] {key} · {head.header('content-length') or '?'} B")

    status, index = http_json(hub + "/index.json", token)
    if status != 200:
        errors.append(f"/index.json 返回 {status}（公网模式需要有效令牌）")
    else:
        names = [str(c.get("id")) for c in index.get("courses") or []]
        if courses:
            missing = [c for c in courses if c not in names]
            if missing:
                errors.append(f"/index.json 缺少课程：{', '.join(missing)}")
        for url in urls_of(index):
            check_url(url)
    status, library = http_json(hub + "/api/v1/library", token)
    if status != 200:
        errors.append(f"/api/v1/library 返回 {status}")
    else:
        for url in urls_of(library):
            check_url(url)
    sids = courses or [str(c.get("id")) for c in index.get("courses") or []
                       if c.get("kind") == "json"]
    for sid in sids:
        status, course = http_json(f"{hub}/api/v1/course/{quote(sid)}.json", token)
        if status != 200:
            errors.append(f"/api/v1/course/{sid}.json 返回 {status}")
            continue
        urls = urls_of(course)
        cdn_urls = [u for u in urls
                    if urllib.parse.urlsplit(u)[:2] == (media_root.scheme,
                                                        media_root.netloc)]
        if not cdn_urls:
            errors.append(f"{sid}：course.json 里没有指向 {base} 的媒体地址"
                          "（检查 mediaPublicBaseUrl 与 Hub 的 --public 模式）")
        for url in cdn_urls:
            check_url(url)
    return checked, errors


# ---------------------------------------------------------------- CLI

def _includes(text: str) -> tuple[str, ...]:
    items = [x.strip() for x in str(text or "").split(",") if x.strip()]
    bad = [x for x in items if x not in DEFAULT_ASSETS]
    if bad:
        raise argparse.ArgumentTypeError(
            f"不支持 {', '.join(bad)}；可选 {', '.join(DEFAULT_ASSETS)}")
    return tuple(items) or DEFAULT_ASSETS


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="publish-media.py",
        description="把课程媒体上传到 S3 兼容对象存储，供 CDN 直接播放",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="凭据从 S3_ENDPOINT/S3_BUCKET/S3_ACCESS_KEY_ID/"
               "S3_SECRET_ACCESS_KEY 环境变量读取。")
    ap.add_argument("--data", default=str(REPO / "data"), help="数据目录（默认 data/）")
    ap.add_argument("--course", action="append", default=[],
                    help="只传某门课，可重复；不传表示全部")
    ap.add_argument("--include", type=_includes, default=DEFAULT_ASSETS,
                    help="要上传的课程子目录，逗号分隔（默认 media,subtitles,content）")
    ap.add_argument("--endpoint", default="", help="S3 端点（默认取 S3_ENDPOINT）")
    ap.add_argument("--bucket", default="", help="桶名（默认取 S3_BUCKET）")
    ap.add_argument("--region", default="", help="区域，R2 用 auto")
    ap.add_argument("--prefix", default="",
                    help="对象键前缀；默认取 mediaPublicBaseUrl 的路径部分")
    ap.add_argument("--media-public-base-url", default="",
                    help="CDN 地址，用于推导前缀与校验（默认读 lingua.config.json）")
    ap.add_argument("--config", default=str(REPO / "lingua.config.json"),
                    help="部署配置，用于读取 mediaPublicBaseUrl")
    ap.add_argument("--profile", default="", help="读取配置里的某个 profile")
    ap.add_argument("--jobs", type=int, default=4, help="并发上传数（默认 4）")
    ap.add_argument("--retries", type=int, default=4, help="失败重试次数（默认 4）")
    ap.add_argument("--timeout", type=float, default=60.0, help="单请求超时秒数")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划，不写对象")
    ap.add_argument("--verify", default="", metavar="HUB_URL",
                    help="上传后核对 CDN 地址（例如 http://127.0.0.1:31366）")
    ap.add_argument("--verify-only", action="store_true",
                    help="只做 --verify，不上传")
    ap.add_argument("--token", default="", help="Hub 访问令牌（校验用）")
    ap.add_argument("--verbose", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.verify_only and not args.verify:
        print("配置错误：--verify-only 需要同时给 --verify <HUB_URL>", file=sys.stderr)
        return 2
    base = str(args.media_public_base_url or "").strip().rstrip("/")
    if not base:
        base = load_media_base(Path(args.config), args.profile)
    args.media_public_base_url = base
    token = args.token or str(os.environ.get("LINGUA_ACCESS_TOKEN") or "")

    try:
        target = resolve_target(args,
                                require_creds=not args.dry_run or bool(args.verify))
        client = None
        if target.creds.access_key:
            client = S3Client(target, timeout=args.timeout, retries=args.retries,
                              verbose=args.verbose)
        warnings: list[str] = []
        report = Report()
        if not args.verify_only:
            assets = collect_assets(target, Path(args.data), args.course,
                                    args.include, report)
            warnings = report.warnings
            total = sum(a.size for a in assets)
            print(f"目标：{target.endpoint.scheme}://{target.endpoint.host}"
                  f"/{target.bucket} · 区域 {target.region}"
                  f" · 前缀 {target.prefix or '（无）'}")
            print(f"待处理 {len(assets)} 个文件，共 {total / 1024 ** 2:.1f} MiB"
                  + ("（dry-run）" if args.dry_run else ""))
            if base:
                sample = assets[0]
                print(f"键 ↔ URL：{sample.key}")
                print(f"           {target.public_url(base, sample.sid, sample.rel)}")
            report = run_upload(client, assets, jobs=args.jobs,
                                dry_run=args.dry_run, verbose=args.verbose)
            counts = report.counts
            print(f"结果：上传 {counts['upload']} · 跳过 {counts['skip']} · "
                  f"计划 {counts['planned']} · 失败 {counts['fail']}")
            for warning in warnings:
                print(f"  [警告] {warning}")
        if args.verify:
            if not base:
                raise ConfigError("--verify 需要 mediaPublicBaseUrl（--media-public-base-url "
                                  "或配置里的 mediaPublicBaseUrl）")
            print(f"校验 {args.verify} 的媒体地址（CDN 基地址 {base}）…")
            checked, errors = verify_cdn(target, client, args.verify, token,
                                         args.course, base, args.verbose)
            print(f"  核对 {checked} 个对象键")
            for error in errors:
                print(f"  [失败] {error}")
            if errors:
                return 3
            print("  全部命中")
        if not args.verify_only and report.counts["fail"]:
            return 1
        return 0
    except ConfigError as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
        return 2
    except UploadError as exc:
        print(f"上传失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
