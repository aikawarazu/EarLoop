# EarLoop Hub

资源中心后端：一个进程同时提供管理台、资源库 API、旧静态站兼容接口，以及挂载在 `/studio/` 的 LRC Studio。

## 运行

```bat
python backend\run.py --port 31366            :: 默认只监听 127.0.0.1
python backend\run.py --bind 0.0.0.0 --port 31366   :: 局域网直连
```

- 管理台：`http://127.0.0.1:31366/admin/`
- 编辑器：`http://127.0.0.1:31366/studio/`
- 资源库：`http://127.0.0.1:31366/api/v1/library`
- 旧清单：`http://127.0.0.1:31366/index.json`

默认数据目录是仓库根下的 `data/`，可用 `--data` 指定；`--no-mdns` 关闭 mDNS。
`lingua-android/startSync.bat` 只启动本服务。

公网访问（令牌 + 签名 Cookie + 签名媒体，Studio 默认关闭）：

```bash
python backend/run.py --public --bind 127.0.0.1 --trust-proxy \
  --public-base-url https://learn.example.com
```

启动横幅会打印当前访问模式、对外地址、令牌来源、限流参数与 Studio 状态。
完整拓扑（Cloudflare 命名隧道 + Access、VPS + Caddy + frp、对象存储/HLS）见
`docs/deployment/public-access.md`；本地反代实测用
`python scripts/public-proxy-smoke.py`（证据写到 `docs/deployment/public-mode-smoke.md`）。

## 产品配置（与内容无关）

仓库根的 `lingua.config.json` 只描述部署，不含任何教材：

- `profile: dev`（默认）：资源与个人都在局域网，管理台 / 编辑器 / 计划 / 播单全开。
- `profile: public`：资源走公开静态站，个人数据仍在局域网 Hub，可关闭管理台 / 编辑器。
- `resourceBase` = 公开资源地址；`personalBase` = 个人数据权威（本机 Hub，默认 31366）。
- `publicBaseUrl` = 反代后的对外绝对地址；`mediaPublicBaseUrl` = 可选 CDN/对象存储地址。
- `trustProxy` = 是否信任 `X-Forwarded-Proto/Host/For`（只在反代后面开启）。
- `access` = `mediaTtl`（媒体签名有效期）/ `sessionTtl`（登录 Cookie）/ `rateLimit` / `rateBurst`。
- 覆盖顺序：启动参数 `--config` / `--profile` → 环境变量 `LINGUA_CONFIG` / `LINGUA_PROFILE` → 配置文件 → 内置默认值。
- `/api/v1/health` 回显当前 `profile` / `site` / `features` / `access`（模式、是否要令牌、签名媒体、限流）
  和 `storage`（`backend` = `local` / `oss`、endpoint / bucket / region / prefix / versioning /
  cacheDir / corsOrigins）。
- 公网模式的令牌来源：`--token` > `LINGUA_ACCESS_TOKEN` > `data/access-token.txt`（缺失时自动生成 0600）。

内容无关 CLI：

```bat
python tools/lingua.py config
python tools/lingua.py config --profile public
python tools/lingua.py manifest --sid <id> --out dist/site
python tools/lingua.py check
python tools/lingua.py init
```

`manifest` 生成资源包清单（语义化版本 + rev + 逐文件 sha256），不复制媒体、不解释内容。
发布到公网前必须跑 `python backend/check_audio.py --fix`，只发布 `.exact.m4a` / MP4 / WAV。
详见 `docs/architecture/data-planes.md` 与 `docs/resource-package.md`。

## 旧入口（已收敛）

- `lingua-android/tools/webserve/serve.py`：兼容薄壳，只把旧参数翻译成 Hub 参数后调用 `backend/run.py`。`--dir` / `--series-dir` → `--root`，`--app-dir` → `--app`，`--auto` 使用 Hub 默认历史目录；`--name` / `--mdns-ip` / `--log-dir` 已忽略。
- `/` 默认 302 到 `/web/`（学习页）；顶栏「管理台」按钮和旧书签 `/ui` 进入 `/admin/`。
- 旧根级文件 URL（如 `/课程包.zip`）改为 `/legacy/<序号>/课程包.zip`；`/ui` 302 到 `/admin/`。
- `lingua-sync/server.py`：已停用（原 8788），运行时只打印迁移提示，不再监听端口。

## 目录

