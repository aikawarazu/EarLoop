# 公网访问部署指南

> 适用版本：EarLoop Hub v0.2.5（`backend/run.py`）。
> 本文只讲部署与安全，不含任何教材或站点内容。

## 0. 先明确边界

Hub 仍然是**个人数据的唯一权威**（`data/progress.json` 是唯一合并权威），
公网模式只是把「同一个 Hub」安全地暴露出去，不引入第二套服务端：

| 项目 | 局域网模式（默认） | 公网模式 |
|---|---|---|
| 启动 | `python backend/run.py` | `python backend/run.py --public …` |
| 监听 | `0.0.0.0:31366`（Windows 脚本） | `127.0.0.1:31366`（由反代对外） |
| 鉴权 | 无账号（同网段可信） | 全局访问令牌 → 签名 Cookie |
| 媒体 | `/library/<sid>/…` 相对地址 | `/media/<sid>/…?exp=&sig=` HMAC 签名 |
| 管理台 / Studio | 全开 | 管理台按配置；Studio 默认关闭 |
| 限流 | 关闭 | 默认 600 次/分/IP+令牌 |

两个硬规则：

1. **不要**把 Hub 直接监听到公网（`--bind 0.0.0.0` + 端口映射）。TLS、访问策略、
   IP 限流交给反代（Cloudflare / Caddy），Hub 只监听回环地址。
2. **不要**把令牌写进仓库。默认令牌文件是 `data/access-token.txt`（已 gitignore，
   权限 0600），首次以公网模式启动会生成并打印一次。

## 1. 配置项

`lingua.config.json`（部署描述，不含内容）与命令行等价：

```json
{
  "profile": "public",
  "publicBaseUrl": "https://learn.example.com",
  "mediaPublicBaseUrl": "",
  "trustProxy": true,
  "access": {
    "mediaTtl": 3600,
    "sessionTtl": 604800,
    "rateLimit": 600,
    "rateBurst": 120
  },
  "features": { "admin": false, "studio": false }
}
```

| 配置 / 参数 | 作用 | 说明 |
|---|---|---|
| `profile: public` / `--public` | 进入公网模式 | 公网模式必须有令牌，否则拒绝启动 |
| `publicBaseUrl` / `--public-base-url` | 对外绝对地址 | 课程包里的媒体、`/index.json` 的基地址；反代后必填 https |
| `mediaPublicBaseUrl` / `--media-public-base-url` | 媒体 / CDN 地址 | 留空则与 `publicBaseUrl` 相同；签名参数会原样保留 |
| `trustProxy` / `--trust-proxy` | 信任 `X-Forwarded-Proto/Host/For` | **只在反代后面开启**，否则客户端可伪造来源 |
| `--bind` | 监听地址 | 默认 `127.0.0.1`；局域网直连才用 `0.0.0.0` |
| `--token` / `LINGUA_ACCESS_TOKEN` / `data/access-token.txt` | 全局访问令牌 | 优先级：参数 > 环境变量 > 令牌文件（缺失时自动生成） |
| `access.mediaTtl` / `--media-ttl` | 媒体签名有效期（秒） | 默认 3600；越长越省事，越短越安全 |
| `access.sessionTtl` / `--session-ttl` | 登录 Cookie 有效期（秒） | 默认 7 天 |
| `access.rateLimit` / `access.rateBurst` | 令牌桶限流 | 公网模式默认 600/分，桶 120 |
| `--enable-studio` | 公网也开放字幕工作台 | 默认关闭，需要时才开 |
| `--config` / `--profile` / `LINGUA_CONFIG` / `LINGUA_PROFILE` | 覆盖配置来源 | 与既有约定一致 |

启动后控制台会明确打印当前模式，例如：

