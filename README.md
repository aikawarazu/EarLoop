# EarLoop · 英语精听学习

本地优先的英语精听工具：Android 客户端听课程、网页端做练习、局域网资源站存课程与学习进度。
三端都不依赖公网账号，数据归自己。

> 品牌已更名为 **EarLoop**。代码内标识（包名 `com.lingua.app`、`LINGUA_*` 环境变量、
> `lingua-*` 目录与 `langsync.local` 域名）暂未迁移，避免一次性改动过大；不影响运行。

## 目录

| 目录 | 作用 | 技术栈 |
|---|---|---|
| `lingua-android/` | Android 客户端：导入课程、播放、逐句字幕、精听、计划、进度统计 | Kotlin + Compose + Media3 |
| `lingua-web/` | 网页端：课程库、听写、跟读、错题、生词 | 原生 JS，无构建步骤 |
| `backend/` | 局域网资源站：课程包分发、版本更新、运行日志、学习进度合并 | Python 3 标准库 HTTP 服务 |
| `lingua-sync/` | 早期同步服务；`server.py`（8788）已停用，`sync_api.py` 仅作历史数据层参考 | Python 3 |
| `lrc-studio/` | 字幕（LRC）制作与校对工具 | Python + Web |
| `scripts/` | 环境初始化、清理与验收脚本（含体验回归） | PowerShell / Python / Bash |
| `data/` | 课程包、音频、缓存、日志（运行时数据，不入库） | — |
| `docs/` | 设计与实施文档 | — |
| `英语学习App项目-交接包/` | 外部研究素材（竞品逆向分析、UI 参考），不参与构建，不入库 | — |
| `.toolchain/` | 本地 JDK / Gradle / Android SDK，离线构建用（不入库） | — |

## 快速开始（克隆后）

仓库里没有任何二进制依赖、模型权重和课程媒体，克隆后先跑一次初始化：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\init-env.ps1
```

| 依赖 | 用途 | 是否必需 |
|---|---|---|
| Python 3.10+（3.12 已验证） | Hub / Studio / 工具脚本 | 必需 |
| ffmpeg（在 PATH；ffprobe 仅样例脚本用） | 音频转码、精确 seek、ASR | 必需 |
| JDK 17 + Android SDK 34 | 仅构建 APK | 构建 Android 时需要 |
| pywebview | 仅 Studio 桌面窗口 | 可选 |
| FunASR 或 faster-whisper | 字幕转写 | 可选 |

脚本会检查 Python / ffmpeg / JDK / Android SDK，创建运行时目录，并从
`lrc-studio/ai_config.example.json` 生成 `ai_config.json`（API Key 留空，需在 Studio 界面里填）。
缺失项想自动安装（走 winget）：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\init-env.ps1 -Install
# 可选：桌面窗口 pywebview、语音转写 FunASR（约 2GB）
powershell -ExecutionPolicy Bypass -File scripts\init-env.ps1 -WithDesktop -WithAsr
```

启动全部服务，然后打开 http://langsync.local:31366/web/ ：

```bat
start-all.bat
```

### 公网访问（v0.2.0）

Hub 默认只监听 `127.0.0.1`，局域网直连加 `--bind 0.0.0.0`。要让服务与课程
在公网可用，用「反代/隧道 + 访问令牌」模式，不要把 31366 直接映射到公网：

```bash
python backend/run.py --public --bind 127.0.0.1 --trust-proxy \
  --public-base-url https://learn.example.com
```

公网模式必须有全局访问令牌（首次启动自动生成到 `data/access-token.txt`），
浏览器用 `https://…/auth?token=…` 换签名 Cookie，媒体地址由 Hub 用 HMAC 签名
并带过期时间，Studio 默认关闭，超限返回 429。部署拓扑、Cloudflare Access /
Caddy + frp / 对象存储与 HLS 建议、安全清单见
[docs/deployment/public-access.md](docs/deployment/public-access.md)。

