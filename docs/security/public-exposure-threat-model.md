# 公网暴露威胁模型与部署检查清单

> 适用版本：EarLoop Hub v0.3.1（`backend/run.py`，端口 31366）。
> 配套文档：[公网访问部署指南](../deployment/public-access.md)、
> [数据平面约定](../architecture/data-planes.md)。
> 本文只讨论「把 Hub 暴露到公网」这件事的安全边界，不含教材内容。

审计方法：读代码 + 起真 Hub 跑攻击用例（`backend/tests/test_security.py`
里的 `PublicExposureHardeningTest` 是可重复执行的那部分）。
文中每条风险都标了 P0/P1/P2：P0 = 公网下必须修，P1 = 该修，P2 = 可选/交给反代。

---

## 1. 威胁模型

### 1.1 适用范围

EarLoop 的定位是「自己 / 家人 / 朋友，小规模」的本地优先部署：
**一个令牌 = 一个家**，没有多用户、没有权限模型、没有账号体系。
因此本文不做「租户隔离」级别的设计，只保证三件事：

1. 没有令牌的人拿不到任何个人数据（进度、课程、媒体、管理台）；
2. 拿到令牌的人（家人/朋友）不能反过来把 Hub 变成攻击内网的跳板；
3. 令牌或签名 URL 泄漏后，损失可控、可撤销。

### 1.2 资产

| 资产 | 存放位置 | 泄漏后果 |
|---|---|---|
| 学习进度（最有价值） | `data/progress.json`（唯一合并权威） | 学习记录/计划/生词被读走，或被人恶意写坏 |
| 课程与媒体 | `data/courses/<sid>/`、`data/legacy*`、对象存储/CDN | 版权媒体被批量抓取；家庭隐私音频外泄 |
| 访问令牌 | `data/access-token.txt`（0600）、`--token`、`LINGUA_ACCESS_TOKEN` | 等于拿到上面两样的长期门票 |
| 会话 Cookie / 媒体签名 | 浏览器 Cookie、课程包里的 `?exp=&sig=` | 短期门票（默认 7 天 / 1 小时） |
| 管理台 `/admin/` | Hub 内置页面 + `jobs.json` | 可增删课程、触发抓取、读服务器本地路径 |
| 字幕工作台 `/studio/` | Hub 挂载的 lrc-studio | 可读写 `data/{work,courses,inbox}`、调用 AI Key、跑 ffmpeg |
| AI 配置（含 API Key） | `lrc-studio/ai_config.json` | 冒用付费额度 |

### 1.3 攻击面

| 入口 | 说明 | 谁能到 |
|---|---|---|
| 公网 HTTP 入口 | Cloudflare 隧道 / Caddy 反代后的 31366 | 全网（扫描器也会来） |
| 登录面 `/auth`、`/auth/login` | 令牌换签名 Cookie | 全网 |
| `/media/<sid>/…?exp=&sig=` | HMAC 签名媒体，**故意不带 Cookie** | 拿到 URL 的人（含 CDN、播放器、转发链接） |
| 上传接口 `/api/v1/upload`、`/studio-api/upload` | 落 `data/inbox` | 有令牌/登录态的人 |
| 导入接口 `/api/v1/import`、`/api/v1/import/langstu`、`/api/v1/ingest` | **服务端主动出站**（SSRF 面） | 有令牌的人 |
| 反代头 `X-Forwarded-Proto/Host/For` | 决定 Cookie 是否 Secure、CSRF 同源判定、限流分桶 | 反代之后的所有请求 |
| 隧道边界 | cloudflared / frpc 的凭据与入站端口 | 隧道凭据泄漏 = 直连 |
| 静态站 `/web/`、`/admin/`、`/studio/`、`/app/`、`/library/` | 文件映射 | 按门禁 |

### 1.4 现实攻击者

不假设有针对性的 APT，只考虑这四类：

1. **互联网扫描器**：找开放的 31366、找明显的 `/admin/`、找默认口令、找 `../`；
2. **拿到链接的人**：家人朋友转发的 `?token=` 链接、媒体签名 URL 被贴到群里；
3. **恶意链接**：把 Hub 当 SSRF 跳板去打 `127.0.0.1` / 云元数据 / 内网管理台；
4. **弱口令尝试**：`--token 123456` 这类自定令牌被字典撞开。

---

## 2. 逐项核查结果

结论先行：**令牌与签名体系设计是站得住的**（HMAC 派生、路径绑定、过期即失效、
换令牌全失效），真正的薄弱点集中在「服务端出站」「反代头信任」「响应头」
和「失败路径的细节」上。