```
================================================================
EarLoop Hub 已启动 · 访问模式：公网（令牌 + 签名 Cookie + 签名媒体）
  监听      127.0.0.1:31366（仅本机，由反代对外）
  对外地址  https://learn.example.com
  媒体地址  https://learn.example.com（签名有效期 3600s）
  登录      https://learn.example.com/auth?token=…（换签名 Cookie，有效期 604800s）
  访问令牌  已启用（令牌文件 …/data/access-token.txt）
  限流      每 IP+令牌 600 次/分，桶容量 120
  管理台    已关闭
  编辑器    已关闭（公网默认）
================================================================
```

`GET /api/v1/health` 会回显 `access.mode / tokenRequired / signedMedia / rateLimit`，
客户端可据此提示登录；`GET /api/v1/access` 返回当前登录态。

### 1.1 登录与签名 Cookie

```bash
# 浏览器：令牌换签名 Cookie（HttpOnly, SameSite=Lax, https 下自动 Secure）
open "https://learn.example.com/auth?token=<令牌>&next=/web/"

# 脚本 / Android / curl：直接带令牌头
curl -H "X-Lingua-Token: <令牌>" https://learn.example.com/api/v1/library
curl -H "Authorization: Bearer <令牌>" https://learn.example.com/api/v1/library
```

- Cookie 里是 `v1.<base64 载荷>.<HMAC>`，不是明文令牌；载荷含 `exp`。
- 签名密钥由访问令牌派生：**轮换令牌 = 所有会话与媒体签名立即失效**。
- 想强制下线：删除 `data/access-token.txt` 后重启（会生成新令牌）。
- `?token=` 会出现在反代访问日志里。生产环境更推荐 Cloudflare Access 服务令牌
  或 `POST /auth/login`（JSON），避免令牌进日志。

## 2. 方案 A：Cloudflare 命名隧道 + Access（推荐）

适合家庭 / 小团队：不开放任何入站端口、自动 TLS、自带 DDoS 与身份认证。

### 2.1 建隧道

```bash
# 一次性登录（浏览器授权）
cloudflared tunnel login
cloudflared tunnel create earloop
cloudflared tunnel route dns earloop learn.example.com
```

`~/.cloudflared/config.yml`：

```yaml
tunnel: <TUNNEL-UUID>
credentials-file: /home/earloop/.cloudflared/<TUNNEL-UUID>.json
ingress:
  - hostname: learn.example.com
    service: http://127.0.0.1:31366
  - service: http_status:404
```

```bash
cloudflared tunnel run earloop          # 前台验证
sudo cloudflared service install        # 注册为系统服务
```

### 2.2 起 Hub

```bash
python backend/run.py \
  --public --bind 127.0.0.1 --trust-proxy \
  --public-base-url https://learn.example.com \
  --token "$(cat data/access-token.txt)"
```

隧道会把原始 Host 与 `X-Forwarded-Proto: https` 传下来，所以 `publicBaseUrl`
与 `trustProxy` 都要和实际域名一致；否则课程包里的媒体地址会变成
`http://127.0.0.1:31366/...`，手机端拉不到。

### 2.3 加 Cloudflare Access

Zero Trust → Access → Applications → Add an application → Self-hosted：

1. 域名：`learn.example.com`，路径留空。
2. 策略：`Allow` + `Emails`（自己/家人）或 One-time PIN；可选 `Require` + 国家/设备。
3. **给媒体留旁路**：同一应用下再加一条 `Bypass` 策略，路径 `media`。
   原因：`<audio>` / `<video>` 标签无法携带 Access Cookie，媒体靠 Hub 自己的
   HMAC 签名（`exp` + `sig`）保护；签名 URL 默认 1 小时过期。
   若还希望 Access 也保护媒体，可改为在云侧用 `transform` 规则校验 `sig`，
   但实现成本更高，家庭场景没必要。
4. 脚本 / 自动化访问：Access → Service Auth 建服务令牌，请求带
   `CF-Access-Client-Id` / `CF-Access-Client-Secret`。

最终是两层防护：Cloudflare Access 挡住页面与 API，Hub 令牌 + 签名媒体挡住
绕过 Access 的直连与 URL 外泄。

## 3. 方案 B：VPS + Caddy + frp(443)

适合已有 VPS、需要自控证书与日志的场景。

