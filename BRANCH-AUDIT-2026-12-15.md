# EarLoop 存量分支盘点（只读调查）

- 调查日期：2026-12-15
- 目标：摸清 `origin/*` 上除 `main` 之外各分支的已有进展，避免「视频/链接 → 课程资源」链路的重复劳动
- 方式：`git fetch --all --prune` + 强制补拉全部 heads，逐分支读 diff、跑测试、`git merge-tree` 试合并
- 说明：本地是 `main` 的浅克隆（`.git/shallow` 只有 `b11eaa3`），因此 `main...branch` 常报「无合并基线」；本文一律用**两棵树的直接 diff**（`git diff main branch`）和 `--merge-base=3cd07eb` 补基线，结论不受影响

## 0. 先把「假改动」排除掉

`main` 只有 1 个提交 `b11eaa3`（恢复被 `.gitignore` 误伤的 Android data 源码包 + 把 `data/` 锚定成 `/data/`）。所有分支都停在 `3cd07eb`（= `b11eaa3` 的父提交），所以每个分支的 diff 里都会出现：

- `lingua-android/app/src/main/java/com/lingua/app/data/**` 约 5000 行「删除」

这是**快照差异，不是分支改动**。这些分支从未碰过这些文件，真合并时会自动从 main 带过来。

另：6 个分支的 `.gitignore` 显示为「把 `/data/` 改回 `data/`」，同样只是它们早于 main 的修复。已用 `git merge-tree --merge-base=3cd07eb` 验证：**合并结果保留 main 的 `/data/` 修正，不会回退**，不构成合并风险。

## 1. 分支清单表

提交时间均为 +0800。表中「实际改动」已剔除上述假改动。

| 分支 | 最新提交 | 最新时间 | 相对 main | 实际改动 | 目的推断 | 完成度 |
|---|---|---|---|---|---|---|
| `main` | `b11eaa3` | 12-14 23:33 | 基线 | — | 修复 Android data 误伤 | 已合并 |
| `trae/agent-45c9a53d47e749a1` | `97c21a8`（merge）+`d96763f` | 12-14 23:55 | 领先 2 个真实提交，已并入 main | `hub/http.py` +156、`studio_api.py` +66、`progress.py` +32、`api_legacy.py`、`site.py`；新增 `test_security.py`(11 例) `test_progress_concurrency.py`(1 例)；**另带 20 个 `.exact.m4a`（162 MB）** | P0 安全边界 + 进度写入原子性 | **可合并**（去掉 `.attachments`）；后端 182 测试全绿 |
| `trae/agent-2cd79e28889046d4` | `fb67f57` | 12-14 23:57 | 领先 1 | `hub/langstu.py` +203、`store.py` +49、`pack.py` +3、`backend/README.md`、测试 +150 | Langstu 远程课程包导入：媒体来源显式化、限额、回滚、结果状态机 | **接近可合并**；178 测试全绿（1 例因并发跑测冲突，串行复跑 OK） |
| `trae/agent-dae7835e1f2d897a` | `5ac2db7` | 12-14 23:57 | 领先 1 | `lingua-web/js/app.js` +123、`learn.js`、`modes.js`、`sync.js`、`css/study.css`、测试 +143 | 修「盲听/听写答案泄漏」+「连接状态说谎」+「添加资源」文案 | **可合并**；289 web 测试全绿（main 283，+6） |
| `trae/agent-b193811aa509174a` | `d922633`（merge）+`e0eee06` | 12-14 23:56 | 领先 2，已并入 main | 删内置 `data_courses_nce1.json`/`coffeebreakenglish.json`、新增 `asset-license-whitelist.json`、`scripts/check_asset_licenses.py`(132 行)、`pack-app.py` 加双门禁、Android `AboutScreen`/`ImportScreen` 文案、`removed-builtin-courses.json` | 版权合规 + 打包门禁 | **可合并**；需 JDK17+SDK34 复核 `gradlew test` |
| `trae/agent-bd13f67a6901de70` | `017c502` | 12-14 23:50 | 领先 1 | `review-artifacts/`：14 张截图（≈0.5 MB）+ 435 行体验巡检报告 | 真实浏览器走查记录，H2 正是「导入链路卡死/外链媒体」 | **可合并（文档）**，截图可考虑不进库 |
| `trae/agent-1abc583702c5d821` | `e027457` | 12-14 23:21 | 领先 1 | 单文件 `docs/earloop-优化现状与优先级-2026-12-14.md`（636 行） | 现状梳理 + 优先级方案，含导入/ASR/存储差距表 | **可合并（文档）**，价值高 |
| `trae/agent-60fb445d17a5852c` | `5a69161` | 12-15 00:09 | 领先 1 | `docs/requirements/2026-12-15-earloop-requirements.md`（182 行） | 需求唯一基线；§5 明确「链接/视频 → 可学习资源」，但标注「待设计」 | **可合并（文档）** |
| `trae/agent-cf2f9a28fe7f436d` | `c1767e9` | 12-15 22:01 | 领先 1 | 仅 `.attachments/` 17 个二进制（270 MB：`.exact.m4a` + 视频分卷 zip） | 无代码，实为运行/分享残留 | **废弃，建议删除分支** |
| `trae/agent-864e3575a620a9f4` | `3cd07eb` | 12-14 22:37 | 落后 1，**无自有提交** | 无 | 残留指针，等于 main 的父提交 | **废弃** |
| `trae/agent-420287afba35f2ce` | `b11eaa3` | 12-14 23:33 | 与 main 完全相同 | 无 | — | **可删** |
| `trae/agent-9831793fb744714b` | `b11eaa3` | 12-14 23:33 | 与 main 完全相同 | 无 | — | **可删** |
| `trae/agent-e6c478bdbcd7ea8c` | `b11eaa3` | 12-14 23:33 | 与 main 完全相同 | 无 | — | **可删** |

