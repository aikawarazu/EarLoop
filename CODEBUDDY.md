# EarLoop 项目规则

本项目必须遵守访问地址与启停约定。完整规则见 `.codebuddy/rules/lingua-access-and-startup.md`（alwaysApply）。

## 访问地址（强制）

- 规范域名与端口：`langsync.local:31366`。**端口永远是 31366，绝不使用 8080。**
- 学习页：`http://langsync.local:31366/web/`
- 管理台：`http://langsync.local:31366/admin/`
- 字幕台：`http://langsync.local:31366/studio/`
- 健康检查：`http://langsync.local:31366/api/v1/health`
- 本机回退：`http://127.0.0.1:31366/`；局域网 IP 回退以启动日志输出为准。
- `8790` 是独立 LRC Studio 服务（默认仅本机）；`31367`/`5353` 是发现协议，不是 HTTP 端口。
- `8080` 无监听服务，`http://langsync.local:8080/web/` 实测连接被拒绝。历史文档/习惯里出现 8080 时一律改为 31366。

## 为什么启动时会看到 127.0.0.1

- `start-all.bat` / `start-hub.bat` 用 `--bind 0.0.0.0` 启动，Hub 实际监听 `0.0.0.0:31366`，日志会打印 `127.0.0.1` 与局域网 IP；直接跑 `python backend/run.py` 时默认只监听 `127.0.0.1:31366`（局域网直连需显式 `--bind 0.0.0.0`）。
- `backend/run.py::local_ips()` 通过 UDP 连接 `8.8.8.8:80` 探测局域网 IP；失败时回退 `127.0.0.1`，mDNS 因 `Advertiser._usable_ip()` 过滤 `127.*` 而不启动，`langsync.local` 便无法解析。
- mDNS 端口 `5353` 被系统占用也会跳过 mDNS。系统 hosts 文件没有 `langsync.local` 映射，解析完全依赖 mDNS。
- 因此“有时变成 127.0.0.1”是环境/显示问题，端口和服务绑定没有变。

## 启动方式（仓库根目录，Windows）

- 全部：`start-all.bat`
- 重启全部：`restart-all.bat`
- 仅 Hub：`start-hub.bat`（局域网）或 `python backend/run.py --bind 0.0.0.0 --port 31366`
- 公网：`python backend/run.py --public --bind 127.0.0.1 --trust-proxy --public-base-url https://<域名>`
  （令牌 + 签名 Cookie + 签名媒体，Studio 默认关闭；见 `docs/deployment/public-access.md`）
- 仅 Studio：`start-studio.bat`
- 默认：`LINGUA_PORT=31366`、`LINGUA_STUDIO_PORT=8790`、`LINGUA_STUDIO_HOST=127.0.0.1`；mDNS 名 `langsync`。
- 生产环境不要加 `--no-mdns`；测试才用独立数据目录、独立端口与 `--no-mdns`，不得影响 31366。
- AI 工具代重启的沙箱会拦截 ffmpeg 子进程，导致 ASR 报 `ffmpeg 转码失败`（退出码 5、stderr 为空、瞬间失败）。PowerShell 跑 `restart-all.bat`、Bash 跑 `cmd //c restart-all.bat` 都失败；只有 Bash 工具直接后台运行 `python -u backend/run.py --port 31366` 与 `python -u lrc-studio/server.py --host 127.0.0.1 --port 8790` 可靠。这类后台任务约 18 分钟后被工具清理，需重新启动；启动前确认端口没有旧进程。用户自己在本机终端跑 `start-all.bat` 不受影响。

## 停止方式（Windows）

- 首选 `restart-all.bat`（带进程归属校验，处理 31366 / 8790）。
- 单独停止：先 `netstat -ano -p TCP | findstr ":31366 "` 查 PID，确认命令行是 `backend/run.py` 后 `taskkill /PID <pid> /F`；Studio 端口为 8790、命令行特征 `lrc-studio/server.py`。
- 前台运行用 `Ctrl+C`。禁止 `taskkill /IM python.exe /F` 等宽泛杀进程。

## 回答用户时的固定口径

用户问网页地址：一律给 `http://langsync.local:31366/web/`，不要给 8080，也不要只给 127.0.0.1。
用户说打不开：先查 31366 是否 LISTENING、域名是否解析，再回退 IP 或 127.0.0.1。