### 3.1 VPS：frps

`/etc/frp/frps.toml`：

```toml
bindPort = 7000
vhostHTTPSPort = 443
auth.method = "token"
auth.token = "<随机长字符串>"
allowPorts = [{ start = 31366, end = 31366 }]
```

只放行 `443`、`7000`（可限制来源 IP）和 SSH；**不要**把 31366 直接暴露。

### 3.2 家里：frpc

`frpc.toml`：

```toml
serverAddr = "vps.example.com"
serverPort = 7000
auth.token = "<同一个 token>"

[[proxies]]
name = "earloop"
type = "https"
localIP = "127.0.0.1"
localPort = 31366
customDomains = ["learn.example.com"]
```

### 3.3 VPS：Caddy

`/etc/caddy/Caddyfile`：

```caddyfile
learn.example.com {
  encode zstd gzip
  header {
    Strict-Transport-Security "max-age=31536000; includeSubDomains"
    X-Content-Type-Options nosniff
    Referrer-Policy no-referrer
  }
  # 可选的第二层认证（不接 Cloudflare Access 时）
  # basicauth {
  #   earloop <bcrypt 哈希>
  # }
  reverse_proxy 127.0.0.1:31366 {
    header_up X-Forwarded-Proto https
    header_up X-Forwarded-Host {host}
    header_up X-Forwarded-For {remote_host}
    flush_interval -1
  }
}
```

Caddy 自动签发证书；`flush_interval -1` 让 SSE（`/studio-api/events`）不被缓冲
（Studio 公网默认关闭，只有 `--enable-studio` 时才用得到）。

Hub 侧同样：

```bash
python backend/run.py --public --bind 127.0.0.1 --trust-proxy \
  --public-base-url https://learn.example.com
```

### 3.4 没有域名时

自签证书 + 手机端信任成本高，不建议。至少用 `mkcert` 本地 CA 只给自己设备，
或用 Cloudflare Tunnel（方案 A）省掉证书与端口。

## 4. 媒体分发：同源 / CDN / 对象存储 / HLS

### 4.1 默认：同源签名 URL

`/api/v1/course/<sid>.json` 在公网模式下输出：

```
https://learn.example.com/media/<sid>/media/<tid>.<sha8>.exact.m4a?exp=1797355342&sig=…
```

- `exp` 是 Unix 秒；过期返回 `403 媒体签名已过期`。
- `sig` 绑定 `会话路径?exp`，改文件名、改路径、改过期时间都会失效。
- 响应带 `Accept-Ranges: bytes`、`ETag`、`Cache-Control: public, max-age=31536000, immutable`；
  支持 `Range/206`、`If-None-Match/304`、`If-Range`（拖进度条、断点续传、弱网重试）。
- 媒体 URL 不需要 Cookie，因此可被 `<audio>`、下载器、CDN 直接使用。

### 4.2 CDN：`mediaPublicBaseUrl`

把 `mediaPublicBaseUrl` 指向 CDN 域名（回源到 Hub），签名参数原样保留：

```json
{ "mediaPublicBaseUrl": "https://cdn.example.com" }
```

- CDN 回源时 Hub 仍会校验 `exp/sig`，所以「对外地址变了，安全模型没变」。
- 需要放行 `Range` 并缓存 `206`（Cloudflare 默认支持；自建 Nginx 加
  `proxy_cache_valid 200 206 1y; proxy_set_header Range $http_range;`）。
- 跨域读取（`fetch` / Web Audio）需要 CDN 回 `Access-Control-Allow-Origin`
  与 `Access-Control-Expose-Headers: Content-Range, ETag, Accept-Ranges`；
  Hub 的 `/media/*` 在请求 `Origin` 属于已配置来源时会自带这些响应头，
  反代/CDN 不要把它们剥掉。
- 媒体文件名自带 `sha8`（内容寻址），可以放心 `immutable` 长缓存。

### 4.3 对象存储直出（S3 / R2 / OSS / MinIO，推荐）