```
backend/
  run.py                入口（参数、mDNS、打印局域网地址）
  hub/
    config.py           路径、监听地址与参数（--bind 默认 127.0.0.1）
    http.py             HTTP 外壳：服务对象、后台任务、统一分发与响应
    access.py           公网安全原语：会话 Cookie / 媒体 HMAC 签名 / 限流 / 反代头
    access_api.py       /auth、/media/<sid>/<rel>、/api/v1/access
    routes.py           URL → 动作的声明式路由表（唯一路由真相）
    router.py           路由匹配器（方法 + 全匹配正则）
    api_v1.py           /api/v1/* 业务动作
    api_legacy.py       旧接口、PWA 兼容、旧版上传
    site.py             页面与静态资源（/admin /studio /web /library /app /legacy）
    studio_api.py       /studio-api/*（方法调用、媒体流、SSE）
    transport.py        路径安全、Range 文件发送、课程包读取
    importer.py         课程包导入（zip / course.json）
    store.py            文件即真相：series.json + episodes/*.json
    pack.py             course.json / index.json / zip 导出
    langstu.py          Langstu index.json / course.json 导入器
    ai_ops.py           一键纠错与一键丰富（复用 lrcstudio.engine）
    ads.py              AI 识别广告 + ffmpeg 剪辑 + 字幕/教材时间轴重排
    progress.py         学习进度合并（设备分片 / LWW / 墓碑 / 单元别名迁移）
    storage.py          可选 OSS 存储抽象：S3 兼容上传/下载/列举/预签名
    coursesync.py       本地工作视图 ↔ OSS 增量同步
    deps.py             ffmpeg / Whisper / FunASR 模型依赖探测与自动获取
    dotenv.py           从仓库根 .env 加载 OSS 凭据（不在库导入路径调用）
    catalog.py          OSS catalog 指针（entry / units / assets 直连地址）
    release.py          不可变 Release 发布与资源 GC
    admin/              管理台（原生 HTML/CSS/JS，零构建）
  migrate-to-oss.py   已有课程全量迁到 OSS（增量、断点续传、--verify）
  publish-release.py   发布 Release 并把 catalog 指针指向新版本
  ensure-deps.py       预置依赖缓存到 OSS（--list / --all）
  tests/                存储与 API 测试
data/
  courses/<sid>/
    series.json
    episodes/<uid>.json
    media/<tid>.<sha8>.<ext>
    subtitles/<uid>.<pid>.v<n>.<sha8>.lrc
    content/<uid>.json
  inbox/ imports/ trash/ cache/
```