测试基线：`main` 170 例 OK；`45c9a53` 182 例 OK；`2cd79e` 178 例 OK；`dae78` `node --test lingua-web/tests/*.test.js` 289 例 OK。

## 2. 与「视频链接/上传 → 下载 → 转写 → 课程包 → 入库」的关系

### 2.1 结论：没有分支实现过这条链路

对全部 13 个 ref 做过关键词扫描（`yt-dlp|ytdlp|whisper|FunASR|视频链接|粘贴链接|转写任务`），命中项全部来自 main 上已有的存量代码：

- `backend/hub/asr.py`、`pipeline.py`、`api_v1.py`：既有 ASR / 阶段流水线
- `backend/hub/langstu.py`：既有远程课程包导入（下载音频/字幕）
- `lingua-android/tools/courseforge/*`：既有的离线「链接/音频 → 课程包」工具

**没有任何分支新增导入接口、任务队列、下载器、转写任务或网页端「添加视频」交互。** 换句话说，这条链路是真正的新增工作，不存在「别人已经写完但没合并」的情况。

### 2.2 真正可直接复用的存量资产（在 main 上，不在分支上）

| 资产 | 位置 | 能提供什么 | 缺口 |
|---|---|---|---|
| 后台任务框架 | `hub/http.py` `HubServer.start_job()` + `hub/job_state.py` + `/api/v1/jobs/*`（cancel/recover/ack）+ `admin/task-center.js` | 启停、进度、取消、失败重试、逐单元上报、恢复 | 任务强绑 `seriesId`，导入前还没有 series，需要让 sid 可为空或先建壳系列 |
| 课程包入库 | `hub/store.py` `import_package()` → `hub/importer.py` | 把 stage 目录变成 `data/courses/<sid>/`，自动走 `seekfix` 生成 `.exact.m4a` | 严格校验 `course.json` 结构 |
| 转写 | `hub/asr.py` `asr_unit()/asr_series()`（whisper / FunASR，走 Studio 会话） | 句级时间戳 + 译文复用 | 只认本地文件、只选第一条音轨 |
| 下载/抓取 | `lingua-android/tools/courseforge/forge.py`：`download()`、`rss_enclosures()`、`try_ytdlp()`、`align_whisper/funasr/vad/srt()`、`rows_to_lrc()`、`build_pack()`、`zip_pack()` | 「URL/RSS/视频 → 音频 → 句级 LRC → course.json+media+index.json+zip」一条龙，且 yt-dlp / faster-whisper 都是可选依赖，缺失自动降级 | 是 CLI、同步阻塞、无进度回调、直接写 MP3；依赖装在 `--target` 目录 |
| 远程包导入契约 | `hub/langstu.py` | 清单解析、相对路径、外链媒体、限额、回滚 | 在请求线程里同步跑完（审计 H2 的卡死根因） |

### 2.3 各分支对本功能的具体价值

**A. `agent-2cd79e`（Langstu 导入健壮化）—— 下载器与入库的现成范本**

它把「远程课程包 → 本地课程」这条路补成可交付状态，正是新链路的后半段：

- 新增 `store.media_delivery(units)`，产出 `delivery: local|external|mixed|none`，并写进 `series.json`、`/api/library`、`/api/courses`、`course.json`。这直接解决了巡检 H2「外链 MP3 却标成本地课程包」，新链路无论走外链还是落盘都能沿用这个字段。
- `langstu._stage()` 的媒体策略改成显式且不可含糊：外链默认不下载；`download_media=True` 时任一条失败即抛错、整张专辑回滚，不产出「一半本地一半外链」。
- `_Budget`（单次媒体总写入 2 GB）+ `MAX_ALBUMS=20` + `MAX_UNITS=500` + `MAX_JSON=16 MB`，超限写进 `skipped` 而非静默放大。
- `store.import_package()` 拆出 `_import_package_into()`，失败 `rmtree` 整个 sid 目录并 `invalidate()`，杜绝半成品系列。
- 结果恒带 `status/ok/summary/policy/limits/truncated` 五件套，测试覆盖「默认不下载外链」「本地包标 local」「失败回滚」。

