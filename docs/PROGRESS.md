# EarLoop 项目进度与状态

> 基线：`main@6eb6662`，tag `v0.3.1`，2026-12-16。
> 本文只记录「现在到哪了」与「下一步做什么」，不重复架构细节；目录、接口与数据契约分别引用已有文档。
> 版本表以远端 tag 与提交为准；测试数字以本机实测为准，历史文档里的旧数字不再作为基线。

## 1. 版本表

| 版本 | tag | 提交 | 日期 | 交付内容 |
|---|---|---|---|---|
| v0.1.0 | `v0.1.0` | `722c6e7` | 2026-12-16 | 添加课程链路（链接/上传 → 下载/转码/字幕/入库）；四分支整合：安全收口、导入限额、盲听/听写修复、内置版权教材清理；品牌更名为 EarLoop、恢复被 `.gitignore` 误伤的 Android data 源码包在 tag 之前完成 |
| v0.2.0 | `v0.2.0` | `b28d2f2` | 2026-12-16 | 公网访问模式：全局令牌、签名 Cookie、HMAC 签名媒体、按 IP+令牌限流；Studio 公网默认关闭 |
| v0.2.1 | `v0.2.1` | `aea2108` | 2026-12-16 | 跨端进度位置对齐（`seg` + `posMs` + `posAt`）；移动端首屏重排；弱网提交与失败提示 |
| v0.2.2 | `v0.2.2` | `21acc3c` | 2026-12-16 | 平板 641–1100 档舞台 16:9；续播落位后时间/进度条/当前句同步；顶栏/底栏控件收纳；可访问性修复 |
| v0.2.3 | `v0.2.3` | `b990b4f` | 2026-12-16 | 网页端体验回归脚本 `scripts/ux-smoke.py` + `scripts/check-ux.sh`；产品路线图 `docs/product-roadmap.md` |
| v0.2.4 | `v0.2.4` | `ef9f3e0` | 2026-12-16 | SW 清单自动化（`gen-sw-shell.js`、内容哈希缓存名）；主题变量收敛到 warm/paper；桌面档 16:9 与触控目标；离线刷新 bug 修复 |
| v0.2.5 | `v0.2.5` | `5348320` | 2026-12-16 | 媒体对象存储上传与 CDN 公网播放：`scripts/publish-media.py`（SigV4、HEAD 校验、重试、`--verify`）、`scripts/media-cdn-smoke.py`、媒体 URL 键一致性 |
| v0.3.1 | `v0.3.1` | `6eb6662` | 2026-12-16 | 公网暴露安全审计与加固：SSRF、慢连接、CSRF 同源锚定、安全响应头、错误信息收敛、攻击用例实测 |

说明：

- 远端没有 `v0.3.0` tag，版本号从 `v0.2.5` 直接到 `v0.3.1`；不要凭记忆补一条不存在的发布。
- 所有 tag 都是附注 tag；发布提交均为 `merge:` 提交，功能提交在第二父线上。
- 版本日期为提交/打标签日期；tag 说明见 `git tag -n`。

## 2. 当前质量基线

2026-12-16 在本工作树实测（文档改动前）：

| 套件 | 命令 | 结果 | 说明 |
|---|---|---:|---|
| 后端 | `python -m unittest discover -s backend/tests -t .` | **270** 通过 | 含任务中心、进度并发、安全、导入、ASR/pipeline、seekfix |
| 网页 | `node --test lingua-web/tests/*.test.js` | **321** 通过 | Node 22；Node 22 起不能给目录参数，必须给文件/glob |
| 字幕台 | `cd lrc-studio/tests && PYTHONPATH=.. python -m unittest discover -s . -t . -p 'test_*.py'` | **82** 通过 | Whisper/FunASR/对齐/编排/打包兼容 |
| 体验回归 | `python scripts/ux-smoke.py` | **84** 通过 | 真 Hub + headless Chrome，七档视口、导入、主题、离线；需要 Chrome/ffmpeg |
| 公网拓扑 | `python scripts/public-proxy-smoke.py` | **17/17** 通过 | 401/403/206/304/429/非法 Origin；证据见 `docs/deployment/public-mode-smoke.md` |
| 攻击用例 | `backend/tests/test_security.py` + 真 Hub 请求 | **52/52** 通过 | 证据见 `docs/security/public-exposure-threat-model.md` §2.10 |
| 媒体 CDN | `python scripts/media-cdn-smoke.py` | **33/33** 通过 | 假 S3 + 模拟 CDN + 真 Hub；证据见 `docs/deployment/media-cdn-smoke.md` |

