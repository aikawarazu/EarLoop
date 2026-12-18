# ASR 独立服务设计（只设计，不实现）

> 状态：设计稿，2026-12-16，基线 `main@6eb6662`（v0.3.1）。
> 本文只定义目标、边界、接口、数据与验收口径，不包含任何功能实现。
> 现有 Hub、Studio、网页端与 Android 的契约保持不变；ASR 服务是新增的独立进程，不是第四端。
> 当前 `main` 已推进到 `3d4ab4a`，但仍未实现独立 ASR 服务；本设计未作废。OSS 依赖自动获取
> （`backend/hub/deps.py`，缓存 ffmpeg / Whisper / FunASR 模型）是 Hub 侧独立能力，不是本文的服务。

## 0. 结论摘要

- 把「音频 → 逐句文本 + 时间戳」这段高算力识别从 Hub 进程里拆出去，独立部署在 `8791` 端口，Hub 保持轻量。
- 服务只做识别与识别历史，不做课程包、不做进度、不做教材生成、不写 `progress.json`。
- 只支持 `large-v3` + CPU `int8`（约 1.5 GB），启动预热常驻内存；模型放本机磁盘，不从 NAS mmap。
- 单 worker 串行、chunk 级断点续跑、可取消、可重跑、有超时；识别失败不阻断课程可用，只降级为「无逐句字幕」。
- 存储用 SQLite 三张主表（`jobs` / `segments` / `assets`），识别文本永久保存；音频默认识别成功即删，保留时长可配。
- 对外提供识别接口、状态/逐句结果接口、能力探测、历史列表/详情/删除/重跑，以及一个零构建的管理台「识别记录」页。
- 复用 `lrc-studio` 的 Whisper 引擎思路（16 kHz 单声道 WAV、faster-whisper、词级时间戳、碎片修复、能量谷对齐），不搬 `courseforge` 的 CLI。

## 1. 目标与非目标

### 1.1 目标

1. **算力隔离**：Hub 只做课程分发、进度合并与轻量编排；Whisper 识别在独立进程/独立机器上运行，Hub 重启不打断识别，识别失败也不拖垮 Hub。
2. **可复用**：同一套识别接口同时服务 Hub 管理台、Hub 挂载的 Studio、独立 Studio，以及将来的离线批处理；不再让每个入口各自加载一份模型。
3. **可追溯**：每次识别都有历史记录、参数快照、逐句结果与状态变化；支持按时间/来源/引擎/状态查询。
4. **可恢复**：长音频按 chunk 推进，进程重启、手动取消或单 chunk 失败后可以从断点继续，不重复识别已完成部分。
5. **可降级**：ASR 不可用时课程仍然可导入、可播放；只是没有逐句字幕，并明确提示用户上传字幕或稍后重试。
6. **单用户内网可维护**：零前端构建、尽量少依赖、一个进程、一个端口、一套 SQLite 文件；不引入账号体系、队列中间件或容器编排。

### 1.2 非目标

- 不做多租户、注册登录、配额计费；一个部署就是一个人的识别服务。
- 不做 GPU 调度、分布式 worker、任务优先级抢占；单机单 worker 足够。
- 不做话者分离（diarization）。`docs/engineering-notes/asr-boundaries-and-playback/2026-12-02-u061-asr-boundaries-and-playback.md` 已实测 FunASR 话者分离在英文课上不稳定，暂不进入生产。
- 不做翻译、生词、语法、题目等教材生成；这些仍由 Hub 的 `pipeline` + `ai_ops` 负责。
- 不做课程包组装、媒体发布、`.exact.m4a` 生成；这些仍属于 Hub/`seekfix`。
- 不替代 `lrc-studio` 的编辑器，也不替代 `courseforge` 的下载/打包 CLI。
- 不做公网暴露；管理台与识别接口默认只在内网/回环可用。

### 1.3 与现有 Whisper 引擎、`courseforge align` 的关系

现状中有两套「音频 → 句级时间戳」的实现，算法同源但用途不同：

| 位置 | 角色 | 现状 | 与新服务的关系 |
|---|---|---|---|
| `lrc-studio/lrcstudio/engine/align.py` | 生产识别引擎 | `align_whisper()` 用 faster-whisper CPU `int8`；`to_wav()` 统一 16 kHz 单声道；`repair_whisper_segments()` 做词级修句；`snap_sentence_boundaries()` 做能量谷对齐；模型缓存由 `engine/env.py` 管理 | **复用引擎思路与后处理规则**；新服务把同一段「音频 → 句级结果」抽成独立进程内的纯函数，输出统一 JSON |
| `lrc-studio/lrcstudio/service/session.py` | Studio 会话壳 | `StudioSession.align()` 用 `_align_lock` 串行化；Hub 通过 `HubStudioSession` 挂载 | 新服务替代「Hub 进程内加载模型」这一层；Studio 可选择远程服务或本地引擎 |
| `lingua-android/tools/courseforge/forge.py` | 离线打包 CLI | `align_whisper/funasr/vad/srt` + 下载 + LRC + 课程包 + zip，一条龙同步阻塞 | **只借鉴算法**（16 kHz WAV、faster-whisper 参数、LRC 行结构），**不搬 CLI 的下载/打包/argparse** |

边界一句话：**ASR 服务只产出 `segments`；谁调用、怎么存字幕、怎么组课程，仍由调用方决定。**

| 能力 | 归属 |
|---|---|
| 音视频探测、转 16 kHz 单声道 WAV | ASR 服务（内部临时文件） |
| Whisper 识别、词级时间戳、修句、能量对齐 | ASR 服务 |
| 逐句文本 + 起止毫秒 + 可选词级时间 | ASR 服务输出 |
| 字幕版本、LRC 落盘、教材停用/重生成 | Hub 的 `store.save_subtitle_rows()` / `pipeline` |
| 课程包 schema、`course.json`、`index.json` | Hub |
| 学习进度、`progress.json` | Hub |
| `.exact.m4a` 音频精度 | Hub 的 `seekfix` |
| 下载视频/链接、打包 zip | Hub 的 `ingest` 或 `courseforge` CLI |

## 2. 部署拓扑

### 2.1 角色分离

```
                    ┌──────────────────────────────┐
   浏览器 / Android  │  Hub（轻） 127.0.0.1:31366     │
        │           │  课程库 / 进度 / 管理台 / 任务  │
        └──────────▶│  /studio/ 挂载 Studio          │
                    └──────────┬───────────────────┘
                               │ HTTP + Bearer
                               │ 提交任务 / 轮询状态 / 取 segments
                    ┌──────────▼───────────────────┐
                    │  ASR（重） 127.0.0.1:8791      │
                    │  单 worker / SQLite / 模型常驻  │
                    └──────────┬───────────────────┘
                               │ 可选备份
                    ┌──────────▼───────────────────┐
                    │  NAS（可选）                    │
                    │  history 备份 / 旧任务归档      │
                    │  不放模型，不 mmap             │
                    └──────────────────────────────┘
```

- **Hub 轻**：继续用 Python 标准库 `ThreadingHTTPServer`，不加载 Whisper 模型；任务中心仍以「单元」为粒度展示。
- **ASR 重**：独立进程，加载 `large-v3` int8，单 worker；崩溃或升级不影响 Hub。
- **NAS 可选**：只用于历史备份、旧音频归档或对象存储；模型与临时 chunk 必须在本地磁盘。
- **Studio**：Hub 挂载的 `/studio/` 仍由 Hub 提供 HTTP 壳；独立 Studio（`8790`）也可直接调用 ASR 服务。

### 2.2 端口约定