### 2.1 令牌与 Cookie

| 检查项 | 实现 | 结论 |
|---|---|---|
| 令牌熵 | 公网模式缺令牌时自动 `secrets.token_urlsafe(32)`（256 bit），落盘 0600 | 合格 |
| 令牌来源优先级 | `--token` > `LINGUA_ACCESS_TOKEN` > `data/access-token.txt` | 合格；`--token` 会进进程列表，已加启动告警 |
| 弱令牌 | `validate_access()` 不检查长度 | **P2 已修**：`warnings()` 对 `<16` 字符的令牌告警 |
| 会话语义 | `v1.<b64(payload)>.<HMAC>`，payload 含 `exp`，密钥由令牌派生（`earloop-session-v1`） | 合格：Cookie 里没有明文令牌 |
| 会话过期 | 默认 7 天，`sessionTtl` 可调；`exp` 校验在签名校验之后 | 合格 |
| 轮换 | 换令牌 → 会话密钥与媒体密钥同时变化，旧 Cookie / 旧签名全部失效 | 合格（文档已写清） |
| SameSite | 会话 Cookie `Lax`；dev 模式旧 Cookie `Strict` | 合格（`Lax` + Origin 校验足以挡 CSRF） |
| Secure | `scheme == https` 时才加 | 合格，**但**依赖 `X-Forwarded-Proto`：`trustProxy=false` 时永远不加 |
| HttpOnly | 两种 Cookie 都是 HttpOnly | 合格 |
| 令牌进 URL | `/auth?token=` 换 Cookie 后 302 到干净地址；但 `/api/v1/*?token=` 仍被接受 | **P2**：已加 `Referrer-Policy: no-referrer` 兜底；仍建议改用 `POST /auth/login` 或头 |

### 2.2 媒体 HMAC 签名

签名消息是 `/media/<sid>/<rel>?exp=<ts>`，密钥 `HMAC(令牌, "earloop-media-v1")`。

| 攻击 | 实测结果 |
|---|---|
| 去掉 `sig` | 403 `媒体地址缺少签名` |
| 改 `sig` 任意一位 | 403 `媒体签名无效` |
| 保留签名换文件（`a.exact.m4a` → `b.exact.m4a`） | 403（路径已绑定） |
| 保留签名换 `sid` | 403 |
| 改 `exp` 调大 | 403 |
| 过期后再用（`mediaTtl=2s`） | 403 `媒体签名已过期` |
| 同一条 URL 重放 | 200，直到 `exp` 到期（**设计如此**：`<audio>` 无法带 Cookie） |

结论：签名覆盖「会话 + 相对路径 + 过期时间」，**不能**改路径、**不能**延期。
剩余风险是重放窗口（默认 3600s），属于 P2：

- 想更严可把 `mediaTtl` 调到 600~900；
- 单条 URL 泄漏只影响那一个文件、那一段时间，换令牌或等过期即可；
- 真需要「一次一签」就得引入 nonce 存储，对家庭场景不划算，**不做**。

### 2.3 Origin / CSRF

- 写请求（非 GET/HEAD/OPTIONS）走 `_same_origin()`：`Sec-Fetch-Site` 必须是
  `none`/`same-origin`，且 `Origin` 必须在允许集里；
- 无 `Origin`（curl / Android / 脚本）放行 —— 这是刻意的，非浏览器客户端本来
  就不受 CSRF 影响；
- CORS 不是通配：`Access-Control-Allow-Origin` 只在来源属于配置来源时回显。

**P1 已修**：原来「同源」的基准取自 `Host` / `X-Forwarded-Host`。带上
`trustProxy=true` 时，反代若把客户端自带的 `X-Forwarded-Host` 原样透传，
攻击者就能让「同源」等于自己的域名，从而 CSRF 成功。
现在只要配置了 `publicBaseUrl`（公网模式要求必填），同源判定就以配置值为准，
不再采信请求头。实测：伪造 `X-Forwarded-Host: evil.example` 的写请求从 200 变 403。

### 2.4 限流

