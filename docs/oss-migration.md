# 课程资源 OSS 存储改造（Release + Catalog 指针）

日期：2026-12-17

## 目标与约束

- 课程资源（原文、音频、字幕、课程 JSON、封面）存 S3 兼容对象存储（实测 RustFS）。
- **OSS 只是可插拔存储抽象**：没配 OSS 时本地磁盘照常工作；有 OSS 时发布产物直接
  放到 OSS，消费端（网页/App）直连 OSS，资源字节不经过 Hub。
- **生产端与消费端解耦**：Hub 负责生产（导入/转码/ASR/发布）与元数据同步（学习进度、
  计划、身份），前端学习逻辑只依赖「catalog 指针 + OSS 上的 entry/units/assets」。
- 默认 `releaseRetention = 1`（只保留最新 release），不保留历史版本媒体；不开启
  bucket Versioning（避免删除只留 delete marker 占空间）。
- 进度一致性：学习进度按稳定的 `seriesId|unitId` 存储，永不依赖 releaseId/资源 URL；
  课程更新后进度不丢。

## 实测对象存储能力（RustFS，S3 兼容；凭据仅存本地 .env，不入库）

| 能力 | 结论 |
|---|---|
| S3 SigV4 认证 | 通过，region `us-east-1`，服务端标识 `rustfs` |
| 创建/删除 bucket、Put/Get/Delete/Head | 通过 |
| ListObjectsV2 | 通过 |
| Multipart 上传（≥8 MiB 自动分片） | 通过 |
| 预签名 URL（Presigned GET） | 通过（旧接口兼容用） |
| Bucket Versioning（PUT/GET） | 通过（新架构默认 Suspended） |
| Bucket CORS（PUT/GET `?cors`） | 通过（浏览器直连 OSS 取字幕/原文） |
| Bucket Policy（PUT/GET `?policy`） | 通过（发布产物匿名只读，sources/写仍私有） |
| CopyObject 服务端复制（`x-amz-copy-source`） | 通过（旧 flat 布局迁移免重传） |

签名要点：path-style 寻址 `/<bucket>/<key>`；query 值按 RFC3986 编码；所有
`x-amz-*` 自定义头（如 `x-amz-copy-source`）必须参与签名。

## OSS 目录结构

```
catalog.json                                    # 后端指针目录（seriesId → 最新 release）
courses/<sid>/
  releases/<releaseId>/
    entry.json                                  # 入口 JSON：系列元信息 + 单元摘要 + 单元入口绝对 URL
    units/<unitId>.json                         # 单期详情（资源指向 assets 绝对 URL）
    release.json                                # 清单：assetKeys / sourceKeys / fingerprint / unitIds
  assets/<sha><ext>                             # 内容寻址共享资源（最终媒体/字幕/原文 JSON/封面）
  sources/<sha><ext>                            # 当前原始源音频（匿名不可读；只给重处理/重跑 ASR 用）
tmp/<jobId>/...                                 # 生成中间产物（如需落 OSS）→ 生命周期过期；不进 release
```

- 内容寻址去重：同一音频/字幕跨 release 复用同一 `assets/<sha>` 对象；课程只改原文时
  不会重复存音频。
- 发布顺序：上传 assets/sources → 写 units JSON → 写 `release.json` → 最后写
  `entry.json` → 原子更新 `catalog.json` 指针。中途失败没有指针引用，由 GC 清理。
- 暴露面：Bucket Policy 只允许匿名 `GET` `courses/*/releases/*` 和 `courses/*/assets/*`；
  写操作、`sources/*`、`catalog.json` 仍私有。CORS 默认允许 `*`（可配
  `oss.corsOrigins`）GET/HEAD，暴露 ETag/Content-Range/Content-Length/Accept-Ranges。

## 消费端流程（前端直连 OSS）

1. `GET /api/v1/catalog` 拿指针：`{revision, series:[{seriesId, releaseId, entryUrl, rev, ...}]}`。
2. 前端直接请求 OSS 上的 `entryUrl`（不可变、匿名可读、可长期缓存）。
3. entry.json 里 `units[].entry` 指向单期 JSON；打开某期时直取该 URL。
4. unit JSON 里音频 `audio[].url`、字幕 `file/lrc`、封面、`contentRef` 都是 OSS
   `assets/` 绝对 URL；前端直取，Hub 不中转字节、不内联原文。
5. 本地 IndexedDB 以 `releaseId`/单元 `rev`/asset URL 做缓存；catalog revision 或
   单元 rev 变化时才刷新，旧缓存失效。

历史遗留兼容：
- 旧 `/api/library`、`/api/series`、`/api/episode`、`/api/v1/course/<sid>.json` 仍可用
  （本地 `data/courses` 有数据时），旧客户端看到的是 Hub 返回的 OSS 预签名直链；
  `/library/<sid>/<rel>` 与签名 `/media/<sid>/<rel>` 在 OSS 模式 302 到 OSS。
- 旧的 flat 镜像同步（`coursesync.py`）保留但默认关闭：只有
  `oss.legacyMirror=true` 才启用；新架构以 release 发布为准。