**完成度：源码级完成、有测试，但没有配套 UI，也没有异步化。** 管理台「导入 Langstu」仍是同步请求，`downloadMedia` 仍是默认不勾——审计 H2 的「卡死无反馈」「默认外链」两个症状它只解决了后者的一半（至少现在标签不会说谎）。

**B. `agent-45c9a53`（P0 安全 + 进度并发）—— 新导入接口上线前的前置条件**

- `HubStudioSession` 用 `studio_roots(cfg) = [work, courses, inbox]` 取代 `allow_any_path=True`，`studio_path()` 统一守卫 `load/align/probe/export_pack/media`。**这一点对本功能是硬约束：新链路如果把视频放在 `data/incoming/` 之类新目录，必须同步加进 `studio_roots`，否则 Studio 打不开、媒体 403。**
- `_same_origin()` + `_cors_header()` + `hmac.compare_digest` + `?token=` 换 HttpOnly Cookie。**注意：`test_token_does_not_gate_public_web_or_api` 明确断言 token 不拦 `/api/v1`，所以新增的导入 API 仍然裸奔，需要自己按这套写法补鉴权。**
- `progress.merge_save()` 加进程内锁 + `mkstemp` 唯一临时文件。导入任务会并发写进度，这个修复是必需的。
- 瑕疵：提交里混入 20 个真实课程音频（162 MB），与代码无关，合并时必须剔除。

**C. `agent-dae7835e1f2d897a`（网页交互修复）—— 「添加课程」弹窗改造的现成基线**

- `LModes.answersHidden()` + 渲染层不再把答案写进 DOM（盲听/听写），修掉 3 个 P0 中的 H1。
- `markSyncFailure()/markSyncOk()` + `sync-strip` 的 `idle/warn/ok` 三态，修掉 H3「失败仍亮绿灯」；`sync.js` 把「进度同步」与「教材同步」时间戳拆开（`lastProgressSync`）。
- 「添加资源」弹窗文案改为「服务器地址既用于读取课程，也用于保存学习记录」「资源清单地址只用于登记订阅，不会自动加入课程库」，`从资源地址导入` → `登记资源地址`。
- 有 6 条新回归用例，其中「盲听时 DOM 里不存在 Secret」这类断言写法，可直接照搬到「新增视频导入后资源库/学习页不出现脏数据」的测试。

**完成度：3 个 P0 修了 2 个（H1、H3），H2（导入可见/可取消）、H4（移除确认）未做。** 与本功能相关的是：它把「加课程」的三个同义入口说清楚了，新链路加「视频链接」入口时应在此基础上继续收敛，而不是再加第四种弹窗。

**D. 三份文档分支**

- `60fb44`：需求基线 §5 已经把「链接/视频 → 可学习资源」写成正式需求（输入形态、流水线四段、必须覆盖任务状态/进度/失败/重试/取消/清理、依赖策略：yt-dlp 与 faster-whisper/FunASR 只能可选、缺失要降级），但 §5.6 明确「待设计：架构方案 / 交互规格 / 后台任务状态机 / API 契约」。**这是本次任务的权威输入，先读它再动手。**
- `1abc`：§2.4「教材获取与生成现状」逐条列了链路现状与卡点（音频入口、ASR 只能选首轨、译文复用要求英文完全相同、上传 4 GB 一次性读、inbox 不清理、`v1_delete_upload` 空实现），并给了 ASR 译文复用的改进方向（词级时间重叠/编辑距离）。**这是现成的需求-现状对照表，能省掉一轮代码考古。**
- `bd13f67`：体验巡检报告 H2 就是导入链路的第一手复现证据（点「导入 Langstu」10 秒无反馈、后台一路从第一册导到第四册、`audio.currentSrc` 指向 `nce.mleo.site`、页面仍标「本地课程包」）。**新链路验收时应把这几条当作回归项。**

**E. `agent-b19381`（版权门禁）**

移除内置 NCE1 / Coffee Break，新增 `asset-license-whitelist.json` 与 `scripts/check_asset_licenses.py`，`pack-app.py` 在源码侧和成品 APK 侧各校验一次。**含义：新链路「入库」的第三方视频/音频不能进 APK、不能进公共资源面；这条门禁会在打包时直接失败，属于必须提前对齐的边界。**

## 3. 复用建议

### 3.1 可以直接拿来用