| 检查项 | 结论 |
|---|---|
| 分桶键 | `客户端 IP + 令牌指纹`；未登录统一落到 `IP|anon` |
| 绕过（直接连） | `--bind 127.0.0.1` 时外部连不到，只能走反代 |
| 绕过（伪造 XFF） | **P1 已修**：原来取 `X-Forwarded-For` 第一个值，客户端自带 `XFF: 1.2.3.4` 就能自选身份；现在取**最后一个**（最近一跳代理追加的真实地址） |
| 内存增长 | `RateLimiter` 原本只在 `len >= 4096` 且空闲 >600s 时清理，桶数可被大量不同 IP 灌大。**P1 已修**：`MAX_BUCKETS=8192` 硬上限，满了淘汰最久未用的桶（不拒新客户端，避免自伤式 DoS） |
| 分布式 | 桶在进程内存里，重启清零；单进程部署下够用，**不做**跨进程共享 |
| 登录爆破 | 与其它请求共用全局限流（默认 600/分）；令牌 43 字符时不可行，弱令牌已由 2.1 告警兜住 |

### 2.5 上传与导入

| 检查项 | 结论 |
|---|---|
| 上传大小 | `MAX_BODY = 4 GiB`，超限在**读体之前**返回 400（P2 已修：同时关连接，避免残留体被当成下一个请求解析） |
| 文件名 | 取 `Path(name).name`，`../../evil.sh` 实测落成 `inbox/<uuid>/evil.sh`；`.`/`..` 退化（P2 已修：原来会退化成目录名导致 500，现统一成 `upload.bin`） |
| 文件类型 | 不限制（inbox 只给 Studio 用，公网下 Studio 默认关）→ P2，见 §5 |
| 课程包 zip | 解压前逐个条目做**路径判定**（P2 已修：原字符串前缀判定可被 `../<同前缀目录>` 绕过，现改 `Path.relative_to`）；解压总量上限 8 GiB |
| **SSRF** | **P0 已修**：URL 导入原本可以让 Hub 去请求任意地址 |

SSRF 证据（修前，真 Hub + 本地内网服务）：

```
POST /api/v1/ingest {"url": "http://localhost:PORT/api/internal.mp3"}  → 202
内网服务记录到：GET /api/internal.mp3
```

修后：`/api/v1/ingest`、`/api/v1/import/langstu` 在**建任务之前**就用
`backend/hub/netguard.py` 校验，内网服务一个包都收不到（回归测试
`test_url_import_cannot_reach_loopback` 断言 `hits == []`）。

策略细节：

- 只允许 `http`/`https`（`file:` / `gopher:` 直接 400）；
- 公网模式拒绝回环、`0.0.0.0`、链路本地、组播，以及 `169.254.169.254`、
  `fd00:ec2::254`、`localhost` / `*.localhost` / `metadata.*` 等元数据名；
- **放行** `10/8`、`172.16/12`、`192.168/16`：家庭 NAS / 局域网媒体服务器是最常见
  的合法来源，全封会打断正常用法；
- 重定向逐跳复查（`_GuardedRedirect`），堵住「公网 URL 302 到 127.0.0.1」；
- 也覆盖 yt-dlp 分支（它同样是出站请求）；
- 局域网模式（`profile=dev`）行为不变，避免影响本机调试。

残余风险（P2，见 §5）：DNS rebinding（先解析成公网 IP、真正连接时解析成内网 IP）
未防 —— 需要固定解析结果重写 Host 才能根治，对家庭场景不做。

### 2.6 Studio 开关

- 公网模式默认 `features.studio = false` → `/studio/`、`/studio-api/*` 一律 404
  （实测 `/studio/`、`/studio-api/env` 均 404）；
- 要开必须显式 `--enable-studio` 或 public profile 里 `features.studio=true`，
  且启动时会打印告警（P1 已加告警：Studio 没有独立账号体系）；
- 打开后 `/studio-api/media?p=` 仍受 `studio_roots` 限制（`work`/`courses`/`inbox`），
  实测 `/etc/passwd`、`../secret.txt` 均 403。

### 2.7 安全响应头

原来是**一个都没有**（全靠反代）。现在 Hub 自己补一层，反代没配也不会全裸：

| 头 | 值 | 范围 |
|---|---|---|
| `X-Content-Type-Options` | `nosniff` | 所有响应 |
| `Referrer-Policy` | `no-referrer` | 所有响应（`?token=` 泄漏的最后一道兜底） |
| `X-Frame-Options` | `SAMEORIGIN` | 所有响应 |
| `Cross-Origin-Opener-Policy` | `same-origin` | 所有响应 |
| `Content-Security-Policy` | 页面级：`default-src 'self'`、`script-src 'self'`、`style-src 'self' 'unsafe-inline'`、`img/media/connect` 放行 `http(s)`（CDN 海报与音频）、`object-src 'none'`、`base-uri 'self'`、`frame-ancestors 'self'` | HTML 文档 |
| `Content-Security-Policy` | 登录页专用：`default-src 'none'` + 内联脚本/样式 | `/auth` |