## 进度一致性设计

- 进度文档（`data/progress.json`）键仍是 `seriesId|unitId`（历史 `cid|uid`），单元 id
  是逻辑身份：发布/更新不会改 unit id；显示顺序 `index` 与身份分离。
- `entry.json` 含 `rev`（内容指纹）与 `unitAliases`（旧 unitId → 新 unitId）；若课程
  重排/重录导致 id 变化，在后端 `progress.py` 读写两侧应用别名迁移（支持链式改名、
  旧设备继续上报旧 id 也会落到新 id；完成取并集、时长按设备取最大、位置按 posAt
  最新）。`catalog.json` 的 `unitAliases` 会累积历史映射；网页端 `importSeries` 也会
  同步本地优先键。
- 单元 `rev` 用 rewrite 前的原始内容算（`store.unit_rev`），不随资源 URL/releaseId 变化。

## 资源回收（GC）与本地清理

- 分类治理：
  - 发布必需（assets）→ 被存活 release 引用才保留；
  - 原始源（sources）→ 仅保留当前 release 引用的源；匿名不可读；
  - 中间产物 → 不上传（本地 `data/work` 即时清；若落 OSS 仅进 `tmp/` 并过期）。
- `releaseRetention` 默认 1；旧 release 目录与未被引用的 assets/sources 由 GC 删除
  （`delete_all_versions`，含历史版本）。GC 有宽限期 `gcGraceSeconds`（默认 24h），
  并保护发布时正在写入/尚未被引用的对象；保留集清单损坏时拒绝删除资产（安全优先）。
- 本地：`publish-release.py --prune-local` 清理 `media/subtitles/content` 里未被当前
  课程元数据引用的文件（旧替换媒体等）。

## 配置与凭据

- 凭据只从环境变量 / 仓库根 `.env` 读（已 gitignore；模板 `.env.example`）：
  `OSS_ENDPOINT / OSS_BUCKET / OSS_ACCESS_KEY_ID / OSS_SECRET_ACCESS_KEY /
  OSS_REGION / OSS_PREFIX / OSS_CACHE_DIR / OSS_VERSIONING / OSS_CORS_ORIGINS /
  OSS_PUBLIC_READ`（兼容 `S3_*`）。由 `backend/hub/dotenv.py` 在入口自动加载。
- `lingua.config.json` 的 `oss` 段（非敏感）：endpoint、bucket、region、prefix、
  versioning（默认 false）、releaseRetention（1）、releasePublicRead（true）、
  keepSources（true）、gcGraceSeconds（86400）、legacyMirror（false）、cacheDir、
  corsOrigins（`["*"]`）。
- `Config.store` 延迟构造后端：endpoint+bucket+AK+SK 齐全走 OSS，否则本地。

## 关键文件

| 文件 | 作用 |
|---|---|
| `backend/hub/storage.py` | Local/OSS 后端、SigV4、分片、CORS/Policy/Versioning、copy/delete_all_versions、public_url |
| `backend/hub/catalog.py` | `catalog.json` 目录指针读写（含 revision、public_payload） |
| `backend/hub/release.py` | release 构建/发布（幂等指纹、assets 去重、sources）、GC、inventory、旧 flat 清理、本地孤儿清理 |
| `backend/hub/progress.py` | 进度合并 + `unitAliases` 迁移（读写两侧） |
| `backend/hub/api_v1.py` | `/api/v1/catalog`、`/series/<sid>/release`、`/series/<sid>/releases`、`/catalog/gc`；扩展 `/publish` |
| `backend/hub/pack.py` / `api_legacy.py` / `site.py` / `access_api.py` | 旧接口兼容：OSS 模式下预签名直链/302 跳转 |
| `lingua-web/js/sync.js` / `core.js` | 网页端 catalog 模式：指针 → OSS entry/units 直取；local 模式保持旧接口 |
| `backend/publish-release.py` | 发布/GC/inventory/`--delete-flat`/`--prune-local` CLI |
| `backend/ensure-deps.py` / `deps.py` | 依赖获取：OSS 缓存 → 多源下载 → 回传 |
| `backend/migrate-to-oss.py` | 旧 flat 布局全量迁移工具（历史保留） |
| `backend/tests/test_release.py` 等 | 发布/GC/别名/存储/同步/依赖/直连单测 |

## 运维

- 发布：`python backend/publish-release.py --all`（或 `POST /api/v1/series/<sid>/release`；
  现有 `POST /api/v1/series/<sid>/publish` 在 OSS 模式下也会发布 release）。
- 存量迁移：`--all --delete-flat`（服务端 CopyObject 复用旧 flat 对象后删除旧键）。
- GC：`python backend/publish-release.py --gc` 或 `POST /api/v1/catalog/gc`。
- 查看占用：`--inventory` 或 `GET /api/v1/series/<sid>/releases`。
- 健康检查 `GET /api/v1/health` 的 `storage` 字段可看后端/cors/versioning 状态。
- 回滚：清掉 OSS 凭据即回到纯本地；OSS 上的 release 产物不影响。
