"""可插拔存储抽象层：课程资源（原文/音频/字幕/课程 JSON）统一存取。

目标（见用户 2026-12-17 需求）：
  - OSS 只是一层存储抽象；没有 OSS 时自动退回本地磁盘，行为完全一致。
  - 所有资源真源在 OSS（RustFS/S3 兼容），本地只保留可丢弃的缓存/工作区。
  - ASR/ffmpeg/seekfix 这类只认本地绝对路径的链路，通过 local_path() 拿到
    已落地到缓存的文件；缺什么自动补，不需要人工预置。
  - 版本管理：bucket 开启 S3 Versioning；覆盖写（content/media 原位更新）
    产生版本历史，可回溯；字幕沿用文件名里的 v<n>/sha8 内容寻址。

存储键（key）统一为「相对 data 目录的 POSIX 路径」，两个后端完全同构：
    courses/<sid>/series.json
    courses/<sid>/episodes/<uid>.json
    courses/<sid>/content/<uid>.json
    courses/<sid>/media/<tid>.<sha8>.<ext>
    courses/<sid>/subtitles/<uid>.<pid>.v<n>.<sha8>.lrc
  Local 后端物理路径 = cfg.data / key；OSS 后端对象键 = bucket/<prefix>/key。

凭据不写进 lingua.config.json（会被 git 跟踪），只从环境变量读取：
    OSS_ENDPOINT  OSS_BUCKET  OSS_REGION  OSS_ACCESS_KEY_ID  OSS_SECRET_ACCESS_KEY
    OSS_PREFIX  OSS_CACHE_DIR  OSS_VERSIONING
  兼容 S3_* 同名变量（scripts/publish-media.py 已在用）。
  endpoint 里 scheme 可省（默认 http），形如 s3.example.com:9000。
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import json
import os
import shutil
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

# ---------------------------------------------------------------------------
# 异常与数据结构
# ---------------------------------------------------------------------------


class StorageError(RuntimeError):
    """存储层通用错误。"""


class KeyNotFound(StorageError):
    """对象不存在。"""


class StorageConfigError(StorageError):
    """配置缺失或非法。"""


@dataclass(frozen=True)
class ObjectInfo:
    key: str
    size: int = 0
    etag: str = ""
    last_modified: str = ""
    version_id: str = ""
    is_latest: bool = True

    def as_dict(self) -> dict:
        return {
            "key": self.key, "size": self.size, "etag": self.etag,
            "lastModified": self.last_modified,
            "versionId": self.version_id, "isLatest": self.is_latest,
        }


# ---------------------------------------------------------------------------
# 配置解析
# ---------------------------------------------------------------------------

_OSS_ENV_KEYS = (
    "endpoint", "bucket", "region", "access_key_id", "secret_access_key",
    "prefix", "cache_dir", "versioning",
)


def _env(*names: str, default: str = "") -> str:
    for name in names:
        value = os.environ.get(name)
        if value is not None and str(value) != "":
            return str(value)
    return default


@dataclass
class OSSSettings:
    endpoint: str = ""
    bucket: str = ""
    region: str = "us-east-1"
    access_key_id: str = ""
    secret_access_key: str = ""
    prefix: str = ""
    cache_dir: Path | None = None
    versioning: bool = False
    public_read: bool = True
    cors_origins: list[str] = field(default_factory=lambda: ["*"])

    @classmethod
    def from_conf(cls, conf: dict, data_dir: Path) -> "OSSSettings":
        """从 app 配置 + 环境变量构造；环境变量优先，凭据只认环境变量。"""
        raw = dict(conf.get("oss") or {}) if isinstance(conf, dict) else {}
        bucket = _env("OSS_BUCKET", "S3_BUCKET", default=str(raw.get("bucket") or ""))
        endpoint = _env("OSS_ENDPOINT", "S3_ENDPOINT", default=str(raw.get("endpoint") or ""))
        region = _env("OSS_REGION", "S3_REGION", default=str(raw.get("region") or "us-east-1"))
        ak = _env("OSS_ACCESS_KEY_ID", "S3_ACCESS_KEY_ID", "AWS_ACCESS_KEY_ID",
                  default=str(raw.get("accessKeyId") or raw.get("accessKey") or ""))
        sk = _env("OSS_SECRET_ACCESS_KEY", "S3_SECRET_ACCESS_KEY", "AWS_SECRET_ACCESS_KEY",
                  default=str(raw.get("secretAccessKey") or raw.get("secretKey") or ""))
        prefix = _env("OSS_PREFIX", "S3_PREFIX", default=str(raw.get("prefix") or "")).strip("/")
        cache_raw = _env("OSS_CACHE_DIR", default=str(raw.get("cacheDir") or ""))
        cache_dir = Path(cache_raw).expanduser() if cache_raw else (data_dir / "cache" / "oss")
        ver_raw = _env("OSS_VERSIONING", default="")
        if ver_raw:
            versioning = ver_raw.strip().lower() in ("1", "true", "yes", "on")
        else:
            versioning = bool(raw.get("versioning", False))
        pub_raw = _env("OSS_PUBLIC_READ", default="")
        if pub_raw:
            public_read = pub_raw.strip().lower() in ("1", "true", "yes", "on")
        else:
            public_read = bool(raw.get("releasePublicRead", True))
        cors_raw = _env("OSS_CORS_ORIGINS", default="")
        if cors_raw:
            cors_origins = [x.strip() for x in cors_raw.split(",") if x.strip()]
        else:
            conf_cors = raw.get("corsOrigins")
            if isinstance(conf_cors, str):
                cors_origins = [x.strip() for x in conf_cors.split(",") if x.strip()]
            elif isinstance(conf_cors, list) and conf_cors:
                cors_origins = [str(x).strip() for x in conf_cors if str(x).strip()]
            else:
                cors_origins = ["*"]
        return cls(endpoint=endpoint.strip(), bucket=bucket.strip(), region=region.strip() or "us-east-1",
                   access_key_id=ak.strip(), secret_access_key=sk, prefix=prefix,
                   cache_dir=cache_dir, versioning=versioning, public_read=public_read,
                   cors_origins=cors_origins)

    @property
    def configured(self) -> bool:
        return all((self.endpoint, self.bucket, self.access_key_id, self.secret_access_key))

    def object_key(self, key: str) -> str:
        rel = _norm_key(key)
        return f"{self.prefix}/{rel}" if self.prefix else rel


def _norm_key(key: str) -> str:
    """规范化存储键：POSIX 斜杠、去前导斜杠、拒绝 .. 越界与绝对路径。"""
    text = str(key or "").replace("\\", "/").strip()
    while text.startswith("/"):
        text = text[1:]
    parts = [p for p in text.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise StorageError(f"非法存储键（含 ..）：{key!r}")
    return "/".join(parts)


# ---------------------------------------------------------------------------
# 后端接口
# ---------------------------------------------------------------------------


class StorageBackend:
    name = "base"
    remote = False

    def read_bytes(self, key: str) -> bytes:
        raise NotImplementedError

    def write_bytes(self, key: str, data: bytes, *, content_type: str = "") -> None:
        raise NotImplementedError

    def write_file(self, key: str, src: Path, *, content_type: str = "") -> None:
        self.write_bytes(key, Path(src).read_bytes(), content_type=content_type)

    def delete(self, key: str) -> None:
        raise NotImplementedError

    def exists(self, key: str) -> bool:
        try:
            self.stat(key)
            return True
        except KeyNotFound:
            return False

    def stat(self, key: str) -> ObjectInfo | None:
        raise NotImplementedError

    def list(self, prefix: str = "", *, max_keys: int = 1000) -> list[ObjectInfo]:
        raise NotImplementedError

    def versions(self, prefix: str = "") -> list[ObjectInfo]:
        raise NotImplementedError

    def local_path(self, key: str) -> Path:
        raise NotImplementedError

    def presigned_url(self, key: str, ttl: int = 3600, *, method: str = "GET",
                      content_type: str = "") -> str | None:
        return None

    def public_url(self, key: str) -> str | None:
        """公开可读的稳定 URL（OSS 发布产物用）；本地后端无此概念。"""
        return None

    def delete_all_versions(self, key: str) -> None:
        self.delete(key)

    def copy_object(self, src_key: str, dst_key: str) -> None:
        self.write_bytes(dst_key, self.read_bytes(src_key))

    def ensure_bucket(self) -> None:
        pass


# ---------------------------------------------------------------------------
# Local 后端
# ---------------------------------------------------------------------------


class LocalBackend(StorageBackend):
    name = "local"
    remote = False

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        rel = _norm_key(key)
        target = (self.root / rel).resolve()
        try:
            target.relative_to(self.root)
        except ValueError:
            raise StorageError(f"存储键越界：{key!r}")
        return target

    def read_bytes(self, key: str) -> bytes:
        path = self._path(key)
        if not path.is_file():
            raise KeyNotFound(f"对象不存在：{_norm_key(key)}")
        return path.read_bytes()

    def write_bytes(self, key: str, data: bytes, *, content_type: str = "") -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + f".tmp-{os.getpid()}-{id(data):x}")
        try:
            tmp.write_bytes(data)
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                tmp.unlink()

    def write_file(self, key: str, src: Path, *, content_type: str = "") -> None:
        src = Path(src)
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + f".tmp-{os.getpid()}-{id(src):x}")
        try:
            shutil.copyfile(src, tmp)
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                tmp.unlink()

    def delete(self, key: str) -> None:
        path = self._path(key)
        if path.exists():
            path.unlink()

    def stat(self, key: str) -> ObjectInfo | None:
        path = self._path(key)
        if not path.is_file():
            raise KeyNotFound(f"对象不存在：{_norm_key(key)}")
        st = path.stat()
        return ObjectInfo(key=_norm_key(key), size=st.st_size,
                          etag=_local_etag(st), last_modified=_iso(st.st_mtime))

    def list(self, prefix: str = "", *, max_keys: int = 1000) -> list[ObjectInfo]:
        base = self._path(prefix)
        if not base.exists():
            return []
        if base.is_file():
            return [self.stat(prefix)]  # type: ignore[list-item]
        out: list[ObjectInfo] = []
        for path in sorted(base.rglob("*")):
            if not path.is_file() or ".tmp-" in path.name:
                continue
            rel = path.relative_to(self.root).as_posix()
            st = path.stat()
            out.append(ObjectInfo(rel, st.st_size, _local_etag(st), _iso(st.st_mtime)))
            if len(out) >= max_keys:
                break
        return out

    def versions(self, prefix: str = "") -> list[ObjectInfo]:
        # 本地后端不保留多版本，等同于 list（is_latest=True）。
        return self.list(prefix)

    def local_path(self, key: str) -> Path:
        path = self._path(key)
        if not path.is_file():
            raise KeyNotFound(f"对象不存在：{_norm_key(key)}")
        return path


def _local_etag(st: os.stat_result) -> str:
    return f'"{st.st_size:x}-{st.st_mtime_ns:x}"'


def _iso(ts: float) -> str:
    return _dt.datetime.fromtimestamp(ts, _dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# OSS 后端（S3 SigV4，纯标准库）
# ---------------------------------------------------------------------------

_PAYLOAD_EMPTY = hashlib.sha256(b"").hexdigest()
_UNSIGNED = "UNSIGNED-PAYLOAD"
_CHUNK = 8 * 1024 * 1024  # 分片上传阈值：8 MiB 以上走 multipart


def _q(value: str, safe: str = "-_.~") -> str:
    return urllib.parse.quote(str(value), safe=safe)


def _canonical_query(params: dict[str, str]) -> str:
    return "&".join(f"{_q(k)}={_q(v)}" for k, v in sorted(params.items()))


def _hmac_sha256(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _signing_key(secret: str, date: str, region: str) -> bytes:
    k = _hmac_sha256(("AWS4" + secret).encode("utf-8"), date)
    k = _hmac_sha256(k, region)
    k = _hmac_sha256(k, "s3")
    return _hmac_sha256(k, "aws4_request")


class OSSBackend(StorageBackend):
    name = "oss"
    remote = True

    def __init__(self, settings: OSSSettings):
        if not settings.configured:
            raise StorageConfigError(
                "OSS 配置不完整：需要 OSS_ENDPOINT / OSS_BUCKET / "
                "OSS_ACCESS_KEY_ID / OSS_SECRET_ACCESS_KEY（或 S3_* 等价变量）")
        self.s = settings
        self.cache = Path(settings.cache_dir or (Path("data") / "cache" / "oss"))
        self.cache.mkdir(parents=True, exist_ok=True)
        scheme = settings.endpoint
        if "://" not in scheme:
            scheme = "http://" + scheme
        self.base = scheme.rstrip("/")
        self.host = urllib.parse.urlsplit(self.base).netloc
        self._versioning_checked = False
        self._cors_checked = False
        self._policy_checked = False
        self.cors_error = ""
        self.policy_error = ""
        self.versioning_error = ""

    # ----- SigV4 基础 -----

    def _path(self, object_key: str) -> str:
        """S3 路径风格寻址：/<bucket>/<object_key>；bucket 级操作时 object_key 为空。"""
        parts = [self.s.bucket] + [p for p in object_key.split("/") if p]
        return "/" + "/".join(_q(p, safe="-_.~") for p in parts)

    def _url(self, object_key: str, query: str = "") -> str:
        path = self._path(object_key)
        return f"{self.base}{path}" + (f"?{query}" if query else "")

    def _auth_headers(self, method: str, object_key: str, params: dict[str, str] | None,
                      payload_hash: str, extra_headers: dict[str, str] | None = None) -> dict[str, str]:
        now = _dt.datetime.now(_dt.timezone.utc)
        amzdate = now.strftime("%Y%m%dT%H%M%SZ")
        date = now.strftime("%Y%m%d")
        headers = {
            "host": self.host,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amzdate,
        }
        for k, v in (extra_headers or {}).items():
            headers.setdefault(k.lower(), str(v))
        signed = sorted(list(headers) + [k.lower() for k in (params or {}) if k.lower().startswith("x-amz-")])
        canonical_headers = "".join(f"{k}:{headers[k].strip()}\n" for k in signed if k in headers)
        signed_headers = ";".join(signed)
        path = self._path(object_key)
        canonical = "\n".join([
            method, path, _canonical_query(params or {}), canonical_headers,
            signed_headers, payload_hash,
        ])
        scope = f"{date}/{self.s.region}/s3/aws4_request"
        sts = "\n".join([
            "AWS4-HMAC-SHA256", amzdate, scope,
            hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        ])
        sig = hmac.new(self._signing_key(date), sts.encode("utf-8"), hashlib.sha256).hexdigest()
        headers["Authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={self.s.access_key_id}/{scope}, "
            f"SignedHeaders={signed_headers}, Signature={sig}")
        return headers

    def _signing_key(self, date: str) -> bytes:
        return _signing_key(self.s.secret_access_key, date, self.s.region)

    def _request(self, method: str, object_key: str, *, params: dict[str, str] | None = None,
                 data: bytes = b"", headers: dict[str, str] | None = None) -> tuple[int, dict, bytes]:
        payload_hash = hashlib.sha256(data).hexdigest() if data else _PAYLOAD_EMPTY
        hdrs = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
        auth = self._auth_headers(method, object_key, params, payload_hash, hdrs)
        q = _canonical_query(params or {})
        req = urllib.request.Request(self._url(object_key, q), data=data or None,
                                     headers=dict(auth), method=method)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()
        except urllib.error.URLError as e:
            raise StorageError(f"OSS 连接失败（{self.s.endpoint}）：{e.reason}") from e

    @staticmethod
    def _ok(status: int, body: bytes, action: str, key: str) -> None:
        if status >= 400:
            text = body.decode("utf-8", "replace")
            code = ""
            try:
                code = ET.fromstring(text).findtext("Code") or ""
            except ET.ParseError:
                code = text[:80]
            raise StorageError(f"OSS {action} 失败（{status} {code}）：{key}｜{text[:300]}")

    # ----- bucket / versioning -----

    def ensure_bucket(self) -> None:
        # bucket 级操作：object_key 传空，_path() 会补成 /<bucket>。
        status, _, body = self._request("HEAD", "")
        if status == 200:
            created = False
        elif status == 404:
            status, _, body = self._request("PUT", "")
            self._ok(status, body, "创建 bucket", self.s.bucket)
            created = True
        else:
            self._ok(status, body, "检查 bucket", self.s.bucket)
            created = False
        if self.s.versioning and (created or not self._versioning_checked):
            xml = ('<?xml version="1.0" encoding="UTF-8"?>'
                   '<VersioningConfiguration xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                   '<Status>Enabled</Status></VersioningConfiguration>').encode("utf-8")
            status, _, body = self._request("PUT", "", params={"versioning": ""}, data=xml)
            self._ok(status, body, "开启版本管理", self.s.bucket)
            self._versioning_checked = True
        elif not self.s.versioning and not self._versioning_checked:
            # 「不保留历史版本」：把已开启的 Versioning 挂起，避免删除只留 delete marker 占空间
            try:
                self.ensure_versioning_suspended()
            except Exception as exc:
                self.versioning_error = str(exc)
            self._versioning_checked = True
        # 浏览器直连 OSS 取字幕/原文需要 CORS（跨域 fetch）；一次配置，失败不阻断启动。
        if not self._cors_checked:
            try:
                self.ensure_cors()
            except Exception as exc:
                self.cors_error = str(exc)
        # 发布产物（releases/assets）匿名只读，让前端拿指针后直接取 OSS；写与 sources 仍私有。
        if self.s.public_read and not self._policy_checked:
            try:
                self.ensure_public_policy()
            except Exception as exc:
                self.policy_error = str(exc)
            self._policy_checked = True

    def ensure_versioning_suspended(self) -> None:
        status, _, body = self._request("GET", "", params={"versioning": ""})
        self._ok(status, body, "读取版本管理", self.s.bucket)
        if b"<Status>Enabled</Status>" not in body:
            return
        xml = ('<?xml version="1.0" encoding="UTF-8"?>'
               '<VersioningConfiguration xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
               '<Status>Suspended</Status></VersioningConfiguration>').encode("utf-8")
        status, _, body = self._request("PUT", "", params={"versioning": ""}, data=xml)
        self._ok(status, body, "挂起版本管理", self.s.bucket)

    def ensure_public_policy(self) -> None:
        """允许匿名 GET `courses/*/releases/*` 与 `courses/*/assets/*`（CORS 已配）。"""
        base = f"{self.s.prefix}/" if self.s.prefix else ""
        bucket = self.s.bucket
        policy = {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "PublicReadReleasesAssets",
                    "Effect": "Allow",
                    "Principal": {"AWS": ["*"]},
                    "Action": ["s3:GetObject"],
                    "Resource": [
                        f"arn:aws:s3:::{bucket}/{base}courses/*/releases/*",
                        f"arn:aws:s3:::{bucket}/{base}courses/*/assets/*",
                    ],
                },
            ],
        }
        body = json.dumps(policy).encode("utf-8")
        status, _, resp = self._request("PUT", "", params={"policy": ""}, data=body,
                                        headers={"Content-Type": "application/json"})
        self._ok(status, resp, "配置公开只读策略", self.s.bucket)

    def public_url(self, key: str) -> str:
        return self._url(self.s.object_key(key))

    def delete_all_versions(self, key: str) -> None:
        """删除对象及其所有版本/删除标记，用于「不保留历史版本」的 GC。"""
        obj = self.s.object_key(key)
        status, _, body = self._request("GET", "", params={"versions": "", "prefix": obj})
        if status >= 400:
            self._ok(status, body, "列举版本", obj)
            return
        version_ids: list[str] = []
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            root = None
        if root is not None:
            for node in root.iter():
                if _tag(node) not in ("Version", "DeleteMarker"):
                    continue
                fields = {_tag(c): (c.text or "") for c in node}
                if fields.get("Key") == obj and fields.get("VersionId"):
                    version_ids.append(fields["VersionId"])
        if version_ids:
            for vid in version_ids:
                self._request("DELETE", obj, params={"versionId": vid})
        else:
            self._request("DELETE", obj)

    def copy_object(self, src_key: str, dst_key: str) -> None:
        """服务端复制（同 bucket）：存量 flat 布局迁移到 release 布局免重传。"""
        src_obj = self.s.object_key(src_key)
        dst_obj = self.s.object_key(dst_key)
        source = urllib.parse.quote(f"/{self.s.bucket}/{src_obj}", safe="/")
        status, _, body = self._request(
            "PUT", dst_obj, data=b"",
            headers={"x-amz-copy-source": source,
                     "x-amz-metadata-directive": "COPY"},
        )
        self._ok(status, body, "复制对象", f"{src_key}→{dst_key}")

    def ensure_cors(self) -> None:
        """给 bucket 配置只读 CORS：允许配置的 Origin 做 GET/HEAD（含 Range）。"""
        origins = self.s.cors_origins or ["*"]
        origin_tags = "".join(f"<AllowedOrigin>{_xml_escape(o)}</AllowedOrigin>"
                              for o in origins)
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<CORSConfiguration xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
            '<CORSRule>'
            f'{origin_tags}'
            '<AllowedMethod>GET</AllowedMethod>'
            '<AllowedMethod>HEAD</AllowedMethod>'
            '<AllowedHeader>*</AllowedHeader>'
            '<ExposeHeader>ETag</ExposeHeader>'
            '<ExposeHeader>Content-Range</ExposeHeader>'
            '<ExposeHeader>Content-Length</ExposeHeader>'
            '<ExposeHeader>Accept-Ranges</ExposeHeader>'
            '<MaxAgeSeconds>3600</MaxAgeSeconds>'
            '</CORSRule></CORSConfiguration>'
        ).encode("utf-8")
        status, _, body = self._request("PUT", "", params={"cors": ""}, data=xml)
        self._ok(status, body, "配置 CORS", self.s.bucket)
        self._cors_checked = True

    # ----- 对象读写 -----

    def read_bytes(self, key: str) -> bytes:
        obj = self.s.object_key(key)
        status, _, body = self._request("GET", obj)
        if status == 404:
            raise KeyNotFound(f"对象不存在：{obj}")
        self._ok(status, body, "读取", obj)
        return body

    def write_bytes(self, key: str, data: bytes, *, content_type: str = "") -> None:
        obj = self.s.object_key(key)
        extra = {"Content-Type": content_type or "application/octet-stream"} if content_type else {}
        if len(data) <= _CHUNK:
            status, _, body = self._request("PUT", obj, data=data, headers=extra)
            self._ok(status, body, "写入", obj)
        else:
            self._multipart(obj, data, extra)

    def write_file(self, key: str, src: Path, *, content_type: str = "") -> None:
        # 大文件流式分片，避免一次性读进内存。
        src = Path(src)
        size = src.stat().st_size
        obj = self.s.object_key(key)
        extra = {"Content-Type": content_type or "application/octet-stream"} if content_type else {}
        if size <= _CHUNK:
            self.write_bytes(key, src.read_bytes(), content_type=content_type)
            return
        status, _, body = self._request("POST", obj, params={"uploads": ""}, headers=extra)
        self._ok(status, body, "初始化分片上传", obj)
        upload_id = _xml_text(body, "UploadId")
        try:
            parts: list[tuple[int, str]] = []
            with src.open("rb") as f:
                index = 0
                while True:
                    chunk = f.read(_CHUNK)
                    if not chunk:
                        break
                    index += 1
                    st, ph, bd = self._request("PUT", obj,
                                               params={"uploadId": upload_id, "partNumber": str(index)},
                                               data=chunk)
                    self._ok(st, bd, f"上传分片 {index}", obj)
                    parts.append((index, _header_etag(ph)))
            self._complete(obj, upload_id, parts)
        except Exception:
            self._request("DELETE", obj, params={"uploadId": upload_id})
            raise

    def _multipart(self, obj: str, data: bytes, extra: dict[str, str]) -> None:
        status, _, body = self._request("POST", obj, params={"uploads": ""}, headers=extra)
        self._ok(status, body, "初始化分片上传", obj)
        upload_id = _xml_text(body, "UploadId")
        try:
            parts: list[tuple[int, str]] = []
            for index, offset in enumerate(range(0, len(data), _CHUNK), 1):
                chunk = data[offset:offset + _CHUNK]
                st, ph, bd = self._request("PUT", obj,
                                           params={"uploadId": upload_id, "partNumber": str(index)},
                                           data=chunk)
                self._ok(st, bd, f"上传分片 {index}", obj)
                parts.append((index, _header_etag(ph)))
            self._complete(obj, upload_id, parts)
        except Exception:
            self._request("DELETE", obj, params={"uploadId": upload_id})
            raise

    def _complete(self, obj: str, upload_id: str, parts: list[tuple[int, str]]) -> None:
        body_xml = ('<?xml version="1.0" encoding="UTF-8"?>'
                    '<CompleteMultipartUpload xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                    + "".join(f'<Part><PartNumber>{n}</PartNumber><ETag>{_xml_escape(e)}</ETag></Part>'
                              for n, e in parts)
                    + '</CompleteMultipartUpload>').encode("utf-8")
        st, _, bd = self._request("POST", obj, params={"uploadId": upload_id}, data=body_xml)
        self._ok(st, bd, "完成分片上传", obj)

    def delete(self, key: str) -> None:
        obj = self.s.object_key(key)
        status, _, body = self._request("DELETE", obj)
        if status not in (200, 202, 204):
            self._ok(status, body, "删除", obj)

    def stat(self, key: str) -> ObjectInfo | None:
        obj = self.s.object_key(key)
        status, headers, _ = self._request("HEAD", obj)
        if status == 404:
            raise KeyNotFound(f"对象不存在：{obj}")
        if status >= 400:
            raise StorageError(f"OSS HEAD 失败（{status}）：{obj}")
        h = {k.lower(): v for k, v in headers.items()}
        return ObjectInfo(
            key=_norm_key(key), size=int(h.get("content-length") or 0),
            etag=h.get("etag", ""), last_modified=h.get("last-modified", ""),
        )

    def list(self, prefix: str = "", *, max_keys: int = 1000) -> list[ObjectInfo]:
        obj_prefix = self.s.object_key(prefix)
        out: list[ObjectInfo] = []
        token = ""
        while True:
            params = {"list-type": "2", "prefix": obj_prefix, "max-keys": str(max_keys)}
            if token:
                params["continuation-token"] = token
            status, _, body = self._request("GET", "", params=params)
            self._ok(status, body, "列举对象", obj_prefix)
            out.extend(_parse_list(body, strip_prefix=self.s.prefix + "/" if self.s.prefix else ""))
            truncated = _xml_text(body, "IsTruncated").lower() == "true"
            token = _xml_text(body, "NextContinuationToken")
            if not truncated or not token or len(out) >= max_keys:
                break
        return out[:max_keys]

    def versions(self, prefix: str = "") -> list[ObjectInfo]:
        obj_prefix = self.s.object_key(prefix)
        out: list[ObjectInfo] = []
        key_marker = ""
        version_marker = ""
        while True:
            params = {"versions": "", "prefix": obj_prefix}
            if key_marker:
                params["key-marker"] = key_marker
            if version_marker:
                params["version-id-marker"] = version_marker
            status, _, body = self._request("GET", "", params=params)
            self._ok(status, body, "列举版本", obj_prefix)
            out.extend(_parse_versions(body, strip_prefix=self.s.prefix + "/" if self.s.prefix else ""))
            if _xml_text(body, "IsTruncated").lower() != "true":
                break
            new_key = _xml_text(body, "KeyMarker")
            new_ver = _xml_text(body, "VersionIdMarker")
            if new_key == key_marker and new_ver == version_marker:
                break
            key_marker, version_marker = new_key, new_ver
        return out

    def presigned_url(self, key: str, ttl: int = 3600, *, method: str = "GET",
                      content_type: str = "") -> str | None:
        obj = self.s.object_key(key)
        now = _dt.datetime.now(_dt.timezone.utc)
        amzdate = now.strftime("%Y%m%dT%H%M%SZ")
        date = now.strftime("%Y%m%d")
        scope = f"{date}/{self.s.region}/s3/aws4_request"
        params = {
            "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
            "X-Amz-Credential": f"{self.s.access_key_id}/{scope}",
            "X-Amz-Date": amzdate,
            "X-Amz-Expires": str(max(1, int(ttl))),
            "X-Amz-SignedHeaders": "host",
        }
        path = self._path(obj)
        canonical = "\n".join([
            method, path, _canonical_query(params), f"host:{self.host}\n",
            "host", _UNSIGNED,
        ])
        sts = "\n".join([
            "AWS4-HMAC-SHA256", amzdate, scope,
            hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        ])
        sig = hmac.new(self._signing_key(date), sts.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{self._url(obj, _canonical_query(params) + '&X-Amz-Signature=' + sig)}"

    # ----- 本地缓存：给 ASR/ffmpeg/seekfix 用 -----

    def local_path(self, key: str) -> Path:
        rel = _norm_key(key)
        cached = self.cache / rel
        meta = cached.with_name(cached.name + ".oss-meta.json")
        try:
            info = self.stat(key)
        except KeyNotFound:
            if cached.is_file():
                return cached  # OSS 暂时不可用时退回已有缓存
            raise
        if cached.is_file() and meta.is_file():
            try:
                old = json.loads(meta.read_text(encoding="utf-8"))
                if old.get("etag") == info.etag and old.get("size") == info.size:
                    return cached
            except (OSError, ValueError):
                pass
        cached.parent.mkdir(parents=True, exist_ok=True)
        tmp = cached.with_name(cached.name + f".tmp-{os.getpid()}-{id(key):x}")
        try:
            data = self.read_bytes(key)
            tmp.write_bytes(data)
            os.replace(tmp, cached)
            meta.write_text(json.dumps({"etag": info.etag, "size": info.size, "key": rel},
                                       ensure_ascii=False), encoding="utf-8")
        finally:
            if tmp.exists():
                tmp.unlink()
        return cached


# ---------------------------------------------------------------------------
# XML 辅助
# ---------------------------------------------------------------------------

def _tag(node: ET.Element) -> str:
    return node.tag.split("}", 1)[-1]


def _xml_text(body: bytes, name: str) -> str:
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return ""
    for node in root.iter():
        if _tag(node) == name:
            return node.text or ""
    return ""


def _header_etag(headers: dict) -> str:
    h = {str(k).lower(): v for k, v in (headers or {}).items()}
    return str(h.get("etag") or "").strip()


def _xml_escape(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _parse_list(body: bytes, strip_prefix: str = "") -> list[ObjectInfo]:
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return []
    out: list[ObjectInfo] = []
    for node in root.iter():
        if _tag(node) != "Contents":
            continue
        fields = {_tag(c): (c.text or "") for c in node}
        key = fields.get("Key", "")
        if strip_prefix and key.startswith(strip_prefix):
            key = key[len(strip_prefix):]
        out.append(ObjectInfo(key, int(fields.get("Size") or 0), fields.get("ETag", ""),
                              fields.get("LastModified", "")))
    return out


def _parse_versions(body: bytes, strip_prefix: str = "") -> list[ObjectInfo]:
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return []
    out: list[ObjectInfo] = []
    for node in root.iter():
        if _tag(node) != "Version":
            continue
        fields = {_tag(c): (c.text or "") for c in node}
        key = fields.get("Key", "")
        if strip_prefix and key.startswith(strip_prefix):
            key = key[len(strip_prefix):]
        out.append(ObjectInfo(key, int(fields.get("Size") or 0), fields.get("ETag", ""),
                              fields.get("LastModified", ""), fields.get("VersionId", ""),
                              fields.get("IsLatest", "true").lower() == "true"))
    return out


# ---------------------------------------------------------------------------
# 工厂
# ---------------------------------------------------------------------------


def get_storage(cfg) -> StorageBackend:
    """按配置选择后端：配置了 OSS 就走 OSS，否则退回本地磁盘。

    cfg 需提供：cfg.data（Path）、cfg.app（dict，产品配置）。
    """
    data = Path(getattr(cfg, "data", Path("data")))
    app = getattr(cfg, "app", {}) or {}
    settings = OSSSettings.from_conf(app, data)
    if settings.configured:
        return OSSBackend(settings)
    return LocalBackend(data)


def describe(backend: StorageBackend) -> dict:
    """给健康检查/启动日志用的存储描述。"""
    out: dict = {"backend": backend.name, "remote": backend.remote}
    if isinstance(backend, OSSBackend):
        out.update({
            "endpoint": backend.s.endpoint, "bucket": backend.s.bucket,
            "region": backend.s.region, "prefix": backend.s.prefix,
            "versioning": backend.s.versioning, "cacheDir": str(backend.cache),
            "corsOrigins": list(backend.s.cors_origins),
        })
        if backend.cors_error:
            out["corsError"] = backend.cors_error
    elif isinstance(backend, LocalBackend):
        out["root"] = str(backend.root)
    return out