注意：

- `README.md` 测试段落仍写「Hub 257」、`docs/product-roadmap.md` §0 仍写「239」，都是旧基线；当前以本表 270 为准。文档数字漂移本身是一个待清理项。
- 仓库没有 CI、没有锁文件；上述结果靠手工执行。发布前至少跑后端、网页、字幕台；改了前端或布局再跑 `ux-smoke.py`；改了公网相关再跑 `public-proxy-smoke.py` 与攻击用例。
- Android 无 `gradlew test` 结果：当前云端沙箱没有 JDK 17 + Android SDK 34，无法在本环境构建 APK。

## 3. 当前架构与目录速览

三端 + 一个可选字幕台，仍是「本地优先、单用户、文件为真相」：

| 目录 | 职责 | 关键入口 |
|---|---|---|
| `backend/` | Hub：课程分发、导入、进度合并、任务中心、管理台、公网访问 | `backend/run.py`；`hub/http.py`、`hub/api_v1.py`、`hub/store.py`、`hub/progress.py`、`hub/pipeline.py`、`hub/asr.py`、`hub/seekfix.py` |
| `lingua-web/` | 网页端 PWA：课程库、精听、听写、跟读、计划、生词；原生 JS 无构建 | `lingua-web/index.html`、`js/app.js`、`js/sync.js`、`js/player.js`、`sw.js` |
| `lingua-android/` | Android 客户端：导入、播放、逐句字幕、计划、统计 | `app/src/main/java/com/lingua/app/`；打包只走 `python pack-app.py` |
| `lrc-studio/` | 字幕制作引擎与 Studio；Hub 挂载在 `/studio/` | `lrcstudio/engine/align.py`、`engine/ai.py`、`service/session.py`；独立服务 `server.py`（8790） |
| `lingua-sync/` | 早期同步服务，仅历史参考 | `server.py`（8788）已停用 |
| `scripts/` | 体验回归、公网/CDN 冒烟、SW 清单、资产许可检查 | `ux-smoke.py`、`public-proxy-smoke.py`、`media-cdn-smoke.py`、`gen-sw-shell.js`、`publish-media.py` |
| `docs/` | 架构契约、部署、安全、工程笔记、设计与进度 | 见下 |
| `data/` | 运行时数据（gitignore）：课程、媒体、任务、进度、日志 | `progress.json` 是唯一合并权威 |

端口：

| 端口 | 用途 |
|---:|---|
| `31366` | Hub（固定；公网模式由反代对外） |
| `8790` | 独立 LRC Studio |
| `31377` | `ux-smoke.py` 临时 Hub |
| `8791` | 规划中的 ASR 独立服务（尚未实现） |
| `8080` | 禁用 |

数据流（简版）：

1. **导入**：网页/管理台 → `/api/v1/upload` 或 `/api/v1/ingest` → `hub/ingest.py` 下载/转码 → `store.import_package()` → `seekfix` 生成 `.exact.m4a` → 课程库。
2. **识别/生成**：管理台 `op=asr|pipeline` → `start_job()` → `asr_series/pipeline_series` → `StudioSession.align()`（Hub 进程内）→ `align_whisper()` → `store.save_subtitle_rows()`。
3. **学习**：网页/Android 读 `/api/v1/library`、`/api/v1/course/<sid>.json`、`/library/` 媒体；媒体一律经 `seekfix.apply` 改写为 `.exact.m4a`。
4. **进度**：客户端上传本机贡献 → `hub/progress.py merge()` → `data/progress.json`；设备分片、LWW、墓碑。

详细契约不在这里重复：

- 三平面与地址：`docs/architecture/data-planes.md`
- 资源包格式：`docs/resource-package.md`
- Hub 目录/接口/兼容约定：`backend/README.md`
- 目标架构与数据契约 v2：`docs/资源中心-设计与实施计划.md`
- 公网部署与媒体分发：`docs/deployment/public-access.md`
- 威胁模型与安全清单：`docs/security/public-exposure-threat-model.md`
- 未排期项与外部条件：`docs/product-roadmap.md`
- ASR 拆分设计：`docs/design/asr-service.md`
- 分支台账：`docs/branches.md`

## 4. 未完成项与外部依赖

### 4.1 阻断项/外部条件