| 端口 | 服务 | 说明 |
|---:|---|---|
| `31366` | EarLoop Hub | 固定端口；公网模式只监听回环，由反代对外 |
| `8790` | 独立 LRC Studio | 默认仅本机，可选用 |
| `8791` | **ASR 服务（新增）** | 默认仅本机；内网复用再显式 `--bind 0.0.0.0` + Bearer |
| `31377` | `ux-smoke.py` 临时 Hub | 测试专用，不参与生产 |
| `8080` | 禁止 | 项目内不得使用 |

### 2.3 硬件与磁盘预算

目标机器：Intel i7-12700，无 GPU，单用户内网。

| 项 | 建议 | 说明 |
|---|---|---|
| CPU 线程 | `cpuThreads=8`（可配 4–10） | 12 核 20 线程，留出余量给 Hub、SQLite 与系统 |
| 内存 | 至少 8 GB 空闲 | 模型 int8 约 1.5 GB，运行时另需 1–2 GB |
| 模型盘 | 本地 SSD，预留 ≥ 3 GB | 模型约 1.5 GB，下载临时目录与旧版本回滚 |
| 工作盘 | 本地磁盘，预留 ≥ 20 GB | 音频资产、16 kHz WAV 临时文件、SQLite、日志 |
| NAS | 可选 | 不挂模型；不做 mmap；只做备份/归档 |

服务不承诺固定吞吐；验收以「单 worker 串行、chunk 断点、可取消」为准，不以某个 RTF 数字作为合同。

### 2.4 部署形态

- 同机双进程：Hub `31366` + ASR `8791`，最常见；ASR 用独立 venv 安装 `faster-whisper`，Hub 不装。
- 小主机分离：ASR 跑在另一台有 CPU 的机器，Hub 通过内网地址调用；必须开 Bearer，建议只放行 Hub 的源地址。
- 不建议把 ASR 直接映射到公网；如确需远程，放在反代/Access 后面，并且只暴露 `/v1` 与 `/admin/`，不要暴露模型目录。

## 3. 接口设计

### 3.1 通用约定

| 项 | 约定 |
|---|---|
| Base URL | `http://<asr-host>:8791/v1` |
| 编码 | JSON UTF-8；时间字段一律 **epoch 毫秒整数**（`createdAt`、`startMs`、`endMs`） |
| 任务 ID | `j_` + 12 位十六进制；资产 ID `a_` + 12 位十六进制 |
| 鉴权 | `Authorization: Bearer <token>`；token 与 Hub 令牌分离 |
| 错误信封 | `{"error":{"code":"...","message":"...","details":{},"requestId":"..."}}`，与 Hub 的 `{code,message}` 风格一致 |
| 幂等 | 写接口支持 `Idempotency-Key` 请求头；同键同载荷返回原任务，同键不同载荷返回 409 |
| 分页 | `limit`（默认 50，最大 200）+ `offset`；响应带 `total`、`limit`、`offset` |
| 排序 | 历史默认 `createdAt` 倒序 |
| 缓存 | 任务与历史 `Cache-Control: no-store`；导出文件可短缓存 |
| 请求追踪 | 响应带 `X-Request-Id`；日志同 ID |

### 3.2 端点总表

| 方法 | 路径 | 用途 | 鉴权 |
|---|---|---|---|
| `GET` | `/healthz` | 存活探针，固定 200 | 否（仅回环） |
| `GET` | `/v1/health` | 就绪探针：模型是否可用、队列是否可用 | 是 |
| `GET` | `/v1/capabilities` | 能力探测：引擎、模型、限额、队列、保留策略 | 是 |
| `POST` | `/v1/jobs` | 提交识别任务（multipart 上传或音频 URL） | 是 |
| `GET` | `/v1/jobs` | 历史列表，支持时间/来源/引擎/状态/关键词过滤 | 是 |
| `GET` | `/v1/jobs/{jobId}` | 任务状态与详情 | 是 |
| `GET` | `/v1/jobs/{jobId}/segments` | 逐句结果；`format=json/srt/vtt/lrc` | 是 |
| `POST` | `/v1/jobs/{jobId}/cancel` | 取消排队或运行中的任务 | 是 |
| `POST` | `/v1/jobs/{jobId}/retry` | 重跑；优先复用同资产与已完成 chunk | 是 |
| `DELETE` | `/v1/jobs/{jobId}` | 删除任务与逐句文本；未再被引用的音频一并删除 | 是 |
| `GET` | `/v1/stats` | 运行计数、队列深度、磁盘与模型状态 | 是 |
| `GET` | `/admin/` | 零构建管理台「识别记录」 | 页面本身公开，接口需 Bearer |

### 3.3 提交任务

`POST /v1/jobs`

两种载荷二选一：

1. `multipart/form-data`：`file` 字段上传音频/视频；适合 Hub/Studio 把本地课程媒体直接提交。
2. `application/json`：`{"audioUrl":"https://...","language":"en",...}`；适合独立脚本或外部源。

公共字段：

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `engine` | string | `whisper` | 当前只接受 `whisper`；其他值 400 `unsupported_engine` |
| `model` | string | `large-v3` | 当前只接受 `large-v3`；其他值 400 `unsupported_model` |
| `language` | string | `en` | 空字符串表示自动检测；英文课建议固定 `en` |
| `ref` | string | `""` | 调用方外部引用，例如 `sid/uid`，用于历史过滤与关联 |
| `meta` | object/string | `{}` | 调用方附加信息，原样保存；不参与识别 |
| `chunkSeconds` | int | `600` | 单 chunk 目标时长；允许 120–1800 |
| `vadMinSilenceMs` | int | `2000` | 与调优基线一致；允许 0–10000 |
| `vadSpeechPadMs` | int | `400` | 允许 0–2000 |
| `beamSize` | int | `5` | 允许 1–10 |
| `logProbThreshold` | float/null | `-0.9` | `null` 表示使用引擎默认 |
| `conditionOnPreviousText` | bool | `true` | 跨段上下文 |
| `wordTimestamps` | bool | `true` | 词级时间戳 |
| `snapBoundaries` | bool | `true` | 能量谷句界对齐 |
| `mergeFragments` | bool | `true` | 修复明显残句 |
| `keepAudio` | bool | `false` | 调试用；成功后也保留音频，最长 72 小时 |

请求头：

```
Authorization: Bearer <token>
Idempotency-Key: <sid:uid:assetSha:paramsHash>
Content-Type: multipart/form-data; boundary=...
```

响应 `202 Accepted`：

```json
{
  "jobId": "j_7f3a9c2e1b04",
  "status": "queued",
  "queuePosition": 1,
  "assetId": "a_9c1e4f7a2b30",
  "deduplicated": false,
  "createdAt": 1797427760000,
  "links": {
    "self": "/v1/jobs/j_7f3a9c2e1b04",
    "segments": "/v1/jobs/j_7f3a9c2e1b04/segments"
  }
}
```

幂等规则：

- 同 `Idempotency-Key`、同请求体摘要：返回原任务（`200` 或 `202`，`deduplicated: true`），不新建记录。
- 同 `Idempotency-Key`、不同请求体摘要：`409 idempotency_conflict`。
- 未带键：每次新建任务；Hub 集成时强制带键。
- 键保留 7 天，过期后同键视为新请求。

### 3.4 查询状态

`GET /v1/jobs/{jobId}`

```json
{
  "jobId": "j_7f3a9c2e1b04",
  "status": "running",
  "progress": 0.42,
  "cancelRequested": false,
  "queuePosition": 0,
  "ref": "demo/u001",
  "source": {
    "kind": "upload",
    "name": "lesson-01.mp3",
    "bytes": 4990439,
    "durationMs": 394318
  },
  "engine": {
    "name": "whisper",
    "model": "large-v3",
    "computeType": "int8",
    "device": "cpu",
    "cpuThreads": 8
  },
  "chunks": {
    "total": 5,
    "done": 2,
    "failed": 0,
    "running": 1,
    "pending": 2,
    "items": [
      {"i": 0, "startMs": 0, "endMs": 600000, "status": "done", "attempts": 1, "segments": 42, "error": ""}
    ]
  },
  "segments": 128,
  "textSha256": "…",
  "audio": {
    "state": "retained",
    "expiresAt": 1797431360000
  },
  "error": null,
  "createdAt": 1797427760000,
  "startedAt": 1797427762000,
  "finishedAt": 0
}
```