清理可再生成的产物（交互式，默认只动安全项，不碰 `data/`）：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\clean.ps1
```

### 不入库的内容

`data/`、`.toolchain/`、构建产物、`lrc-studio/output|_work`、`lingua-web/.verify`、
`英语学习App项目-交接包/`，以及含密钥的 `lrc-studio/ai_config.json`，都在 `.gitignore` 里。
完整清单见 [.gitignore](.gitignore)。

## 构建 Android

需要 JDK 17 和 Android SDK（`platforms;android-34`、`build-tools;34.0.0`）。
`.gitignore` 不提交 `local.properties`，由 `scripts\init-env.ps1` 根据 `ANDROID_HOME` 生成。

```powershell
cd lingua-android
.\gradlew.bat :app:assembleDebug
```

首次构建会用 wrapper 下载 Gradle 8.9（约 130MB）。产物：
`lingua-android/app/build/outputs/apk/debug/app-debug.apk`。

如果本机已有离线工具链（`.toolchain/`），也可以完全离线构建：

```powershell
cd lingua-android
$env:JAVA_HOME='C:\Program Files\Java\jdk-17'
..\.toolchain\gradle\gradle-8.9\bin\gradle.bat :app:assembleDebug
```

## 运行后端

```bash
python backend/run.py --port 31366
```

Hub 与 Studio 的 HTTP 壳都只用 Python 标准库，不需要 `pip install`；只有 Studio 桌面窗口
（`lrc-studio/app.py`）需要 pywebview。

Windows 也可以直接运行 `lingua-android/startSync.bat`，它会拉起同一个 Hub。

- 默认监听 `31366`，课程目录为 `data/courses/`；打开根地址默认进入学习页 `/web/`，顶栏「管理台」或 `/ui` 进入 `/admin/`，字幕台 `/studio/`
- 接口：`/api/v1/sync`（课程清单与更新）、`/api/v1/progress`（学习进度合并）、`/api/v1/logs`（运行日志）
- 旧入口已收敛：`tools/webserve/serve.py` 只翻译参数并启动 Hub，`lingua-sync/server.py`（8788）已停用
- 旧根级静态 URL 改为 `/legacy/<序号>/<文件>`；`/ui` 重定向到 `/admin/`
- 鉴权：静态 Token，单用户场景

## 测试

```bash
python -m unittest discover -s backend/tests -t .          # Hub（239）
node --test lingua-web/tests/*.test.js                     # 网页端（321，Node 18+ / 22）
cd lrc-studio/tests && PYTHONPATH=.. python -m unittest discover -s . -t . -p "test_*.py"   # 字幕台（82）
```

`node --test` 从 Node 22 起不再接受目录参数（`node --test lingua-web/tests` 会报
`Cannot find module ... MODULE_NOT_FOUND`），必须显式给文件或 glob。

改了 `lingua-web/index.html` 引用的 js/css 之后，记得重新生成 Service Worker 清单：
`node scripts/gen-sw-shell.js`（`--check` 只校验；`lingua-web/tests/sw-shell.test.js` 会拦住漏项）。

### 体验回归（UX smoke）

`scripts/ux-smoke.py` 把人工复检过的网页端体验固化成可重复执行的一条命令：
用临时数据目录起一个真 Hub（默认端口 `31377`，不用 8080），用 headless Chrome
走一遍「添加课程」上传视频 + 字幕，再在 390 / 640 / 768 / 844 横屏 / 1024 / 1100 / 1280
七档视口检查横向滚动、舞台比例、控制区可见性、续播落位与触控目标尺寸，随后切两次
主题（warm ⇄ paper），最后断网刷新验证 Service Worker 预缓存与已缓存内容可播
（v0.2.4 起共 84 项）。只依赖标准库、ffmpeg 和本机 Chrome，不需要 `pip install`，
也没有 Playwright / Puppeteer / 打包器。

```bash
python scripts/ux-smoke.py                 # 全量：导入 + 多档宽度 + 主题 + 离线
bash scripts/check-ux.sh                   # 同一件事的包装，任意目录可执行
python scripts/ux-smoke.py --widths 390,768 --keep
```

依赖与约束：

| 项 | 要求 |
|---|---|
| Python | 3.10+（与 Hub 相同） |
| ffmpeg | 在 `PATH`；用 `testsrc2` + `sine` 生成 8 秒测试视频 |
| Chrome / Chromium | 支持 headless 与 CDP，且带 H.264/AAC 解码（Google Chrome 自带；开源 chromium 可能没有）。自动探测，可用 `EARLOOP_CHROME` 指定 |
| 端口 | 默认 `31377` 临时占用；不要用 8080（项目固定 Hub 31366 / Studio 8790） |
| 超时 | 单步默认 30 秒，添加任务默认 120 秒（`--job-timeout`）；整轮通常 10–30 秒 |

结果与退出码：

- 每项打印 `[PASS]` / `[FAIL]` 和实测值，结尾输出通过数/总数；
- 失败项自动截图到 `lingua-web/.verify/ux-smoke/fail-*.png`（已 gitignore）；
- `0` 全部通过，`1` 有失败项，`2` 环境或启动失败（缺 Chrome/ffmpeg、端口占用、Hub 起不来），可直接作为 CI 退出码；
- `--keep` 保留临时数据目录、Hub 日志与 Chrome 日志，便于排查。

常见失败原因：

| 现象 | 原因与处理 |
|---|---|
| `[环境] 没有可用的 Chrome/Chromium` | 只装了不能 headless 的包装脚本，或用 `google-chrome` 别名指向了别的程序；用 `EARLOOP_CHROME=/path/to/chrome` 指向真实可执行文件 |
| `[环境] 缺少 ffmpeg` | 安装 ffmpeg 并确认 `ffmpeg -version` 在 `PATH` 可用 |
| `Hub 启动失败` / 端口占用 | 换 `--port`；确认 31377 没被别的进程占用 |
| 视频 `duration=0` 或 `playError` | 所用 Chromium 不带 H.264/AAC 解码；改用 Google Chrome，或把测试素材换成 WebM/Opus |
| 1280 档舞台比例不是 16:9 | 桌面档（≥1101）的 16:9 由 `vel-unified.css` 的 `min-width:1101px` 块用 `calc((100dvh - 420px) * 16 / 9)` 定宽；改底栏/顶栏高度时同步这个常数 |
| `SHELL 预缓存无漏项` 失败 | `lingua-web/index.html` 新增了 js/css 但没重新生成清单：跑 `node scripts/gen-sw-shell.js` |
| `离线播放已缓存内容` 失败 | 断网刷新后退回了网络地址：确认 `lingua-web/js/sync.js` 的 `mergeEpisode` 仍在保留 `idb:` 引用，且缓存时写了 `srcUrl` |
| 续播检查超时 | 页面的 `lingua.v1` 进度或 Service Worker 缓存来自旧版本；脚本每次用全新 profile，本机手动验证时清站点数据后重试 |

`docs/product-roadmap.md` 记录了这轮回归覆盖不到、还需要排期的项。

## 学习进度怎么同步

服务端 `data/progress.json` 是唯一的合并权威，手机和网页各自只上传「本机贡献」：

| 数据 | 合并规则 |
|---|---|
| 每日时长 `days[日期][设备]` | 按设备分片，重复上报取最大；展示时求和 |
| 完成记录 `units[...]` | 并集，完成时间取较早 |
| 播放位置 `seg` / `posMs` | 按时间取最新 |
| 收藏 / 播单 | 逐条 LWW，删除写墓碑 `deletedAt` |
| 学习计划 | 参数按 `updatedAt` 取新，`done` 永远并集 |

删除课程只清理「引用」，不动 `completed` / `plan.done`：资源可以删，学过的事实不丢。
重新导入同一个 `courseId` 的课程包，历史记录自动恢复。

## 文档

- `docs/资源中心-设计与实施计划.md`
- `backend/README.md`
- `lingua-android/README.md`（源码结构说明）
