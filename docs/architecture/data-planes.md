# Lingua 数据平面契约

> 状态：设计已确认（2026-12-04）。本文只描述产品结构，不涉及任何具体内容。

## 1. 三个平面

| 平面 | 内容 | 权威 | 位置 | 可变性 |
|---|---|---|---|---|
| 资源面 | 音频、视频、字幕、教材、封面 | 发布者 | `resourceBase` 指向的公开静态站，或 OSS 上的不可变 Release | 不可变（按版本） |
| 个人面 | 进度、生词、笔记、收藏、播单、设置 | 用户自己 | `personalBase` 指向的 NAS 上的 Lingua Hub | 高频可变，LWW + 墓碑 |
| 设备面 | 离线副本、待同步队列、设备 ID | 设备 | 手机 / 浏览器本地存储 | 可丢弃，可重建 |

说明：`personalBase` 就是现有 `backend/run.py` 提供的 Hub（默认 31366），不是新服务。
把 Hub 部署到 NAS 后，程序、端口、API 均不变。

资源面两种落地方式：

- **local**：资源在 Hub 本地 `data/courses/`，客户端经 `/api/v1/library` 与 `/library/` 读取，
  媒体经 `seekfix.apply` 改写为 `.exact.m4a`。
- **oss（v0.3.3 后）**：课程资源发布成不可变 Release，Hub 只保存一个 catalog 指针
  （`/api/v1/catalog`），指针里给出 `entry.json` / `units` / `assets` 的直连地址；客户端
  直连 OSS 取资源，不经 Hub 中转。Hub 在 `local` 模式下行为完全不变，凭据缺失自动回退本地。
  详见 `docs/oss-migration.md`。

OSS 模式下 Hub 仍负责个人面（进度 / 计划 / 身份），资源面才交给 OSS。

## 2. 三个地址

| 名称 | 用途 | 断网时 |
|---|---|---|
| `resourceBase` | 读课程、字幕、媒体 | 命中本地缓存则可学，否则不可读 |
| `personalBase` | 上传/合并个人数据 | 不可达，变更进本地队列 |
| `localCache` | 本地镜像 + 待同步队列 | 始终可读可写 |

客户端行为：
1. 学习页优先读 `localCache`，miss 时走 `resourceBase`。
2. 个人数据永远先写本地，再尝试推送到 `personalBase`。
3. 连不上 `personalBase` 时显示“待同步 N 项”，不阻塞学习。
4. 回网后按 `progress.py` 的设备分片 / LWW / 墓碑合并，不覆盖其它设备贡献。

## 3. 部署 profile

配置文件：`lingua.config.json`（仓库根，纯文本，无内容）。

- `dev`（默认）：资源与个人都在局域网；管理台、编辑器、计划、播单全开。
- `public`：资源走公开静态站；个人仍在局域网 Hub；可关闭管理台与编辑器。

覆盖顺序：函数参数 → 环境变量 `LINGUA_CONFIG` / `LINGUA_PROFILE` → 配置文件 → 内置默认值。

## 4. 边界规则

- 资源面上不放任何用户个人数据（进度、笔记、生词）。
- 个人面上不放任何媒体文件；只存对资源的稳定引用。
- 稳定引用由 `namespace + 资源 id + 单元 id` 构成，绝不用文件路径或 URL 当身份。
- 资源发布到公网前必须通过音频精度校验：只发布 `.exact.m4a` / MP4 / WAV，不发布裸 MP3。
- 产品与内容无关：仓库不内置、不分发、不推荐任何教材。

## 5. 公网访问模式（v0.2.0）

公网模式不改变三平面的归属，只是给「个人面」加一层访问控制：

| 项目 | 约定 |
|---|---|
| 入口 | 反代/隧道终止 TLS，Hub 仍只监听 `127.0.0.1:31366` |
| 身份 | 全局访问令牌 → 签名 Cookie（`lingua_session`，带 `exp`） |
| 媒体 | `/media/<sid>/<rel>?exp=&sig=`，HMAC 绑定路径与过期时间 |
| 写入 | 带 `Origin` 的写请求必须与 `publicBaseUrl` 同源 |
| 限流 | 按「客户端 IP + 令牌」令牌桶，超限 429 + `Retry-After` |
| Studio | 公网默认关闭，`--enable-studio` 才开放 |
| 权威 | `progress.json` 仍是唯一合并权威，公网模式不引入第二份数据 |

媒体地址默认与 `publicBaseUrl` 同源；把 `mediaPublicBaseUrl` 指向 CDN/对象存储时，
路径与签名参数保持不变，由 CDN 回源到 Hub 继续校验签名。资源面依旧不可变，
所以签名 URL 可以配长缓存（`immutable`），过期后重新拉课程包即可。
详见 `docs/deployment/public-access.md`。

## 6. 进度位置字段（v0.2.1 起强制）

`POST /api/v1/progress` 的 `doc.units["<courseId>|<unitId>"]` 与 `doc.last`
都必须用同一组字段描述「停在哪里」：

| 字段 | 含义 | 必填 |
|---|---|---|
| `seg` | 字幕句索引，0 起 | 是 |
| `posMs` | 该课播放位置的毫秒数 | 新客户端必填；缺省 = 未知 |
| `posAt` | 写这个位置的时间（epoch ms），LWW 依据 | 是 |

合并规则（`backend/hub/progress.py::merge`）：

- 位置组按 `posAt` 最新者胜，`posMs` 与 `seg` 一起搬运，不会只更新其中一个；
- **`posMs` 缺失不等于 0**：旧客户端（Android ≤ v0.2.0）只发 `seg + posAt`，
  服务端保留已存的 `posMs`，只推进 `seg` / `posAt`；
- 显式 `posMs: 0` 表示「从头重听 / 播完归零」，会正常覆盖；
- 换课（`unitId` 变化）时旧的 `posMs` 不得跟随，`last.posMs` 归零。

两端读取时不能只看 `doc.last`：网页把位置主要写在 `units` 里，手机取
`units` 与 `last` 中 `posAt` 最新的一条作为续播锚点。
回归测试：`backend/tests/test_progress.py`（`UnitProgressTest` / `LastPositionTest`）、
`lingua-web/tests/sync.test.js`、`lingua-android/app/src/test/.../ProgressSyncTest.kt`。