状态机：

```
queued ──▶ running ──▶ done
   │          │  ├──▶ failed
   │          │  ├──▶ cancelled
   │          │  └──▶ empty（识别完成但没有可用句）
   │          └──▶ interrupted（进程重启）──▶ queued（自动恢复）
   └──▶ cancelled（排队中取消）
```

`status` 取值：`queued` / `running` / `done` / `failed` / `cancelled` / `empty` / `interrupted`。
`partial` 是布尔标记，不单列状态：部分 chunk 失败但有可用句时为 `done` + `partial=true`，同时 `error.code=partial_failure`。

### 3.5 取逐句结果

`GET /v1/jobs/{jobId}/segments?format=json&offset=0&limit=500&includeWords=0`

```json
{
  "jobId": "j_7f3a9c2e1b04",
  "format": "json",
  "total": 128,
  "offset": 0,
  "limit": 500,
  "segments": [
    {
      "idx": 0,
      "startMs": 1360,
      "endMs": 4820,
      "text": "As always, you can follow everything just by listening.",
      "lang": "en",
      "confidence": -0.18,
      "words": null
    }
  ]
}
```

- `format=srt`：返回 `application/x-subrip; charset=utf-8`，`Content-Disposition: attachment; filename="<jobId>.srt"`。
- `format=vtt`：返回 `text/vtt`。
- `format=lrc`：返回 `text/plain`，行格式沿用现有 LRC 约定，仅供下载/对照，**ASR 服务不负责字幕版本管理**。
- `includeWords=1` 时返回词级 `words:[{startMs,endMs,text,probability}]`；默认不返回，避免历史接口体积膨胀。
- 任务未成功且没有已完成 chunk 的句时返回 `409 job_not_ready`；部分成功返回已有句 + `partial=true`。

### 3.6 历史列表

`GET /v1/jobs?limit=50&offset=0&from=1797340800000&to=1797427200000&source=upload&engine=whisper&status=done&q=lesson`

| 参数 | 说明 |
|---|---|
| `limit` / `offset` | 分页；`limit` 最大 200 |
| `from` / `to` | 创建时间范围，epoch 毫秒；左闭右开 |
| `source` | `upload` / `url` / `hub` / `studio`；`hub`、`studio` 由调用方在提交时声明 |
| `engine` | 当前只有 `whisper`；保留字段，便于以后扩展 |
| `status` | `queued/running/done/failed/cancelled/empty/interrupted`，可重复传 |
| `q` | 关键词，匹配文件名、`ref`、`jobId`；不搜索逐句正文（避免全表扫描与隐私问题） |
| `ref` | 精确匹配调用方引用，便于 `sid/uid` 回查 |

响应：

```json
{
  "jobs": [
    {
      "jobId": "j_7f3a9c2e1b04",
      "status": "done",
      "ref": "demo/u001",
      "source": {"kind": "hub", "name": "u001.mp3"},
      "durationMs": 394318,
      "segments": 128,
      "createdAt": 1797427760000,
      "finishedAt": 1797428140000,
      "error": null,
      "partial": false
    }
  ],
  "total": 1,
  "limit": 50,
  "offset": 0
}
```

### 3.7 取消、重跑、删除

**取消** `POST /v1/jobs/{jobId}/cancel`

- `queued`：立即置 `cancelled`，返回 `200`。
- `running`：置 `cancelRequested=true`，返回 `202`；worker 在当前 chunk 结束或句级生成器下一次迭代时退出，随后 `cancelled`。
- 已终态：`409 job_not_active`，消息说明当前状态。

**重跑** `POST /v1/jobs/{jobId}/retry`

```json
{"resume": true}
```

- 新建一个任务，`parentJobId` 指向原任务；原任务保留，便于对照。
- 原任务失败/取消且音频仍在保留期：复用资产，`resume=true` 时跳过已完成 chunk，只补失败/未完成部分。
- 原任务成功但音频已按默认策略删除：`409 asset_gone`，消息提示重新上传；不静默失败。
- 原任务仍在跑：`409 job_active`，先取消再重跑。
- 新任务沿用原参数快照；如需改参数，重新走 `POST /v1/jobs`。

**删除** `DELETE /v1/jobs/{jobId}`

- 运行中拒绝：`409 job_active`；先取消。
- 删除 `jobs` 与 `segments`；若 `assets` 不再被其他任务引用，删除资产文件与记录。
- 成功返回 `204`，重复删除返回 `204`（幂等）。
- 文本默认永久保存；删除是用户显式动作，不做自动清理。

### 3.8 能力探测

`GET /v1/capabilities`

```json
{
  "service": "earloop-asr",
  "version": "0.1.0",
  "apiVersion": 1,
  "ready": true,
  "engine": {
    "name": "whisper",
    "model": "large-v3",
    "computeType": "int8",
    "device": "cpu",
    "cpuThreads": 8
  },
  "model": {
    "state": "ready",
    "revision": "…",
    "path": "/srv/earloop-asr/data/models/faster-whisper-large-v3",
    "bytes": 1540000000
  },
  "limits": {
    "maxUploadBytes": 1073741824,
    "maxDurationMs": 14400000,
    "maxQueue": 20
  },
  "queue": {"depth": 0, "activeJobId": ""},
  "retention": {"keepAudioHours": 0, "failureKeepHours": 24, "historyDays": 0},
  "auth": {"required": true}
}
```

- `ready=false` 时带上 `model.state`（`missing/downloading/error`）、`model.hint`、`model.expectedPath`；Hub 据此隐藏「远程识别」或回退本地。
- 模型下载中返回 `503 model_not_ready`，但 `/v1/capabilities` 仍可读，便于管理台展示进度。
- 能力探测结果由 Hub 缓存 60 秒，避免每次健康检查都打服务。

### 3.9 错误码

| HTTP | code | 场景 |
|---:|---|---|
| 400 | `invalid_request` | 缺字段、参数越界、`file` 与 `audioUrl` 同时缺失或同时出现 |
| 400 | `unsupported_engine` | 不是 `whisper` |
| 400 | `unsupported_model` | 不是 `large-v3` |
| 401 | `unauthorized` | 缺 Bearer 或 token 不匹配 |
| 403 | `forbidden` | Origin 不在允许列表；URL 落到禁止网段 |
| 404 | `not_found` | 任务/资产不存在 |
| 409 | `idempotency_conflict` | 同幂等键不同载荷 |
| 409 | `job_active` | 运行中删除/重跑 |
| 409 | `job_not_active` | 终态取消 |
| 409 | `job_not_ready` | 还没有可返回的逐句结果 |
| 409 | `asset_gone` | 音频已删除，无法重跑 |
| 413 | `payload_too_large` | 上传/下载超过限额 |
| 415 | `unsupported_media` | 扩展名或 ffprobe 探测不是可识别音视频 |
| 422 | `media_unreadable` | 能识别容器但解码失败 |
| 429 | `queue_full` 或 `rate_limited` | 队列满/限流；带 `Retry-After` |
| 500 | `internal` | 未预期错误；不回堆栈与本地路径 |
| 503 | `model_not_ready` | 模型未加载完成 |
| 503 | `engine_unavailable` | faster-whisper 不可用、模型加载失败 |
| 504 | `timeout` | 任务/分块超时（也用于 URL 拉取超时） |