> 这一节讲的是**媒体 CDN**：`publish-media.py` + `mediaPublicBaseUrl`，Hub 仍负责课程包。
> 2026-12-17 起另有**整课 Release / catalog 直连**（客户端连课程 JSON、字幕、媒体都直接读 OSS，
> Hub 只留指针），见 §4.4 与 `docs/oss-migration.md`。两条路径可单独启用。

媒体是内容寻址（文件名带 `sha8`），上传到对象存储后由 CDN 直接对外，
公网播放不经过 Hub；Hub 只负责课程包与进度合并。`scripts/publish-media.py`
用标准库实现 SigV4 与上传，不引入运行期三方依赖。

#### 4.3.1 先记住一条等式

```
对象键 = 签名 URL 的路径去掉开头的 /
```

```
Hub 输出   https://cdn.example.com/media/<sid>/media/t-audio.601a83b9.exact.m4a?exp=…&sig=…
对象键                    media/<sid>/media/t-audio.601a83b9.exact.m4a
```

`mediaPublicBaseUrl` 带路径前缀时（如 `https://cdn.example.com/earloop`），
两边都带同一个前缀：键是 `earloop/media/<sid>/…`。脚本会拒绝前缀不一致的
配置，`--verify` 会逐个 `HEAD` 核对。这样 Hub 不需要为 CDN 改写任何路径。

#### 4.3.2 建桶

R2 / S3 / MinIO / OSS 都提供 S3 兼容端点。以 Cloudflare R2 为例：

1. 控制台建桶 `earloop-media`（Region 选 Auto）。
2. 建 API 令牌（Object Read & Write），记下 Access Key ID / Secret 与端点
   `https://<account>.r2.cloudflarestorage.com`。
3. 给桶绑定自定义域名 `https://cdn.example.com`（S3 用 CloudFront、
   OSS 用 CDN 同理）。**不要**开桶的匿名 List。
4. 桶策略（直出时只读）：

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": "*",
    "Action": "s3:GetObject",
    "Resource": "arn:aws:s3:::earloop-media/*"
  }]
}
```

> 不想公开桶时，改用 CDN 的 token 鉴权（Cloudflare Signed URLs / OSS 防盗链 /
> CloudFront Signed URLs），把 `mediaTtl` 调到不超过 token TTL。

#### 4.3.3 CORS（Range / HEAD / ETag）

浏览器跨域取媒体（`fetch`、Web Audio、波形）以及 `<video>` 拖动进度条都依赖
正确的 CORS 与 Range。桶或 CDN 的 CORS 至少要是：

```json
[{
  "AllowedOrigins": ["https://learn.example.com"],
  "AllowedMethods": ["GET", "HEAD", "OPTIONS"],
  "AllowedHeaders": ["Range", "If-Range", "If-None-Match"],
  "ExposeHeaders": ["Content-Range", "ETag", "Accept-Ranges", "Content-Length"],
  "MaxAgeSeconds": 600
}]
```

自建 Nginx（回源到桶或 Hub）等价配置：

```nginx
add_header Access-Control-Allow-Origin   "https://learn.example.com" always;
add_header Access-Control-Expose-Headers "Content-Range, ETag, Accept-Ranges, Content-Length" always;
add_header Access-Control-Allow-Headers  "Range, If-Range, If-None-Match" always;
add_header Access-Control-Allow-Methods  "GET, HEAD, OPTIONS" always;
if ($request_method = OPTIONS) { return 204; }
```

四条硬要求：

- `Accept-Ranges: bytes` + `206 Content-Range`：没有它拖动进度条会整段重下；
- `ETag` 必须暴露：播放器与前端靠它做 `If-None-Match` 条件请求；
- `HEAD` 要回真实 `Content-Length`：播放器用它算时长与分片；
- 媒体名带 `sha8`，可以 `Cache-Control: public, max-age=31536000, immutable`
  （上传脚本已按文件名自动带上）。

#### 4.3.4 上传

```bash
export S3_ENDPOINT=https://<account>.r2.cloudflarestorage.com
export S3_BUCKET=earloop-media
export S3_ACCESS_KEY_ID=…
export S3_SECRET_ACCESS_KEY=…
export S3_REGION=auto            # AWS 用真实区域，如 us-east-1