| 要用的东西 | 从哪拿 | 怎么用 |
|---|---|---|
| 任务状态机、进度、取消、失败恢复 | main：`start_job` / `job_state.py` / `/api/v1/jobs*` / `task-center.js` | 新增 `op="ingest"` 的任务；把 `seriesId` 放宽为可选（导入前无 sid），或先建壳系列再回填 |
| 入库与转码 | main：`store.import_package` + `importer` | worker 只产出 stage 目录，入库交给它，`.exact.m4a` 由 seekfix 统一生成，不要自己拼媒体路径 |
| 转写 | main：`asr_unit` / `asr_series`；`forge.py` 的 `align_whisper/funasr/srt/vad` | 有既有 SRT 用 `srt` 后端（零模型）、纯音频用 whisper/funasr、无模型兜底用 `vad`；按需求基线「可选依赖、缺失降级」 |
| 下载 | `forge.py` `download()/rss_enclosures()/try_ytdlp()` + `langstu._download()` | 直链/RSS 用标准库；视频站用 yt-dlp 且必须 `ImportError` 可降级；超时、UA、体积上限照 `langstu` 的 `MAX_MEDIA` 与 `_Budget` 抄 |
| 交付语义 | `2cd79e` 的 `store.media_delivery()` + `delivery` 字段 | 入库即算出 `local/external/mixed/none`，三端按它决定「能否离线」，别再让前端猜 |
| 导入结果形状 | `2cd79e` 的 `status/ok/summary/limits/policy/truncated` | 新接口沿用同一套字段，管理台与网页端可以共用一套渲染 |
| 安全写法 | `45c9a53` 的 `_same_origin` / `_cors_header` / `hmac` / cookie 登录 | 新导入 API 自己套；同时把新目录加进 `studio_roots` |
| 网页端入口文案与状态 | `dae78` 的 `renderSyncStrip` / `markSyncFailure` / 添加资源弹窗 | 在「添加资源」里加「视频链接/上传」时沿用三态徽标与「失败可解释」的文案风格 |

### 3.2 可以借思路、但必须改

- **`forge.py` 整体**：逻辑对，但它是 CLI（`argparse`、`return int`、直接 `shutil.copy2` 出 MP3、无进度回调）。建议**不要**把它改造成库去调用，而是让 Hub 以子进程跑 `forge.py pipeline`，用 stdout/JSON 回传阶段与进度；产物 zip 走现有 `/api/v1/import`。这样第三方依赖（yt-dlp / faster-whisper / FunASR）全部留在子系统，Hub 仍只用标准库。
- **`langstu` 的额度与回滚**：模式可抄，但它是「整张专辑失败即全失败」，对长视频不友好（一小时视频失败一次要重下）。新链路应做**单元级断点**（已下载/已转写的单元落盘记状态），而不是整批回滚。
- **`_stage()` 的外链策略**：新链路的「上传视频」天然是本地文件，`delivery=local`；「视频链接」则取决于是否下载。建议明确：**只要转写，就必须先落盘**（ASR 读不了 http），所以视频链接一律走下载 → local，不要复用「外链不下载」的分支。
- **`45c9a53` 的 token 门禁**：只覆盖 `/admin`、`/studio`、`/studio-api`，`/api/v1` 明确不拦。新导入接口如果放在 `/api/v1/import/video`，等于无鉴权；要么按同源+token 补，要么放到被门禁覆盖的前缀下。

### 3.3 明确不能直接用

- `agent-45c9a53` 的 `.attachments/`（20 个 `.exact.m4a`，162 MB，全仓库无任何代码引用）—— 合并时只挑 7 个后端文件。
- `agent-cf2f9a` 的 `.attachments/`（17 个文件，270 MB，含视频分卷）—— 整分支无内容，建议直接删分支。
- `agent-864e35`（无自有提交）、`agent-420287` / `agent-9831793` / `agent-e6c478`（与 main 完全相同）—— 无复用价值，建议清理。
- 任何分支里「Android data 包 5000 行删除」「`.gitignore` 回退」—— 假改动，不要照抄，也不要在合并时手工保留分支侧版本（会让 `com/lingua/app/.../data/` 再次丢失）。
- `2cd79e` 的 `download_media` 默认 `False`：对「视频链接 → 转写」这条需求是反的，CSR 必须默认落盘（否则 ASR 无文件可读）。

## 4. 一句话结论

**目标链路没有任何分支实现过，不用怕重复劳动；但有四块现成积木可以直接拼**——`forge.py` 负责「下载 + 转写 + 组包」，`store.import_package` + seekfix 负责入库出 `.exact.m4a`，`start_job` + job_state 负责任务状态与取消，`2cd79e` 的 `delivery` + 状态五项负责对三端讲清「这是本地还是外链」。真正要新写的是：**导入 API 契约、任务与系列的解耦（导入前无 sid）、上传/链接的统一入口 UI、以及失败重试与清理**。