所有错误都带 `requestId`；消息给可操作建议，不回显服务器绝对路径、token 或逐句正文。

## 4. 数据模型

### 4.1 存储布局

```
data/
  asr.db                       # SQLite（WAL）
  assets/<sha256>.<ext>        # 上传/下载的音频资产，内容寻址
  models/faster-whisper-large-v3/
  tmp/<jobId>/                 # 16 kHz WAV、chunk 临时文件
  logs/asr.log                 # 轮转日志
```

- 资产按内容哈希命名；同名同内容只存一份，多任务共享。
- 临时 WAV 在每个 chunk 完成后立即删除；任务终态清空 `tmp/<jobId>/`。
- 模型目录必须在本机磁盘；NAS 路径拒绝启动（见 §5.4）。

### 4.2 表结构

```sql
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
PRAGMA user_version = 1;

CREATE TABLE assets (
  id            TEXT PRIMARY KEY,          -- a_xxxxxxxxxxxx
  sha256        TEXT NOT NULL UNIQUE,
  path          TEXT NOT NULL,             -- 相对 data/assets 的文件名
  ext           TEXT NOT NULL,
  bytes         INTEGER NOT NULL,
  duration_ms   INTEGER NOT NULL DEFAULT 0,
  mime          TEXT NOT NULL DEFAULT '',
  source        TEXT NOT NULL,             -- upload / url / hub / studio
  source_url    TEXT NOT NULL DEFAULT '',
  created_at    INTEGER NOT NULL,
  expires_at    INTEGER NOT NULL DEFAULT 0,
  state         TEXT NOT NULL DEFAULT 'active', -- active / deleting / deleted
  deleted_at    INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX idx_assets_sha ON assets(sha256);
CREATE INDEX idx_assets_expires ON assets(state, expires_at);

CREATE TABLE jobs (
  id                TEXT PRIMARY KEY,      -- j_xxxxxxxxxxxx
  parent_job_id     TEXT NOT NULL DEFAULT '',
  idempotency_key   TEXT UNIQUE,
  idempotency_hash  TEXT NOT NULL DEFAULT '',
  source            TEXT NOT NULL,         -- upload / url / hub / studio
  source_name       TEXT NOT NULL DEFAULT '',
  source_url        TEXT NOT NULL DEFAULT '',
  asset_id          TEXT NOT NULL REFERENCES assets(id),
  ref               TEXT NOT NULL DEFAULT '',
  meta_json         TEXT NOT NULL DEFAULT '{}',
  status            TEXT NOT NULL,         -- queued/running/done/failed/cancelled/empty/interrupted
  partial           INTEGER NOT NULL DEFAULT 0,
  progress          REAL NOT NULL DEFAULT 0,
  engine            TEXT NOT NULL,
  model             TEXT NOT NULL,
  params_json       TEXT NOT NULL,         -- 参数快照
  chunks_json       TEXT NOT NULL DEFAULT '[]',
  chunk_total       INTEGER NOT NULL DEFAULT 1,
  chunk_done        INTEGER NOT NULL DEFAULT 0,
  segments_count    INTEGER NOT NULL DEFAULT 0,
  text_sha256       TEXT NOT NULL DEFAULT '',
  cancel_requested  INTEGER NOT NULL DEFAULT 0,
  error_code        TEXT NOT NULL DEFAULT '',
  error_message     TEXT NOT NULL DEFAULT '',
  keep_audio        INTEGER NOT NULL DEFAULT 0,
  audio_deleted_at  INTEGER NOT NULL DEFAULT 0,
  client_ip         TEXT NOT NULL DEFAULT '',
  request_id        TEXT NOT NULL DEFAULT '',
  created_at        INTEGER NOT NULL,
  started_at        INTEGER NOT NULL DEFAULT 0,
  finished_at       INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX idx_jobs_created ON jobs(created_at DESC);
CREATE INDEX idx_jobs_status ON jobs(status, created_at DESC);
CREATE INDEX idx_jobs_source ON jobs(source, created_at DESC);
CREATE INDEX idx_jobs_engine ON jobs(engine, created_at DESC);
CREATE INDEX idx_jobs_ref ON jobs(ref);
CREATE INDEX idx_jobs_parent ON jobs(parent_job_id);

CREATE TABLE segments (
  job_id        TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  chunk_index   INTEGER NOT NULL,
  local_index   INTEGER NOT NULL,
  start_ms      INTEGER NOT NULL,
  end_ms        INTEGER NOT NULL,
  text          TEXT NOT NULL,
  lang          TEXT NOT NULL DEFAULT 'en',
  confidence    REAL,
  words_json    TEXT,
  PRIMARY KEY (job_id, chunk_index, local_index)
);

CREATE INDEX idx_segments_time ON segments(job_id, start_ms);
```

设计说明：

- 只保留三张主表。`jobs.chunks_json` 保存 chunk 断点，量级是几十条，读写都在单任务内；若将来单任务超过数百 chunk，再拆 `job_chunks` 表，不影响外部 API。
- `segments` 用 `(chunk_index, local_index)` 做键，chunk 重做时只替换该 chunk 的行；对外 `idx` 在读取时按 `start_ms` 顺序编号，避免重跑后全局序号漂移。
- `assets.sha256` 唯一；同一音频重复提交不重复占盘。
- `jobs.text_sha256` 是拼接后文本的摘要，用于完整性核对与「同音频同参数」去重提示，不作为唯一身份。

### 4.3 `chunks_json` 结构

```json
[
  {"i": 0, "startMs": 0, "endMs": 600000, "status": "done", "attempts": 1, "segments": 42, "error": ""},
  {"i": 1, "startMs": 600000, "endMs": 1200000, "status": "failed", "attempts": 2, "segments": 0, "error": "chunk_timeout"},
  {"i": 2, "startMs": 1200000, "endMs": 1800000, "status": "pending", "attempts": 0, "segments": 0, "error": ""}
]
```

- `status`：`pending/running/done/failed/skipped`。
- 每次 chunk 完成，在**同一个 SQLite 事务**里写入该 chunk 的 `segments` 并更新 `chunks_json`、`chunk_done`、`progress`；崩溃后最多重做当前 chunk。
- 重启恢复：`running` 改为 `pending`，`interrupted` 任务自动回到 `queued`；`done` chunk 不再识别。

### 4.4 文本与音频生命周期

| 数据 | 默认 | 可配 | 说明 |
|---|---|---|---|
| 逐句文本 | 永久 | 无自动清理 | 显式 `DELETE /v1/jobs/{id}` 才删除 |
| 任务元数据 | 永久 | `historyDays`（默认 0=永久） | 管理台可查 |
| 音频（成功） | 立即删除 | `keepAudioHours=0` | 任务 `done` 后删除资产；`keepAudio=true` 可延长至 72h |
| 音频（失败/取消） | 保留 24h | `failureKeepHours=24` | 便于重跑与排查；到期清理 |
| 临时 WAV | chunk 完成即删 | 无 | 任务终态清空 `tmp/<jobId>/` |

清理任务由 worker 在空闲时执行：先删过期资产文件，再置 `assets.state=deleted`；删除失败只记日志，下一轮重试，不阻断识别。

## 5. 模型管理

### 5.1 只支持一个模型

- 模型：`large-v3`，来源 `Systran/faster-whisper-large-v3`，CPU `int8`。
- 约 1.5 GB；常驻内存。
- 不支持 `tiny/base/small/medium`，避免同一课程因模型不同导致字幕质量漂移；也不把 FunASR 纳入默认路径。
- `engine` 与 `model` 在 API 上是固定值，显式拒绝其他值，避免调用方误以为可切。

### 5.2 启动预热

