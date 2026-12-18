# EarLoop · 影音精听工作台

<p align="center">
  <img src="docs/screenshots/web-study.png" alt="EarLoop 学习页：左视频、右逐句中英对照，底部是句停 / 盲听 / 倍速等控制条" width="1100">
</p>

把现成的英文视频或播客，变成可以逐句听、逐句练的课。

EarLoop 做的是「精听」这件苦活：一段音频进来，自动对齐出逐句字幕，
然后在你自己的设备上做句停、盲听、听写、跟读、点词存生词。课程放在你自己的资源站，
学习记录也同步回你自己的服务器。不注册账号，不上传听力数据，不内置教材。

三端配合：手机（Android）随身听，网页端坐下来练，资源站负责分发课程和合并进度。
局域网里跑，也能反代到公网（令牌 + 签名媒体）。

---

## 界面长这样

| 教材库 · 从资源站载入课程 | 学习页 · 逐句精听 |
|---|---|
| <img src="docs/screenshots/web-library.png" alt="教材库首页" width="520"> | <img src="docs/screenshots/web-study.png" alt="学习页逐句精听" width="520"> |

| 资源中心 · 管理课程 | 字幕台 · 转写与校对 |
|---|---|
| <img src="docs/screenshots/web-admin.png" alt="资源中心管理台" width="520"> | <img src="docs/screenshots/web-studio.png" alt="字幕制作台" width="520"> |

仓库自带一个示例课程「Lingua 示例 · 视频精听」，CC0 授权，装好就能点。

---

## 五分钟跑通

克隆后先跑一次初始化。仓库里没有二进制依赖、模型权重和课程媒体，脚本会检查
Python / ffmpeg / JDK / Android SDK，建好运行时目录，并生成一份 AI 配置模板
（API Key 留空，到字幕台里填）：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\init-env.ps1
```

缺依赖的话让它自己装（走 winget）；桌面窗口和语音转写是可选的：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\init-env.ps1 -Install
powershell -ExecutionPolicy Bypass -File scripts\init-env.ps1 -WithDesktop -WithAsr   # pywebview + FunASR，约 2GB
```

然后启动全部服务：

```bat
start-all.bat
```

打开 **http://langsync.local:31366/web/** 就能用。域名靠 mDNS 解析；解析不出来（离线、
防火墙、5353 端口被占）就用启动日志里的局域网 IP，或者 `http://127.0.0.1:31366/web/`。
端口固定 31366。

进来之后：点「从资源站添加」载入示例课程 → 点「打开」→ 边听边调下面的学习开关。
想加自己的材料，点「添加课程」，粘贴视频链接或上传文件，Hub 会在后台下载、转码、
生成字幕、入库。

---

## 把课程资源放到 OSS（可选）

课程资源（原文、音频、字幕、课程 JSON）默认存在本地 `data/courses/`。也可以放到任意
S3 兼容对象存储（RustFS / MinIO / AWS S3）——**OSS 只是一层存储抽象，没配它时本地
行为完全不变**。

**生产端/消费端解耦（Release + Catalog 指针）**：
- 发布：Hub 把一门课发布成**不可变 release**——`courses/<sid>/releases/<rid>/` 下有
  `entry.json`（入口 JSON）、`units/<uid>.json`（单期详情）、`release.json`（清单）；
  最终音频/字幕/原文/封面放到内容寻址的 `courses/<sid>/assets/<sha>`；原始源音频放
  `courses/<sid>/sources/<sha>`（匿名不可读，只给重处理用）。中间产物（去广告/转码
  临时文件）永远不会发布，只留在本地工作区。
- 指针：后端只保存 `catalog.json`（seriesId → 最新 release 的 `entryUrl`）。网页/App
  先向 Hub 要 `/api/v1/catalog` 指针，然后**直接去 OSS 取 `entry.json` → `units/*.json`
  → `assets/*`**；资源字节不经过 Hub，学习/播放/字幕/原文完全是前端的事。后端只保留
  进度、计划/安排、身份等元数据同步（`progress.json`）。
- 默认 `releaseRetention=1`（只保留最新 release），历史版本目录与未引用 assets/sources
  由 GC 清理；bucket 不开启 Versioning（避免删除留下版本占空间），发布产物自动配置
  只读公开策略 + CORS。**学习进度按 `seriesId|unitId` 存储，不依赖 release**；课程更新
  时通过稳定的单元 id（及 `unitAliases` 映射）保证进度连续。

凭据只从环境变量读（不会写进 `lingua.config.json`）。推荐把凭据放进仓库根的
**`.env`**（已在 `.gitignore` 忽略，不会提交；模板见 `.env.example`），
`run.py` / `migrate-to-oss.py` / `ensure-deps.py` / `publish-release.py` 会自动加载：

```bash
cp .env.example .env
# 编辑 .env 填入真实的 OSS_ENDPOINT / OSS_BUCKET / OSS_ACCESS_KEY_ID / OSS_SECRET_ACCESS_KEY
```