| 项 | 现状 | 外部依赖 | 下一步 |
|---|---|---|---|
| Android 打包与 `gradlew test` | 当前沙箱无 Java，无法构建；仓库有 `pack-app.py` 唯一投放入口 | JDK 17 + Android SDK 34（`platforms;android-34`、`build-tools;34.0.0`） | 在有 JDK/SDK 的机器上跑 `gradlew test`；任何 Android 改动后执行 `python pack-app.py --notes "..."`，禁止手写 `version.json` |
| NAS MinIO 对象存储 | v0.2.5 已有 S3 兼容上传与 CDN 播放代码；真实桶未配置 | NAS/MinIO 端点、桶、Access Key、CDN/域名、TLS | 先在内网 MinIO 建桶并跑 `scripts/publish-media.py --dry-run` → 实传 → `--verify`；再切 `mediaPublicBaseUrl` |
| 公网对外发布 | v0.3.1 完成安全加固；当前**暂停**对外发布 | 域名 + TLS + 反代（Cloudflare Tunnel 或 Caddy + frp）实测 | 先做内网反代演练：`public-proxy-smoke.py` + 52 条攻击用例 + 真实设备登录；通过后再决定恢复 |
| 分支清理第二批 | 远端仍有 10 个 `trae/agent-*`；详见 `docs/branches.md` | 无代码依赖；需要一次归档/核对窗口 | 先归档文档，再删纯素材，最后删已并入 main 的代码分支 |

### 4.2 待决审计项

来自 `docs/security/public-exposure-threat-model.md` §5，均涉及行为变化，尚未拍板：

1. **`/api/v1/paths` 返回服务器本地绝对路径**：公网需登录，但会泄漏目录结构（含用户名）。选项：公网只返回相对路径 / 直接 404 / 保持现状；建议公网返回相对路径。
2. **令牌进 URL 仍被接受**（`/api/v1/library?token=…`）：已有 `Referrer-Policy: no-referrer`，但反代日志仍会记录。选项：只在 `/auth` 接受 query token，API 只认头/Cookie（会让部分脚本与旧客户端失效）。
3. **上传不限类型、不限配额**：可撑爆磁盘。选项：扩展名白名单 + 单用户配额。
4. **zip 解压上限 8 GiB、不校验压缩比**：理论解压炸弹。选项：压缩比拦截或降到 2 GiB。
5. **DNS rebinding**：`netguard` 请求前解析，真正连接时可能被重新解析到内网。选项：固定解析结果后直连（需改写 Host 与 TLS SNI，复杂度高）。
6. **Studio 没有独立账号体系**：`ai_config` 会把 API Key 明文回给前端；公网默认关闭，开启需外层认证。选项：公网强制第二次口令，或只做本地。
7. **限流是单进程内存桶**：重启清零、不能横向扩展；当前单实例够用。

### 4.3 路线图未完成项

来自 `docs/product-roadmap.md`，按原编号：

| 编号 | 项 | 状态/阻塞 |
|---|---|---|
| P0-4 | 信息架构收敛（重复入口收进「更多」） | 需要产品/设计确认主路径；不改数据与接口 |
| P1-1 | Android 公网访问令牌 | 需要 JDK 17 + SDK 34；改动后必须 `pack-app.py` 发版；后端令牌头/401 语义保持现状 |
| P1-2 | 部署自动化（Linux 启停 + CI + 发布脚本） | 需要 CI runner：Python 3.10+、Node 18+、ffmpeg、带 H.264 的 headless Chrome；公网演练需域名/TLS |
| P1-3 | HLS 分片 | 需要对象存储/CDN/域名；网页端引入 HLS 库会触碰「无第三方框架、无构建」，须先架构评审 |
| P2-1 | 对象存储/CDN 直发 | v0.2.5 已有上传/校验脚本；真实桶与 CDN 仍未配置（见 NAS MinIO） |
| P2-2 | 体验回归矩阵扩展 | 弱网限速、键盘可达性、读屏检查；无外部依赖，可按项追加 |

### 4.4 其他未完成/待整理