1. 读取配置：`dataDir`、`modelDir`、`cpuThreads`、`HF_ENDPOINT`。
2. 检查模型目录必需文件（以 faster-whisper CTranslate2 目录为准：`config.json`、`model.bin`、`tokenizer.json`、`vocabulary.txt` 等）。
3. 缺失时进入 `model.state=downloading`，后台下载；HTTP 服务先启动，`/healthz` 返回 200，`/v1/health` 返回 503，`/v1/capabilities` 可读。
4. 下载完成后原子替换目录，加载 `WhisperModel(modelDir, device="cpu", compute_type="int8", cpu_threads=8)`。
5. 用 1 秒静音 WAV 做一次预热推理，成功后 `ready=true`。
6. 加载失败：`ready=false`，`model.state=error`，日志与能力探测都给出本地放置路径与缺失文件，不反复重启下载。

### 5.3 自动下载与镜像

- 未设置 `HF_ENDPOINT` 时，默认使用 `https://hf-mirror.com`，与 `lrc-studio/lrcstudio/engine/env.py` 的现状一致；可切官方 `https://huggingface.co` 或其他镜像。
- 下载走 Hugging Face 缓存布局，落到 `modelDir`；使用临时目录 + 完成标记 + 原子改名，避免半包被加载。
- 下载失败时给出：
  - 目标目录绝对路径；
  - 缺失文件清单；
  - 手动放置步骤；
  - 可重试命令/管理台「重新检查模型」按钮。
- 不在请求线程里同步下载；管理台显示进度百分比（按已下载字节/总字节估算）。

### 5.4 本机模型，不 mmap NAS

- `modelDir` 必须是本地磁盘路径；启动时检查挂载类型/路径前缀，命中 NAS/网络挂载直接拒绝启动，并提示复制到本地。
- 不提供「从 NAS 直接 mmap」开关；网络抖动会导致模型加载失败或推理卡死。
- NAS 只允许作为历史备份目标；备份的是 `asr.db` 与导出文件，不是模型。

### 5.5 版本与回滚

- 模型版本固定为 `large-v3`，记录下载来源与 revision；升级时保留上一份目录，加载成功后再清理旧目录。
- 回滚只需把 `modelDir` 指回上一份，重启服务。
- 不在运行时热切换模型；避免一个任务用两种模型。

## 6. 队列与执行

### 6.1 单 worker 串行

- 一个进程内一个 worker 线程，FIFO 取 `queued` 任务；同一时刻最多一个 `running`。
- 队列上限 `maxQueue=20`；满时 `429 queue_full`，Hub 显示「识别队列已满，请稍后重试」。
- 提交即返回 `202`，不阻塞 HTTP 请求；Hub 任务中心继续按单元展示进度，ASR 任务是它的子任务。

### 6.2 执行流水线

```
校验资产 → ffprobe 探测时长/音轨 → 规划 chunk
  → 逐 chunk：ffmpeg 解 16k mono PCM16 WAV
  → faster-whisper 识别（词级时间戳）
  → repair_whisper_segments / merge_fragments
  → snap_sentence_boundaries（能量谷）
  → 加 chunk 全局偏移 → 去重 → 事务写 segments
  → 下一个 chunk
  → 汇总 text_sha256、segments_count、done/partial
```

- 只取第一条音轨；视频文件先抽音频，规则与 `lrc-studio` 一致。
- chunk 目标 600 秒；优先在目标点 ±10 秒内找静音下切，找不到就硬切；相邻 chunk 保留 0.5 秒重叠，最终按时间与文本去重。
- 每 chunk 的临时 WAV 在该 chunk 结束（含失败）后删除。
- 句级后处理规则沿用现有引擎：词级二次切句、明显残句合并、能量谷句界对齐；不在此服务里做 AI 语义合并（属于 Hub `pipeline` 的 `merge` 阶段）。

### 6.3 chunk 级断点续跑

- 每个 chunk 的 `done/failed` 与 `segments` 在同一事务落库。
- 进程重启：`running` → `pending`；任务状态 `interrupted` → 自动重新入队；已完成 chunk 跳过。
- 手动重跑：`retry {resume:true}` 复用已完成 chunk；`resume:false` 清空 segments 从头跑。
- 单 chunk 自动重试 1 次；仍失败则标记该 chunk `failed`，继续后面的 chunk；最终有句则 `done+partial`，无句则 `failed`。
- 去重：相邻 chunk 重叠区的句子按 `(startMs 差 < 300ms 且文本相似)` 合并，保留较早 start。

### 6.4 取消

- `queued`：直接终态 `cancelled`，不占 worker。
- `running`：设置取消标志；在 chunk 边界、以及 faster-whisper 句级生成器每次迭代之间检查。已完成的 chunk 与 segments 保留，状态 `cancelled`，可在保留期内重跑续跑。
- 取消不是删除；用户要清理历史需显式 `DELETE`。

### 6.5 超时与失败降级

| 项 | 默认 | 行为 |
|---|---|---|
| URL 拉取 | 60 秒 | `504 timeout`；不落半包资产 |
| 单 chunk | 15 分钟 | 重试 1 次；仍失败标记 chunk failed |
| 单任务 | 2 小时 | 请求取消，`504 timeout`，保留已完成 chunk |
| 模型加载 | 10 分钟 | `503 engine_unavailable`，能力探测给本地路径 |

失败降级：

- 没有识别出任何句：任务 `empty` 或 `failed`；Hub 不写入空字幕，课程仍可用，并提示「没有识别出字幕，可上传 SRT/VTT 或稍后重试」。
- 部分 chunk 失败：返回可用句，`partial=true`；Hub 正常保存字幕，但在任务结果里带警告。
- ASR 服务不可达/超时：Hub 按配置 `fallback=local|none` 决定回退本地引擎还是跳过 ASR 阶段；两条路都不得产出半成品课程包。

### 6.6 重启恢复与清理

- 启动时扫描 `queued/running/interrupted`：`running` 改为 `interrupted`，再自动入队；`queued` 保持。
- 扫描 `assets` 与 `tmp`：删除无引用的孤儿资产、超过 24 小时的临时目录。
- SQLite 使用 WAL、`busy_timeout=5000`；单 writer（worker）串行写，HTTP 只读，避免锁竞争。

## 7. 与 Hub / Studio 的集成

### 7.1 配置项

在 `lingua.config.json` 增加 `asr` 段（不改变既有字段）：

```json
{
  "asr": {
    "enabled": true,
    "serviceUrl": "http://127.0.0.1:8791",
    "tokenEnv": "EARLOOP_ASR_TOKEN",
    "tokenFile": "data/asr-token.txt",
    "timeoutSec": 7200,
    "capabilityTtlSec": 60,
    "fallback": "local",
    "adminUrl": "/admin/"
  }
}
```

| 配置 | 默认 | 说明 |
|---|---|---|
| `enabled` | `false`（dev 可开，public 默认关） | 关闭时完全走现有本地引擎 |
| `serviceUrl` | `http://127.0.0.1:8791` | 只允许 http/https；公网模式必须 https 或回环 |
| `tokenEnv` / `tokenFile` | `EARLOOP_ASR_TOKEN` / `data/asr-token.txt` | 优先级：环境变量 > 文件；文件权限 0600 |
| `timeoutSec` | `7200` | Hub 侧等待识别完成的上限；超时后标记失败并提示 |
| `capabilityTtlSec` | `60` | 能力探测缓存 |
| `fallback` | `local` | `local`：服务不可用时回退进程内 Whisper；`none`：跳过 ASR 阶段 |
| `adminUrl` | `/admin/` | 管理台「识别记录」入口，可以是绝对 URL |

ASR 服务自身配置用环境变量/独立配置文件，不与 Hub 共享 token：