python scripts/publish-media.py --dry-run        # 不需要凭据：先看键长什么样
python scripts/publish-media.py --course demo    # 只传一门课
python scripts/publish-media.py --jobs 4 --retries 4
```

- 缺凭据时打印「缺哪个变量」并以退出码 2 结束，不会抛堆栈；
- 单次 PUT 直传（上限 5 GiB），>100 MB 的文件不做内存缓冲；
- 重跑安全：先 `HEAD` 比 `ETag`（单 PUT 即 MD5）与大小，一致就跳过；
- 429/5xx 指数退避重试；403 立即失败并提示检查桶名 / 区域 / 权限；
- `*.mp3` 不外发：有 `.exact.m4a` 的跳过，没有的提示先跑
  `python backend/check_audio.py --fix`；
- 默认上传 `media/`、`subtitles/`、`content/`（`--include` 可限定），
  因为 course.json 里的字幕与内容地址也会换成 CDN 地址。

#### 4.3.5 切流量

```bash
python backend/run.py --public --bind 127.0.0.1 \
  --public-base-url https://learn.example.com \
  --media-public-base-url https://cdn.example.com
```

或写进 `lingua.config.json` 的 `mediaPublicBaseUrl`。重启后按顺序抽查：

```bash
# 1) 课程包里的媒体地址换成 CDN 域名，且带 exp/sig
curl -s -H "X-Lingua-Token: $TOKEN" \
  https://learn.example.com/api/v1/course/demo.json | grep -o '"url": "[^"]*"'