也可以直接导出环境变量（`OSS_ENDPOINT` 等）。`lingua.config.json` 的 `oss` 段放非敏感项
（endpoint / bucket / region / prefix / versioning / cacheDir / corsOrigins，以及
releaseRetention / releasePublicRead / keepSources / gcGraceSeconds / legacyMirror）；
留空凭据即自动回退本地。健康检查里 `storage.backend` 会显示当前走 `oss` 还是 `local`。

发布已有课程到 OSS（内容未变时幂等跳过；旧 flat 布局迁移可用 `--delete-flat` 做
服务端复制并清理旧对象，避免重传；`--prune-local` 清理本地未被引用的文件）：

```bat
python backend\publish-release.py --all --dry-run
python backend\publish-release.py --all
python backend\publish-release.py --all --delete-flat
python backend\publish-release.py --gc
python backend\publish-release.py --inventory
```

后台对应接口：`GET /api/v1/catalog`（指针）、`POST /api/v1/series/<sid>/release`
（发布）、`GET /api/v1/series/<sid>/releases`（OSS 占用）、`POST /api/v1/catalog/gc`
（清理历史/孤儿）。课程更新后重新发布即可，内容指纹不变不会产生新 release；前端按
catalog revision / releaseId 感知更新，进度按逻辑单元 id 保留。

消费端（网页/App）只需配置 Hub 地址拿指针，课程资源直接从 OSS 读取；ASR/ffmpeg/模型
这类运行依赖也可以缓存到 OSS，缺了自动补：

```bat
python backend\ensure-deps.py --list
python backend\ensure-deps.py --all
```

下载源预置了国内镜像与官方源多个，某个源不通会自动换下一个；详细设计见
`docs/oss-migration.md`。

---

## 精听到底练什么

学习页上能按的按钮（快捷键写在括号里）：

- **句停**：每句播完自动停在下一句起点，逼你自己反应（`K`）
- **盲听**：隐藏全部文字，只靠耳朵（`B`）
- **听写**：原文挖空 → 你输入 → 差异词标红，错词自动进错题集（`D`）
- **跟读**：录一遍，原声和自己的录音分别回放或回声对比（`S`）。只回放，不打分、不上传
- **A-B 复读**：把两句设成区间反复听；倍速 0.75–2×；词高亮偏移可校准时间轴误差

点句子里的生词就存进生词本。听写和挖空模式下答案不进 DOM，切回普通模式才重建，
所以打开控制台也偷看不到答案。

字幕台（`/studio/`）负责产课：导入音视频 → Whisper / FunASR 转写 → 波形上打点、合并、拆句 →
AI 解析出词、词组、语法、翻译和题目 → 导出 LRC / SRT / VTT 或整包。

---

## 进度是怎么共用的

服务端 `data/progress.json` 是唯一的合并权威。手机和网页各自只上传「本机贡献」，
按下面的规则合成一份，互不覆盖：

| 数据 | 怎么合 |
|---|---|
| 每日时长 `days[日期][设备]` | 按设备分片，重复上报取最大，展示时求和 |
| 完成记录 `units[...]` | 并集，完成时间取较早 |
| 播放位置 `seg` / `posMs` | 按时间取最新 |
| 收藏 / 播单 | 逐条 LWW，删除写墓碑 `deletedAt` |
| 学习计划 | 参数按 `updatedAt` 取新，`done` 永远并集 |

删除课程只清理「引用」，不动 `completed` / `plan.done`：资源可以删，学过的事实不丢。
重新导入同一个 `courseId`，历史记录自动回来。

播单还有一个**本机列表游标**：从播单点「播放」，会接着上次播到的那一条、再叠加句级位置续播；
它只存在本设备，跨端的位置走全局学习锚点。长按「下一曲」到列表末尾会回绕到第一条从头播，
不再卡在最后一条。

---

## 最近改了什么

播单续播游标、长按「下一曲」回绕、收藏/播单墓碑按 LWW 生效、Android 播完归零能同步到另一端、
听写答案不进 DOM——这些已经在 `d455655` ~ `3d4ab4a` 里提交，Android 现在是 **1.5.39（versionCode 56）**。
更完整的版本表见 [docs/PROGRESS.md](docs/PROGRESS.md)。

工作区里未提交的只有一处语义改动：字幕台默认模型从 `deepseek-v4.1-flash-economy` 改成
`deepseek-v4.1-flash`（`ai.py`、`global_plan_v2.py`、`orchestrator.py`），外加一行听写断言
（`lingua-web/tests/app-playback.test.js`）。为了让默认值真正生效，同一改动的配套文件也一起改了：
配置模板 `lrc-studio/ai_config.example.json`、管理台/Studio 界面的默认模型、编排测试夹具、
`dotenv.py` 的入口清单。不改模板的话，新生成的 `ai_config.json` 还是旧模型。

改 Android 代码后要打包投放，必须走
`python pack-app.py --notes "本次改了什么"`。只改源码不重新 `assembleRelease` 的话，
Hub 会继续返回旧版本，App 判定「已是最新」收不到更新。