| 变量 | 默认 | 说明 |
|---|---|---|
| `EARLOOP_ASR_DATA` | `./data` | SQLite、资产、模型、日志根 |
| `EARLOOP_ASR_TOKEN` | 无（必须） | Bearer token；也可写到 `data/token` |
| `EARLOOP_ASR_HOST` / `PORT` | `127.0.0.1` / `8791` | 监听地址 |
| `EARLOOP_ASR_CPU_THREADS` | `8` | faster-whisper 线程数 |
| `EARLOOP_ASR_MODEL_DIR` | `<data>/models/faster-whisper-large-v3` | 必须本地磁盘 |
| `HF_ENDPOINT` | `https://hf-mirror.com` | 模型下载镜像 |
| `EARLOOP_ASR_MAX_UPLOAD` | `1073741824` | 单文件上限（1 GiB） |
| `EARLOOP_ASR_KEEP_AUDIO_HOURS` | `0` | 成功后音频保留时长 |
| `EARLOOP_ASR_FAILURE_KEEP_HOURS` | `24` | 失败/取消保留时长 |

### 7.2 能力探测与入口显示

- Hub `GET /api/v1/health` 增加 `asr` 块：`enabled / ready / serviceUrl / engine / model / queueDepth / fallback`。
- Hub `GET /api/v1/ingest/capabilities` 的 `asr` 继续保留本地结果，同时新增 `asr.remote`；管理台「重新识别」弹窗按 `remote.ready` 显示「远程 ASR（large-v3）」选项，未就绪时置灰并给出提示。
- Hub 管理台顶栏新增「识别记录」按钮，链接到 `asr.adminUrl`；`features.asrAdmin=false` 时隐藏。
- 探测失败不报错页面：显示「ASR 服务未连接」，本地引擎仍可用。

### 7.3 Hub 调用流程

```
管理台「重新识别」/「生成教材」勾选 asr
  → POST /api/v1/series/{sid}/batch（既有接口，op=asr|pipeline）
  → Hub 任务中心 start_job（既有 Job v2）
  → asr_client.submit(...)：multipart 上传本地课程音频
       Idempotency-Key = sha256(sid|uid|audioSha|params)
  → 轮询 GET /v1/jobs/{asrJobId}（1–2 秒）
  → 完成后 GET /v1/jobs/{asrJobId}/segments
  → Sentence 转换 → 复用译文 → store.save_subtitle_rows(source="whisper-asr")
  → Hub 任务 unitStates 更新，前端显示逐课结果
```

契约要求：

- Hub 传给 ASR 的是**课程库内的本地音频文件**（原始 mp3/m4a/mp4），不是外链；避免 SSRF 与二次下载。
- ASR 返回的 `segments` 必须含 `startMs/endMs/text`；Hub 用 `lrcstudio.engine.lrc.Sentence` 承接，保留 `lang` 与可选 `confidence`。
- Hub 继续负责译文复用（`_reuse_translations`）、字幕版本、`deactivate_content`、教材重生成提示；ASR 服务不写课程库。
- Hub 任务快照记录 `asrJobId`、`asrServiceUrl`、参数摘要，便于任务中心追溯。
- 幂等键保证「任务重试/页面重复提交」不会在 ASR 服务里生成重复历史。
- 取消：Hub 取消任务时同步 `POST /v1/jobs/{id}/cancel`；Hub 重启恢复时按 `asrJobId` 续查，不重新提交。

### 7.4 Studio 集成

- Hub 挂载的 `/studio/`：`HubStudioSession.align` 增加 `backend=remote` 分支；选择远程时提交 ASR 服务并轮询，结果仍走现有 `StudioSession` 的返回结构，编辑器行为不变。
- 独立 Studio（`8790`）：读取 `lrc-studio/asr.json` 或环境变量；连不上时回退本地 `align_audio`，或明确提示「远程 ASR 未连接」。
- Studio 的「字幕来源」下拉保留 `whisper / funasr / srt / vad`；新增「远程 Whisper（large-v3）」但不作为默认，避免用户在未配置时踩空。
- 无论哪条路径，最终 LRC 的落盘、版本管理、导出仍由 Studio/Hub 负责。

### 7.5 失败回退矩阵

| 场景 | Hub 行为 | 用户看到 |
|---|---|---|
| `asr.enabled=false` | 走现有本地引擎 | 无变化 |
| 能力探测 `ready=false` | 不提交远程；`fallback=local` 时本地跑 | 「远程 ASR 未就绪，已使用本地识别」 |
| 服务连不上/401 | 不重试远程；回退或跳过 | 任务结果带警告 |
| 提交 429 队列满 | 不自动降级（避免双份算力），提示稍后重试 | 「识别队列已满」 |
| 任务超时 | 取消远程任务；回退或跳过 | 「识别超时」+ 已完成部分 |
| 返回 `empty` | 不写空字幕；课程保留 | 「没有识别出字幕，请上传字幕或重试」 |
| 返回 `partial` | 写已有句，标记警告 | 「部分片段识别失败」 |
| 本地回退也失败 | 课程仍可用，无逐句字幕 | 明确提示上传 SRT/VTT |

## 8. 管理台「识别记录」页面

### 8.1 位置与形态

- ASR 服务自带 `/admin/`，零构建静态页（HTML/CSS/JS），由服务直接托管；不放进 Hub 构建链。
- Hub 管理台顶栏提供「识别记录」入口，默认打开 `http://<asr-host>:8791/admin/`（新标签页，不做 iframe，避免跨端口 Cookie/权限混淆）。
- 页面首次打开要求输入 Bearer token，存 `sessionStorage`（关闭标签即失效），不写 `localStorage`、不放进 URL。
- 接口全部走 `/v1/*`，与管理台同源；不额外开一套管理 API。

### 8.2 列表页

顶部状态卡：

| 卡片 | 内容 |
|---|---|
| 服务状态 | 在线/离线、版本、队列深度、当前任务 |
| 模型 | `large-v3`、int8、已加载/下载中/错误；错误时显示本地放置路径 |
| 磁盘 | 资产占用、剩余空间、过期待清理数 |
| 今日 | 任务数、成功/失败、识别总时长、总句数 |

筛选区：

- 时间：今天 / 近 7 天 / 近 30 天 / 自定义起止。
- 来源：全部 / 上传 / URL / Hub / Studio。
- 引擎：全部 / Whisper（当前固定）。
- 状态：全部 / 排队 / 识别中 / 完成 / 失败 / 已取消 / 空结果。
- 关键词：文件名、`ref`、`jobId`。

列表列：

| 列 | 说明 |
|---|---|
| 创建时间 | 本地时区，精确到分钟；悬停显示秒与 jobId |
| 状态 | 彩色徽标；`done+partial` 显示「部分完成」 |
| 来源 | 图标 + 名称（上传文件名 / URL 域名 / Hub / Studio） |
| 音频 | 文件名 + 时长；URL 来源显示截断地址 |
| 句数 | `segments_count`；空结果显示 `0` |
| 耗时 | `finishedAt - startedAt`；运行中显示已耗时 |
| 引用 | `ref`，可复制；Hub 来源显示 `sid/uid` |
| 操作 | 详情 / 导出 SRT / 重跑 / 删除 |

交互：

- 运行中的任务每 2 秒刷新；全页无运行中任务时停止轮询，避免空转。
- 分页 50 条/页；筛选变化重置到第一页；URL 不同步筛选条件（保持简单），但详情路由 `#/jobs/<id>` 可收藏。
- 删除二次确认，明确「将删除逐句文本与未被引用的音频，不可恢复」；运行中删除按钮禁用并提示先取消。
- 重跑按钮在 `asset_gone` 时禁用，悬停提示「音频已按保留策略删除，请重新上传」。
- 空状态给出提交示例命令与「去 Hub 添加课程」链接。

### 8.3 详情页

路由：`/admin/#/jobs/<jobId>`