# 2) 直接取：200 + Accept-Ranges + ETag + 正确 Content-Type
curl -sI "<课程包里的媒体 URL>"
# 3) 拖动进度条：206 + Content-Range
curl -sI -H "Range: bytes=0-99" "<课程包里的媒体 URL>"
# 4) 条件请求：304
curl -sI -H "If-None-Match: <上一步的 ETag>" "<课程包里的媒体 URL>"
```

#### 4.3.6 自动核对

```bash
# 从 Hub 拉 course.json / index.json / /api/v1/library，
# 把每个 CDN 地址还原成对象键并 HEAD，缺失/错位会逐条列出
python scripts/publish-media.py --verify http://127.0.0.1:31366 --token "$TOKEN"
```

CI/本地无凭据时的替代验证：`python scripts/media-cdn-smoke.py` 会起假 S3、
模拟 CDN 与真 Hub，并核对「URL 路径 == 对象键」、Range/HEAD/ETag/CORS、
签名过期/篡改被拒；加 `--no-browser` 可跳过 Chrome 播放测试。

#### 4.3.7 失效与回源

- 换媒体 = 文件名里的 `sha8` 变 → 新键；旧键可留可删，CDN 不需要主动刷新；
- 同名覆盖（脚本检测到 ETag 变化）后，按厂商刷新该 URL；建议对 `/media/*`
  开长缓存 + 手动刷新，对 `/api/*` 保持 `no-store`；
- 回源伙伴：桶直出时 CDN 回源到桶；想保留 Hub 的 HMAC 校验时，把 CDN 回源
  指向 Hub 的 `/media/*`（即 4.2 的形态），两者可以同时存在：
  边缘校验签名 + 桶做缓存层；
- 直出时对象存储会忽略 `exp/sig`：安全由桶策略（只读、禁 List）或 CDN token
  负责，`mediaTtl` 决定课程包里的地址多久过期。

### 4.4 整课 Release / catalog 直连（2026-12-17 起）

与 §4.3 的「媒体 CDN」不同，这条路径把**整门课**（课程 JSON、字幕、教材、媒体）
发布成 OSS 上的不可变 Release，客户端直连，Hub 只保留指针。

- 凭据同样只从环境变量 / `.env` 读，写进 `lingua.config.json` 的 `oss` 段（非敏感项）。
- 发布：`python backend/publish-release.py`（`--prune-local` 可清理本地镜像）；
  迁移已有课程：`python backend/migrate-to-oss.py --dry-run` → 实跑 → `--verify`。
- Hub 端点：`GET /api/v1/catalog` 返回指针，`POST /api/v1/series/{sid}/release` 发布，
  `GET /api/v1/series/{sid}/releases` 列版本，`POST /api/v1/catalog/gc` 回收过期资源。
- 桶需要匿名只读 + CORS（同 §4.3.3），因为客户端不经过 Hub 签名；
  `releasePublicRead` / `releaseRetention` / `gcGraceSeconds` 控制公开读、保留版本数与回收宽限。
- `/api/v1/health` 的 `storage.backend` 显示 `local` / `oss`；凭据缺失自动回退本地，
  此时 `local` 行为与旧版完全一致。
- 字段、CLI、GC 与 `unitAliases` 迁移细节见 `docs/oss-migration.md`。

### 4.5 HLS 分片（大课 / 移动网络，未实现）

- 统一用 fMP4（`init.mp4` + `seg-00001.m4s`），切片 4–6 秒，
  `#EXT-X-INDEPENDENT-SEGMENTS`，音视频分离便于只放音频。
- 分片也是内容寻址命名，`Cache-Control: public, max-age=31536000, immutable`；
  清单 `.m3u8` 用 `no-cache`，改课时只换清单。
- 需要 CORS：`Access-Control-Allow-Origin` 与
  `Access-Control-Expose-Headers: Content-Range, ETag`；允许 `GET/HEAD` + `Range`。
- 分片地址可以只签清单（短 TTL），分片本身用长 TTL 或公开 + CDN token，
  避免每个分片都换签名导致缓存命中率下降。

## 5. 安全清单

> 威胁模型、逐项核查证据与「哪些风险由反代承担」的边界见
> [public-exposure-threat-model.md](../security/public-exposure-threat-model.md)。

发布前逐项确认：

- [ ] `--bind 127.0.0.1`，公网入口只有反代 / 隧道；`nmap` 自查无 31366 暴露。
- [ ] `profile=public`（或 `--public`），控制台显示「公网」模式。
- [ ] 令牌 ≥ 32 字节随机值（默认 `token_urlsafe(32)`），`data/access-token.txt`
      权限 0600，未进 git；`grep -r "令牌" .git` 无命中。
- [ ] `publicBaseUrl` 是 https，`trustProxy` 只在反代后开启。
- [ ] 反代终止 TLS 并加 HSTS；证书自动续期可用。
- [ ] Access / basicauth / mTLS 至少一层在外层；`/media` 旁路只依赖签名。
- [ ] `features.admin=false`；Studio 保持默认关闭（需要时 `--enable-studio`，
      并确认外层有认证）。
- [ ] 限流开启（默认 600/分）；反代侧再加一层（Cloudflare Rate Limiting / Caddy
      `rate_limit`）。
- [ ] `mediaTtl` 与业务匹配（默认 1h）；`sessionTtl` 不超过 7 天。
- [ ] 发布前 `python backend/check_audio.py --fix`，只发布 `.exact.m4a` / MP4 / WAV。
- [ ] `data/progress.json` 有备份；不要手工编辑、不要提交。
- [ ] 反代日志脱敏：不要把 `?token=` 原样留存（或用 `POST /auth/login`）。
- [ ] 家庭 NAS 关闭 mDNS 广播（`--no-mdns`）时仍能正常解析公网域名。
- [ ] `publicBaseUrl` 必填：公网模式下 CSRF 的「同源」以它为准，
      空着会退回信任 `Host` / `X-Forwarded-Host`（反代透传时可被伪造）。
- [ ] 反代转发 `X-Forwarded-For` 时用 `header_up … {remote_host}` **覆盖**客户端的值；
      Hub 取最后一跳作为客户端 IP（限流分桶依据）。
- [ ] 公网模式下用链接「添加课程」时，`127.0.0.1` / `localhost` / `169.254.169.254`
      等地址会被拒绝（SSRF 防护）；局域网媒体服务器（192.168/10/172.16）不受影响。

## 6. 验证与排障

一键回归（全部只依赖标准库 / ffmpeg / 本机 Chrome）：

```bash
python scripts/public-proxy-smoke.py     # 真 Hub + 反代：401/403/206/304/429/非法 Origin
python scripts/media-cdn-smoke.py        # 假 S3 + 模拟 CDN + 真 Hub：上传、键/URL 一致、
                                         # Range/HEAD/ETag/CORS、Chrome 播放与拖动、签名拒绝
python scripts/publish-media.py --verify http://127.0.0.1:31366 --token "$TOKEN"
                                         # 对真实桶：逐个 HEAD 核对 course.json 的媒体地址
# → 证据分别写入 docs/deployment/public-mode-smoke.md 与 media-cdn-smoke.md
```

手工抽查：

```bash
curl -i https://learn.example.com/api/v1/health            # 200，access.mode=public
curl -i https://learn.example.com/api/v1/library           # 401
curl -i "https://learn.example.com/auth?token=$TOKEN"      # 302 + Set-Cookie
curl -i -H "X-Lingua-Token: $TOKEN" \
     https://learn.example.com/api/v1/library              # 200
curl -i -H "Range: bytes=0-1023" "<课程包里的签名媒体 URL>"   # 206
```

| 现象 | 原因与处理 |
|---|---|
| 401 循环 / 登录后又 401 | 反代没传 `Host` 或 `X-Forwarded-Proto`；Cookie 的 `Secure` 与 `http://` 不匹配。检查 `trustProxy` 与 `publicBaseUrl` |
| 403「来源不被允许」 | 写请求 `Origin` 与 `publicBaseUrl` 不同源；反代改写了 `Origin`/`Host` |
| 403「媒体签名已过期」 | `mediaTtl` 太短或页面缓存了旧课程包；刷新页面重新取 `course.json`，或调大 `mediaTtl` |
| 404 `/studio/` | 公网模式默认关闭，属于预期；确需使用加 `--enable-studio` |
| 429 | 命中令牌桶；看 `Retry-After`，或调大 `rateLimit/rateBurst` |
| `<audio>` 跨域报 CORS | `mediaPublicBaseUrl` 指向的 CDN 没放行 `Range` 或没暴露 `Content-Range`（见 4.3.3） |
| 课程包媒体地址是 127.0.0.1 | 没配 `publicBaseUrl`，且反代没传 `X-Forwarded-Host` |
| CDN 上 403/404 但桶里有文件 | 对象键与 URL 路径不一致：键必须是 URL 路径去掉开头的 `/`；用 `--verify` 定位 |
| CDN 上 200 但 `<video>` 拖不动 | 缺 `Accept-Ranges`/`206` 或反代把 `Range` 吃掉了（见 4.3.3） |
| 播放器报 CORS 但 `curl` 正常 | 桶的 CORS 没配 `ExposeHeaders`，`Content-Range`/`ETag` 读不到 |
| `publish-media.py` 报 403 | 密钥没写权限、桶名/区域不匹配；R2 的桶必须属于该 Access Key |

## 7. 已知限制

- **Android 客户端 v0.1/v0.2 不带令牌设置**：公网访问目前以网页端为主。
  Android 走 Cloudflare Access 服务令牌（`cloudflared access`）或等后续版本支持
  `X-Lingua-Token`。局域网模式完全不受影响。
- 公网模式下 `/api/v1/paths` 等管理向接口仍保持可用（有登录态才可访问），
  它们会返回服务器本地路径；如不需要，用外层 Access 只放行网页端路径。
- 没有内置多用户与权限模型：一个令牌 = 一个家。要分权限请用 Access 的多策略。
- 上传脚本用单次 PUT 直传，单文件上限 5 GiB；更大的课件需要先切片（HLS）或
  改用 multipart。上传是「重跑安全」的，但删除已下架课程的旧对象需要手工处理
  （对象存储生命周期规则更合适）。