CSP 实测：`/web/`、`/admin/`、`/studio/` 在 headless Chrome 下零 CSP 违规，
ux-smoke 84/84 全绿（说明 PWA 的 SW / IndexedDB / blob 播放都没被挡）。
`HSTS` 故意**不**由 Hub 下发：TLS 在反代终止，HSTS 必须由反代发（见 §3）。

### 2.8 错误信息与目录遍历

| 攻击 | 修前 | 修后 |
|---|---|---|
| `/legacy/9/x`（索引越界） | 500 + `IndexError: list index out of range` | 404 `旧资源根不存在` |
| 任意未捕获异常 | 500 + `异常类型: 异常消息`（含本地路径） | 500 + `服务器内部错误，详情见 Hub 控制台日志`，堆栈只进日志 |
| `/web/../../data/access-token.txt` | 403 | 403（未变） |
| `/web/%2e%2e%2f%2e%2e%2f…` | 403 | 403（未变） |
| `/library/demo/../../data/secret.txt` | 403 | 403（未变） |
| `/media/demo/../../data/secret.txt` + 有效签名 | 403 | 403（未变） |
| `/studio-api/media?p=/etc/passwd` | 403 | 403（未变） |

目录遍历由 `transport.safe_join()`（`resolve()` + `relative_to()`）统一兜住，
`sid` 走 `safe_id()` 白名单化（`..` → `p`），没有发现可绕过点。

### 2.9 慢连接与并发

| 检查项 | 修前 | 修后 |
|---|---|---|
| 读请求超时 | `Handler.timeout = None`，40 条半开连接 → 40 个线程永久挂起 | `REQUEST_TIMEOUT = 30` |
| 并发上限 | 无（`ThreadingHTTPServer` 无上限） | `MAX_CONCURRENCY = 96`，超限直接 503 + `Retry-After` |
| 半开连接后能否服务 | 能（但线程在泄漏） | 能，且连接 30s 后被回收 |

这是公网暴露最容易被打的地方（**P1**）：一个 socket 打开不发 `\r\n\r\n`，
原来就能一直占着线程；几十个连接即可让家用机器内存见底。

---

## 2.10 实测汇总（真 Hub + 真攻击请求）

一次完整跑批：`--public`、`trustProxy=true`、`mediaTtl=2s`、临时数据目录，
52 条用例 **52 通过**。摘要（否则太多，只列关键项）：

| 组 | 用例 | 结果 |
|---|---|---|
| 鉴权 | 无凭证 / 错误 query token / 错误头 token | 401 |
| 鉴权 | 篡改会话 `exp`、别的令牌签发、过期会话 | 401 |
| 开关 | 公网下 `/admin/`、`/studio/`、`/studio-api/env` | 404 |
| 媒体 | 合法签名、Range | 200 / 206 |
| 媒体 | 无签名 / 改签 / 换文件 / 换 sid / 改 exp / 过期 | 403 |
| 媒体 | 签名有效的 `../` 穿越（含 URL 编码） | 403 且未泄漏 |
| 静态 | `/web/`、`/library/` 各种 `../` 与 `%2e%2e%2f` | 403 |
| 静态 | `/legacy/0/../../data/secret.txt` | 404（原为 500） |
| CSRF | 恶意 Origin、`Sec-Fetch-Site: cross-site` | 403 |
| CSRF | 无 Origin 的脚本写请求 | 200（预期放行） |
| CSRF | evil Origin 预检不带 `Allow-Origin` | 204 |
| 上传 | 声明 5 GB 的请求体 | 400 |
| 上传 | `X-File-Name: ../../evil.sh` | 201，落 `inbox/<uuid>/evil.sh` |
| 上传 | 无 token | 401 |
| **SSRF** | `127.0.0.1` / `localhost` / `169.254.169.254` | 400，内网服务 **0 次**请求 |
| 限流 | 串行 8 次（限 2/分） | `200,200,429×6` |
| 限流 | 并发 30 次 | 全部 429 |
| 限流 | 伪造 `X-Forwarded-For`（trustProxy=false） | 429（不读头） |
| 限流 | 链式 `XFF: 10.9.9.x, 203.0.113.7` | 只按 `203.0.113.7` 分桶，第 3 次起 429 |
| Cookie | 经 `X-Forwarded-Proto: https` 换 Cookie | 带 `Secure` |
| 泄露 | 越界 legacy 索引 | 404，无异常类型 |
| 头 | `/web/`、`/api/v1/health` | 四项安全头齐全 |