区块：

1. **摘要**：状态、进度、创建/开始/结束、耗时、来源、`ref`、`requestId`。
2. **参数快照**：engine/model、语言、VAD、beam、log_prob、chunkSeconds、snap/merge 开关。
3. **chunk 时间线**：每个 chunk 的起止、状态、尝试次数、句数、错误码；失败项可单独重跑（未来项，M3 可选）。
4. **逐句结果**：分页表格（起止毫秒、文本、置信度）；支持复制单句、复制全部；默认不加载词级数据。
5. **音频状态**：保留/已删除、过期时间、资产 sha256 前 12 位；已删除时说明重跑需重新上传。
6. **操作**：导出 SRT、重跑、取消（运行中）、删除、复制 API 地址。

导出：

- 点击「导出 SRT」直接 `GET /v1/jobs/{id}/segments?format=srt` 下载；文件名 `<jobId>.srt`。
- 未来可加 LRC/VTT；当前只保证 SRT，符合验收。

### 8.4 页面与接口映射

| 页面动作 | 接口 |
|---|---|
| 列表/筛选/分页 | `GET /v1/jobs` |
| 状态卡 | `GET /v1/capabilities`、`GET /v1/stats` |
| 详情 | `GET /v1/jobs/{id}` |
| 逐句预览 | `GET /v1/jobs/{id}/segments?format=json` |
| 导出 SRT | `GET /v1/jobs/{id}/segments?format=srt` |
| 取消 | `POST /v1/jobs/{id}/cancel` |
| 重跑 | `POST /v1/jobs/{id}/retry` |
| 删除 | `DELETE /v1/jobs/{id}` |
| 重新检查模型 | `GET /v1/capabilities?refresh=1`（服务内部重查，不做热切换） |

## 9. 安全与限额

### 9.1 网络与鉴权

- 默认 `--bind 127.0.0.1`；内网复用才 `0.0.0.0`，且必须 Bearer。
- 绝不公网直连；如需远程，放在 Cloudflare Access/Caddy 之后，且只放行 `/v1` 与 `/admin/`。
- token 独立于 Hub 令牌；`secrets.token_urlsafe(32)`；文件 0600；启动时打印来源但不打印完整 token。
- Bearer 比较用 `hmac.compare_digest`；失败统一 401，不回显期望值。
- 不接受 query token（避免进反代日志）；管理台用 `sessionStorage` 存 token，不写 URL。
- CORS：只允许配置的 Hub/Studio 源；`Authorization`、`Content-Type`、`Idempotency-Key`；不允许 `*`。
- 浏览器写请求校验 `Origin` 与 `Sec-Fetch-Site`；非浏览器脚本用 Bearer，不依赖 Cookie。

### 9.2 输入与 SSRF

- 扩展名白名单：`mp3/m4a/aac/wav/flac/ogg/mp4/mkv/mov/webm`。
- 上传后先用 ffprobe 校验容器、音轨、时长；探测失败 415/422。
- `audioUrl` 只允许 `http/https`；默认禁止回环、链路本地、元数据地址与私有网段（`127/8`、`169.254/16`、`10/8`、`172.16/12`、`192.168/16`）。
- Hub/Studio 集成一律走 multipart 上传本地文件，不把内网 URL 交给 ASR 服务；独立使用确实需要内网 URL 时，用 `urlAllowlist` 显式加主机。
- 重定向最多 3 跳，每跳重新校验；DNS 解析结果与连接地址都要检查，防止 rebinding 的简化处理（解析后按结果连接，失败即拒绝）。
- 下载流式落盘并累计字节，超过 `maxUploadBytes` 立即中止并删除半包。

### 9.3 资源限额

| 项 | 默认 | 失败响应 |
|---|---:|---|
| 单文件 | 1 GiB | 413 `payload_too_large` |
| 单任务时长 | 4 小时 | 400 `invalid_request` |
| 队列长度 | 20 | 429 `queue_full` |
| 历史分页 | 200 | 400 `invalid_request` |
| 资产总占用 | 20 GiB（可配） | 507/413，拒绝新任务 |
| 并发任务 | 1 | 其余排队 |

- 启动时检查数据盘剩余空间；低于 2 GiB 时 `/v1/health` 降级为 503，禁止接收新任务。
- 临时 WAV 与半包资产在失败路径也要清理；清理失败写日志并在下一轮重试。

### 9.4 错误信息与日志

- 对外错误只给 code、message、requestId；不回显本地绝对路径、堆栈、SQL、token。
- 本地路径只出现在管理台「模型」卡与服务器日志；管理台本身需要 token。
- 逐句正文不进日志；日志只记句数、时长、字节数、错误码。
- 上传文件名只保留 basename，去掉路径分隔符与控制字符。

## 10. 日志与可观测性

### 10.1 日志

- 结构化 JSON 一行一条，stdout + `data/logs/asr.log`；按 10 MB 轮转，保留 5 份。
- 字段：`ts`、`level`、`event`、`requestId`、`jobId`、`assetId`、`status`、`progress`、`chunk`、`durationMs`、`bytes`、`errorCode`、`clientIp`。
- 关键事件：`startup`、`model_state`、`job_submit`、`job_start`、`chunk_start`、`chunk_done`、`chunk_fail`、`job_done`、`job_fail`、`job_cancel`、`asset_delete`、`cleanup`、`request_error`。
- 不记录 token、Authorization 头、逐句正文、完整 URL 查询串。

### 10.2 探针与统计

| 端点 | 用途 | 成功 | 失败 |
|---|---|---|---|
| `GET /healthz` | 进程存活 | 200 `{ok:true}` | 进程不在 |
| `GET /v1/health` | 就绪 | 200 `ready=true` | 503 + 原因 |
| `GET /v1/capabilities` | 能力详情 | 200 | 401 |
| `GET /v1/stats` | 运行统计 | 200 JSON | 401 |

`/v1/stats` 至少包含：

```json
{
  "uptimeSec": 3600,
  "jobs": {"queued": 0, "running": 1, "done": 12, "failed": 1, "cancelled": 0},
  "queueDepth": 0,
  "oldestQueuedMs": 0,
  "segmentsTotal": 1536,
  "assets": {"active": 2, "bytes": 12582912, "expired": 0},
  "disk": {"freeBytes": 73400320000, "dataBytes": 3221225472},
  "model": {"state": "ready", "loadMs": 4200},
  "lastError": {"code": "", "at": 0}
}
```

### 10.3 告警建议

- `/v1/health` 连续 3 次 503；
- 队列深度持续 > 10 或最老排队 > 30 分钟；
- 磁盘剩余 < 2 GiB；
- 24 小时内失败率 > 20%；
- 模型加载耗时异常或反复进入 `error`。

单用户场景不引入 Prometheus/Grafana；用管理台状态卡 + 日志即可，`/v1/stats` 留给将来的监控脚本。

## 11. 验收标准与测试计划

### 11.1 验收标准

1. **接口**：提交（multipart/URL）、状态、逐句、能力、历史列表/详情/删除/重跑全部可用；错误码与分页符合 §3。
2. **存储**：文本在音频删除后仍可读；`DELETE` 后任务与逐句不可读；共享资产不被误删。
3. **模型**：缺失时自动下载；镜像可切；下载失败给出本地路径与缺失文件；加载成功后 `/v1/health` 就绪。
4. **队列**：单 worker 串行；队列满返回 429；取消排队/运行中任务；重跑复用已完成 chunk。
5. **断点**：进程在 chunk 2 中途被杀，重启后从 chunk 2 继续，不重复 chunk 0/1 的句。
6. **降级**：服务不可达/超时/空结果时，Hub 课程仍可创建；`fallback=local` 能产出字幕，`none` 给出明确提示。
7. **管理台**：列表筛选/分页、详情、导出 SRT、删除、重跑可用；运行中自动刷新；401 能重新输入 token。
8. **安全**：无 token 401；错误 Origin 403；超限 413；私网 URL 403；日志与错误不回显 token/路径/正文。
9. **兼容**：Hub 既有 `/api/v1/*`、`course.json`、`index.json`、`progress.json` 契约不变；后端、网页、字幕台测试保持通过（当前数字见 [PROGRESS.md](../PROGRESS.md) §2）。
10. **可观测**：`/v1/stats` 与日志能定位到具体 job/chunk；管理台能看到模型、队列、磁盘状态。