## 音频定位精度（强制，不得绕过）

- 客户端只允许播放「样本表精确」的音频：**M4A/MP4**（每样本有时间+偏移）、**WAV**（PCM 按块）。
- **本地相对路径的 MP3 不得直接交付**：它的 Xing/Info 目录只有 100 个 8 位刻度（5 MB 文件每格 ≈1.6 s），
  Media3 与浏览器的 seek 会偏早 0.2–2.3 s；本库字幕句间常只隔 20 ms，偏一点就会从上一句尾巴开始。
  详见 `docs/engineering-notes/asr-boundaries-and-playback/2026-12-02-u061-asr-boundaries-and-playback.md` §13.11。
- 每首入库 MP3 必须有同目录、同 stem 的 `<名>.exact.m4a` 副本，由 `backend/hub/seekfix.py` 生成
  （`ffmpeg -vn -ac 1 -c:a aac -b:a 64k -movflags +faststart`）。原 MP3 保留，不手写副本。
- 客户端拿到的 `url` / `mime` / `size` 一律经 `seekfix.apply` 改写
  （`pack.course_json`、`store.refresh_series`、`api_v1.v1_unit`、`api_legacy.pwa_episode`）。
  外链 `http(s)://` 与 `idb:` 原样保留，不受本规则约束，也不保证 seek 精度。
  正式发布/常规接口禁止直接返回 `media/*.mp3`；转换未完成时可能短暂回落，必须用 `check_audio.py` 复核补齐。
- **OSS 直连发布**：`backend/hub/release.py` 发布前强制要求 `.exact.m4a`，客户端拿到的是 release 里的
  `assets/*.m4a` 直链；`sources/*.mp3` 只用于重处理，不对外交付。确认 OSS 已有同 key 的 `assets/`、
  `sources/`、`releases/` 后，可以删除这些本地副本；但 `series.json`、`episodes/`、`content/`、`subtitles/`
  和本地 `media/` 仍是 Hub 重新发布/本地回退的输入，未经确认不要删。
- 新增/导入/剪辑媒体由 `store._note_media` 自动排队转换；改完媒体后必须人工复核：
  ```bash
  python backend/check_audio.py        # 有缺失退出码 1
  python backend/check_audio.py --fix  # 现场补齐
  ```
- 回退方式：删掉 `*.exact.m4a` 会回到 MP3 行为，且转换会重新排队；不要删原 MP3，正式发布前必须补齐。

## Android App 打包投放（强制，唯一入口）

只要改动了 `lingua-android/` 下的任何代码，或用户说「没收到更新 / 打包 / 发版」，必须在仓库根目录执行且只执行：

```bash
python pack-app.py --notes "本次更新说明（写清改了什么）"
```

脚本固定完成 6 步（失败即中止，不允许跳过）：读取 Hub 当前投放版本 → `versionCode + 1`、`versionName` 默认 patch + 1 写回 `build.gradle.kts` → `gradlew assembleRelease testReleaseUnitTest -PupdateNotes=...` → 按实际 APK 重算 sha256/size 并以 UTF-8 重写 `version.json` → 本地一致性校验 → 查询 `/api/app/version` 确认投放。Hub 每次请求都直接读 `version.json`，**打包后无需重启 Hub**。

禁止：
- 只改源码不重新 `assembleRelease`（历史事故：11-28、12-02 的 App 改动没进包，Hub 一直返回 `versionCode 21`，App 判定「已是最新」）。
- 手写 `version.json`、不带 `--notes`、或只改 `build.gradle.kts` 提版本却不跑脚本。
- 打包后不查 `/api/app/version`；查到旧版本即视为投放失败，先排查构建失败或 Hub 的 `--app` 目录指错。

打包完成后的固定回复口径：给出新版本号，并让用户「完全退出 Lingua 再打开（或在关于页检查更新）；否则用手机浏览器打开 `http://langsync.local:31366/app/app-release.apk` 覆盖安装，数据保留」。历史记录见 `docs/engineering-notes/asr-boundaries-and-playback/2026-12-02-u061-asr-boundaries-and-playback.md` §13.7。