另外两项单独用阻塞探测确认（不在 52 条里）：

- **慢连接**：修前 40 条「只发请求行不发空行」的连接 → 服务端 40 个线程永久挂起
  （`Handler.timeout = None`）；修后 `timeout=30`，连接与线程 30s 内回收。
- **超大请求体**：修前 400 之后仍复用连接（声明 5 GB 的体没被读，残留字节会被
  当成下一个请求解析）；修后直接关连接。

---

## 3. 哪些风险由反代承担


Hub 只管「应用层」，下面这些**必须**由 Cloudflare / Caddy / frp 负责，
Hub 不做也不该做（做了会和反代打架）：

| 风险 | 承担方 | 具体做法 |
|---|---|---|
| TLS 证书与握手 | 反代 | Cloudflare 自动证书，或 Caddy 自动 ACME |
| HSTS | 反代 | `Strict-Transport-Security "max-age=31536000; includeSubDomains"` |
| 入站端口暴露 | 防火墙 / 隧道 | 只开 443；31366 **只绑 127.0.0.1** |
| DDoS / 大流量 | Cloudflare | 托管规则 + Rate Limiting |
| 身份认证（第二层） | Cloudflare Access / Caddy basicauth | 见 §4 |
| IP 级限流（早于应用层） | Cloudflare / Caddy | 应用层令牌桶是「最后一道」，不是第一道 |
| 访问日志脱敏 | 反代 | 别把 `?token=` 原样留存 |
| 恶意路径/注入 scanner 拦截 | Cloudflare WAF | 可选项，家庭场景意义有限 |

**边界原则**：反代可以「更严」，但不能「更松」。
Hub 的令牌与签名媒体是**兜底层**：即使有人绕过 Access 直连隧道，
没有令牌也拿不到数据，没有签名也拿不到媒体。

反之，Hub 不替反代做三件事：不断言 `https`（不猜协议）、不发 HSTS、
不做 IP 黑名单（它看到的 IP 可能就是反代的地址）。

---

## 4. 部署检查清单

### 4.1 启动前

- [ ] `profile=public`（或 `--public`），且 `publicBaseUrl` 是 **https** 正式域名。
      **必须填**：CSRF 同源判定与媒体地址都以它为准，空着会退回「信任请求头」。
- [ ] `--bind 127.0.0.1`，公网入口只有隧道/反代；`nmap` 自查 31366 不可达。
- [ ] 令牌 ≥ 32 位随机值（默认自动生成），`data/access-token.txt` 权限 0600，
      未进 git：`git check-ignore data/access-token.txt`。
- [ ] 令牌**不要**写在 `--token` 里（会进 `ps` 与 shell 历史），用令牌文件或
      环境变量；启动日志里的「小令牌 / --token」告警要当真。
- [ ] `features.admin=false`；`features.studio=false`（除非确实需要）。
- [ ] `access.mediaTtl` 600~3600；`access.sessionTtl` ≤ 604800。
- [ ] `access.rateLimit > 0`（公网模式默认 600/分，桶 120）。
- [ ] `trustProxy=true` **仅当**前面真有反代；反代要用 `header_up
      X-Forwarded-For {remote_host}` 覆盖而不是追加（追加也能用，Hub 取最后一跳）。
- [ ] `python backend/check_audio.py` 复核媒体；`*.mp3` 不外发。

### 4.2 反代侧（二选一）

**Cloudflare 命名隧道 + Access（推荐）**

- 应用：`learn.example.com`，策略 `Allow` + `Emails`（自己/家人）；
- 给媒体加 `Bypass`：路径 `media`（`<audio>` 带不了 Access Cookie，靠 HMAC 签名）；
- 关掉 `Always Use HTTPS` 之外的缓存改写；日志别留 `?token=`。

**VPS + Caddy + frp**

```caddyfile
learn.example.com {
  encode zstd gzip
  header {
    Strict-Transport-Security "max-age=31536000; includeSubDomains"
    X-Content-Type-Options nosniff
    Referrer-Policy no-referrer
  }
  # basicauth { earloop <bcrypt> }   # 没有 Access 时至少这一层
  reverse_proxy 127.0.0.1:31366 {
    header_up X-Forwarded-Proto https
    header_up X-Forwarded-Host {host}
    header_up X-Forwarded-For {remote_host}   # 覆盖，别透传客户端的值
    flush_interval -1
  }
}
```