### 11.2 测试分层

**单元测试（不需要模型）**

- API 路由、鉴权、错误码、分页、过滤、幂等键。
- 资产去重、保留策略、删除引用计数、过期清理。
- `chunks_json` 状态机、重跑续跑、取消、超时。
- SRT/VTT/LRC 导出格式与时间格式。
- URL 校验（协议、私网、重定向、超限）。
- 模型目录校验、缺失文件提示、下载失败路径（用临时目录与假下载器）。
- SQLite 事务：chunk 完成时 segments 与 job 同步更新；模拟崩溃后恢复。

**假引擎**

- `EARLOOP_ASR_ENGINE=fake` 时不加载 faster-whisper，按音频时长生成确定性句（每 2.5 秒一句，文本 `seg-0001`）。
- 通过测试专用参数注入失败：`fakeFailChunk=1`、`fakeEmpty=true`、`fakeSlowMs=...`；生产模式忽略这些参数。
- 这样 API、存储、队列、断点、管理台都能在无模型、无 ffmpeg 重负载的环境里跑。

**集成测试（可选，真模型）**

- `EARLOOP_ASR_REAL=1` 时用 60 秒英文样本跑一次真实 `large-v3`，核对：
  - 句级时间戳单调、无负值；
  - 文本与现有 Studio 输出同量级（人工比对，不承诺逐字一致）；
  - 成功后资产删除、文本可读；
  - 重启续跑不重复。
- 不在日常 CI 跑真模型；沙箱无 Java/大模型时只跑假引擎。

**回归**

- 本设计落地 M1 时不应修改 Hub 代码；先跑 `python -m unittest discover -s backend/tests -t .` 与 `node --test lingua-web/tests/*.test.js` 确认零影响（基线与数字见 [PROGRESS.md](../PROGRESS.md) §2）。
- M3 接入 Hub 后，再跑字幕台 82、`ux-smoke.py` 84、`public-proxy-smoke.py` 17，确保没有破坏既有契约。

### 11.3 手工验收脚本（设计口径）

```bash
# 1) 能力
curl -s -H "Authorization: Bearer $ASR_TOKEN" http://127.0.0.1:8791/v1/capabilities

# 2) 提交
curl -s -X POST http://127.0.0.1:8791/v1/jobs \
  -H "Authorization: Bearer $ASR_TOKEN" \
  -H "Idempotency-Key: demo-u001-v1" \
  -F "file=@sample.mp3" -F "ref=demo/u001" -F "language=en"

# 3) 轮询
curl -s -H "Authorization: Bearer $ASR_TOKEN" http://127.0.0.1:8791/v1/jobs/<jobId>

# 4) 导出
curl -s -H "Authorization: Bearer $ASR_TOKEN" \
  "http://127.0.0.1:8791/v1/jobs/<jobId>/segments?format=srt" -o out.srt

# 5) 历史
curl -s -H "Authorization: Bearer $ASR_TOKEN" \
  "http://127.0.0.1:8791/v1/jobs?status=done&source=upload&limit=20"
```

## 12. 里程碑拆分

| 里程碑 | 范围 | 交付物 | 退出条件 | 依赖 |
|---|---|---|---|---|
| **M1 接口与存储** | HTTP 骨架、Bearer、SQLite 三表、资产、假引擎、提交/状态/逐句/历史/删除/重跑、保留策略 | 可独立运行的 ASR 服务；契约测试；假引擎 | 无模型也能跑通全部 API；文本永久/音频删除可验证；错误码与分页稳定 | 无；Hub 不改 |
| **M2 页面** | `/admin/` 识别记录列表/详情、筛选、导出 SRT、删除、重跑、token 输入、自动刷新 | 零构建管理台 | 390/桌面两档可用；401/空状态/运行中刷新正常；操作与接口一致 | M1 |
| **M3 断点与模型管理** | chunk 规划、断点续跑、取消/超时、模型下载与预热、Hub/Studio 客户端、能力探测、回退、日志/统计 | 可接入 Hub 的完整服务 | 重启续跑不重复；模型缺失可自动下载；Hub 降级矩阵通过；真实样本人工验收 | M1/M2；Hub 发版 |

建议顺序：M1 先把接口与存储钉死，避免 Hub 侧反复改；M2 只做查询与管理，不引入新后端能力；M3 再动 Hub/Studio 集成，把风险集中在最后一层，且可随时用 `asr.enabled=false` 回退。

## 13. 风险与待决问题

| 风险/问题 | 影响 | 建议 |
|---|---|---|
| CPU 争用：ASR 与 Hub 同机 | Hub 响应变慢 | 默认 8 线程；管理台显示队列；必要时把 ASR 放另一台机器 |
| 模型下载失败/镜像不可达 | 首次部署不可用 | 能力探测给出本地路径与缺失文件；支持手动放置；下载失败不循环重试 |
| 磁盘不足 | 任务失败/半包 | 启动检查 + 任务前检查 + 成功后删音频；保留策略可调 |
| chunk 边界切词 | 首尾句重复/缺失 | 静音下切 + 0.5 秒重叠 + 时间去重；验收用真实样本人工试听 |
| 长任务超时 | 用户等待不可控 | chunk 级进度、单 chunk 超时、任务总超时、可取消 |
| `audioUrl` SSRF | 服务变成内网跳板 | 默认禁私网；Hub 集成只上传本地文件；显式 allowlist |
| Studio 耦合 | 改动影响编辑器 | 远程识别只作为可选 backend；默认仍本地；失败回退 |
| token 管理 | 泄漏后服务被白用 | token 独立、0600、不进 URL/日志；轮换即失效 |
| 历史无限增长 | SQLite/磁盘膨胀 | 文本永久但可显式删除；资产自动清理；`historyDays` 可配 |
| 默认回退策略 | 用户体验不一致 | 待定：`fallback=local` 还是 `none`；建议默认 `local`，并在任务结果里标明 |
| 管理台位置 | Hub/ASR 两套入口 | 建议 ASR 自带 `/admin/`，Hub 只放入口链接，不做 iframe |
| 成功后是否允许重跑 | 音频已删 | 默认要求重新上传；如需保留可把 `keepAudioHours` 调大 |
| 模型 revision 固定 | 不同时间下载可能不同 | 固定 HF revision 并记录；升级走显式替换 |
| 与既有 FunASR 选项的关系 | 用户误选 | 远程服务只支持 Whisper large-v3；FunASR 仍留在本地 Studio，标注「英文实测弱于 Whisper」 |

## 14. 不在本设计内、但需要保持一致的契约

- `docs/architecture/data-planes.md`：资源面/个人面/设备面不变；ASR 服务不属于任何平面，只是资源生产工具。
- `docs/resource-package.md`：ASR 不产课程包；字幕仍随发布版本走。
- `docs/deployment/public-access.md`：ASR 默认不公网；如远程使用，必须走反代与独立 token。
- `CODEBUDDY.md`：端口不得用 8080；媒体仍只交付 `.exact.m4a`；Android 改动仍只通过 `pack-app.py` 投放。
- `docs/security/public-exposure-threat-model.md`：ASR 服务不复用 Hub 令牌，避免把公网暴露面扩大到识别服务。