---

## 三端分工

| 目录 | 是什么 | 技术栈 |
|---|---|---|
| `lingua-web/` | 网页端：教材库、听写、跟读、错题、生词 | 原生 JS，无构建步骤 |
| `lingua-android/` | 手机端：导入课程、播放、逐句字幕、精听、播单、统计 | Kotlin + Compose + Media3 |
| `backend/` | Hub：课程分发、版本更新、进度合并、运行日志 | Python 3 标准库 HTTP |
| `lrc-studio/` | 字幕台：转写、对齐、AI 解析、导出 | Python + Web |
| `lingua-sync/` | 早期同步服务，`server.py`(8788) 已停用，仅留数据层参考 | Python 3 |
| `scripts/` | 环境初始化、清理、体验回归 | PowerShell / Python / Bash |

Hub 和 Studio 的 HTTP 壳都只用 Python 标准库，不需要 `pip install`；只有 Studio 桌面窗口
要 pywebview。Windows 也能直接跑 `lingua-android/startSync.bat`，它拉起的是同一个 Hub。

服务地址：学习页 `/web/`、管理台 `/admin/`（`/ui` 会跳过去）、字幕台 `/studio/`、
健康检查 `/api/v1/health`。停止服务用 `restart-all.bat`（带进程归属校验，处理 31366 / 8790），
不要 `taskkill /IM python.exe /F` 这种宽泛杀法。

---

## 公网访问

公网模式走「反代/隧道 + 访问令牌」，不要把 31366 直接映射到公网：

```bash
python backend/run.py --public --bind 127.0.0.1 --trust-proxy \
  --public-base-url https://learn.example.com
```

首次启动自动生成令牌到 `data/access-token.txt`；浏览器用 `https://…/auth?token=…` 换签名 Cookie，
媒体地址由 Hub 用 HMAC 签名并带过期时间，Studio 默认关闭，超限返回 429。
部署拓扑和 Caddy / frp / Cloudflare Access 配置见 [docs/deployment/public-access.md](docs/deployment/public-access.md)。

---

## 自己折腾

**构建 Android**（需要 JDK 17 + Android SDK 34）：

```powershell
cd lingua-android
.\gradlew.bat :app:assembleDebug
```

**跑测试**：

```bash
python -m unittest discover -s backend/tests -t .          # Hub
node --test lingua-web/tests/*.test.js                     # 网页端，Node 18+/22
cd lrc-studio/tests && PYTHONPATH=.. python -m unittest discover -s . -t . -p "test_*.py"   # 字幕台
```

Node 22 起 `node --test` 不接受目录参数，要给文件或 glob。改了 `lingua-web/index.html`
引用的 js/css 后，记得 `node scripts/gen-sw-shell.js` 重算 Service Worker 清单，
否则体验回归会拦住漏项。

**体验回归**：`python scripts/ux-smoke.py` 用临时端口（默认 31377）起一个真 Hub，
headless Chrome 走一遍「添加课程 → 学习页 → 续播」，在 390 / 640 / 768 / 844 横屏 /
1024 / 1100 / 1280 七档视口检查横向滚动、舞台比例、控制区可见性、触控目标，
再切主题、断网刷新验证离线缓存。只依赖标准库、ffmpeg 和本机 Chrome。

**音频精度**：客户端只播放样本表精确的 M4A / WAV。MP3 的 Xing 目录只有 100 个 8 位刻度
（5 MB 文件每格约 1.6 秒），seek 会偏早 0.2–2.3 秒——而本库字幕句间常只隔 20 ms。
所以每首 MP3 都有同目录的 `<名>.exact.m4a` 副本，由 `backend/hub/seekfix.py` 生成，
接口一律经 `seekfix.apply` 改写。改完媒体要跑 `python backend/check_audio.py`（`--fix` 现场补齐）。

---

## 注意事项

- **不内置、不托管、不分发任何教材**。通过链接、上传或资源站载入的内容版权归原作者，
  仅供个人学习；示例课程是自制 CC0 内容。
- **单用户场景**。鉴权是静态 Token + 签名媒体，够家用，不是多租户系统。
- **不入库**：`data/`、`.toolchain/`、构建产物、`lrc-studio/output|_work`、
  `lingua-web/.verify/`、`英语学习App项目-交接包/`，以及含密钥的 `lrc-studio/ai_config.json`。
  清单见 [.gitignore](.gitignore)。交互式清理用 `scripts\clean.ps1`，默认只动安全项。

文档入口：[项目进度与版本表](docs/PROGRESS.md) · [产品路线图](docs/product-roadmap.md) ·
[架构：数据面](docs/architecture/data-planes.md) · [公网部署](docs/deployment/public-access.md) ·
[ASR 服务设计](docs/design/asr-service.md) · [工程笔记](docs/engineering-notes/README.md) ·
[后端说明](backend/README.md) · [Android 源码结构](lingua-android/README.md) ·
[字幕台说明](lrc-studio/README.md)