## 主要接口

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/v1/catalog` | OSS 模式下的资源指针：entry / units / assets 直连地址；local 模式返回空 |
| POST | `/api/v1/catalog/gc` | 回收过期 Release 与未引用资源 |
| GET | `/api/v1/series/{sid}/releases` | 某系列的 Release 列表 |
| POST | `/api/v1/series/{sid}/release` | 把当前课程发布成不可变 Release，更新 catalog 指针 |
| GET | `/api/v1/library` | 系列清单 + 库 revision |
| POST | `/api/v1/series` | 新建系列，可带 `files` |
| GET/PATCH/DELETE | `/api/v1/series/{sid}` | 系列详情 / 改名 / 删除到回收站 |
| POST | `/api/v1/series/{sid}/units` | 按同名音频+字幕建单元 |
| GET/PATCH/DELETE | `/api/v1/series/{sid}/units/{uid}` | 单元详情 / 修改 / 删除 |
| POST/DELETE | `.../units/{uid}/tracks` | 增删音视频轨 |
| GET/POST | `.../units/{uid}/subtitles` | 字幕包与句子 |
| POST | `.../subtitles/{pid}/fix` | 规则 / AI / 两者纠错 |
| POST | `.../enrich` | 译文、词表、短语、语法、题、测验、摘要；默认先纠错 |
| POST | `.../units/{uid}/ads` | 识别 / 剪辑广告：`apply:false` 预览，`true` 剪辑；`kinds` 过滤类型 |
| POST | `/api/v1/series/{sid}/batch` | 全课纠错 / 生成教材（默认含纠错）/ 去广告，返回后台任务 ID |
| GET | `/api/v1/jobs` | 后台任务列表（进度、ETA、结果） |
| GET | `/api/v1/jobs/{jobId}` | 查询全课任务进度与汇总 |
| GET | `/api/v1/ai/config`、`/api/v1/ai/models` | AI 配置 / 可选模型列表 |
| GET | `/api/v1/series/{sid}/units/{uid}/paths` | 给 Studio 的本地媒体/字幕路径 |
| GET | `/api/v1/course/{sid}.json` | langstu 兼容课程包（媒体绝对 URL） |
| GET | `/api/v1/export/{sid}.zip` | 按需生成 zip |
| GET | `/api/v1/manifest/{sid}` | 文件清单 + revision |
| POST | `/api/v1/import` | 上传 zip / course.json 后入库 |
| POST | `/api/v1/import/langstu` | 导入 Langstu 清单 / 课程包：`url` 或 `fileId`，可选 `downloadMedia`/`albums` |
| GET | `/api/library`、`/api/series/{sid}`、`/api/episode/{sid}/{uid}`、`/api/sync` | PWA 兼容 |
| GET | `/index.json`、`/api/courses` | APK / 旧站清单（含 per-series `rev`） |
| GET | `/api/app/version` | APK 自更新：读 `assembleRelease` 生成的 `version.json` |
| GET | `/app/<apk>` | APK 下载（Range） |
| GET | `/library/{sid}/...` | 媒体 Range、海报、字幕、内容 |
| POST | `/studio-api/*` | LRC Studio 的同一套服务方法 |

`/api/app/version` 返回 `versionCode/versionName/path/size/sha256/notes`；如果
缺少 `version.json`，会退回 `output-metadata.json`，再不行才报错。
版本唯一来源是 `lingua-android/app/build.gradle.kts` 的 `versionCode/versionName`，
`assembleRelease` 的 `writeUpdateMeta` 任务据此生成 `version.json`。APK 自己判断更新靠
`versionCode`，改版本只改 `build.gradle.kts` 并重新打包即可。

排查“App 检查不到更新”：

1. 浏览器打开 `http://<电脑IP>:31366/api/app/version`，必须能看到
   `versionCode` 和 `path`，不能只有 `version`/`url`。
2. `versionCode` 必须大于手机已安装版本的 code（如 1.5.37=54、1.5.38=55、1.5.39=56）。
3. `lingua-android/app/build/outputs/apk/release/version.json` 必须存在；
   重新跑 `assembleRelease` 会生成。
4. 打包后无需重启 Hub：`/api/app/version` 每次请求都重新读 `version.json`。查到旧版本先查构建是否成功、`--app` 目录是否指对。
5. 手机必须在同一 WiFi；VPN 已放行（activeNetwork 是 VPN 时也能检查）。

## 纳入 Langstu 资源

管理台右上角 **导入 Langstu**，可以填 Langstu 的 `index.json` URL，也可以选择本机的
`index.json` / `course.json`。导入器会：

- 读取 `albums[]`，把每个专辑建成 Hub 里的一个系列；
- 按清单地址解析 `contentRef` 和 LRC，教材正文与字幕保存到本机；
- 默认保留 langstu 的音频/视频外链，勾选“下载到本机”才会把媒体落盘；
- **媒体来源是显式字段**：`series.json`、`/api/library`、`/api/courses` 与 `course.json`
  都会带 `delivery`：`local`（全部在本机）/ `external`（全部是外链）/ `mixed` / `none`。
  外链课程不会被当成“本地课程包”，客户端按这个字段决定是否可离线播放；
- 下载策略：本地文件必须复制入库；外链媒体默认**不下载**，保留绝对 URL。
  只有勾选“下载到本机”（`downloadMedia: true` / `--download-media`）才会拉取外链媒体，
  任何一条媒体下载失败都会让整张专辑失败并回滚，不产出“一半本地一半外链”的系列；
- 范围上限（默认）：单次最多 20 个专辑、每张专辑最多 500 个单元、媒体总写入 2 GB；
  超出专辑上限的条目会登记到 `skipped` 并带原因，不会静默扩大导入范围；
- 结果恒带 `status`/`ok`/`summary`：`imported` / `partial` / `failed` / `skipped` / `empty`，
  单专辑失败会写入 `errors` 并回收半成品目录；`truncated` 表示本次因上限未导入全部专辑；
- 对 B 站 `unit.video` 外链保持原样；
- 用 `source.langstu` 标记来源，重复导入同一来源会跳过，不生成 `nce1-2`。

命令行批量导入（适合首次把 4 册一次拉下来）：

```bat
python -m backend.hub.langstu https://cdn.jsdelivr.net/gh/aikawarazu/langstu@data-v1.1.0/data/courses/index.json
python -m backend.hub.langstu ... --download-media
```

离线时把 langstu 的 `data/courses` 目录下载到本机后，把路径换成 `...\index.json` 即可。
国内网络访问 CDN 失败时，优先使用本地文件。

## 兼容与约定

- 旧接口保留：`/index.json`、`/lingua.json`、`/ui`（302 到 `/admin/`）、`/api/courses`、`/api/upload`、`/api/delete`、`/api/rescan`、`/api/subtitles`、`/api/app/version`、`/api/app/log`；`/` 现在进入学习页 `/web/`。
- 媒体按内容寻址（`<tid>.<sha8>.<ext>`），更新资源只换指针，不覆盖正在被 Range 读取的文件。
- APK 更新课程时按单元/轨道比较 URL 与字幕路径，只清变化项的缓存，未变媒体继续复用。
- `course.json` 的 `kind` 是 `single` / `series`，`contentRef` 是 langstu 九块结构，`counts` 由内容计算。
- 视频同时支持本地 `kind:"video"` 轨道与 `unit.video` 外链（B 站 embed）。
- 局域网无账号；需要时用 `--token` 开启访问令牌：
  - 请求头 `X-Lingua-Token`、查询参数 `?token=` 或登录后写入的 HttpOnly Cookie 任一匹配即可；
  - 浏览器用 `?token=` 打开 `/admin/`、`/studio/` 时会写 Cookie 并 302 到去掉 token 的干净地址；
  - `/admin`、`/studio`、`/studio-api` 还会校验 `Origin` / `Sec-Fetch-Site`，跨站请求直接 403；
  - CORS 不再返回 `*`，只放行同源与 `lingua.config.json` 里 `site.resourceBase` / `site.personalBase` 的来源；
  - Studio 读写文件被限制在 `data/work`、`data/courses`、`data/inbox` 之内，越界返回 403。
- 进度写入是「读 → 合并 → 写」临界区：进程内串行加锁，临时文件用 `mkstemp` 唯一命名，并发上报不会互相覆盖。

## 测试

```bat
python -m unittest discover -s backend\tests -t .
```