- **ASR 独立服务**：目前只有设计稿 `docs/design/asr-service.md`，未实现；Hub 仍在进程内加载 Whisper，模型与识别会占用 Hub 资源。
- **FunASR**：保留为可选引擎，但英文课实测弱于 Whisper large-v3，不作为生产默认；不要因为它「有代码」就当成已完成能力。
- **文档数字漂移**：README 的 257、roadmap 的 239 与实测 270 不一致；发布时顺手更新，避免误判回归。
- **无 CI / 无锁文件**：所有回归手工执行；发布 tag 前必须记录跑了哪些套件。
- **媒体精度**：任何新增/导入媒体仍必须经 `seekfix` 生成 `.exact.m4a`，并用 `python backend/check_audio.py` 复核；不要直接交付 mp3。

## 5. 下一步候选与优先级

### 5.1 P0（不依赖外部环境，先做）

| 顺序 | 项 | 为什么现在做 | 完成标准 |
|---:|---|---|---|
| 1 | 分支清理第二批 | 远端 10 个分支里有 4 个代码分支的内容已通过 `83721cf` 进入 main，另有大量截图/音频残留；不清会持续误导「有未合并工作」 | 文档归档；纯素材删除；代码分支逐个核对后删除；`git ls-remote` 只剩 main（或明确保留项） |
| 2 | ASR 服务 M1（接口 + 存储 + 假引擎） | 先把契约钉死，Hub 侧不用反复改；假引擎让无模型环境也能回归 | `docs/design/asr-service.md` §11 的 API/存储/保留/错误码验收通过；Hub 代码零改动 |
| 3 | `/api/v1/paths` 审计拍板 | 公网恢复前必须决定是否泄漏本地路径 | 三选一（相对路径/404/现状）写入文档并加测试 |
| 4 | 文档测试数字同步 | 旧数字会让人误判回归 | README 与 roadmap 改为当前基线，或改为指向本文 |

### 5.2 P1（需要跨端或外部环境）

| 顺序 | 项 | 依赖 | 完成标准 |
|---:|---|---|---|
| 1 | ASR M2/M3 + Hub/Studio 接入 | M1；真模型样本；Hub 发版 | 断点续跑、模型自动下载、能力探测、失败回退、管理台「识别记录」通过验收；`asr.enabled=false` 可一键回退 |
| 2 | Android 公网令牌 + 打包 | JDK 17 + SDK 34 | 公网模式能读课程库/拉媒体/同步进度；局域网行为不变；`pack-app.py` 投放并可查 `/api/app/version` |
| 3 | NAS MinIO + CDN 实传 | NAS、桶、密钥、域名/TLS | `publish-media.py --verify` 全部 HEAD 通过；`media-cdn-smoke.py` 33/33；真实 Chrome 播放与拖动通过 |
| 4 | 公网发布恢复演练 | 域名/TLS/反代；P0 审计项闭环 | 内网反代 17/17 + 52 条攻击用例 + 真机登录；再决定是否对外 |

### 5.3 P2（可排期，不急）

- 部署自动化与 CI（P1-2）：Linux 启停脚本、三套测试 + `ux-smoke.py`、发布脚本化。
- HLS 分片（P1-3）：先纯音频课试点；网页端方案需架构评审。
- 信息架构收敛（P0-4）：需要产品决策，不影响已有离线/主题断言。
- 体验回归扩展（P2-2）：弱网、键盘、读屏；每加一项同步补 README 失败原因表。

### 5.4 建议执行顺序

```text
分支清理 ──▶ ASR M1（接口/存储/假引擎）──▶ ASR M2（管理台）──▶ ASR M3（断点/模型/Hub 接入）
     │                                                              │
     └──▶ /api/v1/paths 拍板 ──▶ 公网恢复演练 ──▶ NAS MinIO/CDN 实传
                                                              │
Android 令牌（有 JDK/SDK 时）──────────────────────────────────┘
```

原则：**先契约、后实现；先独立服务、后 Hub 接入；每一步都能用开关回退，且不破坏 `/api/library`、`/index.json`、`course.json`、`progress.json` 既有契约。**

## 6. 维护方式

- 每次发版更新 §1 版本表与 §2 质量基线；tag 必须能在远端 `git ls-remote --tags` 查到。
- 测试数字变化时，在 §2 写「实测日期 + 命令 + 结果」，不要只改一个数字。
- 外部依赖变化（JDK/SDK、域名、NAS、桶）更新 §4.1；审计拍板更新 §4.2。
- 分支台账单独维护在 `docs/branches.md`，本文只引用，不复制明细。
- ASR 落地后，把 `docs/design/asr-service.md` 的状态从「设计稿」改为「已实现」，并在本文 §1 增加对应版本。