### 4.3 令牌轮换与应急

```bash
# 1) 立刻让所有会话与媒体签名失效（旧 Cookie、旧签名 URL 全部作废）
rm data/access-token.txt && python backend/run.py --public ...   # 自动生成新令牌
# 2) 把新令牌发给家人：https://learn.example.com/auth?token=<新令牌>
# 3) 怀疑链接外泄但不想全员重登：把 mediaTtl 调到 600，等一小时自然过期
```

建议节奏：**每季度或每次有人离开后轮换一次**；令牌只发给需要的人，
不要贴到群公告，不要写进 README。

### 4.4 备份

- `data/progress.json`：唯一合并权威，**先备份再升级**（`cp -p` 或 `rsync`）。
  备份文件不要放进仓库，也不要放进 `data/` 之外的公开目录。
- `data/courses/`：体积大，用快照/Borg/restic 按周备份；媒体可重建，
  但重抓要花流量。
- `data/access-token.txt`、`lrc-studio/ai_config.json`：**不要**放进备份的
  共享位置（或加密后再说）。
- 恢复演练：把 `progress.json` 拷回、起 Hub、在手机上确认进度还在。

### 4.5 日志与巡检

- Hub 控制台日志：`[hub] "<method> <path> HTTP/1.1" <status>`。
  异常 5xx 会打印完整堆栈（响应体里不再有细节）。
- 值得盯的信号：
  - 大量 `401`（有人在猜令牌）→ 看反代日志的来源 IP；
  - 大量 `403 来源不被允许`（CSRF 尝试，或反代把 Origin 改坏了）；
  - 大量 `429`（限流生效，也可能是扫描）；
  - 大量 `403 媒体签名`（有人在改签名参数）。
- 反代侧再看 4xx/5xx 比例与流量突增；这是 Hub 看不到的那一半。

---

## 5. 未修 / 待产品决策（交给团队助理）

以下都不是「随手能改」的问题，要么涉及行为变化，要么需要产品取舍：

1. **`/api/v1/paths` 返回服务器本地绝对路径**。
   公网模式下需要登录态才能访问，但一旦转出去就泄漏目录结构（含用户名）。
   选项：公网模式下只返回相对路径 / 直接 404 / 保持现状。**建议**：公网模式返回相对路径。
2. **令牌进 URL 仍被接受**（`/api/v1/library?token=…`）。
   已用 `Referrer-Policy: no-referrer` 缓解，但反代访问日志仍会记录。
   选项：只在 `/auth` 接受 query token，API 只认头/Cookie（会让部分脚本与旧客户端失效）。
3. **上传不限类型、不限配额**。inbox 里的任意文件不会直接被 Web 暴露
   （公网下 Studio 关闭），但可以撑爆磁盘。选项：扩展名白名单 + 单用户配额。
4. **zip 解压上限 8 GiB、不校验压缩比**，理论上可以做解压炸弹。
   选项：按「解压后/压缩后」比值拦截，或降到 2 GiB。
5. **DNS rebinding**：`netguard` 在请求前解析并判定，真正连接时可能被重新解析到内网。
   选项：固定解析结果后直连（需改写 Host 与 TLS SNI，复杂度高）。
6. **Studio 没有独立账号体系**，`ai_config` 会把 API Key 明文回给前端。
   公网默认关闭，开了就等于把「能读写 data/ + 调 AI」的能力给了登录者。
   选项：公网模式下 Studio 强制要求第二次口令，或只做本地。
7. **限流是单进程内存桶**，重启清零、不能横向扩展。当前部署形态下够用。

---

## 6. 回归方式

```bash
# 后端（含本次新增的 12 条公网暴露用例）
python -m unittest discover -s backend/tests -t .

# 只跑安全相关
python -m unittest backend.tests.test_security -v

# 网页 / 字幕台 / 体验回归
node --test "lingua-web/tests/*.test.js"
(cd lrc-studio && python -m unittest discover -s tests)
python scripts/ux-smoke.py --port 31377

# 公网拓扑端到端（真 Hub + 本地反代：401/403/206/304/429/非法 Origin）
python scripts/public-proxy-smoke.py
```

`PublicExposureHardeningTest` 覆盖：URL 导入打不到回环/元数据、协议白名单、
重定向复查、安全响应头与 CSP、`X-Forwarded-For` 取最近一跳、限流桶上限、
`publicBaseUrl` 锚定同源、500 不回内部细节、超大请求体立即 400 且关连接、
zip 越界拒绝。
